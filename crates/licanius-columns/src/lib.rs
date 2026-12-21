//! Private native extension for exact Python columns.

use pyo3::prelude::*;

#[pymodule]
fn _columns_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    records::register(module)?;
    records::register_columns(module)
}
