//! Private native extension for Python record traversal.
mod binding;
pub use binding::RecordPlan;
mod columns;
mod embedded_json;
mod row_engine;
mod rows;

use licanius_pyo3::{protocol, rich_text};
use pyo3::prelude::*;

mod errors {
    use licanius_engine::EngineError;
    pub use licanius_pyo3::errors::map_engine_error as map_core_error;
    pub use licanius_pyo3::errors::*;
    use pyo3::prelude::*;

    pub fn invalid_option(error: EngineError) -> PyErr {
        NativeInvalidOptionError::new_err(error.to_string())
    }
}
use errors::NativeProducerError;

mod reports {
    use licanius_engine::{
        nested::{LogicalSchema, NestedIssue},
        predicate::Plan,
    };
    use pyo3::prelude::*;
    use pyo3::types::PyList;

    pub fn insert_scope_issues(
        issues: &mut Vec<NestedIssue>,
        position: usize,
        cap: usize,
        template: &NestedIssue,
        findings: &[(u8, licanius_engine::ErrorCode)],
    ) {
        let _descendants =
            licanius_pyo3::report::insert_scope_issues(issues, position, cap, template, findings);
        #[cfg(test)]
        if _descendants != 0 {
            crate::binding::predicate_tests::count_reorder(_descendants);
        }
    }

    pub fn render_failure_summary<'py, 'name>(
        py: Python<'py>,
        summary: &licanius_engine::FailureCounts,
        field_name: impl Fn(usize) -> Option<&'name str>,
    ) -> PyResult<Bound<'py, PyList>> {
        licanius_pyo3::report::render_summary_entries(py, summary.entries(), field_name)
    }

    pub fn render_nested_issues<'py>(
        py: Python<'py>,
        schema: &LogicalSchema,
        issues: &[NestedIssue],
        predicates: Option<&Plan>,
    ) -> PyResult<Bound<'py, PyList>> {
        licanius_pyo3::report::render_nested_issues(
            py,
            schema,
            schema.is_flat_host(),
            issues,
            |rule| predicates.expect("compiled predicate plan").id(rule),
        )
    }
}

const REPORT_LAYOUT: licanius_pyo3::wire::ValidationLayout =
    licanius_pyo3::wire::ValidationLayout {
        field_capacity: "row_field_slots",
        row_capacities: true,
    };

#[pyfunction]
fn workspace_data<'py>(
    raw: &Bound<'py, pyo3::types::PyDict>,
) -> PyResult<Bound<'py, pyo3::types::PyDict>> {
    licanius_pyo3::wire::workspace_data(raw, REPORT_LAYOUT)
}

#[pyfunction]
fn open_rows<'py>(source: &Bound<'py, PyAny>) -> PyResult<Bound<'py, pyo3::types::PyIterator>> {
    protocol::row_iterator(source)
}

#[pymodule]
fn _records_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register(module)
}

/// Install the shared record plan and protocol bindings in a native module.
pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::wire::check_validation_wire,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        embedded_json::embedded_json_workspace,
        module
    )?)?;
    module.add_class::<embedded_json::EmbeddedJsonParser>()?;
    module.add_function(wrap_pyfunction!(workspace_data, module)?)?;
    module.add_function(wrap_pyfunction!(open_rows, module)?)?;
    module.add_function(wrap_pyfunction!(licanius_pyo3::wire::failure_data, module)?)?;
    use errors::*;
    module.add_class::<binding::RecordPlan>()?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::output::build_output,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::checker::check_schema_description,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::settings::prepare_settings,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::diagnostic_path::render_issue_path,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::diagnostic_path::capability_path_fits,
        module
    )?)?;
    module.add(
        "NativeInvalidOptionError",
        module.py().get_type::<NativeInvalidOptionError>(),
    )?;
    module.add(
        "NativeMemoryBudgetError",
        module.py().get_type::<NativeMemoryBudgetError>(),
    )?;
    module.add(
        "NativeUnsupportedInputError",
        module.py().get_type::<NativeUnsupportedInputError>(),
    )?;
    module.add(
        "NativeProducerError",
        module.py().get_type::<NativeProducerError>(),
    )?;
    module.add(
        "NativeCountOverflowError",
        module.py().get_type::<NativeCountOverflowError>(),
    )?;
    module.add(
        "NativeLimitExceededError",
        module.py().get_type::<NativeLimitExceededError>(),
    )?;
    module.add(
        "NativeSchemaError",
        module.py().get_type::<NativeSchemaError>(),
    )?;
    Ok(())
}

/// Install the column source type from this copy of the shared scan kernel.
pub fn register_columns(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<columns::FlatOutput>()?;
    module.add_class::<columns::ColumnRows>()
}
