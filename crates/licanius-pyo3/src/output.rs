//! Copy validated values into fresh normalized output under an accounted byte ceiling.
//!
//! This is the native form of the Python `Builder` in `licanius_api._output`. Both
//! apply the same deterministic cost model, so a ceiling trips at the same record.

use pyo3::exceptions::{PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyBytes, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple, PyType};

const LIST_BASE: u64 = 64;
const LIST_ITEM: u64 = 8;
const DICT_BASE: u64 = 64;
const DICT_FIELD: u64 = 48;
const SMALL_SCALAR: u64 = 32;
const TEMPORAL: u64 = 64;
const DECIMAL: u64 = 128;
const TEXT_BASE: u64 = 64;

/// One value position of the output plan.
enum Node<'py> {
    Scalar,
    List(Box<Node<'py>>),
    Struct(Vec<Field<'py>>),
}

struct Field<'py> {
    wire: Bound<'py, PyString>,
    out: Bound<'py, PyString>,
    cost: u64,
    node: Node<'py>,
}

/// The ceiling was crossed; the caller raises its own limit error.
struct Exceeded;

enum Failure {
    Exceeded(Exceeded),
    Python(PyErr),
}

impl From<PyErr> for Failure {
    fn from(error: PyErr) -> Self {
        Self::Python(error)
    }
}

struct Budget {
    limit: u64,
    used: u64,
}

impl Budget {
    fn charge(&mut self, size: u64) -> Result<(), Failure> {
        let used = self.used.saturating_add(size);
        if used > self.limit {
            return Err(Failure::Exceeded(Exceeded));
        }
        self.used = used;
        Ok(())
    }
}

/// Parse `None` (scalar), `("list", item)` or `("struct", ((wire, out, node), ...))`.
fn parse<'py>(plan: &Bound<'py, PyAny>, depth: usize) -> PyResult<Node<'py>> {
    if depth > 256 {
        return Err(PyValueError::new_err("output plan is too deep"));
    }
    if plan.is_none() {
        return Ok(Node::Scalar);
    }
    let tuple = plan.cast::<PyTuple>()?;
    if tuple.len() != 2 {
        return Err(PyValueError::new_err("invalid output plan"));
    }
    let kind = tuple.get_item(0)?;
    let kind = kind.cast::<PyString>()?.to_str()?.to_owned();
    let body = tuple.get_item(1)?;
    match kind.as_str() {
        "list" => Ok(Node::List(Box::new(parse(&body, depth + 1)?))),
        "struct" => {
            let entries = body.cast::<PyTuple>()?;
            let mut fields = Vec::with_capacity(entries.len());
            for entry in entries.iter() {
                let entry = entry.cast::<PyTuple>()?;
                if entry.len() != 3 {
                    return Err(PyValueError::new_err("invalid output plan field"));
                }
                let wire = entry.get_item(0)?.cast_into::<PyString>()?;
                let out = entry.get_item(1)?.cast_into::<PyString>()?;
                let key_bytes = out.to_str()?.len() as u64;
                fields.push(Field {
                    wire,
                    out,
                    cost: DICT_FIELD + key_bytes,
                    node: parse(&entry.get_item(2)?, depth + 1)?,
                });
            }
            Ok(Node::Struct(fields))
        }
        _ => Err(PyValueError::new_err("invalid output plan kind")),
    }
}

fn text_bytes(value: &Bound<'_, PyString>) -> PyResult<u64> {
    match value.to_str() {
        Ok(text) => Ok(text.len() as u64),
        // Lone surrogates have no UTF-8 form; count them as the Python model does.
        Err(_) => {
            let encoded = value.call_method1("encode", ("utf-8", "surrogatepass"))?;
            Ok(encoded.cast::<PyBytes>()?.as_bytes().len() as u64)
        }
    }
}

fn scalar_cost(value: &Bound<'_, PyAny>, decimal: &Bound<'_, PyType>) -> PyResult<u64> {
    if value.is_none()
        || value.is_exact_instance_of::<PyBool>()
        || value.is_exact_instance_of::<PyInt>()
        || value.is_exact_instance_of::<PyFloat>()
    {
        return Ok(SMALL_SCALAR);
    }
    if let Ok(text) = value.cast_exact::<PyString>() {
        return Ok(TEXT_BASE + text_bytes(text)?);
    }
    if let Ok(data) = value.cast_exact::<PyBytes>() {
        return Ok(TEXT_BASE + data.as_bytes().len() as u64);
    }
    if value.get_type().is(decimal) {
        return Ok(DECIMAL);
    }
    // Dates, times, durations, intervals and other exact temporal values.
    Ok(TEMPORAL)
}

struct Copier<'a, 'py> {
    budget: Budget,
    decimal: &'a Bound<'py, PyType>,
    /// False when the values are already fresh and keyed for output: charge them only.
    copy: bool,
}

impl<'py> Copier<'_, 'py> {
    fn value(
        &mut self,
        value: &Bound<'py, PyAny>,
        node: &Node<'py>,
    ) -> Result<Bound<'py, PyAny>, Failure> {
        if value.is_none() {
            self.budget.charge(SMALL_SCALAR)?;
            return Ok(value.clone());
        }
        match node {
            Node::Struct(fields) => Ok(self.structure(value, fields)?.into_any()),
            Node::List(item) => {
                let items = value
                    .cast_exact::<PyList>()
                    .map_err(|_| PyTypeError::new_err("normalized list value is not a list"))?;
                self.budget
                    .charge(LIST_BASE + LIST_ITEM * items.len() as u64)?;
                if !self.copy {
                    for (index, element) in items.iter().enumerate() {
                        let kept = self.value(&element, item)?;
                        if !kept.is(&element) {
                            items.set_item(index, kept)?;
                        }
                    }
                    return Ok(value.clone());
                }
                let output = PyList::empty(value.py());
                for element in items.iter() {
                    output.append(self.value(&element, item)?)?;
                }
                Ok(output.into_any())
            }
            Node::Scalar => {
                self.budget.charge(scalar_cost(value, self.decimal)?)?;
                Ok(value.clone())
            }
        }
    }

    fn structure(
        &mut self,
        value: &Bound<'py, PyAny>,
        fields: &[Field<'py>],
    ) -> Result<Bound<'py, PyDict>, Failure> {
        let record = value
            .cast_exact::<PyDict>()
            .map_err(|_| PyTypeError::new_err("normalized record is not a dict"))?;
        self.budget.charge(DICT_BASE)?;
        if !self.copy && record.len() == fields.len() {
            // Keep a record that holds exactly the plan's keys in declaration order.
            let start = self.budget.used;
            let mut kept_all = true;
            for ((key, item), field) in record.iter().zip(fields) {
                if !key.is(&field.wire) && !key.eq(&field.wire)? {
                    kept_all = false;
                    break;
                }
                self.budget.charge(field.cost)?;
                let kept = self.value(&item, &field.node)?;
                if !kept.is(&item) {
                    record.set_item(&key, kept)?;
                }
            }
            if kept_all {
                return Ok(record.clone());
            }
            self.budget.used = start;
        }
        let output = PyDict::new(value.py());
        for field in fields {
            self.budget.charge(field.cost)?;
            let item = record
                .get_item(&field.wire)?
                .ok_or_else(|| PyTypeError::new_err("normalized record is missing a field"))?;
            output.set_item(&field.out, self.value(&item, &field.node)?)?;
        }
        Ok(output)
    }
}

/// Copy one record (`single`) or a list of records under `limit` bytes, starting from `used`.
///
/// With `copy=False` the caller owns fresh values whose keys already match the
/// plan's output names: they are charged and returned without copying. A
/// record with other keys is still copied. `sources` names the input records
/// for a flat plan: an output record that is its own input record is copied.
///
/// Returns `(output, used)`, or `None` when the ceiling is crossed.
#[pyfunction]
#[pyo3(signature = (values, plan, limit, used, decimal, single, copy=true, sources=None))]
#[allow(clippy::too_many_arguments)]
pub fn build_output<'py>(
    values: &Bound<'py, PyAny>,
    plan: &Bound<'py, PyAny>,
    limit: u64,
    used: u64,
    decimal: &Bound<'py, PyType>,
    single: bool,
    copy: bool,
    sources: Option<&Bound<'py, PyList>>,
) -> PyResult<Option<(Bound<'py, PyAny>, u64)>> {
    let node = parse(plan, 0)?;
    let Node::Struct(fields) = &node else {
        return Err(PyValueError::new_err("output plan root must be a struct"));
    };
    let mut copier = Copier {
        budget: Budget { limit, used },
        decimal,
        copy,
    };
    let built = if single {
        copier.structure(values, fields).map(Bound::into_any)
    } else {
        (|| {
            let rows = values
                .cast_exact::<PyList>()
                .map_err(|_| PyTypeError::new_err("normalized rows are not a list"))?;
            copier
                .budget
                .charge(LIST_BASE + LIST_ITEM * rows.len() as u64)?;
            if !copier.copy {
                if sources.is_some_and(|sources| sources.len() != rows.len()) {
                    return Err(
                        PyValueError::new_err("sources differ in length from the rows").into(),
                    );
                }
                // A new list: the kernel can return the caller's own list.
                let output = PyList::empty(values.py());
                let mut originals = sources.map(|sources| sources.iter());
                for row in rows.iter() {
                    // A record the kernel passed through unchanged is the caller's own: copy it.
                    let shared = match originals.as_mut().and_then(Iterator::next) {
                        Some(original) => original.is(&row),
                        None => false,
                    };
                    copier.copy = shared;
                    let kept = copier.structure(&row, fields);
                    copier.copy = false;
                    output.append(kept?)?;
                }
                return Ok(output.into_any());
            }
            let output = PyList::empty(values.py());
            for row in rows.iter() {
                output.append(copier.structure(&row, fields)?)?;
            }
            Ok(output.into_any())
        })()
    };
    match built {
        Ok(output) => Ok(Some((output, copier.budget.used))),
        Err(Failure::Exceeded(Exceeded)) => Ok(None),
        Err(Failure::Python(error)) => Err(error),
    }
}
