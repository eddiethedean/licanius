//! Nested fixed-schema JSON validation for Phase 0.7.

use std::{convert::Infallible, mem::size_of, num::NonZeroUsize};

use licanius_core::{
    BoundedText, CompiledField, CompiledSchema, CoreError, ErrorCode, PatternScratch,
    PrimitiveType, ScalarValue, checked_count_add,
};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyBytes, PyDict, PyList, PyString};

use crate::diagnostic_path::{CapturedName, Segment as PathSegment, path_to_tuple};
use crate::errors::{
    NativeCountOverflowError, NativeJsonDocumentError, NativeLimitExceededError,
    NativeMemoryBudgetError, NativeUnsupportedInputError, map_core_error, memory_budget_error,
};
use crate::rows::nested::{Field, NestedSchema, Node};
use crate::scalar_conversion::{parse_json_number, parse_text_value};

use super::output::box_scalar;
use super::reader::{JsonReader, ObjectKeys, ReadError, ReaderWorkspace};
use super::{JsonComponents, JsonOptions};

const MAX_PATH: usize = 16;
const MAX_RECORD_MEMBERS: usize = 4_096;

#[derive(Clone)]
struct NestedIssue {
    row: u64,
    field_index: Option<u32>,
    code: ErrorCode,
    path: [PathSegment; MAX_PATH],
    path_len: u8,
    extra_name: Option<CapturedName>,
}

#[derive(Clone, Copy)]
struct ValueSpan {
    start: NonZeroUsize,
    end: usize,
}

#[derive(Clone, Copy)]
struct StructContext {
    row: u64,
    root_field: Option<u32>,
    path: [PathSegment; MAX_PATH],
    path_len: usize,
    json_depth: usize,
    valid_before: u64,
}

struct MemberRange {
    slots: Option<usize>,
    extra_base: usize,
    first_field: usize,
}

struct FieldKey {
    offset: usize,
    index: Option<usize>,
}

struct Workspace {
    issues: Vec<NestedIssue>,
    slots: Vec<Option<ValueSpan>>,
    extras: Vec<usize>,
    reader: ReaderWorkspace,
    pattern: PatternScratch,
    rows_examined: u64,
    error_count: u64,
    max_errors: usize,
    managed_bytes: usize,
}

#[derive(Debug)]
enum ScanError<E> {
    Reader(ReadError),
    CountOverflow,
    Core(CoreError),
    Output(E),
}

impl<E> From<ReadError> for ScanError<E> {
    fn from(error: ReadError) -> Self {
        Self::Reader(error)
    }
}

pub(super) fn estimate_workspace(
    schema: &CompiledSchema,
    nested: &NestedSchema,
    max_errors: usize,
    output: bool,
) -> PyResult<JsonComponents> {
    if schema.fields().iter().enumerate().any(|(index, field)| {
        schema.arrow_storage(index) != licanius_core::ArrowStorage::Flat
            || matches!(
                field.primitive,
                PrimitiveType::Binary | PrimitiveType::LargeBinary
            )
    }) {
        return Err(crate::errors::NativeSchemaError::new_err(
            "native JSON supports unencoded text, Boolean, and numeric scalar fields",
        ));
    }
    let (json_string, json_keys, json_state) = ReaderWorkspace::planned_bytes()
        .ok_or_else(|| NativeMemoryBudgetError::new_err("managed JSON workspace size overflow"))?;
    let full_sample_bytes = max_errors
        .checked_mul(size_of::<NestedIssue>())
        .ok_or_else(|| NativeMemoryBudgetError::new_err("managed JSON workspace size overflow"))?;
    let nested_path_bytes = max_errors
        .checked_mul(size_of::<[PathSegment; MAX_PATH]>())
        .ok_or_else(|| NativeMemoryBudgetError::new_err("nested path workspace size overflow"))?;
    let sample = full_sample_bytes
        .checked_sub(nested_path_bytes)
        .ok_or_else(|| NativeMemoryBudgetError::new_err("nested sample workspace size overflow"))?;
    let field_capacity = nested.max_active_slots();
    let extra_bytes = MAX_RECORD_MEMBERS
        .checked_mul(size_of::<usize>())
        .ok_or_else(|| NativeMemoryBudgetError::new_err("nested extra workspace size overflow"))?;
    let member_span_bytes = field_capacity
        .checked_mul(size_of::<Option<ValueSpan>>())
        .and_then(|slots| slots.checked_add(extra_bytes))
        .ok_or_else(|| NativeMemoryBudgetError::new_err("nested member workspace size overflow"))?;
    let report = size_of::<Workspace>();
    let text_scratch = PatternScratch::required_bytes(schema.max_pattern_states())
        .ok_or_else(|| NativeMemoryBudgetError::new_err("nested text workspace size overflow"))?;
    let plan = JsonComponents {
        max_errors,
        field_capacity,
        seen_capacity: 0,
        output_capacity: 0,
        output,
        sample_capacity: max_errors,
        extra_capacity: 0,
        report,
        sample,
        extra_samples: 0,
        field_view: 0,
        conversion: 0,
        json_string,
        json_keys,
        json_state,
        nested_path_bytes,
        member_span_bytes,
        text_scratch,
    };
    plan.total()
        .ok_or_else(|| NativeMemoryBudgetError::new_err("managed JSON workspace size overflow"))?;
    Ok(plan)
}

pub(super) fn validate(
    schema: &CompiledSchema,
    nested: &NestedSchema,
    source: &Bound<'_, PyAny>,
    options: JsonOptions,
) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
    let py = source.py();
    let bytes = source.cast_exact::<PyBytes>().map_err(|_| {
        NativeUnsupportedInputError::new_err("JSON validation requires exact immutable UTF-8 bytes")
    })?;
    let plan = estimate_workspace(schema, nested, options.max_errors, options.output)?;
    let mut workspace = Workspace::new(schema, plan, options.memory_budget, py)?;
    let payload = bytes.as_bytes();
    py.check_signals()?;
    let output = if options.output {
        let mut signal = None;
        let mut scanner = Scanner {
            reader: JsonReader::with_checkpoint(payload, || crate::check_scan_signals(&mut signal)),
            schema,
            nested,
            workspace: &mut workspace,
            builder: PythonOutput(py, nested),
            coerce: options.coerce,
            max_rows: options.max_rows,
            output: Some(PyList::empty(py)),
        };
        let result = scanner.scan();
        let output = scanner.output.map(Bound::unbind);
        result
            .map_err(|error| map_scan_error(py, error, signal, options.memory_budget, |err| err))?;
        output
    } else {
        let mut signal = None;
        // The attached owner of these exact immutable bytes outlives the
        // detached borrow. ReportOnly carries no Python objects.
        let result = py.detach(|| {
            Scanner {
                reader: JsonReader::with_checkpoint(payload, || {
                    crate::check_scan_signals(&mut signal)
                }),
                schema,
                nested,
                workspace: &mut workspace,
                builder: ReportOnly,
                coerce: options.coerce,
                max_rows: options.max_rows,
                output: None,
            }
            .scan()
        });
        result.map_err(|error| {
            map_scan_error(py, error, signal, options.memory_budget, |err| match err {})
        })?;
        None
    };
    py.check_signals()?;
    let report = render_report(py, nested, &workspace)?;
    Ok((report, output))
}

impl Workspace {
    fn new(
        schema: &CompiledSchema,
        plan: JsonComponents,
        memory_budget: usize,
        py: Python<'_>,
    ) -> PyResult<Self> {
        let required = plan.total().ok_or_else(|| {
            NativeMemoryBudgetError::new_err("managed JSON workspace size overflow")
        })?;
        if required > memory_budget {
            return Err(memory_budget_error(py, required, memory_budget));
        }
        let mut issues = Vec::new();
        issues
            .try_reserve_exact(plan.max_errors)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        let mut slots = Vec::new();
        slots
            .try_reserve_exact(plan.field_capacity)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        let mut extras = Vec::new();
        extras
            .try_reserve_exact(MAX_RECORD_MEMBERS)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        let workspace = Self {
            issues,
            slots,
            extras,
            reader: ReaderWorkspace::try_new()
                .map_err(|_| memory_budget_error(py, required, memory_budget))?,
            pattern: PatternScratch::try_new(schema.max_pattern_states())
                .map_err(|error| map_core_error(py, error, memory_budget))?,
            rows_examined: 0,
            error_count: 0,
            max_errors: plan.max_errors,
            managed_bytes: 0,
        };
        let mut workspace = workspace;
        workspace.managed_bytes = workspace.checked_managed_bytes().ok_or_else(|| {
            NativeMemoryBudgetError::new_err("managed JSON workspace size overflow")
        })?;
        if workspace.managed_bytes > memory_budget {
            return Err(memory_budget_error(
                py,
                workspace.managed_bytes,
                memory_budget,
            ));
        }
        Ok(workspace)
    }

    fn checked_managed_bytes(&self) -> Option<usize> {
        [
            size_of::<Self>(),
            self.issues
                .capacity()
                .checked_mul(size_of::<NestedIssue>())?,
            self.member_span_bytes()?,
            self.reader.managed_bytes(),
            self.pattern.bytes(),
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
    }

    fn record(&mut self, issue: NestedIssue) -> Option<()> {
        self.error_count = checked_count_add(self.error_count, 1)?;
        if self.issues.len() < self.max_errors {
            self.issues.push(issue);
        }
        Some(())
    }

    fn record_list_length(&mut self, position: usize, issue: NestedIssue) -> Option<()> {
        self.error_count = checked_count_add(self.error_count, 1)?;
        if position < self.max_errors {
            // The enclosing list precedes any child findings emitted after
            // position. Keep the same capacity when the prefix is already full.
            if self.issues.len() == self.max_errors {
                self.issues.pop();
            }
            self.issues.insert(position, issue);
        }
        Some(())
    }

    fn begin_row(&mut self) {
        self.slots.clear();
        self.extras.clear();
    }

    fn member_span_bytes(&self) -> Option<usize> {
        self.slots
            .capacity()
            .checked_mul(size_of::<Option<ValueSpan>>())?
            .checked_add(self.extras.capacity().checked_mul(size_of::<usize>())?)
    }

    fn open_slots(&mut self, width: usize) -> Result<usize, ReadError> {
        let base = self.slots.len();
        let end = base.checked_add(width).ok_or(ReadError::CountOverflow)?;
        if end > self.slots.capacity() {
            return Err(ReadError::CountOverflow);
        }
        self.slots.resize(end, None);
        Ok(base)
    }

    fn stage_member(
        &mut self,
        base: usize,
        field: Option<usize>,
        key_offset: usize,
        start: usize,
        end: usize,
    ) -> Result<(), ReadError> {
        if let Some(index) = field {
            let start = NonZeroUsize::new(start).ok_or(ReadError::CountOverflow)?;
            self.slots[base + index] = Some(ValueSpan { start, end });
        } else {
            if self.extras.len() >= MAX_RECORD_MEMBERS {
                return Err(ReadError::Limit {
                    name: "max_record_members",
                    value: MAX_RECORD_MEMBERS,
                });
            }
            self.extras.push(key_offset);
        }
        Ok(())
    }
}

enum Leaf<'a> {
    Null,
    Text(&'a str),
    Scalar(ScalarValue),
}

trait Output {
    type Value;
    type Object;
    type List;
    type Error;

    fn object(&self) -> Self::Object;
    fn list(&self) -> Self::List;
    fn object_value(&self, object: Self::Object) -> Self::Value;
    fn list_value(&self, list: Self::List) -> Self::Value;
    fn append(&self, list: &Self::List, value: Self::Value) -> Result<(), Self::Error>;
    fn set(
        &self,
        object: &Self::Object,
        name_id: u32,
        value: Self::Value,
    ) -> Result<(), Self::Error>;
    fn leaf(&self, leaf: Leaf<'_>) -> Result<Self::Value, Self::Error>;
}

struct PythonOutput<'py, 'schema>(Python<'py>, &'schema NestedSchema);

impl<'py> Output for PythonOutput<'py, '_> {
    type Value = Bound<'py, PyAny>;
    type Object = Bound<'py, PyDict>;
    type List = Bound<'py, PyList>;
    type Error = PyErr;

    fn object(&self) -> Self::Object {
        PyDict::new(self.0)
    }

    fn list(&self) -> Self::List {
        PyList::empty(self.0)
    }

    fn object_value(&self, object: Self::Object) -> Self::Value {
        object.into_any()
    }

    fn list_value(&self, list: Self::List) -> Self::Value {
        list.into_any()
    }

    fn append(&self, list: &Self::List, value: Self::Value) -> PyResult<()> {
        list.append(value)
    }

    fn set(&self, object: &Self::Object, name_id: u32, value: Self::Value) -> PyResult<()> {
        object.set_item(self.1.python_name(name_id).bind(self.0), value)
    }

    fn leaf(&self, leaf: Leaf<'_>) -> PyResult<Self::Value> {
        match leaf {
            Leaf::Null => Ok(self.0.None().into_bound(self.0)),
            Leaf::Text(text) => PyString::from_bytes(self.0, text.as_bytes()).map(Bound::into_any),
            Leaf::Scalar(value) => box_scalar(self.0, value).map(|value| value.into_bound(self.0)),
        }
    }
}

struct ReportOnly;

impl Output for ReportOnly {
    type Value = ();
    type Object = ();
    type List = ();
    type Error = Infallible;

    fn object(&self) {}
    fn list(&self) {}
    fn object_value(&self, (): ()) {}
    fn list_value(&self, (): ()) {}
    fn append(&self, (): &(), (): ()) -> Result<(), Infallible> {
        Ok(())
    }
    fn set(&self, (): &(), _: u32, (): ()) -> Result<(), Infallible> {
        Ok(())
    }
    fn leaf(&self, _: Leaf<'_>) -> Result<(), Infallible> {
        Ok(())
    }
}

struct Scanner<'a, O: Output, F> {
    reader: JsonReader<'a, F>,
    schema: &'a CompiledSchema,
    nested: &'a NestedSchema,
    workspace: &'a mut Workspace,
    builder: O,
    coerce: bool,
    max_rows: Option<usize>,
    output: Option<O::List>,
}

impl<O: Output, F: FnMut() -> bool> Scanner<'_, O, F> {
    fn scan(&mut self) -> Result<(), ScanError<O::Error>> {
        if !self.reader.begin_document()? {
            return Ok(());
        }
        let mut row = 0usize;
        loop {
            self.reader.checkpoint()?;
            let kind = self
                .reader
                .begin_record(&mut self.workspace.reader, row, self.max_rows)?;
            let row_number = u64::try_from(row).map_err(|_| ScanError::CountOverflow)?;
            self.workspace.begin_row();
            let before = self.workspace.error_count;
            let path = [PathSegment::Empty; MAX_PATH];
            let row_output = if matches!(kind, super::reader::RecordKind::Object) {
                self.scan_node(self.nested.root(), row_number, None, path, 0, 1)?
            } else {
                self.reader.skip_value(&mut self.workspace.reader, 1)?;
                self.record(row_number, None, ErrorCode::InvalidRow, path, 0, None)?;
                None
            };
            self.workspace.rows_examined = self
                .workspace
                .rows_examined
                .checked_add(1)
                .ok_or(ScanError::CountOverflow)?;
            if self.workspace.error_count == before
                && let (Some(output), Some(row_output)) = (&self.output, row_output)
            {
                self.builder
                    .append(output, row_output)
                    .map_err(ScanError::Output)?;
            }
            if self.workspace.error_count != 0 {
                self.output = None;
            }
            row = row.checked_add(1).ok_or(ScanError::CountOverflow)?;
            if !self.reader.finish_record()? {
                return Ok(());
            }
        }
    }

    fn record(
        &mut self,
        row: u64,
        field_index: Option<u32>,
        code: ErrorCode,
        path: [PathSegment; MAX_PATH],
        path_len: usize,
        extra_name: Option<CapturedName>,
    ) -> Result<(), ScanError<O::Error>> {
        self.workspace
            .record(NestedIssue {
                row,
                field_index,
                code,
                path,
                path_len: u8::try_from(path_len).map_err(|_| ScanError::CountOverflow)?,
                extra_name,
            })
            .ok_or(ScanError::CountOverflow)?;
        if self.workspace.error_count != 0 {
            self.output = None;
        }
        Ok(())
    }

    fn scan_node(
        &mut self,
        node: &Node,
        row: u64,
        root_field: Option<u32>,
        path: [PathSegment; MAX_PATH],
        path_len: usize,
        json_depth: usize,
    ) -> Result<Option<O::Value>, ScanError<O::Error>> {
        self.reader.checkpoint()?;
        if let Node::Nullable { nullable, inner } = node {
            if self.reader.peek() == Some(b'n') {
                self.reader.parse_literal(b"null")?;
                if *nullable {
                    return self.box_leaf(Leaf::Null);
                }
                self.record(
                    row,
                    root_field,
                    ErrorCode::NullNotAllowed,
                    path,
                    path_len,
                    None,
                )?;
                return Ok(None);
            }
            return self.scan_node(inner, row, root_field, path, path_len, json_depth);
        }
        match node {
            Node::Struct { fields, lookup, .. } => {
                if self.reader.peek() != Some(b'{') {
                    self.reader
                        .skip_value(&mut self.workspace.reader, json_depth)?;
                    self.record(
                        row,
                        root_field,
                        ErrorCode::TypeMismatch,
                        path,
                        path_len,
                        None,
                    )?;
                    return Ok(None);
                }
                self.scan_struct(
                    fields,
                    lookup,
                    StructContext {
                        row,
                        root_field,
                        path,
                        path_len,
                        json_depth,
                        valid_before: self.workspace.error_count,
                    },
                )
            }
            Node::List {
                minimum,
                maximum,
                item,
            } => {
                if self.reader.peek() != Some(b'[') {
                    self.reader
                        .skip_value(&mut self.workspace.reader, json_depth)?;
                    self.record(
                        row,
                        root_field,
                        ErrorCode::TypeMismatch,
                        path,
                        path_len,
                        None,
                    )?;
                    return Ok(None);
                }
                let mut closed = self
                    .reader
                    .begin_array(&mut self.workspace.reader, json_depth)?;
                let position = self.workspace.issues.len();
                let mut length = 0usize;
                let mut output_list = self.output.as_ref().map(|_| self.builder.list());
                while !closed {
                    // The next item establishes an excess length. Stop building
                    // output now, while retaining the length finding at close.
                    if output_list.is_some() && *maximum == Some(length) {
                        self.output = None;
                        output_list = None;
                    }
                    if path_len >= MAX_PATH {
                        return Err(ReadError::Limit {
                            name: "max_depth",
                            value: MAX_PATH,
                        }
                        .into());
                    }
                    let mut item_path = path;
                    item_path[path_len] = PathSegment::Index(length);
                    let item_value = self.scan_node(
                        item,
                        row,
                        root_field,
                        item_path,
                        path_len + 1,
                        json_depth + 1,
                    )?;
                    if let (Some(list), Some(value)) = (&output_list, item_value) {
                        self.builder
                            .append(list, value)
                            .map_err(ScanError::Output)?;
                    } else if self.workspace.error_count != 0 {
                        output_list = None;
                    }
                    length = length.checked_add(1).ok_or(ScanError::CountOverflow)?;
                    closed = self.reader.finish_array_item(&mut self.workspace.reader)?;
                }
                let code = if minimum.is_some_and(|limit| length < limit) {
                    Some(ErrorCode::MinLength)
                } else if maximum.is_some_and(|limit| length > limit) {
                    Some(ErrorCode::MaxLength)
                } else {
                    None
                };
                if let Some(code) = code {
                    self.workspace
                        .record_list_length(
                            position,
                            NestedIssue {
                                row,
                                field_index: root_field,
                                code,
                                path,
                                path_len: u8::try_from(path_len)
                                    .map_err(|_| ScanError::CountOverflow)?,
                                extra_name: None,
                            },
                        )
                        .ok_or(ScanError::CountOverflow)?;
                    self.output = None;
                }
                if self.workspace.error_count != 0 {
                    output_list = None;
                }
                Ok(output_list.map(|value| self.builder.list_value(value)))
            }
            Node::Scalar(index) => {
                self.scan_scalar(*index, row, root_field, path, path_len, json_depth)
            }
            Node::Nullable { .. } => unreachable!(),
        }
    }

    fn decoded_key(&self) -> Result<&str, ReadError> {
        std::str::from_utf8(&self.workspace.reader.string_scratch)
            .map_err(|_| self.reader.syntax_error())
    }

    fn read_field_key(
        &mut self,
        fields: &[Field],
        lookup: &std::collections::HashMap<String, usize>,
        expected: usize,
    ) -> Result<FieldKey, ReadError> {
        if let Some(field) = fields.get(expected)
            && field.unescaped_json_name
            && let Some(offset) = self.reader.match_key(self.nested.name(field.name_id))?
        {
            return Ok(FieldKey {
                offset,
                index: Some(expected),
            });
        }
        let offset = self.reader.decode_object_key(&mut self.workspace.reader)?;
        Ok(FieldKey {
            offset,
            index: lookup.get(self.decoded_key()?).copied(),
        })
    }

    fn scan_struct(
        &mut self,
        fields: &[Field],
        lookup: &std::collections::HashMap<String, usize>,
        context: StructContext,
    ) -> Result<Option<O::Value>, ScanError<O::Error>> {
        let (keys, empty) = self
            .reader
            .begin_object(&mut self.workspace.reader, context.json_depth)?;
        let mut output_object = self.output.as_ref().map(|_| self.builder.object());
        let mut processed = 0usize;
        let mut closed = empty;

        while !closed {
            let key = self.read_field_key(fields, lookup, processed)?;
            if key.index == Some(processed) {
                let field = &fields[processed];
                self.reader.require_colon()?;
                if context.path_len >= MAX_PATH {
                    return Err(ScanError::Reader(ReadError::Limit {
                        name: "max_depth",
                        value: MAX_PATH,
                    }));
                }
                let mut child_path = context.path;
                child_path[context.path_len] = PathSegment::Field(field.name_id);
                let child_root = context.root_field.or(Some(processed as u32));
                let value = self.scan_node(
                    &field.node,
                    context.row,
                    child_root,
                    child_path,
                    context.path_len + 1,
                    context.json_depth + 1,
                )?;
                if let (Some(object), Some(value)) = (&output_object, value) {
                    self.builder
                        .set(object, field.name_id, value)
                        .map_err(ScanError::Output)?;
                } else if self.workspace.error_count != context.valid_before {
                    output_object = None;
                }
                processed += 1;
                closed = self
                    .reader
                    .finish_object_member(&mut self.workspace.reader)?;
                continue;
            }

            let members = self.collect_object_tail(
                fields.len(),
                lookup,
                context.json_depth,
                processed,
                key,
                keys,
            )?;
            self.scan_collected_struct(fields, context, members, &mut output_object)?;
            return Ok(output_object.map(|value| self.builder.object_value(value)));
        }

        if processed < fields.len() {
            self.scan_collected_struct(
                fields,
                context,
                MemberRange {
                    slots: None,
                    extra_base: self.workspace.extras.len(),
                    first_field: processed,
                },
                &mut output_object,
            )?;
        }
        Ok(output_object.map(|value| self.builder.object_value(value)))
    }

    fn collect_object_tail(
        &mut self,
        width: usize,
        lookup: &std::collections::HashMap<String, usize>,
        depth: usize,
        first_field: usize,
        mut key: FieldKey,
        keys: ObjectKeys,
    ) -> Result<MemberRange, ScanError<O::Error>> {
        let base = self.workspace.open_slots(width)?;
        let extra_base = self.workspace.extras.len();
        loop {
            if let Some(index) = key.index {
                // The ordered prefix is already seen. Slots flag repeated
                // fields in the tail, including alternate escaped spellings.
                if index < first_field || self.workspace.slots[base + index].is_some() {
                    return Err(ReadError::Document {
                        code: "duplicate_key",
                        offset: key.offset,
                    }
                    .into());
                }
            } else {
                self.reader
                    .track_decoded_key(&mut self.workspace.reader, keys, key.offset)?;
            }
            self.reader.require_colon()?;
            let start = self.reader.cursor();
            self.reader
                .skip_value(&mut self.workspace.reader, depth + 1)?;
            let end = self.reader.cursor();
            self.workspace
                .stage_member(base, key.index, key.offset, start, end)?;
            if self
                .reader
                .finish_object_member(&mut self.workspace.reader)?
            {
                break;
            }
            key.offset = self.reader.decode_object_key(&mut self.workspace.reader)?;
            key.index = lookup.get(self.decoded_key()?).copied();
        }
        self.workspace.reader.close_object_keys(keys);
        Ok(MemberRange {
            slots: Some(base),
            extra_base,
            first_field,
        })
    }

    fn scan_collected_struct(
        &mut self,
        fields: &[Field],
        context: StructContext,
        members: MemberRange,
        output_object: &mut Option<O::Object>,
    ) -> Result<(), ScanError<O::Error>> {
        for (index, field) in fields.iter().enumerate().skip(members.first_field) {
            if context.path_len >= MAX_PATH {
                return Err(ScanError::Reader(ReadError::Limit {
                    name: "max_depth",
                    value: MAX_PATH,
                }));
            }
            let mut child_path = context.path;
            child_path[context.path_len] = PathSegment::Field(field.name_id);
            let Some(member) = members
                .slots
                .and_then(|base| self.workspace.slots[base + index])
            else {
                self.record(
                    context.row,
                    if context.root_field.is_none() {
                        Some(index as u32)
                    } else {
                        context.root_field
                    },
                    ErrorCode::MissingField,
                    child_path,
                    context.path_len + 1,
                    None,
                )?;
                *output_object = None;
                continue;
            };
            let replay = self.reader.begin_replay(member.start.get());
            let child_root = context.root_field.or(Some(index as u32));
            let value = self.scan_node(
                &field.node,
                context.row,
                child_root,
                child_path,
                context.path_len + 1,
                context.json_depth + 1,
            )?;
            if self.reader.cursor() != member.end {
                return Err(ScanError::Reader(self.reader.syntax_error()));
            }
            self.reader.resume(replay);
            if let (Some(object), Some(value)) = (output_object.as_ref(), value) {
                self.builder
                    .set(object, field.name_id, value)
                    .map_err(ScanError::Output)?;
            } else if self.workspace.error_count != context.valid_before {
                *output_object = None;
            }
        }
        for slot in members.extra_base..self.workspace.extras.len() {
            let name = if self.workspace.issues.len() < self.workspace.max_errors {
                let replay = self.reader.begin_replay(self.workspace.extras[slot]);
                // The collection pass already validated this key. Decode it
                // again only when its diagnostic is inside the retained prefix.
                let name = if let Some(text) = self.reader.try_borrow_string() {
                    CapturedName::new(text)
                } else {
                    self.reader.parse_string(&mut self.workspace.reader, true)?;
                    let text = std::str::from_utf8(&self.workspace.reader.string_scratch)
                        .map_err(|_| self.reader.syntax_error())?;
                    CapturedName::new(text)
                };
                self.reader.resume(replay);
                Some(name)
            } else {
                None
            };
            let mut extra_path = context.path;
            let extra_len = if context.path_len < MAX_PATH {
                extra_path[context.path_len] = PathSegment::Extra;
                context.path_len + 1
            } else {
                context.path_len
            };
            self.record(
                context.row,
                context.root_field,
                ErrorCode::ExtraField,
                extra_path,
                extra_len,
                name,
            )?;
            *output_object = None;
        }
        self.workspace.extras.truncate(members.extra_base);
        if let Some(base) = members.slots {
            self.workspace.slots.truncate(base);
        }
        if self.workspace.error_count != context.valid_before {
            *output_object = None;
        }
        Ok(())
    }

    fn scan_scalar(
        &mut self,
        index: usize,
        row: u64,
        root_field: Option<u32>,
        path: [PathSegment; MAX_PATH],
        path_len: usize,
        depth: usize,
    ) -> Result<Option<O::Value>, ScanError<O::Error>> {
        let field = self
            .schema
            .field(index)
            .ok_or(ScanError::Core(CoreError::Execution(
                "invalid nested JSON scalar reference",
            )))?;
        let primitive = field.spec().primitive;
        match self.reader.peek() {
            Some(b'"') => {
                let (text, invalid_unicode) = if let Some(text) = self.reader.try_borrow_string() {
                    (text, false)
                } else {
                    let parsed = self
                        .reader
                        .parse_string(&mut self.workspace.reader, false)?;
                    let text = std::str::from_utf8(&self.workspace.reader.string_scratch).map_err(
                        |_| {
                            ScanError::Core(CoreError::Execution(
                                "invalid JSON reader text scratch",
                            ))
                        },
                    )?;
                    (text, parsed.invalid_unicode.is_some())
                };
                match parse_string_leaf(
                    field,
                    text,
                    invalid_unicode,
                    self.coerce,
                    &mut self.workspace.pattern,
                )
                .map_err(ScanError::Core)?
                {
                    Ok(leaf) => self.box_leaf(leaf),
                    Err(code) => {
                        self.record(row, root_field, code, path, path_len, None)?;
                        Ok(None)
                    }
                }
            }
            Some(b't' | b'f') => {
                let value = self.reader.peek() == Some(b't');
                self.reader
                    .parse_literal(if value { b"true" } else { b"false" })?;
                if primitive != PrimitiveType::Bool {
                    self.record(
                        row,
                        root_field,
                        ErrorCode::TypeMismatch,
                        path,
                        path_len,
                        None,
                    )?;
                    return Ok(None);
                }
                self.store_scalar(
                    field,
                    ScalarValue::Boolean(value),
                    row,
                    root_field,
                    path,
                    path_len,
                )
            }
            Some(b'-' | b'0'..=b'9') => {
                if !is_numeric_or_bool(primitive) {
                    self.reader.parse_number()?;
                    self.record(
                        row,
                        root_field,
                        ErrorCode::TypeMismatch,
                        path,
                        path_len,
                        None,
                    )?;
                    return Ok(None);
                }
                if matches!(
                    primitive,
                    PrimitiveType::UInt8
                        | PrimitiveType::UInt16
                        | PrimitiveType::UInt32
                        | PrimitiveType::UInt64
                ) && let Some(value) = self.reader.try_unsigned_integer()
                {
                    return self.store_scalar(
                        field,
                        ScalarValue::Unsigned(value),
                        row,
                        root_field,
                        path,
                        path_len,
                    );
                }
                let (token, kind) = self.reader.read_number()?;
                match parse_json_number(token, kind, primitive, self.coerce) {
                    Ok(value) => self.store_scalar(field, value, row, root_field, path, path_len),
                    Err(code) => {
                        self.record(row, root_field, code, path, path_len, None)?;
                        Ok(None)
                    }
                }
            }
            Some(b'{' | b'[') => {
                self.reader.skip_value(&mut self.workspace.reader, depth)?;
                self.record(
                    row,
                    root_field,
                    ErrorCode::TypeMismatch,
                    path,
                    path_len,
                    None,
                )?;
                Ok(None)
            }
            _ => Err(ScanError::Reader(self.reader.syntax_error())),
        }
    }

    fn store_scalar(
        &mut self,
        field: licanius_core::CompiledField<'_>,
        value: ScalarValue,
        row: u64,
        root_field: Option<u32>,
        path: [PathSegment; MAX_PATH],
        path_len: usize,
    ) -> Result<Option<O::Value>, ScanError<O::Error>> {
        if let Some(code) = field.check_scalar(value) {
            self.record(row, root_field, code, path, path_len, None)?;
            return Ok(None);
        }
        self.box_leaf(Leaf::Scalar(value))
    }

    fn box_leaf(&self, leaf: Leaf<'_>) -> Result<Option<O::Value>, ScanError<O::Error>> {
        self.output
            .as_ref()
            .map(|_| self.builder.leaf(leaf))
            .transpose()
            .map_err(ScanError::Output)
    }
}

fn is_numeric_or_bool(primitive: PrimitiveType) -> bool {
    matches!(
        primitive,
        PrimitiveType::UInt8
            | PrimitiveType::UInt16
            | PrimitiveType::UInt32
            | PrimitiveType::UInt64
            | PrimitiveType::Int8
            | PrimitiveType::Int16
            | PrimitiveType::Int32
            | PrimitiveType::Int64
            | PrimitiveType::Float32
            | PrimitiveType::Float64
            | PrimitiveType::Bool
    )
}

fn parse_string_leaf<'a>(
    field: CompiledField<'_>,
    text: &'a str,
    invalid_unicode: bool,
    coerce: bool,
    pattern: &mut PatternScratch,
) -> Result<Result<Leaf<'a>, ErrorCode>, CoreError> {
    let primitive = field.spec().primitive;
    if invalid_unicode {
        let code = if primitive.is_text() {
            ErrorCode::InvalidUnicode
        } else if coerce && is_numeric_or_bool(primitive) {
            ErrorCode::InvalidToken
        } else {
            ErrorCode::TypeMismatch
        };
        return Ok(Err(code));
    }
    if primitive.is_text() {
        if let Some(rules) = field.scalar_rules() {
            let char_count = text.chars().count();
            if let Some(code) = rules.check_text_prefix(text.chars(), char_count, text.len() as u64)
            {
                return Ok(Err(code));
            }
            if let Some(code) = rules.check_text_tail(text, pattern)? {
                return Ok(Err(code));
            }
        }
        return Ok(Ok(Leaf::Text(text)));
    }
    if !coerce || !is_numeric_or_bool(primitive) {
        return Ok(Err(ErrorCode::TypeMismatch));
    }
    Ok(parse_text_value(text, primitive).and_then(|scalar| {
        field
            .check_scalar(scalar)
            .map_or(Ok(Leaf::Scalar(scalar)), Err)
    }))
}

fn render_report(
    py: Python<'_>,
    nested: &NestedSchema,
    workspace: &Workspace,
) -> PyResult<Py<PyDict>> {
    let report = PyDict::new(py);
    report.set_item("rows_examined", workspace.rows_examined)?;
    report.set_item("error_count", workspace.error_count)?;
    report.set_item("valid", workspace.error_count == 0)?;
    report.set_item(
        "truncated",
        workspace.error_count > workspace.issues.len() as u64,
    )?;
    report.set_item("managed_bytes", workspace.managed_bytes)?;
    report.set_item("report_bytes", size_of::<Workspace>())?;
    let full_sample_bytes = workspace.issues.capacity() * size_of::<NestedIssue>();
    let path_bytes = workspace.issues.capacity() * size_of::<[PathSegment; MAX_PATH]>();
    report.set_item("sample_bytes", full_sample_bytes - path_bytes)?;
    report.set_item("nested_path_bytes", path_bytes)?;
    let member_span_bytes = workspace
        .member_span_bytes()
        .ok_or_else(|| NativeMemoryBudgetError::new_err("managed JSON workspace size overflow"))?;
    report.set_item("json_member_span_bytes", member_span_bytes)?;
    report.set_item("field_view_bytes", 0)?;
    report.set_item("extra_sample_bytes", 0)?;
    report.set_item("conversion_bytes", 0)?;
    report.set_item("schema_bytes", 0)?;
    report.set_item("text_scratch_bytes", workspace.pattern.bytes())?;
    report.set_item(
        "json_string_scratch_bytes",
        workspace.reader.string_scratch.capacity(),
    )?;
    report.set_item("json_duplicate_key_bytes", workspace.reader.key_bytes())?;
    report.set_item("json_parser_state_bytes", workspace.reader.frame_bytes())?;
    report.set_item("row_mode", true)?;
    report.set_item("json_mode", true)?;
    report.set_item(
        "effective_workers",
        usize::from(workspace.rows_examined != 0),
    )?;
    let errors = PyList::empty(py);
    for issue in &workspace.issues {
        let field_name = issue.field_index.map(|index| {
            let Node::Struct { fields, .. } = nested.root() else {
                unreachable!()
            };
            BoundedText::<256>::new(nested.name(fields[index as usize].name_id))
        });
        let (path, path_truncated) = path_to_tuple(
            py,
            &issue.path[..issue.path_len as usize],
            |id| nested.name(id),
            issue.extra_name.as_ref(),
        )?;
        errors.append((
            issue.row,
            issue.field_index,
            field_name.as_ref().map(BoundedText::as_str),
            issue.code.as_str(),
            path,
            path_truncated,
        ))?;
    }
    report.set_item("errors", errors)?;
    Ok(report.into())
}

fn map_scan_error<E>(
    py: Python<'_>,
    error: ScanError<E>,
    signal: Option<PyErr>,
    memory_budget: usize,
    output_error: impl FnOnce(E) -> PyErr,
) -> PyErr {
    match error {
        ScanError::Reader(ReadError::Document { code, offset }) => {
            let exception = NativeJsonDocumentError::new_err(format!("{code} at byte {offset}"));
            let value = exception.value(py);
            let _ = value.setattr("code", code);
            let _ = value.setattr("byte_offset", offset);
            exception
        }
        ScanError::Reader(ReadError::Limit { name, value }) => {
            let exception = NativeLimitExceededError::new_err(format!("{name} exceeded ({value})"));
            let object = exception.value(py);
            let _ = object.setattr("limit_name", name);
            let _ = object.setattr("limit", value);
            exception
        }
        ScanError::Reader(ReadError::CountOverflow) | ScanError::CountOverflow => {
            NativeCountOverflowError::new_err("JSON row or error count overflow")
        }
        ScanError::Reader(ReadError::Interrupted) => crate::scan_signal_error(signal),
        ScanError::Core(error) => map_core_error(py, error, memory_budget),
        ScanError::Output(error) => output_error(error),
    }
}
