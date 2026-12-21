use licanius_engine::{
    BoundedText, ErrorCode,
    nested::{LogicalSchema, NestedIssue, Node, Segment},
};
use pyo3::prelude::*;
use pyo3::types::{PyList, PyTuple};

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
        let mut field = issue
            .field_index
            .and_then(|index| schema.root_field_name(index as usize))
            .map(BoundedText::<256>::new);
        if issue.code == ErrorCode::DuplicateField {
            field = issue
                .extra_name
                .as_ref()
                .map(|key| BoundedText::new(key.display()));
        }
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
        if truncated && !flat_host && issue.code == ErrorCode::ExtraField {
            // Keep the source spelling independently of the wire container's byte budget.
            // A missing Extra segment can also signal that the spelling was lossy.
            let source = issue
                .extra_name
                .as_ref()
                .filter(|_| segments.contains(&Segment::Extra));
            // The wire path must leave room for the truncation marker. The
            // original path already does, and taking at most the container
            // segment count removes any retained prefix of the extra key.
            let location = logical_location(schema.root(), segments)?;
            let display = PyTuple::new(py, path.iter().take(location.len()))?;
            errors.append((
                issue.row,
                issue.field_index,
                source.map(|name| name.display()),
                issue.code.as_str(),
                display,
                true,
                py.None(),
                source.is_none_or(|name| name.truncated()),
                PyTuple::new(py, location)?,
            ))?;
            continue;
        }
        if truncated && !flat_host {
            append_clipped_issue(
                &errors,
                schema,
                segments,
                (
                    issue.row,
                    issue.field_index,
                    field.as_ref().map(BoundedText::as_str),
                    issue.code,
                ),
                path,
                issue.component.map(|component| component.as_str()),
                issue.rule.map(&rule_id),
            )?;
            continue;
        }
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

/// Attach structural coordinates so a clipped spelling cannot resolve as another field.
pub fn append_clipped_issue<'py>(
    errors: &Bound<'py, PyList>,
    schema: &LogicalSchema,
    segments: &[Segment],
    (row, index, field, code): (u64, Option<u32>, Option<&str>, ErrorCode),
    path: Bound<'py, PyTuple>,
    component: Option<&str>,
    rule: Option<&str>,
) -> PyResult<()> {
    errors.append((
        row,
        index,
        field,
        code.as_str(),
        path,
        true,
        component,
        rule,
        PyTuple::new(errors.py(), logical_location(schema.root(), segments)?)?,
    ))
}

/// Encode list indices as nonnegative values and field positions as -1 - index.
/// Keep the structural location independent of captured names and the display budget.
fn logical_location(mut node: &Node, segments: &[Segment]) -> PyResult<Vec<i64>> {
    let invalid = || crate::errors::internal_error("invalid nested diagnostic location");
    let mut location = Vec::with_capacity(segments.len());
    for segment in segments {
        while let Node::Nullable { inner, .. } = node {
            node = inner;
        }
        match (segment, node) {
            (Segment::Field(id), Node::Struct { fields, .. }) => {
                let position = fields
                    .iter()
                    .position(|field| field.name_id == *id)
                    .ok_or_else(invalid)?;
                location.push(-1 - i64::try_from(position).map_err(|_| invalid())?);
                node = &fields[position].node;
            }
            (Segment::Index(index), Node::List { item, .. }) => {
                location.push(i64::try_from(*index).map_err(|_| invalid())?);
                node = item;
            }
            (Segment::Extra, _) => break,
            _ => return Err(invalid()),
        }
    }
    Ok(location)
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
