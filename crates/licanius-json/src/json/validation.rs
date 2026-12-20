//! Flat-record schema validation over scalar tokens from the byte reader.
use crate::row_engine as licanius_core;

use licanius_core::scalar_conversion::{parse_json_number, parse_text_value};
use licanius_core::{
    BoundedText, CompiledField, CompiledSchema, CoreError, ErrorCode, PatternScratch,
    PrimitiveType, ScalarValue, checked_count_add, prefix_has_room,
};

use super::is_numeric_or_bool;
use super::reader::{JsonReader, ReadError, ReaderWorkspace, RecordKind};
use super::schema::{OutputValue, unescaped_name};
use super::{JsonComponents, JsonError, JsonOptions};
use std::mem::size_of;

pub(super) enum FlatOutput<'a> {
    Value(usize, OutputValue<'a>),
    Row,
    Discard,
}

// On ARM64 the hot reader fields can straddle a page at some caller
// stack offsets. Keep the reader aligned and the scalar parser's
// temporaries separate from the scan loop's per-record state.
#[cfg_attr(target_arch = "aarch64", repr(align(128)))]
pub(super) struct JsonScanner<'a, F> {
    reader: JsonReader<'a>,
    key_byte: Option<usize>,
    tried_key_lookup: bool,
    schema: &'a CompiledSchema,
    workspace: &'a mut JsonWorkspace,
    coerce: bool,
    max_rows: Option<usize>,
    output: Option<&'a mut F>,
}

impl<'a, E, F: FnMut(FlatOutput<'_>) -> Result<(), E>> JsonScanner<'a, F> {
    pub(super) fn new(
        source: &'a [u8],
        schema: &'a CompiledSchema,
        workspace: &'a mut JsonWorkspace,
        options: JsonOptions,
        output: Option<&'a mut F>,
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
            workspace,
            coerce: options.coerce,
            max_rows: options.max_rows,
            output,
        }
    }

    pub(super) fn scan(&mut self) -> Result<(), JsonError<E>> {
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
                self.discard_output()?;
            } else if let Some(output) = &mut self.output {
                output(FlatOutput::Row).map_err(JsonError::Output)?;
            }
            if !self.reader.finish_record()? {
                return Ok(());
            }
        }
    }

    fn discard_output(&mut self) -> Result<(), JsonError<E>> {
        if let Some(output) = self.output.take() {
            output(FlatOutput::Discard).map_err(JsonError::Output)?;
        }
        Ok(())
    }

    fn parse_record_object(&mut self, row: u64) -> Result<(), JsonError<E>> {
        let narrow = self.schema.fields().len() <= PRESENCE_MASK_FIELDS;
        let mut seen = 0u64;
        let (keys, empty) = self.reader.begin_object(&mut self.workspace.reader, 1)?;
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
                let key =
                    std::str::from_utf8(&self.workspace.reader.string_scratch).map_err(|_| {
                        ReadError::Document {
                            code: "invalid_utf8",
                            offset,
                        }
                    })?;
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
                if !valid && self.workspace.field_codes[index] == Some(ErrorCode::ForbiddenName) {
                    self.reader.skip_value(&mut self.workspace.reader, 2)?;
                } else {
                    let code = self.parse_declared_value(index, 2)?;
                    self.workspace.field_codes[index] = code;
                    if code.is_some() {
                        valid = false;
                        self.discard_output()?;
                    }
                }
            } else {
                self.reader
                    .track_decoded_key(&mut self.workspace.reader, keys, offset)?;
                let key =
                    std::str::from_utf8(&self.workspace.reader.string_scratch).map_err(|_| {
                        ReadError::Document {
                            code: "invalid_utf8",
                            offset,
                        }
                    })?;
                if let Some(index) = self.schema.rejected_index(key) {
                    self.workspace.field_codes[index] = Some(ErrorCode::ForbiddenName);
                } else {
                    self.workspace.push_extra(BoundedText::<256>::new(key))?;
                }
                self.reader.require_colon()?;
                valid = false;
                self.discard_output()?;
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

    #[cfg_attr(target_arch = "aarch64", inline(never))]
    fn parse_declared_value(
        &mut self,
        index: usize,
        depth: usize,
    ) -> Result<Option<ErrorCode>, JsonError<E>> {
        let field = self
            .schema
            .field(index)
            .ok_or(JsonError::Core(CoreError::Execution(
                "invalid compiled JSON field index",
            )))?;
        let primitive = field.spec().primitive;
        let exact = self.schema.exact_rules(index);
        match self.reader.peek() {
            Some(b'n') => {
                self.reader.parse_literal(b"null")?;
                if field.spec().nullable {
                    if let Some(output) = &mut self.output {
                        output(FlatOutput::Value(index, OutputValue::Null))
                            .map_err(JsonError::Output)?;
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
                            .map_err(|_| self.reader.syntax_error())?;
                        (text, parsed.invalid_unicode.is_some())
                    }
                };
                if let Some(exact) = exact {
                    if !self.coerce
                        || !licanius_core::text_conversion::supports_rich(exact.layout())
                    {
                        return Ok(Some(ErrorCode::TypeMismatch));
                    }
                    let value = if invalid_unicode {
                        Err(ErrorCode::InvalidToken)
                    } else {
                        licanius_core::text_conversion::parse_host(text, exact)
                    };
                    return match value {
                        Err(code) => Ok(Some(code)),
                        Ok(value) => {
                            if let Some(output) = &mut self.output {
                                output(FlatOutput::Value(index, OutputValue::Rich(value)))
                                    .map_err(JsonError::Output)?;
                            }
                            Ok(None)
                        }
                    };
                }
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
                    let rules = field.scalar_rules();
                    let pattern = &mut self.workspace.pattern;
                    if let Some(rules) = rules {
                        let count = text.chars().count();
                        if let Some(code) =
                            rules.check_text_prefix(text.chars(), count, text.len() as u64)
                        {
                            return Ok(Some(code));
                        }
                        if let Some(code) = rules
                            .check_text_tail(text, pattern)
                            .map_err(JsonError::Core)?
                        {
                            return Ok(Some(code));
                        }
                    }
                    if let Some(output) = &mut self.output {
                        output(FlatOutput::Value(index, OutputValue::Text(text)))
                            .map_err(JsonError::Output)?;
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
                self.store_scalar(index, field, scalar)
            }
            Some(b't' | b'f') => {
                let value = self.reader.peek() == Some(b't');
                self.reader
                    .parse_literal(if value { b"true" } else { b"false" })?;
                if exact.is_some() || primitive != PrimitiveType::Bool {
                    return Ok(Some(ErrorCode::TypeMismatch));
                }
                self.store_scalar(index, field, ScalarValue::Boolean(value))
            }
            Some(b'-' | b'0'..=b'9') => {
                if exact.is_some() || !is_numeric_or_bool(primitive) {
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
                    return self.store_scalar(index, field, ScalarValue::Unsigned(value));
                }
                // As in the nested scanner, consume only a signed integer
                // with a proven token boundary. The reader leaves longer
                // numbers, exponents and ambiguous delimiters untouched.
                if matches!(
                    primitive,
                    PrimitiveType::Int8
                        | PrimitiveType::Int16
                        | PrimitiveType::Int32
                        | PrimitiveType::Int64
                ) && let Some(value) = self.reader.try_single_digit_integer()
                {
                    return self.store_scalar(index, field, ScalarValue::Signed(value));
                }
                let (token, kind) = self.reader.read_number()?;
                let scalar = match parse_json_number(token, kind, primitive, self.coerce) {
                    Ok(scalar) => scalar,
                    Err(code) => return Ok(Some(code)),
                };
                self.store_scalar(index, field, scalar)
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
        field: CompiledField<'_>,
        scalar: ScalarValue,
    ) -> Result<Option<ErrorCode>, JsonError<E>> {
        if let Some(code) = field.check_scalar(scalar) {
            return Ok(Some(code));
        }
        if let Some(output) = &mut self.output {
            output(FlatOutput::Value(index, OutputValue::Scalar(scalar)))
                .map_err(JsonError::Output)?;
        }
        Ok(None)
    }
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

pub(super) struct PendingExtra {
    name: BoundedText<256>,
}

pub(super) struct JsonIssue {
    pub(super) row: u64,
    pub(super) field_index: Option<u32>,
    pub(super) extra_name: Option<u32>,
    pub(super) code: ErrorCode,
}

const PREDICTED_POSITIONS: usize = 8;
const PRESENCE_MASK_FIELDS: usize = u64::BITS as usize;
const KEY_LOOKUP_SLOTS: usize = 128;
const NO_KEY: u8 = u8::MAX;

pub(super) struct JsonWorkspace {
    key_lookup: [u8; KEY_LOOKUP_SLOTS],
    key_predictions: [[Option<u32>; 2]; PREDICTED_POSITIONS],
    pub(super) samples: Vec<JsonIssue>,
    pub(super) pending_extras: Vec<PendingExtra>,
    pub(super) extra_names: Vec<BoundedText<256>>,
    pub(super) field_codes: Vec<Option<ErrorCode>>,
    pub(super) seen_fields: Vec<bool>,
    pub(super) reader: ReaderWorkspace,
    pub(super) pattern: PatternScratch,
    pending_extra_count: u64,
    pub(super) rows_examined: u64,
    pub(super) error_count: u64,
    max_errors: usize,
    pub(super) output_bytes: usize,
    pub(super) exact_bytes: usize,
}

impl JsonWorkspace {
    pub(super) fn components(
        schema: &CompiledSchema,
        max_errors: usize,
        output_bytes: usize,
    ) -> Option<JsonComponents> {
        let fields = schema.fields().len();
        let seen_capacity = if fields <= PRESENCE_MASK_FIELDS {
            0
        } else {
            fields
        };
        let (json_string, json_keys, json_state) = ReaderWorkspace::planned_bytes()?;
        Some(JsonComponents {
            max_errors,
            field_capacity: fields,
            seen_capacity,
            output_capacity: if output_bytes != 0 { fields } else { 0 },
            sample_capacity: max_errors,
            extra_capacity: max_errors,
            report: size_of::<Self>(),
            sample: max_errors.checked_mul(size_of::<JsonIssue>())?,
            extra_samples: max_errors
                .checked_mul(size_of::<PendingExtra>())?
                .checked_add(max_errors.checked_mul(size_of::<BoundedText<256>>())?)?,
            field_view: fields
                .checked_mul(size_of::<Option<ErrorCode>>())?
                .checked_add(seen_capacity.checked_mul(size_of::<bool>())?)?,
            conversion: output_bytes,
            json_string,
            json_keys,
            json_state: json_state.checked_add(licanius_core::exact::arithmetic_bytes(schema))?,
            nested_path_bytes: 0,
            member_span_bytes: 0,
            predicate_bytes: 0,
            text_scratch: PatternScratch::required_bytes(schema.max_pattern_states())?,
        })
    }

    pub(super) fn try_new(
        schema: &CompiledSchema,
        plan: JsonComponents,
        memory_budget: usize,
        output_bytes: usize,
    ) -> Result<Self, CoreError> {
        let required = plan.total().ok_or(CoreError::WorkspaceOverflow)?;
        let budget_failure = |required_bytes| CoreError::MemoryBudget {
            required_bytes,
            budget_bytes: memory_budget,
        };

        let mut workspace = Self {
            key_lookup: [NO_KEY; KEY_LOOKUP_SLOTS],
            key_predictions: [[None; 2]; PREDICTED_POSITIONS],
            samples: Vec::new(),
            pending_extras: Vec::new(),
            extra_names: Vec::new(),
            field_codes: Vec::new(),
            seen_fields: Vec::new(),
            reader: ReaderWorkspace::try_new().map_err(|_| budget_failure(required))?,
            pattern: PatternScratch::try_new(schema.max_pattern_states())?,
            pending_extra_count: 0,
            rows_examined: 0,
            error_count: 0,
            max_errors: plan.max_errors,
            output_bytes,
            exact_bytes: licanius_core::exact::arithmetic_bytes(schema),
        };
        workspace
            .samples
            .try_reserve_exact(plan.sample_capacity)
            .map_err(|_| budget_failure(required))?;
        workspace
            .pending_extras
            .try_reserve_exact(plan.extra_capacity)
            .map_err(|_| budget_failure(required))?;
        workspace
            .extra_names
            .try_reserve_exact(plan.extra_capacity)
            .map_err(|_| budget_failure(required))?;
        workspace
            .field_codes
            .try_reserve_exact(plan.field_capacity)
            .map_err(|_| budget_failure(required))?;
        workspace.field_codes.resize(plan.field_capacity, None);
        workspace
            .seen_fields
            .try_reserve_exact(plan.seen_capacity)
            .map_err(|_| budget_failure(required))?;
        workspace.seen_fields.resize(plan.seen_capacity, false);
        let actual = workspace
            .checked_managed_bytes()
            .ok_or(CoreError::WorkspaceOverflow)?;
        if actual > memory_budget {
            return Err(budget_failure(actual));
        }
        Ok(workspace)
    }

    pub(super) fn checked_managed_bytes(&self) -> Option<usize> {
        [
            size_of::<Self>(),
            self.samples
                .capacity()
                .checked_mul(size_of::<JsonIssue>())?,
            self.pending_extras
                .capacity()
                .checked_mul(size_of::<PendingExtra>())?,
            self.extra_names
                .capacity()
                .checked_mul(size_of::<BoundedText<256>>())?,
            self.field_codes
                .capacity()
                .checked_mul(size_of::<Option<ErrorCode>>())?,
            self.seen_fields.capacity().checked_mul(size_of::<bool>())?,
            self.output_bytes,
            self.reader.managed_bytes(),
            self.exact_bytes,
            self.pattern.bytes(),
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
    }

    fn begin_row(&mut self) {
        self.pending_extras.clear();
        self.pending_extra_count = 0;
        self.seen_fields.fill(false);
    }

    fn record(&mut self, row: u64, field_index: Option<u32>, code: ErrorCode) -> Result<(), ()> {
        self.error_count = checked_count_add(self.error_count, 1).ok_or(())?;
        if prefix_has_room(self.samples.len(), self.max_errors) {
            self.samples.push(JsonIssue {
                row,
                field_index,
                extra_name: None,
                code,
            });
        }
        Ok(())
    }

    fn finish_object_row(&mut self, row: u64, presence: Option<u64>) -> Result<(), ()> {
        for index in 0..self.field_codes.len() {
            let seen = match presence {
                Some(mask) => mask & (1 << index) != 0,
                None => self.seen_fields[index],
            };
            // A rejected spelling does not set the alias duplicate-key bit.
            // Take its code here so a later missing field cannot inherit it.
            // Valid complete rows only ever leave None in these slots.
            let finding = self.field_codes[index].take();
            let code = if seen || finding == Some(ErrorCode::ForbiddenName) {
                finding
            } else {
                Some(ErrorCode::MissingField)
            };
            if let Some(code) = code {
                self.record(row, Some(index as u32), code)?;
            }
        }
        self.error_count =
            checked_count_add(self.error_count, self.pending_extra_count).ok_or(())?;
        for pending in self.pending_extras.drain(..) {
            if !prefix_has_room(self.samples.len(), self.max_errors) {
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
        Ok(())
    }

    fn record_invalid_row(&mut self, row: u64) -> Result<(), ()> {
        self.record(row, None, ErrorCode::InvalidRow)
    }

    fn push_extra<E>(&mut self, name: BoundedText<256>) -> Result<(), JsonError<E>> {
        self.pending_extra_count =
            checked_count_add(self.pending_extra_count, 1).ok_or(JsonError::CountOverflow)?;
        if prefix_has_room(self.pending_extras.len(), self.max_errors) {
            self.pending_extras.push(PendingExtra { name });
        }
        Ok(())
    }
}
