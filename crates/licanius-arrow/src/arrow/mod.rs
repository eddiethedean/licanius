//! Arrow protocol selection, metadata preflight, and batch-scoped execution.
pub(super) use array::ImportSchema;
use arrow_array::{Array, StructArray};
use licanius_core::exact::SCHEMA_PREFLIGHT_BYTES;
use licanius_core::{
    ArrowExecution, CompiledSchema, SchemaBudget, SchemaIssue, SchemaPlan, SchemaReport,
    WorkspacePlan, compare_text_schema_fields, reserve_schema_issues,
};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyString, PyTuple};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::OnceLock;

use crate::errors::{
    InputLimit, NativeCountOverflowError, NativeProducerError, NativeUnsupportedInputError,
    invalid_option, map_core_error, map_schema_error, memory_budget_error,
};
use crate::protocol::optional_protocol;
use crate::reports::{pack_schema_report, render_validation_report, schema_mismatch};
use crate::validate_count;

mod array;
mod capsule;
pub(crate) mod dataset;
pub(crate) mod estimate;
mod metadata;
mod nested;
pub(crate) mod project;
mod stream;
pub(super) mod text;

use capsule::{take_array_capsule, take_schema_capsule, take_stream_capsule, unpack_capsule_pair};
use dataset::DatasetScan;
use metadata::RecordSchema;
use project::RawSource;
use stream::{BatchInput, RecordStream};

pub(super) fn schema_probe(capsule: &Bound<'_, PyAny>) -> PyResult<bool> {
    capsule::inspect_schema_capsule(capsule, |schema| {
        RecordSchema::new(schema).map_err(|error| map_core_error(capsule.py(), error, 0))?;
        metadata::preflight_schema(schema).map_err(|error| map_core_error(capsule.py(), error, 0))
    })
}

pub(super) fn schema_column_names<'py>(
    capsule: &Bound<'py, PyAny>,
    spellings: &Bound<'py, pyo3::types::PyTuple>,
    budget: usize,
) -> PyResult<(usize, Bound<'py, pyo3::types::PyList>)> {
    // Consume this temporary view so a Python exception can retain the
    // capsule object without retaining the producer's metadata.
    let schema = take_schema_capsule(capsule.py(), capsule)?;
    let record =
        RecordSchema::new(&schema).map_err(|error| map_core_error(capsule.py(), error, budget))?;
    record.column_names(spellings, budget)
}

/// Arrow import layout cached independently from Python field-key ownership.
#[derive(Default)]
pub(super) struct ArrowSchemaState {
    import_schema: OnceLock<ImportSchema>,
    report_capacities: licanius_pyo3::wire::CapacityCache,
}

impl ArrowSchemaState {
    pub(crate) fn import_schema(
        &self,
        schema: &CompiledSchema,
        nested: Option<&licanius_core::nested::NestedSchema>,
    ) -> &ImportSchema {
        self.import_schema.get_or_init(|| {
            let logical = nested.map_or_else(
                || schema.arrow_import_schema(),
                |nested| nested.arrow_import_schema(),
            );
            ImportSchema::new(logical)
        })
    }
}

#[derive(Clone, Copy)]
pub(super) struct SchemaRequest {
    pub(super) max_errors: usize,
    pub(super) memory_budget: usize,
    pub(super) summarize: bool,
}

pub(super) struct ArrowRequest {
    pub(super) metadata: SchemaRequest,
    pub(super) max_logical_visits: Option<usize>,
    pub(super) max_batches: Option<usize>,
    pub(super) workers: usize,
    pub(super) summarize: bool,
    pub(super) after_batch: Option<Py<PyAny>>,
}

pub(super) use nested::estimate_workspace as estimate_nested_workspace;

/// Workspace held before accessing a producer's metadata.
struct SchemaReservation {
    max_errors: usize,
    issues: Vec<SchemaIssue>,
    summarize: bool,
}

impl SchemaReservation {
    fn reserve(py: Python<'_>, request: SchemaRequest, required_bytes: usize) -> PyResult<Self> {
        let issues = reserve_schema_issues(request.max_errors)
            .map_err(|_| memory_budget_error(py, required_bytes, request.memory_budget))?;
        Ok(Self {
            max_errors: request.max_errors,
            issues,
            summarize: request.summarize,
        })
    }

    fn compare(
        self,
        py: Python<'_>,
        expected: &CompiledSchema,
        actual: &RecordSchema<'_>,
        budget: SchemaBudget,
        text: &[Option<licanius_core::PrimitiveType>],
    ) -> PyResult<SchemaReport> {
        let scratch = SCHEMA_PREFLIGHT_BYTES;
        let other_bytes = budget
            .other_bytes
            .checked_add(scratch)
            .ok_or_else(|| invalid_option(licanius_core::CoreError::WorkspaceOverflow))?;
        actual
            .preflight_nested()
            .map_err(|error| map_core_error(py, error, budget.limit))?;
        let mut report = compare_text_schema_fields(
            expected,
            actual.len(),
            |index| actual.field(index),
            self.max_errors,
            self.issues,
            SchemaBudget {
                other_bytes,
                limit: budget.limit,
            },
            text,
        )
        .map_err(|error| map_schema_error(py, error, budget.limit))?;
        report.report_bytes += scratch;
        report.managed_bytes += scratch;
        Ok(report)
    }

    fn require_match(
        self,
        py: Python<'_>,
        expected: &CompiledSchema,
        actual: &RecordSchema<'_>,
        plan: WorkspacePlan,
        memory_budget: usize,
        text: &[Option<licanius_core::PrimitiveType>],
    ) -> PyResult<()> {
        let max_errors = self.max_errors;
        let summary_cap = self.summarize.then_some(max_errors);
        let budget = SchemaBudget {
            other_bytes: plan.required_bytes - plan.schema_bytes,
            limit: memory_budget,
        };
        let cap = max_errors.min(self.issues.capacity());
        let report = Self {
            max_errors: cap,
            issues: self.issues,
            summarize: self.summarize,
        }
        .compare(py, expected, actual, budget, text)?;
        if report.issue_count == 0 {
            return Ok(());
        }
        let report = complete_schema_details(
            py,
            report,
            max_errors,
            summary_cap.is_some(),
            budget,
            |max_errors, issues| {
                Self {
                    max_errors,
                    issues,
                    summarize: false,
                }
                .compare(py, expected, actual, budget, text)
            },
        )?;
        Err(schema_mismatch(py, report, summary_cap, budget.other_bytes))
    }
}

/// Reuse the borrowed schema when the first comparison's bounded sample is
/// too small. Release that sample before reserving the exact new capacity.
fn complete_schema_details(
    py: Python<'_>,
    report: SchemaReport,
    cap: usize,
    summarize: bool,
    budget: SchemaBudget,
    compare: impl FnOnce(usize, Vec<SchemaIssue>) -> PyResult<SchemaReport>,
) -> PyResult<SchemaReport> {
    let count = usize::try_from(report.issue_count)
        .map_err(|_| invalid_option(licanius_core::CoreError::WorkspaceOverflow))?;
    let needed = if summarize { count } else { count.min(cap) };
    if needed <= report.issues.len() {
        return Ok(report);
    }
    let required = SchemaPlan::for_cap(needed)
        .map_err(invalid_option)?
        .sample_bytes
        .checked_add(report.managed_bytes - report.sample_bytes)
        .and_then(|bytes| bytes.checked_add(budget.other_bytes))
        .ok_or_else(|| invalid_option(licanius_core::CoreError::WorkspaceOverflow))?;
    if required > budget.limit {
        return Err(memory_budget_error(py, required, budget.limit));
    }
    drop(report);
    let issues = reserve_schema_issues(needed)
        .map_err(|_| memory_budget_error(py, required, budget.limit))?;
    compare(needed, issues)
}

struct ArrowCall<'a> {
    schema: &'a CompiledSchema,
    arrow_schema: &'a ArrowSchemaState,
    report_names: &'a [Py<PyString>],
    reservation: SchemaReservation,
    max_batches: Option<usize>,
    memory_budget: usize,
    dataset: Option<DatasetScan<'a>>,
    requested_workers: usize,
    after_batch: Option<Py<PyAny>>,
}

pub(super) fn validate_many(
    schema: &CompiledSchema,
    nested: Option<&licanius_core::nested::NestedSchema>,
    arrow_schema: &ArrowSchemaState,
    report_names: &[Py<PyString>],
    source: &Bound<'_, PyAny>,
    request: ArrowRequest,
) -> PyResult<Py<PyTuple>> {
    if let Some(nested) = nested {
        return nested::validate_many(schema, nested, arrow_schema, source, request);
    }
    let py = source.py();
    let SchemaRequest {
        max_errors,
        memory_budget,
        summarize,
    } = request.metadata;
    validate_count(max_errors)?;
    if !(1..=64).contains(&request.workers) {
        return Err(invalid_option(licanius_core::CoreError::InvalidOption(
            "workers must be between 1 and 64",
        )));
    }
    let workers = if schema.dataset().is_some() {
        1
    } else {
        request.workers
    };
    let dataset = if schema.dataset().is_some() {
        let base = WorkspacePlan::with_deferred_schema_issues(
            schema,
            max_errors,
            workers,
            request.summarize,
        )
        .map_err(invalid_option)?;
        DatasetScan::reserve(
            py,
            schema,
            schema.fields().len(),
            base.required_bytes,
            &request,
        )?
    } else {
        None
    };
    let (execution, issues) = ArrowExecution::try_new_with_deferred_schema_issues(
        schema,
        max_errors,
        workers,
        request.summarize,
        memory_budget,
    )
    .map_err(|error| match error {
        licanius_core::CoreError::WorkspaceOverflow => invalid_option(error),
        error => map_core_error(py, error, memory_budget),
    })?;
    DatasetScan::combined_capacity(
        py,
        dataset.as_ref(),
        execution.plan().required_bytes,
        memory_budget,
    )?;
    let call = ArrowCall {
        schema,
        arrow_schema,
        report_names,
        reservation: SchemaReservation {
            max_errors,
            issues,
            summarize,
        },
        max_batches: request.max_batches,
        memory_budget,
        dataset,
        requested_workers: request.workers,
        after_batch: request.after_batch,
    };
    let work = AssertUnwindSafe(|| {
        if let Ok(raw) = source.cast::<RawSource>() {
            let input = raw.borrow_mut().scan_input(py)?;
            return validate_stream(py, input, call, execution);
        }
        if let Some(method) = optional_protocol(source, intern!(py, "__arrow_c_stream__"))? {
            let capsule = method.call0()?;
            let stream = RecordStream::try_new(take_stream_capsule(py, &capsule)?)?;
            return validate_stream(py, BatchInput::Stream(stream), call, execution);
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
    nested: Option<&licanius_core::nested::NestedSchema>,
    metadata: &Bound<'_, PyAny>,
    text: Option<&text::Selection>,
    request: SchemaRequest,
) -> PyResult<Py<PyTuple>> {
    if let Some(nested) = nested {
        return nested::check_schema(schema, nested, metadata, request);
    }
    let py = metadata.py();
    let SchemaRequest {
        max_errors,
        memory_budget,
        summarize,
    } = request;
    validate_count(max_errors)?;
    let selection_bytes = text.map_or(0, text::Selection::metadata_bytes);
    let layouts = text.map_or(&[][..], text::Selection::layouts);
    let required_for = |cap| {
        SchemaPlan::for_cap(cap)?
            .required_bytes
            .checked_add(SCHEMA_PREFLIGHT_BYTES)
            .and_then(|bytes| bytes.checked_add(selection_bytes))
            .ok_or(licanius_core::CoreError::WorkspaceOverflow)
    };
    let required = required_for(max_errors).map_err(invalid_option)?;
    if required > memory_budget {
        return Err(memory_budget_error(py, required, memory_budget));
    }
    let reservation = SchemaReservation::reserve(py, request, required)?;
    let reserved_bytes = required_for(reservation.issues.capacity()).map_err(invalid_option)?;
    if reserved_bytes > memory_budget {
        return Err(memory_budget_error(py, reserved_bytes, memory_budget));
    }
    let method =
        optional_protocol(metadata, intern!(py, "__arrow_c_schema__"))?.ok_or_else(|| {
            NativeUnsupportedInputError::new_err("metadata does not implement __arrow_c_schema__")
        })?;
    let schema_capsule = method.call0()?;
    let ffi_schema = take_schema_capsule(py, &schema_capsule)?;
    let arrow_schema =
        RecordSchema::new(&ffi_schema).map_err(|error| map_core_error(py, error, memory_budget))?;
    let budget = SchemaBudget {
        other_bytes: selection_bytes,
        limit: memory_budget,
    };
    let report = reservation.compare(py, schema, &arrow_schema, budget, layouts)?;
    let report = complete_schema_details(
        py,
        report,
        max_errors,
        summarize,
        budget,
        |max_errors, issues| {
            SchemaReservation {
                max_errors,
                issues,
                summarize,
            }
            .compare(py, schema, &arrow_schema, budget, layouts)
        },
    )?;
    pack_schema_report(py, report, summarize.then_some(max_errors), selection_bytes)
}

fn validate_array(
    py: Python<'_>,
    pair: &Bound<'_, PyAny>,
    call: ArrowCall<'_>,
    mut execution: ArrowExecution<'_>,
) -> PyResult<Py<PyTuple>> {
    let ArrowCall {
        schema,
        arrow_schema,
        report_names,
        reservation,
        max_batches,
        memory_budget,
        mut dataset,
        requested_workers,
        after_batch,
    } = call;
    let (schema_capsule, array_capsule) = unpack_capsule_pair(pair)?;
    let ffi_array = take_array_capsule(py, &array_capsule);
    let ffi_schema = take_schema_capsule(py, &schema_capsule)?;
    let actual =
        RecordSchema::new(&ffi_schema).map_err(|error| map_core_error(py, error, memory_budget))?;
    let mut plan = execution.plan();
    plan.required_bytes += dataset.as_ref().map_or(0, DatasetScan::bytes);
    reservation.require_match(py, schema, &actual, plan, memory_budget, &[])?;
    drop(ffi_schema);
    if max_batches == Some(0) {
        return Err(InputLimit::Batches.exceeded(py, 0));
    }
    let ffi_array = ffi_array?;
    let import_schema = arrow_schema.import_schema(schema, None);
    let batch = array::import_budgeted(
        py,
        ffi_array,
        import_schema,
        SchemaBudget {
            limit: memory_budget,
            other_bytes: plan.required_bytes - plan.schema_bytes,
        },
    )?;
    scan_arrow_batch(py, &batch, &mut execution, memory_budget)?;
    if let Some(dataset) = &mut dataset {
        dataset.scan(py, &batch, schema, memory_budget)?;
    }
    notify_batch(
        py,
        after_batch.as_ref(),
        execution.has_findings(),
        dataset.as_ref(),
    )?;
    let mut report = execution
        .finish()
        .map_err(|error| map_core_error(py, error, memory_budget))?;
    report.plan.requested_workers = requested_workers;
    let dataset = dataset
        .map(|state| state.finish(py, memory_budget))
        .transpose()?;
    render_validation_report(
        py,
        report,
        schema,
        report_names,
        dataset,
        Some(&arrow_schema.report_capacities),
    )
}

fn validate_stream(
    py: Python<'_>,
    mut reader: BatchInput,
    call: ArrowCall<'_>,
    mut execution: ArrowExecution<'_>,
) -> PyResult<Py<PyTuple>> {
    let ArrowCall {
        schema,
        arrow_schema,
        report_names,
        reservation,
        max_batches,
        memory_budget,
        mut dataset,
        requested_workers,
        after_batch,
    } = call;
    let ffi_schema = reader.read_schema()?;
    let actual =
        RecordSchema::new(&ffi_schema).map_err(|error| map_core_error(py, error, memory_budget))?;
    let mut plan = execution.plan();
    plan.required_bytes += dataset.as_ref().map_or(0, DatasetScan::bytes);
    reservation.require_match(py, schema, &actual, plan, memory_budget, &[])?;
    drop(ffi_schema);
    let import_schema = arrow_schema.import_schema(schema, None);

    let mut batches = 0usize;
    loop {
        py.check_signals()?;
        if let Some(limit) = max_batches.filter(|&limit| batches >= limit) {
            if reader.probe_batch(py)? {
                return Err(InputLimit::Batches.exceeded(py, limit));
            }
            break;
        }
        let Some(batch) = reader.next_batch(
            py,
            import_schema,
            SchemaBudget {
                limit: memory_budget,
                other_bytes: plan.required_bytes - plan.schema_bytes,
            },
        )?
        else {
            break;
        };
        scan_arrow_batch(py, &batch, &mut execution, memory_budget)?;
        if let Some(dataset) = &mut dataset {
            dataset.scan(py, &batch, schema, memory_budget)?;
        }
        notify_batch(
            py,
            after_batch.as_ref(),
            execution.has_findings(),
            dataset.as_ref(),
        )?;
        batches = batches
            .checked_add(1)
            .ok_or_else(|| NativeCountOverflowError::new_err("batch count overflow"))?;
    }
    py.check_signals()?;
    let mut report = execution
        .finish()
        .map_err(|error| map_core_error(py, error, memory_budget))?;
    report.plan.requested_workers = requested_workers;
    let dataset = dataset
        .map(|state| state.finish(py, memory_budget))
        .transpose()?;
    render_validation_report(
        py,
        report,
        schema,
        report_names,
        dataset,
        Some(&arrow_schema.report_capacities),
    )
}

fn notify_batch(
    py: Python<'_>,
    callback: Option<&Py<PyAny>>,
    invalid: bool,
    dataset: Option<&DatasetScan<'_>>,
) -> PyResult<()> {
    if let Some(callback) = callback {
        callback.call1(
            py,
            (invalid || dataset.is_some_and(DatasetScan::has_findings),),
        )?;
    }
    Ok(())
}

fn scan_arrow_batch(
    py: Python<'_>,
    batch: &licanius_core::byte_views::ImportedBatch,
    execution: &mut ArrowExecution<'_>,
    memory_budget: usize,
) -> PyResult<()> {
    // The scoped native operation borrows the imported batch. All tasks
    // complete before detach returns and before the attached owner can drop.
    py.check_signals()?;
    py.detach(|| execution.add_imported_views(batch, &batch.views))
        .map_err(|error| map_core_error(py, error, memory_budget))?;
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
