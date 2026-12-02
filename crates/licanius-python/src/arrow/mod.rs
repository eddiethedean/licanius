//! Arrow protocol selection, metadata preflight, and batch-scoped execution.
use arrow_array::{Array, RecordBatch, StructArray};
use arrow_schema::Schema;
use licanius_core::{
    ArrowExecution, CompiledSchema, SchemaBudget, SchemaIssue, SchemaPlan, SchemaReport,
    WorkspacePlan, compare_schema, reserve_schema_issues,
};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::PyDict;
use std::panic::{AssertUnwindSafe, catch_unwind};

use crate::errors::{
    InputLimit, NativeCountOverflowError, NativeProducerError, NativeUnsupportedInputError,
    invalid_option, map_core_error, map_schema_error, memory_budget_error,
};
use crate::protocol::optional_protocol;
use crate::reports::{schema_mismatch, schema_report_to_dict, validation_report_to_dict};
use crate::validate_count;

mod capsule;
mod metadata;
mod stream;

use capsule::{
    import_array, import_schema_capsule, take_schema_capsule, take_stream_capsule,
    unpack_capsule_pair,
};
use metadata::import_record_schema;
use stream::RecordStream;

#[derive(Clone, Copy)]
pub(super) struct SchemaRequest {
    pub(super) max_errors: usize,
    pub(super) memory_budget: usize,
}

pub(super) struct ArrowRequest {
    pub(super) metadata: SchemaRequest,
    pub(super) max_batches: Option<usize>,
    pub(super) workers: usize,
    pub(super) summarize: bool,
}

/// Workspace held before accessing a producer's metadata.
struct SchemaReservation {
    max_errors: usize,
    plan: SchemaPlan,
    issues: Vec<SchemaIssue>,
}

impl SchemaReservation {
    fn reserve(py: Python<'_>, request: SchemaRequest, required_bytes: usize) -> PyResult<Self> {
        let issues = reserve_schema_issues(request.max_errors)
            .map_err(|_| memory_budget_error(py, required_bytes, request.memory_budget))?;
        let plan = SchemaPlan::for_cap(issues.capacity()).map_err(invalid_option)?;
        Ok(Self {
            max_errors: request.max_errors,
            plan,
            issues,
        })
    }

    fn compare(
        self,
        py: Python<'_>,
        expected: &CompiledSchema,
        actual: &Schema,
        budget: SchemaBudget,
    ) -> PyResult<SchemaReport> {
        compare_schema(
            expected,
            actual,
            self.max_errors,
            self.plan,
            self.issues,
            budget,
        )
        .map_err(|error| map_schema_error(py, error, budget.limit))
    }

    fn require_match(
        self,
        py: Python<'_>,
        expected: &CompiledSchema,
        actual: &Schema,
        plan: WorkspacePlan,
        memory_budget: usize,
    ) -> PyResult<()> {
        let report = self.compare(
            py,
            expected,
            actual,
            SchemaBudget {
                other_bytes: plan.required_bytes - plan.schema_bytes,
                limit: memory_budget,
            },
        )?;
        if report.issue_count == 0 {
            Ok(())
        } else {
            Err(schema_mismatch(py, report))
        }
    }
}

struct ArrowCall<'a> {
    schema: &'a CompiledSchema,
    reservation: SchemaReservation,
    plan: WorkspacePlan,
    max_batches: Option<usize>,
    memory_budget: usize,
}

pub(super) fn validate_many(
    schema: &CompiledSchema,
    source: &Bound<'_, PyAny>,
    request: ArrowRequest,
) -> PyResult<Py<PyDict>> {
    let py = source.py();
    let SchemaRequest {
        max_errors,
        memory_budget,
    } = request.metadata;
    validate_count(max_errors)?;
    let plan = WorkspacePlan::new(
        schema.fields().len(),
        max_errors,
        request.workers,
        request.summarize,
    )
    .map_err(invalid_option)?;
    if plan.required_bytes > memory_budget {
        return Err(memory_budget_error(py, plan.required_bytes, memory_budget));
    }
    let execution = ArrowExecution::try_new(schema.fields().len(), max_errors, plan)
        .map_err(|_| memory_budget_error(py, plan.required_bytes, memory_budget))?;
    let reservation = SchemaReservation::reserve(py, request.metadata, plan.required_bytes)?;
    let plan = execution
        .actual_plan(reservation.plan.required_bytes)
        .map_err(invalid_option)?;
    if plan.required_bytes > memory_budget {
        return Err(memory_budget_error(py, plan.required_bytes, memory_budget));
    }
    let call = ArrowCall {
        schema,
        reservation,
        plan,
        max_batches: request.max_batches,
        memory_budget,
    };
    let work = AssertUnwindSafe(|| {
        if let Some(method) = optional_protocol(source, intern!(py, "__arrow_c_stream__"))? {
            let capsule = method.call0()?;
            return validate_stream(py, &capsule, call, execution);
        }
        if let Some(method) = optional_protocol(source, intern!(py, "__arrow_c_array__"))? {
            let pair = method.call0()?;
            return validate_array(py, &pair, call, execution);
        }
        Err(NativeUnsupportedInputError::new_err(
            "source implements neither __arrow_c_stream__ nor __arrow_c_array__",
        ))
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
    metadata: &Bound<'_, PyAny>,
    request: SchemaRequest,
) -> PyResult<Py<PyDict>> {
    let py = metadata.py();
    let SchemaRequest {
        max_errors,
        memory_budget,
    } = request;
    validate_count(max_errors)?;
    let plan = SchemaPlan::for_cap(max_errors).map_err(invalid_option)?;
    if plan.required_bytes > memory_budget {
        return Err(memory_budget_error(py, plan.required_bytes, memory_budget));
    }
    let reservation = SchemaReservation::reserve(py, request, plan.required_bytes)?;
    let reserved_bytes = reservation.plan.required_bytes;
    if reserved_bytes > memory_budget {
        return Err(memory_budget_error(py, reserved_bytes, memory_budget));
    }
    let method =
        optional_protocol(metadata, intern!(py, "__arrow_c_schema__"))?.ok_or_else(|| {
            NativeUnsupportedInputError::new_err("metadata does not implement __arrow_c_schema__")
        })?;
    let schema_capsule = method.call0()?;
    let arrow_schema = import_schema_capsule(py, &schema_capsule)?;
    let report = reservation.compare(
        py,
        schema,
        &arrow_schema,
        SchemaBudget {
            other_bytes: 0,
            limit: memory_budget,
        },
    )?;
    schema_report_to_dict(py, report)
}

fn validate_array(
    py: Python<'_>,
    pair: &Bound<'_, PyAny>,
    call: ArrowCall<'_>,
    mut execution: ArrowExecution,
) -> PyResult<Py<PyDict>> {
    let ArrowCall {
        schema,
        reservation,
        plan,
        max_batches,
        memory_budget,
    } = call;
    let (schema_capsule, array_capsule) = unpack_capsule_pair(pair)?;
    let ffi_schema = take_schema_capsule(py, &schema_capsule)?;
    let arrow_schema = import_record_schema(&ffi_schema, |error| {
        NativeUnsupportedInputError::new_err(error.to_string())
    })?;
    reservation.require_match(py, schema, &arrow_schema, plan, memory_budget)?;
    if max_batches == Some(0) {
        return Err(InputLimit::Batches.exceeded(py, 0));
    }
    let batch = import_array(py, &array_capsule, arrow_schema)?;
    scan_arrow_batch(py, schema, &batch, &mut execution, memory_budget)?;
    validation_report_to_dict(py, execution.finish(plan), schema.fields())
}

fn validate_stream(
    py: Python<'_>,
    capsule: &Bound<'_, PyAny>,
    call: ArrowCall<'_>,
    mut execution: ArrowExecution,
) -> PyResult<Py<PyDict>> {
    let ArrowCall {
        schema,
        reservation,
        plan,
        max_batches,
        memory_budget,
    } = call;
    let stream = take_stream_capsule(py, capsule)?;
    let mut reader = RecordStream::try_new(stream)?;
    let actual_schema = reader.schema();
    reservation.require_match(py, schema, actual_schema.as_ref(), plan, memory_budget)?;

    let mut batches = 0usize;
    loop {
        py.check_signals()?;
        if let Some(limit) = max_batches.filter(|&limit| batches >= limit) {
            if reader.probe_batch()? {
                return Err(InputLimit::Batches.exceeded(py, limit));
            }
            break;
        }
        let Some(batch) = reader.next_batch()? else {
            break;
        };
        scan_arrow_batch(py, schema, &batch, &mut execution, memory_budget)?;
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
    memory_budget: usize,
) -> PyResult<()> {
    // The scoped native operation borrows the imported batch. All tasks
    // complete before detach returns and before the attached owner can drop.
    py.check_signals()?;
    if batch.num_rows() != 0 {
        py.detach(|| execution.add_batch(schema, batch))
            .map_err(|error| map_core_error(py, error, memory_budget))?;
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
