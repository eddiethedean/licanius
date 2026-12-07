//! Python scalar boxing and normalized-row assembly.

use licanius_core::ScalarValue;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyList, PyString};

pub(super) enum OutputValue<'a> {
    Null,
    Text(&'a str),
    Scalar(ScalarValue),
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
        value: OutputValue<'_>,
    ) -> PyResult<()> {
        let py = self.rows.py();
        *slot = Some(match value {
            OutputValue::Null => py.None(),
            OutputValue::Text(text) => PyString::from_bytes(py, text.as_bytes())?
                .into_any()
                .unbind(),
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

fn box_scalar(py: Python<'_>, value: ScalarValue) -> PyResult<Py<PyAny>> {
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
