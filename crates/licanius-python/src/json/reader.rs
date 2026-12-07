//! JSON byte framing, token decoding, and per-record duplicate-key tracking.
//!
//! This module has no schema, Python, or report dependencies. The validation
//! driver consumes scalar tokens and asks this reader to validate ignored
//! subtrees using the same grammar and limits.

use std::collections::{TryReserveError, hash_map::RandomState};
use std::hash::BuildHasher;
use std::mem::size_of;

use crate::scalar_conversion::JsonNumberKind;

const MAX_RECORD_BYTES: usize = 1_048_576;
const MAX_STRING_TOKEN_BYTES: usize = 262_144;
const MAX_NUMBER_TOKEN_BYTES: usize = 1_024;
const MAX_DEPTH: usize = 32;
const MAX_RECORD_MEMBERS: usize = 4_096;
const FRAME_CAPACITY: usize = MAX_DEPTH + 1;

#[derive(Debug)]
pub(super) enum ReadError {
    Document { code: &'static str, offset: usize },
    Limit { name: &'static str, value: usize },
    CountOverflow,
    Interrupted,
}

pub(super) enum RecordKind {
    Object,
    Other,
}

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

pub(super) struct ParsedString {
    pub(super) quote_offset: usize,
    pub(super) invalid_unicode: Option<usize>,
}

pub(super) struct ReaderWorkspace {
    pub(super) string_scratch: Vec<u8>,
    key_storage: Vec<u8>,
    keys: Vec<KeyEntry>,
    frames: Vec<ContainerFrame>,
}

impl ReaderWorkspace {
    pub(super) fn try_new() -> Result<Self, TryReserveError> {
        let mut workspace = Self {
            string_scratch: Vec::new(),
            key_storage: Vec::new(),
            keys: Vec::new(),
            frames: Vec::new(),
        };
        workspace
            .string_scratch
            .try_reserve_exact(MAX_STRING_TOKEN_BYTES)?;
        workspace.key_storage.try_reserve_exact(MAX_RECORD_BYTES)?;
        workspace.keys.try_reserve_exact(MAX_RECORD_MEMBERS)?;
        workspace.frames.try_reserve_exact(FRAME_CAPACITY)?;
        Ok(workspace)
    }

    pub(super) fn planned_bytes() -> Option<(usize, usize, usize)> {
        Some((
            MAX_STRING_TOKEN_BYTES,
            MAX_RECORD_BYTES.checked_add(MAX_RECORD_MEMBERS.checked_mul(size_of::<KeyEntry>())?)?,
            FRAME_CAPACITY.checked_mul(size_of::<ContainerFrame>())?,
        ))
    }

    pub(super) fn begin_row(&mut self) {
        self.keys.clear();
        self.key_storage.clear();
        self.frames.clear();
        self.string_scratch.clear();
    }

    fn reset_key_state_for_replay(&mut self) {
        self.keys.clear();
        self.key_storage.clear();
        self.string_scratch.clear();
    }

    pub(super) fn managed_bytes(&self) -> usize {
        self.string_scratch.capacity()
            + self.key_storage.capacity()
            + self.keys.capacity() * size_of::<KeyEntry>()
            + self.frames.capacity() * size_of::<ContainerFrame>()
    }

    pub(super) fn key_bytes(&self) -> usize {
        self.key_storage.capacity() + self.keys.capacity() * size_of::<KeyEntry>()
    }

    pub(super) fn frame_bytes(&self) -> usize {
        self.frames.capacity() * size_of::<ContainerFrame>()
    }
}

pub(super) struct JsonReader<'a, F = fn() -> bool> {
    source: &'a [u8],
    cursor: usize,
    record_start: Option<usize>,
    hash_state: RandomState,
    next_object: u32,
    members: usize,
    check_signals: F,
    events: usize,
}

impl<'a> JsonReader<'a> {
    pub(super) fn new(source: &'a [u8]) -> Self {
        Self::with_checkpoint(source, || true)
    }
}

impl<'a, F: FnMut() -> bool> JsonReader<'a, F> {
    pub(super) fn with_checkpoint(source: &'a [u8], check_signals: F) -> Self {
        Self {
            source,
            cursor: 0,
            record_start: None,
            hash_state: RandomState::new(),
            next_object: 0,
            members: 0,
            check_signals,
            events: 0,
        }
    }

    pub(super) fn checkpoint(&mut self) -> Result<(), ReadError> {
        self.events += 1;
        if self.events == 4096 {
            self.events = 0;
            if !(self.check_signals)() {
                return Err(ReadError::Interrupted);
            }
        }
        Ok(())
    }

    /// Open the root array. Returns false for a complete empty document.
    pub(super) fn begin_document(&mut self) -> Result<bool, ReadError> {
        self.skip_whitespace()?;
        if self.peek() != Some(b'[') {
            return Err(ReadError::Document {
                code: "invalid_framing",
                offset: self.cursor,
            });
        }
        self.consume()?;
        self.skip_whitespace()?;
        if self.peek() == Some(b']') {
            self.close_document()
        } else {
            Ok(true)
        }
    }

    pub(super) fn begin_record(
        &mut self,
        workspace: &mut ReaderWorkspace,
        row: usize,
        max_rows: Option<usize>,
    ) -> Result<RecordKind, ReadError> {
        let Some(byte) = self.peek() else {
            return Err(self.syntax_error());
        };
        if let Some(limit) = max_rows
            && row >= limit
        {
            if is_value_starter(byte) {
                return Err(ReadError::Limit {
                    name: "max_rows",
                    value: limit,
                });
            }
            return Err(self.syntax_error());
        }
        self.record_start = Some(self.cursor);
        self.next_object = 0;
        self.members = 0;
        workspace.begin_row();
        if byte == b'{' {
            Ok(RecordKind::Object)
        } else {
            Ok(RecordKind::Other)
        }
    }

    /// Finish one record. Returns false after the root array closes.
    pub(super) fn finish_record(&mut self) -> Result<bool, ReadError> {
        self.record_start = None;
        self.skip_whitespace()?;
        match self.peek() {
            Some(b',') => {
                self.consume()?;
                self.skip_whitespace()?;
                if self.peek() == Some(b']') {
                    return Err(self.syntax_error());
                }
                Ok(true)
            }
            Some(b']') => self.close_document(),
            _ => Err(self.syntax_error()),
        }
    }

    fn close_document(&mut self) -> Result<bool, ReadError> {
        self.consume()?;
        self.skip_whitespace()?;
        if self.cursor != self.source.len() {
            return Err(ReadError::Document {
                code: "trailing_input",
                offset: self.cursor,
            });
        }
        Ok(false)
    }

    pub(super) fn peek(&self) -> Option<u8> {
        self.source.get(self.cursor).copied()
    }

    pub(super) fn cursor(&self) -> usize {
        self.cursor
    }

    pub(super) fn seek(&mut self, cursor: usize) {
        self.cursor = cursor;
    }

    /// Rewind a validated value for schema-order semantic traversal. Parent
    /// array frames stay live while object key state is reset for the replay.
    pub(super) fn reset_for_replay(&mut self, workspace: &mut ReaderWorkspace) {
        self.next_object = 0;
        self.members = 0;
        workspace.reset_key_state_for_replay();
    }

    fn skip_whitespace(&mut self) -> Result<(), ReadError> {
        while matches!(self.peek(), Some(b' ' | b'\t' | b'\r' | b'\n')) {
            self.consume()?;
            if self.cursor.is_multiple_of(65_536) && !(self.check_signals)() {
                return Err(ReadError::Interrupted);
            }
        }
        Ok(())
    }

    fn consume(&mut self) -> Result<u8, ReadError> {
        let Some(byte) = self.source.get(self.cursor).copied() else {
            return Err(self.syntax_error());
        };
        self.check_record_byte_available()?;
        self.cursor += 1;
        Ok(byte)
    }

    /// Borrow short unescaped strings without touching decoded-string scratch.
    /// The general parser handles longer strings, escapes and boundary errors.
    pub(super) fn try_borrow_string(&mut self) -> Option<&'a str> {
        const LOOKAHEAD: usize = 64;
        let tail = self.source.get(self.cursor + 1..)?;
        for (length, &byte) in tail.iter().take(LOOKAHEAD).enumerate() {
            match byte {
                b'"' if self.fits_record(length + 2) => {
                    let text = std::str::from_utf8(&tail[..length]).ok()?;
                    self.cursor += length + 2;
                    return Some(text);
                }
                0..=0x1f | b'\\' | b'"' => return None,
                _ => {}
            }
        }
        None
    }

    pub(super) fn parse_string(
        &mut self,
        workspace: &mut ReaderWorkspace,
        key: bool,
    ) -> Result<ParsedString, ReadError> {
        let quote_offset = self.cursor;
        self.consume()?;
        let token_start = quote_offset;
        workspace.string_scratch.clear();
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
                    b'"' => workspace.string_scratch.push(b'"'),
                    b'\\' => workspace.string_scratch.push(b'\\'),
                    b'/' => workspace.string_scratch.push(b'/'),
                    b'b' => workspace.string_scratch.push(0x08),
                    b'f' => workspace.string_scratch.push(0x0c),
                    b'n' => workspace.string_scratch.push(b'\n'),
                    b'r' => workspace.string_scratch.push(b'\r'),
                    b't' => workspace.string_scratch.push(b'\t'),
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
                            Self::append_scalar(
                                workspace,
                                char::from_u32(scalar).expect("valid JSON scalar"),
                            );
                        }
                    }
                    _ => {
                        return Err(ReadError::Document {
                            code: "invalid_json",
                            offset: self.cursor - 1,
                        });
                    }
                }
                continue;
            }
            if byte.is_ascii() {
                self.consume_string_byte(token_start)?;
                workspace.string_scratch.push(byte);
            } else {
                let start = self.cursor;
                self.consume_string_utf8(token_start)?;
                workspace
                    .string_scratch
                    .extend_from_slice(&self.source[start..self.cursor]);
            }
        }
        if key && let Some(offset) = invalid_unicode {
            return Err(ReadError::Document {
                code: "invalid_key_unicode",
                offset,
            });
        }
        Ok(ParsedString {
            quote_offset,
            invalid_unicode,
        })
    }

    /// Parse common positive integer tokens in one pass. Longer integers,
    /// other token kinds and uncertain boundaries use the general parser.
    pub(super) fn try_unsigned_integer(&mut self) -> Option<u64> {
        let tail = &self.source[self.cursor..];
        if !matches!(tail.first(), Some(b'1'..=b'9')) {
            return None;
        }
        let mut value = 0u64;
        // Any 19 decimal digits fit in u64. Leave 20 digits to checked parsing.
        for (width, &byte) in tail.iter().take(20).enumerate() {
            let digit = byte.wrapping_sub(b'0');
            if digit > 9 {
                if matches!(byte, b',' | b'}' | b' ' | b'\t' | b'\r' | b'\n')
                    && self.fits_record(width)
                {
                    self.cursor += width;
                    return Some(value);
                }
                return None;
            }
            if width == 19 {
                return None;
            }
            value = value * 10 + u64::from(digit);
        }
        None
    }

    pub(super) fn read_number(&mut self) -> Result<(&'a str, JsonNumberKind), ReadError> {
        let start = self.cursor;
        let kind = self.parse_number()?;
        let lexeme = std::str::from_utf8(&self.source[start..self.cursor])
            .expect("JSON numbers contain only ASCII");
        Ok((lexeme, kind))
    }

    pub(super) fn parse_number(&mut self) -> Result<JsonNumberKind, ReadError> {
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
        Ok(kind)
    }

    pub(super) fn parse_literal(&mut self, literal: &[u8]) -> Result<(), ReadError> {
        for &expected in literal {
            if self.peek() != Some(expected) {
                return Err(self.syntax_error());
            }
            self.consume()?;
        }
        Ok(())
    }

    pub(super) fn skip_value(
        &mut self,
        workspace: &mut ReaderWorkspace,
        depth: usize,
    ) -> Result<(), ReadError> {
        self.checkpoint()?;
        match self.peek() {
            Some(b'"') => {
                self.parse_string(workspace, false)?;
                Ok(())
            }
            Some(b'{') => self.parse_object(workspace, depth),
            Some(b'[') => self.parse_array(workspace, depth),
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

    /// Validate one array value completely and return its length and end
    /// cursor. A second pass can then report a list length error before any
    /// item findings while retaining the JSON reader's structural checks.
    pub(super) fn count_array_values(
        &mut self,
        workspace: &mut ReaderWorkspace,
        depth: usize,
    ) -> Result<(usize, usize), ReadError> {
        self.check_depth_before_consume(depth)?;
        if self.peek() != Some(b'[') {
            return Err(self.syntax_error());
        }
        self.consume()?;
        workspace.frames.push(ContainerFrame { kind: b'[' });
        self.skip_whitespace()?;
        let mut count = 0usize;
        if self.peek() == Some(b']') {
            self.consume()?;
            self.pop_frame(workspace, b'[')?;
            return Ok((0, self.cursor));
        }
        loop {
            self.skip_value(workspace, depth + 1)?;
            count = count.checked_add(1).ok_or(ReadError::CountOverflow)?;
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
                    self.pop_frame(workspace, b'[')?;
                    return Ok((count, self.cursor));
                }
                _ => return Err(self.syntax_error()),
            }
        }
    }

    pub(super) fn begin_array(
        &mut self,
        workspace: &mut ReaderWorkspace,
        depth: usize,
    ) -> Result<bool, ReadError> {
        self.check_depth_before_consume(depth)?;
        if self.peek() != Some(b'[') {
            return Err(self.syntax_error());
        }
        self.consume()?;
        workspace.frames.push(ContainerFrame { kind: b'[' });
        self.skip_whitespace()?;
        if self.peek() == Some(b']') {
            self.consume()?;
            self.pop_frame(workspace, b'[')?;
            Ok(true)
        } else {
            Ok(false)
        }
    }

    /// Finish one array item. Returns true after consuming the closing bracket.
    pub(super) fn finish_array_item(
        &mut self,
        workspace: &mut ReaderWorkspace,
    ) -> Result<bool, ReadError> {
        self.skip_whitespace()?;
        match self.peek() {
            Some(b',') => {
                self.consume()?;
                self.skip_whitespace()?;
                if self.peek() == Some(b']') {
                    return Err(self.syntax_error());
                }
                Ok(false)
            }
            Some(b']') => {
                self.consume()?;
                self.pop_frame(workspace, b'[')?;
                Ok(true)
            }
            _ => Err(self.syntax_error()),
        }
    }

    pub(super) fn begin_object(
        &mut self,
        workspace: &mut ReaderWorkspace,
        depth: usize,
    ) -> Result<(u32, bool), ReadError> {
        self.check_depth_before_consume(depth)?;
        self.consume()?;
        let object = self.next_object;
        self.next_object = self
            .next_object
            .checked_add(1)
            .ok_or(ReadError::CountOverflow)?;
        workspace.frames.push(ContainerFrame { kind: b'{' });
        self.skip_whitespace()?;
        if self.peek() == Some(b'}') {
            self.consume()?;
            self.pop_frame(workspace, b'{')?;
            Ok((object, true))
        } else {
            Ok((object, false))
        }
    }

    /// Peek at a byte inside a potential key. Only a full match consumes it.
    pub(super) fn key_hint(&self, position: usize) -> Option<u8> {
        self.source.get(self.cursor + 1 + position).copied()
    }

    /// Try a complete quoted key whose spelling requires no JSON escapes.
    /// On a miss the cursor and member count are unchanged.
    pub(super) fn match_key(&mut self, name: &str) -> Result<Option<usize>, ReadError> {
        let start = self.cursor;
        let width = name.len() + 2;
        if width > MAX_STRING_TOKEN_BYTES || !self.fits_record(width) {
            return Ok(None);
        }
        let Some(token) = self.source.get(start..start + width) else {
            return Ok(None);
        };
        if token[0] != b'"' || token[width - 1] != b'"' || &token[1..width - 1] != name.as_bytes() {
            return Ok(None);
        }
        self.increment_member()?;
        self.cursor += width;
        Ok(Some(start))
    }

    fn fits_record(&self, width: usize) -> bool {
        self.record_start.is_some_and(|start| {
            width <= MAX_RECORD_BYTES && self.cursor - start <= MAX_RECORD_BYTES - width
        })
    }

    pub(super) fn decode_object_key(
        &mut self,
        workspace: &mut ReaderWorkspace,
    ) -> Result<usize, ReadError> {
        if self.peek() != Some(b'"') {
            return Err(self.syntax_error());
        }
        self.increment_member()?;
        self.parse_string(workspace, true)
            .map(|key| key.quote_offset)
    }

    fn read_object_key(
        &mut self,
        workspace: &mut ReaderWorkspace,
        object: u32,
    ) -> Result<(), ReadError> {
        let offset = self.decode_object_key(workspace)?;
        self.track_decoded_key(workspace, object, offset)
    }

    pub(super) fn track_decoded_key(
        &self,
        workspace: &mut ReaderWorkspace,
        object: u32,
        offset: usize,
    ) -> Result<(), ReadError> {
        let key = workspace.string_scratch.as_slice();
        let hash = self.hash_key(key);
        self.check_duplicate(workspace, object, hash, key, offset)?;
        Self::append_key(
            &mut workspace.key_storage,
            &mut workspace.keys,
            object,
            hash,
            key,
        )
    }

    pub(super) fn require_colon(&mut self) -> Result<(), ReadError> {
        if self.peek() == Some(b':') && self.fits_record(1) {
            self.cursor += 1;
            return self.skip_whitespace();
        }
        self.skip_whitespace()?;
        if self.peek() != Some(b':') {
            return Err(self.syntax_error());
        }
        self.consume()?;
        self.skip_whitespace()
    }

    /// Finish an object member. Returns true after consuming the closing brace.
    pub(super) fn finish_object_member(
        &mut self,
        workspace: &mut ReaderWorkspace,
    ) -> Result<bool, ReadError> {
        self.skip_whitespace()?;
        match self.peek() {
            Some(b',') => {
                self.consume()?;
                self.skip_whitespace()?;
                if self.peek() == Some(b'}') {
                    return Err(self.syntax_error());
                }
                Ok(false)
            }
            Some(b'}') => {
                self.consume()?;
                self.pop_frame(workspace, b'{')?;
                Ok(true)
            }
            _ => Err(self.syntax_error()),
        }
    }

    fn parse_object(
        &mut self,
        workspace: &mut ReaderWorkspace,
        depth: usize,
    ) -> Result<(), ReadError> {
        let key_base = workspace.keys.len();
        let key_storage_base = workspace.key_storage.len();
        let (object, empty) = self.begin_object(workspace, depth)?;
        if empty {
            return Ok(());
        }
        loop {
            self.read_object_key(workspace, object)?;
            self.require_colon()?;
            self.skip_value(workspace, depth + 1)?;
            if self.finish_object_member(workspace)? {
                workspace.keys.truncate(key_base);
                workspace.key_storage.truncate(key_storage_base);
                return Ok(());
            }
        }
    }

    fn parse_array(
        &mut self,
        workspace: &mut ReaderWorkspace,
        depth: usize,
    ) -> Result<(), ReadError> {
        self.check_depth_before_consume(depth)?;
        self.consume()?;
        workspace.frames.push(ContainerFrame { kind: b'[' });
        self.skip_whitespace()?;
        if self.peek() == Some(b']') {
            self.consume()?;
            self.pop_frame(workspace, b'[')?;
            return Ok(());
        }
        loop {
            self.skip_value(workspace, depth + 1)?;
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
                    self.pop_frame(workspace, b'[')?;
                    return Ok(());
                }
                _ => return Err(self.syntax_error()),
            }
        }
    }

    fn increment_member(&mut self) -> Result<(), ReadError> {
        self.check_record_byte_available()?;
        if self.members >= MAX_RECORD_MEMBERS {
            return Err(ReadError::Limit {
                name: "max_record_members",
                value: MAX_RECORD_MEMBERS,
            });
        }
        self.members += 1;
        Ok(())
    }

    fn pop_frame(&self, workspace: &mut ReaderWorkspace, expected: u8) -> Result<(), ReadError> {
        let frame = workspace.frames.pop().ok_or(ReadError::CountOverflow)?;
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
        workspace: &ReaderWorkspace,
        object: u32,
        hash: u64,
        key: &[u8],
        quote_offset: usize,
    ) -> Result<(), ReadError> {
        for entry in workspace.keys.iter().rev() {
            if entry.object == object
                && entry.hash == hash
                && entry.len == key.len()
                && &workspace.key_storage[entry.start..entry.start + entry.len] == key
            {
                return Err(ReadError::Document {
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
    ) -> Result<(), ReadError> {
        let start = key_storage.len();
        let end = start
            .checked_add(key.len())
            .ok_or(ReadError::CountOverflow)?;
        if end > MAX_RECORD_BYTES {
            return Err(ReadError::Limit {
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

    fn consume_escape_byte(&mut self, token_start: usize) -> Result<u8, ReadError> {
        if self.peek().is_some_and(|byte| !byte.is_ascii()) {
            let offset = self.cursor;
            self.consume_string_utf8(token_start)?;
            return Err(ReadError::Document {
                code: "invalid_json",
                offset,
            });
        }
        self.consume_string_byte(token_start)
    }

    fn consume_string_utf8(&mut self, token_start: usize) -> Result<(), ReadError> {
        let offset = self.cursor;
        let invalid = || ReadError::Document {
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
            if std::str::from_utf8(&self.source[offset..self.cursor])
                .is_err_and(|error| error.error_len().is_some())
            {
                return Err(invalid());
            }
        }
        Ok(())
    }

    fn parse_hex_quad(&mut self, token_start: usize) -> Result<u16, ReadError> {
        let mut value = 0u16;
        for _ in 0..4 {
            let byte = self.consume_escape_byte(token_start)?;
            let Some(digit) = (byte as char).to_digit(16) else {
                return Err(ReadError::Document {
                    code: "invalid_json",
                    offset: self.cursor - 1,
                });
            };
            value = (value << 4) | digit as u16;
        }
        Ok(value)
    }

    fn append_scalar(workspace: &mut ReaderWorkspace, scalar: char) {
        let mut bytes = [0; 4];
        workspace
            .string_scratch
            .extend_from_slice(scalar.encode_utf8(&mut bytes).as_bytes());
    }

    fn consume_string_byte(&mut self, token_start: usize) -> Result<u8, ReadError> {
        let byte = self.consume()?;
        if self.cursor - token_start > MAX_STRING_TOKEN_BYTES {
            return Err(ReadError::Limit {
                name: "max_string_token_bytes",
                value: MAX_STRING_TOKEN_BYTES,
            });
        }
        Ok(byte)
    }

    fn consume_number_byte(&mut self, start: usize) -> Result<u8, ReadError> {
        let byte = self.consume()?;
        if self.cursor - start > MAX_NUMBER_TOKEN_BYTES {
            return Err(ReadError::Limit {
                name: "max_number_token_bytes",
                value: MAX_NUMBER_TOKEN_BYTES,
            });
        }
        Ok(byte)
    }

    fn check_depth_before_consume(&self, depth: usize) -> Result<(), ReadError> {
        self.check_record_byte_available()?;
        if depth > MAX_DEPTH {
            return Err(ReadError::Limit {
                name: "max_depth",
                value: MAX_DEPTH,
            });
        }
        Ok(())
    }

    fn check_record_byte_available(&self) -> Result<(), ReadError> {
        if self
            .record_start
            .is_some_and(|start| self.cursor - start >= MAX_RECORD_BYTES)
        {
            return Err(ReadError::Limit {
                name: "max_record_bytes",
                value: MAX_RECORD_BYTES,
            });
        }
        Ok(())
    }

    pub(super) fn syntax_error(&self) -> ReadError {
        self.syntax_error_at(self.cursor)
    }

    fn syntax_error_at(&self, offset: usize) -> ReadError {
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
        ReadError::Document { code, offset }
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

    #[test]
    fn decoded_duplicate_keys_are_rejected_by_the_reader() {
        let bytes = br#"[{"a":0,"\u0061":1}]"#;
        let mut reader = JsonReader::new(bytes);
        let mut workspace = ReaderWorkspace::try_new().unwrap();
        assert!(reader.begin_document().unwrap());
        assert!(matches!(
            reader.begin_record(&mut workspace, 0, None).unwrap(),
            RecordKind::Object
        ));
        let (object, empty) = reader.begin_object(&mut workspace, 1).unwrap();
        assert!(!empty);
        reader.read_object_key(&mut workspace, object).unwrap();
        reader.require_colon().unwrap();
        reader.skip_value(&mut workspace, 2).unwrap();
        assert!(!reader.finish_object_member(&mut workspace).unwrap());
        assert!(matches!(
            reader.read_object_key(&mut workspace, object),
            Err(ReadError::Document {
                code: "duplicate_key",
                offset: 8
            })
        ));
    }
}
