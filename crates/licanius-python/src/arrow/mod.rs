//! Arrow protocol selection, metadata preflight, and batch-scoped execution.
use arrow_array::{Array, RecordBatch, StructArray};
use licanius_core::{
    ArrowExecution, CompiledSchema, SchemaBudget, SchemaPlan, WorkspacePlan, compare_schema,
    reserve_schema_issues,
};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::PyDict;
use std::panic::{AssertUnwindSafe, catch_unwind};

use crate::protocol::optional_protocol;
use crate::reports::{schema_mismatch, schema_report_to_dict, validation_report_to_dict};
use crate::{
    NativeCountOverflowError, NativeInvalidOptionError, NativeLimitExceededError,
    NativeProducerError, NativeUnsupportedInputError, map_core_error, map_schema_error,
    memory_budget_error, validate_count,
};

mod capsule;
mod metadata;
mod stream;

use capsule::{
    import_array, import_schema_capsule, take_schema_capsule, take_stream_capsule,
    unpack_capsule_pair,
};
use metadata::import_record_schema;
use stream::RecordStream;

struct StreamValidationContext<'a> {
    schema: &'a CompiledSchema,
    max_errors: usize,
    max_batches: Option<usize>,
    memory_budget: usize,
    plan: WorkspacePlan,
    schema_plan: SchemaPlan,
    schema_issues: Vec<licanius_core::SchemaIssue>,
}

pub(super) fn validate_many(
    schema: &CompiledSchema,
    source: &Bound<'_, PyAny>,
    max_errors: usize,
    memory_budget: usize,
    max_batches: Option<usize>,
    workers: usize,
    summarize: bool,
) -> PyResult<Py<PyDict>> {
    let py = source.py();
    validate_count(max_errors)?;
    let plan = WorkspacePlan::new(schema.fields().len(), max_errors, workers, summarize)
        .map_err(NativeInvalidOptionError::new_err)?;
    if plan.required_bytes > memory_budget {
        return Err(memory_budget_error(py, plan.required_bytes, memory_budget));
    }
    let execution = ArrowExecution::try_new(schema.fields().len(), max_errors, plan)
        .map_err(|_| memory_budget_error(py, plan.required_bytes, memory_budget))?;
    let schema_plan = SchemaPlan::for_cap(max_errors).map_err(NativeInvalidOptionError::new_err)?;
    let schema_issues = reserve_schema_issues(max_errors)
        .map_err(|_| memory_budget_error(py, plan.required_bytes, memory_budget))?;
    let schema_bytes = schema_plan
        .report_bytes
        .checked_add(
            schema_issues
                .capacity()
                .checked_mul(licanius_core::SCHEMA_ISSUE_BYTES)
                .ok_or_else(|| NativeInvalidOptionError::new_err("workspace size overflow"))?,
        )
        .ok_or_else(|| NativeInvalidOptionError::new_err("workspace size overflow"))?;
    let plan = execution
        .actual_plan(schema_bytes)
        .map_err(NativeInvalidOptionError::new_err)?;
    if plan.required_bytes > memory_budget {
        return Err(memory_budget_error(py, plan.required_bytes, memory_budget));
    }
    let work = AssertUnwindSafe(|| {
        let mut execution = execution;
        let stream = optional_protocol(source, intern!(py, "__arrow_c_stream__"))?;
        if let Some(method) = stream {
            let capsule = method.call0()?;
            validate_stream(
                py,
                capsule.as_any(),
                StreamValidationContext {
                    schema,
                    max_errors,
                    max_batches,
                    memory_budget,
                    plan,
                    schema_plan,
                    schema_issues,
                },
                execution,
            )
        } else {
            match optional_protocol(source, intern!(py, "__arrow_c_array__"))? {
                Some(method) => {
                    let result = method.call0()?;
                    let (schema_capsule, array_capsule) = unpack_capsule_pair(&result)?;
                    let ffi_schema = take_schema_capsule(py, &schema_capsule)?;
                    let arrow_schema = import_record_schema(&ffi_schema, |error| {
                        NativeUnsupportedInputError::new_err(error.to_string())
                    })?;
                    let report = compare_schema(
                        schema,
                        &arrow_schema,
                        max_errors,
                        schema_plan,
                        schema_issues,
                        SchemaBudget {
                            other_bytes: plan.required_bytes - plan.schema_bytes,
                            limit: memory_budget,
                        },
                    )
                    .map_err(|error| map_schema_error(py, error))?;
                    if report.issue_count > 0 {
                        return Err(schema_mismatch(py, report));
                    }
                    if max_batches == Some(0) {
                        return Err(NativeLimitExceededError::new_err(
                            "max_batches exceeded (0)",
                        ));
                    }
                    let batch = import_array(py, &array_capsule, arrow_schema)?;
                    scan_arrow_batch(py, schema, &batch, &mut execution)?;
                    validation_report_to_dict(py, execution.finish(plan), schema.fields())
                }
                None => Err(NativeUnsupportedInputError::new_err(
                    "source implements neither __arrow_c_stream__ nor __arrow_c_array__",
                )),
            }
        }
    });
    match catch_unwind(work) {
        Ok(result) => result,
        Err(_) => Err(NativeProducerError::new_err(
            "native validation failed safely after an internal panic",
        )),
    }
}

pub(super) fn check_schema(
    schema: &CompiledSchema,
    py: Python<'_>,
    metadata: &Bound<'_, PyAny>,
    max_errors: usize,
    memory_budget: usize,
) -> PyResult<Py<PyDict>> {
    validate_count(max_errors)?;
    let plan = SchemaPlan::for_cap(max_errors).map_err(NativeInvalidOptionError::new_err)?;
    if plan.required_bytes > memory_budget {
        return Err(memory_budget_error(py, plan.required_bytes, memory_budget));
    }
    let issues = reserve_schema_issues(max_errors)
        .map_err(|_| memory_budget_error(py, plan.required_bytes, memory_budget))?;
    let actual_required = plan
        .report_bytes
        .checked_add(
            issues
                .capacity()
                .checked_mul(licanius_core::SCHEMA_ISSUE_BYTES)
                .ok_or_else(|| NativeInvalidOptionError::new_err("workspace size overflow"))?,
        )
        .ok_or_else(|| NativeInvalidOptionError::new_err("workspace size overflow"))?;
    if actual_required > memory_budget {
        return Err(memory_budget_error(py, actual_required, memory_budget));
    }
    let method =
        optional_protocol(metadata, intern!(py, "__arrow_c_schema__"))?.ok_or_else(|| {
            NativeUnsupportedInputError::new_err("metadata does not implement __arrow_c_schema__")
        })?;
    let schema_capsule = method.call0()?;
    let arrow_schema = import_schema_capsule(py, schema_capsule.as_any())?;
    let report = compare_schema(
        schema,
        &arrow_schema,
        max_errors,
        plan,
        issues,
        SchemaBudget {
            other_bytes: 0,
            limit: memory_budget,
        },
    )
    .map_err(|error| map_schema_error(py, error))?;
    schema_report_to_dict(py, report)
}

fn validate_stream(
    py: Python<'_>,
    capsule: &Bound<'_, PyAny>,
    context: StreamValidationContext<'_>,
    mut execution: ArrowExecution,
) -> PyResult<Py<PyDict>> {
    let StreamValidationContext {
        schema,
        max_errors,
        max_batches,
        memory_budget,
        plan,
        schema_plan,
        schema_issues,
    } = context;
    let stream = take_stream_capsule(py, capsule)?;
    let mut reader = RecordStream::try_new(stream)?;
    let actual_schema = reader.schema();
    let report = compare_schema(
        schema,
        actual_schema.as_ref(),
        max_errors,
        schema_plan,
        schema_issues,
        SchemaBudget {
            other_bytes: plan.required_bytes - plan.schema_bytes,
            limit: memory_budget,
        },
    )
    .map_err(|error| map_schema_error(py, error))?;
    if report.issue_count > 0 {
        return Err(schema_mismatch(py, report));
    }
    let mut batches = 0usize;
    loop {
        py.check_signals()?;
        if let Some(limit) = max_batches.filter(|&limit| batches >= limit) {
            if reader.probe_batch()? {
                return Err(NativeLimitExceededError::new_err(format!(
                    "max_batches exceeded ({limit})"
                )));
            }
            break;
        }
        let Some(batch) = reader.next_batch()? else {
            break;
        };
        scan_arrow_batch(py, schema, &batch, &mut execution)?;
        batches = batches
            .checked_add(1)
            .ok_or_else(|| NativeCountOverflowError::new_err("batch count overflow"))?;
    }
    py.check_signals()?;
    validation_report_to_dict(py, execution.finish(plan), schema.fields())
}

fn scan_arrow_batch(
    py: Python<'_>,
    schema: &CompiledSchema,
    batch: &RecordBatch,
    execution: &mut ArrowExecution,
) -> PyResult<()> {
    // The scoped native operation borrows the imported batch. All tasks
    // complete before detach returns and before the attached owner can drop.
    py.check_signals()?;
    if batch.num_rows() != 0 {
        py.detach(|| execution.add_batch(schema, batch))
            .map_err(map_core_error)?;
    }
    py.check_signals()
}

fn ensure_nonnull_record_root(root: &StructArray) -> PyResult<()> {
    if root.null_count() != 0 {
        return Err(NativeUnsupportedInputError::new_err(
            "Arrow record root may not contain null rows",
        ));
    }
    Ok(())
}
