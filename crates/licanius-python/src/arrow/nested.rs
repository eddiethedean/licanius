//! Recursive Arrow metadata and value validation for Phase 0.7.

use std::mem::size_of;
use std::panic::{AssertUnwindSafe, catch_unwind};

use arrow_array::{
    Array, BinaryArray, BooleanArray, LargeBinaryArray, ListArray, RecordBatch, StructArray,
};
use arrow_schema::{DataType, Field, Schema};
use licanius_core::{
    BoundedText, CompiledSchema, ErrorCode, PatternScratch, ScalarValue, SchemaIssue,
    SchemaIssueCode, SchemaPlan, SchemaReport, bounded_text, checked_count_add,
    reserve_schema_issues,
};
use pyo3::exceptions::PyMemoryError;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyList, PyString, PyTuple};

use crate::errors::{
    InputLimit, NativeCountOverflowError, NativeProducerError, NativeUnsupportedInputError,
    invalid_option, map_core_error, memory_budget_error,
};
use crate::protocol::optional_protocol;
use crate::reports::{schema_mismatch, schema_report_to_dict, set_validation_report_summary};
use crate::rows::nested::{NestedSchema, Node};
use crate::validate_count;

use super::array::import_batch;
use super::capsule::{
    take_array_capsule, take_schema_capsule, take_stream_capsule, unpack_capsule_pair,
};
use super::metadata::RecordSchema;
use super::stream::RecordStream;
use super::{ArrowRequest, ArrowSchemaState, SchemaRequest};

const PATH_CAPACITY: usize = 16;

fn invalid_option_message(message: &'static str) -> PyErr {
    invalid_option(licanius_core::CoreError::InvalidOption(message))
}

#[derive(Clone, Copy, Default)]
enum Segment {
    #[default]
    Empty,
    Field(u32),
    Index(usize),
}

#[derive(Clone)]
struct Issue {
    row: u64,
    field_index: u32,
    code: ErrorCode,
    path: [Segment; PATH_CAPACITY],
    path_len: u8,
}

struct Workspace {
    issues: Vec<Issue>,
    counts: Vec<u64>,
    pattern: PatternScratch,
    rows_examined: u64,
    error_count: u64,
    max_errors: usize,
    root_fields: usize,
    summarize: bool,
    managed_bytes: usize,
}

#[derive(Clone, Copy)]
pub(super) struct WorkspaceEstimate {
    pub(super) required_bytes: usize,
    pub(super) report_bytes: usize,
    pub(super) sample_bytes: usize,
    pub(super) path_bytes: usize,
    pub(super) summary_bytes: usize,
    pub(super) text_bytes: usize,
}

pub(super) fn estimate_workspace(
    schema: &CompiledSchema,
    nested: &NestedSchema,
    cap: usize,
    summarize: bool,
) -> PyResult<WorkspaceEstimate> {
    let report = size_of::<Workspace>();
    let full_samples = cap
        .checked_mul(size_of::<Issue>())
        .ok_or_else(|| invalid_option_message("nested Arrow workspace size overflow"))?;
    let path = cap
        .checked_mul(size_of::<[Segment; PATH_CAPACITY]>())
        .ok_or_else(|| invalid_option_message("nested Arrow path workspace size overflow"))?;
    let samples = full_samples
        .checked_sub(path)
        .ok_or_else(|| invalid_option_message("nested Arrow sample workspace size overflow"))?;
    let summary = if summarize {
        (nested.root_field_count() + 1)
            .checked_mul(ErrorCode::COUNT)
            .and_then(|value| value.checked_mul(size_of::<u64>()))
            .ok_or_else(|| invalid_option_message("nested Arrow summary workspace size overflow"))?
    } else {
        0
    };
    let text = PatternScratch::required_bytes(schema.max_pattern_states())
        .ok_or_else(|| invalid_option_message("nested Arrow text workspace size overflow"))?;
    let required = [report, full_samples, summary, text]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
        .ok_or_else(|| invalid_option_message("nested Arrow workspace size overflow"))?;
    Ok(WorkspaceEstimate {
        required_bytes: required,
        report_bytes: report,
        sample_bytes: samples,
        path_bytes: path,
        summary_bytes: summary,
        text_bytes: text,
    })
}

pub(super) fn check_schema(
    nested: &NestedSchema,
    metadata: &Bound<'_, PyAny>,
    request: SchemaRequest,
) -> PyResult<Py<PyDict>> {
    let py = metadata.py();
    validate_count(request.max_errors)?;
    let reservation = reserve_issues(py, request.max_errors, request.memory_budget, 0)?;
    let method =
        optional_protocol(metadata, pyo3::intern!(py, "__arrow_c_schema__"))?.ok_or_else(|| {
            NativeUnsupportedInputError::new_err("metadata does not implement __arrow_c_schema__")
        })?;
    let capsule = method.call0()?;
    let ffi_schema = take_schema_capsule(py, &capsule)?;
    let actual = RecordSchema::new(&ffi_schema)
        .map_err(|error| map_core_error(py, error, request.memory_budget))?;
    let report = compare_schema(
        nested.arrow_schema().as_ref(),
        &actual
            .to_arrow_schema()
            .map_err(|error| map_core_error(py, error, request.memory_budget))?,
        reservation,
        request.max_errors,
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
    let schema_plan = SchemaPlan::for_cap(request.metadata.max_errors).map_err(invalid_option)?;
    let required = workspace_estimate
        .required_bytes
        .checked_add(schema_plan.required_bytes)
        .ok_or_else(|| invalid_option_message("nested Arrow workspace size overflow"))?;
    if required > request.metadata.memory_budget {
        return Err(memory_budget_error(
            py,
            required,
            request.metadata.memory_budget,
        ));
    }
    let schema_issues = reserve_issues(
        py,
        request.metadata.max_errors,
        request.metadata.memory_budget,
        workspace_estimate.required_bytes,
    )?;
    let schema_reservation =
        SchemaPlan::for_cap(schema_issues.capacity()).map_err(invalid_option)?;
    let row_budget = request
        .metadata
        .memory_budget
        .checked_sub(schema_reservation.required_bytes)
        .ok_or_else(|| {
            memory_budget_error(
                py,
                workspace_estimate.required_bytes + schema_reservation.required_bytes,
                request.metadata.memory_budget,
            )
        })?;
    let mut workspace = Workspace::new(
        py,
        compiled,
        nested,
        request.metadata.max_errors,
        request.summarize,
        row_budget,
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
) -> PyResult<Py<PyDict>> {
    let (schema_capsule, array_capsule) = unpack_capsule_pair(pair)?;
    let ffi_schema = take_schema_capsule(py, &schema_capsule)?;
    let actual = RecordSchema::new(&ffi_schema)
        .map_err(|error| map_core_error(py, error, request.metadata.memory_budget))?;
    require_schema_match(
        py,
        nested,
        &actual,
        issues,
        request.metadata.max_errors,
        request.metadata.memory_budget,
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
    render_report(py, compiled, nested, workspace, request.workers)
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
        issues,
        request.metadata.max_errors,
        request.metadata.memory_budget,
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
        batches = batches
            .checked_add(1)
            .ok_or_else(|| NativeCountOverflowError::new_err("batch count overflow"))?;
    }
    py.check_signals()?;
    render_report(py, compiled, nested, workspace, request.workers)
}

fn require_schema_match(
    py: Python<'_>,
    nested: &NestedSchema,
    actual: &RecordSchema<'_>,
    issues: Vec<SchemaIssue>,
    cap: usize,
    memory_budget: usize,
) -> PyResult<()> {
    let actual_schema = actual
        .to_arrow_schema()
        .map_err(|error| map_core_error(py, error, memory_budget))?;
    let report = compare_schema(nested.arrow_schema().as_ref(), &actual_schema, issues, cap)?;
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
    expected: &Schema,
    actual: &Schema,
    mut issues: Vec<SchemaIssue>,
    cap: usize,
) -> PyResult<SchemaReport> {
    let plan = SchemaPlan::for_cap(issues.capacity()).map_err(invalid_option)?;
    if issues.capacity() < cap {
        return Err(invalid_option_message(
            "nested Arrow schema reservation is smaller than its cap",
        ));
    }
    issues.clear();
    let mut issue_count = 0u64;
    for index in 0..expected.fields().len().max(actual.fields().len()) {
        let expected_field = expected.fields().get(index);
        let actual_field = actual.fields().get(index);
        let issue = match (expected_field, actual_field) {
            (Some(expected), Some(actual)) if expected.name() != actual.name() => {
                Some(SchemaIssue {
                    code: SchemaIssueCode::FieldOrder,
                    name: BoundedText::new(expected.name()),
                    declaration_index: Some(index as u32),
                    source_index: Some(index as u32),
                    expected_type: None,
                    actual_type: None,
                })
            }
            (Some(expected), Some(actual)) if !field_matches(expected, actual) => {
                Some(SchemaIssue {
                    code: SchemaIssueCode::PhysicalType,
                    name: BoundedText::new(expected.name()),
                    declaration_index: Some(index as u32),
                    source_index: Some(index as u32),
                    expected_type: Some(BoundedText::new(&format!("{:?}", expected.data_type()))),
                    actual_type: Some(BoundedText::new(&format!("{:?}", actual.data_type()))),
                })
            }
            (Some(expected), None) => Some(SchemaIssue {
                code: SchemaIssueCode::MissingField,
                name: BoundedText::new(expected.name()),
                declaration_index: Some(index as u32),
                source_index: None,
                expected_type: Some(BoundedText::new(&format!("{:?}", expected.data_type()))),
                actual_type: None,
            }),
            (None, Some(actual)) => Some(SchemaIssue {
                code: SchemaIssueCode::ExtraField,
                name: BoundedText::new(actual.name()),
                declaration_index: None,
                source_index: Some(index as u32),
                expected_type: None,
                actual_type: Some(BoundedText::new(&format!("{:?}", actual.data_type()))),
            }),
            _ => None,
        };
        if let Some(issue) = issue {
            issue_count = issue_count.checked_add(1).ok_or_else(|| {
                NativeCountOverflowError::new_err("Arrow schema issue count overflow")
            })?;
            if issues.len() < cap {
                issues.push(issue);
            }
        }
    }
    Ok(SchemaReport {
        issue_count,
        issues,
        managed_bytes: plan.required_bytes,
        report_bytes: plan.report_bytes,
        sample_bytes: plan.sample_bytes,
    })
}

fn field_matches(expected: &Field, actual: &Field) -> bool {
    if actual
        .metadata()
        .contains_key(arrow_schema::extension::EXTENSION_TYPE_NAME_KEY)
    {
        return false;
    }
    type_matches(expected.data_type(), actual.data_type())
}

fn type_matches(expected: &DataType, actual: &DataType) -> bool {
    match (expected, actual) {
        (DataType::Struct(expected), DataType::Struct(actual)) => {
            expected.len() == actual.len()
                && expected
                    .iter()
                    .zip(actual)
                    .all(|(left, right)| left.name() == right.name() && field_matches(left, right))
        }
        (DataType::List(expected), DataType::List(actual)) => {
            !actual
                .metadata()
                .contains_key(arrow_schema::extension::EXTENSION_TYPE_NAME_KEY)
                && type_matches(expected.data_type(), actual.data_type())
        }
        _ => expected == actual,
    }
}

impl Workspace {
    fn new(
        py: Python<'_>,
        schema: &CompiledSchema,
        nested: &NestedSchema,
        cap: usize,
        summarize: bool,
        memory_budget: usize,
    ) -> PyResult<Self> {
        let estimate = estimate_workspace(schema, nested, cap, summarize)?;
        if estimate.required_bytes > memory_budget {
            return Err(memory_budget_error(
                py,
                estimate.required_bytes,
                memory_budget,
            ));
        }
        let mut issues = Vec::new();
        issues
            .try_reserve_exact(cap)
            .map_err(|_| PyMemoryError::new_err("could not reserve nested Arrow issue samples"))?;
        let mut counts = Vec::new();
        if summarize {
            let count = (nested.root_field_count() + 1)
                .checked_mul(ErrorCode::COUNT)
                .ok_or_else(|| {
                    invalid_option_message("nested Arrow summary workspace size overflow")
                })?;
            counts.try_reserve_exact(count).map_err(|_| {
                PyMemoryError::new_err("could not reserve nested Arrow summary counters")
            })?;
            counts.resize(count, 0);
        }
        let pattern = PatternScratch::try_new(schema.max_pattern_states())
            .map_err(|error| map_core_error(py, error, memory_budget))?;
        let mut workspace = Self {
            issues,
            counts,
            pattern,
            rows_examined: 0,
            error_count: 0,
            max_errors: cap,
            root_fields: nested.root_field_count(),
            summarize,
            managed_bytes: 0,
        };
        workspace.managed_bytes = workspace
            .checked_bytes()
            .ok_or_else(|| invalid_option_message("nested Arrow workspace size overflow"))?;
        if workspace.managed_bytes > memory_budget {
            return Err(memory_budget_error(
                py,
                workspace.managed_bytes,
                memory_budget,
            ));
        }
        Ok(workspace)
    }

    fn checked_bytes(&self) -> Option<usize> {
        size_of::<Self>()
            .checked_add(self.issues.capacity().checked_mul(size_of::<Issue>())?)?
            .checked_add(self.counts.capacity().checked_mul(size_of::<u64>())?)?
            .checked_add(self.pattern.bytes())
    }

    fn record(
        &mut self,
        row: u64,
        field_index: u32,
        code: ErrorCode,
        path: [Segment; PATH_CAPACITY],
        path_len: usize,
    ) -> PyResult<()> {
        self.error_count = checked_count_add(self.error_count, 1).ok_or_else(|| {
            NativeCountOverflowError::new_err("nested Arrow validation error count overflow")
        })?;
        if self.issues.len() < self.max_errors {
            self.issues.push(Issue {
                row,
                field_index,
                code,
                path,
                path_len: u8::try_from(path_len).map_err(|_| {
                    NativeCountOverflowError::new_err("nested Arrow path depth overflow")
                })?,
            });
        }
        if self.summarize {
            let slot = (field_index as usize)
                .checked_mul(ErrorCode::COUNT)
                .and_then(|value| value.checked_add(code as usize - 1))
                .ok_or_else(|| {
                    NativeCountOverflowError::new_err("nested Arrow summary index overflow")
                })?;
            self.counts[slot] = self.counts[slot].checked_add(1).ok_or_else(|| {
                NativeCountOverflowError::new_err("nested Arrow summary count overflow")
            })?;
        }
        Ok(())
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
    let Node::Struct { fields, .. } = nested.root() else {
        unreachable!()
    };
    if fields.len() != batch.num_columns() {
        return Err(NativeUnsupportedInputError::new_err(
            "imported Arrow batch does not match its checked nested schema",
        ));
    }
    for row in 0..batch.num_rows() {
        if row.is_multiple_of(1024) {
            py.check_signals()?;
        }
        let row_number = workspace.rows_examined;
        for (index, field) in fields.iter().enumerate() {
            let mut path = [Segment::Empty; PATH_CAPACITY];
            path[0] = Segment::Field(field.name_id);
            scan_node(
                py,
                schema,
                &field.node,
                batch.column(index).as_ref(),
                row,
                row_number,
                index as u32,
                path,
                1,
                workspace,
                memory_budget,
            )?;
        }
        workspace.rows_examined = workspace
            .rows_examined
            .checked_add(1)
            .ok_or_else(|| NativeCountOverflowError::new_err("nested Arrow row count overflow"))?;
    }
    Ok(())
}

#[allow(clippy::too_many_arguments)]
fn scan_node(
    py: Python<'_>,
    schema: &CompiledSchema,
    node: &Node,
    array: &dyn Array,
    index: usize,
    row: u64,
    root_field: u32,
    path: [Segment; PATH_CAPACITY],
    path_len: usize,
    workspace: &mut Workspace,
    memory_budget: usize,
) -> PyResult<()> {
    if index >= array.len() {
        return Err(NativeUnsupportedInputError::new_err(
            "nested Arrow child does not cover a reachable parent value",
        ));
    }
    if let Node::Nullable { nullable, inner } = node {
        if array.is_null(index) {
            if *nullable {
                return Ok(());
            }
            return workspace.record(row, root_field, ErrorCode::NullNotAllowed, path, path_len);
        }
        return scan_node(
            py,
            schema,
            inner,
            array,
            index,
            row,
            root_field,
            path,
            path_len,
            workspace,
            memory_budget,
        );
    }
    match node {
        Node::Struct { fields, .. } => {
            let value = array
                .as_any()
                .downcast_ref::<StructArray>()
                .ok_or_else(|| {
                    NativeUnsupportedInputError::new_err("nested Arrow struct downcast failed")
                })?;
            for (field_index, field) in fields.iter().enumerate() {
                if path_len >= PATH_CAPACITY {
                    return Err(NativeUnsupportedInputError::new_err(
                        "nested Arrow path exceeds the compiled depth limit",
                    ));
                }
                let mut child_path = path;
                child_path[path_len] = Segment::Field(field.name_id);
                scan_node(
                    py,
                    schema,
                    &field.node,
                    value.column(field_index).as_ref(),
                    index,
                    row,
                    root_field,
                    child_path,
                    path_len + 1,
                    workspace,
                    memory_budget,
                )?;
            }
            Ok(())
        }
        Node::List {
            minimum,
            maximum,
            item,
        } => {
            let value = array.as_any().downcast_ref::<ListArray>().ok_or_else(|| {
                NativeUnsupportedInputError::new_err(
                    "nested Arrow list must use the standard 32-bit List layout",
                )
            })?;
            let offsets = value.value_offsets();
            let start = usize::try_from(offsets[index]).map_err(|_| {
                NativeUnsupportedInputError::new_err("negative nested Arrow list offset")
            })?;
            let end = usize::try_from(offsets[index + 1]).map_err(|_| {
                NativeUnsupportedInputError::new_err("negative nested Arrow list offset")
            })?;
            let length = end.checked_sub(start).ok_or_else(|| {
                NativeUnsupportedInputError::new_err("nested Arrow list offsets are decreasing")
            })?;
            if minimum.is_some_and(|limit| length < limit) {
                workspace.record(row, root_field, ErrorCode::MinLength, path, path_len)?;
            } else if maximum.is_some_and(|limit| length > limit) {
                workspace.record(row, root_field, ErrorCode::MaxLength, path, path_len)?;
            }
            for (item_index, child_index) in (start..end).enumerate() {
                if path_len >= PATH_CAPACITY {
                    return Err(NativeUnsupportedInputError::new_err(
                        "nested Arrow path exceeds the compiled depth limit",
                    ));
                }
                let mut item_path = path;
                item_path[path_len] = Segment::Index(item_index);
                scan_node(
                    py,
                    schema,
                    item,
                    value.values().as_ref(),
                    child_index,
                    row,
                    root_field,
                    item_path,
                    path_len + 1,
                    workspace,
                    memory_budget,
                )?;
            }
            Ok(())
        }
        Node::Scalar(field_index) => scan_scalar(
            py,
            schema,
            *field_index,
            array,
            index,
            row,
            root_field,
            path,
            path_len,
            workspace,
            memory_budget,
        ),
        Node::Nullable { .. } => unreachable!(),
    }
}

#[allow(clippy::too_many_arguments)]
fn scan_scalar(
    py: Python<'_>,
    schema: &CompiledSchema,
    field_index: usize,
    array: &dyn Array,
    index: usize,
    row: u64,
    root_field: u32,
    path: [Segment; PATH_CAPACITY],
    path_len: usize,
    workspace: &mut Workspace,
    memory_budget: usize,
) -> PyResult<()> {
    let field = schema
        .field(field_index)
        .expect("nested scalar points to a compiled leaf");
    let primitive = field.spec().primitive;
    if primitive.is_text() {
        let bytes: &[u8] = match primitive {
            licanius_core::PrimitiveType::Utf8 => array
                .as_any()
                .downcast_ref::<BinaryArray>()
                .ok_or_else(|| {
                    NativeUnsupportedInputError::new_err("Arrow text storage downcast failed")
                })?
                .value(index),
            licanius_core::PrimitiveType::LargeUtf8 => array
                .as_any()
                .downcast_ref::<LargeBinaryArray>()
                .ok_or_else(|| {
                    NativeUnsupportedInputError::new_err("Arrow text storage downcast failed")
                })?
                .value(index),
            _ => unreachable!(),
        };
        let Ok(text) = std::str::from_utf8(bytes) else {
            return workspace.record(row, root_field, ErrorCode::InvalidUnicode, path, path_len);
        };
        if let Some(rules) = field.scalar_rules() {
            let char_count = text.chars().count();
            if let Some(code) = rules.check_text_prefix(text.chars(), char_count, text.len() as u64)
            {
                return workspace.record(row, root_field, code, path, path_len);
            }
            if let Some(code) = rules
                .check_text_tail(text, &mut workspace.pattern)
                .map_err(|error| map_core_error(py, error, memory_budget))?
            {
                return workspace.record(row, root_field, code, path, path_len);
            }
        }
        return Ok(());
    }
    if matches!(
        primitive,
        licanius_core::PrimitiveType::Binary | licanius_core::PrimitiveType::LargeBinary
    ) {
        let bytes: &[u8] = if primitive == licanius_core::PrimitiveType::Binary {
            array
                .as_any()
                .downcast_ref::<BinaryArray>()
                .ok_or_else(|| {
                    NativeUnsupportedInputError::new_err("Arrow binary storage downcast failed")
                })?
                .value(index)
        } else {
            array
                .as_any()
                .downcast_ref::<LargeBinaryArray>()
                .ok_or_else(|| {
                    NativeUnsupportedInputError::new_err("Arrow binary storage downcast failed")
                })?
                .value(index)
        };
        if let Some(code) = field
            .scalar_rules()
            .and_then(|rules| rules.check_binary(bytes))
        {
            return workspace.record(row, root_field, code, path, path_len);
        }
        return Ok(());
    }
    let scalar = match primitive {
        licanius_core::PrimitiveType::UInt8 => ScalarValue::Unsigned(primitive_value::<
            arrow_array::types::UInt8Type,
            _,
        >(
            array, index, |v| v as u64
        )?),
        licanius_core::PrimitiveType::UInt16 => {
            ScalarValue::Unsigned(primitive_value::<arrow_array::types::UInt16Type, _>(
                array,
                index,
                |v| v as u64,
            )?)
        }
        licanius_core::PrimitiveType::UInt32 => {
            ScalarValue::Unsigned(primitive_value::<arrow_array::types::UInt32Type, _>(
                array,
                index,
                |v| v as u64,
            )?)
        }
        licanius_core::PrimitiveType::UInt64 => ScalarValue::Unsigned(primitive_value::<
            arrow_array::types::UInt64Type,
            _,
        >(
            array, index, |v| v
        )?),
        licanius_core::PrimitiveType::Int8 => ScalarValue::Signed(primitive_value::<
            arrow_array::types::Int8Type,
            _,
        >(array, index, |v| {
            v as i64
        })?),
        licanius_core::PrimitiveType::Int16 => ScalarValue::Signed(primitive_value::<
            arrow_array::types::Int16Type,
            _,
        >(array, index, |v| {
            v as i64
        })?),
        licanius_core::PrimitiveType::Int32 => ScalarValue::Signed(primitive_value::<
            arrow_array::types::Int32Type,
            _,
        >(array, index, |v| {
            v as i64
        })?),
        licanius_core::PrimitiveType::Int64 => ScalarValue::Signed(primitive_value::<
            arrow_array::types::Int64Type,
            _,
        >(array, index, |v| v)?),
        licanius_core::PrimitiveType::Float32 => ScalarValue::Float(primitive_value::<
            arrow_array::types::Float32Type,
            _,
        >(
            array, index, |v| v as f64
        )?),
        licanius_core::PrimitiveType::Float64 => ScalarValue::Float(primitive_value::<
            arrow_array::types::Float64Type,
            _,
        >(array, index, |v| v)?),
        licanius_core::PrimitiveType::Bool => {
            let values = array
                .as_any()
                .downcast_ref::<BooleanArray>()
                .ok_or_else(|| {
                    NativeUnsupportedInputError::new_err("Arrow Boolean array downcast failed")
                })?;
            ScalarValue::Boolean(values.value(index))
        }
        _ => {
            return Err(NativeUnsupportedInputError::new_err(
                "unsupported nested Arrow scalar",
            ));
        }
    };
    if let Some(code) = field.check_scalar(scalar) {
        workspace.record(row, root_field, code, path, path_len)?;
    }
    Ok(())
}

fn primitive_value<A, T>(
    array: &dyn Array,
    index: usize,
    convert: impl FnOnce(A::Native) -> T,
) -> PyResult<T>
where
    A: arrow_array::types::ArrowPrimitiveType,
{
    let values = array
        .as_any()
        .downcast_ref::<arrow_array::PrimitiveArray<A>>()
        .ok_or_else(|| {
            NativeUnsupportedInputError::new_err("nested Arrow primitive array downcast failed")
        })?;
    Ok(convert(values.value(index)))
}

fn render_report(
    py: Python<'_>,
    compiled: &CompiledSchema,
    nested: &NestedSchema,
    workspace: &Workspace,
    requested_workers: usize,
) -> PyResult<Py<PyDict>> {
    let report = PyDict::new(py);
    set_validation_report_summary(
        &report,
        workspace.rows_examined,
        workspace.error_count,
        workspace.issues.len(),
    )?;
    report.set_item("managed_bytes", workspace.managed_bytes)?;
    report.set_item("report_bytes", size_of::<Workspace>())?;
    let full_samples = workspace.issues.capacity() * size_of::<Issue>();
    let paths = workspace.issues.capacity() * size_of::<[Segment; PATH_CAPACITY]>();
    report.set_item("sample_bytes", full_samples - paths)?;
    report.set_item("nested_path_bytes", paths)?;
    report.set_item("field_view_bytes", 0)?;
    report.set_item("extra_sample_bytes", 0)?;
    report.set_item("conversion_bytes", 0)?;
    report.set_item("schema_bytes", 0)?;
    report.set_item("text_scratch_bytes", workspace.pattern.bytes())?;
    report.set_item("row_mode", true)?;
    report.set_item("requested_workers", requested_workers)?;
    report.set_item(
        "effective_workers",
        usize::from(workspace.rows_examined != 0),
    )?;
    if workspace.summarize {
        report.set_item(
            "summary_bytes",
            workspace.counts.capacity() * size_of::<u64>(),
        )?;
        let summary = PyList::empty(py);
        for field in 0..workspace.root_fields {
            for code_index in 0..ErrorCode::COUNT {
                let count = workspace.counts[field * ErrorCode::COUNT + code_index];
                if count == 0 {
                    continue;
                }
                let code = error_from_index(code_index + 1).expect("valid summary code index");
                let root = match nested.root() {
                    Node::Struct { fields, .. } => fields[field].name_id,
                    _ => unreachable!(),
                };
                let name = BoundedText::<256>::new(nested.name(root));
                summary.append((
                    Some(field as u32),
                    Some(name.as_str()),
                    code.as_str(),
                    count,
                ))?;
            }
        }
        report.set_item("failure_summary", summary)?;
    }
    let errors = PyList::empty(py);
    for issue in &workspace.issues {
        let root = match nested.root() {
            Node::Struct { fields, .. } => fields[issue.field_index as usize].name_id,
            _ => unreachable!(),
        };
        let field = BoundedText::<256>::new(nested.name(root));
        let (path, path_truncated) = render_path(py, nested, issue)?;
        errors.append((
            issue.row,
            issue.field_index,
            field.as_str(),
            issue.code.as_str(),
            path,
            path_truncated,
        ))?;
    }
    report.set_item("errors", errors)?;
    let _ = compiled;
    Ok(report.into())
}

fn render_path<'py>(
    py: Python<'py>,
    nested: &NestedSchema,
    issue: &Issue,
) -> PyResult<(Bound<'py, PyTuple>, bool)> {
    let mut values = Vec::<Py<PyAny>>::new();
    values
        .try_reserve_exact(issue.path_len as usize)
        .map_err(|_| PyMemoryError::new_err("could not reserve nested Arrow issue path"))?;
    let mut bytes = 0usize;
    let mut truncated = false;
    for segment in issue.path.iter().take(issue.path_len as usize) {
        match segment {
            Segment::Field(id) => {
                let name = nested.name(*id);
                let shown = bounded_text(name, 256usize.saturating_sub(bytes));
                truncated |= shown.len() < name.len();
                bytes = bytes.saturating_add(shown.len());
                values.push(PyString::new(py, &shown).into_any().unbind());
            }
            Segment::Index(index) => {
                bytes = bytes.saturating_add(index.to_string().len());
                truncated |= bytes > 256;
                values.push(index.into_pyobject(py)?.into_any().unbind());
            }
            Segment::Empty => unreachable!(),
        }
    }
    Ok((
        PyTuple::new(py, values.iter().map(|value| value.bind(py)))?,
        truncated,
    ))
}

fn error_from_index(index: usize) -> Option<ErrorCode> {
    use ErrorCode::*;
    Some(match index {
        1 => NullNotAllowed,
        2 => NonFinite,
        3 => LowerBound,
        4 => UpperBound,
        5 => NotEqual,
        6 => ForbiddenValue,
        7 => NotMultipleOf,
        8 => TypeMismatch,
        9 => OutOfRange,
        10 => InvalidToken,
        11 => PrecisionLoss,
        12 => MissingField,
        13 => InvalidRow,
        14 => ExtraField,
        15 => InvalidKey,
        16 => InvalidUnicode,
        17 => MinLength,
        18 => MaxLength,
        19 => MinByteLength,
        20 => MaxByteLength,
        21 => Blank,
        22 => PrefixMismatch,
        23 => SuffixMismatch,
        24 => SubstringMissing,
        25 => NotInSet,
        26 => PatternInputTooLong,
        27 => PatternMismatch,
        28 => InvalidEmail,
        29 => InvalidUrl,
        30 => InvalidUuid,
        _ => return None,
    })
}
