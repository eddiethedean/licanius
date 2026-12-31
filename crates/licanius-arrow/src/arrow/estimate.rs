//! Workspace planning for strict Arrow validation.
use licanius_core::{CompiledSchema, CoreError, SchemaPlan, nested::NestedSchema};
use licanius_pyo3::estimate::EstimateFields;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyTuple};

use crate::errors::{NativeInvalidOptionError, invalid_option};
use crate::validate_count;

pub(crate) fn metadata_fields(
    py: Python<'_>,
    nested: Option<&NestedSchema>,
    max_errors: usize,
    selection: Option<&super::text::Selection>,
) -> PyResult<Py<PyDict>> {
    validate_count(max_errors)?;
    let selection_bytes = selection.map_or(0, super::text::Selection::metadata_bytes);
    let plan = SchemaPlan::for_cap(max_errors).map_err(invalid_option)?;
    let scratch = if let Some(tree) = nested {
        super::nested::SCHEMA_SCRATCH + tree.extension_scratch
    } else {
        licanius_core::exact::SCHEMA_PREFLIGHT_BYTES
    };
    let required = plan
        .required_bytes
        .checked_add(scratch)
        .and_then(|bytes| bytes.checked_add(selection_bytes))
        .ok_or_else(|| invalid_option(CoreError::WorkspaceOverflow))?;
    let mut categories = vec![
        ("schema_report", plan.report_bytes + scratch),
        ("schema_issue_samples", plan.sample_bytes),
    ];
    if selection_bytes != 0 {
        categories.push(("concurrent_workspace", selection_bytes));
    }
    let result = PyDict::new(py);
    result.set_item("required_bytes", required)?;
    result.set_item("estimate", "exact_for_matching_declared_schemas")?;
    result.set_item("effective_workers_upper_bound", 1)?;
    result.set_item("capacities", PyTuple::new(py, categories)?)?;
    Ok(result.unbind())
}

pub(crate) fn strict_fields(
    schema: &CompiledSchema,
    nested: Option<&NestedSchema>,
    max_errors: usize,
    workers: usize,
    summarize: bool,
) -> PyResult<EstimateFields> {
    validate_count(max_errors)?;
    if !(1..=64).contains(&workers) {
        return Err(NativeInvalidOptionError::new_err(
            "workers must be between 1 and 64",
        ));
    }
    let mut fields = if let Some(nested) = nested {
        let plan = super::estimate_nested_workspace(schema, nested, max_errors, summarize)?;
        EstimateFields {
            required_bytes: plan.required_bytes,
            report_bytes: plan.report_bytes,
            sample_bytes: plan.sample_bytes,
            schema_bytes: plan.schema_bytes,
            summary_bytes: plan.summary_bytes,
            text_scratch_bytes: plan.text_bytes,
            exact_arithmetic_bytes: licanius_core::exact::arithmetic_bytes(schema),
            estimate: "exact_for_nested_serial_traversal",
            predicate_bytes: plan.predicate_bytes,
            route_fields: [
                Some(("nested_path_bytes", plan.path_bytes)),
                None,
                None,
                None,
                None,
            ],
            ..EstimateFields::serial()
        }
    } else {
        let plan = licanius_core::WorkspacePlan::with_deferred_schema_issues(
            schema,
            max_errors,
            if schema.dataset().is_some() {
                1
            } else {
                workers
            },
            summarize,
        )
        .map_err(invalid_option)?;
        EstimateFields {
            required_bytes: plan.required_bytes,
            report_bytes: plan.report_bytes,
            field_view_bytes: plan.field_view_bytes,
            sample_bytes: plan.sample_bytes,
            schema_bytes: plan.schema_bytes,
            summary_bytes: plan.summary_bytes,
            text_scratch_bytes: plan.pattern_bytes,
            exact_arithmetic_bytes: plan.exact_arithmetic_bytes,
            effective_workers_upper_bound: plan.effective_workers_upper_bound,
            estimate: if plan.effective_workers_upper_bound > 1 {
                "conservative_for_requested_workers"
            } else {
                "exact_for_matching_declared_schemas"
            },
            route_fields: [
                Some(("report_fill_bytes", plan.report_fill_bytes)),
                Some(("dictionary_cache_bytes", plan.dictionary_cache_bytes)),
                Some(("partition_bytes", plan.partition_bytes)),
                Some(("scheduler_bytes", plan.scheduler_bytes)),
                Some(("predicate_bytes", plan.predicate_bytes)),
            ],
            ..EstimateFields::serial()
        }
    };
    if let Some(dataset) = schema.dataset() {
        let root_fields = nested.map_or(schema.fields().len(), |tree| tree.root_field_count());
        let capacity = dataset
            .capacity(root_fields, max_errors, summarize)
            .map_err(invalid_option)?;
        fields.required_bytes = fields
            .required_bytes
            .checked_add(capacity.total)
            .ok_or_else(|| invalid_option(licanius_core::CoreError::WorkspaceOverflow))?;
        fields.dataset_bytes = capacity.state;
        fields.sample_bytes += capacity.samples;
        fields.summary_bytes += capacity.summary;
    }
    Ok(fields)
}

pub(crate) fn text_fields(
    schema: &CompiledSchema,
    selection: &super::text::Selection,
    max_errors: usize,
    workers: usize,
    summarize: bool,
) -> PyResult<EstimateFields> {
    let plan = selection.plan(schema, max_errors, workers, summarize)?;
    Ok(EstimateFields {
        required_bytes: plan.required_bytes,
        report_bytes: plan.report_bytes,
        field_view_bytes: plan.field_view_bytes,
        sample_bytes: plan.sample_bytes,
        schema_bytes: plan.schema_bytes,
        summary_bytes: plan.summary_bytes,
        text_scratch_bytes: plan.pattern_bytes,
        exact_arithmetic_bytes: plan.exact_arithmetic_bytes,
        effective_workers_upper_bound: plan.effective_workers_upper_bound,
        estimate: "exact_for_matching_declared_schemas",
        route_fields: [
            Some(("report_fill_bytes", plan.report_fill_bytes)),
            Some(("partition_bytes", plan.partition_bytes)),
            Some(("scheduler_bytes", plan.scheduler_bytes)),
            Some(("predicate_bytes", plan.predicate_bytes)),
            None,
        ],
        ..EstimateFields::serial()
    })
}
