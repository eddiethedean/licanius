//! Private native extension for Arrow producer discovery and ownership.
use licanius_pyo3::{
    boundary::{check_scan_signals, scan_signal_error, validate_count},
    diagnostic_path, protocol,
};
use pyo3::prelude::*;

mod arrow;
mod arrow_report;
mod binding;
mod errors;
mod schema;

mod reports {
    pub(crate) use crate::arrow_report::*;
}

use errors::{NativeProducerError, NativeSchemaMismatchError, NativeUnsupportedInputError};

#[pyfunction]
fn require_pyarrow(py: Python<'_>) -> PyResult<()> {
    arrow::text::import_pyarrow(py).map(drop)
}

#[pymodule]
fn _arrow_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<binding::ArrowPlan>()?;
    module.add_function(wrap_pyfunction!(require_pyarrow, module)?)?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::wire::workspace_data,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(licanius_pyo3::wire::schema_data, module)?)?;
    module.add_function(wrap_pyfunction!(licanius_pyo3::wire::failure_data, module)?)?;
    Ok(())
}
