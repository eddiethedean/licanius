//! Python scalar boxing and normalized-row assembly.

use licanius_core::ScalarValue;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyList, PyString};

pub(super) struct JsonOutputBuilder<'py> {
    rows: Option<Bound<'py, PyList>>,
}

impl<'py> JsonOutputBuilder<'py> {
    pub(super) fn new(py: Python<'py>) -> Self {
        Self {
            rows: Some(PyList::empty(py)),
        }
    }

    pub(super) fn append_row(
        &self,
        py: Python<'py>,
        field_keys: &[Py<PyString>],
        values: &[Option<Py<PyAny>>],
    ) -> PyResult<()> {
        let dictionary = PyDict::new(py);
        for (key, value) in field_keys.iter().zip(values) {
            let value = value
                .as_ref()
                .expect("valid JSON row has every schema field");
            dictionary.set_item(key.bind(py), value.bind(py))?;
        }
        self.rows
            .as_ref()
            .expect("output rows were discarded after a finding")
            .append(dictionary)
    }

    pub(super) fn discard(&mut self) {
        self.rows = None;
    }

    pub(super) fn is_active(&self) -> bool {
        self.rows.is_some()
    }

    pub(super) fn into_rows(self) -> Option<Py<PyList>> {
        self.rows.map(Bound::unbind)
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
