//! Bound exact Python columns, linked into the columns extension.

use crate::NativeProducerError;
use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyIterator, PyList, PyTuple, PyType};

enum Source {
    Flat(Py<PyIterator>),
    Ordered(Py<PyList>),
}

#[pyclass(module = "licanius_columns._columns_native")]
pub(crate) struct ColumnRows {
    source: Source,
    position: usize,
    pub(crate) length: usize,
}

#[pymethods]
impl ColumnRows {
    #[staticmethod]
    fn compact(values: Py<PyIterator>, length: usize) -> Self {
        Self {
            source: Source::Flat(values),
            position: 0,
            length,
        }
    }

    #[staticmethod]
    fn ordered(values: Py<PyList>, length: usize) -> Self {
        Self {
            source: Source::Ordered(values),
            position: 0,
            length,
        }
    }

    fn __iter__(slf: PyRef<'_, Self>) -> PyRef<'_, Self> {
        slf
    }

    fn __next__<'py>(&mut self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyList>>> {
        if self.position == self.length {
            return Ok(None);
        }
        let Source::Ordered(columns) = &self.source else {
            return Err(PyRuntimeError::new_err(
                "compact columns require the flat column kernel",
            ));
        };
        let columns = columns.bind(py);
        let row = PyList::new(py, (0..columns.len()).map(|_| py.None()))?;
        for (index, column) in columns.iter().enumerate() {
            row.set_item(index, cell(&column, self.position)?)?;
        }
        self.position += 1;
        Ok(Some(row))
    }
}

impl ColumnRows {
    pub(crate) fn flat<'py>(&self, py: Python<'py>) -> Option<Bound<'py, PyIterator>> {
        match &self.source {
            Source::Flat(iter) => Some(iter.bind(py).clone()),
            Source::Ordered(_) => None,
        }
    }
}

#[inline(always)]
pub(crate) fn cell<'py>(column: &Bound<'py, PyAny>, row: usize) -> PyResult<Bound<'py, PyAny>> {
    let value = if let Ok(list) = column.cast_exact::<PyList>() {
        list.get_item(row)
    } else {
        column.cast_exact::<PyTuple>()?.get_item(row)
    };
    value.map_err(|_| NativeProducerError::new_err("bound column changed length during the pass"))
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
