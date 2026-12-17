//! Recursive Arrow metadata and value validation for Phase 0.7.

use std::mem::size_of;
use std::panic::{AssertUnwindSafe, catch_unwind};

use arrow_array::RecordBatch;
use arrow_schema::Schema;
use licanius_core::{
    BoundedText, CompiledSchema, CoreError, SchemaBudget, SchemaFields, SchemaIssue, SchemaPlan,
    SchemaReport, compare_field_layouts, reserve_schema_issues,
};
use pyo3::exceptions::PyMemoryError;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyList};

use crate::diagnostic_path::path_to_tuple;
use crate::errors::{
    InputLimit, NativeCountOverflowError, NativeInvalidOptionError, NativeProducerError,
    NativeUnsupportedInputError, invalid_option, map_core_error, map_schema_error,
    memory_budget_error,
};
use crate::protocol::optional_protocol;
use crate::reports::{
    render_combined_summary, schema_mismatch, schema_report_to_dict, set_validation_report_summary,
};
use crate::validate_count;
use licanius_core::nested::NestedSchema;

use super::array::import_batch;
use super::capsule::{
    take_array_capsule, take_schema_capsule, take_stream_capsule, unpack_capsule_pair,
};
use super::dataset::DatasetScan;
use super::metadata::{NESTED_SCHEMA_DEPTH, RecordSchema, SchemaView, describe_expected};
use super::stream::RecordStream;
use super::{ArrowRequest, ArrowSchemaState, SchemaRequest};

pub(super) use licanius_core::nested_arrow::WorkspaceEstimate;
use licanius_core::nested_arrow::{self, ScanError, Workspace};

const SCHEMA_SCRATCH: usize = size_of::<[usize; NESTED_SCHEMA_DEPTH]>();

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
    nested: &NestedSchema,
    metadata: &Bound<'_, PyAny>,
    request: SchemaRequest,
) -> PyResult<Py<PyDict>> {
    let py = metadata.py();
    validate_count(request.max_errors)?;
    let scratch = size_of::<[usize; NESTED_SCHEMA_DEPTH]>();
    let reservation = reserve_issues(py, request.max_errors, request.memory_budget, scratch)?;
    let method =
        optional_protocol(metadata, pyo3::intern!(py, "__arrow_c_schema__"))?.ok_or_else(|| {
            NativeUnsupportedInputError::new_err("metadata does not implement __arrow_c_schema__")
        })?;
    let capsule = method.call0()?;
    let ffi_schema = take_schema_capsule(py, &capsule)?;
    let actual = RecordSchema::new(&ffi_schema)
        .map_err(|error| map_core_error(py, error, request.memory_budget))?;
    let report = compare_schema(
        nested,
        &actual,
        reservation,
        request.max_errors,
        py,
        SchemaBudget {
            other_bytes: scratch,
            limit: request.memory_budget,
        },
    )?;
    schema_report_to_dict(py, report)
}

pub(super) fn validate_many(
    compiled: &CompiledSchema,
    nested: &NestedSchema,
    arrow_state: &ArrowSchemaState,
    source: &Bound<'_, PyAny>,
    request: ArrowRequest,
) -> PyResult<Py<PyDict>> {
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
    let work = AssertUnwindSafe(|| {
        if let Some(method) = optional_protocol(source, pyo3::intern!(py, "__arrow_c_stream__"))? {
            let capsule = method.call0()?;
            return validate_stream(
                py,
                &capsule,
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
) -> PyResult<Py<PyDict>> {
    let (schema_capsule, array_capsule) = unpack_capsule_pair(pair)?;
    let ffi_schema = take_schema_capsule(py, &schema_capsule)?;
    let actual = RecordSchema::new(&ffi_schema)
        .map_err(|error| map_core_error(py, error, request.metadata.memory_budget))?;
    require_schema_match(
        py,
        nested,
        &actual,
        request.metadata.max_errors,
        SchemaBudget {
            other_bytes: workspace.capacity.required_bytes
                + dataset.as_ref().map_or(0, DatasetScan::bytes)
                - SchemaPlan::for_cap(issues.capacity())
                    .map_err(invalid_option)?
                    .required_bytes,
            limit: request.metadata.memory_budget,
        },
        issues,
    )?;
    drop(ffi_schema);
    if request.max_batches == Some(0) {
        return Err(InputLimit::Batches.exceeded(py, 0));
    }
    let ffi_array = take_array_capsule(py, &array_capsule)?;
    let import_schema = arrow_state.import_schema(compiled, Some(nested));
    let batch = import_batch(ffi_array, import_schema)?;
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
    capsule: &Bound<'_, PyAny>,
    compiled: &CompiledSchema,
    nested: &NestedSchema,
    arrow_state: &ArrowSchemaState,
    request: ArrowRequest,
    issues: Vec<SchemaIssue>,
    workspace: &mut Workspace,
    mut dataset: Option<DatasetScan<'_>>,
) -> PyResult<Py<PyDict>> {
    let stream = take_stream_capsule(py, capsule)?;
    let mut reader = RecordStream::try_new(stream)?;
    let ffi_schema = reader.read_schema()?;
    let actual = RecordSchema::new(&ffi_schema)
        .map_err(|error| map_core_error(py, error, request.metadata.memory_budget))?;
    require_schema_match(
        py,
        nested,
        &actual,
        request.metadata.max_errors,
        SchemaBudget {
            other_bytes: workspace.capacity.required_bytes
                + dataset.as_ref().map_or(0, DatasetScan::bytes)
                - SchemaPlan::for_cap(issues.capacity())
                    .map_err(invalid_option)?
                    .required_bytes,
            limit: request.metadata.memory_budget,
        },
        issues,
    )?;
    drop(ffi_schema);
    let import_schema = arrow_state.import_schema(compiled, Some(nested));
    let mut batches = 0usize;
    loop {
        py.check_signals()?;
        if let Some(limit) = request.max_batches.filter(|&limit| batches >= limit) {
            if reader.probe_batch()? {
                return Err(InputLimit::Batches.exceeded(py, limit));
            }
            break;
        }
        let Some(batch) = reader.next_batch(import_schema)? else {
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
        if let Some(dataset) = &mut dataset {
            dataset.scan(py, &batch, compiled, request.metadata.memory_budget)?;
        }
        batches = batches
            .checked_add(1)
            .ok_or_else(|| NativeCountOverflowError::new_err("batch count overflow"))?;
    }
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
    nested: &NestedSchema,
    actual: &RecordSchema<'_>,
    cap: usize,
    budget: SchemaBudget,
    issues: Vec<SchemaIssue>,
) -> PyResult<()> {
    let report = compare_schema(nested, actual, issues, cap, py, budget)?;
    if report.issue_count == 0 {
        Ok(())
    } else {
        Err(schema_mismatch(py, report))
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
    let mut report = compare_field_layouts(
        &NestedFields {
            expected,
            actual,
            nested,
        },
        actual.len(),
        cap,
        issues,
        budget,
    )
    .map_err(|error| map_schema_error(py, error, budget.limit))?;
    let scratch = size_of::<[usize; NESTED_SCHEMA_DEPTH]>();
    report.report_bytes += scratch;
    report.managed_bytes += scratch;
    Ok(report)
}

struct NestedFields<'a, 'schema> {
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
    batch: &RecordBatch,
    schema: &CompiledSchema,
    nested: &NestedSchema,
    workspace: &mut Workspace,
    memory_budget: usize,
) -> PyResult<()> {
    py.check_signals()?;
    let mut signal = None;
    // Keep the importing owner outside the detached scan. Check Python
    // signals periodically even when the batch contains one very long list.
    let result = py.detach(|| {
        let mut check_signals = || crate::check_scan_signals(&mut signal);
        nested_arrow::scan_batch(batch, schema, nested.root(), workspace, &mut check_signals)
    });
    match result {
        Ok(()) => py.check_signals(),
        Err(error) => Err(map_scan_error(py, error, signal, memory_budget)),
    }
}

fn map_scan_error(py: Python<'_>, error: ScanError, signal: Option<PyErr>, budget: usize) -> PyErr {
    match error {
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
) -> PyResult<Py<PyDict>> {
    let report = PyDict::new(py);
    let totals = (workspace.error_count, workspace.issues.len());
    let (error_count, retained) = dataset
        .as_ref()
        .map_or(Ok(totals), |state| state.report_totals(totals.0, totals.1))?;
    set_validation_report_summary(&report, workspace.rows_examined, error_count, retained)?;
    let capacity = workspace.capacity;
    report.set_item("managed_bytes", capacity.required_bytes)?;
    report.set_item("report_bytes", capacity.report_bytes)?;
    report.set_item("sample_bytes", capacity.sample_bytes)?;
    report.set_item("predicate_bytes", capacity.predicate_bytes)?;
    report.set_item("nested_path_bytes", capacity.path_bytes)?;
    report.set_item("field_view_bytes", 0)?;
    report.set_item("extra_sample_bytes", 0)?;
    report.set_item("conversion_bytes", 0)?;
    report.set_item("schema_bytes", capacity.schema_bytes)?;
    report.set_item("text_scratch_bytes", capacity.text_bytes)?;
    if exact_arithmetic_bytes != 0 {
        report.set_item("exact_arithmetic_bytes", exact_arithmetic_bytes)?;
    }
    report.set_item("row_mode", false)?;
    report.set_item("requested_workers", requested_workers)?;
    report.set_item(
        "effective_workers",
        usize::from(workspace.rows_examined != 0),
    )?;
    if let Some(summary) = &workspace.counts {
        report.set_item("summary_bytes", capacity.summary_bytes)?;
        report.set_item(
            "failure_summary",
            render_combined_summary(
                py,
                summary,
                dataset.as_ref().and_then(DatasetScan::summary),
                |index| nested.root_field_name(index),
            )?,
        )?;
    }
    if let Some(state) = &dataset {
        state.add_capacities(&report)?;
    }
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
        if let Some(rule) = issue.rule {
            let rule_id = predicates.expect("compiled predicate plan").id(rule);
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
    report.set_item("errors", errors)?;
    Ok(report.into())
}
