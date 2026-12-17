use licanius_core::nested::NestedIssue;
use licanius_core::{BoundedText, ErrorCode, FailureCounts, FieldSpec};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PyString, PyTuple};

use crate::NativeSchemaMismatchError;

/// Render the common exact counters and truncation state for validation routes.
/// Sampling buffers and ordering remain owned by each route's report adapter.
pub(crate) fn set_validation_report_summary(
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

/// Insert the retained findings for one scope ahead of its descendants.
pub(crate) fn insert_scope_issues(
    issues: &mut Vec<NestedIssue>,
    position: usize,
    cap: usize,
    template: &NestedIssue,
    findings: &[(u8, ErrorCode)],
) {
    let retained = findings.len().min(cap - position);
    if retained == 0 {
        return;
    }
    // Free space at the end of the prefix, then move the kept descendants once.
    // The vector already reserves the full cap.
    issues.truncate(cap - retained);
    let has_descendants = issues.len() > position;
    #[cfg(test)]
    let descendants = issues.len() - position;
    issues.extend(findings[..retained].iter().map(|&(id, code)| {
        let mut issue = template.clone();
        issue.rule = Some(id);
        issue.code = code;
        issue
    }));
    if has_descendants {
        #[cfg(test)]
        crate::dispatch::predicate_tests::count_reorder(descendants);
        issues[position..].rotate_right(retained);
    }
}

pub(super) fn render_nested_issues<'py>(
    py: Python<'py>,
    schema: &licanius_core::nested::NestedSchema,
    issues: &[licanius_core::nested::NestedIssue],
    predicates: Option<&licanius_core::predicate::Plan>,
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
            let rule_id = predicates.expect("compiled predicate plan").id(rule);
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
        if schema.is_flat_host() {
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
                errors.append((issue.row, issue.field_index, field, issue.code.as_str()))?;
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

pub(super) fn validation_report_to_dict(
    py: Python<'_>,
    report: licanius_core::ValidationReport,
    fields: &[FieldSpec],
    report_names: &[Py<PyString>],
    predicates: Option<&licanius_core::predicate::Plan>,
    dataset: Option<crate::arrow::dataset::DatasetScan<'_>>,
) -> PyResult<Py<PyDict>> {
    let output = PyDict::new(py);
    use crate::arrow::dataset::DatasetScan;
    let totals = (report.error_count, report.samples.len());
    let (error_count, retained) = dataset
        .as_ref()
        .map_or(Ok(totals), |state| state.report_totals(totals.0, totals.1))?;
    set_validation_report_summary(&output, report.rows_examined, error_count, retained)?;
    let plan = report.plan;
    output.set_item("managed_bytes", plan.required_bytes)?;
    output.set_item("report_bytes", plan.report_bytes)?;
    output.set_item("field_view_bytes", plan.field_view_bytes)?;
    if plan.report_fill_bytes != 0 {
        output.set_item("report_fill_bytes", plan.report_fill_bytes)?;
    }
    output.set_item("sample_bytes", plan.sample_bytes)?;
    if plan.predicate_bytes != 0 {
        output.set_item("predicate_bytes", plan.predicate_bytes)?;
    }
    output.set_item("schema_bytes", plan.schema_bytes)?;
    if plan.exact_arithmetic_bytes != 0 {
        output.set_item("exact_arithmetic_bytes", plan.exact_arithmetic_bytes)?;
    }
    if plan.pattern_bytes != 0 {
        output.set_item("text_scratch_bytes", plan.pattern_bytes)?;
    }
    if plan.dictionary_cache_bytes != 0 {
        output.set_item("dictionary_cache_bytes", plan.dictionary_cache_bytes)?;
    }
    if plan.partition_bytes != 0 {
        output.set_item("partition_bytes", plan.partition_bytes)?;
        output.set_item("scheduler_bytes", plan.scheduler_bytes)?;
    }
    if plan.requested_workers != 1 {
        output.set_item("requested_workers", plan.requested_workers)?;
    }
    output.set_item("effective_workers", report.effective_workers)?;
    let backends = report.simd_backends();
    if !backends.is_empty() {
        output.set_item("simd_backends", PyTuple::new(py, backends.iter().copied())?)?;
    }
    if let Some(summary) = &report.summary {
        output.set_item("summary_bytes", plan.summary_bytes)?;
        output.set_item(
            "failure_summary",
            render_combined_summary(
                py,
                summary,
                dataset.as_ref().and_then(DatasetScan::summary),
                |index| fields.get(index).map(|field| field.name.as_str()),
            )?,
        )?;
    }
    if let Some(state) = &dataset {
        state.add_capacities(&output)?;
    }
    let mut details = dataset.as_ref().map(DatasetScan::details);
    let field_name = |index: usize| fields.get(index).map(|field| field.name.as_str());
    let errors = PyList::empty(py);
    // Only the engine's fixed diagnostic labels enter this call-local cache.
    let mut code_names = [const { None }; ErrorCode::COUNT];
    for sample in report.samples {
        if let Some(details) = &mut details
            && !details.emit_before(&errors, Some(sample.row), field_name)?
        {
            break;
        }
        let label = &*code_names[sample.code as usize - 1]
            .get_or_insert_with(|| PyString::new(py, sample.code.as_str()));
        if let Some(rule) = sample.rule() {
            let rule_id = predicates.expect("compiled predicate plan").id(rule);
            errors.append((
                sample.row,
                py.None(),
                py.None(),
                label,
                (),
                false,
                py.None(),
                rule_id,
            ))?;
            continue;
        }
        let field = report_names[sample.field_index as usize].bind(py);
        if let Some(component) = sample.component() {
            errors.append((
                sample.row,
                sample.field_index,
                field,
                label,
                py.None(),
                false,
                component.as_str(),
            ))?;
        } else {
            errors.append((sample.row, sample.field_index, field, label))?;
        }
    }
    if let Some(details) = &mut details {
        details.emit_before(&errors, None, field_name)?;
    }
    output.set_item("errors", errors)?;
    Ok(output.into())
}

pub(super) fn render_failure_summary<'py, 'name>(
    py: Python<'py>,
    summary: &FailureCounts,
    field_name: impl Fn(usize) -> Option<&'name str>,
) -> PyResult<Bound<'py, PyList>> {
    render_combined_summary(py, summary, None, field_name)
}

pub(super) fn render_combined_summary<'py, 'name>(
    py: Python<'py>,
    ordinary: &FailureCounts,
    dataset: Option<&licanius_core::dataset::Summary>,
    field_name: impl Fn(usize) -> Option<&'name str>,
) -> PyResult<Bound<'py, PyList>> {
    let mut ordinary = ordinary.entries().peekable();
    let mut dataset = dataset
        .into_iter()
        .flat_map(|summary| summary.entries())
        .peekable();
    let entries = std::iter::from_fn(|| {
        let sort_key = |(index, code, _): (Option<usize>, ErrorCode, u64)| {
            (index.unwrap_or(usize::MAX), code.as_str())
        };
        if dataset.peek().is_some_and(|entry| {
            ordinary
                .peek()
                .is_none_or(|other| sort_key(*entry) < sort_key(*other))
        }) {
            dataset.next()
        } else {
            ordinary.next()
        }
    });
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

pub(super) fn schema_report_to_dict(
    py: Python<'_>,
    report: licanius_core::SchemaReport,
) -> PyResult<Py<PyDict>> {
    let output = PyDict::new(py);
    output.set_item("issue_count", report.issue_count)?;
    output.set_item("valid", report.issue_count == 0)?;
    output.set_item("truncated", report.issue_count > report.issues.len() as u64)?;
    output.set_item("managed_bytes", report.managed_bytes)?;
    output.set_item("report_bytes", report.report_bytes)?;
    output.set_item("sample_bytes", report.sample_bytes)?;
    let lookup_bytes = report.managed_bytes - report.report_bytes - report.sample_bytes;
    if lookup_bytes != 0 {
        output.set_item("schema_name_lookup_bytes", lookup_bytes)?;
    }
    let issues = PyList::empty(py);
    for issue in report.issues {
        let item = PyDict::new(py);
        item.set_item("code", issue.code.as_str())?;
        item.set_item("name", issue.name.as_str())?;
        item.set_item("declaration_index", issue.declaration_index)?;
        item.set_item("source_index", issue.source_index)?;
        item.set_item(
            "expected_type",
            issue.expected_type.as_ref().map(|value| value.as_str()),
        )?;
        item.set_item(
            "actual_type",
            issue.actual_type.as_ref().map(|value| value.as_str()),
        )?;
        issues.append(item)?;
    }
    output.set_item("issues", issues)?;
    Ok(output.into())
}

pub(super) fn schema_mismatch(py: Python<'_>, report: licanius_core::SchemaReport) -> PyErr {
    let error = NativeSchemaMismatchError::new_err(format!(
        "Arrow schema has {} compatibility issue(s)",
        report.issue_count
    ));
    if let Ok(details) = schema_report_to_dict(py, report) {
        let _ = error.value(py).setattr("report", details);
    }
    error
}
