//! Flat-record schema validation over scalar tokens from the byte reader.

use licanius_core::{BoundedText, CompiledSchema, ErrorCode, PrimitiveType, ScalarValue};
use pyo3::prelude::*;
use pyo3::types::{PyList, PyString};

use crate::errors::map_core_error;
use crate::scalar_conversion::{parse_json_number, parse_text_value};

use super::output::{JsonOutputBuilder, box_scalar};
use super::reader::{JsonReader, is_value_starter};
use super::{JsonError, JsonOptions, JsonWorkspace};

pub(super) struct JsonScanner<'a, 'py> {
    reader: JsonReader<'a>,
    schema: &'a CompiledSchema,
    field_keys: &'a [Py<PyString>],
    workspace: &'a mut JsonWorkspace,
    py: Python<'py>,
    coerce: bool,
    max_rows: Option<usize>,
    output: Option<JsonOutputBuilder<'py>>,
    memory_budget: usize,
}

impl<'a, 'py> JsonScanner<'a, 'py> {
    pub(super) fn new(
        source: &'a [u8],
        schema: &'a CompiledSchema,
        field_keys: &'a [Py<PyString>],
        workspace: &'a mut JsonWorkspace,
        py: Python<'py>,
        options: JsonOptions,
    ) -> Self {
        Self {
            reader: JsonReader::new(source),
            schema,
            field_keys,
            workspace,
            py,
            coerce: options.coerce,
            max_rows: options.max_rows,
            output: options.output.then(|| JsonOutputBuilder::new(py)),
            memory_budget: options.memory_budget,
        }
    }

    pub(super) fn scan(&mut self) -> Result<(), JsonError> {
        self.reader.skip_whitespace()?;
        if self.reader.peek() != Some(b'[') {
            return Err(JsonError::Document {
                code: "invalid_framing",
                offset: self.reader.cursor,
            });
        }
        self.reader.consume()?;
        self.reader.skip_whitespace()?;
        if self.reader.peek() == Some(b']') {
            self.reader.consume()?;
            self.finish_document()?;
            return Ok(());
        }

        let mut row = 0usize;
        loop {
            self.reader.skip_whitespace()?;
            if let Some(limit) = self.max_rows
                && row >= limit
            {
                match self.reader.peek() {
                    Some(b']') => return Err(self.reader.syntax_error()),
                    Some(byte) if is_value_starter(byte) => {
                        return Err(JsonError::Limit {
                            name: "max_rows",
                            value: limit,
                        });
                    }
                    _ => return Err(self.reader.syntax_error()),
                }
            }
            if self.reader.peek().is_none() {
                return Err(self.reader.syntax_error());
            }

            let row_number = u64::try_from(row).map_err(|_| JsonError::CountOverflow)?;
            self.reader.begin_row();
            self.workspace.begin_row();
            if self.reader.peek() == Some(b'{') {
                self.parse_record_object()?;
                self.workspace
                    .finish_object_row(row_number)
                    .map_err(|_| JsonError::CountOverflow)?;
            } else {
                self.reader.skip_value(&mut self.workspace.reader, 1)?;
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
                if let Some(output) = &mut self.output {
                    output.discard();
                }
            } else if self
                .output
                .as_ref()
                .is_some_and(JsonOutputBuilder::is_active)
            {
                self.append_output_row()?;
            }
            self.reader.end_row();
            self.reader.skip_whitespace()?;
            match self.reader.peek() {
                Some(b',') => {
                    self.reader.consume()?;
                    self.reader.skip_whitespace()?;
                    if self.reader.peek() == Some(b']') {
                        return Err(self.reader.syntax_error());
                    }
                }
                Some(b']') => {
                    self.reader.consume()?;
                    self.finish_document()?;
                    return Ok(());
                }
                _ => return Err(self.reader.syntax_error()),
            }
        }
    }

    pub(super) fn take_output_rows(&mut self) -> Option<Py<PyList>> {
        self.output.take().and_then(JsonOutputBuilder::into_rows)
    }

    fn append_output_row(&self) -> Result<(), JsonError> {
        self.output
            .as_ref()
            .expect("output builder was requested")
            .append_row(self.py, self.field_keys, &self.workspace.output_values)
            .map_err(JsonError::Python)
    }

    fn finish_document(&mut self) -> Result<(), JsonError> {
        self.reader.skip_whitespace()?;
        if self.reader.cursor != self.reader.source.len() {
            return Err(JsonError::Document {
                code: "trailing_input",
                offset: self.reader.cursor,
            });
        }
        Ok(())
    }

    fn parse_record_object(&mut self) -> Result<(), JsonError> {
        let (object, empty) = self.reader.begin_object(&mut self.workspace.reader, 1)?;
        if empty {
            return Ok(());
        }
        loop {
            self.reader
                .read_object_key(&mut self.workspace.reader, object)?;
            let key_text = std::str::from_utf8(&self.workspace.reader.string_scratch)
                .expect("decoded JSON keys contain UTF-8");
            let field_index = self.schema.field_index(key_text);
            let extra_name = (field_index.is_none()).then(|| BoundedText::<256>::new(key_text));
            self.reader.require_colon()?;
            if let Some(index) = field_index {
                self.workspace.seen_fields[index] = true;
                self.workspace.field_codes[index] = self.parse_declared_value(index, 2)?;
            } else {
                self.workspace
                    .push_extra(extra_name.expect("extra key has a name"))?;
                self.reader.skip_value(&mut self.workspace.reader, 2)?;
            }
            if self
                .reader
                .finish_object_member(&mut self.workspace.reader)?
            {
                return Ok(());
            }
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
        match self.reader.peek() {
            Some(b'n') => {
                self.reader.parse_literal(b"null")?;
                if field.spec().nullable {
                    if self
                        .output
                        .as_ref()
                        .is_some_and(JsonOutputBuilder::is_active)
                    {
                        self.workspace.output_values[index] = Some(self.py.None());
                    }
                    Ok(None)
                } else {
                    Ok(Some(ErrorCode::NullNotAllowed))
                }
            }
            Some(b'"') => {
                let parsed = self
                    .reader
                    .parse_string(&mut self.workspace.reader, false)?;
                let text = std::str::from_utf8(&self.workspace.reader.string_scratch)
                    .expect("decoded JSON string contains UTF-8");
                if parsed.invalid_unicode.is_some() {
                    let code = if primitive.is_text() {
                        ErrorCode::InvalidUnicode
                    } else if self.coerce && is_numeric_or_bool(primitive) {
                        ErrorCode::InvalidToken
                    } else {
                        ErrorCode::TypeMismatch
                    };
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
                    if self
                        .output
                        .as_ref()
                        .is_some_and(JsonOutputBuilder::is_active)
                    {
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
                let value = self.reader.peek() == Some(b't');
                self.reader
                    .parse_literal(if value { b"true" } else { b"false" })?;
                if primitive != PrimitiveType::Bool {
                    return Ok(Some(ErrorCode::TypeMismatch));
                }
                self.store_scalar(index, ScalarValue::Boolean(value))
            }
            Some(b'-' | b'0'..=b'9') => {
                if !is_numeric_or_bool(primitive) {
                    self.reader.parse_number()?;
                    return Ok(Some(ErrorCode::TypeMismatch));
                }
                let (start, end, kind) = self.reader.parse_number()?;
                let token = std::str::from_utf8(&self.reader.source[start..end])
                    .expect("JSON numbers contain only ASCII");
                let scalar = match parse_json_number(token, kind, primitive, self.coerce) {
                    Ok(scalar) => scalar,
                    Err(code) => return Ok(Some(code)),
                };
                self.store_scalar(index, scalar)
            }
            Some(b'{' | b'[') => {
                self.reader.skip_value(&mut self.workspace.reader, depth)?;
                Ok(Some(ErrorCode::TypeMismatch))
            }
            _ => Err(self.reader.syntax_error()),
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
        if self
            .output
            .as_ref()
            .is_some_and(JsonOutputBuilder::is_active)
        {
            self.workspace.output_values[index] =
                Some(box_scalar(self.py, scalar).map_err(JsonError::Python)?);
        }
        Ok(None)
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
