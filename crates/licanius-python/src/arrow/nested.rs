//! Recursive Arrow metadata and value validation for Phase 0.7.

use std::mem::size_of;
use std::panic::{AssertUnwindSafe, catch_unwind};

use arrow_array::{
    Array, BinaryArray, BooleanArray, LargeBinaryArray, ListArray, RecordBatch, StructArray,
};
use arrow_schema::Schema;
use licanius_core::{
    BoundedText, CompiledSchema, ErrorCode, PatternScratch, ScalarValue, SchemaBudget,
    SchemaFields, SchemaIssue, SchemaPlan, SchemaReport, checked_count_add, compare_field_layouts,
    reserve_schema_issues,
};
use pyo3::exceptions::PyMemoryError;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyList};

use crate::diagnostic_path::{Segment, path_to_tuple};
use crate::errors::{
    InputLimit, NativeCountOverflowError, NativeProducerError, NativeUnsupportedInputError,
    invalid_option, map_core_error, map_schema_error, memory_budget_error,
};
use crate::protocol::optional_protocol;
use crate::reports::{schema_mismatch, schema_report_to_dict, set_validation_report_summary};
use crate::rows::nested::{NestedSchema, Node};
use crate::validate_count;

use super::array::import_batch;
use super::capsule::{
    take_array_capsule, take_schema_capsule, take_stream_capsule, unpack_capsule_pair,
};
use super::metadata::{NESTED_SCHEMA_DEPTH, RecordSchema, SchemaView, describe_expected};
use super::stream::RecordStream;
use super::{ArrowRequest, ArrowSchemaState, SchemaRequest};

const PATH_CAPACITY: usize = 16;

fn invalid_option_message(message: &'static str) -> PyErr {
    invalid_option(licanius_core::CoreError::InvalidOption(message))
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
    capacity: WorkspaceEstimate,
}

#[derive(Clone, Copy)]
pub(super) struct WorkspaceEstimate {
    pub(super) required_bytes: usize,
    pub(super) report_bytes: usize,
    pub(super) sample_bytes: usize,
    pub(super) path_bytes: usize,
    pub(super) summary_bytes: usize,
    pub(super) schema_bytes: usize,
    pub(super) text_bytes: usize,
}

pub(super) fn estimate_workspace(
    schema: &CompiledSchema,
    nested: &NestedSchema,
    cap: usize,
    summarize: bool,
) -> PyResult<WorkspaceEstimate> {
    let summary = if summarize {
        (nested.root_field_count() + 1)
            .checked_mul(ErrorCode::COUNT)
            .ok_or_else(|| invalid_option_message("nested Arrow summary workspace size overflow"))?
    } else {
        0
    };
    let text = PatternScratch::required_bytes(schema.max_pattern_states())
        .ok_or_else(|| invalid_option_message("nested Arrow text workspace size overflow"))?;
    WorkspaceEstimate::for_capacities(cap, cap, summary, text)
}

impl WorkspaceEstimate {
    fn for_capacities(
        issue_capacity: usize,
        schema_capacity: usize,
        summary_capacity: usize,
        text_bytes: usize,
    ) -> PyResult<Self> {
        let overflow = || invalid_option_message("nested Arrow workspace size overflow");
        let report_bytes = size_of::<Workspace>();
        let samples = issue_capacity
            .checked_mul(size_of::<Issue>())
            .ok_or_else(overflow)?;
        let path_unit = size_of::<[Segment; PATH_CAPACITY]>();
        let sampled_paths = issue_capacity.checked_mul(path_unit).ok_or_else(overflow)?;
        let path_bytes = sampled_paths.checked_add(path_unit).ok_or_else(overflow)?;
        let sample_bytes = samples.checked_sub(sampled_paths).ok_or_else(overflow)?;
        let summary_bytes = summary_capacity
            .checked_mul(size_of::<u64>())
            .ok_or_else(overflow)?;
        let schema_bytes = SchemaPlan::for_cap(schema_capacity)
            .map_err(invalid_option)?
            .required_bytes
            .checked_add(size_of::<[usize; NESTED_SCHEMA_DEPTH]>())
            .ok_or_else(overflow)?;
        let required_bytes = [
            report_bytes,
            sample_bytes,
            path_bytes,
            summary_bytes,
            schema_bytes,
            text_bytes,
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
        .ok_or_else(overflow)?;
        Ok(Self {
            required_bytes,
            report_bytes,
            sample_bytes,
            path_bytes,
            summary_bytes,
            schema_bytes,
            text_bytes,
        })
    }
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
    let required = workspace_estimate.required_bytes;
    let budget = request.metadata.memory_budget;
    if required > budget {
        return Err(memory_budget_error(py, required, budget));
    }
    let schema_issues = reserve_schema_issues(request.metadata.max_errors)
        .map_err(|_| memory_budget_error(py, required, budget))?;
    let mut workspace = Workspace::new(
        py,
        compiled,
        nested.root_field_count(),
        &request,
        schema_issues.capacity(),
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
        request.metadata.max_errors,
        SchemaBudget {
            other_bytes: workspace.capacity.required_bytes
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
        request.metadata.max_errors,
        SchemaBudget {
            other_bytes: workspace.capacity.required_bytes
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
    let expected = nested.arrow_schema();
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
        field.nested_matches(self.expected.field(index).data_type())
    }

    fn describe_expected(&self, index: usize) -> BoundedText<128> {
        describe_expected(self.expected.field(index).data_type())
    }

    fn describe_source(&self, field: Self::Source) -> BoundedText<128> {
        field.describe()
    }
}

impl Workspace {
    fn new(
        py: Python<'_>,
        schema: &CompiledSchema,
        root_fields: usize,
        request: &ArrowRequest,
        schema_capacity: usize,
    ) -> PyResult<Self> {
        let cap = request.metadata.max_errors;
        let summarize = request.summarize;
        let memory_budget = request.metadata.memory_budget;
        let mut issues = Vec::new();
        issues
            .try_reserve_exact(cap)
            .map_err(|_| PyMemoryError::new_err("could not reserve nested Arrow issue samples"))?;
        let mut counts = Vec::new();
        if summarize {
            let count = (root_fields + 1)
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
        let capacity = WorkspaceEstimate::for_capacities(
            issues.capacity(),
            schema_capacity,
            counts.capacity(),
            pattern.bytes(),
        )?;
        if capacity.required_bytes > memory_budget {
            return Err(memory_budget_error(
                py,
                capacity.required_bytes,
                memory_budget,
            ));
        }
        Ok(Self {
            issues,
            counts,
            pattern,
            rows_examined: 0,
            error_count: 0,
            max_errors: cap,
            root_fields,
            summarize,
            capacity,
        })
    }

    fn record(
        &mut self,
        row: u64,
        field_index: u32,
        code: ErrorCode,
        path: &[Segment; PATH_CAPACITY],
        path_len: usize,
    ) -> Result<(), ScanError> {
        self.error_count = checked_count_add(self.error_count, 1).ok_or(ScanError::Count(
            "nested Arrow validation error count overflow",
        ))?;
        if self.issues.len() < self.max_errors {
            self.issues.push(Issue {
                row,
                field_index,
                code,
                path: *path,
                path_len: u8::try_from(path_len)
                    .map_err(|_| ScanError::Count("nested Arrow path depth overflow"))?,
            });
        }
        if self.summarize {
            let slot = (field_index as usize)
                .checked_mul(ErrorCode::COUNT)
                .and_then(|value| value.checked_add(code as usize - 1))
                .ok_or(ScanError::Count("nested Arrow summary index overflow"))?;
            self.counts[slot] = self.counts[slot]
                .checked_add(1)
                .ok_or(ScanError::Count("nested Arrow summary count overflow"))?;
        }
        Ok(())
    }
}

enum ScanError {
    Storage(&'static str),
    Count(&'static str),
    Core(licanius_core::CoreError),
    Interrupted,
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
        let mut context = BatchScan {
            schema,
            workspace,
            check_signals: &mut check_signals,
            visits: 0,
            row: 0,
            root_field: 0,
            path: [Segment::Empty; PATH_CAPACITY],
        };
        context.scan(batch, nested.root())
    });
    match result {
        Ok(()) => py.check_signals(),
        Err(ScanError::Interrupted) => Err(crate::scan_signal_error(signal)),
        Err(ScanError::Storage(message)) => Err(NativeUnsupportedInputError::new_err(message)),
        Err(ScanError::Count(message)) => Err(NativeCountOverflowError::new_err(message)),
        Err(ScanError::Core(error)) => Err(map_core_error(py, error, memory_budget)),
    }
}

struct BatchScan<'a> {
    schema: &'a CompiledSchema,
    workspace: &'a mut Workspace,
    check_signals: &'a mut dyn FnMut() -> bool,
    visits: usize,
    row: u64,
    root_field: u32,
    path: [Segment; PATH_CAPACITY],
}

impl BatchScan<'_> {
    fn scan(&mut self, batch: &RecordBatch, root: &Node) -> Result<(), ScanError> {
        let Node::Struct { fields, .. } = root else {
            return Err(ScanError::Storage("invalid compiled Arrow record root"));
        };
        if fields.len() != batch.num_columns() {
            return Err(ScanError::Storage(
                "imported Arrow batch does not match its checked nested schema",
            ));
        }
        for index in 0..batch.num_rows() {
            self.row = self.workspace.rows_examined;
            for (field_index, field) in fields.iter().enumerate() {
                self.root_field = field_index as u32;
                self.path[0] = Segment::Field(field.name_id);
                self.scan_node(&field.node, batch.column(field_index).as_ref(), index, 1)?;
            }
            self.workspace.rows_examined = self
                .row
                .checked_add(1)
                .ok_or(ScanError::Count("nested Arrow row count overflow"))?;
        }
        Ok(())
    }

    fn record(&mut self, code: ErrorCode, depth: usize) -> Result<(), ScanError> {
        self.workspace
            .record(self.row, self.root_field, code, &self.path, depth)
    }

    fn scan_node(
        &mut self,
        node: &Node,
        array: &dyn Array,
        index: usize,
        depth: usize,
    ) -> Result<(), ScanError> {
        self.visits += 1;
        if self.visits == 4096 {
            self.visits = 0;
            if !(self.check_signals)() {
                return Err(ScanError::Interrupted);
            }
        }
        if index >= array.len() {
            return Err(ScanError::Storage(
                "nested Arrow child does not cover a reachable parent value",
            ));
        }
        let node = if let Node::Nullable { nullable, inner } = node {
            if array.is_null(index) {
                return if *nullable {
                    Ok(())
                } else {
                    self.record(ErrorCode::NullNotAllowed, depth)
                };
            }
            inner
        } else {
            node
        };
        match node {
            Node::Struct { fields, .. } => {
                let value = array
                    .as_any()
                    .downcast_ref::<StructArray>()
                    .ok_or(ScanError::Storage("nested Arrow struct downcast failed"))?;
                for (field_index, field) in fields.iter().enumerate() {
                    self.set_segment(depth, Segment::Field(field.name_id))?;
                    self.scan_node(
                        &field.node,
                        value.column(field_index).as_ref(),
                        index,
                        depth + 1,
                    )?;
                }
            }
            Node::List {
                minimum,
                maximum,
                item,
            } => {
                let value =
                    array
                        .as_any()
                        .downcast_ref::<ListArray>()
                        .ok_or(ScanError::Storage(
                            "nested Arrow list must use the standard 32-bit List layout",
                        ))?;
                let offsets = value.value_offsets();
                let checked = |offset| {
                    usize::try_from(offset)
                        .map_err(|_| ScanError::Storage("negative nested Arrow list offset"))
                };
                let start = checked(offsets[index])?;
                let end = checked(offsets[index + 1])?;
                let length = end.checked_sub(start).ok_or(ScanError::Storage(
                    "nested Arrow list offsets are decreasing",
                ))?;
                if minimum.is_some_and(|limit| length < limit) {
                    self.record(ErrorCode::MinLength, depth)?;
                } else if maximum.is_some_and(|limit| length > limit) {
                    self.record(ErrorCode::MaxLength, depth)?;
                }
                for (item_index, child_index) in (start..end).enumerate() {
                    self.set_segment(depth, Segment::Index(item_index))?;
                    self.scan_node(item, value.values().as_ref(), child_index, depth + 1)?;
                }
            }
            Node::Scalar {
                index: field_index, ..
            } => {
                if let Some(code) = scan_scalar(
                    self.schema,
                    *field_index,
                    array,
                    index,
                    &mut self.workspace.pattern,
                )? {
                    self.record(code, depth)?;
                }
            }
            Node::Nullable { .. } => {
                return Err(ScanError::Storage("invalid compiled Arrow nullability"));
            }
        }
        Ok(())
    }

    fn set_segment(&mut self, depth: usize, segment: Segment) -> Result<(), ScanError> {
        let slot = self.path.get_mut(depth).ok_or(ScanError::Storage(
            "nested Arrow path exceeds the compiled depth limit",
        ))?;
        *slot = segment;
        Ok(())
    }
}

fn scan_scalar(
    schema: &CompiledSchema,
    field_index: usize,
    array: &dyn Array,
    index: usize,
    pattern: &mut PatternScratch,
) -> Result<Option<ErrorCode>, ScanError> {
    let field = schema.field(field_index).ok_or(ScanError::Storage(
        "nested scalar points to an invalid compiled leaf",
    ))?;
    let primitive = field.spec().primitive;
    if primitive.is_text() {
        let bytes: &[u8] = match primitive {
            licanius_core::PrimitiveType::Utf8 => array
                .as_any()
                .downcast_ref::<BinaryArray>()
                .ok_or(ScanError::Storage("Arrow text storage downcast failed"))?
                .value(index),
            licanius_core::PrimitiveType::LargeUtf8 => array
                .as_any()
                .downcast_ref::<LargeBinaryArray>()
                .ok_or(ScanError::Storage("Arrow text storage downcast failed"))?
                .value(index),
            _ => unreachable!(),
        };
        let text = std::str::from_utf8(bytes)
            .map_err(|_| ScanError::Storage("invalid UTF-8 in Arrow string"))?;
        if let Some(rules) = field.scalar_rules() {
            let char_count = text.chars().count();
            if let Some(code) = rules.check_text_prefix(text.chars(), char_count, text.len() as u64)
            {
                return Ok(Some(code));
            }
            if let Some(code) = rules
                .check_text_tail(text, pattern)
                .map_err(ScanError::Core)?
            {
                return Ok(Some(code));
            }
        }
        return Ok(None);
    }
    if matches!(
        primitive,
        licanius_core::PrimitiveType::Binary | licanius_core::PrimitiveType::LargeBinary
    ) {
        let bytes: &[u8] = if primitive == licanius_core::PrimitiveType::Binary {
            array
                .as_any()
                .downcast_ref::<BinaryArray>()
                .ok_or(ScanError::Storage("Arrow binary storage downcast failed"))?
                .value(index)
        } else {
            array
                .as_any()
                .downcast_ref::<LargeBinaryArray>()
                .ok_or(ScanError::Storage("Arrow binary storage downcast failed"))?
                .value(index)
        };
        if let Some(code) = field
            .scalar_rules()
            .and_then(|rules| rules.check_binary(bytes))
        {
            return Ok(Some(code));
        }
        return Ok(None);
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
                .ok_or(ScanError::Storage("Arrow Boolean array downcast failed"))?;
            ScalarValue::Boolean(values.value(index))
        }
        _ => {
            return Err(ScanError::Storage("unsupported nested Arrow scalar"));
        }
    };
    Ok(field.check_scalar(scalar))
}

fn primitive_value<A, T>(
    array: &dyn Array,
    index: usize,
    convert: impl FnOnce(A::Native) -> T,
) -> Result<T, ScanError>
where
    A: arrow_array::types::ArrowPrimitiveType,
{
    let values = array
        .as_any()
        .downcast_ref::<arrow_array::PrimitiveArray<A>>()
        .ok_or(ScanError::Storage(
            "nested Arrow primitive array downcast failed",
        ))?;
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
    let capacity = workspace.capacity;
    report.set_item("managed_bytes", capacity.required_bytes)?;
    report.set_item("report_bytes", capacity.report_bytes)?;
    report.set_item("sample_bytes", capacity.sample_bytes)?;
    report.set_item("nested_path_bytes", capacity.path_bytes)?;
    report.set_item("field_view_bytes", 0)?;
    report.set_item("extra_sample_bytes", 0)?;
    report.set_item("conversion_bytes", 0)?;
    report.set_item("schema_bytes", capacity.schema_bytes)?;
    report.set_item("text_scratch_bytes", capacity.text_bytes)?;
    report.set_item("row_mode", false)?;
    report.set_item("requested_workers", requested_workers)?;
    report.set_item(
        "effective_workers",
        usize::from(workspace.rows_examined != 0),
    )?;
    if workspace.summarize {
        report.set_item("summary_bytes", capacity.summary_bytes)?;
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
        let (path, path_truncated) = path_to_tuple(
            py,
            &issue.path[..issue.path_len as usize],
            |id| nested.name(id),
            None,
        )?;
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
