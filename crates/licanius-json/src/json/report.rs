//! Python report construction at the binding boundary.
use crate::row_engine as licanius_core;

use std::mem::size_of;

use licanius_core::{BoundedText, CompiledSchema, ErrorCode};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};

use super::nested::Workspace;
use crate::errors::NativeMemoryBudgetError;
use licanius_core::nested::{MAX_SCHEMA_DEPTH as MAX_PATH, NestedIssue, NestedSchema, Segment};

use super::validation::{JsonIssue, JsonWorkspace, PendingExtra};
use crate::reports::{render_nested_issues, set_validation_report_summary};

pub(super) fn render(
    workspace: &JsonWorkspace,
    py: Python<'_>,
    schema: &CompiledSchema,
) -> PyResult<Py<PyDict>> {
    let report = PyDict::new(py);
    let errors = PyList::empty(py);
    for issue in &workspace.samples {
        let field = if let Some(index) = issue.field_index {
            Some(BoundedText::<256>::new(
                &schema.fields()[index as usize].name,
            ))
        } else {
            issue
                .extra_name
                .map(|index| workspace.extra_names[index as usize].clone())
        };
        errors.append((
            issue.row,
            issue.field_index,
            field.map(|name| name.as_str().to_owned()),
            issue.code.as_str(),
        ))?;
    }
    let report_bytes = size_of::<JsonWorkspace>();
    let sample_bytes = workspace.samples.capacity() * size_of::<JsonIssue>();
    let extra_sample_bytes = workspace.pending_extras.capacity() * size_of::<PendingExtra>()
        + workspace.extra_names.capacity() * size_of::<BoundedText<256>>();
    let field_view_bytes = workspace.field_codes.capacity() * size_of::<Option<ErrorCode>>()
        + workspace.seen_fields.capacity() * size_of::<bool>();
    let conversion_bytes = workspace.output_bytes;
    let string_scratch_bytes = workspace.reader.string_scratch.capacity();
    let duplicate_key_bytes = workspace.reader.key_bytes();
    let parser_state_bytes = workspace.reader.frame_bytes() + workspace.exact_bytes;
    let text_scratch_bytes = workspace.pattern.bytes();
    let managed_bytes = workspace
        .checked_managed_bytes()
        .ok_or_else(|| NativeMemoryBudgetError::new_err("managed JSON workspace size overflow"))?;
    set_validation_report_summary(
        &report,
        workspace.rows_examined,
        workspace.error_count,
        workspace.samples.len(),
    )?;
    report.set_item("errors", errors)?;
    report.set_item("managed_bytes", managed_bytes)?;
    report.set_item("report_bytes", report_bytes)?;
    report.set_item("field_view_bytes", field_view_bytes)?;
    report.set_item("sample_bytes", sample_bytes)?;
    report.set_item("extra_sample_bytes", extra_sample_bytes)?;
    report.set_item("conversion_bytes", conversion_bytes)?;
    report.set_item("json_string_scratch_bytes", string_scratch_bytes)?;
    report.set_item("json_duplicate_key_bytes", duplicate_key_bytes)?;
    report.set_item("json_parser_state_bytes", parser_state_bytes)?;
    report.set_item("text_scratch_bytes", text_scratch_bytes)?;
    report.set_item("schema_bytes", 0)?;
    report.set_item("row_mode", true)?;
    report.set_item("json_mode", true)?;
    report.set_item(
        "effective_workers",
        usize::from(workspace.rows_examined != 0),
    )?;
    Ok(report.into())
}
pub(super) fn render_nested(
    py: Python<'_>,
    nested: &NestedSchema,
    workspace: &Workspace,
    predicates: Option<&licanius_core::predicate::Plan>,
) -> PyResult<Py<PyDict>> {
    let report = PyDict::new(py);
    set_validation_report_summary(
        &report,
        workspace.rows_examined,
        workspace.error_count,
        workspace.issues.len(),
    )?;
    report.set_item("managed_bytes", workspace.managed_bytes)?;
    report.set_item("report_bytes", size_of::<Workspace>())?;
    let full_sample_bytes = workspace.issues.capacity() * size_of::<NestedIssue>();
    let path_bytes = workspace.issues.capacity() * size_of::<[Segment; MAX_PATH]>();
    report.set_item("sample_bytes", full_sample_bytes - path_bytes)?;
    report.set_item(
        "nested_path_bytes",
        path_bytes + workspace.path.capacity() * size_of::<Segment>(),
    )?;
    let member_span_bytes = workspace
        .member_span_bytes()
        .ok_or_else(|| NativeMemoryBudgetError::new_err("managed JSON workspace size overflow"))?;
    report.set_item("json_member_span_bytes", member_span_bytes)?;
    let predicate_bytes = workspace.predicate_bytes().ok_or_else(|| {
        NativeMemoryBudgetError::new_err("managed JSON predicate workspace size overflow")
    })?;
    report.set_item("predicate_bytes", predicate_bytes)?;
    report.set_item("field_view_bytes", 0)?;
    report.set_item("extra_sample_bytes", 0)?;
    report.set_item("conversion_bytes", workspace.output_scratch)?;
    report.set_item("schema_bytes", 0)?;
    report.set_item("text_scratch_bytes", workspace.pattern.bytes())?;
    report.set_item(
        "json_string_scratch_bytes",
        workspace.reader.string_scratch.capacity(),
    )?;
    report.set_item("json_duplicate_key_bytes", workspace.reader.key_bytes())?;
    report.set_item(
        "json_parser_state_bytes",
        workspace.reader.frame_bytes() + workspace.exact_bytes,
    )?;
    report.set_item("row_mode", true)?;
    report.set_item("json_mode", true)?;
    report.set_item(
        "effective_workers",
        usize::from(workspace.rows_examined != 0),
    )?;
    report.set_item(
        "errors",
        render_nested_issues(py, nested, &workspace.issues, predicates)?,
    )?;
    Ok(report.into())
}
