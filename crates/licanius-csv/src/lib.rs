//! Native CSV cursor. All reader sessions and file ownership stay in the
//! binding. Typed iteration holds one owned reference to the current block.
use licanius_engine::{
    ScalarType,
    csv::{self, Column, Dialect, Error, Import, Limits, Pass, Scanner},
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

// Six insertions would grow a new CPython dictionary a second time.
fn use_template(flat_rows: bool, width: usize) -> bool {
    flat_rows && width > 5
}

#[pyfunction]
fn estimate(plan: &RecordPlan, config: Config, width: usize, flat_rows: bool) -> PyResult<usize> {
    limits(config)
        .workspace(width, plan.host_schema().max_pattern_states())
        .and_then(|bytes| {
            if use_template(flat_rows, width) {
                // The template only references existing keys and None.
                width
                    .checked_mul(64)
                    .and_then(|n| n.checked_add(64))
                    .and_then(|n| bytes.checked_add(n))
                    .ok_or(Error::Overflow)
            } else {
                Ok(bytes)
            }
        })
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
    fits: bool,
    template: Option<Py<PyDict>>,
    used: usize,
    ceiling: usize,
    filter: bool,
    embedded: bool,
    chunk: usize,
    pending_failure: Option<Error>,
    reject: bool,
    events: bool,
}

type Format = (
    u8,
    Option<u8>,
    Option<u8>,
    bool,
    bool,
    bool,
    bool,
    bool,
    Option<usize>,
);
type ImportConfig = (Option<u8>, usize, usize, usize, String);
type Col = (
    usize,
    Option<Vec<String>>,
    Vec<String>,
    Vec<String>,
    Option<u8>,
    Option<u8>,
    Option<String>,
);
fn import_config(
    (comment, skip, after, preamble, trim): ImportConfig,
    columns: Vec<Col>,
) -> PyResult<Import> {
    Ok(Import {
        comment,
        skip,
        after,
        preamble,
        trim,
        columns: columns
            .into_iter()
            .map(|(i, n, y, f, d, g, p)| Column::new(i, n, y, f, d, g, p))
            .collect::<Result<_, _>>()
            .map_err(error)?,
    })
}
fn dialect_config(
    (delimiter,quote,escape,double_quote,skip_space,bare_cr,bom,skip_blank,field_limit):Format,
) -> Dialect {
    Dialect {
        delimiter,
        quote,
        escape,
        double_quote,
        skip_space,
        bare_cr,
        bom,
        skip_blank,
        field_limit,
    }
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
    #[pyo3(signature=(plan,config,dialect,tokens,keys,coerce,ceiling,embedded,typed,imports,columns,local_cap,reject,events))]
    fn new(
        py: Python<'_>,
        plan: Py<RecordPlan>,
        config: Config,
        dialect: Format,
        tokens: Vec<String>,
        keys: Vec<Py<PyString>>,
        coerce: bool,
        ceiling: Option<usize>,
        embedded: bool,
        typed: bool,
        imports: ImportConfig,
        columns: Vec<Col>,
        local_cap: usize,
        reject: bool,
        events: bool,
    ) -> PyResult<Self> {
        let l = limits(config);
        let states = plan.get().host_schema().max_pattern_states();
        let dialect = dialect_config(dialect);
        let mut pass = Pass::new(
            Scanner::new(l, dialect, tokens).map_err(error)?,
            keys.len(),
            states,
            coerce,
        )
        .map_err(error)?;
        pass.configure(import_config(imports, columns)?, local_cap)
            .map_err(error)?;
        let mut row_cost = if typed { 64usize } else { 72usize };
        for key in &keys {
            row_cost = row_cost
                .checked_add(48 + key.bind(py).to_str()?.len())
                .ok_or_else(|| error(Error::Overflow))?;
        }
        // Bound every cell independently, even if two indices coincide.
        // Tight budgets still use exact per-row accounting.
        let fits = typed
            && l.record
                .checked_add(64)
                .and_then(|n| n.max(128).checked_mul(keys.len()))
                .and_then(|n| n.checked_add(row_cost))
                .is_some_and(|n| n <= ceiling.unwrap_or_default());
        // Copy only a key layout, never a previously delivered dictionary.
        let template = if use_template(typed && !embedded, keys.len()) {
            let dict = PyDict::new(py);
            for key in &keys {
                dict.set_item(key, py.None())?;
            }
            Some(dict.unbind())
        } else {
            None
        };
        Ok(Self {
            template,
            fits,
            pass,
            plan,
            keys,
            output: ceiling
                .filter(|_| !typed)
                .map(|_| PyList::empty(py).unbind()),
            used: 64,
            ceiling: ceiling.unwrap_or_default(),
            row_cost,
            filter: l.filter,
            embedded,
            chunk: l.chunk,
            pending_failure: None,
            reject,
            events,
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
    #[getter]
    fn blanks(&self) -> u64 {
        self.pass.blanks
    }
    #[getter]
    fn rows(&self) -> u64 {
        self.pass.totals.rows
    }
    fn progress(&self) -> (u64, u64, u64, u64, u64, u64) {
        let p = &self.pass;
        (
            p.processed,
            p.totals.rows,
            p.totals.skipped,
            p.comments,
            p.skipped_header,
            p.blanks,
        )
    }
    fn location(&self) -> (u64, u64) {
        self.pass.position()
    }
    fn raw<'py>(&self, py: Python<'py>) -> Bound<'py, PyBytes> {
        PyBytes::new(py, self.pass.record())
    }
    fn local(&self) -> (u64, Vec<Detail>) {
        let t = &self.pass.totals;
        let predicates = self.plan.get().host_schema().predicates();
        (
            t.last_count,
            t.local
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
        )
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
                        .and_then(|n| n.checked_add(3)) // BOM forwarded across skipped records
                        .ok_or_else(|| error(Error::Overflow))?,
                )
                .map_err(|_| error(Error::Memory))?;
        }
        let mut header = None;
        let mut row = None;
        let schema = self.plan.get().host_schema();
        loop {
            // A failed normalization also has no output left to project.
            if !self.filter
                && !self.events
                && !self.embedded
                && self.output.is_none()
                && !self.pass.needs_header()
            {
                self.pass
                    .validate_window(
                        &mut remaining,
                        eof,
                        |i| schema.field(i),
                        |i| schema.exact_rules(i),
                        schema.predicates().map(|p| p.row()),
                    )
                    .map_err(error)?;
                break;
            }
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
                    pass.forward_header(&mut bytes);
                }
                break;
            }
            if self.embedded {
                let dict = PyDict::new(py);
                for (key, &i) in self.keys.iter().zip(&pass.indices) {
                    if i < pass.scan.width() {
                        dict.set_item(key, pass.value(i))?;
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
            let valid = if self.output.is_none() && !self.events {
                pass.validate_only(
                    |i| schema.field(i),
                    |i| schema.exact_rules(i),
                    schema.predicates().map(|p| p.row()),
                )
                .map_err(error)?
            } else {
                accepted(pass, schema)?
            };
            if self.filter {
                if valid != self.reject {
                    bytes.extend_from_slice(pass.scan.raw());
                    if bytes.len() >= want {
                        break;
                    }
                }
            } else if self.events {
                if !valid {
                    row = Some(PyDict::new(py));
                    break;
                } else if !self.reject {
                    let mut used = 0;
                    charge(pass, schema, self.row_cost, &mut used, self.ceiling)?;
                    row = Some(project(
                        py,
                        pass,
                        schema,
                        &self.keys,
                        self.template.as_ref(),
                    )?);
                    break;
                }
            } else if !valid {
                self.output = None;
            } else if let Some(rows) = &self.output {
                charge(pass, schema, self.row_cost, &mut self.used, self.ceiling)?;
                let dict = project(py, pass, schema, &self.keys, None)?;
                rows.bind(py).append(dict)?;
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

fn accepted(pass: &mut Pass, schema: &HostSchema) -> PyResult<bool> {
    pass.validate(
        |i| schema.field(i),
        |i| schema.exact_rules(i),
        schema.predicates().map(|p| p.row()),
    )
    .map_err(error)
}

// Yield one owned dictionary per request. Return to the Python pass
// generator for a new window, embedded JSON or error handling.
#[pyclass(subclass)]
struct RowIterator {
    window: Option<TypedWindow>,
}

#[pymethods]
impl RowIterator {
    #[new]
    fn new(_scan: &Bound<'_, PyAny>) -> Self {
        Self { window: None }
    }

    fn _clear_window(&mut self) {
        self.window = None;
    }

    fn __next__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyDict>> {
        let py = slf.py();
        let mut state = slf.try_borrow_mut()?;
        loop {
            if let Some(window) = &mut state.window {
                let result = window.next(py);
                if let Ok(Some(dict)) = result {
                    return Ok(dict);
                }
                state.window = None;
                if let Err(err) = result {
                    // Resume at the suspended yield so that the source
                    // manager and reader lease see the translated error.
                    slf.call_method1("_advance", (err.value(py),))?;
                    return Err(err);
                }
            }
            let step = slf.call_method0("_advance")?;
            if step.is_exact_instance_of::<PyDict>() {
                // Embedded JSON projection already produced a checked row.
                return Ok(step.cast_into::<PyDict>()?);
            }
            let (cursor, block, start, end) = step.extract()?;
            state.window = Some(TypedWindow {
                cursor,
                block,
                start,
                end,
            });
        }
    }
}

struct TypedWindow {
    cursor: Py<Cursor>,
    block: Py<PyBytes>,
    start: usize,
    end: usize,
}

impl TypedWindow {
    fn next<'py>(&mut self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyDict>>> {
        let mut cursor = self.cursor.try_borrow_mut(py)?;
        let Cursor {
            pass,
            plan,
            keys,
            row_cost,
            ceiling,
            fits,
            template,
            ..
        } = &mut *cursor;
        let schema = plan.get().host_schema();
        let input = self.block.as_bytes(py);
        let mut rest = input
            .get(self.start..self.end)
            .ok_or_else(|| error(Error::Invalid))?;
        while pass.advance(&mut rest, input.is_empty()).map_err(error)? {
            self.start = self.end - rest.len();
            if accepted(pass, schema)? {
                let mut used = 0;
                if !*fits {
                    charge(pass, schema, *row_cost, &mut used, *ceiling)?;
                }
                return project(py, pass, schema, keys, template.as_ref()).map(Some);
            }
        }
        self.start = self.end;
        Ok(None)
    }
}

fn charge(
    pass: &Pass,
    schema: &HostSchema,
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
            Operand::Text(pos) => 64 + pass.scan.text_len(pos),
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
    Ok(())
}

fn project<'py>(
    py: Python<'py>,
    pass: &Pass,
    schema: &HostSchema,
    keys: &[Py<PyString>],
    template: Option<&Py<PyDict>>,
) -> PyResult<Bound<'py, PyDict>> {
    let dict = match template {
        Some(t) => t.bind(py).copy()?,
        None => PyDict::new(py),
    };
    for (i, (key, value)) in keys.iter().zip(pass.values()).enumerate() {
        if schema.has_exact_rules()
            && !matches!(value, Operand::Null)
            && let Some(r) = schema.exact_rules(i)
        {
            let v = parse_host(
                pass.value(pass.indices[i])
                    .ok_or_else(|| error(Error::Invalid))?,
                r,
            )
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
    Ok(dict)
}

#[pyclass]
struct Strings {
    pass: Pass,
    block: Option<Py<PyBytes>>,
    start: usize,
    location: Option<(u64, u64, u64)>,
}
#[pymethods]
impl Strings {
    #[new]
    fn new(config: Config, dialect: Format, imports: ImportConfig, header: bool) -> PyResult<Self> {
        let scan = Scanner::new(limits(config), dialect_config(dialect), vec![]).map_err(error)?;
        Ok(Self {
            pass: Pass::positional(scan, import_config(imports, vec![])?, header).map_err(error)?,
            block: None,
            start: 0,
            location: None,
        })
    }
    #[getter]
    fn at_limit(&self) -> bool {
        self.pass.at_limit()
    }
    fn progress(&self) -> (u64, u64, u64, u64, u64, u64) {
        let p = &self.pass;
        (
            p.processed,
            p.totals.rows,
            0,
            p.comments,
            p.skipped_header,
            p.blanks,
        )
    }
    #[getter]
    fn location(&self) -> Option<(u64, u64, u64)> {
        self.location
    }
    fn feed(&mut self, block: Py<PyBytes>) {
        self.block = Some(block);
        self.start = 0;
    }
    fn __iter__(slf: PyRef<'_, Self>) -> PyRef<'_, Self> {
        slf
    }
    // Iterate just the current immutable block. Only the Python generator
    // may acquire the next block, and only on a new request for a row.
    fn __next__<'py>(&mut self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyList>>> {
        let Some(block) = &self.block else {
            return Ok(None);
        };
        let input = block.as_bytes(py);
        let mut rest = &input[self.start..];
        let pass = &mut self.pass;
        let header = pass.needs_header();
        if !pass
            .advance_fields(&mut rest, input.is_empty())
            .map_err(error)?
        {
            self.block = None;
            return Ok(None);
        }
        self.start = input.len() - rest.len();
        if !header {
            let (start, end) = pass.position();
            self.location = Some((pass.totals.rows - 1, start, end));
        }
        PyList::new(py, (0..pass.scan.width()).map(|i| pass.scan.text(i))).map(Some)
    }
}
#[pyfunction]
fn positional_bytes(config: Config) -> PyResult<usize> {
    limits(config).workspace(1, 0).map_err(error)
}
type Guess = (u8, usize, usize, Option<u8>, Option<u8>);
#[pyfunction]
fn sniff(sample: &[u8]) -> PyResult<Vec<Guess>> {
    Ok(csv::sniff(sample)
        .map_err(error)?
        .into_iter()
        .map(|s| (s.delimiter, s.records, s.width, s.quote, s.escape))
        .collect())
}

#[pymodule]
fn _csv_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    records::register(m)?;
    m.add_function(wrap_pyfunction!(estimate, m)?)?;
    m.add_function(wrap_pyfunction!(unsupported, m)?)?;
    m.add_class::<RowIterator>()?;
    m.add_class::<Strings>()?;
    m.add_function(wrap_pyfunction!(positional_bytes, m)?)?;
    m.add_function(wrap_pyfunction!(sniff, m)?)?;
    m.add_class::<Cursor>()
}
