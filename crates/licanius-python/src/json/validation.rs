//! Flat-record schema validation over scalar tokens from the byte reader.

use licanius_core::{
    BoundedText, CompiledSchema, ErrorCode, PrimitiveType, ScalarValue, checked_count_add,
};
use pyo3::prelude::*;
use pyo3::types::{PyList, PyString};

use crate::errors::map_core_error;
use crate::scalar_conversion::{parse_json_number, parse_text_value};

use super::output::{JsonOutputBuilder, OutputValue};
use super::reader::{JsonReader, ReadError, RecordKind};
use super::{
    JsonError, JsonOptions, JsonWorkspace, KEY_LOOKUP_SLOTS, NO_KEY, PRESENCE_MASK_FIELDS,
};

pub(super) struct JsonScanner<'a, 'py> {
    reader: JsonReader<'a>,
    key_byte: Option<usize>,
    tried_key_lookup: bool,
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
        for (index, (predictions, field)) in workspace
            .key_predictions
            .iter_mut()
            .zip(schema.fields())
            .enumerate()
        {
            if unescaped_name(&field.name) {
                predictions[0] = Some(index as u32);
            }
        }
        Self {
            reader: JsonReader::new(source),
            key_byte: None,
            tried_key_lookup: false,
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
        if !self.reader.begin_document()? {
            return Ok(());
        }

        let mut row = 0usize;
        loop {
            let kind = self
                .reader
                .begin_record(&mut self.workspace.reader, row, self.max_rows)?;
            let row_number = u64::try_from(row).map_err(|_| JsonError::CountOverflow)?;
            self.workspace.begin_row();
            if matches!(kind, RecordKind::Object) {
                self.parse_record_object(row_number)?;
            } else {
                self.reader.skip_value(&mut self.workspace.reader, 1)?;
                self.workspace
                    .record_invalid_row(row_number)
                    .map_err(|_| JsonError::CountOverflow)?;
            }
            self.workspace.rows_examined = checked_count_add(self.workspace.rows_examined, 1)
                .ok_or(JsonError::CountOverflow)?;
            row = row.checked_add(1).ok_or(JsonError::CountOverflow)?;

            if self.workspace.error_count != 0 {
                self.discard_output();
            } else if let Some(output) = &self.output {
                output
                    .append_row(self.field_keys, &mut self.workspace.output_values)
                    .map_err(JsonError::Python)?;
            }
            if !self.reader.finish_record()? {
                return Ok(());
            }
        }
    }

    pub(super) fn take_output_rows(&mut self) -> Option<Py<PyList>> {
        self.output.take().map(JsonOutputBuilder::into_rows)
    }

    fn discard_output(&mut self) {
        if self.output.take().is_some() {
            self.workspace.output_values.fill_with(|| None);
            self.workspace.output_text_cache = Default::default();
        }
    }

    fn parse_record_object(&mut self, row: u64) -> Result<(), JsonError> {
        let narrow = self.schema.fields().len() <= PRESENCE_MASK_FIELDS;
        let mut seen = 0u64;
        let (object, empty) = self.reader.begin_object(&mut self.workspace.reader, 1)?;
        if empty {
            return self
                .workspace
                .finish_object_row(row, narrow.then_some(0))
                .map_err(|_| JsonError::CountOverflow);
        }
        let mut position = 0;
        let mut valid = true;
        loop {
            let matched = self.match_predicted_key(position)?;
            let (field_index, offset) = if let Some((index, offset)) = matched {
                (Some(index), offset)
            } else {
                let offset = self.reader.decode_object_key(&mut self.workspace.reader)?;
                let key = std::str::from_utf8(&self.workspace.reader.string_scratch)
                    .expect("decoded JSON keys contain UTF-8");
                (self.schema.field_index(key), offset)
            };
            if let Some(index) = field_index {
                let duplicate = if narrow {
                    let bit = 1u64 << index;
                    let present = seen & bit != 0;
                    seen |= bit;
                    present
                } else {
                    std::mem::replace(&mut self.workspace.seen_fields[index], true)
                };
                if duplicate {
                    return Err(ReadError::Document {
                        code: "duplicate_key",
                        offset,
                    }
                    .into());
                }
                if matched.is_none() && self.key_byte.is_none() {
                    self.remember_key(position, index);
                }
                self.reader.require_colon()?;
                let code = self.parse_declared_value(index, 2)?;
                self.workspace.field_codes[index] = code;
                if code.is_some() {
                    valid = false;
                    self.discard_output();
                }
            } else {
                self.reader
                    .track_decoded_key(&mut self.workspace.reader, object, offset)?;
                let key = std::str::from_utf8(&self.workspace.reader.string_scratch)
                    .expect("decoded JSON keys contain UTF-8");
                let name = BoundedText::<256>::new(key);
                self.reader.require_colon()?;
                self.workspace.push_extra(name)?;
                valid = false;
                self.discard_output();
                self.reader.skip_value(&mut self.workspace.reader, 2)?;
            }
            position += 1;
            if self
                .reader
                .finish_object_member(&mut self.workspace.reader)?
            {
                if valid && position == self.schema.fields().len() {
                    return Ok(());
                }
                return self
                    .workspace
                    .finish_object_row(row, narrow.then_some(seen))
                    .map_err(|_| JsonError::CountOverflow);
            }
        }
    }

    fn remember_key(&mut self, position: usize, index: usize) {
        let Some(predictions) = self.workspace.key_predictions.get_mut(position) else {
            return;
        };
        let candidate = Some(index as u32);
        if predictions.contains(&candidate) || !unescaped_name(&self.schema.fields()[index].name) {
            return;
        }
        // Two permutations fit in the positional predictor. A third distinct
        // field at one position is evidence that order-independent lookup may help.
        let try_lookup = predictions[1].is_some() && !self.tried_key_lookup;
        *predictions = [candidate, predictions[0]];
        if try_lookup {
            self.tried_key_lookup = true;
            self.key_byte = prepare_key_lookup(self.schema, &mut self.workspace.key_lookup);
        }
    }

    /// The first few positions remember up to two field indices across rows.
    /// Every hit still compares the complete quoted name.
    fn match_predicted_key(
        &mut self,
        position: usize,
    ) -> Result<Option<(usize, usize)>, ReadError> {
        if let Some(key_byte) = self.key_byte {
            if let Some(byte) = self.reader.key_hint(key_byte) {
                let index = usize::from(self.workspace.key_lookup[key_slot(byte)]);
                if let Some(field) = self.schema.fields().get(index) {
                    return Ok(self
                        .reader
                        .match_key(&field.name)?
                        .map(|offset| (index, offset)));
                }
            }
            return Ok(None);
        }
        if let Some(predictions) = self.workspace.key_predictions.get(position) {
            for index in predictions.iter().flatten().map(|&index| index as usize) {
                if let Some(offset) = self.reader.match_key(&self.schema.fields()[index].name)? {
                    return Ok(Some((index, offset)));
                }
            }
        }
        Ok(None)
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
                    if let Some(output) = &self.output {
                        output
                            .stage(
                                &mut self.workspace.output_values[index],
                                &mut self.workspace.output_text_cache,
                                OutputValue::Null,
                            )
                            .map_err(JsonError::Python)?;
                    }
                    Ok(None)
                } else {
                    Ok(Some(ErrorCode::NullNotAllowed))
                }
            }
            Some(b'"') => {
                let (text, invalid_unicode) = match self.reader.try_borrow_string() {
                    Some(text) => (text, false),
                    None => {
                        let parsed = self
                            .reader
                            .parse_string(&mut self.workspace.reader, false)?;
                        let text = std::str::from_utf8(&self.workspace.reader.string_scratch)
                            .expect("decoded JSON string contains UTF-8");
                        (text, parsed.invalid_unicode.is_some())
                    }
                };
                if invalid_unicode {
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
                    if let Some(output) = &self.output {
                        output
                            .stage(
                                &mut self.workspace.output_values[index],
                                &mut self.workspace.output_text_cache,
                                OutputValue::Text(text),
                            )
                            .map_err(JsonError::Python)?;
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
                if matches!(
                    primitive,
                    PrimitiveType::UInt8
                        | PrimitiveType::UInt16
                        | PrimitiveType::UInt32
                        | PrimitiveType::UInt64
                ) && let Some(value) = self.reader.try_unsigned_integer()
                {
                    return self.store_scalar(index, ScalarValue::Unsigned(value));
                }
                let (token, kind) = self.reader.read_number()?;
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
            _ => Err(self.reader.syntax_error().into()),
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
        if let Some(output) = &self.output {
            output
                .stage(
                    &mut self.workspace.output_values[index],
                    &mut self.workspace.output_text_cache,
                    OutputValue::Scalar(scalar),
                )
                .map_err(JsonError::Python)?;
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

fn unescaped_name(name: &str) -> bool {
    !name
        .bytes()
        .any(|byte| byte < 0x20 || matches!(byte, b'"' | b'\\'))
}

fn key_slot(byte: u8) -> usize {
    usize::from(byte) & (KEY_LOOKUP_SLOTS - 1)
}

fn prepare_key_lookup(
    schema: &CompiledSchema,
    lookup: &mut [u8; KEY_LOOKUP_SLOTS],
) -> Option<usize> {
    let fields = schema.fields();
    if fields.len() > KEY_LOOKUP_SLOTS || !fields.iter().all(|field| unescaped_name(&field.name)) {
        return None;
    }
    // Probe only a bounded prefix. A collision disables this byte position.
    (0..8).find(|&position| {
        lookup.fill(NO_KEY);
        for (index, field) in fields.iter().enumerate() {
            let Some(&byte) = field.name.as_bytes().get(position) else {
                return false;
            };
            let slot = &mut lookup[key_slot(byte)];
            if *slot != NO_KEY {
                return false;
            }
            *slot = index as u8;
        }
        true
    })
}
