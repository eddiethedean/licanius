use licanius_core::nested::NestedIssue;
use licanius_core::{ErrorCode, FailureCounts};
use pyo3::prelude::*;
use pyo3::types::PyList;

pub use licanius_pyo3::report::set_validation_report_summary;

pub(crate) fn insert_scope_issues(
    issues: &mut Vec<NestedIssue>,
    position: usize,
    cap: usize,
    template: &NestedIssue,
    findings: &[(u8, ErrorCode)],
) {
    let _descendants =
        licanius_pyo3::report::insert_scope_issues(issues, position, cap, template, findings);
    #[cfg(test)]
    if _descendants != 0 {
        crate::dispatch::predicate_tests::count_reorder(_descendants);
    }
}

pub(super) fn render_nested_issues<'py>(
    py: Python<'py>,
    schema: &licanius_core::nested::NestedSchema,
    issues: &[NestedIssue],
    predicates: Option<&licanius_core::predicate::Plan>,
) -> PyResult<Bound<'py, PyList>> {
    licanius_pyo3::report::render_nested_issues(
        py,
        schema.logical(),
        schema.is_flat_host(),
        issues,
        |rule| predicates.expect("compiled predicate plan").id(rule),
    )
}

pub(super) fn render_failure_summary<'py, 'name>(
    py: Python<'py>,
    summary: &FailureCounts,
    field_name: impl Fn(usize) -> Option<&'name str>,
) -> PyResult<Bound<'py, PyList>> {
    licanius_pyo3::report::render_summary_entries(py, summary.entries(), field_name)
}

pub(crate) use crate::arrow_report::{
    render_combined_summary, schema_mismatch, schema_report_to_dict, validation_report_to_dict,
};
