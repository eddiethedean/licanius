//! Native CSV cursor. All reader sessions and file ownership stay in the
//! binding. No borrowed Python input survives a feed call.
use licanius_engine::{
    ScalarType,
    csv::{Error, Limits, Pass, Scanner},
    exact_layout::ExactKind,
    numeric::ScalarValue,
    predicate::Operand,
    text_conversion::{parse_host, supports_rich},
};
use licanius_pyo3::{host::HostSchema, rich_text::box_rich};
use pyo3::{
    exceptions::{PyMemoryError, PyOverflowError, PyValueError},
    prelude::*,
    types::{PyBytes, PyDict, PyList, PyString},
};
use records::RecordPlan;

fn error(e: Error) -> PyErr {
    match e {
        Error::Document(code, offset) => PyValueError::new_err(("document", code, offset)),
        Error::Limit(name, limit) => PyValueError::new_err(("limit", name, limit)),
        Error::Overflow => PyOverflowError::new_err("CSV count overflow"),
        Error::Memory => PyMemoryError::new_err("CSV workspace allocation failed"),
        Error::Invalid => PyValueError::new_err("invalid CSV plan"),
    }
}
type Config = (usize, usize, Option<usize>, usize, usize, bool, bool);
fn limits((record, fields, rows, chunk, cap, summary, filter): Config) -> Limits {
    Limits {
        record,
        fields,
        rows,
        chunk,
        cap,
        summary,
        filter,
    }
}

#[pyfunction]
fn estimate(plan: &RecordPlan, config: Config, width: usize) -> PyResult<usize> {
    limits(config)
        .workspace(width, plan.host_schema().max_pattern_states())
        .map_err(error)
}
#[pyfunction]
fn unsupported(plan: &RecordPlan) -> Option<usize> {
    let s = plan.host_schema();
    s.fields().iter().enumerate().position(|(i, f)| {
        if let Some(exact) = s.exact_rules(i) {
            !supports_rich(exact.layout())
        } else {
            f.primitive != ScalarType::Utf8 && !f.primitive.supports_text_conversion()
        }
    })
}

#[pyclass]
struct Cursor {
    pass: Pass,
    plan: Py<RecordPlan>,
    keys: Vec<Py<PyString>>,
    output: Option<Py<PyList>>,
    row_cost: usize,
    used: usize,
    ceiling: usize,
    filter: bool,
    embedded: bool,
    chunk: usize,
    pending_failure: Option<Error>,
}

type Detail = (u64, Option<usize>, &'static str, Option<String>);
type Group = (Option<usize>, &'static str, u64);
type Totals = (u64, u64, u64, Vec<Detail>, Vec<Group>);
type Step<'py> = (
    usize,
    Bound<'py, PyBytes>,
    Option<Vec<String>>,
    Option<Bound<'py, PyDict>>,
    bool,
    bool,
);
#[pymethods]
impl Cursor {
    #[new]
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature=(plan,config,delimiter,tokens,keys,coerce,ceiling,embedded))]
    fn new(
        py: Python<'_>,
        plan: Py<RecordPlan>,
        config: Config,
        delimiter: u8,
        tokens: Vec<String>,
        keys: Vec<Py<PyString>>,
        coerce: bool,
        ceiling: Option<usize>,
        embedded: bool,
    ) -> PyResult<Self> {
        let l = limits(config);
        let states = plan.get().host_schema().max_pattern_states();
        let pass = Pass::new(
            Scanner::new(l, delimiter, tokens).map_err(error)?,
            keys.len(),
            states,
            coerce,
        )
        .map_err(error)?;
        let mut row_cost = 72usize;
        for key in &keys {
            row_cost = row_cost
                .checked_add(48 + key.bind(py).to_str()?.len())
                .ok_or_else(|| error(Error::Overflow))?;
        }
        Ok(Self {
            pass,
            plan,
            keys,
            output: ceiling.map(|_| PyList::empty(py).unbind()),
            used: 64,
            ceiling: ceiling.unwrap_or_default(),
            row_cost,
            filter: l.filter,
            embedded,
            chunk: l.chunk,
            pending_failure: None,
        })
    }
    fn bind(&mut self, indices: Vec<usize>, width: usize) -> PyResult<()> {
        self.pass.bind(indices, width).map_err(error)
    }
    #[getter]
    fn at_limit(&self) -> bool {
        self.pass.at_limit()
    }
    fn output(&mut self) -> Option<Py<PyList>> {
        self.output.take()
    }
    fn totals(&self) -> Totals {
        let t = &self.pass.totals;
        let predicates = self.plan.get().host_schema().predicates();
        (
            t.rows,
            t.skipped,
            t.count,
            t.details
                .iter()
                .map(|d| {
                    (
                        d.row,
                        d.field,
                        d.code.as_str(),
                        d.rule.map(|id| predicates.unwrap().id(id).to_owned()),
                    )
                })
                .collect(),
            t.summary()
                .map(|(field, code, n)| (field, code.as_str(), n))
                .collect(),
        )
    }
    fn feed<'py>(
        &mut self,
        py: Python<'py>,
        input: &[u8],
        start: usize,
        eof: bool,
        want: usize,
    ) -> PyResult<Step<'py>> {
        if let Some(e) = self.pending_failure.take() {
            return Err(error(e));
        }
        let end = input.len().min(start.saturating_add(self.chunk));
        let mut remaining = input.get(start..end).ok_or_else(|| error(Error::Invalid))?;
        let mut bytes = Vec::new();
        if self.filter {
            bytes
                .try_reserve_exact(
                    self.chunk
                        .min(want)
                        .checked_add(self.pass.scan.record_limit())
                        .ok_or_else(|| error(Error::Overflow))?,
                )
                .map_err(|_| error(Error::Memory))?;
        }
        let mut header = None;
        let mut row = None;
        let schema = self.plan.get().host_schema();
        loop {
            match self.pass.advance(&mut remaining, eof) {
                Ok(false) => break,
                Ok(true) => {}
                // Keep the completed prefix deliverable even if the error
                // consumed the last byte of the caller's chunk.
                Err(e) if !bytes.is_empty() => {
                    self.pending_failure = Some(e);
                    break;
                }
                Err(e) => return Err(error(e)),
            }
            let pass = &mut self.pass;
            if pass.needs_header() {
                header = Some(
                    (0..pass.scan.width())
                        .map(|i| pass.scan.text(i).to_owned())
                        .collect(),
                );
                if self.filter {
                    bytes.extend_from_slice(pass.scan.raw());
                }
                break;
            }
            if self.embedded {
                let dict = PyDict::new(py);
                for (key, &i) in self.keys.iter().zip(&pass.indices) {
                    if i < pass.scan.width() {
                        dict.set_item(key, pass.scan.value(i))?;
                    }
                }
                pass.totals
                    .commit(pass.totals.count)
                    .map_err(|e| error(e.into()))?;
                row = Some(dict);
                if self.filter {
                    bytes.extend_from_slice(pass.scan.raw());
                }
                break;
            }
            let accepted = pass
                .validate(
                    |i| schema.field(i),
                    |i| schema.exact_rules(i),
                    schema.predicates().map(|p| p.row()),
                )
                .map_err(error)?;
            if !accepted {
                self.output = None;
            } else if self.filter {
                bytes.extend_from_slice(pass.scan.raw());
                if bytes.len() >= want {
                    break;
                }
            } else if let Some(rows) = &self.output {
                append(
                    py,
                    pass,
                    schema,
                    &self.keys,
                    rows.bind(py),
                    self.row_cost,
                    &mut self.used,
                    self.ceiling,
                )?;
            }
        }
        Ok((
            end - remaining.len(),
            PyBytes::new(py, &bytes),
            header,
            row,
            self.pass.extra(),
            self.pending_failure.is_some(),
        ))
    }
}

#[allow(clippy::too_many_arguments)]
fn append(
    py: Python<'_>,
    pass: &Pass,
    schema: &HostSchema,
    keys: &[Py<PyString>],
    rows: &Bound<'_, PyList>,
    row_cost: usize,
    used: &mut usize,
    limit: usize,
) -> PyResult<()> {
    let mut cost = row_cost;
    for (i, value) in pass.values().enumerate() {
        let bytes = match value {
            Operand::Null => 32,
            _ if schema.exact_rules(i).is_some() => {
                if matches!(
                    schema.exact_rules(i).unwrap().layout().kind,
                    ExactKind::Decimal { .. }
                ) {
                    128
                } else {
                    64
                }
            }
            Operand::Text(pos) => 64 + pass.scan.text(pos).len(),
            _ => 32,
        };
        cost = cost
            .checked_add(bytes)
            .ok_or_else(|| error(Error::Overflow))?;
    }
    *used = used
        .checked_add(cost)
        .filter(|&n| n <= limit)
        .ok_or_else(|| error(Error::Limit("max_output_bytes", limit)))?;
    let dict = PyDict::new(py);
    for (i, (key, value)) in keys.iter().zip(pass.values()).enumerate() {
        if !matches!(value, Operand::Null)
            && let Some(r) = schema.exact_rules(i)
        {
            let v = parse_host(pass.scan.text(pass.indices[i]), r)
                .map_err(|_| error(Error::Invalid))?;
            dict.set_item(key, box_rich(py, v)?)?;
            continue;
        }
        match value {
            Operand::Null => dict.set_item(key, py.None())?,
            Operand::Scalar(ScalarValue::Unsigned(n)) => dict.set_item(key, n)?,
            Operand::Scalar(ScalarValue::Signed(n)) => dict.set_item(key, n)?,
            Operand::Scalar(ScalarValue::Boolean(n)) => dict.set_item(key, n)?,
            Operand::Scalar(ScalarValue::Float(n)) => dict.set_item(key, n)?,
            Operand::Text(pos) => dict.set_item(key, pass.scan.text(pos))?,
            _ => return Err(error(Error::Invalid)),
        }
    }
    rows.append(dict)
}

#[pymodule]
fn _csv_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    records::register(m)?;
    m.add_function(wrap_pyfunction!(estimate, m)?)?;
    m.add_function(wrap_pyfunction!(unsupported, m)?)?;
    m.add_class::<Cursor>()
}
