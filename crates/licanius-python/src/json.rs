//! Bounded scanner for one flat JSON record array.
//!
//! JSON framing and values are scanned in Rust. Report-only calls retain no
//! Python rows or scalar objects. The source byte slice is borrowed for the
//! complete call and is never retained by the report.

use std::collections::hash_map::RandomState;
use std::hash::BuildHasher;
use std::mem::size_of;

use licanius_core::{
    ArrowStorage, BoundedText, CompiledSchema, ErrorCode, PatternScratch, PrimitiveType,
    ScalarValue,
};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyBytes, PyDict, PyList, PyString};

use crate::errors::{
    NativeCountOverflowError, NativeJsonDocumentError, NativeLimitExceededError,
    NativeMemoryBudgetError, NativeSchemaError, NativeUnsupportedInputError, map_core_error,
    memory_budget_error,
};
use crate::scalar_conversion::{JsonNumberKind, parse_json_number, parse_text_value};

const MAX_RECORD_BYTES: usize = 1_048_576;
const MAX_STRING_TOKEN_BYTES: usize = 262_144;
const MAX_NUMBER_TOKEN_BYTES: usize = 1_024;
const MAX_DEPTH: usize = 32;
const MAX_RECORD_MEMBERS: usize = 4_096;

#[derive(Clone, Copy)]
struct KeyEntry {
    object: u32,
    hash: u64,
    start: usize,
    len: usize,
}

#[derive(Clone, Copy)]
struct ContainerFrame {
    kind: u8,
}

struct PendingExtra {
    name: BoundedText<256>,
}

struct JsonIssue {
    row: u64,
    field_index: Option<u32>,
    extra_name: Option<u32>,
    code: ErrorCode,
}

struct JsonWorkspace {
    samples: Vec<JsonIssue>,
    pending_extras: Vec<PendingExtra>,
    extra_names: Vec<BoundedText<256>>,
    field_codes: Vec<Option<ErrorCode>>,
    seen_fields: Vec<bool>,
    output_values: Vec<Option<Py<PyAny>>>,
    string_scratch: Vec<u8>,
    key_storage: Vec<u8>,
    keys: Vec<KeyEntry>,
    frames: Vec<ContainerFrame>,
    pattern: PatternScratch,
    pending_extra_count: u64,
    rows_examined: u64,
    error_count: u64,
    max_errors: usize,
    output: bool,
}

impl JsonWorkspace {
    fn components(
        schema: &CompiledSchema,
        max_errors: usize,
        output: bool,
    ) -> Option<JsonComponents> {
        let fields = schema.fields().len();
        Some(JsonComponents {
            report: size_of::<Self>(),
            sample: max_errors.checked_mul(size_of::<JsonIssue>())?,
            extra_samples: max_errors
                .checked_mul(size_of::<PendingExtra>())?
                .checked_add(max_errors.checked_mul(size_of::<BoundedText<256>>())?)?,
            field_view: fields
                .checked_mul(size_of::<Option<ErrorCode>>())?
                .checked_add(fields.checked_mul(size_of::<bool>())?)?,
            conversion: if output {
                fields.checked_mul(size_of::<Option<Py<PyAny>>>())?
            } else {
                0
            },
            json_string: MAX_STRING_TOKEN_BYTES,
            json_keys: MAX_RECORD_BYTES
                .checked_add(MAX_RECORD_MEMBERS.checked_mul(size_of::<KeyEntry>())?)?,
            json_state: (MAX_DEPTH + 1).checked_mul(size_of::<ContainerFrame>())?,
            text_scratch: PatternScratch::required_bytes(schema.max_pattern_states())?,
        })
    }

    fn required_bytes(schema: &CompiledSchema, max_errors: usize, output: bool) -> Option<usize> {
        Self::components(schema, max_errors, output)?.total()
    }

    fn try_new(
        schema: &CompiledSchema,
        max_errors: usize,
        output: bool,
        memory_budget: usize,
        py: Python<'_>,
    ) -> PyResult<Self> {
        let required = Self::required_bytes(schema, max_errors, output).ok_or_else(|| {
            NativeMemoryBudgetError::new_err("managed JSON workspace size overflow")
        })?;
        if required > memory_budget {
            return Err(memory_budget_error(py, required, memory_budget));
        }

        let mut workspace = Self {
            samples: Vec::new(),
            pending_extras: Vec::new(),
            extra_names: Vec::new(),
            field_codes: Vec::new(),
            seen_fields: Vec::new(),
            output_values: Vec::new(),
            string_scratch: Vec::new(),
            key_storage: Vec::new(),
            keys: Vec::new(),
            frames: Vec::new(),
            pattern: PatternScratch::try_new(schema.max_pattern_states())
                .map_err(|error| map_core_error(py, error, memory_budget))?,
            pending_extra_count: 0,
            rows_examined: 0,
            error_count: 0,
            max_errors,
            output,
        };
        workspace
            .samples
            .try_reserve_exact(max_errors)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace
            .pending_extras
            .try_reserve_exact(max_errors)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace
            .extra_names
            .try_reserve_exact(max_errors)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace
            .field_codes
            .try_reserve_exact(schema.fields().len())
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace.field_codes.resize(schema.fields().len(), None);
        workspace
            .seen_fields
            .try_reserve_exact(schema.fields().len())
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace.seen_fields.resize(schema.fields().len(), false);
        if output {
            workspace
                .output_values
                .try_reserve_exact(schema.fields().len())
                .map_err(|_| memory_budget_error(py, required, memory_budget))?;
            workspace
                .output_values
                .resize_with(schema.fields().len(), || None);
        }
        workspace
            .string_scratch
            .try_reserve_exact(MAX_STRING_TOKEN_BYTES)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace
            .key_storage
            .try_reserve_exact(MAX_RECORD_BYTES)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace
            .keys
            .try_reserve_exact(MAX_RECORD_MEMBERS)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace
            .frames
            .try_reserve_exact(MAX_DEPTH + 1)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;

        let actual = workspace.managed_bytes();
        if actual > memory_budget {
            return Err(memory_budget_error(py, actual, memory_budget));
        }
        Ok(workspace)
    }

    fn managed_bytes(&self) -> usize {
        size_of::<Self>()
            + self.samples.capacity() * size_of::<JsonIssue>()
            + self.pending_extras.capacity() * size_of::<PendingExtra>()
            + self.extra_names.capacity() * size_of::<BoundedText<256>>()
            + self.field_codes.capacity() * size_of::<Option<ErrorCode>>()
            + self.seen_fields.capacity() * size_of::<bool>()
            + self.output_values.capacity() * size_of::<Option<Py<PyAny>>>()
            + self.string_scratch.capacity()
            + self.key_storage.capacity()
            + self.keys.capacity() * size_of::<KeyEntry>()
            + self.frames.capacity() * size_of::<ContainerFrame>()
            + self.pattern.bytes()
    }

    fn begin_row(&mut self) {
        self.pending_extras.clear();
        self.pending_extra_count = 0;
        self.keys.clear();
        self.key_storage.clear();
        self.frames.clear();
        self.field_codes.fill(None);
        self.seen_fields.fill(false);
        self.output_values
            .iter_mut()
            .for_each(|value| *value = None);
        self.string_scratch.clear();
    }

    fn record(&mut self, row: u64, field_index: Option<u32>, code: ErrorCode) -> Result<(), ()> {
        self.error_count = self.error_count.checked_add(1).ok_or(())?;
        if self.samples.len() < self.max_errors {
            self.samples.push(JsonIssue {
                row,
                field_index,
                extra_name: None,
                code,
            });
        }
        Ok(())
    }

    fn finish_object_row(&mut self, row: u64) -> Result<(), ()> {
        let mut row_valid = true;
        for index in 0..self.field_codes.len() {
            let code = if self.seen_fields[index] {
                self.field_codes[index]
            } else {
                Some(ErrorCode::MissingField)
            };
            if let Some(code) = code {
                row_valid = false;
                self.record(row, Some(index as u32), code)?;
            }
        }
        self.error_count = self
            .error_count
            .checked_add(self.pending_extra_count)
            .ok_or(())?;
        if self.pending_extra_count != 0 {
            row_valid = false;
        }
        for pending in self.pending_extras.drain(..) {
            if self.samples.len() >= self.max_errors {
                break;
            }
            let name_index = self.extra_names.len() as u32;
            self.extra_names.push(pending.name);
            self.samples.push(JsonIssue {
                row,
                field_index: None,
                extra_name: Some(name_index),
                code: ErrorCode::ExtraField,
            });
        }
        if !row_valid {
            self.output_values
                .iter_mut()
                .for_each(|value| *value = None);
        }
        Ok(())
    }

    fn record_invalid_row(&mut self, row: u64) -> Result<(), ()> {
        self.record(row, None, ErrorCode::InvalidRow)
    }

    fn push_extra(&mut self, name: BoundedText<256>) -> Result<(), JsonError> {
        self.pending_extra_count = self
            .pending_extra_count
            .checked_add(1)
            .ok_or(JsonError::CountOverflow)?;
        if self.pending_extras.len() < self.max_errors {
            self.pending_extras.push(PendingExtra { name });
        }
        Ok(())
    }

    fn report(&self, py: Python<'_>, schema: &CompiledSchema) -> PyResult<Py<PyDict>> {
        let report = PyDict::new(py);
        let errors = PyList::empty(py);
        for issue in &self.samples {
            let field = if let Some(index) = issue.field_index {
                Some(BoundedText::<256>::new(
                    &schema.fields()[index as usize].name,
                ))
            } else {
                issue
                    .extra_name
                    .map(|index| self.extra_names[index as usize].clone())
            };
            errors.append((
                issue.row,
                issue.field_index,
                field.map(|name| name.as_str().to_owned()),
                issue.code.as_str(),
            ))?;
        }
        let report_bytes = size_of::<Self>();
        let sample_bytes = self.samples.capacity() * size_of::<JsonIssue>();
        let extra_sample_bytes = self.pending_extras.capacity() * size_of::<PendingExtra>()
            + self.extra_names.capacity() * size_of::<BoundedText<256>>();
        let field_view_bytes = self.field_codes.capacity() * size_of::<Option<ErrorCode>>()
            + self.seen_fields.capacity() * size_of::<bool>();
        let conversion_bytes = self.output_values.capacity() * size_of::<Option<Py<PyAny>>>();
        let string_scratch_bytes = self.string_scratch.capacity();
        let duplicate_key_bytes =
            self.key_storage.capacity() + self.keys.capacity() * size_of::<KeyEntry>();
        let parser_state_bytes = self.frames.capacity() * size_of::<ContainerFrame>();
        let text_scratch_bytes = self.pattern.bytes();
        let managed_bytes = self.managed_bytes();
        report.set_item("rows_examined", self.rows_examined)?;
        report.set_item("error_count", self.error_count)?;
        report.set_item("errors", errors)?;
        report.set_item("valid", self.error_count == 0)?;
        report.set_item("truncated", self.error_count > self.samples.len() as u64)?;
        report.set_item("managed_bytes", managed_bytes)?;
        report.set_item("report_bytes", report_bytes)?;
        report.set_item("field_view_bytes", field_view_bytes)?;
        report.set_item("sample_bytes", sample_bytes)?;
        report.set_item("extra_sample_bytes", extra_sample_bytes)?;
        report.set_item("conversion_bytes", conversion_bytes)?;
        report.set_item("json_string_scratch_bytes", string_scratch_bytes)?;
        report.set_item("json_duplicate_key_bytes", duplicate_key_bytes)?;
        report.set_item("json_parser_state_bytes", parser_state_bytes)?;
        report.set_item("text_scratch_bytes", text_scratch_bytes)?;
        report.set_item("schema_bytes", 0)?;
        report.set_item("row_mode", true)?;
        report.set_item("json_mode", true)?;
        report.set_item("effective_workers", usize::from(self.rows_examined != 0))?;
        Ok(report.into())
    }
}

pub(super) struct JsonComponents {
    pub(super) report: usize,
    pub(super) sample: usize,
    pub(super) extra_samples: usize,
    pub(super) field_view: usize,
    pub(super) conversion: usize,
    pub(super) json_string: usize,
    pub(super) json_keys: usize,
    pub(super) json_state: usize,
    pub(super) text_scratch: usize,
}

impl JsonComponents {
    pub(super) fn total(&self) -> Option<usize> {
        [
            self.report,
            self.sample,
            self.extra_samples,
            self.field_view,
            self.conversion,
            self.json_string,
            self.json_keys,
            self.json_state,
            self.text_scratch,
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
    }
}

enum JsonError {
    Document { code: &'static str, offset: usize },
    Limit { name: &'static str, value: usize },
    CountOverflow,
    Python(PyErr),
}

struct ParsedString {
    quote_offset: usize,
    invalid_unicode: Option<usize>,
}

pub(super) struct JsonOptions {
    pub(super) max_errors: usize,
    pub(super) memory_budget: usize,
    pub(super) max_rows: Option<usize>,
    pub(super) coerce: bool,
    pub(super) output: bool,
}

struct JsonScanner<'a, 'py> {
    source: &'a [u8],
    cursor: usize,
    record_start: Option<usize>,
    schema: &'a CompiledSchema,
    field_keys: &'a [Py<PyString>],
    workspace: &'a mut JsonWorkspace,
    py: Python<'py>,
    coerce: bool,
    max_rows: Option<usize>,
    hash_state: RandomState,
    next_object: u32,
    output_rows: Option<Bound<'py, PyList>>,
    memory_budget: usize,
}

impl<'a, 'py> JsonScanner<'a, 'py> {
    fn new(
        source: &'a [u8],
        schema: &'a CompiledSchema,
        field_keys: &'a [Py<PyString>],
        workspace: &'a mut JsonWorkspace,
        py: Python<'py>,
        options: JsonOptions,
    ) -> Self {
        let output_rows = workspace.output.then(|| PyList::empty(py));
        Self {
            source,
            cursor: 0,
            record_start: None,
            schema,
            field_keys,
            workspace,
            py,
            coerce: options.coerce,
            max_rows: options.max_rows,
            memory_budget: options.memory_budget,
            hash_state: RandomState::new(),
            next_object: 0,
            output_rows,
        }
    }

    fn scan(&mut self) -> Result<(), JsonError> {
        self.skip_whitespace()?;
        if self.peek() != Some(b'[') {
            return Err(JsonError::Document {
                code: "invalid_framing",
                offset: self.cursor,
            });
        }
        self.cursor += 1;
        self.skip_whitespace()?;
        if self.peek() == Some(b']') {
            self.cursor += 1;
            self.finish_document()?;
            return Ok(());
        }

        let mut row = 0usize;
        loop {
            self.skip_whitespace()?;
            if let Some(limit) = self.max_rows
                && row >= limit
            {
                match self.peek() {
                    Some(b']') => return Err(self.syntax_error()),
                    Some(byte) if is_value_starter(byte) => {
                        return Err(JsonError::Limit {
                            name: "max_rows",
                            value: limit,
                        });
                    }
                    _ => {
                        return Err(self.syntax_error());
                    }
                }
            }
            if self.peek().is_none() {
                return Err(self.syntax_error());
            }

            let row_number = u64::try_from(row).map_err(|_| JsonError::CountOverflow)?;
            self.record_start = Some(self.cursor);
            self.next_object = 0;
            self.workspace.begin_row();
            let is_object = self.peek() == Some(b'{');
            if is_object {
                self.parse_object(true, 1)?;
                self.workspace
                    .finish_object_row(row_number)
                    .map_err(|_| JsonError::CountOverflow)?;
            } else {
                self.parse_value(1)?;
                self.workspace
                    .record_invalid_row(row_number)
                    .map_err(|_| JsonError::CountOverflow)?;
            }
            self.workspace.rows_examined = self
                .workspace
                .rows_examined
                .checked_add(1)
                .ok_or(JsonError::CountOverflow)?;
            row = row.checked_add(1).ok_or(JsonError::CountOverflow)?;

            if self.workspace.error_count != 0 {
                self.output_rows = None;
            } else if self.output_rows.is_some() {
                self.append_output_row()?;
            }
            self.record_start = None;
            self.skip_whitespace()?;
            match self.peek() {
                Some(b',') => {
                    self.cursor += 1;
                    self.skip_whitespace()?;
                    if self.peek() == Some(b']') {
                        return Err(self.syntax_error());
                    }
                }
                Some(b']') => {
                    self.cursor += 1;
                    self.finish_document()?;
                    return Ok(());
                }
                _ => return Err(self.syntax_error()),
            }
        }
    }

    fn append_output_row(&mut self) -> Result<(), JsonError> {
        let dictionary = PyDict::new(self.py);
        for (key, value) in self.field_keys.iter().zip(&self.workspace.output_values) {
            let value = value
                .as_ref()
                .expect("valid JSON row has every schema field");
            dictionary
                .set_item(key.bind(self.py), value.bind(self.py))
                .map_err(JsonError::Python)?;
        }
        self.output_rows
            .as_ref()
            .expect("output rows were requested")
            .append(dictionary)
            .map_err(JsonError::Python)
    }

    fn finish_document(&mut self) -> Result<(), JsonError> {
        self.skip_whitespace()?;
        if self.cursor != self.source.len() {
            return Err(JsonError::Document {
                code: "trailing_input",
                offset: self.cursor,
            });
        }
        Ok(())
    }

    fn parse_value(&mut self, depth: usize) -> Result<(), JsonError> {
        match self.peek() {
            Some(b'"') => {
                self.parse_string(false)?;
                Ok(())
            }
            Some(b'{') => self.parse_object(false, depth),
            Some(b'[') => self.parse_array(depth),
            Some(b't') => self.parse_literal(b"true"),
            Some(b'f') => self.parse_literal(b"false"),
            Some(b'n') => self.parse_literal(b"null"),
            Some(b'-' | b'0'..=b'9') => {
                self.parse_number()?;
                Ok(())
            }
            _ => Err(self.syntax_error()),
        }
    }

    fn parse_declared_value(
        &mut self,
        index: usize,
        depth: usize,
    ) -> Result<Option<ErrorCode>, JsonError> {
        let field = self
            .schema
            .field(index)
            .expect("schema field index is valid");
        let primitive = field.spec().primitive;
        match self.peek() {
            Some(b'n') => {
                self.parse_literal(b"null")?;
                if field.spec().nullable {
                    if self.output_rows.is_some() {
                        self.workspace.output_values[index] = Some(self.py.None());
                    }
                    Ok(None)
                } else {
                    Ok(Some(ErrorCode::NullNotAllowed))
                }
            }
            Some(b'"') => {
                let parsed = self.parse_string(false)?;
                let text = std::str::from_utf8(&self.workspace.string_scratch)
                    .expect("decoded JSON string contains UTF-8");
                if let Some(offset) = parsed.invalid_unicode {
                    let code = if primitive.is_text() {
                        ErrorCode::InvalidUnicode
                    } else if self.coerce && is_numeric_or_bool(primitive) {
                        ErrorCode::InvalidToken
                    } else {
                        ErrorCode::TypeMismatch
                    };
                    let _ = offset;
                    return Ok(Some(code));
                }
                if primitive.is_text() {
                    let rules = self
                        .schema
                        .field(index)
                        .expect("schema field index is valid")
                        .scalar_rules();
                    let pattern = &mut self.workspace.pattern;
                    if let Some(rules) = rules {
                        let count = text.chars().count();
                        if let Some(code) =
                            rules.check_text_prefix(text.chars(), count, text.len() as u64)
                        {
                            return Ok(Some(code));
                        }
                        if let Some(code) =
                            rules.check_text_tail(text, pattern).map_err(|error| {
                                JsonError::Python(map_core_error(
                                    self.py,
                                    error,
                                    self.memory_budget,
                                ))
                            })?
                        {
                            return Ok(Some(code));
                        }
                    }
                    if self.output_rows.is_some() {
                        self.workspace.output_values[index] = Some(
                            PyString::from_bytes(self.py, text.as_bytes())
                                .map_err(JsonError::Python)?
                                .into_any()
                                .unbind(),
                        );
                    }
                    return Ok(None);
                }
                if !self.coerce || !is_numeric_or_bool(primitive) {
                    return Ok(Some(ErrorCode::TypeMismatch));
                }
                let scalar = match parse_text_value(text, primitive) {
                    Ok(scalar) => scalar,
                    Err(code) => return Ok(Some(code)),
                };
                self.store_scalar(index, scalar)
            }
            Some(b't' | b'f') => {
                let value = self.peek() == Some(b't');
                self.parse_literal(if value { b"true" } else { b"false" })?;
                if primitive != PrimitiveType::Bool {
                    return Ok(Some(ErrorCode::TypeMismatch));
                }
                self.store_scalar(index, ScalarValue::Boolean(value))
            }
            Some(b'-' | b'0'..=b'9') => {
                if !is_numeric_or_bool(primitive) {
                    let _ = self.parse_number()?;
                    return Ok(Some(ErrorCode::TypeMismatch));
                }
                let (start, end, kind) = self.parse_number()?;
                let token = std::str::from_utf8(&self.source[start..end])
                    .expect("JSON numbers contain only ASCII");
                let scalar = match parse_json_number(token, kind, primitive, self.coerce) {
                    Ok(scalar) => scalar,
                    Err(code) => return Ok(Some(code)),
                };
                self.store_scalar(index, scalar)
            }
            Some(b'{' | b'[') => {
                self.parse_value(depth)?;
                Ok(Some(ErrorCode::TypeMismatch))
            }
            _ => Err(self.syntax_error()),
        }
    }

    fn store_scalar(
        &mut self,
        index: usize,
        scalar: ScalarValue,
    ) -> Result<Option<ErrorCode>, JsonError> {
        let field = self
            .schema
            .field(index)
            .expect("schema field index is valid");
        if let Some(code) = field.check_scalar(scalar) {
            return Ok(Some(code));
        }
        if self.output_rows.is_some() {
            self.workspace.output_values[index] =
                Some(box_scalar(self.py, scalar).map_err(JsonError::Python)?);
        }
        Ok(None)
    }

    fn parse_object(&mut self, record: bool, depth: usize) -> Result<(), JsonError> {
        self.check_depth_before_consume(depth)?;
        self.consume()?;
        let object = self.next_object;
        self.next_object = self
            .next_object
            .checked_add(1)
            .ok_or(JsonError::CountOverflow)?;
        self.workspace.frames.push(ContainerFrame { kind: b'{' });
        self.skip_whitespace()?;
        if self.peek() == Some(b'}') {
            self.consume()?;
            self.pop_frame(b'{')?;
            return Ok(());
        }
        loop {
            if self.peek() != Some(b'"') {
                return Err(self.syntax_error());
            }
            self.increment_member()?;
            let parsed = self.parse_string(true)?;
            let (field_index, extra_name) = {
                let key = self.workspace.string_scratch.as_slice();
                let key_text = std::str::from_utf8(key).map_err(|_| JsonError::Document {
                    code: "invalid_key_unicode",
                    offset: parsed.quote_offset,
                })?;
                let key_hash = self.hash_key(key);
                self.check_duplicate(object, key_hash, key, parsed.quote_offset)?;
                let field_index = if record {
                    self.schema.field_index(key_text)
                } else {
                    None
                };
                let extra_name =
                    (record && field_index.is_none()).then(|| BoundedText::<256>::new(key_text));
                Self::append_key(
                    &mut self.workspace.key_storage,
                    &mut self.workspace.keys,
                    object,
                    key_hash,
                    key,
                )?;
                (field_index, extra_name)
            };
            self.skip_whitespace()?;
            if self.peek() != Some(b':') {
                return Err(self.syntax_error());
            }
            self.consume()?;
            self.skip_whitespace()?;
            if record {
                if let Some(index) = field_index {
                    self.workspace.seen_fields[index] = true;
                    self.workspace.field_codes[index] =
                        self.parse_declared_value(index, depth + 1)?;
                } else {
                    self.workspace
                        .push_extra(extra_name.expect("extra key has a name"))?;
                    self.parse_value(depth + 1)?;
                }
            } else {
                self.parse_value(depth + 1)?;
            }
            self.skip_whitespace()?;
            match self.peek() {
                Some(b',') => {
                    self.consume()?;
                    self.skip_whitespace()?;
                    if self.peek() == Some(b'}') {
                        return Err(self.syntax_error());
                    }
                }
                Some(b'}') => {
                    self.consume()?;
                    self.pop_frame(b'{')?;
                    return Ok(());
                }
                _ => return Err(self.syntax_error()),
            }
        }
    }

    fn parse_array(&mut self, depth: usize) -> Result<(), JsonError> {
        self.check_depth_before_consume(depth)?;
        self.consume()?;
        self.workspace.frames.push(ContainerFrame { kind: b'[' });
        self.skip_whitespace()?;
        if self.peek() == Some(b']') {
            self.consume()?;
            self.pop_frame(b'[')?;
            return Ok(());
        }
        loop {
            self.parse_value(depth + 1)?;
            self.skip_whitespace()?;
            match self.peek() {
                Some(b',') => {
                    self.consume()?;
                    self.skip_whitespace()?;
                    if self.peek() == Some(b']') {
                        return Err(self.syntax_error());
                    }
                }
                Some(b']') => {
                    self.consume()?;
                    self.pop_frame(b'[')?;
                    return Ok(());
                }
                _ => return Err(self.syntax_error()),
            }
        }
    }

    fn increment_member(&self) -> Result<(), JsonError> {
        // Each row is scanned completely before counters are reset.
        self.check_record_byte_available()?;
        let members = self.workspace.keys.len();
        if members >= MAX_RECORD_MEMBERS {
            return Err(JsonError::Limit {
                name: "max_record_members",
                value: MAX_RECORD_MEMBERS,
            });
        }
        Ok(())
    }

    fn pop_frame(&mut self, expected: u8) -> Result<(), JsonError> {
        let frame = self
            .workspace
            .frames
            .pop()
            .ok_or(JsonError::CountOverflow)?;
        if frame.kind != expected {
            return Err(self.syntax_error());
        }
        Ok(())
    }

    fn hash_key(&self, key: &[u8]) -> u64 {
        self.hash_state.hash_one(key)
    }

    fn check_duplicate(
        &self,
        object: u32,
        hash: u64,
        key: &[u8],
        quote_offset: usize,
    ) -> Result<(), JsonError> {
        for entry in self.workspace.keys.iter().rev() {
            if entry.object == object
                && entry.hash == hash
                && entry.len == key.len()
                && &self.workspace.key_storage[entry.start..entry.start + entry.len] == key
            {
                return Err(JsonError::Document {
                    code: "duplicate_key",
                    offset: quote_offset,
                });
            }
        }
        Ok(())
    }

    fn append_key(
        key_storage: &mut Vec<u8>,
        keys: &mut Vec<KeyEntry>,
        object: u32,
        hash: u64,
        key: &[u8],
    ) -> Result<(), JsonError> {
        let start = key_storage.len();
        let end = start
            .checked_add(key.len())
            .ok_or(JsonError::CountOverflow)?;
        if end > MAX_RECORD_BYTES {
            return Err(JsonError::Limit {
                name: "max_record_bytes",
                value: MAX_RECORD_BYTES,
            });
        }
        key_storage.extend_from_slice(key);
        keys.push(KeyEntry {
            object,
            hash,
            start,
            len: key.len(),
        });
        Ok(())
    }

    fn parse_string(&mut self, key: bool) -> Result<ParsedString, JsonError> {
        let quote_offset = self.cursor;
        self.consume()?;
        let token_start = quote_offset;
        self.workspace.string_scratch.clear();
        let mut invalid_unicode = None;
        loop {
            let Some(byte) = self.peek() else {
                return Err(self.syntax_error());
            };
            if byte == b'"' {
                self.consume_string_byte(token_start)?;
                break;
            }
            if byte < 0x20 {
                self.consume_string_byte(token_start)?;
                return Err(self.syntax_error_at(self.cursor - 1));
            }
            if byte == b'\\' {
                self.consume_string_byte(token_start)?;
                let escape_offset = self.cursor - 1;
                let escaped = self.consume_escape_byte(token_start)?;
                match escaped {
                    b'"' => self.workspace.string_scratch.push(b'"'),
                    b'\\' => self.workspace.string_scratch.push(b'\\'),
                    b'/' => self.workspace.string_scratch.push(b'/'),
                    b'b' => self.workspace.string_scratch.push(0x08),
                    b'f' => self.workspace.string_scratch.push(0x0c),
                    b'n' => self.workspace.string_scratch.push(b'\n'),
                    b'r' => self.workspace.string_scratch.push(b'\r'),
                    b't' => self.workspace.string_scratch.push(b'\t'),
                    b'u' => {
                        let first = self.parse_hex_quad(token_start)?;
                        let scalar = if (0xd800..=0xdbff).contains(&first) {
                            if self.peek() == Some(b'\\')
                                && self.source.get(self.cursor + 1) == Some(&b'u')
                            {
                                self.consume_string_byte(token_start)?;
                                self.consume_string_byte(token_start)?;
                                let second = self.parse_hex_quad(token_start)?;
                                if (0xdc00..=0xdfff).contains(&second) {
                                    Some(
                                        0x10000
                                            + (((first as u32 - 0xd800) << 10)
                                                | (second as u32 - 0xdc00)),
                                    )
                                } else {
                                    invalid_unicode.get_or_insert(escape_offset);
                                    if (0xd800..=0xdfff).contains(&second) {
                                        invalid_unicode.get_or_insert(self.cursor - 6);
                                        None
                                    } else {
                                        Some(second as u32)
                                    }
                                }
                            } else {
                                invalid_unicode.get_or_insert(escape_offset);
                                None
                            }
                        } else if (0xdc00..=0xdfff).contains(&first) {
                            invalid_unicode.get_or_insert(escape_offset);
                            None
                        } else {
                            Some(first as u32)
                        };
                        if let Some(scalar) = scalar {
                            self.append_scalar(char::from_u32(scalar).expect("valid JSON scalar"));
                        }
                    }
                    _ => {
                        return Err(JsonError::Document {
                            code: "invalid_json",
                            offset: self.cursor - 1,
                        });
                    }
                }
                continue;
            }
            if byte.is_ascii() {
                self.consume_string_byte(token_start)?;
                self.workspace.string_scratch.push(byte);
            } else {
                let start = self.cursor;
                self.consume_string_utf8(token_start)?;
                self.workspace
                    .string_scratch
                    .extend_from_slice(&self.source[start..self.cursor]);
            }
        }
        if key && let Some(offset) = invalid_unicode {
            return Err(JsonError::Document {
                code: "invalid_key_unicode",
                offset,
            });
        }
        Ok(ParsedString {
            quote_offset,
            invalid_unicode,
        })
    }

    fn consume_escape_byte(&mut self, token_start: usize) -> Result<u8, JsonError> {
        if self.peek().is_some_and(|byte| !byte.is_ascii()) {
            let offset = self.cursor;
            self.consume_string_utf8(token_start)?;
            return Err(JsonError::Document {
                code: "invalid_json",
                offset,
            });
        }
        self.consume_string_byte(token_start)
    }

    fn consume_string_utf8(&mut self, token_start: usize) -> Result<(), JsonError> {
        let offset = self.cursor;
        let invalid = || JsonError::Document {
            code: "invalid_utf8",
            offset,
        };
        let first = self.consume_string_byte(token_start)?;
        let width = utf8_width(first).ok_or_else(invalid)?;
        for _ in 1..width {
            if self.peek().is_none() {
                return Err(invalid());
            }
            self.consume_string_byte(token_start)?;
            // An incomplete prefix can still become valid. Reject a bad
            // continuation before later bytes can affect limit precedence.
            if std::str::from_utf8(&self.source[offset..self.cursor])
                .is_err_and(|error| error.error_len().is_some())
            {
                return Err(invalid());
            }
        }
        Ok(())
    }

    fn parse_hex_quad(&mut self, token_start: usize) -> Result<u16, JsonError> {
        let mut value = 0u16;
        for _ in 0..4 {
            let byte = self.consume_escape_byte(token_start)?;
            let Some(digit) = (byte as char).to_digit(16) else {
                return Err(JsonError::Document {
                    code: "invalid_json",
                    offset: self.cursor - 1,
                });
            };
            value = (value << 4) | digit as u16;
        }
        Ok(value)
    }

    fn append_scalar(&mut self, scalar: char) {
        let mut bytes = [0; 4];
        self.workspace
            .string_scratch
            .extend_from_slice(scalar.encode_utf8(&mut bytes).as_bytes());
    }

    fn consume_string_byte(&mut self, token_start: usize) -> Result<u8, JsonError> {
        let byte = self.consume()?;
        if self.cursor - token_start > MAX_STRING_TOKEN_BYTES {
            return Err(JsonError::Limit {
                name: "max_string_token_bytes",
                value: MAX_STRING_TOKEN_BYTES,
            });
        }
        Ok(byte)
    }

    fn parse_number(&mut self) -> Result<(usize, usize, JsonNumberKind), JsonError> {
        let start = self.cursor;
        if self.peek() == Some(b'-') {
            self.consume_number_byte(start)?;
        }
        match self.peek() {
            Some(b'0') => {
                self.consume_number_byte(start)?;
                if self.peek().is_some_and(|byte| byte.is_ascii_digit()) {
                    return Err(self.syntax_error());
                }
            }
            Some(b'1'..=b'9') => {
                self.consume_number_byte(start)?;
                while self.peek().is_some_and(|byte| byte.is_ascii_digit()) {
                    self.consume_number_byte(start)?;
                }
            }
            _ => return Err(self.syntax_error()),
        }
        let mut kind = JsonNumberKind::Integer;
        if self.peek() == Some(b'.') {
            kind = JsonNumberKind::FractionOrExponent;
            self.consume_number_byte(start)?;
            if !self.peek().is_some_and(|byte| byte.is_ascii_digit()) {
                return Err(self.syntax_error());
            }
            while self.peek().is_some_and(|byte| byte.is_ascii_digit()) {
                self.consume_number_byte(start)?;
            }
        }
        if matches!(self.peek(), Some(b'e' | b'E')) {
            kind = JsonNumberKind::FractionOrExponent;
            self.consume_number_byte(start)?;
            if matches!(self.peek(), Some(b'+' | b'-')) {
                self.consume_number_byte(start)?;
            }
            if !self.peek().is_some_and(|byte| byte.is_ascii_digit()) {
                return Err(self.syntax_error());
            }
            while self.peek().is_some_and(|byte| byte.is_ascii_digit()) {
                self.consume_number_byte(start)?;
            }
        }
        Ok((start, self.cursor, kind))
    }

    fn consume_number_byte(&mut self, start: usize) -> Result<u8, JsonError> {
        let byte = self.consume()?;
        if self.cursor - start > MAX_NUMBER_TOKEN_BYTES {
            return Err(JsonError::Limit {
                name: "max_number_token_bytes",
                value: MAX_NUMBER_TOKEN_BYTES,
            });
        }
        Ok(byte)
    }

    fn parse_literal(&mut self, literal: &[u8]) -> Result<(), JsonError> {
        for &expected in literal {
            if self.peek() != Some(expected) {
                return Err(self.syntax_error());
            }
            self.consume()?;
        }
        Ok(())
    }

    fn check_depth_before_consume(&self, depth: usize) -> Result<(), JsonError> {
        self.check_record_byte_available()?;
        if depth > MAX_DEPTH {
            return Err(JsonError::Limit {
                name: "max_depth",
                value: MAX_DEPTH,
            });
        }
        Ok(())
    }

    fn check_record_byte_available(&self) -> Result<(), JsonError> {
        if self
            .record_start
            .is_some_and(|start| self.cursor - start >= MAX_RECORD_BYTES)
        {
            return Err(JsonError::Limit {
                name: "max_record_bytes",
                value: MAX_RECORD_BYTES,
            });
        }
        Ok(())
    }

    fn consume(&mut self) -> Result<u8, JsonError> {
        let Some(byte) = self.source.get(self.cursor).copied() else {
            return Err(self.syntax_error());
        };
        self.check_record_byte_available()?;
        self.cursor += 1;
        Ok(byte)
    }

    fn skip_whitespace(&mut self) -> Result<(), JsonError> {
        while matches!(self.peek(), Some(b' ' | b'\t' | b'\r' | b'\n')) {
            self.consume()?;
        }
        Ok(())
    }

    fn peek(&self) -> Option<u8> {
        self.source.get(self.cursor).copied()
    }

    fn syntax_error(&self) -> JsonError {
        self.syntax_error_at(self.cursor)
    }

    fn syntax_error_at(&self, offset: usize) -> JsonError {
        let invalid_utf8_here = self.source.get(offset).is_some_and(|&byte| {
            !byte.is_ascii()
                && utf8_width(byte).is_none_or(|width| {
                    self.source
                        .get(offset..offset + width)
                        .is_none_or(|encoded| std::str::from_utf8(encoded).is_err())
                })
        });
        let code = if invalid_utf8_here {
            "invalid_utf8"
        } else {
            "invalid_json"
        };
        JsonError::Document { code, offset }
    }
}

fn utf8_width(first: u8) -> Option<usize> {
    match first {
        0xc2..=0xdf => Some(2),
        0xe0..=0xef => Some(3),
        0xf0..=0xf4 => Some(4),
        _ => None,
    }
}

fn is_value_starter(byte: u8) -> bool {
    matches!(
        byte,
        b'{' | b'[' | b'"' | b'-' | b'0'..=b'9' | b't' | b'f' | b'n'
    )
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

fn box_scalar(py: Python<'_>, value: ScalarValue) -> PyResult<Py<PyAny>> {
    match value {
        ScalarValue::Unsigned(value) => value
            .into_pyobject(py)
            .map(Bound::into_any)
            .map(Bound::unbind)
            .map_err(Into::into),
        ScalarValue::Signed(value) => value
            .into_pyobject(py)
            .map(Bound::into_any)
            .map(Bound::unbind)
            .map_err(Into::into),
        ScalarValue::Float(value) => value
            .into_pyobject(py)
            .map(Bound::into_any)
            .map(Bound::unbind)
            .map_err(Into::into),
        ScalarValue::Boolean(value) => Ok(pyo3::types::PyBool::new(py, value)
            .to_owned()
            .into_any()
            .unbind()),
    }
}

pub(super) fn check_supported_schema(schema: &CompiledSchema) -> PyResult<()> {
    if schema.fields().iter().enumerate().any(|(index, field)| {
        schema.arrow_storage(index) != ArrowStorage::Flat
            || matches!(
                field.primitive,
                PrimitiveType::Binary | PrimitiveType::LargeBinary
            )
    }) {
        return Err(NativeSchemaError::new_err(
            "native JSON supports unencoded text, Boolean, and numeric scalar fields",
        ));
    }
    Ok(())
}

pub(super) fn estimate_workspace(
    schema: &CompiledSchema,
    max_errors: usize,
    output: bool,
) -> PyResult<JsonComponents> {
    check_supported_schema(schema)?;
    JsonWorkspace::components(schema, max_errors, output)
        .ok_or_else(|| NativeMemoryBudgetError::new_err("managed JSON workspace size overflow"))
}

pub(super) fn validate(
    schema: &CompiledSchema,
    field_keys: &[Py<PyString>],
    source: &Bound<'_, PyAny>,
    options: JsonOptions,
) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
    let py = source.py();
    check_supported_schema(schema)?;
    let bytes = source.cast_exact::<PyBytes>().map_err(|_| {
        NativeUnsupportedInputError::new_err("JSON validation requires exact immutable UTF-8 bytes")
    })?;
    let mut workspace = JsonWorkspace::try_new(
        schema,
        options.max_errors,
        options.output,
        options.memory_budget,
        py,
    )?;
    let mut scanner = JsonScanner::new(
        bytes.as_bytes(),
        schema,
        field_keys,
        &mut workspace,
        py,
        options,
    );
    scanner.scan().map_err(|error| match error {
        JsonError::Document { code, offset } => {
            let exception = NativeJsonDocumentError::new_err(format!("{code} at byte {offset}"));
            let value = exception.value(py);
            let _ = value.setattr("code", code);
            let _ = value.setattr("byte_offset", offset);
            exception
        }
        JsonError::Limit { name, value } => {
            let exception = NativeLimitExceededError::new_err(format!("{name} exceeded ({value})"));
            let object = exception.value(py);
            let _ = object.setattr("limit_name", name);
            let _ = object.setattr("limit", value);
            exception
        }
        JsonError::CountOverflow => {
            NativeCountOverflowError::new_err("JSON row or error count overflow")
        }
        JsonError::Python(error) => error,
    })?;
    let output_rows = scanner.output_rows.take().map(Bound::unbind);
    drop(scanner);
    Ok((workspace.report(py, schema)?, output_rows))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn number_starter_is_exactly_json_scalar_starters() {
        for byte in b"{[\"-0123456789tfn" {
            assert!(is_value_starter(*byte));
        }
        for byte in b"x,+.]}" {
            assert!(!is_value_starter(*byte));
        }
    }
}
