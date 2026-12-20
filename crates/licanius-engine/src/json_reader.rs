//! JSON byte framing, token decoding, and per-record duplicate-key tracking.
//!
//! This module has no schema, Python, or report dependencies. The validation
//! driver consumes scalar tokens and asks this reader to validate ignored
//! subtrees using the same grammar and limits.
use std::collections::{TryReserveError, hash_map::RandomState};
use std::hash::BuildHasher;
use std::mem::size_of;
use std::num::NonZeroU16;

use crate::scalar_conversion::JsonNumberKind;

pub const MAX_RECORD_BYTES: usize = 1_048_576;
const MAX_STRING_TOKEN_BYTES: usize = 262_144;
// The quotes count toward the string token limit.
pub const MAX_UNESCAPED_KEY_BYTES: usize = MAX_STRING_TOKEN_BYTES - 2;
// Includes the closing quote. The opening quote also counts toward the token limit.
const STRING_BORROW_LOOKAHEAD: usize = 128;
const _: () = assert!(
    STRING_BORROW_LOOKAHEAD.is_multiple_of(8) && STRING_BORROW_LOOKAHEAD < MAX_STRING_TOKEN_BYTES
);
const BYTE_HIGH_BITS: u64 = 0x8080_8080_8080_8080;
const BYTE_ONES: u64 = 0x0101_0101_0101_0101;
const MAX_NUMBER_TOKEN_BYTES: usize = 1_024;
const MAX_DEPTH: usize = 32;
const MAX_RECORD_MEMBERS: usize = 4_096;
const FRAME_CAPACITY: usize = MAX_DEPTH + 1;
const LINEAR_KEYS: usize = 16;
const KEY_BUCKETS: usize = MAX_RECORD_MEMBERS * 2;

/// A short key, colon, and value opener. Zero marks any number starter.
#[derive(Clone, Copy)]
pub struct FieldPrefix {
    token: [u8; 16],
    mask: [u8; 16],
    width: u8,
}

impl FieldPrefix {
    pub fn new(name: &str, opener: u8) -> Option<Self> {
        // Two quotes, the colon and the first byte of the value require four bytes.
        if name.len() > 12 {
            return None;
        }
        let width = name.len() + 4;
        let mut token = [0; 16];
        token[0] = b'"';
        token[1..1 + name.len()].copy_from_slice(name.as_bytes());
        token[1 + name.len()..width - 1].copy_from_slice(b"\":");
        token[width - 1] = opener;
        let mut mask = [0; 16];
        mask[..width - usize::from(opener == 0)].fill(255);
        Some(Self {
            token,
            mask,
            width: width as u8,
        })
    }
}

#[derive(Debug)]
pub enum ReadError {
    Document { code: &'static str, offset: usize },
    Limit { name: &'static str, value: usize },
    CountOverflow,
    Interrupted,
}

pub enum RecordKind {
    Object,
    Other,
}

#[derive(Clone, Copy)]
pub struct ObjectKeys {
    base: usize,
    bytes: usize,
}

pub struct Replay {
    cursor: usize,
    was_replaying: bool,
}

#[derive(Clone, Copy)]
struct KeyEntry {
    hash: u64,
    start: u32,
    len: u32,
    bucket: Option<NonZeroU16>,
}

impl KeyEntry {
    fn matches(self, storage: &[u8], hash: u64, key: &[u8]) -> bool {
        let start = self.start as usize;
        self.hash == hash
            && self.len as usize == key.len()
            && &storage[start..start + key.len()] == key
    }
}

#[derive(Clone, Copy)]
struct ContainerFrame {
    kind: u8,
}

pub struct ParsedString {
    pub quote_offset: usize,
    pub invalid_unicode: Option<usize>,
}

pub struct ReaderWorkspace {
    pub string_scratch: Vec<u8>,
    key_storage: Vec<u8>,
    keys: Vec<KeyEntry>,
    key_index: Vec<Option<NonZeroU16>>,
    frames: Vec<ContainerFrame>,
}

impl ReaderWorkspace {
    pub fn try_new() -> Result<Self, TryReserveError> {
        let mut workspace = Self {
            string_scratch: Vec::new(),
            key_storage: Vec::new(),
            keys: Vec::new(),
            key_index: Vec::new(),
            frames: Vec::new(),
        };
        workspace
            .string_scratch
            .try_reserve_exact(MAX_STRING_TOKEN_BYTES)?;
        workspace.key_storage.try_reserve_exact(MAX_RECORD_BYTES)?;
        workspace.keys.try_reserve_exact(MAX_RECORD_MEMBERS)?;
        workspace.key_index.try_reserve_exact(KEY_BUCKETS)?;
        workspace.key_index.resize(KEY_BUCKETS, None);
        workspace.frames.try_reserve_exact(FRAME_CAPACITY)?;
        Ok(workspace)
    }

    pub fn planned_bytes() -> Option<(usize, usize, usize)> {
        Some((
            MAX_STRING_TOKEN_BYTES,
            MAX_RECORD_BYTES
                .checked_add(MAX_RECORD_MEMBERS.checked_mul(size_of::<KeyEntry>())?)?
                .checked_add(KEY_BUCKETS.checked_mul(size_of::<Option<NonZeroU16>>())?)?,
            FRAME_CAPACITY.checked_mul(size_of::<ContainerFrame>())?,
        ))
    }

    pub fn begin_row(&mut self) {
        self.truncate_keys(0, 0);
        self.frames.clear();
        self.string_scratch.clear();
    }

    pub fn close_object_keys(&mut self, keys: ObjectKeys) {
        self.truncate_keys(keys.base, keys.bytes);
    }

    pub fn managed_bytes(&self) -> usize {
        self.string_scratch.capacity() + self.key_bytes() + self.frame_bytes()
    }

    pub fn key_bytes(&self) -> usize {
        self.key_storage.capacity()
            + self.keys.capacity() * size_of::<KeyEntry>()
            + self.key_index.capacity() * size_of::<Option<NonZeroU16>>()
    }

    pub fn frame_bytes(&self) -> usize {
        self.frames.capacity() * size_of::<ContainerFrame>()
    }

    fn truncate_keys(&mut self, key_base: usize, byte_base: usize) {
        // Buckets are installed in entry order and removed in reverse.
        // An entry still live never probes across a newly emptied bucket.
        if self.keys.len() - key_base > LINEAR_KEYS {
            for entry in self.keys[key_base..].iter().rev() {
                if let Some(bucket) = entry.bucket {
                    self.key_index[usize::from(bucket.get()) - 1] = None;
                }
            }
        }
        self.keys.truncate(key_base);
        self.key_storage.truncate(byte_base);
    }

    fn index_key(&mut self, index: usize, bucket: usize) {
        // The reader admits at most 4,096 keys into 8,192 buckets.
        self.keys[index].bucket = NonZeroU16::new((bucket + 1) as u16);
        self.key_index[bucket] = NonZeroU16::new((index + 1) as u16);
    }
}

fn key_buckets(hash: u64, capacity: usize) -> impl Iterator<Item = usize> {
    let start = hash as usize & (capacity - 1);
    (start..capacity).chain(0..start)
}

pub struct JsonReader<'a, F = fn() -> bool> {
    source: &'a [u8],
    cursor: usize,
    record_start: Option<usize>,
    // Opening quote offset and validated byte length before its first escape.
    escaped_prefix: Option<(usize, usize)>,
    hash_state: RandomState,
    members: usize,
    replaying: bool,
    check_signals: F,
    events: usize,
}

impl<'a> JsonReader<'a> {
    pub fn new(source: &'a [u8]) -> Self {
        Self::with_checkpoint(source, || true)
    }
}

impl<'a, F: FnMut() -> bool> JsonReader<'a, F> {
    pub fn with_checkpoint(source: &'a [u8], check_signals: F) -> Self {
        Self {
            source,
            cursor: 0,
            record_start: None,
            escaped_prefix: None,
            hash_state: RandomState::new(),
            members: 0,
            replaying: false,
            check_signals,
            events: 0,
        }
    }

    /// Count the nullability and value checkpoints without skipping signal polling.
    #[inline(always)]
    pub fn checkpoint_field_and_value(&mut self) -> Result<(), ReadError> {
        if self.events < 4094 {
            self.events += 2;
            return Ok(());
        }
        self.checkpoint()?;
        self.checkpoint()
    }

    pub fn checkpoint(&mut self) -> Result<(), ReadError> {
        self.events += 1;
        if self.events == 4096 {
            self.events = 0;
            if !(self.check_signals)() {
                return Err(ReadError::Interrupted);
            }
        }
        Ok(())
    }

    /// Begin a single embedded value with the same limits as one array record.
    pub fn begin_embedded(&mut self, workspace: &mut ReaderWorkspace) -> Result<(), ReadError> {
        self.skip_whitespace()?;
        self.begin_record(workspace, 0, None)?;
        Ok(())
    }

    pub fn finish_embedded(&mut self) -> Result<(), ReadError> {
        self.record_start = None;
        self.skip_whitespace()?;
        if self.cursor != self.source.len() {
            return Err(ReadError::Document {
                code: "trailing_input",
                offset: self.cursor,
            });
        }
        Ok(())
    }

    /// Open the root array. Returns false for a complete empty document.
    pub fn begin_document(&mut self) -> Result<bool, ReadError> {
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

    pub fn begin_record(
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
        self.members = 0;
        workspace.begin_row();
        if byte == b'{' {
            Ok(RecordKind::Object)
        } else {
            Ok(RecordKind::Other)
        }
    }

    /// Finish one record. Returns false after the root array closes.
    pub fn finish_record(&mut self) -> Result<bool, ReadError> {
        self.record_start = None;
        if self.source[self.cursor..].starts_with(b",{") {
            self.cursor += 1;
            return Ok(true);
        }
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

    pub fn peek(&self) -> Option<u8> {
        self.source.get(self.cursor).copied()
    }

    pub fn source(&self) -> &'a [u8] {
        self.source
    }

    pub fn cursor(&self) -> usize {
        self.cursor
    }

    /// Revisit bytes already checked in document order. Keep the current
    /// member count and open ancestors' duplicate state live during replay.
    pub fn begin_replay(&mut self, cursor: usize) -> Replay {
        let saved = Replay {
            cursor: self.cursor,
            was_replaying: self.replaying,
        };
        self.cursor = cursor;
        self.replaying = true;
        saved
    }

    pub fn resume(&mut self, saved: Replay) {
        self.cursor = saved.cursor;
        self.replaying = saved.was_replaying;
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

    /// Decode a plain quoted value for output. The caller has checked the opening quote.
    /// Bound speculative Python decode failures to the initial window.
    #[inline]
    pub fn try_decode_plain<T, E>(
        &mut self,
        nonempty: bool,
        decode: impl FnOnce(&[u8]) -> Result<Option<T>, E>,
    ) -> Result<Option<T>, E> {
        let tail = &self.source[self.cursor + 1..];
        let lookahead = &tail[..tail.len().min(STRING_BORROW_LOOKAHEAD)];
        let (start, seen) = plain_output_prefix(lookahead);
        let bytes = if start == STRING_BORROW_LOOKAHEAD {
            let Some(text) = self.borrow_long_string(tail, start, seen) else {
                return Ok(None);
            };
            text.as_bytes()
        } else {
            let mut length = start;
            if lookahead.len() - start < 8 && start.is_multiple_of(8) {
                for &byte in &lookahead[start..] {
                    match byte {
                        b'"' => break,
                        b'\\' | 0..=0x1f => return Ok(None),
                        _ => length += 1,
                    }
                }
            }
            if lookahead.get(length) != Some(&b'"')
                || (nonempty && length == 0)
                || !self.fits_record(length + 2)
            {
                return Ok(None);
            }
            &lookahead[..length]
        };
        let value = decode(bytes)?;
        if value.is_some() {
            self.cursor += bytes.len() + 2;
        }
        Ok(value)
    }

    /// Reuse the long scan's validated prefix when one simple escape ends the string.
    /// Leave the cursor and prefix available for the scalar parser on any miss.
    #[cold]
    pub fn try_decode_terminal_escape<T, E>(
        &mut self,
        scratch: &mut Vec<u8>,
        decode: impl FnOnce(&[u8]) -> Result<Option<T>, E>,
    ) -> Result<Option<T>, E> {
        if let Some((offset, width)) = self.escaped_prefix
            && offset == self.cursor
            && width <= MAX_STRING_TOKEN_BYTES - 4
            && self.fits_record(width + 4)
            && let Some([b'\\', escaped, b'"']) =
                self.source[offset + 1 + width..].first_chunk::<3>()
            && let Some(decoded) = simple_escape(*escaped)
        {
            scratch.clear();
            scratch.extend_from_slice(&self.source[offset + 1..offset + 1 + width]);
            scratch.push(decoded);
            let value = decode(scratch)?;
            if value.is_some() {
                self.cursor += width + 4;
                self.escaped_prefix = None;
            }
            return Ok(value);
        }
        Ok(None)
    }

    /// Borrow unescaped strings without touching decoded-string scratch.
    /// Accumulate the ASCII proof during the syntax scan and validate UTF-8 otherwise.
    /// The general parser handles escapes and reports failures at their exact offsets.
    pub fn try_borrow_string(&mut self) -> Option<&'a str> {
        let tail = self.source.get(self.cursor + 1..)?;
        let lookahead = &tail[..tail.len().min(STRING_BORROW_LOOKAHEAD)];
        let (start, seen) = plain_string_blocks(lookahead);
        let text = if start == STRING_BORROW_LOOKAHEAD {
            self.borrow_long_string(tail, start, seen)
        } else {
            self.finish_borrowed_string::<false>(lookahead, start, seen)
        }?;
        self.cursor += text.len() + 2;
        Some(text)
    }

    #[cold]
    fn borrow_long_string(&mut self, tail: &'a [u8], start: usize, seen: u64) -> Option<&'a str> {
        let record_start = self.record_start?;
        let record_remaining = MAX_RECORD_BYTES.checked_sub(self.cursor - record_start)?;
        // Exclude the opening quote from the scan and count both quotes in the limits.
        let end = tail
            .len()
            .min(MAX_STRING_TOKEN_BYTES - 1)
            .min(record_remaining.checked_sub(1)?);
        let lookahead = tail.get(..end)?;
        let (width, more_seen) = plain_output_prefix(lookahead.get(start..)?);
        self.finish_borrowed_string::<true>(lookahead, start + width, seen | more_seen)
    }

    #[inline]
    fn finish_borrowed_string<const REMEMBER_ESCAPE: bool>(
        &mut self,
        lookahead: &'a [u8],
        start: usize,
        mut seen: u64,
    ) -> Option<&'a str> {
        for (offset, &byte) in lookahead[start..].iter().take(8).enumerate() {
            let length = start + offset;
            match byte {
                b'"' if self.fits_record(length + 2) => {
                    let bytes = &lookahead[..length];
                    let text = if seen & BYTE_HIGH_BITS == 0 {
                        // SAFETY: The OR includes every byte of this exact slice.
                        // No high bit is set, so each byte is ASCII and valid UTF-8.
                        #[allow(unsafe_code)]
                        let ascii = unsafe { std::str::from_utf8_unchecked(bytes) };
                        ascii
                    } else if bytes.len() >= STRING_BORROW_LOOKAHEAD {
                        simdutf8::basic::from_utf8(bytes).ok()?
                    } else {
                        std::str::from_utf8(bytes).ok()?
                    };
                    return Some(text);
                }
                b'\\' if REMEMBER_ESCAPE => {
                    self.remember_escaped_prefix(&lookahead[..length], seen);
                    return None;
                }
                0..=0x1f | b'\\' | b'"' => return None,
                _ => seen |= u64::from(byte) * BYTE_ONES,
            }
        }
        None
    }

    #[cold]
    fn remember_escaped_prefix(&mut self, bytes: &[u8], seen: u64) {
        // The caller has already checked the syntax of this span and bounded
        // it by the token and record limits. The full UTF-8 check keeps
        // malformed sequences on the path that reports their exact offsets.
        if seen & BYTE_HIGH_BITS == 0 || simdutf8::basic::from_utf8(bytes).is_ok() {
            self.escaped_prefix = Some((self.cursor, bytes.len()));
        }
    }

    pub fn parse_string(
        &mut self,
        workspace: &mut ReaderWorkspace,
        key: bool,
    ) -> Result<ParsedString, ReadError> {
        let quote_offset = self.cursor;
        self.consume()?;
        let token_start = quote_offset;
        workspace.string_scratch.clear();
        if let Some((offset, width)) = self.escaped_prefix.take()
            && offset == quote_offset
        {
            workspace
                .string_scratch
                .extend_from_slice(&self.source[self.cursor..self.cursor + width]);
            self.cursor += width;
            // The preceding bytes are already validated. A final two-byte
            // escape and closing quote can complete the token in one step.
            if let Some([b'\\', escaped, b'"']) = self.source[self.cursor..].first_chunk::<3>()
                && let Some(decoded) = simple_escape(*escaped)
                && width <= MAX_STRING_TOKEN_BYTES - 4
                && self.fits_record(3)
            {
                workspace.string_scratch.push(decoded);
                self.cursor += 3;
                return Ok(ParsedString {
                    quote_offset,
                    invalid_unicode: None,
                });
            }
        }
        let record_end = self.record_start.map_or(self.source.len(), |start| {
            start
                .saturating_add(MAX_RECORD_BYTES)
                .min(self.source.len())
        });
        let span_end = token_start
            .saturating_add(MAX_STRING_TOKEN_BYTES)
            .min(record_end);
        let mut invalid_unicode = None;
        let mut next_span = if key { token_start + 24 } else { self.cursor };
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
                let escape_offset = self.cursor;
                let escaped =
                    if self.cursor + 1 < span_end && self.source[self.cursor + 1].is_ascii() {
                        // Both bytes fit. The match below still validates the escape code.
                        let escaped = self.source[self.cursor + 1];
                        self.cursor += 2;
                        escaped
                    } else {
                        // Preserve limit, truncation and malformed UTF-8 precedence.
                        self.consume_string_byte(token_start)?;
                        self.consume_escape_byte(token_start)?
                    };
                if let Some(decoded) = simple_escape(escaped) {
                    workspace.string_scratch.push(decoded);
                    continue;
                }
                match escaped {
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
                            if let Some(ch) = char::from_u32(scalar) {
                                Self::append_scalar(workspace, ch);
                            } else {
                                invalid_unicode.get_or_insert(escape_offset);
                            }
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
            // Probe by distance so multi-byte sequences crossing the threshold qualify.
            if self.cursor >= next_span && self.record_start.is_some() {
                next_span = self.cursor + 24;
                let tail = &self.source[self.cursor..span_end];
                let (width, seen) = plain_output_prefix(tail);
                if width >= 8 {
                    let count = if seen & BYTE_HIGH_BITS == 0 {
                        width
                    } else {
                        simdutf8::compat::from_utf8(&tail[..width])
                            .map_or_else(|e| e.valid_up_to(), |_| width)
                    };
                    if count > 0 {
                        workspace.string_scratch.extend_from_slice(&tail[..count]);
                        self.cursor += count;
                        // Consume a complete simple escape only after validating the
                        // entire run. The bounded slice enforces both byte limits.
                        if count == width
                            && let Some([b'\\', escaped]) = tail[count..].first_chunk::<2>()
                            && let Some(decoded) = simple_escape(*escaped)
                        {
                            workspace.string_scratch.push(decoded);
                            self.cursor += 2;
                        }
                        next_span = self.cursor;
                        continue;
                    }
                }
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

    pub fn number_prefix(&self) -> Option<[u8; 4]> {
        self.source[self.cursor..].first_chunk::<4>().copied()
    }

    pub fn advance_valid_number(&mut self, width: usize) -> bool {
        if self.fits_record(width) {
            self.cursor += width;
            return true;
        }
        false
    }

    /// Parse common positive integer tokens in one pass. Longer integers,
    /// other token kinds and uncertain boundaries use the general parser.
    pub fn try_unsigned_integer(&mut self) -> Option<u64> {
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

    /// Parse an unambiguous decimal with up to eight whole and four fractional
    /// digits. The significand and divisor fit exactly in binary64, so the
    /// division rounds once. Leave the cursor untouched on fallback.
    pub fn try_short_decimal(&mut self) -> Option<f64> {
        let tail = &self.source[self.cursor..];
        let negative = tail.first() == Some(&b'-');
        let mut index = usize::from(negative);
        let start = index;
        let first = *tail.get(index)?;
        if !first.is_ascii_digit() {
            return None;
        }
        let mut number = u64::from(first - b'0');
        index += 1;
        if first != b'0' {
            while let Some(&digit @ b'0'..=b'9') = tail.get(index) {
                if index - start >= 8 {
                    return None;
                }
                number = number * 10 + u64::from(digit - b'0');
                index += 1;
            }
        }
        if tail.get(index) != Some(&b'.') {
            return None;
        }
        index += 1;
        let fraction = index;
        while let Some(&digit @ b'0'..=b'9') = tail.get(index) {
            if index - fraction >= 4 {
                return None;
            }
            number = number * 10 + u64::from(digit - b'0');
            index += 1;
        }
        if index == fraction
            || index > MAX_NUMBER_TOKEN_BYTES
            || !matches!(
                tail.get(index),
                Some(b',' | b']' | b'}' | b' ' | b'\t' | b'\r' | b'\n')
            )
            || !self.fits_record(index)
        {
            return None;
        }
        let divisor = [1.0, 10.0, 100.0, 1000.0, 10000.0][index - fraction];
        let value = number as f64 / divisor;
        self.cursor += index;
        Some(if negative { -value } else { value })
    }

    /// Parse a signed single-digit token after proving its delimiter and bounds.
    pub fn try_single_digit_integer(&mut self) -> Option<i64> {
        let tail = &self.source[self.cursor..];
        let negative = tail.first() == Some(&b'-');
        let index = usize::from(negative);
        let digit @ b'0'..=b'9' = *tail.get(index)? else {
            return None;
        };
        let width = index + 1;
        if !matches!(
            tail.get(width),
            Some(b',' | b']' | b'}' | b' ' | b'\t' | b'\r' | b'\n')
        ) || width > MAX_NUMBER_TOKEN_BYTES
            || !self.fits_record(width)
        {
            return None;
        }
        self.cursor += width;
        let value = i64::from(digit - b'0');
        Some(if negative { -value } else { value })
    }

    pub fn read_number(&mut self) -> Result<(&'a str, JsonNumberKind), ReadError> {
        let start = self.cursor;
        let kind = self.parse_number()?;
        let lexeme = std::str::from_utf8(&self.source[start..self.cursor])
            .map_err(|_| self.syntax_error_at(start))?;
        Ok((lexeme, kind))
    }

    pub fn parse_number(&mut self) -> Result<JsonNumberKind, ReadError> {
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

    pub fn parse_literal(&mut self, literal: &[u8]) -> Result<(), ReadError> {
        for &expected in literal {
            if self.peek() != Some(expected) {
                return Err(self.syntax_error());
            }
            self.consume()?;
        }
        Ok(())
    }

    pub fn skip_value(
        &mut self,
        workspace: &mut ReaderWorkspace,
        depth: usize,
    ) -> Result<(), ReadError> {
        self.checkpoint()?;
        match self.peek() {
            Some(b'"') => {
                // A plain string needs no scratch when the caller discards the value.
                if self.try_borrow_string().is_none() {
                    self.parse_string(workspace, false)?;
                }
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

    pub fn begin_array(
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
    pub fn finish_array_item(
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

    pub fn begin_object(
        &mut self,
        workspace: &mut ReaderWorkspace,
        depth: usize,
    ) -> Result<(ObjectKeys, bool), ReadError> {
        self.check_depth_before_consume(depth)?;
        self.consume()?;
        // Open ancestors occupy the prefix. Child objects truncate their
        // entries when they close, so the active object's keys form a suffix.
        let keys = ObjectKeys {
            base: workspace.keys.len(),
            bytes: workspace.key_storage.len(),
        };
        workspace.frames.push(ContainerFrame { kind: b'{' });
        if self.peek() == Some(b'"') {
            return Ok((keys, false));
        }
        self.skip_whitespace()?;
        if self.peek() == Some(b'}') {
            self.consume()?;
            self.pop_frame(workspace, b'{')?;
            Ok((keys, true))
        } else {
            Ok((keys, false))
        }
    }

    /// Match a complete key, colon and value opener. Leave the opener for
    /// its value reader. A miss changes neither the cursor nor the member count.
    #[inline(always)]
    pub fn match_field_prefix(&mut self, prefix: &FieldPrefix) -> Result<bool, ReadError> {
        let n = usize::from(prefix.width);
        let Some(chunk) = self.source[self.cursor..].first_chunk::<16>() else {
            return Ok(false);
        };
        let diff = u128::from_le_bytes(*chunk) ^ u128::from_le_bytes(prefix.token);
        let n = if diff & u128::from_le_bytes(prefix.mask) == 0 {
            if prefix.token[n - 1] == 0 && !matches!(chunk[n - 1], b'-' | b'0'..=b'9') {
                return Ok(false);
            }
            n
        } else if n < 16
            && prefix.token[n - 1] != 0
            && chunk[n - 1] == b' '
            && chunk[n] == prefix.token[n - 1]
            && chunk[..n - 1] == prefix.token[..n - 1]
            // Let the whitespace reader poll if it would cross this offset.
            && !(self.cursor + n).is_multiple_of(65_536)
        {
            n + 1
        } else {
            return Ok(false);
        };
        if !self.fits_record(n) {
            return Ok(false);
        }
        if !self.replaying {
            if self.members >= MAX_RECORD_MEMBERS {
                return Err(ReadError::Limit {
                    name: "max_record_members",
                    value: MAX_RECORD_MEMBERS,
                });
            }
            self.members += 1;
        }
        self.cursor += n - 1;
        Ok(true)
    }

    /// Peek at a byte inside a potential key. Only a full match consumes it.
    pub fn key_hint(&self, position: usize) -> Option<u8> {
        self.source.get(self.cursor + 1 + position).copied()
    }

    /// Try a complete quoted key whose spelling requires no JSON escapes.
    /// On a miss the cursor and member count are unchanged.
    #[inline(always)]
    pub fn match_key(&mut self, name: &str) -> Result<Option<usize>, ReadError> {
        let start = self.cursor;
        let width = name.len() + 2;
        if name.len() > MAX_UNESCAPED_KEY_BYTES || !self.fits_record(width) {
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

    pub fn decode_object_key(
        &mut self,
        workspace: &mut ReaderWorkspace,
    ) -> Result<usize, ReadError> {
        if self.peek() != Some(b'"') {
            return Err(self.syntax_error());
        }
        self.increment_member()?;
        let offset = self.cursor;
        if let Some(text) = self.try_borrow_string() {
            // Key lookup and duplicate tracking share the decoded key buffer.
            workspace.string_scratch.clear();
            workspace.string_scratch.extend_from_slice(text.as_bytes());
            return Ok(offset);
        }
        self.parse_string(workspace, true)
            .map(|key| key.quote_offset)
    }

    fn read_object_key(
        &mut self,
        workspace: &mut ReaderWorkspace,
        keys: ObjectKeys,
    ) -> Result<(), ReadError> {
        let offset = self.decode_object_key(workspace)?;
        self.track_decoded_key(workspace, keys, offset)
    }

    pub fn track_decoded_key(
        &self,
        workspace: &mut ReaderWorkspace,
        keys: ObjectKeys,
        offset: usize,
    ) -> Result<(), ReadError> {
        if self.replaying {
            return Ok(());
        }
        let key = workspace.string_scratch.as_slice();
        let hash = self.hash_key(key);
        Self::track_key(workspace, keys.base, hash, offset)
    }

    #[inline(always)]
    pub fn require_colon(&mut self) -> Result<(), ReadError> {
        if self.peek() == Some(b':') && self.fits_record(1) {
            self.cursor += 1;
            if self.peek().is_some_and(|byte| byte > b' ') {
                return Ok(());
            }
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
    #[inline(always)]
    pub fn finish_object_member(
        &mut self,
        workspace: &mut ReaderWorkspace,
    ) -> Result<bool, ReadError> {
        // Consume the comma. The next key still checks its record, token, and member limits.
        if self.source.get(self.cursor..self.cursor + 2) == Some(b",\"") && self.fits_record(1) {
            self.cursor += 1;
            return Ok(false);
        }
        if self.peek() == Some(b'}') && self.fits_record(1) {
            self.cursor += 1;
            self.pop_frame(workspace, b'{')?;
            return Ok(true);
        }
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
        let (keys, empty) = self.begin_object(workspace, depth)?;
        if empty {
            return Ok(());
        }
        loop {
            self.read_object_key(workspace, keys)?;
            self.require_colon()?;
            self.skip_value(workspace, depth + 1)?;
            if self.finish_object_member(workspace)? {
                workspace.close_object_keys(keys);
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
        if self.replaying {
            return Ok(());
        }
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

    fn track_key(
        workspace: &mut ReaderWorkspace,
        key_base: usize,
        hash: u64,
        quote_offset: usize,
    ) -> Result<(), ReadError> {
        let next = workspace.keys.len();
        let local_count = next - key_base;
        if local_count == LINEAR_KEYS {
            for index in key_base..next {
                let entry = workspace.keys[index];
                let Some(bucket) = key_buckets(entry.hash, workspace.key_index.len())
                    .find(|&bucket| workspace.key_index[bucket].is_none())
                else {
                    break;
                };
                workspace.index_key(index, bucket);
            }
        }

        let key = workspace.string_scratch.as_slice();
        let duplicate = || ReadError::Document {
            code: "duplicate_key",
            offset: quote_offset,
        };
        let mut vacant = None;
        if local_count >= LINEAR_KEYS && workspace.keys[next - 1].bucket.is_some() {
            for bucket in key_buckets(hash, workspace.key_index.len()) {
                let Some(entry) = workspace.key_index[bucket] else {
                    vacant = Some(bucket);
                    break;
                };
                let index = usize::from(entry.get()) - 1;
                if index >= key_base
                    && workspace.keys[index].matches(&workspace.key_storage, hash, key)
                {
                    return Err(duplicate());
                }
            }
        } else if workspace.keys[key_base..]
            .iter()
            .rev()
            .any(|entry| entry.matches(&workspace.key_storage, hash, key))
        {
            // Small objects stay linear. A saturated table also stays linear
            // for the rest of this object, including entries never indexed.
            return Err(duplicate());
        }
        let start = workspace.key_storage.len();
        let end = start
            .checked_add(key.len())
            .ok_or(ReadError::CountOverflow)?;
        if end > MAX_RECORD_BYTES {
            return Err(ReadError::Limit {
                name: "max_record_bytes",
                value: MAX_RECORD_BYTES,
            });
        }
        workspace.key_storage.extend_from_slice(key);
        workspace.keys.push(KeyEntry {
            hash,
            start: start as u32,
            len: key.len() as u32,
            bucket: None,
        });
        if let Some(bucket) = vacant {
            workspace.index_key(next, bucket);
        }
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

    pub fn syntax_error(&self) -> ReadError {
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

#[inline]
pub fn simple_escape(byte: u8) -> Option<u8> {
    match byte {
        b'"' | b'\\' | b'/' => Some(byte),
        b'b' => Some(0x08),
        b'f' => Some(0x0c),
        b'n' => Some(b'\n'),
        b'r' => Some(b'\r'),
        b't' => Some(b'\t'),
        _ => None,
    }
}

#[inline]
fn plain_output_prefix(bytes: &[u8]) -> (usize, u64) {
    let mut seen = 0;
    let mut width = 0;
    for chunk in bytes.as_chunks::<8>().0 {
        // Little-endian lanes let trailing_zeros locate the first special byte
        // in source order. Subtraction borrows can mark later lanes only.
        let word = u64::from_le_bytes(*chunk);
        let marks = |word: u64| word.wrapping_sub(BYTE_ONES) & !word & BYTE_HIGH_BITS;
        let mask = marks(word ^ u64::from_le_bytes([b'"'; 8]))
            | marks(word ^ u64::from_le_bytes([b'\\'; 8]))
            | marks(word & 0xe0e0_e0e0_e0e0_e0e0);
        if mask != 0 {
            // Include high bits only before the first marked lane. Its bit
            // is the lowest set bit because lanes are in little-endian order.
            let before = (mask & mask.wrapping_neg()).wrapping_sub(1);
            return (
                width + mask.trailing_zeros() as usize / 8,
                seen | (word & before),
            );
        }
        seen |= word;
        width += 8;
    }
    (width, seen)
}

#[inline]
fn plain_string_blocks(bytes: &[u8]) -> (usize, u64) {
    const CONTROL_MASK: u64 = 0xe0e0_e0e0_e0e0_e0e0;

    let (chunks, _) = bytes.as_chunks::<8>();
    let mut width = 0;
    let mut seen = 0;
    for chunk in chunks {
        // The scalar scan resumes at the first block with a quote, escape, or control byte.
        let has_zero_byte = |word: u64| word.wrapping_sub(BYTE_ONES) & !word & BYTE_HIGH_BITS != 0;
        let word = u64::from_ne_bytes(*chunk);
        if has_zero_byte(word ^ u64::from_ne_bytes([b'"'; 8]))
            || has_zero_byte(word ^ u64::from_ne_bytes([b'\\'; 8]))
            || has_zero_byte(word & CONTROL_MASK)
        {
            break;
        }
        seen |= word;
        width += chunk.len();
    }
    (width, seen)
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
    fn paired_field_checkpoints_poll_at_the_same_event_as_scalar_checks() {
        for (initial, expected) in [(4093, 4095), (4094, 0), (4095, 1)] {
            let mut polls = 0;
            let mut reader = JsonReader::with_checkpoint(b"", || {
                polls += 1;
                true
            });
            reader.events = initial;
            assert!(reader.checkpoint_field_and_value().is_ok());
            assert_eq!(reader.events, expected);
            assert_eq!(polls, usize::from(initial >= 4094));
        }
        let mut reader = JsonReader::with_checkpoint(b"", || false);
        reader.events = 4095;
        assert!(matches!(
            reader.checkpoint_field_and_value(),
            Err(ReadError::Interrupted)
        ));
        assert_eq!(reader.events, 0);
    }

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
    fn borrowed_string_matches_scalar_validation_for_every_octet() {
        for prefix_len in 0..=STRING_BORROW_LOOKAHEAD {
            for byte in 0..=u8::MAX {
                let mut source = vec![b'a'; prefix_len + 1];
                source[0] = b'"';
                source.extend([byte, b'z', b'"', b',', 0xff]);
                let tail = &source[1..];
                let end = tail
                    .iter()
                    .position(|&value| matches!(value, 0..=0x1f | b'\\' | b'"'));
                let expected = end
                    .filter(|&end| tail[end] == b'"')
                    .and_then(|end| std::str::from_utf8(&tail[..end]).ok());
                let mut reader = JsonReader::new(&source);
                reader.record_start = Some(0);
                assert_eq!(
                    reader.try_borrow_string(),
                    expected,
                    "prefix length {prefix_len}, byte {byte:#04x}"
                );
                assert_eq!(reader.cursor(), expected.map_or(0, |text| text.len() + 2));

                let mut reader = JsonReader::new(&source);
                reader.record_start = Some(0);
                let decoded = reader.try_decode_plain(false, |bytes| {
                    Ok::<_, std::convert::Infallible>(
                        std::str::from_utf8(bytes).ok().map(str::to_owned),
                    )
                });
                assert_eq!(decoded.as_ref().map(|text| text.as_deref()), Ok(expected));
                assert_eq!(reader.cursor(), expected.map_or(0, |text| text.len() + 2));
            }
        }
    }

    #[test]
    fn short_decimal_checks_lexeme_and_record_boundary_before_advancing() {
        for input in [
            &b"01.2,"[..],
            b"1.,",
            b".2,",
            b"1.2e0,",
            b"1.2x",
            b"1.2",
            b"123456789.2,",
            b"1.12345,",
            b"-",
        ] {
            let mut reader = JsonReader::new(input);
            reader.record_start = Some(0);
            assert_eq!(reader.try_short_decimal(), None);
            assert_eq!(reader.cursor(), 0);
        }

        for (remaining, expected) in [(3, None), (4, Some((-0.0f64).to_bits()))] {
            let start = MAX_RECORD_BYTES - remaining;
            let mut input = vec![b' '; start];
            input.extend(b"-0.0]");
            let mut reader = JsonReader::new(&input);
            reader.record_start = Some(0);
            reader.cursor = start;
            assert_eq!(reader.try_short_decimal().map(f64::to_bits), expected);
            assert_eq!(
                reader.cursor(),
                if expected.is_some() {
                    MAX_RECORD_BYTES
                } else {
                    start
                }
            );
        }
    }

    #[test]
    fn decoded_duplicate_keys_are_rejected_by_the_reader() -> Result<(), ReadError> {
        let bytes = br#"[{"a":0,"\u0061":1}]"#;
        let mut reader = JsonReader::new(bytes);
        let mut workspace = ReaderWorkspace::try_new().map_err(|_| ReadError::CountOverflow)?;
        assert!(reader.begin_document()?);
        assert!(matches!(
            reader.begin_record(&mut workspace, 0, None)?,
            RecordKind::Object
        ));
        let (key_base, empty) = reader.begin_object(&mut workspace, 1)?;
        assert!(!empty);
        reader.read_object_key(&mut workspace, key_base)?;
        reader.require_colon()?;
        reader.skip_value(&mut workspace, 2)?;
        assert!(!reader.finish_object_member(&mut workspace)?);
        assert!(matches!(
            reader.read_object_key(&mut workspace, key_base),
            Err(ReadError::Document {
                code: "duplicate_key",
                offset: 8
            })
        ));
        Ok(())
    }

    #[test]
    fn replay_retains_authoritative_member_count_and_open_keys() -> Result<(), ReadError> {
        let bytes = br#"[{"first":{"x":0},"\u0066irst":1}]"#;
        let mut reader = JsonReader::new(bytes);
        let mut workspace = ReaderWorkspace::try_new().map_err(|_| ReadError::CountOverflow)?;
        assert!(reader.begin_document()?);
        reader.begin_record(&mut workspace, 0, None)?;
        let (keys, empty) = reader.begin_object(&mut workspace, 1)?;
        assert!(!empty);
        reader.read_object_key(&mut workspace, keys)?;
        reader.require_colon()?;
        let start = reader.cursor();
        reader.skip_value(&mut workspace, 2)?;
        let end = reader.cursor();
        assert_eq!(reader.members, 2);

        let saved = reader.begin_replay(start);
        reader.skip_value(&mut workspace, 2)?;
        assert_eq!(reader.cursor(), end);
        reader.resume(saved);
        assert_eq!(reader.members, 2);
        assert!(!reader.finish_object_member(&mut workspace)?);
        assert!(matches!(
            reader.read_object_key(&mut workspace, keys),
            Err(ReadError::Document {
                code: "duplicate_key",
                offset: 18
            })
        ));
        Ok(())
    }

    #[test]
    fn indexed_keys_compare_decoded_bytes_and_restore_ancestor_buckets() -> Result<(), ReadError> {
        let mut workspace = ReaderWorkspace::try_new().map_err(|_| ReadError::CountOverflow)?;
        let hash = (KEY_BUCKETS - 1) as u64;
        for key in b'a'..=b't' {
            workspace.string_scratch.clear();
            workspace.string_scratch.push(key);
            JsonReader::<fn() -> bool>::track_key(&mut workspace, 0, hash, 0)?;
        }
        let parent_keys = workspace.keys.len();
        let parent_bytes = workspace.key_storage.len();
        for key in b'a'..=b't' {
            workspace.string_scratch.clear();
            workspace.string_scratch.push(key);
            JsonReader::<fn() -> bool>::track_key(&mut workspace, parent_keys, hash, 0)?;
        }
        assert!(matches!(
            JsonReader::<fn() -> bool>::track_key(&mut workspace, parent_keys, hash, 1),
            Err(ReadError::Document {
                code: "duplicate_key",
                offset: 1
            })
        ));
        workspace.truncate_keys(parent_keys, parent_bytes);
        assert!(matches!(
            JsonReader::<fn() -> bool>::track_key(&mut workspace, 0, hash, 2),
            Err(ReadError::Document {
                code: "duplicate_key",
                offset: 2
            })
        ));
        workspace.begin_row();
        assert!(workspace.key_index.iter().all(Option::is_none));
        Ok(())
    }

    #[test]
    fn saturated_key_index_still_checks_unindexed_keys() -> Result<(), ReadError> {
        let mut workspace = ReaderWorkspace::try_new().map_err(|_| ReadError::CountOverflow)?;
        // Legal input cannot fill the production table. Use two buckets here
        // to exercise the fallback with both indexed and unindexed entries.
        workspace.key_index.truncate(2);
        for key in b'a'..=b't' {
            workspace.string_scratch.clear();
            workspace.string_scratch.push(key);
            JsonReader::<fn() -> bool>::track_key(&mut workspace, 0, 1, 0)?;
        }
        for key in [b'a', b't'] {
            workspace.string_scratch.clear();
            workspace.string_scratch.push(key);
            assert!(matches!(
                JsonReader::<fn() -> bool>::track_key(&mut workspace, 0, 1, 2),
                Err(ReadError::Document {
                    code: "duplicate_key",
                    offset: 2
                })
            ));
        }
        workspace.begin_row();
        assert!(workspace.key_index.iter().all(Option::is_none));
        Ok(())
    }
}
