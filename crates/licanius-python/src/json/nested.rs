//! Nested fixed-schema JSON validation for Phase 0.7.

use std::mem::size_of;

use licanius_core::{
    BoundedText, CompiledSchema, ErrorCode, PatternScratch, PrimitiveType, ScalarValue,
    bounded_text, checked_count_add,
};
use pyo3::exceptions::PyMemoryError;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyBytes, PyDict, PyList, PyString, PyTuple};

use crate::errors::{
    NativeCountOverflowError, NativeJsonDocumentError, NativeLimitExceededError,
    NativeMemoryBudgetError, NativeUnsupportedInputError, map_core_error, memory_budget_error,
};
use crate::rows::nested::{NestedSchema, Node};
use crate::scalar_conversion::{parse_json_number, parse_text_value};

use super::output::box_scalar;
use super::reader::{JsonReader, ReadError, ReaderWorkspace};
use super::{JsonComponents, JsonOptions};

const MAX_PATH: usize = 16;
const MAX_RECORD_MEMBERS: usize = 4_096;

#[derive(Clone, Copy, Default)]
enum PathSegment {
    #[default]
    Empty,
    Field(u32),
    Index(usize),
    Extra,
}

#[derive(Clone)]
struct NestedIssue {
    row: u64,
    field_index: Option<u32>,
    code: ErrorCode,
    path: [PathSegment; MAX_PATH],
    path_len: u8,
    extra_name: Option<BoundedText<256>>,
}

#[derive(Clone)]
struct MemberSpan {
    field_index: Option<usize>,
    extra_name: Option<BoundedText<256>>,
    start: usize,
    end: usize,
}

struct Workspace {
    issues: Vec<NestedIssue>,
    members: Vec<MemberSpan>,
    reader: ReaderWorkspace,
    pattern: PatternScratch,
    rows_examined: u64,
    error_count: u64,
    max_errors: usize,
    managed_bytes: usize,
}

#[derive(Debug)]
enum ScanError {
    Reader(ReadError),
    CountOverflow,
    Python(PyErr),
}

impl From<ReadError> for ScanError {
    fn from(error: ReadError) -> Self {
        Self::Reader(error)
    }
}

impl From<PyErr> for ScanError {
    fn from(error: PyErr) -> Self {
        Self::Python(error)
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
    let member_span_bytes = MAX_RECORD_MEMBERS
        .checked_mul(size_of::<MemberSpan>())
        .ok_or_else(|| NativeMemoryBudgetError::new_err("nested member workspace size overflow"))?;
    let report = size_of::<Workspace>();
    let text_scratch = PatternScratch::required_bytes(schema.max_pattern_states())
        .ok_or_else(|| NativeMemoryBudgetError::new_err("nested text workspace size overflow"))?;
    let plan = JsonComponents {
        max_errors,
        field_capacity: 0,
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
    let _ = nested;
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
    let mut scanner = Scanner {
        reader: JsonReader::new(bytes.as_bytes()),
        schema,
        nested,
        workspace: &mut workspace,
        py,
        coerce: options.coerce,
        max_rows: options.max_rows,
        memory_budget: options.memory_budget,
        output: options.output.then(|| PyList::empty(py)),
    };
    scanner.scan().map_err(|error| map_scan_error(py, error))?;
    let output = scanner.output.take().map(Bound::unbind);
    drop(scanner);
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
        let mut members = Vec::new();
        members
            .try_reserve_exact(MAX_RECORD_MEMBERS)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        let workspace = Self {
            issues,
            members,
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
            self.members
                .capacity()
                .checked_mul(size_of::<MemberSpan>())?,
            self.reader.managed_bytes(),
            self.pattern.bytes(),
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
    }

    fn record(&mut self, issue: NestedIssue) -> Result<(), ScanError> {
        self.error_count =
            checked_count_add(self.error_count, 1).ok_or(ScanError::CountOverflow)?;
        if self.issues.len() < self.max_errors {
            self.issues.push(issue);
        }
        Ok(())
    }

    fn begin_row(&mut self) {
        self.members.clear();
        self.reader.begin_row();
    }
}

struct Scanner<'a, 'py> {
    reader: JsonReader<'a>,
    schema: &'a CompiledSchema,
    nested: &'a NestedSchema,
    workspace: &'a mut Workspace,
    py: Python<'py>,
    coerce: bool,
    max_rows: Option<usize>,
    memory_budget: usize,
    output: Option<Bound<'py, PyList>>,
}

impl Scanner<'_, '_> {
    fn scan(&mut self) -> Result<(), ScanError> {
        if !self.reader.begin_document()? {
            return Ok(());
        }
        let mut row = 0usize;
        loop {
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
                output.append(row_output.bind(self.py))?;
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
        extra_name: Option<BoundedText<256>>,
    ) -> Result<(), ScanError> {
        self.workspace.record(NestedIssue {
            row,
            field_index,
            code,
            path,
            path_len: u8::try_from(path_len).map_err(|_| ScanError::CountOverflow)?,
            extra_name,
        })?;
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
    ) -> Result<Option<Py<PyAny>>, ScanError> {
        if let Node::Nullable { nullable, inner } = node {
            if self.reader.peek() == Some(b'n') {
                self.reader.parse_literal(b"null")?;
                if *nullable {
                    return Ok(self.output.as_ref().map(|_| self.py.None()));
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
            Node::Struct { fields, lookup } => {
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
                let (base, end, object_end) = self.collect_object(lookup, json_depth)?;
                let valid_before = self.workspace.error_count;
                let mut output_object = self.output.as_ref().map(|_| PyDict::new(self.py));
                for (index, field) in fields.iter().enumerate() {
                    if path_len >= MAX_PATH {
                        return Err(ScanError::Reader(ReadError::Limit {
                            name: "max_depth",
                            value: MAX_PATH,
                        }));
                    }
                    let member_index = (base..end)
                        .find(|&slot| self.workspace.members[slot].field_index == Some(index));
                    let mut child_path = path;
                    child_path[path_len] = PathSegment::Field(field.name_id);
                    let Some(member_index) = member_index else {
                        self.record(
                            row,
                            if root_field.is_none() {
                                Some(index as u32)
                            } else {
                                root_field
                            },
                            ErrorCode::MissingField,
                            child_path,
                            path_len + 1,
                            None,
                        )?;
                        output_object = None;
                        continue;
                    };
                    let member = self.workspace.members[member_index].clone();
                    self.reader.reset_for_replay(&mut self.workspace.reader);
                    self.reader.seek(member.start);
                    let child_root = root_field.or(Some(index as u32));
                    let value = self.scan_node(
                        &field.node,
                        row,
                        child_root,
                        child_path,
                        path_len + 1,
                        json_depth + 1,
                    )?;
                    if self.reader.cursor() != member.end {
                        return Err(ScanError::Reader(self.reader.syntax_error()));
                    }
                    if let (Some(object), Some(value)) = (&output_object, value) {
                        object.set_item(self.nested.name(field.name_id), value.bind(self.py))?;
                    } else if self.workspace.error_count != valid_before {
                        output_object = None;
                    }
                }
                // Extras follow all declared descendants, preserving their
                // original object order.
                for slot in base..end {
                    let member = self.workspace.members[slot].clone();
                    if let Some(name) = member.extra_name {
                        let mut extra_path = path;
                        let extra_len = if path_len < MAX_PATH {
                            extra_path[path_len] = PathSegment::Extra;
                            path_len + 1
                        } else {
                            path_len
                        };
                        self.record(
                            row,
                            root_field,
                            ErrorCode::ExtraField,
                            extra_path,
                            extra_len,
                            Some(name),
                        )?;
                        output_object = None;
                    }
                }
                self.workspace.members.truncate(base);
                self.reader.seek(object_end);
                if self.workspace.error_count != valid_before {
                    output_object = None;
                }
                Ok(output_object.map(|value| value.into_any().unbind()))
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
                let start = self.reader.cursor();
                let (length, end) = self
                    .reader
                    .count_array_values(&mut self.workspace.reader, json_depth)?;
                if minimum.is_some_and(|limit| length < limit) {
                    self.record(row, root_field, ErrorCode::MinLength, path, path_len, None)?;
                } else if maximum.is_some_and(|limit| length > limit) {
                    self.record(row, root_field, ErrorCode::MaxLength, path, path_len, None)?;
                }
                self.reader.reset_for_replay(&mut self.workspace.reader);
                self.reader.seek(start);
                let empty = self
                    .reader
                    .begin_array(&mut self.workspace.reader, json_depth)?;
                let mut output_list = self.output.as_ref().map(|_| PyList::empty(self.py));
                if !empty {
                    for index in 0..length {
                        if path_len >= MAX_PATH {
                            return Err(ScanError::Reader(ReadError::Limit {
                                name: "max_depth",
                                value: MAX_PATH,
                            }));
                        }
                        let mut item_path = path;
                        item_path[path_len] = PathSegment::Index(index);
                        let item_value = self.scan_node(
                            item,
                            row,
                            root_field,
                            item_path,
                            path_len + 1,
                            json_depth + 1,
                        )?;
                        if let (Some(list), Some(value)) = (&output_list, item_value) {
                            list.append(value.bind(self.py))?;
                        } else if self.workspace.error_count != 0 {
                            output_list = None;
                        }
                        if self.reader.finish_array_item(&mut self.workspace.reader)? {
                            if index + 1 != length {
                                return Err(ScanError::Reader(self.reader.syntax_error()));
                            }
                            break;
                        }
                        if index + 1 == length {
                            return Err(ScanError::Reader(self.reader.syntax_error()));
                        }
                    }
                }
                self.reader.seek(end);
                if self.workspace.error_count != 0 {
                    output_list = None;
                }
                Ok(output_list.map(|value| value.into_any().unbind()))
            }
            Node::Scalar(index) => {
                self.scan_scalar(*index, row, root_field, path, path_len, json_depth)
            }
            Node::Nullable { .. } => unreachable!(),
        }
    }

    fn collect_object(
        &mut self,
        lookup: &std::collections::HashMap<String, usize>,
        depth: usize,
    ) -> Result<(usize, usize, usize), ScanError> {
        self.reader.reset_for_replay(&mut self.workspace.reader);
        let base = self.workspace.members.len();
        let (object, empty) = self
            .reader
            .begin_object(&mut self.workspace.reader, depth)?;
        if !empty {
            loop {
                let offset = self.reader.decode_object_key(&mut self.workspace.reader)?;
                let key = std::str::from_utf8(&self.workspace.reader.string_scratch)
                    .expect("decoded JSON keys are UTF-8");
                let field_index = lookup.get(key).copied();
                let extra_name = field_index.is_none().then(|| BoundedText::<256>::new(key));
                self.reader
                    .track_decoded_key(&mut self.workspace.reader, object, offset)?;
                self.reader.require_colon()?;
                let start = self.reader.cursor();
                self.reader
                    .skip_value(&mut self.workspace.reader, depth + 1)?;
                let end = self.reader.cursor();
                self.workspace.members.try_reserve(1).map_err(|_| {
                    ScanError::Python(PyMemoryError::new_err(
                        "could not reserve nested JSON member spans",
                    ))
                })?;
                self.workspace.members.push(MemberSpan {
                    field_index,
                    extra_name,
                    start,
                    end,
                });
                if self
                    .reader
                    .finish_object_member(&mut self.workspace.reader)?
                {
                    break;
                }
            }
        }
        Ok((base, self.workspace.members.len(), self.reader.cursor()))
    }

    fn scan_scalar(
        &mut self,
        index: usize,
        row: u64,
        root_field: Option<u32>,
        path: [PathSegment; MAX_PATH],
        path_len: usize,
        depth: usize,
    ) -> Result<Option<Py<PyAny>>, ScanError> {
        let field = self
            .schema
            .field(index)
            .expect("nested scalar refers to a compiled schema field");
        let primitive = field.spec().primitive;
        match self.reader.peek() {
            Some(b'"') => {
                if let Some(text) = self.reader.try_borrow_string() {
                    let (code, value) = parse_string_leaf(
                        self.py,
                        field,
                        primitive,
                        text,
                        false,
                        self.coerce,
                        self.output.is_some(),
                        self.memory_budget,
                        &mut self.workspace.pattern,
                    )
                    .map_err(ScanError::Python)?;
                    if let Some(code) = code {
                        self.record(row, root_field, code, path, path_len, None)?;
                        return Ok(None);
                    }
                    return Ok(value);
                }
                let parsed = self
                    .reader
                    .parse_string(&mut self.workspace.reader, false)?;
                let invalid_unicode = parsed.invalid_unicode.is_some();
                let text = std::str::from_utf8(&self.workspace.reader.string_scratch)
                    .expect("decoded JSON string contains UTF-8");
                let (code, value) = parse_string_leaf(
                    self.py,
                    field,
                    primitive,
                    text,
                    invalid_unicode,
                    self.coerce,
                    self.output.is_some(),
                    self.memory_budget,
                    &mut self.workspace.pattern,
                )
                .map_err(ScanError::Python)?;
                if let Some(code) = code {
                    self.record(row, root_field, code, path, path_len, None)?;
                    return Ok(None);
                }
                Ok(value)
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
    ) -> Result<Option<Py<PyAny>>, ScanError> {
        if let Some(code) = field.check_scalar(value) {
            self.record(row, root_field, code, path, path_len, None)?;
            return Ok(None);
        }
        if self.output.is_some() {
            Ok(Some(box_scalar(self.py, value)?))
        } else {
            Ok(None)
        }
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

#[allow(clippy::too_many_arguments)]
fn parse_string_leaf(
    py: Python<'_>,
    field: licanius_core::CompiledField<'_>,
    primitive: PrimitiveType,
    text: &str,
    invalid_unicode: bool,
    coerce: bool,
    output: bool,
    memory_budget: usize,
    pattern: &mut PatternScratch,
) -> PyResult<(Option<ErrorCode>, Option<Py<PyAny>>)> {
    if invalid_unicode {
        let code = if primitive.is_text() {
            ErrorCode::InvalidUnicode
        } else if coerce && is_numeric_or_bool(primitive) {
            ErrorCode::InvalidToken
        } else {
            ErrorCode::TypeMismatch
        };
        return Ok((Some(code), None));
    }
    if primitive.is_text() {
        if let Some(rules) = field.scalar_rules() {
            let char_count = text.chars().count();
            if let Some(code) = rules.check_text_prefix(text.chars(), char_count, text.len() as u64)
            {
                return Ok((Some(code), None));
            }
            if let Some(code) = rules
                .check_text_tail(text, pattern)
                .map_err(|error| map_core_error(py, error, memory_budget))?
            {
                return Ok((Some(code), None));
            }
        }
        let value = output
            .then(|| PyString::from_bytes(py, text.as_bytes()).map(|v| v.into_any().unbind()))
            .transpose()?;
        return Ok((None, value));
    }
    if !coerce || !is_numeric_or_bool(primitive) {
        return Ok((Some(ErrorCode::TypeMismatch), None));
    }
    let scalar = match parse_text_value(text, primitive) {
        Ok(value) => value,
        Err(code) => return Ok((Some(code), None)),
    };
    if let Some(code) = field.check_scalar(scalar) {
        return Ok((Some(code), None));
    }
    let value = output.then(|| box_scalar(py, scalar)).transpose()?;
    Ok((None, value))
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
    report.set_item(
        "json_member_span_bytes",
        workspace.members.capacity() * size_of::<MemberSpan>(),
    )?;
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
        let (path, path_truncated) = render_path(py, nested, issue)?;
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

fn render_path<'py>(
    py: Python<'py>,
    nested: &NestedSchema,
    issue: &NestedIssue,
) -> PyResult<(Bound<'py, PyTuple>, bool)> {
    let mut parts = Vec::<Py<PyAny>>::new();
    parts
        .try_reserve_exact(issue.path_len as usize)
        .map_err(|_| PyMemoryError::new_err("could not reserve nested JSON issue path"))?;
    let mut bytes = 0usize;
    let mut truncated = false;
    for segment in issue.path.iter().take(issue.path_len as usize) {
        match segment {
            PathSegment::Field(id) => {
                let name = nested.name(*id);
                let shown = bounded_text(name, 256usize.saturating_sub(bytes));
                truncated |= shown.len() < name.len();
                bytes = bytes.saturating_add(shown.len());
                parts.push(PyString::new(py, &shown).into_any().unbind());
            }
            PathSegment::Index(index) => {
                bytes = bytes.saturating_add(index.to_string().len());
                truncated |= bytes > 256;
                parts.push(index.into_pyobject(py)?.into_any().unbind());
            }
            PathSegment::Extra => {
                let name = issue
                    .extra_name
                    .as_ref()
                    .map(BoundedText::as_str)
                    .unwrap_or("");
                let shown = bounded_text(name, 256usize.saturating_sub(bytes));
                truncated |= shown.len() < name.len() || name.ends_with('…');
                bytes = bytes.saturating_add(shown.len());
                parts.push(PyString::new(py, &shown).into_any().unbind());
            }
            PathSegment::Empty => unreachable!(),
        }
    }
    Ok((
        PyTuple::new(py, parts.iter().map(|value| value.bind(py)))?,
        truncated,
    ))
}

fn map_scan_error(py: Python<'_>, error: ScanError) -> PyErr {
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
        ScanError::Python(error) => error,
    }
}
