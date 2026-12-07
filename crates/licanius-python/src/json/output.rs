//! Python scalar boxing and normalized-row assembly.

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
