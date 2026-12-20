//! Private native extension for bounded JSON validation.
mod binding;
mod json;
mod nested_schema;
mod row_engine;

use licanius_pyo3::{
    boundary::{check_scan_signals, scan_signal_error},
    rich_text,
};
use pyo3::prelude::*;

mod errors {
    pub use licanius_pyo3::errors::map_engine_error as map_core_error;
    pub use licanius_pyo3::errors::*;
}

mod reports {
    use licanius_engine::{
        nested::{LogicalSchema, NestedIssue},
        predicate::Plan,
    };
    use pyo3::{prelude::*, types::PyList};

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
        field_capacity: "json_field_state",
        row_capacities: true,
    };

#[pyfunction]
fn workspace_data<'py>(
    raw: &Bound<'py, pyo3::types::PyDict>,
) -> PyResult<Bound<'py, pyo3::types::PyDict>> {
    licanius_pyo3::wire::workspace_data(raw, REPORT_LAYOUT)
}

#[pymodule]
fn _json_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(workspace_data, module)?)?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::checker::check_schema_description,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::settings::prepare_settings,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(licanius_pyo3::wire::failure_data, module)?)?;
    use errors::*;
    module.add_class::<binding::JsonPlan>()?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::wire::check_validation_wire,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::output::build_output,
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
    module.add(
        "NativeJsonDocumentError",
        module.py().get_type::<NativeJsonDocumentError>(),
    )?;
    Ok(())
}
