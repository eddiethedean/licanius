//! Python scalar boxing and normalized-row assembly.
use crate::row_engine as licanius_core;

use std::cell::{Cell, RefCell};

use licanius_core::ScalarValue;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyList, PyString};

use super::nested::Output;
use super::reader::JsonReader;
use super::schema::OutputValue;

const CACHED_TEXT_BYTES: usize = 32;

// The accounted output sizes of `licanius_api._output`. Native charging omits
// key bytes, which depend on the requested names, so it never exceeds the
// exact charge made when the result is copied for the caller.
const LIST_BASE: usize = 64;
const LIST_ITEM: usize = 8;
const DICT_BASE: usize = 64;
const DICT_FIELD: usize = 48;
const SMALL_SCALAR: usize = 32;
const TEMPORAL: usize = 64;
const DECIMAL: usize = 128;
const TEXT_BASE: usize = 64;

/// A running least-output charge, checked against `max_output_bytes` as the
/// output grows so a large result stops before it is fully built.
pub(super) struct OutputCharge {
    used: Cell<usize>,
    limit: Option<usize>,
}

impl OutputCharge {
    pub(super) fn new(limit: Option<usize>) -> Self {
        Self {
            used: Cell::new(0),
            limit,
        }
    }

    #[inline(always)]
    fn add(&self, bytes: usize) {
        if self.limit.is_some() {
            self.used.set(self.used.get().saturating_add(bytes));
        }
    }

    #[inline(always)]
    pub(super) fn exceeded(&self) -> bool {
        self.limit.is_some_and(|limit| self.used.get() > limit)
    }

    // Limit failures are provisional until the document is complete. Stop
    // building immediately but allow syntax errors and findings to win.
    pub(super) fn finish(&self, py: Python<'_>) -> PyResult<()> {
        if let Some(limit) = self.limit
            && self.used.get() > limit
        {
            return Err(crate::errors::InputLimit::OutputBytes.exceeded(py, limit));
        }
        Ok(())
    }
}

#[inline(always)]
fn leaf_cost(value: &OutputValue<'_>) -> usize {
    match value {
        OutputValue::Null | OutputValue::Scalar(_) => SMALL_SCALAR,
        OutputValue::Text(text) => TEXT_BASE + text.len(),
        OutputValue::Rich(licanius_core::text_conversion::RichValue::Decimal { .. }) => DECIMAL,
        OutputValue::Rich(_) => TEMPORAL,
    }
}

struct CachedText {
    bytes: [u8; CACHED_TEXT_BYTES],
    len: usize,
    value: Py<PyAny>,
}

#[derive(Default)]
pub(super) struct OutputTextCache {
    entries: [Option<CachedText>; 2],
    misses: u8,
}

impl OutputTextCache {
    fn box_text(&mut self, py: Python<'_>, text: &str) -> PyResult<Py<PyAny>> {
        const MISS_LIMIT: u8 = 8;
        let bytes = text.as_bytes();
        if bytes.len() <= CACHED_TEXT_BYTES && self.misses < MISS_LIMIT {
            for entry in self.entries.iter().flatten() {
                if entry.bytes[..entry.len] == *bytes {
                    self.misses = 0;
                    return Ok(entry.value.clone_ref(py));
                }
            }
            self.misses += 1;
            let value = PyString::from_bytes(py, bytes)?.into_any().unbind();
            // Stop caching on high-cardinality input. Retained rows own
            // their references independently of these two entries.
            if self.misses == MISS_LIMIT {
                self.entries = [None, None];
            } else {
                let mut buffer = [0; CACHED_TEXT_BYTES];
                buffer[..bytes.len()].copy_from_slice(bytes);
                self.entries[1] = self.entries[0].replace(CachedText {
                    bytes: buffer,
                    len: bytes.len(),
                    value: value.clone_ref(py),
                });
            }
            Ok(value)
        } else {
            Ok(PyString::from_bytes(py, bytes)?.into_any().unbind())
        }
    }
}

pub(super) const BASE_TEXT_SLOTS: usize = 8;
pub(super) const LARGE_TEXT_SLOTS: usize = 64;
const TEXT_MISS_LIMIT: u8 = 24;
const FLOAT_MISS_LIMIT: u8 = 8;

/// Per-call reuse of immutable output scalars. Cached references belong to
/// the builder and each published value has its own reference from its row.
pub(super) struct NestedOutputCache<const SLOTS: usize> {
    text: [RefCell<Option<CachedText>>; SLOTS],
    // Buckets bound scratch independently of schema size. Sharing a bucket
    // only affects how often we attempt reuse.
    misses: [Cell<u8>; 32],
    last_float: Cell<Option<(u64, Py<PyAny>)>>,
    float_misses: Cell<u8>,
}

impl<const SLOTS: usize> NestedOutputCache<SLOTS> {
    pub(super) fn new() -> Self {
        Self {
            text: std::array::from_fn(|_| RefCell::new(None)),
            misses: std::array::from_fn(|_| Cell::new(0)),
            last_float: Cell::new(None),
            float_misses: Cell::new(0),
        }
    }

    pub(super) fn discard(&self) {
        self.discard_text();
        self.last_float.set(None);
    }

    fn discard_text(&self) {
        for slot in &self.text {
            *slot.borrow_mut() = None;
        }
    }

    #[inline(always)]
    pub(super) fn text<'py>(
        &self,
        py: Python<'py>,
        index: usize,
        bytes: &[u8],
    ) -> PyResult<Bound<'py, PyAny>> {
        let misses = &self.misses[index % self.misses.len()];
        let streak = misses.get();
        if bytes.len() > CACHED_TEXT_BYTES || streak >= TEXT_MISS_LIMIT {
            return PyString::from_bytes(py, bytes).map(Bound::into_any);
        }
        // This fingerprint chooses a slot only. Full byte equality is checked.
        let mut fingerprint = bytes.len() as u64;
        for chunk in [bytes.first_chunk::<4>(), bytes.last_chunk::<4>()]
            .into_iter()
            .flatten()
        {
            fingerprint = (fingerprint << 32) ^ u64::from(u32::from_le_bytes(*chunk));
        }
        fingerprint ^= fingerprint >> 33;
        fingerprint = fingerprint.wrapping_mul(0xff51_afd7_ed55_8ccd);
        let bucket = (fingerprint >> (u64::BITS - SLOTS.trailing_zeros())) as usize;
        // Spread fields with similar text across the small default cache.
        let slot = &self.text[(bucket + index) % SLOTS];
        let cached = slot
            .borrow()
            .as_ref()
            .filter(|entry| entry.bytes[..entry.len] == *bytes)
            .map(|entry| entry.value.bind(py).clone());
        let (value, hit) = if let Some(value) = cached {
            (value, true)
        } else {
            let value = PyString::from_bytes(py, bytes)?.into_any();
            let mut buffer = [0; CACHED_TEXT_BYTES];
            buffer[..bytes.len()].copy_from_slice(bytes);
            *slot.borrow_mut() = Some(CachedText {
                bytes: buffer,
                len: bytes.len(),
                value: value.clone().unbind(),
            });
            (value, false)
        };
        if hit {
            if streak != 0 {
                misses.set(0);
            }
        } else {
            misses.set(streak + 1);
        }
        Ok(value)
    }

    #[inline(always)]
    pub(super) fn float<'py>(&self, py: Python<'py>, value: f64) -> PyResult<Bound<'py, PyAny>> {
        let misses = self.float_misses.get();
        if misses >= FLOAT_MISS_LIMIT {
            return box_scalar(py, ScalarValue::Float(value)).map(|value| value.into_bound(py));
        }
        // Signed zeros have equal numeric values but distinct output bits.
        let bits = value.to_bits();
        if let Some((cached_bits, cached)) = self.last_float.take()
            && cached_bits == bits
        {
            let value = cached.bind(py).clone();
            self.last_float.set(Some((cached_bits, cached)));
            self.float_misses.set(0);
            return Ok(value);
        }
        let boxed = box_scalar(py, ScalarValue::Float(value))?;
        self.float_misses.set(misses + 1);
        if misses + 1 < FLOAT_MISS_LIMIT {
            self.last_float.set(Some((bits, boxed.clone_ref(py))));
        }
        Ok(boxed.into_bound(py))
    }
}

pub(super) struct JsonOutputBuilder<'py> {
    py: Python<'py>,
    rows: Option<Bound<'py, PyList>>,
    values: Vec<Option<Py<PyAny>>>,
    cache: OutputTextCache,
    charge: OutputCharge,
}

impl<'py> JsonOutputBuilder<'py> {
    pub(super) fn planned_bytes(fields: usize) -> Option<usize> {
        size_of::<OutputTextCache>()
            .checked_add(fields.checked_mul(size_of::<Option<Py<PyAny>>>())?)
    }

    pub(super) fn scratch_bytes(&self) -> usize {
        size_of::<OutputTextCache>() + self.values.capacity() * size_of::<Option<Py<PyAny>>>()
    }

    pub(super) fn new(
        py: Python<'py>,
        fields: usize,
        max_output_bytes: Option<usize>,
    ) -> Result<Self, std::collections::TryReserveError> {
        let mut values = Vec::new();
        values.try_reserve_exact(fields)?;
        values.resize_with(fields, || None);
        let charge = OutputCharge::new(max_output_bytes);
        charge.add(LIST_BASE);
        Ok(Self {
            py,
            rows: Some(PyList::empty(py)),
            values,
            cache: OutputTextCache::default(),
            charge,
        })
    }

    pub(super) fn stage(&mut self, index: usize, value: OutputValue<'_>) -> PyResult<()> {
        self.charge.add(leaf_cost(&value));
        if self.charge.exceeded() {
            self.discard();
            return Ok(());
        }
        let slot = self
            .values
            .get_mut(index)
            .ok_or_else(|| crate::errors::internal_error("invalid JSON output field"))?;
        *slot = Some(match value {
            OutputValue::Null => self.py.None(),
            OutputValue::Text(text) => self.cache.box_text(self.py, text)?,
            OutputValue::Scalar(value) => box_scalar(self.py, value)?,
            OutputValue::Rich(value) => crate::rich_text::box_rich(self.py, value)?.unbind(),
        });
        Ok(())
    }

    pub(super) fn append_row(&mut self, field_keys: &[Py<PyString>]) -> PyResult<()> {
        self.charge
            .add(DICT_BASE + DICT_FIELD * field_keys.len() + LIST_ITEM);
        if self.charge.exceeded() {
            self.discard();
            return Ok(());
        }
        let rows = self
            .rows
            .as_ref()
            .ok_or_else(|| crate::errors::internal_error("JSON output was discarded"))?;
        let dictionary = PyDict::new(self.py);
        for (key, value) in field_keys.iter().zip(&mut self.values) {
            let value = value.take().ok_or_else(|| {
                crate::errors::internal_error("valid JSON row is missing an output field")
            })?;
            dictionary.set_item(key.bind(self.py), value.bind(self.py))?;
        }
        rows.append(dictionary)
    }

    pub(super) fn discard(&mut self) {
        self.rows = None;
        self.values.fill_with(|| None);
        self.cache = OutputTextCache::default();
    }

    pub(super) fn into_rows(self) -> PyResult<Option<Py<PyList>>> {
        self.charge.finish(self.py)?;
        Ok(self.rows.map(Bound::unbind))
    }
}

pub(super) fn box_scalar(py: Python<'_>, value: ScalarValue) -> PyResult<Py<PyAny>> {
    match value {
        ScalarValue::Unsigned(value) => value
            .into_pyobject(py)
            .map(Bound::into_any)
            .map(Bound::unbind)
            .map_err(Into::into),
        ScalarValue::Signed(value) => value
            .into_pyobject(py)
            .map(Bound::into_any)
            .map(Bound::unbind)
            .map_err(Into::into),
        ScalarValue::Float(value) => value
            .into_pyobject(py)
            .map(Bound::into_any)
            .map(Bound::unbind)
            .map_err(Into::into),
        ScalarValue::Boolean(value) => Ok(pyo3::types::PyBool::new(py, value)
            .to_owned()
            .into_any()
            .unbind()),
    }
}
pub(super) struct PythonOutput<'py, 'schema, const SLOTS: usize>(
    pub(super) Python<'py>,
    pub(super) &'schema [Py<PyString>],
    pub(super) NestedOutputCache<SLOTS>,
    pub(super) OutputCharge,
);

impl<const SLOTS: usize> PythonOutput<'_, '_, SLOTS> {
    /// Charge the result list itself.
    pub(super) fn start(&self) {
        self.3.add(LIST_BASE);
    }
}

impl<'py, const SLOTS: usize> Output for PythonOutput<'py, '_, SLOTS> {
    const MATCH_ORDERED_PREFIXES: bool = true;
    type Value = Bound<'py, PyAny>;
    type Object = Bound<'py, PyDict>;
    type List = Bound<'py, PyList>;
    type Error = PyErr;

    fn exceeded(&self) -> bool {
        self.3.exceeded()
    }

    fn object(&self) -> Self::Object {
        // Checked at the next fallible step.
        self.3.add(DICT_BASE);
        PyDict::new(self.0)
    }

    fn list(&self) -> Self::List {
        self.3.add(LIST_BASE);
        PyList::empty(self.0)
    }

    fn object_value(&self, object: Self::Object) -> Self::Value {
        object.into_any()
    }

    fn list_value(&self, list: Self::List) -> Self::Value {
        list.into_any()
    }

    fn append(&self, list: &Self::List, value: Self::Value) -> PyResult<()> {
        self.3.add(LIST_ITEM);
        if self.3.exceeded() {
            return Ok(());
        }
        list.append(value)
    }

    #[inline(always)]
    fn set(&self, object: &Self::Object, name_id: u32, value: Self::Value) -> PyResult<()> {
        self.3.add(DICT_FIELD);
        if self.3.exceeded() {
            return Ok(());
        }
        object.set_item(self.1[name_id as usize].bind(self.0), value)
    }

    #[inline(always)]
    fn leaf(&self, index: usize, leaf: OutputValue<'_>) -> PyResult<Self::Value> {
        self.3.add(leaf_cost(&leaf));
        if self.3.exceeded() {
            return Ok(self.0.None().into_bound(self.0));
        }
        match leaf {
            OutputValue::Null => Ok(self.0.None().into_bound(self.0)),
            OutputValue::Rich(value) => crate::rich_text::box_rich(self.0, value),
            OutputValue::Text(text) => self.2.text(self.0, index, text.as_bytes()),
            OutputValue::Scalar(ScalarValue::Float(value)) => self.2.float(self.0, value),
            OutputValue::Scalar(value) => {
                box_scalar(self.0, value).map(|value| value.into_bound(self.0))
            }
        }
    }

    #[cold]
    fn decoded_text(&self, index: usize, bytes: &[u8]) -> PyResult<Option<Self::Value>> {
        self.3.add(TEXT_BASE + bytes.len());
        self.2.text(self.0, index, bytes).map(Some)
    }

    #[inline(always)]
    fn plain_text<F: FnMut() -> bool>(
        &self,
        index: usize,
        reader: &mut JsonReader<'_, F>,
        nonempty: bool,
    ) -> PyResult<Option<Self::Value>> {
        // Full cache hits equal previously validated bytes. Misses require a strict
        // UTF-8 decode. On malformed input, defer to the scalar error path for offsets.
        reader.try_decode_plain(nonempty, |bytes| match self.2.text(self.0, index, bytes) {
            Ok(value) => {
                self.3.add(TEXT_BASE + bytes.len());
                Ok(Some(value))
            }
            Err(error)
                if error.is_instance_of::<pyo3::exceptions::PyUnicodeDecodeError>(self.0) =>
            {
                Ok(None)
            }
            Err(error) => Err(error),
        })
    }

    fn order(
        &self,
        object: &Self::Object,
        fields: &[licanius_core::nested::Field],
    ) -> PyResult<()> {
        // This unpublished dictionary owns exact string keys. Moving the
        // entries in place preserves declaration order without a second tree.
        for field in fields {
            let key = self.1[field.name_id as usize].bind(self.0);
            let value = object
                .get_item(key)?
                .ok_or_else(|| crate::errors::internal_error("missing normalized JSON field"))?;
            object.del_item(key)?;
            object.set_item(key, value)?;
        }
        Ok(())
    }

    fn discard(&self) {
        self.2.discard();
    }
}
