//! Python report construction at the binding boundary.

use std::mem::size_of;

use licanius_core::{BoundedText, CompiledSchema, ErrorCode};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};

use super::{JsonIssue, JsonWorkspace, PendingExtra};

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
    let conversion_bytes = if workspace.output {
        workspace.output_values.capacity() * size_of::<Option<Py<PyAny>>>()
    } else {
        0
    };
    let string_scratch_bytes = workspace.reader.string_scratch.capacity();
    let duplicate_key_bytes = workspace.reader.key_bytes();
    let parser_state_bytes = workspace.reader.frame_bytes();
    let text_scratch_bytes = workspace.pattern.bytes();
    let managed_bytes = workspace.managed_bytes();
    report.set_item("rows_examined", workspace.rows_examined)?;
    report.set_item("error_count", workspace.error_count)?;
    report.set_item("errors", errors)?;
    report.set_item("valid", workspace.error_count == 0)?;
    report.set_item(
        "truncated",
        workspace.error_count > workspace.samples.len() as u64,
    )?;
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
