//! Binding scaffold: no validation functions yet.
use pyo3::prelude::*;

#[pymodule]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("SCAFFOLD", true)?;
    Ok(())
}
