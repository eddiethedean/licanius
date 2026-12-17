use licanius_engine::{
    BoundedText, ErrorCode,
    nested::{LogicalSchema, NestedIssue},
};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};

/// Render the common exact counters and truncation state for validation routes.
/// Sampling buffers and ordering remain owned by each route's report adapter.
pub fn set_validation_report_summary(
    output: &Bound<'_, PyDict>,
    rows_examined: u64,
    error_count: u64,
    retained_errors: usize,
) -> PyResult<()> {
    output.set_item("rows_examined", rows_examined)?;
    output.set_item("error_count", error_count)?;
    output.set_item("valid", error_count == 0)?;
    output.set_item("truncated", error_count > retained_errors as u64)?;
    Ok(())
}

/// Pack one flat finding in the common native tuple shape.
pub fn append_flat_issue(
    output: &Bound<'_, PyList>,
    row: u64,
    field_index: Option<u32>,
    field: Option<&str>,
    code: ErrorCode,
) -> PyResult<()> {
    output.append((row, field_index, field, code.as_str()))
}

/// Insert the retained findings for one scope ahead of its descendants.
pub fn insert_scope_issues(
    issues: &mut Vec<NestedIssue>,
    position: usize,
    cap: usize,
    template: &NestedIssue,
    findings: &[(u8, ErrorCode)],
) -> usize {
    let retained = findings.len().min(cap - position);
    if retained == 0 {
        return 0;
    }
    // Free space at the end of the prefix, then move the kept descendants once.
    // The vector already reserves the full cap.
    issues.truncate(cap - retained);
    let descendants = issues.len() - position;
    issues.extend(findings[..retained].iter().map(|&(id, code)| {
        let mut issue = template.clone();
        issue.rule = Some(id);
        issue.code = code;
        issue
    }));
    if descendants != 0 {
        issues[position..].rotate_right(retained);
    }
    descendants
}

pub fn render_nested_issues<'py, 'rules>(
    py: Python<'py>,
    schema: &LogicalSchema,
    flat_host: bool,
    issues: &[NestedIssue],
    rule_id: impl Fn(u8) -> &'rules str,
) -> PyResult<Bound<'py, PyList>> {
    let errors = PyList::empty(py);
    for issue in issues {
        let field = issue
            .field_index
            .and_then(|index| schema.root_field_name(index as usize))
            .map(BoundedText::<256>::new);
        let segments = issue
            .path
            .get(..usize::from(issue.path_len))
            .ok_or_else(|| {
                crate::errors::internal_error("invalid nested diagnostic path length")
            })?;
        let (path, truncated) = crate::diagnostic_path::path_to_tuple(
            py,
            segments,
            |id| schema.name(id),
            issue.extra_name.as_ref(),
        )?;
        if let Some(rule) = issue.rule {
            let rule_id = rule_id(rule);
            errors.append((
                issue.row,
                issue.field_index,
                field.as_ref().map(BoundedText::as_str),
                issue.code.as_str(),
                path,
                truncated,
                py.None(),
                rule_id,
            ))?;
            continue;
        }
        if flat_host {
            let field = issue
                .extra_name
                .as_ref()
                .map(|name| name.display())
                .or_else(|| field.as_ref().map(BoundedText::as_str));
            if let Some(component) = issue.component {
                errors.append((
                    issue.row,
                    issue.field_index,
                    field,
                    issue.code.as_str(),
                    py.None(),
                    false,
                    component.as_str(),
                ))?;
            } else {
                append_flat_issue(&errors, issue.row, issue.field_index, field, issue.code)?;
            }
            continue;
        }
        if let Some(component) = issue.component {
            errors.append((
                issue.row,
                issue.field_index,
                field.as_ref().map(BoundedText::as_str),
                issue.code.as_str(),
                path,
                truncated,
                component.as_str(),
            ))?;
        } else {
            errors.append((
                issue.row,
                issue.field_index,
                field.as_ref().map(BoundedText::as_str),
                issue.code.as_str(),
                path,
                truncated,
            ))?;
        }
    }
    Ok(errors)
}

pub fn render_summary_entries<'py, 'name>(
    py: Python<'py>,
    entries: impl Iterator<Item = (Option<usize>, ErrorCode, u64)>,
    field_name: impl Fn(usize) -> Option<&'name str>,
) -> PyResult<Bound<'py, PyList>> {
    let output = PyList::empty(py);
    for (index, code, count) in entries {
        let name = index.and_then(&field_name).map(BoundedText::<256>::new);
        output.append((
            index,
            name.as_ref().map(BoundedText::as_str),
            code.as_str(),
            count,
        ))?;
    }
    Ok(output)
}
