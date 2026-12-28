//! Private native extension for Arrow producer discovery and ownership.
use licanius_pyo3::{
    boundary::{check_scan_signals, scan_signal_error, validate_count},
    diagnostic_path, protocol,
};
use pyo3::prelude::*;
use pyo3::types::{PyList, PyTuple};

mod arrow;
mod arrow_report;
use arrow::project::{check_ignored_views, open_raw_array, open_raw_stream, own_schema};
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

#[pyfunction]
fn schema_probe(capsule: &Bound<'_, PyAny>) -> PyResult<bool> {
    arrow::schema_probe(capsule)
}

#[pyfunction]
fn schema_column_names<'py>(
    capsule: &Bound<'py, PyAny>,
    spellings: &Bound<'py, PyTuple>,
    budget: usize,
) -> PyResult<(usize, Bound<'py, PyList>)> {
    arrow::schema_column_names(capsule, spellings, budget)
}

#[pyfunction]
fn bind_protocol<'py>(
    source: &Bound<'py, PyAny>,
    name: &Bound<'py, pyo3::types::PyString>,
) -> PyResult<Option<(Bound<'py, PyAny>,)>> {
    Ok(protocol::optional_protocol(source, name)?.map(|export| (export,)))
}

const REPORT_LAYOUT: licanius_pyo3::wire::ValidationLayout =
    licanius_pyo3::wire::ValidationLayout {
        field_capacity: "primitive_field_views",
        row_capacities: false,
    };

#[pyfunction]
fn workspace_data<'py>(
    raw: &Bound<'py, pyo3::types::PyDict>,
) -> PyResult<Bound<'py, pyo3::types::PyDict>> {
    licanius_pyo3::wire::workspace_data(raw, REPORT_LAYOUT)
}

#[pymodule]
fn _arrow_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<binding::ArrowPlan>()?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::wire::check_validation_wire,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::output::build_output,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::wire::check_arrow_wire,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(require_pyarrow, module)?)?;
    module.add(
        "NativeUnsupportedInputError",
        module.py().get_type::<NativeUnsupportedInputError>(),
    )?;
    module.add_function(wrap_pyfunction!(schema_probe, module)?)?;
    module.add(
        "NativeProducerError",
        module.py().get_type::<NativeProducerError>(),
    )?;
    module.add(
        "NativeMemoryBudgetError",
        module.py().get_type::<errors::NativeMemoryBudgetError>(),
    )?;
    module.add_function(wrap_pyfunction!(check_ignored_views, module)?)?;
    module.add_function(wrap_pyfunction!(own_schema, module)?)?;
    module.add_function(wrap_pyfunction!(open_raw_array, module)?)?;
    module.add_function(wrap_pyfunction!(open_raw_stream, module)?)?;
    module.add_function(wrap_pyfunction!(schema_column_names, module)?)?;
    module.add_function(wrap_pyfunction!(bind_protocol, module)?)?;
    module.add_function(wrap_pyfunction!(workspace_data, module)?)?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::checker::check_schema_description,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::settings::prepare_settings,
        module
    )?)?;
    module.add(
        "NativeSchemaMismatchError",
        module.py().get_type::<NativeSchemaMismatchError>(),
    )?;
    module.add_function(wrap_pyfunction!(licanius_pyo3::wire::failure_data, module)?)?;
    Ok(())
}
