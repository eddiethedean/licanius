//! Nested fixed-schema JSON validation for Phase 0.7.

use std::{convert::Infallible, mem::size_of, num::NonZeroUsize};

use licanius_core::{
    BoundedText, CompiledField, CompiledSchema, CoreError, ErrorCode, PatternScratch,
    PrimitiveType, ScalarValue, checked_count_add,
};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyBytes, PyDict, PyList};

use crate::diagnostic_path::{CapturedName, Segment as PathSegment, path_to_tuple};
use crate::errors::{
    NativeCountOverflowError, NativeJsonDocumentError, NativeLimitExceededError,
    NativeMemoryBudgetError, NativeUnsupportedInputError, map_core_error, memory_budget_error,
};
use crate::rows::nested::{Field, JsonPrefixValue, JsonTextRule, NestedSchema, Node};
use crate::scalar_conversion::{parse_json_number, parse_text_value};

use super::output::{NestedOutputCache, OutputValue, box_scalar};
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
struct Location {
    root_field: Option<u32>,
    depth: u8,
    json_depth: usize,
}

impl Location {
    const ROOT: Self = Self {
        root_field: None,
        depth: 0,
        json_depth: 1,
    };
}

#[derive(Clone, Copy)]
struct StructContext {
    location: Location,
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

#[derive(Clone, Copy)]
struct ValidNumber {
    index: usize,
    prefix: [u8; 4],
    width: usize,
    value: ScalarValue,
}

struct Workspace {
    validated: [Option<ValidNumber>; 8],
    issues: Vec<NestedIssue>,
    path: Vec<PathSegment>,
    slots: Vec<Option<ValueSpan>>,
    extras: Vec<usize>,
    reader: ReaderWorkspace,
    pattern: PatternScratch,
    rows_examined: u64,
    error_count: u64,
    max_errors: usize,
    managed_bytes: usize,
    output_scratch: usize,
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

fn path_segments(max_errors: usize) -> usize {
    if max_errors == 0 { 0 } else { MAX_PATH }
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
    let sample_path_bytes = max_errors
        .checked_mul(size_of::<[PathSegment; MAX_PATH]>())
        .ok_or_else(|| NativeMemoryBudgetError::new_err("nested path workspace size overflow"))?;
    let sample = full_sample_bytes
        .checked_sub(sample_path_bytes)
        .ok_or_else(|| NativeMemoryBudgetError::new_err("nested sample workspace size overflow"))?;
    let nested_path_bytes = sample_path_bytes
        .checked_add(path_segments(max_errors) * size_of::<PathSegment>())
        .ok_or_else(|| NativeMemoryBudgetError::new_err("nested path workspace size overflow"))?;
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
        conversion: if output {
            size_of::<NestedOutputCache>()
        } else {
            0
        },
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
            builder: PythonOutput(py, nested, NestedOutputCache::new()),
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
        let mut path = Vec::new();
        let path_len = path_segments(plan.max_errors);
        path.try_reserve_exact(path_len)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        path.resize(path_len, PathSegment::Empty);
        let mut slots = Vec::new();
        slots
            .try_reserve_exact(plan.field_capacity)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        let mut extras = Vec::new();
        extras
            .try_reserve_exact(MAX_RECORD_MEMBERS)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        let workspace = Self {
            validated: [None; 8],
            issues,
            path,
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
            output_scratch: plan.conversion,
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
            self.path.capacity().checked_mul(size_of::<PathSegment>())?,
            self.member_span_bytes()?,
            self.reader.managed_bytes(),
            self.pattern.bytes(),
            self.output_scratch,
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
    }

    fn can_retain(&self) -> bool {
        self.issues.len() < self.max_errors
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

trait Output {
    const MATCH_ORDERED_PREFIXES: bool = false;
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
    fn leaf(&self, index: usize, leaf: OutputValue<'_>) -> Result<Self::Value, Self::Error>;
    fn decoded_text(
        &self,
        _index: usize,
        _bytes: &[u8],
    ) -> Result<Option<Self::Value>, Self::Error> {
        Ok(None)
    }

    fn plain_text<F: FnMut() -> bool>(
        &self,
        _index: usize,
        _reader: &mut JsonReader<'_, F>,
        _nonempty: bool,
    ) -> Result<Option<Self::Value>, Self::Error> {
        Ok(None)
    }
    fn discard(&self);
}

struct PythonOutput<'py, 'schema>(Python<'py>, &'schema NestedSchema, NestedOutputCache);

impl<'py> Output for PythonOutput<'py, '_> {
    const MATCH_ORDERED_PREFIXES: bool = true;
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

    #[inline(always)]
    fn set(&self, object: &Self::Object, name_id: u32, value: Self::Value) -> PyResult<()> {
        object.set_item(self.1.python_name(name_id).bind(self.0), value)
    }

    #[inline(always)]
    fn leaf(&self, index: usize, leaf: OutputValue<'_>) -> PyResult<Self::Value> {
        match leaf {
            OutputValue::Null => Ok(self.0.None().into_bound(self.0)),
            OutputValue::Text(text) => self.2.text(self.0, index, text.as_bytes()),
            OutputValue::Scalar(ScalarValue::Float(value)) => self.2.float(self.0, value),
            OutputValue::Scalar(value) => {
                box_scalar(self.0, value).map(|value| value.into_bound(self.0))
            }
        }
    }

    #[cold]
    fn decoded_text(&self, index: usize, bytes: &[u8]) -> PyResult<Option<Self::Value>> {
        self.2.text(self.0, index, bytes).map(Some)
    }

    #[inline(always)]
    fn plain_text<F: FnMut() -> bool>(
        &self,
        index: usize,
        reader: &mut JsonReader<'_, F>,
        nonempty: bool,
    ) -> PyResult<Option<Self::Value>> {
        // Full cache hits equal previously validated bytes. Misses require a strict
        // UTF-8 decode. On malformed input, defer to the scalar error path for offsets.
        reader.try_decode_plain(nonempty, |bytes| match self.2.text(self.0, index, bytes) {
            Ok(value) => Ok(Some(value)),
            Err(error)
                if error.is_instance_of::<pyo3::exceptions::PyUnicodeDecodeError>(self.0) =>
            {
                Ok(None)
            }
            Err(error) => Err(error),
        })
    }

    fn discard(&self) {
        self.2.discard();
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
    fn leaf(&self, _: usize, _: OutputValue<'_>) -> Result<(), Infallible> {
        Ok(())
    }

    fn discard(&self) {}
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
            self.workspace.begin_row();
            let before = self.workspace.error_count;
            let row_output = if matches!(kind, super::reader::RecordKind::Object) {
                self.scan_node(self.nested.root(), Location::ROOT)?
            } else {
                self.reader.skip_value(&mut self.workspace.reader, 1)?;
                self.record(Location::ROOT, ErrorCode::InvalidRow)?;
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
            row = row.checked_add(1).ok_or(ScanError::CountOverflow)?;
            if !self.reader.finish_record()? {
                return Ok(());
            }
        }
    }

    #[inline(always)]
    fn descend(
        &mut self,
        location: Location,
        segment: PathSegment,
        field: Option<u32>,
    ) -> Result<Location, ScanError<O::Error>> {
        let depth = usize::from(location.depth);
        if depth >= MAX_PATH {
            return Err(ReadError::Limit {
                name: "max_depth",
                value: MAX_PATH,
            }
            .into());
        }
        if self.workspace.can_retain() {
            self.workspace.path[depth] = segment;
        }
        Ok(Location {
            root_field: location.root_field.or(field),
            depth: location.depth + 1,
            json_depth: location.json_depth + 1,
        })
    }

    fn issue(&self, location: Location, code: ErrorCode) -> NestedIssue {
        let mut path = [PathSegment::Empty; MAX_PATH];
        let depth = usize::from(location.depth);
        path[..depth].copy_from_slice(&self.workspace.path[..depth]);
        NestedIssue {
            row: self.workspace.rows_examined,
            field_index: location.root_field,
            code,
            path,
            path_len: location.depth,
            extra_name: None,
        }
    }

    fn count_finding(&mut self) -> Result<(), ScanError<O::Error>> {
        self.workspace.error_count =
            checked_count_add(self.workspace.error_count, 1).ok_or(ScanError::CountOverflow)?;
        self.discard_output();
        Ok(())
    }

    fn discard_output(&mut self) {
        if self.output.take().is_some() {
            self.builder.discard();
        }
    }

    fn record(&mut self, location: Location, code: ErrorCode) -> Result<(), ScanError<O::Error>> {
        self.count_finding()?;
        if self.workspace.can_retain() {
            let issue = self.issue(location, code);
            self.workspace.issues.push(issue);
        }
        Ok(())
    }

    fn scan_node(
        &mut self,
        node: &Node,
        location: Location,
    ) -> Result<Option<O::Value>, ScanError<O::Error>> {
        self.reader.checkpoint()?;
        if let Node::Nullable { nullable, inner } = node {
            if self.reader.peek() == Some(b'n') {
                self.reader.parse_literal(b"null")?;
                if *nullable {
                    return self.box_leaf(0, OutputValue::Null);
                }
                self.record(location, ErrorCode::NullNotAllowed)?;
                return Ok(None);
            }
            return self.scan_node(inner, location);
        }
        match node {
            Node::Struct { fields, lookup, .. } => {
                if self.reader.peek() != Some(b'{') {
                    self.reader
                        .skip_value(&mut self.workspace.reader, location.json_depth)?;
                    self.record(location, ErrorCode::TypeMismatch)?;
                    return Ok(None);
                }
                self.scan_struct(
                    fields,
                    lookup,
                    StructContext {
                        location,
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
                        .skip_value(&mut self.workspace.reader, location.json_depth)?;
                    self.record(location, ErrorCode::TypeMismatch)?;
                    return Ok(None);
                }
                let mut closed = self
                    .reader
                    .begin_array(&mut self.workspace.reader, location.json_depth)?;
                let position = self.workspace.issues.len();
                let mut length = 0usize;
                let mut output_list = self.output.as_ref().map(|_| self.builder.list());
                while !closed {
                    // The next item establishes an excess length. Stop building
                    // output now, while retaining the length finding at close.
                    if output_list.is_some() && *maximum == Some(length) {
                        self.discard_output();
                        output_list = None;
                    }
                    let child = self.descend(location, PathSegment::Index(length), None)?;
                    let item_value = self.scan_node(item, child)?;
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
                    self.count_finding()?;
                    if position < self.workspace.max_errors {
                        // Children only write below this list's path. The list
                        // can still replace a child in a now-full prefix.
                        let issue = self.issue(location, code);
                        if !self.workspace.can_retain() {
                            self.workspace.issues.pop();
                        }
                        self.workspace.issues.insert(position, issue);
                    }
                }
                if self.workspace.error_count != 0 {
                    output_list = None;
                }
                Ok(output_list.map(|value| self.builder.list_value(value)))
            }
            Node::Scalar {
                index,
                json_text_rule,
            } => self.scan_scalar(*index, *json_text_rule, location),
            Node::Nullable { .. } => unreachable!(),
        }
    }

    fn decoded_key(&self) -> Result<&str, ReadError> {
        std::str::from_utf8(&self.workspace.reader.string_scratch)
            .map_err(|_| self.reader.syntax_error())
    }

    #[inline(always)]
    fn decoded_field_index(
        &self,
        fields: &[Field],
        lookup: &std::collections::HashMap<String, usize>,
    ) -> Result<Option<usize>, ReadError> {
        let name = self.decoded_key()?;
        // Avoid hashing decoded keys for small objects. Bound the linear
        // search so wider schemas retain the compiled lookup table.
        Ok(if fields.len() <= 4 {
            fields
                .iter()
                .position(|field| self.nested.name(field.name_id) == name)
        } else {
            lookup.get(name).copied()
        })
    }

    fn read_unordered_key(
        &mut self,
        fields: &[Field],
        lookup: &std::collections::HashMap<String, usize>,
    ) -> Result<FieldKey, ReadError> {
        // The hint only filters candidates. Match the full name and quotes
        // before consuming any input. Bound speculative work on long aliases.
        if fields.len() <= 4
            && let Some(first) = self.reader.key_hint(0)
        {
            for (index, field) in fields.iter().enumerate() {
                let name = self.nested.name(field.name_id);
                if field.unescaped_json_name
                    && name.len() <= 32
                    && name.as_bytes().first() == Some(&first)
                    && let Some(offset) = self.reader.match_key(name)?
                {
                    return Ok(FieldKey {
                        offset,
                        index: Some(index),
                    });
                }
            }
        }
        let offset = self.reader.decode_object_key(&mut self.workspace.reader)?;
        Ok(FieldKey {
            offset,
            index: self.decoded_field_index(fields, lookup)?,
        })
    }

    #[inline(always)]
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
            index: self.decoded_field_index(fields, lookup)?,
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
            .begin_object(&mut self.workspace.reader, context.location.json_depth)?;
        let mut output_object = self.output.as_ref().map(|_| self.builder.object());
        let mut processed = 0usize;
        let mut closed = empty;

        // An exact prefix proves the next declared key and the value's token kind.
        // Any miss leaves the cursor at the key for the general object loop below.
        while O::MATCH_ORDERED_PREFIXES
            && !closed
            && let Some(object) = &output_object
            && let Some(field) = fields.get(processed)
            && let Some(prefix) = self.nested.json_prefix(field.name_id)
            && usize::from(context.location.depth) < MAX_PATH
            && self.reader.match_field_prefix(prefix)?
        {
            self.reader.checkpoint_field_and_value()?;
            let value = match prefix.kind {
                JsonPrefixValue::Number { index } => {
                    let slot = index % self.workspace.validated.len();
                    if let Some(entry) = self.workspace.validated[slot]
                        && entry.index == index
                        && self.reader.number_prefix() == Some(entry.prefix)
                        && self.reader.advance_valid_number(entry.width)
                    {
                        self.box_leaf(0, OutputValue::Scalar(entry.value))?
                    } else {
                        let child = self.descend(
                            context.location,
                            PathSegment::Field(field.name_id),
                            Some(processed as u32),
                        )?;
                        self.scan_scalar_fallback(index, child, false, false)?
                    }
                }
                JsonPrefixValue::Object => {
                    let child = self.descend(
                        context.location,
                        PathSegment::Field(field.name_id),
                        Some(processed as u32),
                    )?;
                    let Node::Nullable { inner, .. } = field.node.as_ref() else {
                        return Err(self.reader.syntax_error().into());
                    };
                    let Node::Struct { fields, lookup, .. } = inner.as_ref() else {
                        return Err(self.reader.syntax_error().into());
                    };
                    self.scan_struct(
                        fields,
                        lookup,
                        StructContext {
                            location: child,
                            valid_before: self.workspace.error_count,
                        },
                    )?
                }
                JsonPrefixValue::Text { index, nonempty } => {
                    if let Some(value) = self
                        .builder
                        .plain_text(index, &mut self.reader, nonempty)
                        .map_err(ScanError::Output)?
                    {
                        Some(value)
                    } else {
                        let child = self.descend(
                            context.location,
                            PathSegment::Field(field.name_id),
                            Some(processed as u32),
                        )?;
                        self.scan_scalar_fallback(index, child, nonempty, true)?
                    }
                }
            };
            if let Some(value) = value {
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
        }
        while !closed {
            let key = self.read_field_key(fields, lookup, processed)?;
            if key.index == Some(processed) {
                let field = &fields[processed];
                self.reader.require_colon()?;
                let child = self.descend(
                    context.location,
                    PathSegment::Field(field.name_id),
                    Some(processed as u32),
                )?;
                let value = self.scan_field(&field.node, child)?;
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
                fields,
                lookup,
                context.location.json_depth,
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
        fields: &[Field],
        lookup: &std::collections::HashMap<String, usize>,
        depth: usize,
        first_field: usize,
        mut key: FieldKey,
        keys: ObjectKeys,
    ) -> Result<MemberRange, ScanError<O::Error>> {
        let base = self.workspace.open_slots(fields.len())?;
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
            key = self.read_unordered_key(fields, lookup)?;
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
            let child = self.descend(
                context.location,
                PathSegment::Field(field.name_id),
                Some(index as u32),
            )?;
            let Some(member) = members
                .slots
                .and_then(|base| self.workspace.slots[base + index])
            else {
                self.record(child, ErrorCode::MissingField)?;
                *output_object = None;
                continue;
            };
            let replay = self.reader.begin_replay(member.start.get());
            let value = self.scan_field(&field.node, child)?;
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
            if self.workspace.can_retain() {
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
                self.count_finding()?;
                let mut issue = self.issue(context.location, ErrorCode::ExtraField);
                if usize::from(issue.path_len) < MAX_PATH {
                    issue.path[usize::from(issue.path_len)] = PathSegment::Extra;
                    issue.path_len += 1;
                }
                issue.extra_name = Some(name);
                self.workspace.issues.push(issue);
            } else {
                self.count_finding()?;
            }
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

    #[inline(always)]
    fn scan_field(
        &mut self,
        node: &Node,
        location: Location,
    ) -> Result<Option<O::Value>, ScanError<O::Error>> {
        if self.reader.peek() == Some(b'"')
            && let Node::Nullable { inner, .. } = node
            && let Node::Scalar {
                index,
                json_text_rule,
            } = inner.as_ref()
            && *json_text_rule != JsonTextRule::General
        {
            // Preserve the checkpoints for both the nullability wrapper and its leaf.
            self.reader.checkpoint()?;
            self.reader.checkpoint()?;
            let nonempty = *json_text_rule == JsonTextRule::NonEmpty;
            if self.output.is_some() {
                if let Some(value) = self
                    .builder
                    .plain_text(*index, &mut self.reader, nonempty)
                    .map_err(ScanError::Output)?
                {
                    return Ok(Some(value));
                }
            } else if let Some(text) = self.reader.try_borrow_string() {
                if nonempty && text.is_empty() {
                    self.record(location, ErrorCode::MinLength)?;
                }
                return Ok(None);
            }
            return self.scan_scalar_fallback(*index, location, nonempty, true);
        }
        self.scan_node(node, location)
    }

    fn scan_scalar(
        &mut self,
        index: usize,
        json_text_rule: JsonTextRule,
        location: Location,
    ) -> Result<Option<O::Value>, ScanError<O::Error>> {
        let token = self.reader.peek();
        let plain_output =
            json_text_rule != JsonTextRule::General && self.output.is_some() && token == Some(b'"');
        let nonempty = json_text_rule == JsonTextRule::NonEmpty;
        if plain_output
            && let Some(text) = self
                .builder
                .plain_text(index, &mut self.reader, nonempty)
                .map_err(ScanError::Output)?
        {
            return Ok(Some(text));
        }
        self.scan_scalar_fallback(index, location, nonempty, plain_output)
    }

    fn scan_scalar_fallback(
        &mut self,
        index: usize,
        location: Location,
        nonempty: bool,
        tried_plain_string: bool,
    ) -> Result<Option<O::Value>, ScanError<O::Error>> {
        if tried_plain_string
            && self.output.is_some()
            && let Some(value) = self
                .reader
                .try_decode_terminal_escape(&mut self.workspace.reader.string_scratch, |bytes| {
                    self.builder.decoded_text(index, bytes)
                })
                .map_err(ScanError::Output)?
        {
            return Ok(Some(value));
        }
        let token = self.reader.peek();
        let field = self
            .schema
            .field(index)
            .ok_or(ScanError::Core(CoreError::Execution(
                "invalid nested JSON scalar reference",
            )))?;
        let primitive = field.spec().primitive;
        match token {
            Some(b'"') => {
                let (text, invalid_unicode) = if !tried_plain_string
                    && let Some(text) = self.reader.try_borrow_string()
                {
                    (text, false)
                } else {
                    let parsed = self
                        .reader
                        .parse_string(&mut self.workspace.reader, false)?;
                    // This flag is only set for text leaves with no rule or
                    // a sole nonempty rule. The reader validated the bytes
                    // as it appended them. The cache or strict Python
                    // decoder can consume that scratch directly.
                    if tried_plain_string && parsed.invalid_unicode.is_none() {
                        let bytes = &self.workspace.reader.string_scratch;
                        if nonempty && bytes.is_empty() {
                            self.record(location, ErrorCode::MinLength)?;
                            return Ok(None);
                        }
                        if self.output.is_some() {
                            return self
                                .builder
                                .decoded_text(index, bytes)
                                .map_err(ScanError::Output);
                        }
                        return Ok(None);
                    }
                    let text = simdutf8::basic::from_utf8(&self.workspace.reader.string_scratch)
                        .map_err(|_| {
                            ScanError::Core(CoreError::Execution(
                                "invalid JSON reader text scratch",
                            ))
                        })?;
                    (text, parsed.invalid_unicode.is_some())
                };
                let leaf = if nonempty && !invalid_unicode {
                    if text.is_empty() {
                        Err(ErrorCode::MinLength)
                    } else {
                        Ok(OutputValue::Text(text))
                    }
                } else {
                    parse_string_leaf(
                        field,
                        text,
                        invalid_unicode,
                        self.coerce,
                        &mut self.workspace.pattern,
                    )
                    .map_err(ScanError::Core)?
                };
                match leaf {
                    Ok(leaf) => self.box_leaf(index, leaf),
                    Err(code) => {
                        self.record(location, code)?;
                        Ok(None)
                    }
                }
            }
            Some(b't' | b'f') => {
                let value = self.reader.peek() == Some(b't');
                self.reader
                    .parse_literal(if value { b"true" } else { b"false" })?;
                if primitive != PrimitiveType::Bool {
                    self.record(location, ErrorCode::TypeMismatch)?;
                    return Ok(None);
                }
                self.store_scalar(field, ScalarValue::Boolean(value), location)
            }
            Some(b'-' | b'0'..=b'9') => {
                let prefix = self.reader.number_prefix();
                let slot = index % self.workspace.validated.len();
                if let Some(cached) = self.workspace.validated[slot]
                    && cached.index == index
                    && Some(cached.prefix) == prefix
                    && self.reader.advance_valid_number(cached.width)
                {
                    return self.box_leaf(0, OutputValue::Scalar(cached.value));
                }
                let start = self.reader.cursor();
                if !is_numeric_or_bool(primitive) {
                    self.reader.parse_number()?;
                    self.record(location, ErrorCode::TypeMismatch)?;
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
                    return self.store_scalar(field, ScalarValue::Unsigned(value), location);
                }
                let fast_value = match primitive {
                    PrimitiveType::Float64 => {
                        self.reader.try_short_decimal().map(ScalarValue::Float)
                    }
                    PrimitiveType::Int8
                    | PrimitiveType::Int16
                    | PrimitiveType::Int32
                    | PrimitiveType::Int64 => self
                        .reader
                        .try_single_digit_integer()
                        .map(ScalarValue::Signed),
                    _ => None,
                };
                if let Some(value) = fast_value {
                    // Include the proven delimiter in the prefix so a longer token
                    // with the same leading digits can never reuse this result.
                    let width = self.reader.cursor() - start;
                    let output = self.store_scalar(field, value, location)?;
                    if let Some(prefix) = prefix
                        && width < prefix.len()
                        && self.workspace.error_count == 0
                    {
                        self.workspace.validated[slot] = Some(ValidNumber {
                            index,
                            prefix,
                            width,
                            value,
                        });
                    }
                    return Ok(output);
                }
                let (token, kind) = self.reader.read_number()?;
                match parse_json_number(token, kind, primitive, self.coerce) {
                    Ok(value) => self.store_scalar(field, value, location),
                    Err(code) => {
                        self.record(location, code)?;
                        Ok(None)
                    }
                }
            }
            Some(b'{' | b'[') => {
                self.reader
                    .skip_value(&mut self.workspace.reader, location.json_depth)?;
                self.record(location, ErrorCode::TypeMismatch)?;
                Ok(None)
            }
            _ => Err(ScanError::Reader(self.reader.syntax_error())),
        }
    }

    #[inline(always)]
    fn store_scalar(
        &mut self,
        field: licanius_core::CompiledField<'_>,
        value: ScalarValue,
        location: Location,
    ) -> Result<Option<O::Value>, ScanError<O::Error>> {
        if let Some(code) = field.check_scalar(value) {
            self.record(location, code)?;
            return Ok(None);
        }
        self.box_leaf(0, OutputValue::Scalar(value))
    }

    #[inline(always)]
    fn box_leaf(
        &self,
        index: usize,
        leaf: OutputValue<'_>,
    ) -> Result<Option<O::Value>, ScanError<O::Error>> {
        self.output
            .as_ref()
            .map(|_| self.builder.leaf(index, leaf))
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
) -> Result<Result<OutputValue<'a>, ErrorCode>, CoreError> {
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
        return Ok(Ok(OutputValue::Text(text)));
    }
    if !coerce || !is_numeric_or_bool(primitive) {
        return Ok(Err(ErrorCode::TypeMismatch));
    }
    Ok(parse_text_value(text, primitive).and_then(|scalar| {
        field
            .check_scalar(scalar)
            .map_or(Ok(OutputValue::Scalar(scalar)), Err)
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
    report.set_item(
        "nested_path_bytes",
        path_bytes + workspace.path.capacity() * size_of::<PathSegment>(),
    )?;
    let member_span_bytes = workspace
        .member_span_bytes()
        .ok_or_else(|| NativeMemoryBudgetError::new_err("managed JSON workspace size overflow"))?;
    report.set_item("json_member_span_bytes", member_span_bytes)?;
    report.set_item("field_view_bytes", 0)?;
    report.set_item("extra_sample_bytes", 0)?;
    report.set_item("conversion_bytes", workspace.output_scratch)?;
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
