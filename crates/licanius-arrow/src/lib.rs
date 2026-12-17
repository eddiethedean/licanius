//! Private native extension for Arrow producer discovery and ownership.
use licanius_pyo3::{
    boundary::{check_scan_signals, scan_signal_error, validate_count},
    diagnostic_path, protocol,
};
use pyo3::prelude::*;

macro_rules! arrow_text_module {
    () => {};
}

mod arrow;
mod arrow_report;
mod errors;
mod schema;
mod strict_binding;

mod reports {
    pub use crate::arrow_report::*;
    pub use licanius_pyo3::report::set_validation_report_summary;
}

use errors::{NativeProducerError, NativeSchemaMismatchError, NativeUnsupportedInputError};

#[pymodule]
fn _arrow_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<strict_binding::ArrowPlan>()?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::wire::validation_data,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::wire::workspace_data,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(licanius_pyo3::wire::schema_data, module)?)?;
    module.add_function(wrap_pyfunction!(licanius_pyo3::wire::failure_data, module)?)?;
    Ok(())
}
