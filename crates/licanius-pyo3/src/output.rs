//! Copy validated values into fresh normalized output under an accounted byte ceiling.
//!
//! This is the native form of the Python `Builder` in `licanius_api._output`. Both
//! apply the same deterministic cost model, so a ceiling trips at the same record.

use pyo3::exceptions::{PyTypeError, PyValueError};
use pyo3::ffi;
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

/// The exact types the cost model names, compared by identity.
struct Types {
    int: *mut ffi::PyTypeObject,
    float: *mut ffi::PyTypeObject,
    boolean: *mut ffi::PyTypeObject,
    text: *mut ffi::PyTypeObject,
    bytes: *mut ffi::PyTypeObject,
    decimal: *mut ffi::PyTypeObject,
}

impl Types {
    fn new(py: Python<'_>, decimal: &Bound<'_, PyType>) -> Self {
        Self {
            int: py.get_type::<PyInt>().as_type_ptr(),
            float: py.get_type::<PyFloat>().as_type_ptr(),
            boolean: py.get_type::<PyBool>().as_type_ptr(),
            text: py.get_type::<PyString>().as_type_ptr(),
            bytes: py.get_type::<PyBytes>().as_type_ptr(),
            decimal: decimal.as_type_ptr(),
        }
    }

    fn scalar_cost(&self, value: &Bound<'_, PyAny>) -> PyResult<u64> {
        if value.is_none() {
            return Ok(SMALL_SCALAR);
        }
        let kind = value.get_type_ptr();
        if kind == self.int || kind == self.float || kind == self.boolean {
            return Ok(SMALL_SCALAR);
        }
        if kind == self.text {
            return Ok(TEXT_BASE + text_bytes(value.cast_exact::<PyString>()?)?);
        }
        if kind == self.bytes {
            return Ok(TEXT_BASE + value.cast_exact::<PyBytes>()?.as_bytes().len() as u64);
        }
        if kind == self.decimal {
            return Ok(DECIMAL);
        }
        // Dates, times, durations, intervals and other exact temporal values.
        Ok(TEMPORAL)
    }
}

impl Types {
    /// The cost of a borrowed scalar, or `None` for text without a UTF-8 form.
    ///
    /// # Safety
    ///
    /// `value` must be a live object, Python must be attached, and the caller
    /// must hold a reference that keeps it alive for the call.
    #[allow(unsafe_code)]
    unsafe fn raw_scalar_cost(&self, value: *mut ffi::PyObject) -> Option<u64> {
        // SAFETY: the caller guarantees a live object; reading its type is always valid.
        let kind = unsafe { ffi::Py_TYPE(value) };
        // SAFETY: Py_None returns the immortal None singleton without side effects.
        if value == unsafe { ffi::Py_None() }
            || kind == self.int
            || kind == self.float
            || kind == self.boolean
        {
            return Some(SMALL_SCALAR);
        }
        if kind == self.text {
            let mut size: ffi::Py_ssize_t = 0;
            // SAFETY: an exact str; the call caches and returns its UTF-8 form, or
            // fails with UnicodeEncodeError for lone surrogates.
            if unsafe { ffi::PyUnicode_AsUTF8AndSize(value, &mut size) }.is_null() {
                // SAFETY: Python is attached and the error was just raised by this call.
                unsafe { ffi::PyErr_Clear() };
                return None;
            }
            return Some(TEXT_BASE + size as u64);
        }
        if kind == self.bytes {
            // SAFETY: an exact bytes object; its size never fails.
            return Some(TEXT_BASE + unsafe { ffi::PyBytes_Size(value) } as u64);
        }
        if kind == self.decimal {
            return Some(DECIMAL);
        }
        Some(TEMPORAL)
    }

    /// The whole charge of a record of scalars keyed exactly as `fields`, in order.
    ///
    /// `None` sends the record through the general path, which reports the
    /// reason or charges what this one cannot, such as text with lone surrogates.
    /// The charges are all positive, so one charge of the total crosses the
    /// ceiling exactly when the per-value charges would.
    #[allow(unsafe_code)]
    fn flat_record_cost(&self, record: &Bound<'_, PyAny>, fields: &[Field<'_>]) -> Option<u64> {
        let record = record.cast_exact::<PyDict>().ok()?;
        if record.len() != fields.len() {
            return None;
        }
        let mut total = DICT_BASE;
        let mut position: ffi::Py_ssize_t = 0;
        for field in fields {
            let mut key = std::ptr::null_mut();
            let mut value = std::ptr::null_mut();
            // SAFETY: `record` is a live exact dict held by the caller and Python is
            // attached. The borrowed key and value stay valid because nothing below
            // runs Python code or changes the dict.
            if unsafe { ffi::PyDict_Next(record.as_ptr(), &mut position, &mut key, &mut value) }
                == 0
            {
                return None;
            }
            let wire = field.wire.as_ptr();
            // SAFETY: `key` is a live borrowed object; an exact str compared with an
            // exact str neither runs Python code nor raises.
            if key != wire
                && (unsafe { ffi::Py_TYPE(key) } != self.text
                    || unsafe { ffi::PyUnicode_Compare(key, wire) } != 0)
            {
                return None;
            }
            // SAFETY: `value` is a live object borrowed from the dict held above.
            total += field.cost + unsafe { self.raw_scalar_cost(value) }?;
        }
        Some(total)
    }
}

struct Copier {
    budget: Budget,
    types: Types,
    /// False when the values are already fresh and keyed for output: charge them only.
    copy: bool,
}

impl<'py> Copier {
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
                self.budget.charge(self.types.scalar_cost(value)?)?;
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
                if let Node::Scalar = field.node {
                    // A kept scalar is the record's own value.
                    self.budget.charge(self.types.scalar_cost(&item)?)?;
                    continue;
                }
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

/// Whether any output record is the input record at the same position.
#[allow(unsafe_code)]
fn shares_a_record(rows: &Bound<'_, PyList>, sources: &Bound<'_, PyList>) -> bool {
    if rows.is(sources) || rows.len() != sources.len() {
        return true;
    }
    (0..rows.len()).any(|index| {
        let index = index as ffi::Py_ssize_t;
        // SAFETY: both are live exact lists held by the caller and the index is in
        // range for both; PyList_GetItem returns borrowed references and nothing
        // here runs Python code, so the pointers are only compared.
        unsafe {
            ffi::PyList_GetItem(rows.as_ptr(), index)
                == ffi::PyList_GetItem(sources.as_ptr(), index)
        }
    })
}

/// Copy one record (`single`) or a list of records under `limit` bytes, starting from `used`.
///
/// With `copy=False` the caller owns fresh values whose keys already match the
/// plan's output names: they are charged and returned without copying. A
/// record with other keys is still copied. `sources` names the input records
/// for a flat plan: an output record that is its own input record is copied.
///
/// `bound` is the most one record can cost under this plan, given by the caller
/// only when every value position holds a validated scalar of a type that costs
/// at most a fixed amount. When the bound for every record fits under the
/// ceiling, fresh records are kept without visiting their values and the bound
/// is charged. Otherwise each value is charged exactly.
///
/// Returns `(output, used)`, or `None` when the ceiling is crossed.
#[pyfunction]
#[pyo3(signature = (values, plan, limit, used, decimal, single, copy=true, sources=None, bound=None))]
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
    bound: Option<u64>,
) -> PyResult<Option<(Bound<'py, PyAny>, u64)>> {
    if !copy
        && !single
        && let Some(bound) = bound
        && let Ok(rows) = values.cast_exact::<PyList>()
    {
        let count = rows.len() as u64;
        let most = bound
            .checked_add(LIST_ITEM)
            .and_then(|each| each.checked_mul(count))
            .and_then(|all| all.checked_add(LIST_BASE))
            .and_then(|all| all.checked_add(used));
        if let Some(most) = most
            && most <= limit
            && !sources.is_some_and(|sources| shares_a_record(rows, sources))
        {
            return Ok(Some((values.clone(), most)));
        }
    }
    let node = parse(plan, 0)?;
    let Node::Struct(fields) = &node else {
        return Err(PyValueError::new_err("output plan root must be a struct"));
    };
    let mut copier = Copier {
        budget: Budget { limit, used },
        types: Types::new(values.py(), decimal),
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
                let mut output = Vec::with_capacity(rows.len());
                let mut originals = sources.map(|sources| sources.iter());
                let flat = fields
                    .iter()
                    .all(|field| matches!(field.node, Node::Scalar));
                for row in rows.iter() {
                    // A record the kernel passed through unchanged is the caller's own: copy it.
                    let shared = match originals.as_mut().and_then(Iterator::next) {
                        Some(original) => original.is(&row),
                        None => false,
                    };
                    if flat
                        && !shared
                        && let Some(cost) = copier.types.flat_record_cost(&row, fields)
                    {
                        copier.budget.charge(cost)?;
                        output.push(row.cast_into_exact::<PyDict>().map_err(PyErr::from)?);
                        continue;
                    }
                    copier.copy = shared;
                    let kept = copier.structure(&row, fields);
                    copier.copy = false;
                    output.push(kept?);
                }
                return Ok(PyList::new(values.py(), output)?.into_any());
            }
            let mut output = Vec::with_capacity(rows.len());
            for row in rows.iter() {
                output.push(copier.structure(&row, fields)?);
            }
            Ok(PyList::new(values.py(), output)?.into_any())
        })()
    };
    match built {
        Ok(output) => Ok(Some((output, copier.budget.used))),
        Err(Failure::Exceeded(Exceeded)) => Ok(None),
        Err(Failure::Python(error)) => Err(error),
    }
}
