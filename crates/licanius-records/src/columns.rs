//! Bound exact Python columns, linked into the columns extension.

use crate::NativeProducerError;
use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PyTuple, PyType};

enum RowKind {
    Flat,
    Named(Py<PyTuple>),
    Ordered,
}

/// Hold the selected columns in schema order for the whole pass.
#[pyclass(module = "licanius_columns._columns_native")]
pub(crate) struct ColumnRows {
    values: Py<PyList>,
    kind: RowKind,
    pub(crate) position: usize,
    pub(crate) length: usize,
}

#[pymethods]
impl ColumnRows {
    #[staticmethod]
    fn compact(values: &Bound<'_, PyList>, length: usize) -> Self {
        Self::with_kind(values, length, RowKind::Flat)
    }

    #[staticmethod]
    fn named(values: &Bound<'_, PyList>, keys: &Bound<'_, PyTuple>, length: usize) -> Self {
        Self::with_kind(values, length, RowKind::Named(keys.clone().unbind()))
    }

    #[staticmethod]
    fn ordered(values: &Bound<'_, PyList>, length: usize) -> Self {
        Self::with_kind(values, length, RowKind::Ordered)
    }

    fn __iter__(slf: PyRef<'_, Self>) -> PyRef<'_, Self> {
        slf
    }

    fn __next__<'py>(&mut self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        if self.position == self.length {
            return Ok(None);
        }
        let row = match &self.kind {
            RowKind::Flat => {
                return Err(PyRuntimeError::new_err(
                    "compact columns require the flat column kernel",
                ));
            }
            RowKind::Named(keys) => {
                let row = PyDict::new(py);
                for (index, key) in keys.bind(py).iter().enumerate() {
                    row.set_item(key, self.cell(py, index)?)?;
                }
                row.into_any()
            }
            RowKind::Ordered => {
                let row = PyList::empty(py);
                for index in 0..self.values.bind(py).len() {
                    row.append(self.cell(py, index)?)?;
                }
                row.into_any()
            }
        };
        self.position += 1;
        Ok(Some(row))
    }
}

impl ColumnRows {
    fn with_kind(values: &Bound<'_, PyList>, length: usize, kind: RowKind) -> Self {
        Self {
            values: values.clone().unbind(),
            kind,
            position: 0,
            length,
        }
    }

    pub(crate) fn is_compact(&self, py: Python<'_>, fields: usize) -> bool {
        matches!(self.kind, RowKind::Flat) && self.values.bind(py).len() == fields
    }

    pub(crate) fn cell<'py>(&self, py: Python<'py>, field: usize) -> PyResult<Bound<'py, PyAny>> {
        let column = self.values.bind(py).get_item(field)?;
        let value = if let Ok(list) = column.cast_exact::<PyList>() {
            list.get_item(self.position)
        } else {
            column.cast_exact::<PyTuple>()?.get_item(self.position)
        };
        value.map_err(|_| {
            NativeProducerError::new_err("bound column changed length during the pass")
        })
    }
}

/// Private, schema-ordered output lists. Python has charged their headers.
/// A depleted budget stops output growth but must not stop validation.
#[pyclass(module = "licanius_columns._columns_native")]
pub(crate) struct FlatOutput {
    pub(crate) targets: Py<PyDict>,
    pub(crate) decimal: Py<PyType>,
    pub(crate) remaining: Option<u64>,
}

#[pymethods]
impl FlatOutput {
    #[new]
    fn new(targets: Py<PyDict>, decimal: Py<PyType>, remaining: u64) -> Self {
        Self {
            targets,
            decimal,
            remaining: Some(remaining),
        }
    }

    #[getter]
    fn limited(&self) -> bool {
        self.remaining.is_none()
    }
}
