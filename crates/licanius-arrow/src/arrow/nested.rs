//! Recursive Arrow metadata and value validation for Phase 0.7.

use std::mem::size_of;
use std::panic::{AssertUnwindSafe, catch_unwind};

use arrow_schema::Schema;
use licanius_core::byte_views::ImportedBatch;
use licanius_core::{
    BoundedText, CompiledSchema, CoreError, SchemaBudget, SchemaFields, SchemaIssue, SchemaPlan,
    SchemaReport, compare_field_layouts, reserve_schema_issues,
};
use licanius_pyo3::report::append_clipped_issue;
use licanius_pyo3::wire::{ReportCapacities, ValidationWire};
use pyo3::exceptions::PyMemoryError;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyList, PyTuple};

use crate::diagnostic_path::path_to_tuple;
use crate::errors::{
    InputLimit, NativeCountOverflowError, NativeInvalidOptionError, NativeProducerError,
    NativeUnsupportedInputError, invalid_option, map_core_error, map_schema_error,
    memory_budget_error,
};
use crate::protocol::optional_protocol;
use crate::reports::{pack_schema_report, render_combined_summary, schema_mismatch};
use crate::validate_count;
use licanius_core::nested::NestedSchema;

use super::array::import_budgeted;
use super::capsule::{
    take_array_capsule, take_schema_capsule, take_stream_capsule, unpack_capsule_pair,
};
use super::dataset::DatasetScan;
use super::metadata::{NESTED_SCHEMA_DEPTH, RecordSchema, SchemaView, describe_expected};
use super::stream::RecordStream;
use super::{ArrowRequest, ArrowSchemaState, SchemaRequest, complete_schema_details, notify_batch};

pub(super) use licanius_core::nested_arrow::WorkspaceEstimate;
use licanius_core::nested_arrow::{self, ScanError, Workspace};

pub(super) const SCHEMA_SCRATCH: usize = size_of::<[usize; NESTED_SCHEMA_DEPTH]>();

fn invalid_option_message(message: &'static str) -> PyErr {
    invalid_option(licanius_core::CoreError::InvalidOption(message))
}

pub(crate) fn estimate_workspace(
    schema: &CompiledSchema,
    nested: &NestedSchema,
    cap: usize,
    summarize: bool,
) -> PyResult<WorkspaceEstimate> {
    nested_arrow::estimate_workspace(
        schema,
        nested.root_field_count(),
        SCHEMA_SCRATCH,
        cap,
        summarize,
    )
    .map_err(invalid_option)
}

pub(super) fn check_schema(
    compiled: &CompiledSchema,
    nested: &NestedSchema,
    metadata: &Bound<'_, PyAny>,
    request: SchemaRequest,
) -> PyResult<Py<PyTuple>> {
    let py = metadata.py();
    validate_count(request.max_errors)?;
    let reservation = reserve_issues(
        py,
        request.max_errors,
        request.memory_budget,
        SCHEMA_SCRATCH,
    )?;
    let method =
        optional_protocol(metadata, pyo3::intern!(py, "__arrow_c_schema__"))?.ok_or_else(|| {
            NativeUnsupportedInputError::new_err("metadata does not implement __arrow_c_schema__")
        })?;
    let capsule = method.call0()?;
    let ffi_schema = take_schema_capsule(py, &capsule)?;
    let actual = RecordSchema::new(&ffi_schema)
        .map_err(|error| map_core_error(py, error, request.memory_budget))?;
    let budget = SchemaBudget {
        other_bytes: 0,
        limit: request.memory_budget,
    };
    let report = compare_schema(
        compiled,
        nested,
        &actual,
        reservation,
        request.max_errors,
        py,
        budget,
    )?;
    let report = complete_schema_details(
        py,
        report,
        request.max_errors,
        request.summarize,
        budget,
        |cap, issues| compare_schema(compiled, nested, &actual, issues, cap, py, budget),
    )?;
    pack_schema_report(
        py,
        report,
        request.summarize.then_some(request.max_errors),
        0,
    )
}

pub(super) fn validate_many(
    compiled: &CompiledSchema,
    nested: &NestedSchema,
    arrow_state: &ArrowSchemaState,
    source: &Bound<'_, PyAny>,
    request: ArrowRequest,
) -> PyResult<Py<PyTuple>> {
    let py = source.py();
    validate_count(request.metadata.max_errors)?;
    if !(1..=64).contains(&request.workers) {
        return Err(invalid_option_message("workers must be between 1 and 64"));
    }
    let workspace_estimate = estimate_workspace(
        compiled,
        nested,
        request.metadata.max_errors,
        request.summarize,
    )?;
    let base = workspace_estimate.required_bytes;
    let budget = request.metadata.memory_budget;
    // Even a budget below the base reservation must report the full call size.
    let dataset = DatasetScan::reserve(py, compiled, nested.root_field_count(), base, &request)?;
    let required = DatasetScan::combined_capacity(py, dataset.as_ref(), base, budget)?;
    let schema_issues = reserve_schema_issues(request.metadata.max_errors)
        .map_err(|_| memory_budget_error(py, required, budget))?;
    let mut workspace = Workspace::new(
        compiled,
        nested.root_field_count(),
        request.metadata.max_errors,
        request.summarize,
        budget,
        schema_issues.capacity(),
        SCHEMA_SCRATCH,
    )
    .map_err(|error| map_scan_error(py, error, None, budget))?;
    DatasetScan::combined_capacity(
        py,
        dataset.as_ref(),
        workspace.capacity.required_bytes,
        budget,
    )?;
    workspace.set_visit_limit(nested.root(), request.max_logical_visits);
    workspace.scratch_limit -= dataset.as_ref().map_or(0, DatasetScan::bytes);
    let work = AssertUnwindSafe(|| {
        let stream = if let Ok(raw) = source.cast::<super::RawSource>() {
            Some(raw.borrow_mut().scan_input(py)?)
        } else if let Some(method) =
            optional_protocol(source, pyo3::intern!(py, "__arrow_c_stream__"))?
        {
            let capsule = method.call0()?;
            let stream = RecordStream::try_new(take_stream_capsule(py, &capsule)?)?;
            Some(super::BatchInput::Stream(stream))
        } else {
            None
        };
        if let Some(stream) = stream {
            return validate_stream(
                py,
                stream,
                compiled,
                nested,
                arrow_state,
                request,
                schema_issues,
                &mut workspace,
                dataset,
            );
        }
        if let Some(method) = optional_protocol(source, pyo3::intern!(py, "__arrow_c_array__"))? {
            let pair = method.call0()?;
            return validate_array(
                py,
                &pair,
                compiled,
                nested,
                arrow_state,
                request,
                schema_issues,
                &mut workspace,
                dataset,
            );
        }
        Err(NativeUnsupportedInputError::new_err(
            "source implements neither __arrow_c_stream__ nor __arrow_c_array__",
        ))
    });
    match catch_unwind(work) {
        Ok(result) => result,
        Err(_) => Err(NativeProducerError::new_err(
            "native nested Arrow validation failed safely after an internal panic",
        )),
    }
}

#[allow(clippy::too_many_arguments)]
fn validate_array(
    py: Python<'_>,
    pair: &Bound<'_, PyAny>,
    compiled: &CompiledSchema,
    nested: &NestedSchema,
    arrow_state: &ArrowSchemaState,
    request: ArrowRequest,
    issues: Vec<SchemaIssue>,
    workspace: &mut Workspace,
    mut dataset: Option<DatasetScan<'_>>,
) -> PyResult<Py<PyTuple>> {
    let (schema_capsule, array_capsule) = unpack_capsule_pair(pair)?;
    let ffi_array = take_array_capsule(py, &array_capsule);
    let ffi_schema = take_schema_capsule(py, &schema_capsule)?;
    let actual = RecordSchema::new(&ffi_schema)
        .map_err(|error| map_core_error(py, error, request.metadata.memory_budget))?;
    require_schema_match(
        py,
        compiled,
        nested,
        &actual,
        request.metadata,
        SchemaBudget {
            other_bytes: workspace.capacity.required_bytes
                + dataset.as_ref().map_or(0, DatasetScan::bytes)
                - SchemaPlan::for_cap(issues.capacity())
                    .map_err(invalid_option)?
                    .required_bytes
                - SCHEMA_SCRATCH,
            limit: request.metadata.memory_budget,
        },
        issues,
    )?;
    drop(ffi_schema);
    if request.max_batches == Some(0) {
        return Err(InputLimit::Batches.exceeded(py, 0));
    }
    let ffi_array = ffi_array?;
    let import_schema = arrow_state.import_schema(compiled, Some(nested));
    let batch = import_budgeted(
        py,
        ffi_array,
        import_schema,
        SchemaBudget {
            limit: request.metadata.memory_budget,
            other_bytes: workspace.capacity.required_bytes - workspace.capacity.schema_bytes
                + dataset.as_ref().map_or(0, DatasetScan::bytes),
        },
    )?;
    scan_batch(
        py,
        &batch,
        compiled,
        nested,
        workspace,
        request.metadata.memory_budget,
    )?;
    if let Some(dataset) = &mut dataset {
        dataset.scan(py, &batch, compiled, request.metadata.memory_budget)?;
    }
    notify_batch(
        py,
        request.after_batch.as_ref(),
        workspace.error_count != 0,
        dataset.as_ref(),
    )?;
    let dataset = dataset
        .map(|state| state.finish(py, request.metadata.memory_budget))
        .transpose()?;
    render_report(
        py,
        nested,
        workspace,
        request.workers,
        licanius_core::exact::arithmetic_bytes(compiled),
        compiled.predicates(),
        dataset,
    )
}

#[allow(clippy::too_many_arguments)]
fn validate_stream(
    py: Python<'_>,
    mut reader: super::BatchInput,
    compiled: &CompiledSchema,
    nested: &NestedSchema,
    arrow_state: &ArrowSchemaState,
    request: ArrowRequest,
    issues: Vec<SchemaIssue>,
    workspace: &mut Workspace,
    mut dataset: Option<DatasetScan<'_>>,
) -> PyResult<Py<PyTuple>> {
    let ffi_schema = reader.read_schema()?;
    let actual = RecordSchema::new(&ffi_schema)
        .map_err(|error| map_core_error(py, error, request.metadata.memory_budget))?;
    require_schema_match(
        py,
        compiled,
        nested,
        &actual,
        request.metadata,
        SchemaBudget {
            other_bytes: workspace.capacity.required_bytes
                + dataset.as_ref().map_or(0, DatasetScan::bytes)
                - SchemaPlan::for_cap(issues.capacity())
                    .map_err(invalid_option)?
                    .required_bytes
                - SCHEMA_SCRATCH,
            limit: request.metadata.memory_budget,
        },
        issues,
    )?;
    drop(ffi_schema);
    let import_schema = arrow_state.import_schema(compiled, Some(nested));
    // View metadata and map scratch are batch-local. Keep the categories
    // from the same peak batch, and restore the base before each import.
    let base = workspace.capacity;
    let scratch_limit = workspace.scratch_limit;
    let mut peak = (base, 0);
    let mut batches = 0usize;
    loop {
        py.check_signals()?;
        if let Some(limit) = request.max_batches.filter(|&limit| batches >= limit) {
            if reader.probe_batch(py)? {
                return Err(InputLimit::Batches.exceeded(py, limit));
            }
            break;
        }
        let Some(batch) = reader.next_batch(
            py,
            import_schema,
            SchemaBudget {
                limit: request.metadata.memory_budget,
                other_bytes: workspace.capacity.required_bytes - workspace.capacity.schema_bytes
                    + dataset.as_ref().map_or(0, DatasetScan::bytes),
            },
        )?
        else {
            break;
        };
        scan_batch(
            py,
            &batch,
            compiled,
            nested,
            workspace,
            request.metadata.memory_budget,
        )?;
        if workspace.capacity.required_bytes + workspace.scratch_peak
            > peak.0.required_bytes + peak.1
        {
            peak = (workspace.capacity, workspace.scratch_peak);
        }
        workspace.capacity = base;
        workspace.scratch_limit = scratch_limit;
        workspace.scratch_peak = 0;
        if let Some(dataset) = &mut dataset {
            dataset.scan(py, &batch, compiled, request.metadata.memory_budget)?;
        }
        notify_batch(
            py,
            request.after_batch.as_ref(),
            workspace.error_count != 0,
            dataset.as_ref(),
        )?;
        batches = batches
            .checked_add(1)
            .ok_or_else(|| NativeCountOverflowError::new_err("batch count overflow"))?;
    }
    (workspace.capacity, workspace.scratch_peak) = peak;
    py.check_signals()?;
    let dataset = dataset
        .map(|state| state.finish(py, request.metadata.memory_budget))
        .transpose()?;
    render_report(
        py,
        nested,
        workspace,
        request.workers,
        licanius_core::exact::arithmetic_bytes(compiled),
        compiled.predicates(),
        dataset,
    )
}

fn require_schema_match(
    py: Python<'_>,
    compiled: &CompiledSchema,
    nested: &NestedSchema,
    actual: &RecordSchema<'_>,
    request: SchemaRequest,
    budget: SchemaBudget,
    issues: Vec<SchemaIssue>,
) -> PyResult<()> {
    let cap = request.max_errors;
    let report = compare_schema(compiled, nested, actual, issues, cap, py, budget)?;
    if report.issue_count == 0 {
        Ok(())
    } else {
        let report =
            complete_schema_details(py, report, cap, request.summarize, budget, |cap, issues| {
                compare_schema(compiled, nested, actual, issues, cap, py, budget)
            })?;
        Err(schema_mismatch(
            py,
            report,
            request.summarize.then_some(cap),
            budget.other_bytes,
        ))
    }
}

fn reserve_issues(
    py: Python<'_>,
    cap: usize,
    memory_budget: usize,
    other_bytes: usize,
) -> PyResult<Vec<SchemaIssue>> {
    let plan = SchemaPlan::for_cap(cap).map_err(invalid_option)?;
    let required = plan
        .required_bytes
        .checked_add(other_bytes)
        .ok_or_else(|| invalid_option_message("nested Arrow workspace size overflow"))?;
    if required > memory_budget {
        return Err(memory_budget_error(py, required, memory_budget));
    }
    reserve_schema_issues(cap).map_err(|_| memory_budget_error(py, required, memory_budget))
}

fn compare_schema(
    compiled: &CompiledSchema,
    nested: &NestedSchema,
    actual: &RecordSchema<'_>,
    issues: Vec<SchemaIssue>,
    cap: usize,
    py: Python<'_>,
    budget: SchemaBudget,
) -> PyResult<SchemaReport> {
    let expected = nested.arrow_import_schema();
    let expected = expected.as_ref();
    actual
        .preflight_nested()
        .map_err(|error| map_core_error(py, error, budget.limit))?;
    let scratch = SCHEMA_SCRATCH;
    let other_bytes = budget
        .other_bytes
        .checked_add(scratch)
        .ok_or_else(|| invalid_option(CoreError::WorkspaceOverflow))?;
    let mut report = compare_field_layouts(
        &NestedFields {
            compiled,
            expected,
            actual,
            nested,
        },
        actual.len(),
        cap,
        issues,
        SchemaBudget {
            other_bytes,
            limit: budget.limit,
        },
    )
    .map_err(|error| map_schema_error(py, error, budget.limit))?;
    report.report_bytes += scratch;
    report.managed_bytes += scratch;
    Ok(report)
}

struct NestedFields<'a, 'schema> {
    compiled: &'a CompiledSchema,
    nested: &'a NestedSchema,
    expected: &'a Schema,
    actual: &'a RecordSchema<'schema>,
}

impl<'schema> SchemaFields<'schema> for NestedFields<'_, 'schema> {
    type Source = SchemaView<'schema>;

    fn expected_len(&self) -> usize {
        self.expected.fields().len()
    }

    fn expected_name(&self, index: usize) -> &str {
        self.expected.field(index).name()
    }

    fn expected_index(&self, name: &str) -> Option<usize> {
        self.nested.root_field_index(name)
    }

    fn rejected_index(&self, name: &str) -> Option<usize> {
        self.compiled.rejected_index(name)
    }

    fn source(&self, index: usize) -> Result<Self::Source, licanius_core::CoreError> {
        self.actual.nested_field(index)
    }

    fn source_name(&self, field: Self::Source) -> Result<&'schema str, licanius_core::CoreError> {
        field.name()
    }

    fn matches(&self, index: usize, field: Self::Source) -> Result<bool, licanius_core::CoreError> {
        field.nested_matches(self.expected.field(index))
    }

    fn describe_expected(&self, index: usize) -> BoundedText<128> {
        describe_expected(self.expected.field(index))
    }

    fn describe_source(&self, field: Self::Source) -> BoundedText<128> {
        field.describe()
    }
}

fn scan_batch(
    py: Python<'_>,
    batch: &ImportedBatch,
    schema: &CompiledSchema,
    nested: &NestedSchema,
    workspace: &mut Workspace,
    memory_budget: usize,
) -> PyResult<()> {
    py.check_signals()?;
    let metadata = batch.views.metadata_bytes().map_err(invalid_option)?;
    let capacity = &mut workspace.capacity;
    let extra = metadata.saturating_sub(capacity.schema_bytes);
    capacity.required_bytes = capacity
        .required_bytes
        .checked_add(extra)
        .ok_or_else(|| invalid_option(licanius_core::CoreError::WorkspaceOverflow))?;
    capacity.schema_bytes = capacity.schema_bytes.max(metadata);
    workspace.scratch_limit = workspace.scratch_limit.saturating_sub(extra);
    let mut signal = None;
    // Keep the importing owner outside the detached scan. Check Python
    // signals periodically even when the batch contains one very long list.
    let result = py.detach(|| {
        let mut check_signals = || crate::check_scan_signals(&mut signal);
        nested_arrow::scan_batch(
            batch,
            &batch.views,
            schema,
            nested.root(),
            workspace,
            &mut check_signals,
        )
    });
    match result {
        Ok(()) => py.check_signals(),
        Err(error) => Err(map_scan_error(py, error, signal, memory_budget)),
    }
}

fn map_scan_error(py: Python<'_>, error: ScanError, signal: Option<PyErr>, budget: usize) -> PyErr {
    match error {
        ScanError::Visits(n) => InputLimit::LogicalVisits.exceeded(py, n),
        ScanError::Interrupted => crate::scan_signal_error(signal),
        ScanError::Storage(message) => NativeUnsupportedInputError::new_err(message),
        ScanError::Count(message) => NativeCountOverflowError::new_err(message),
        ScanError::Allocation(message) => PyMemoryError::new_err(message),
        ScanError::Core(CoreError::InvalidOption(message)) => {
            NativeInvalidOptionError::new_err(message)
        }
        ScanError::Core(error) => map_core_error(py, error, budget),
    }
}

fn render_report(
    py: Python<'_>,
    nested: &NestedSchema,
    workspace: &Workspace,
    requested_workers: usize,
    exact_arithmetic_bytes: usize,
    predicates: Option<&licanius_core::predicate::Plan>,
    dataset: Option<DatasetScan<'_>>,
) -> PyResult<Py<PyTuple>> {
    let capacity = workspace.capacity;
    let mut wire = ValidationWire {
        rows: workspace.rows_examined,
        count: workspace.error_count,
        managed: capacity.required_bytes + workspace.scratch_peak,
        requested: requested_workers,
        effective: usize::from(workspace.rows_examined != 0),
        layout: crate::REPORT_LAYOUT,
        capacities: ReportCapacities {
            report: capacity.report_bytes,
            samples: capacity.sample_bytes,
            predicates: capacity.predicate_bytes,
            nested_path: capacity.path_bytes + workspace.scratch_peak,
            schema: capacity.schema_bytes,
            text: capacity.text_bytes,
            exact_arithmetic: exact_arithmetic_bytes,
            summary: capacity.summary_bytes,
            ..Default::default()
        },
    };
    if let Some(state) = &dataset {
        state.extend_report(&mut wire)?;
    }
    let summary = workspace
        .counts
        .as_ref()
        .map(|summary| {
            render_combined_summary(
                py,
                summary,
                dataset.as_ref().and_then(DatasetScan::summary),
                |index| nested.root_field_name(index),
            )
        })
        .transpose()?;
    let mut details = dataset.as_ref().map(DatasetScan::details);
    let field_name = |index| nested.root_field_name(index);
    let errors = PyList::empty(py);
    for issue in &workspace.issues {
        if let Some(details) = &mut details
            && !details.emit_before(&errors, Some(issue.row), field_name)?
        {
            break;
        }
        let field = issue
            .field_index
            .and_then(|index| nested.root_field_name(index as usize))
            .map(BoundedText::<256>::new);
        let field = field.as_ref().map(BoundedText::as_str);
        let (path, path_truncated) = path_to_tuple(py, issue.path(), |id| nested.name(id), None)?;
        let rule_id = issue
            .rule
            .map(|rule| predicates.expect("compiled predicate plan").id(rule));
        if path_truncated {
            append_clipped_issue(
                &errors,
                nested.logical(),
                issue.path(),
                (issue.row, issue.field_index, field, issue.code),
                path,
                issue.component.map(|component| component.as_str()),
                rule_id,
            )?;
            continue;
        }
        if let Some(rule_id) = rule_id {
            errors.append((
                issue.row,
                issue.field_index,
                field,
                issue.code.as_str(),
                path,
                path_truncated,
                py.None(),
                rule_id,
            ))?;
            continue;
        }
        if let Some(component) = issue.component {
            errors.append((
                issue.row,
                issue.field_index,
                field,
                issue.code.as_str(),
                path,
                path_truncated,
                component.as_str(),
            ))?;
        } else {
            errors.append((
                issue.row,
                issue.field_index,
                field,
                issue.code.as_str(),
                path,
                path_truncated,
            ))?;
        }
    }
    if let Some(details) = &mut details {
        details.emit_before(&errors, None, field_name)?;
    }
    wire.pack(errors, &[], summary, None)
}
