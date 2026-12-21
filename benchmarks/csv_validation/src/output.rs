//! Stage at most one row of native values before building the owned output.
use licanius_engine::numeric::ScalarValue;
use pyo3::{
    prelude::*,
    types::{PyBool, PyDict, PyFloat, PyInt, PyList, PyString},
};

use crate::{OutputLimit, RowLimit, bytes_for, parser::Records, reserve, sum_bytes};

#[derive(Clone, Copy, FromPyObject)]
#[pyo3(from_item_all)]
pub struct Limits {
    pub max_rows: u64,
    max_output_bytes: usize,
    list_base: usize,
    row_base: usize,
    small_scalar: usize,
    text_base: usize,
}

impl Limits {
    pub fn check_output(self, bytes: usize) -> PyResult<()> {
        if bytes > self.max_output_bytes {
            return Err(OutputLimit::new_err(self.max_output_bytes));
        }
        Ok(())
    }

    pub fn check_minimum(self) -> PyResult<()> {
        self.check_output(self.list_base)
    }

    pub fn check_row(self, count: u64) -> PyResult<()> {
        if count >= self.max_rows {
            return Err(RowLimit::new_err(self.max_rows));
        }
        Ok(())
    }
}

pub enum Value {
    Null,
    Text(usize),
    Scalar(ScalarValue),
}

pub struct Output<'py> {
    pub values: Vec<Value>,
    rows: Bound<'py, PyList>,
    used: usize,
    limits: Limits,
}

impl<'py> Output<'py> {
    pub fn required_bytes(width: usize) -> PyResult<usize> {
        sum_bytes(&[size_of::<Self>(), bytes_for::<Value>(width)?])
    }

    pub fn new(py: Python<'py>, width: usize, limits: Limits) -> PyResult<Self> {
        Ok(Self {
            values: reserve(width)?,
            rows: PyList::empty(py),
            used: limits.list_base,
            limits,
        })
    }

    pub fn managed_bytes(&self) -> PyResult<usize> {
        Self::required_bytes(self.values.capacity())
    }

    pub fn emit(
        &mut self,
        records: &Records,
        window: &[u8],
        positions: &[usize],
        keys: &[Py<PyString>],
    ) -> PyResult<()> {
        // Charge the whole row before creating any of its Python objects.
        let limits = self.limits;
        let mut used = output_add(self.used, limits.row_base, limits)?;
        for value in &self.values {
            let cost = match value {
                Value::Text(length) => output_add(limits.text_base, *length, limits)?,
                _ => limits.small_scalar,
            };
            used = output_add(used, cost, limits)?;
        }
        limits.check_output(used)?;
        self.used = used;

        let py = self.rows.py();
        let row = PyDict::new(py);
        for ((value, &column), key) in self.values.drain(..).zip(positions).zip(keys) {
            let value = match value {
                Value::Null => py.None().into_bound(py),
                Value::Text(_) => {
                    PyString::new(py, records.text(window, &records.cells[column])).into_any()
                }
                Value::Scalar(scalar) => box_scalar(py, scalar),
            };
            row.set_item(key.bind(py), value)?;
        }
        self.rows.append(row)
    }

    pub fn finish(self) -> Py<PyList> {
        self.rows.unbind()
    }
}

fn output_add(bytes: usize, addition: usize, limits: Limits) -> PyResult<usize> {
    bytes
        .checked_add(addition)
        .ok_or_else(|| OutputLimit::new_err(limits.max_output_bytes))
}

fn box_scalar(py: Python<'_>, scalar: ScalarValue) -> Bound<'_, PyAny> {
    match scalar {
        ScalarValue::Unsigned(value) => PyInt::new(py, value).into_any(),
        ScalarValue::Signed(value) => PyInt::new(py, value).into_any(),
        ScalarValue::Float(value) => PyFloat::new(py, value).into_any(),
        ScalarValue::Boolean(value) => PyBool::new(py, value).to_owned().into_any(),
    }
}
