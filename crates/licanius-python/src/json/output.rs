//! Python scalar boxing and normalized-row assembly.

use std::cell::{Cell, RefCell};

use licanius_core::ScalarValue;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyList, PyString};

pub(super) enum OutputValue<'a> {
    Null,
    Text(&'a str),
    Scalar(ScalarValue),
}

const CACHED_TEXT_BYTES: usize = 32;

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

const NESTED_TEXT_SLOT_BITS: u32 = 6;
const NESTED_TEXT_SLOTS: usize = 1 << NESTED_TEXT_SLOT_BITS;
const TEXT_OBSERVATIONS: u8 = 96;
const FLOAT_MISS_LIMIT: u8 = 8;

#[derive(Clone, Copy)]
enum TextReuse {
    Observe { total: u8, hits: u8 },
    Enabled,
    Disabled,
}

/// Per-call reuse of immutable output scalars. Cached references belong to
/// the builder and each published value has its own reference from its row.
pub(super) struct NestedOutputCache {
    text: [RefCell<Option<CachedText>>; NESTED_TEXT_SLOTS],
    reuse_text: Cell<TextReuse>,
    last_float: Cell<Option<(u64, Py<PyAny>)>>,
    float_misses: Cell<u8>,
}

impl NestedOutputCache {
    pub(super) fn new() -> Self {
        Self {
            text: std::array::from_fn(|_| RefCell::new(None)),
            reuse_text: Cell::new(TextReuse::Observe { total: 0, hits: 0 }),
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

    pub(super) fn text<'py>(&self, py: Python<'py>, text: &str) -> PyResult<Bound<'py, PyAny>> {
        let bytes = text.as_bytes();
        let mode = self.reuse_text.get();
        if bytes.len() > CACHED_TEXT_BYTES || matches!(mode, TextReuse::Disabled) {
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
        let slot = &self.text[(fingerprint >> (u64::BITS - NESTED_TEXT_SLOT_BITS)) as usize];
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
        if let TextReuse::Observe { total, hits } = mode {
            let total = total + 1;
            let hits = hits + u8::from(hit);
            // Sustained high-cardinality text would pay for cache misses on
            // nearly every scalar. Leave the direct Python allocation path.
            if total == TEXT_OBSERVATIONS {
                if hits >= TEXT_OBSERVATIONS / 2 {
                    self.reuse_text.set(TextReuse::Enabled);
                } else {
                    self.discard_text();
                    self.reuse_text.set(TextReuse::Disabled);
                }
            } else {
                self.reuse_text.set(TextReuse::Observe { total, hits });
            }
        }
        Ok(value)
    }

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
    rows: Bound<'py, PyList>,
}

impl<'py> JsonOutputBuilder<'py> {
    pub(super) fn new(py: Python<'py>) -> Self {
        Self {
            rows: PyList::empty(py),
        }
    }

    pub(super) fn stage(
        &self,
        slot: &mut Option<Py<PyAny>>,
        cache: &mut OutputTextCache,
        value: OutputValue<'_>,
    ) -> PyResult<()> {
        let py = self.rows.py();
        *slot = Some(match value {
            OutputValue::Null => py.None(),
            OutputValue::Text(text) => cache.box_text(py, text)?,
            OutputValue::Scalar(value) => box_scalar(py, value)?,
        });
        Ok(())
    }

    pub(super) fn append_row(
        &self,
        field_keys: &[Py<PyString>],
        values: &mut [Option<Py<PyAny>>],
    ) -> PyResult<()> {
        let py = self.rows.py();
        let dictionary = PyDict::new(py);
        for (key, value) in field_keys.iter().zip(values) {
            let value = value.take().expect("valid JSON row has every schema field");
            dictionary.set_item(key.bind(py), value.bind(py))?;
        }
        self.rows.append(dictionary)
    }

    pub(super) fn into_rows(self) -> Py<PyList> {
        self.rows.unbind()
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
