use licanius_core::{BoundedText, CompiledSchema, ErrorCode, FailureCounts};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PyString, PyTuple};

use crate::NativeSchemaMismatchError;

use licanius_pyo3::wire::{CapacityCache, ReportCapacities, ValidationWire};

pub(crate) fn render_validation_report(
    py: Python<'_>,
    report: licanius_core::ValidationReport,
    schema: &CompiledSchema,
    report_names: &[Py<PyString>],
    dataset: Option<crate::arrow::dataset::DatasetScan<'_>>,
    capacities: Option<&CapacityCache>,
) -> PyResult<Py<PyTuple>> {
    use crate::arrow::dataset::DatasetScan;
    let fields = schema.fields();
    let predicates = schema.predicates();
    let plan = report.plan;
    let mut wire = ValidationWire {
        rows: report.rows_examined,
        count: report.error_count,
        managed: plan.required_bytes,
        requested: plan.requested_workers,
        effective: report.effective_workers,
        layout: crate::REPORT_LAYOUT,
        capacities: ReportCapacities {
            report: plan.report_bytes,
            fields: plan.field_view_bytes,
            samples: plan.sample_bytes,
            report_fill: plan.report_fill_bytes,
            schema: plan.schema_bytes,
            partitions: plan.partition_bytes,
            scheduler: plan.scheduler_bytes,
            predicates: plan.predicate_bytes,
            summary: plan.summary_bytes,
            exact_arithmetic: plan.exact_arithmetic_bytes,
            text: plan.pattern_bytes,
            dictionary_cache: plan.dictionary_cache_bytes,
            ..Default::default()
        },
    };
    if let Some(state) = &dataset {
        state.extend_report(&mut wire)?;
    }
    let backends = report.simd_backends();
    let summary = report
        .summary
        .as_ref()
        .map(|summary| {
            render_combined_summary(
                py,
                summary,
                dataset.as_ref().and_then(DatasetScan::summary),
                |index| fields.get(index).map(|field| field.name.as_str()),
            )
        })
        .transpose()?;

    let field_name = |index: usize| fields.get(index).map(|field| field.name.as_str());
    // Only the engine's fixed diagnostic labels enter this call-local cache.
    let mut code_names = [const { None }; ErrorCode::COUNT];
    // Without exact components, predicate IDs or dataset merges, the
    // final length and four-slot shape are known before packing any item.
    if dataset.is_none() && predicates.is_none() && !schema.has_exact_rules() {
        let errors = PyTuple::new(
            py,
            report.samples.iter().map(|sample| {
                let label = code_names[sample.code as usize - 1]
                    .get_or_insert_with(|| PyString::new(py, sample.code.as_str()));
                (
                    sample.row,
                    sample.field_index,
                    report_names[sample.field_index as usize].bind(py),
                    label.clone(),
                )
            }),
        )?;
        return wire.pack_tuple(errors, backends, summary, capacities);
    }
    let mut details = dataset.as_ref().map(DatasetScan::details);
    let errors = PyList::empty(py);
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
    wire.pack(errors, backends, summary, capacities)
}

pub(crate) fn render_combined_summary<'py, 'name>(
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

pub(crate) fn schema_report_to_dict(
    py: Python<'_>,
    mut report: licanius_core::SchemaReport,
    summary_cap: Option<usize>,
    concurrent_bytes: usize,
) -> PyResult<Py<PyDict>> {
    let output = PyDict::new(py);
    output.set_item("issue_count", report.issue_count)?;
    output.set_item("valid", report.issue_count == 0)?;
    let detail_cap = summary_cap.unwrap_or(report.issues.len());
    output.set_item("truncated", report.issue_count > detail_cap as u64)?;
    let managed = report
        .managed_bytes
        .checked_add(concurrent_bytes)
        .ok_or_else(|| {
            crate::errors::invalid_option(licanius_core::CoreError::WorkspaceOverflow)
        })?;
    output.set_item("managed_bytes", managed)?;
    if concurrent_bytes != 0 {
        output.set_item("concurrent_workspace_bytes", concurrent_bytes)?;
    }
    output.set_item("report_bytes", report.report_bytes)?;
    output.set_item("sample_bytes", report.sample_bytes)?;
    let lookup_bytes = report.managed_bytes - report.report_bytes - report.sample_bytes;
    if lookup_bytes != 0 {
        output.set_item("schema_name_lookup_bytes", lookup_bytes)?;
    }
    let issues = PyList::empty(py);
    for issue in report.issues.iter().take(detail_cap) {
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
    if summary_cap.is_some() {
        let key =
            |issue: &licanius_core::SchemaIssue| (issue.declaration_index, issue.code.as_str());
        report.issues.sort_unstable_by_key(key);
        let groups = report
            .issues
            .chunk_by(|left, right| key(left) == key(right));
        let buckets = PyList::empty(py);
        for group in groups {
            let (index, code) = key(&group[0]);
            buckets.append((index, py.None(), code, group.len()))?;
        }
        output.set_item("failure_summary", PyTuple::new(py, buckets.iter())?)?;
    }
    Ok(output.into())
}

pub(crate) fn schema_mismatch(
    py: Python<'_>,
    report: licanius_core::SchemaReport,
    summary_cap: Option<usize>,
    concurrent_bytes: usize,
) -> PyErr {
    let error = NativeSchemaMismatchError::new_err(format!(
        "Arrow schema has {} compatibility issue(s)",
        report.issue_count
    ));
    if let Ok(details) = schema_report_to_dict(py, report, summary_cap, concurrent_bytes) {
        let _ = error.value(py).setattr("report", details);
    }
    error
}
