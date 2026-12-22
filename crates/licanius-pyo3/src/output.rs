//! Copy validated values into fresh normalized output under an accounted byte ceiling.
//!
//! This is the native form of the Python `Builder` in `licanius_api._output`. Both
//! apply the same deterministic cost model, so a ceiling trips at the same record.

use licanius_engine::text_conversion::{HostConverted, RichValue};
use pyo3::exceptions::{PyMemoryError, PyTypeError, PyValueError};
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
const SHARED_KEYS_INITIAL_ROWS: usize = 32;

#[cfg(not(Py_GIL_DISABLED))]
#[allow(unsafe_code)]
mod copies;

// CPython 3.13 on Milan copies an ordinary one-entry table faster than a
// split table. Limit the extra output storage to the measured size range.
#[cfg(all(
    target_os = "linux",
    target_env = "gnu",
    target_arch = "x86_64",
    not(Py_GIL_DISABLED)
))]
mod milan {
    use std::arch::x86_64::__cpuid;
    use std::sync::LazyLock;

    fn matches_cpu(vendor: [u32; 3], signature: u32) -> bool {
        // CPUID.0 returns the vendor in EBX, EDX, ECX order. In CPUID.1
        // compare extended and base family/model, ignoring the stepping.
        vendor == [*b"Auth", *b"enti", *b"cAMD"].map(u32::from_le_bytes)
            && signature & 0x0fff_0ff0 == 0x00a0_0f10
    }

    static DETECTED: LazyLock<bool> = LazyLock::new(|| {
        let id = __cpuid(0);
        id.eax >= 1 && matches_cpu([id.ebx, id.edx, id.ecx], __cpuid(1).eax)
    });

    pub(super) fn prefer_ordinary(py: super::Python<'_>, count: usize) -> bool {
        *DETECTED && ordinary_range(count, py.version_info() == (3, 13))
    }

    fn ordinary_range(count: usize, python_313: bool) -> bool {
        python_313 && (16_384..=65_536).contains(&count)
    }

    #[test]
    fn ordinary_layout_is_bounded_to_the_measured_range() {
        assert!(!ordinary_range(16_383, true));
        assert!(ordinary_range(16_384, true));
        assert!(ordinary_range(65_536, true));
        assert!(!ordinary_range(65_537, true));
        assert!(!ordinary_range(65_536, false));
    }

    #[test]
    fn only_amd_family_19h_model_01h_matches() {
        let amd = [0x6874_7541, 0x6974_6e65, 0x444d_4163];
        assert!(matches_cpu(amd, 0x00a0_0f11));
        assert!(matches_cpu(amd, 0x00a0_0f1f));
        assert!(!matches_cpu(amd, 0x00a1_0f11));
        assert!(!matches_cpu(amd, 0x00b0_0f11));
        assert!(!matches_cpu(amd, 0x00a0_0f21));
        assert!(!matches_cpu([0; 3], 0x00a0_0f11));
    }
}

/// Select the dictionary layout once per uniform output. Small outputs
/// avoid the cost of constructing a class to share keys across instances.
#[inline]
fn use_shared_record_keys(py: Python<'_>, count: usize) -> bool {
    if cfg!(all(
        target_os = "linux",
        target_arch = "x86_64",
        not(Py_GIL_DISABLED)
    )) {
        #[cfg(all(
            target_os = "linux",
            target_env = "gnu",
            target_arch = "x86_64",
            not(Py_GIL_DISABLED)
        ))]
        if milan::prefer_ordinary(py, count) {
            return false;
        }
        return count >= 16_384;
    }
    if count >= 8192 {
        return true;
    }
    if cfg!(all(
        target_os = "macos",
        target_arch = "aarch64",
        not(Py_GIL_DISABLED)
    )) && count >= 4096
    {
        let version = py.version_info();
        return (version.major, version.minor) == (3, 11);
    }
    false
}

pub enum RepeatedRows {
    Complete(Py<PyList>),
    Mismatch(usize),
    Unavailable,
}

/// Charge a uniform list before allocating. With a source, the caller has
/// checked at least the initial template rows and extension must confirm
/// every subsequent occurrence. Otherwise the entire list is validated.
pub fn repeat_flat_record<'py>(
    key: &Bound<'py, PyString>,
    value: &Bound<'py, PyAny>,
    count: usize,
    limit: u64,
    source: Option<&Bound<'py, PyList>>,
) -> PyResult<RepeatedRows> {
    if (cfg!(Py_GIL_DISABLED) && source.is_some())
        || count < 1024
        || !(value.is_none()
            || value.is_exact_instance_of::<PyInt>()
            || value.is_exact_instance_of::<PyBool>()
            || value.is_exact_instance_of::<PyFloat>())
    {
        return Ok(RepeatedRows::Unavailable);
    }
    let bytes = LIST_ITEM + DICT_BASE + DICT_FIELD + SMALL_SCALAR + key.to_str()?.len() as u64;
    if bytes
        .checked_mul(count as u64)
        .and_then(|n| n.checked_add(LIST_BASE))
        .is_none_or(|n| n > limit)
    {
        return Ok(RepeatedRows::Unavailable);
    }
    let py = value.py();
    let output = if cfg!(Py_GIL_DISABLED) {
        private_list(py, count)?
    } else {
        PyList::empty(py)
    };
    let shared = use_shared_record_keys(py, count);
    let (template, start) = if shared {
        // Let CPython size the shared layout before inserting the sole key.
        // Inserting it on the first instance can leave an extra value slot
        // in every subsequent copy. All instances contribute actual output.
        let row_type = py
            .get_type::<PyType>()
            .call1(("_NormalizedRow", (), PyDict::new(py)))?
            .cast_into_exact::<PyType>()?;
        for index in 0..SHARED_KEYS_INITIAL_ROWS {
            let row = instance_dict(&row_type)?;
            if cfg!(Py_GIL_DISABLED) {
                output.set_item(index, row)?;
            } else {
                output.append(row)?;
            }
        }
        for index in 0..SHARED_KEYS_INITIAL_ROWS {
            output
                .get_item(index)?
                .cast_into_exact::<PyDict>()?
                .set_item(key, value)?;
        }
        (
            output
                .get_item(SHARED_KEYS_INITIAL_ROWS - 1)?
                .cast_into_exact::<PyDict>()?,
            SHARED_KEYS_INITIAL_ROWS,
        )
    } else {
        let template = PyDict::new(py);
        template.set_item(key, value)?;
        (template, 0)
    };
    #[cfg(not(Py_GIL_DISABLED))]
    {
        if let Some(index) = copies::extend(&output, &template, count - start, source, key, value)?
        {
            return Ok(RepeatedRows::Mismatch(index));
        }
        copies::distribute_tail(&output, shared)?;
    }
    #[cfg(Py_GIL_DISABLED)]
    for index in start..count {
        if index.is_multiple_of(1024) {
            py.check_signals()?;
        }
        output.set_item(index, template.copy()?)?;
    }
    Ok(RepeatedRows::Complete(output.unbind()))
}

fn instance_dict<'py>(row_type: &Bound<'py, PyType>) -> PyResult<Bound<'py, PyDict>> {
    Ok(row_type
        .call0()?
        .getattr(pyo3::intern!(row_type.py(), "__dict__"))?
        .cast_into_exact::<PyDict>()?)
}

#[allow(unsafe_code)]
fn private_list(py: Python<'_>, length: usize) -> PyResult<Bound<'_, PyList>> {
    let length = ffi::Py_ssize_t::try_from(length)
        .map_err(|_| PyMemoryError::new_err("normalized output list is too large"))?;
    // SAFETY: The caller initializes all slots before handing off the list.
    // On error CPython can drop populated slots and ignore null slots.
    unsafe { Bound::from_owned_ptr_or_err(py, ffi::PyList_New(length)) }?
        .cast_into::<PyList>()
        .map_err(Into::into)
}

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

/// Measure one list slot and its validated scalar before boxing a conversion.
pub fn scalar_list_item_cost<'py>(
    decimal: &Bound<'py, PyType>,
) -> impl Fn(&Bound<'py, PyAny>, Option<&HostConverted>, Option<u64>) -> PyResult<u64> + 'py {
    let types = Types::new(decimal.py(), decimal);
    move |value, replacement, text_size| {
        let bytes = match replacement {
            Some(HostConverted::Scalar(_)) => SMALL_SCALAR,
            Some(HostConverted::Rich(RichValue::Decimal { .. })) => DECIMAL,
            Some(HostConverted::Rich(RichValue::Date(_) | RichValue::Timestamp { .. })) => TEMPORAL,
            None => types.scalar_cost_with(value, |text| match text_size {
                Some(bytes) => Ok(bytes),
                None => crate::text::validated_utf8_bytes(text),
            })?,
        };
        Ok(LIST_ITEM + bytes)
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
        self.scalar_cost_with(value, text_bytes)
    }

    fn scalar_cost_with(
        &self,
        value: &Bound<'_, PyAny>,
        text_size: impl FnOnce(&Bound<'_, PyString>) -> PyResult<u64>,
    ) -> PyResult<u64> {
        if value.is_none() {
            return Ok(SMALL_SCALAR);
        }
        let kind = value.get_type_ptr();
        if kind == self.int || kind == self.float || kind == self.boolean {
            return Ok(SMALL_SCALAR);
        }
        if kind == self.text {
            return Ok(TEXT_BASE + text_size(value.cast_exact::<PyString>()?)?);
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
        // Strict list normalization can also supply a caller's dictionary.
        // Keep the dict locked for the entire borrowed traversal.
        pyo3::sync::critical_section::with_critical_section(record, || {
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
        })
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

/// Build a short prefix using independent instance dictionaries. CPython
/// can share the key layout and size the values array for that layout.
/// All of these dictionaries become part of the result. Correctness does
/// not depend on whether the interpreter actually shares keys.
#[allow(unsafe_code)]
fn copy_prefix<'py>(
    rows: &Bound<'py, PyList>,
    output: &Bound<'py, PyList>,
    row_type: &Bound<'py, PyType>,
) -> PyResult<usize> {
    use pyo3::sync::critical_section::with_critical_section;
    // Allow the layout to settle before copying the last dictionary.
    const INITIAL: usize = SHARED_KEYS_INITIAL_ROWS;
    let len = rows.len();
    if len <= INITIAL {
        return Ok(0);
    }
    let mut iter = rows.try_iter()?;
    for index in 0..INITIAL {
        let Some(row) = iter.next().transpose()? else {
            return Ok(index);
        };
        let row = row.cast_exact::<PyDict>()?;
        if row.len() != 1 {
            return Ok(index);
        }
        let Some((key, value)) = row.iter().next() else {
            return Ok(index);
        };
        let item = instance_dict(row_type)?;
        item.set_item(key, value)?;
        output.set_item(index, item)?;
    }
    let template = output.get_item(INITIAL - 1)?.cast_into_exact::<PyDict>()?;
    let Some((key, value)) = template.iter().next() else {
        return Ok(INITIAL);
    };
    // Only copy the template for identical single-field records. Return
    // the first differing index so the ordinary copier includes that row.
    let mut count = INITIAL;
    for row in iter {
        let row = row?.cast_into_exact::<PyDict>()?;
        let same = with_critical_section(&row, || {
            let mut pos = 0;
            let mut k = std::ptr::null_mut();
            let mut v = std::ptr::null_mut();
            // SAFETY: the exact dict is live and locked. We use the borrowed
            // pointers only for identity comparisons with live references.
            row.len() == 1
                && unsafe { ffi::PyDict_Next(row.as_ptr(), &mut pos, &mut k, &mut v) } != 0
                && k == key.as_ptr()
                && v == value.as_ptr()
        });
        if !same {
            break;
        }
        count += 1;
    }
    for index in INITIAL..count {
        output.set_item(index, template.copy()?)?;
    }
    Ok(count)
}

/// The flat converter returns either its own list in declaration order or
/// the input itself. Detach only the dictionaries it passed through. The
/// full output bound must have been checked before allocating any copies.
#[allow(unsafe_code)]
fn detach_records<'py>(
    rows: &Bound<'py, PyList>,
    sources: &Bound<'py, PyList>,
    row_type: Option<&Bound<'py, PyType>>,
) -> PyResult<Bound<'py, PyList>> {
    if rows.len() != sources.len() {
        return Err(PyValueError::new_err(
            "sources differ in length from the rows",
        ));
    }
    if rows.is(sources) {
        // A completely unchanged list belongs to the producer, even if empty.
        let length = rows.len();
        let output = private_list(rows.py(), length)?;
        let copied = if let Some(row_type) = row_type {
            copy_prefix(rows, &output, row_type)?
        } else {
            0
        };
        for index in copied..length {
            let row = rows.get_item(index)?;
            output.set_item(index, row.cast_exact::<PyDict>()?.copy()?)?;
        }
        return Ok(output);
    }
    // A distinct list is fresh staging owned by the converter. Replace
    // references in that list only. Never mutate an input dictionary.
    for index in 0..rows.len() {
        let i = index as ffi::Py_ssize_t;
        // SAFETY: both lists are held with Python attached. Only compare the
        // borrowed pointers, without invoking Python between reads.
        let shared = unsafe {
            ffi::PyList_GetItem(rows.as_ptr(), i) == ffi::PyList_GetItem(sources.as_ptr(), i)
        };
        if shared {
            let copy = rows.get_item(index)?.cast_into_exact::<PyDict>()?.copy()?;
            rows.set_item(index, copy)?;
        }
    }
    Ok(rows.clone())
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
/// `row_type` is a fresh empty class provided only for large unchanged
/// single-field batches. Its instance dictionaries can share keys after
/// the full output reservation fits.
///
/// Returns `(output, used)`, or `None` when the ceiling is crossed.
#[pyfunction]
#[pyo3(signature = (values, plan, limit, used, decimal, single, copy=true, sources=None, bound=None, row_type=None))]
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
    row_type: Option<&Bound<'py, PyType>>,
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
        {
            let output = match sources {
                Some(original) => detach_records(rows, original, row_type)?.into_any(),
                None => values.clone(),
            };
            return Ok(Some((output, most)));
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
            let copy_all = copier.copy;
            if !copy_all && sources.is_some_and(|sources| sources.len() != rows.len()) {
                return Err(PyValueError::new_err("sources differ in length from the rows").into());
            }
            let mut originals = sources.map(|sources| sources.iter());
            let flat = fields.iter().all(|field| {
                matches!(field.node, Node::Scalar) && (!copy_all || field.wire.is(&field.out))
            });
            // The list slots were charged above. Reserve the output references
            // fallibly, then charge each dictionary before allocating it.
            let mut output = Vec::new();
            output
                .try_reserve_exact(rows.len())
                .map_err(|_| PyMemoryError::new_err("could not reserve normalized output"))?;
            for row in rows.iter() {
                // Strict normalization owns no input records. A converter
                // can also pass through individual caller-owned records.
                copier.copy = copy_all
                    || originals
                        .as_mut()
                        .and_then(Iterator::next)
                        .is_some_and(|original| original.is(&row));
                if flat && let Some(cost) = copier.types.flat_record_cost(&row, fields) {
                    copier.budget.charge(cost)?;
                    let record = row.cast_into_exact::<PyDict>().map_err(PyErr::from)?;
                    output.push(if copier.copy { record.copy()? } else { record });
                } else {
                    output.push(copier.structure(&row, fields)?);
                }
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
