//! Bound exact Python columns, linked into the columns extension.

use pyo3::exceptions::{PyRuntimeError, PyTypeError};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PyString, PyTuple};

enum Column {
    List(Py<PyList>),
    Tuple(Py<PyTuple>),
}

impl Column {
    fn get<'py>(&self, py: Python<'py>, row: usize) -> PyResult<Bound<'py, PyAny>> {
        match self {
            Self::List(values) => values.bind(py).get_item(row),
            Self::Tuple(values) => values.bind(py).get_item(row),
        }
    }
}

/// Borrow the bound columns for one pass and expose one row at a time to the
/// shared record kernel. Workspace holds no materialized table.
#[pyclass(module = "licanius_columns._columns_native")]
pub(crate) struct ColumnRows {
    columns: Vec<(Py<PyString>, Column)>,
    pub(crate) position: usize,
    pub(crate) length: usize,
}

#[pymethods]
impl ColumnRows {
    #[new]
    fn new(entries: &Bound<'_, PyTuple>, length: usize) -> PyResult<Self> {
        let mut columns = Vec::with_capacity(entries.len());
        for entry in entries.iter() {
            let pair = entry.cast_exact::<PyTuple>()?;
            if pair.len() != 2 {
                return Err(PyTypeError::new_err("invalid bound column"));
            }
            let name = pair.get_item(0)?.cast_into_exact::<PyString>()?.unbind();
            let values = pair.get_item(1)?;
            let column = if let Ok(values) = values.cast_exact::<PyList>() {
                Column::List(values.clone().unbind())
            } else {
                Column::Tuple(values.cast_into_exact::<PyTuple>()?.unbind())
            };
            columns.push((name, column));
        }
        Ok(Self {
            columns,
            position: 0,
            length,
        })
    }

    fn __iter__(slf: PyRef<'_, Self>) -> PyRef<'_, Self> {
        slf
    }

    fn __next__<'py>(&mut self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyDict>>> {
        if self.position == self.length {
            return Ok(None);
        }
        let row = PyDict::new(py);
        for (name, values) in &self.columns {
            let value = values.get(py, self.position).map_err(|_| {
                PyRuntimeError::new_err("bound column changed length during the pass")
            })?;
            row.set_item(name.bind(py), value)?;
        }
        self.position += 1;
        Ok(Some(row))
    }
}

impl ColumnRows {
    pub(crate) fn matches(&self, py: Python<'_>, expected: &[Py<PyString>]) -> PyResult<bool> {
        if self.columns.len() != expected.len() {
            return Ok(false);
        }
        for ((name, _), expected) in self.columns.iter().zip(expected) {
            if !name.bind(py).as_any().eq(expected.bind(py).as_any())? {
                return Ok(false);
            }
        }
        Ok(true)
    }

    pub(crate) fn cell<'py>(&self, py: Python<'py>, field: usize) -> PyResult<Bound<'py, PyAny>> {
        self.columns[field]
            .1
            .get(py, self.position)
            .map_err(|_| PyRuntimeError::new_err("bound column changed length during the pass"))
    }
}
