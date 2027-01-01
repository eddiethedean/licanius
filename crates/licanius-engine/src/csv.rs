//! Incremental UTF-8 CSV framing and row-local validation. A pass keeps the
//! original record alive until the consumer has decided whether to forward it.
mod import;
use crate::{
    ErrorCode, FailureCounts, PatternScratch, ScalarType,
    exact_rules::ExactRules,
    predicate::{Operand, Scope},
    scalar_conversion::parse_text_value,
    scalar_rules::ScalarRules,
    schema::CompiledField,
    stream::{Detail, StreamError, Totals},
    text_conversion::{parse_host, parse_predicate},
};
pub use import::{Column, Import, Suggestion, sniff};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Error {
    Document(&'static str, u64),
    Limit(&'static str, usize),
    Overflow,
    Memory,
    Invalid,
}
impl From<StreamError> for Error {
    fn from(value: StreamError) -> Self {
        match value {
            StreamError::Memory => Self::Memory,
            StreamError::Overflow => Self::Overflow,
        }
    }
}
type Result<T> = std::result::Result<T, Error>;

fn buffer<T>(n: usize) -> Result<Vec<T>> {
    let mut v = Vec::new();
    v.try_reserve_exact(n).map_err(|_| Error::Memory)?;
    Ok(v)
}

#[derive(Clone, Copy)]
pub struct Limits {
    pub record: usize,
    pub fields: usize,
    pub rows: Option<usize>,
    pub chunk: usize,
    pub cap: usize,
    pub summary: bool,
    pub filter: bool,
}

impl Limits {
    pub fn workspace(self, width: usize, states: usize) -> Result<usize> {
        if self.fields == 0 || self.record == 0 || self.chunk == 0 || width == 0 {
            return Err(Error::Invalid);
        }
        // Two record buffers, a bounded header/name index in the host,
        // input window, output window plus one complete record, counters,
        // live converted fields, pattern execution and predicate stack.
        // Fixed overhead includes the bounded report-only failure cache.
        let mut total = 16384usize;
        for (count, bytes) in [
            (self.record, if self.filter { 11 } else { 9 }),
            (self.chunk, if self.filter { 3 } else { 1 }),
            (self.fields, size_of::<Cell>() + 384),
            (width, size_of::<Slot>() + 128),
            (self.cap, size_of::<Detail>() + 512),
            (
                usize::from(self.summary),
                FailureCounts::required_bytes(width, true).map_err(|_| Error::Overflow)?,
            ),
            (
                1,
                PatternScratch::required_bytes(states).ok_or(Error::Overflow)?,
            ),
        ] {
            total = total
                .checked_add(count.checked_mul(bytes).ok_or(Error::Overflow)?)
                .ok_or(Error::Overflow)?;
        }
        Ok(total)
    }
}

#[derive(Default, Clone, Copy, PartialEq)]
enum State {
    #[default]
    Start,
    Plain,
    Quoted,
    Closed,
    Escape,
    EscapedCr,
    Cr,
}

struct Cell {
    start: usize,
    end: usize,
    quoted: bool,
}

#[derive(Clone, Copy)]
pub struct Dialect {
    pub delimiter: u8,
    pub quote: Option<u8>,
    pub escape: Option<u8>,
    pub double_quote: bool,
    pub skip_space: bool,
    pub bare_cr: bool,
    pub bom: bool,
    pub skip_blank: bool,
    pub field_limit: Option<usize>,
}

impl Default for Dialect {
    fn default() -> Self {
        Self {
            delimiter: b',',
            quote: Some(b'"'),
            escape: None,
            double_quote: true,
            skip_space: false,
            bare_cr: false,
            bom: false,
            skip_blank: false,
            field_limit: None,
        }
    }
}

#[derive(Clone, Copy)]
enum PlainByte {
    Data,
    Separator,
    Lf,
    Cr,
    Decode,
}

pub struct Scanner {
    plain: [PlainByte; 256],
    limits: Limits,
    dialect: Dialect,
    field_start: usize,
    tokens: Vec<String>,
    raw: Vec<u8>,
    decoded: Vec<u8>,
    plain_text: String,
    cells: Vec<Cell>,
    state: State,
    start: usize,
    quoted: bool,
    offset: u64,
    complete: bool,
    utf8_left: u8,
    utf8_first: u64,
    comment: Option<u8>,
    in_comment: bool,
    min: u8,
    max: u8,
}

impl Scanner {
    pub fn new(limits: Limits, dialect: Dialect, tokens: Vec<String>) -> Result<Self> {
        let chars = [Some(dialect.delimiter), dialect.quote, dialect.escape];
        for (i, c) in chars.iter().enumerate() {
            if let Some(b) = c
                && (!b.is_ascii()
                    || matches!(b, b'\n' | b'\r')
                    || (dialect.skip_space && *b == b' ')
                    || chars[..i].contains(c))
            {
                return Err(Error::Invalid);
            }
        }
        if dialect.field_limit == Some(0) || limits.fields == 0 || limits.record == 0 {
            return Err(Error::Invalid);
        }
        // The table belongs to the fixed scanner workspace. Any non-ASCII
        // byte or active quoting control requires the incremental decoder.
        let mut plain = [PlainByte::Decode; 256];
        plain[..128].fill(PlainByte::Data);
        plain[dialect.delimiter as usize] = PlainByte::Separator;
        plain[b'\r' as usize] = PlainByte::Cr;
        plain[b'\n' as usize] = PlainByte::Lf;
        for byte in [dialect.quote, dialect.escape].into_iter().flatten() {
            plain[byte as usize] = PlainByte::Decode;
        }
        Ok(Self {
            plain,
            limits,
            dialect,
            field_start: 0,
            tokens,
            raw: buffer(limits.record)?,
            decoded: buffer(limits.record)?,
            plain_text: String::new(),
            cells: buffer(limits.fields)?,
            state: State::Start,
            start: 0,
            quoted: false,
            offset: 0,
            complete: false,
            utf8_left: 0,
            utf8_first: 0,
            comment: None,
            in_comment: false,
            min: 0,
            max: 0,
        })
    }

    pub fn record_limit(&self) -> usize {
        self.limits.record
    }
    pub fn raw(&self) -> &[u8] {
        if self.plain_text.is_empty() {
            &self.raw
        } else {
            self.plain_text.as_bytes()
        }
    }
    pub fn width(&self) -> usize {
        self.cells.len()
    }
    pub fn text_len(&self, i: usize) -> usize {
        let c = &self.cells[i];
        c.end - c.start
    }
    #[inline]
    pub fn text(&self, i: usize) -> &str {
        let c = &self.cells[i];
        if !self.plain_text.is_empty() {
            return &self.plain_text[c.start..c.end];
        }
        std::str::from_utf8(&self.decoded[c.start..c.end]).expect("validated CSV text")
    }
    #[inline]
    pub fn value(&self, i: usize) -> Option<&str> {
        let text = self.text(i);
        (self.cells[i].quoted || !self.tokens.iter().any(|t| t == text)).then_some(text)
    }
    fn close_field(&mut self) {
        self.cells.push(Cell {
            start: self.start,
            end: self.decoded.len(),
            quoted: self.quoted,
        });
        self.start = self.decoded.len();
        self.field_start = self.raw.len();
        self.quoted = false;
        self.state = State::Start;
    }
    fn finish(&mut self) -> bool {
        self.close_field();
        self.complete = true;
        true
    }

    // Validate one scalar incrementally so a later limit, quote or producer
    // error cannot supersede a decisive encoding error in an earlier chunk.
    fn unicode(&mut self, b: u8, at: u64) -> Result<()> {
        if self.utf8_left > 0 {
            if !(self.min..=self.max).contains(&b) {
                return Err(Error::Document("invalid_utf8", self.utf8_first));
            }
            self.utf8_left -= 1;
            self.min = 0x80;
            self.max = 0xbf;
            if at == 2 && self.raw == [0xef, 0xbb, 0xbf] {
                return Err(Error::Document("bom", 0));
            }
        } else {
            self.utf8_first = at;
            (self.utf8_left, self.min, self.max) = match b {
                0xc2..=0xdf => (1, 0x80, 0xbf),
                0xe0 => (2, 0xa0, 0xbf),
                0xed => (2, 0x80, 0x9f),
                0xe1..=0xef => (2, 0x80, 0xbf),
                0xf0 => (3, 0x90, 0xbf),
                0xf4 => (3, 0x80, 0x8f),
                0xf1..=0xf3 => (3, 0x80, 0xbf),
                _ => return Err(Error::Document("invalid_utf8", at)),
            }
        }
        Ok(())
    }

    // A signature can straddle windows. Until it matches, an EF or EF BB
    // prefix may be ordinary data. Keep its bytes in the reserved record.
    fn signature(&mut self, input: &mut &[u8], eof: bool, at_limit: bool) -> Result<bool> {
        const BOM: &[u8] = b"\xef\xbb\xbf";
        while self.raw.len() < 3 {
            let Some((&b, rest)) = input.split_first() else {
                if !eof || self.raw.is_empty() {
                    return Ok(false);
                }
                break;
            };
            if b != BOM[self.raw.len()] {
                break;
            }
            if self.raw.len() == self.limits.record {
                return Err(Error::Limit("max_record_bytes", self.limits.record));
            }
            self.raw.push(b);
            self.offset += 1;
            *input = rest;
        }
        self.dialect.bom = false;
        if self.raw.len() == 3 {
            self.field_start = 3;
        } else if !self.raw.is_empty() {
            if at_limit {
                return Err(Error::Limit("max_rows", 0));
            }
            for i in 0..self.raw.len() {
                self.check_field(i + 1)?;
                let b = self.raw[i];
                self.unicode(b, i as u64)?;
                self.decoded.push(b);
            }
            self.state = State::Plain;
        }
        Ok(true)
    }

    fn check_field(&self, end: usize) -> Result<()> {
        if let Some(n) = self.dialect.field_limit
            && end - self.field_start > n
        {
            return Err(Error::Limit("max_field_bytes", n));
        }
        Ok(())
    }

    // For an entire unquoted ASCII record in this window, index fields in
    // the original bytes. Only stage cells here. A split, special byte or
    // limit leaves consumption and error precedence to the incremental scan.
    fn plain_record(&mut self, input: &[u8]) -> Option<usize> {
        let mut start = 0;
        let window = &input[..input.len().min(self.limits.record)];
        for (end, &b) in window.iter().enumerate() {
            let size = match self.plain[b as usize] {
                PlainByte::Data => continue,
                PlainByte::Separator => None,
                PlainByte::Lf => Some(end + 1),
                PlainByte::Cr if window.get(end + 1) == Some(&b'\n') => Some(end + 2),
                PlainByte::Cr | PlainByte::Decode => return None,
            };
            if self.cells.len() == self.limits.fields {
                return None;
            }
            self.cells.push(Cell {
                start,
                end,
                quoted: false,
            });
            if size.is_some() {
                return size;
            }
            start = end + 1;
        }
        None
    }

    /// Consume at most one record. The caller keeps the unread suffix.
    pub fn advance(&mut self, input: &mut &[u8], eof: bool) -> Result<bool> {
        if self.complete {
            self.complete = false;
            self.in_comment = false;
            if !self.plain_text.is_empty() {
                self.raw = std::mem::take(&mut self.plain_text).into_bytes();
            }
            self.raw.clear();
            self.decoded.clear();
            self.cells.clear();
            self.start = 0;
            self.field_start = 0;
        }
        if self.dialect.bom && !self.signature(input, eof, false)? {
            return Ok(false);
        }
        let d = self.dialect;
        if self.raw.is_empty()
            && (self.comment.is_none() || input.first().copied() != self.comment)
            && !d.skip_space
            && d.field_limit.is_none()
        {
            if let Some(n) = self.plain_record(input) {
                self.offset = self.offset.checked_add(n as u64).ok_or(Error::Overflow)?;
                self.raw.extend_from_slice(&input[..n]);
                *input = &input[n..];
                // Verify UTF-8 once for the complete record, then share
                // that allocation between field access and raw forwarding.
                self.plain_text = String::from_utf8(std::mem::take(&mut self.raw))
                    .expect("plain_record accepted only ASCII");
                self.complete = true;
                return Ok(true);
            }
            self.cells.clear();
        }
        while let Some((&b, rest)) = input.split_first() {
            if self.state == State::Cr && d.bare_cr && b != b'\n' {
                return Ok(self.finish());
            }
            if self.raw.len() == self.limits.record {
                return Err(Error::Limit("max_record_bytes", self.limits.record));
            }
            *input = rest;
            let at = self.offset;
            self.offset = at.checked_add(1).ok_or(Error::Overflow)?;
            self.raw.push(b);
            if self.state == State::Cr {
                return if b == b'\n' {
                    Ok(self.finish())
                } else {
                    Err(Error::Document("bare_cr", at - 1))
                };
            }
            if self.comment.is_some() {
                if self.field_start + 1 == self.raw.len()
                    && self.cells.is_empty()
                    && self.comment == Some(b)
                {
                    self.in_comment = true;
                }
                if self.in_comment {
                    if b >= 128 || self.utf8_left != 0 {
                        self.unicode(b, at)?;
                    }
                    if b == b'\n' {
                        return Ok(self.finish());
                    }
                    if b == b'\r' {
                        self.state = State::Cr;
                    }
                    continue;
                }
            }
            if self.state == State::EscapedCr {
                self.state = if self.quoted {
                    State::Quoted
                } else {
                    State::Plain
                };
                if b == b'\n' {
                    self.check_field(self.raw.len())?;
                    self.decoded.push(b);
                    continue;
                }
            }
            if matches!(self.state, State::Quoted | State::Escape)
                || (b != d.delimiter && !matches!(b, b'\r' | b'\n'))
            {
                self.check_field(self.raw.len())?;
            }
            if b >= 128 || self.utf8_left != 0 {
                self.unicode(b, at)?;
            }
            if self.state == State::Escape {
                self.decoded.push(b);
                self.state = if b == b'\r' {
                    State::EscapedCr
                } else if self.quoted {
                    State::Quoted
                } else {
                    State::Plain
                };
            } else if d.escape == Some(b) && self.state != State::Closed {
                self.state = State::Escape;
            } else if self.state == State::Quoted {
                if d.quote == Some(b) {
                    self.state = State::Closed;
                } else {
                    self.decoded.push(b);
                }
            } else if b == d.delimiter {
                if self.cells.len() + 1 >= self.limits.fields {
                    return Err(Error::Limit("max_fields", self.limits.fields));
                }
                self.close_field();
            } else if b == b'\n' {
                return Ok(self.finish());
            } else if b == b'\r' {
                self.state = State::Cr;
            } else if d.quote == Some(b) {
                match self.state {
                    State::Start => self.quoted = true,
                    State::Closed if d.double_quote => self.decoded.push(b),
                    _ => return Err(Error::Document("unexpected_quote", at)),
                }
                self.state = State::Quoted;
            } else if self.state == State::Closed {
                return Err(Error::Document("after_quote", at));
            } else if !(self.state == State::Start && d.skip_space && b == b' ') {
                self.state = State::Plain;
                self.decoded.push(b);
            }
        }
        if !eof
            || self.raw.is_empty()
            || (self.offset == 3
                && self.raw.len() == 3
                && self.field_start == 3
                && self.cells.is_empty())
        {
            return Ok(false);
        }
        if self.utf8_left != 0 {
            return Err(Error::Document("invalid_utf8", self.utf8_first));
        }
        match self.state {
            State::Cr if !d.bare_cr => Err(Error::Document("bare_cr", self.offset - 1)),
            State::Escape => Err(Error::Document("dangling_escape", self.offset - 1)),
            State::Quoted | State::EscapedCr if self.quoted => {
                Err(Error::Document("unclosed_quote", self.offset))
            }
            _ => Ok(self.finish()),
        }
    }
}

struct Slot {
    value: Operand<usize>,
    code: Option<ErrorCode>,
}

// One short failed conversion or constraint check per column, held
// only while validating one input window with a single immutable schema.
// Compare the entire spelling, never a hash or a truncated prefix.
struct FailedToken {
    bytes: [u8; 16],
    len: u8,
    code: ErrorCode,
}

// Keep the stack table within 2 KiB of the fixed 16 KiB pass allowance.
const WINDOW_FIELDS: usize = 32;

struct WindowField<'a, P, R> {
    index: usize,
    position: usize,
    ty: ScalarType,
    field: CompiledField<'a, P, R>,
    failed: Option<FailedToken>,
}
const _: () =
    assert!(size_of::<[Option<WindowField<'_, ScalarType, ScalarRules>>; WINDOW_FIELDS]>() <= 2048);

#[inline]
fn converted_scalar<P: Copy + Into<ScalarType>, R: AsRef<ScalarRules>>(
    text: &str,
    ty: ScalarType,
    field: CompiledField<'_, P, R>,
) -> (Operand<usize>, Option<ErrorCode>) {
    match parse_text_value(text, ty) {
        Ok(value) => {
            let code = field.check_scalar(value);
            (Operand::scalar(code, value), code)
        }
        Err(code) => (Operand::Unavailable, Some(code)),
    }
}

impl FailedToken {
    fn new(text: &str, code: ErrorCode) -> Option<Self> {
        let mut bytes = [0; 16];
        bytes
            .get_mut(..text.len())?
            .copy_from_slice(text.as_bytes());
        Some(Self {
            bytes,
            len: text.len() as u8,
            code,
        })
    }

    fn matches(&self, text: &str) -> bool {
        self.bytes[..self.len as usize] == *text.as_bytes()
    }
}

pub struct Pass {
    pub scan: Scanner,
    pub totals: Totals,
    pub blanks: u64,
    pub comments: u64,
    pub skipped_header: u64,
    pub processed: u64,
    pub had_bom: bool,
    pub import: Import,
    pattern: PatternScratch,
    slots: Vec<Slot>,
    pub indices: Vec<usize>,
    width: usize,
    coerce: bool,
}

impl Pass {
    pub fn new(scan: Scanner, width: usize, states: usize, coerce: bool) -> Result<Self> {
        let l = scan.limits;
        Ok(Self {
            scan,
            blanks: 0,
            comments: 0,
            skipped_header: 0,
            processed: 0,
            had_bom: false,
            import: Import::default(),
            totals: Totals::new(width, l.cap, l.summary)?,
            pattern: PatternScratch::try_new(states).map_err(|_| Error::Memory)?,
            slots: buffer(width)?,
            indices: buffer(width)?,
            width: 0,
            coerce,
        })
    }
    pub fn bind(&mut self, indices: Vec<usize>, width: usize) -> Result<()> {
        if indices.len() != self.totals.width
            || indices.iter().any(|i| *i >= width)
            || width > self.scan.limits.fields
        {
            return Err(Error::Invalid);
        }
        for c in &mut self.import.columns {
            c.position = *indices.get(c.field).ok_or(Error::Invalid)?;
        }
        self.import.columns.sort_unstable_by_key(|c| c.position);
        self.indices = indices;
        self.width = width;
        Ok(())
    }
    pub fn needs_header(&self) -> bool {
        self.width == 0
    }
    pub fn at_limit(&self) -> bool {
        self.import.skip == 0
            && !self.needs_header()
            && self
                .scan
                .limits
                .rows
                .is_some_and(|n| self.totals.rows >= n as u64)
    }
    pub fn advance(&mut self, input: &mut &[u8], eof: bool) -> Result<bool> {
        loop {
            if self.at_limit() {
                if self.scan.dialect.bom && !self.scan.signature(input, eof, true)? {
                    return Ok(false);
                }
                if !input.is_empty() {
                    return Err(Error::Limit("max_rows", self.scan.limits.rows.unwrap()));
                }
            }
            let ready = self.advance_record(input, eof)?;
            if !ready
                && eof
                && (self.import.skip > 0 || self.import.after > 0 && !self.needs_header())
            {
                return Err(Error::Document("short_preamble", self.scan.offset));
            }
            if !ready && eof && self.needs_header() {
                return Err(Error::Document("missing_header", 0));
            }
            if !ready {
                return Ok(false);
            }
            self.processed = self.scan.offset;
            if self.processed == self.scan.raw().len() as u64
                && self.scan.raw().starts_with(b"\xef\xbb\xbf")
            {
                self.had_bom = true;
            }
            if self.import.skip > 0 || (self.needs_header() && self.scan.in_comment) {
                if !self.scan.in_comment {
                    self.import.skip -= 1;
                }
                continue;
            }
            if self.needs_header() {
                return Ok(true);
            }
            if self.scan.in_comment || self.import.after > 0 {
                if self.scan.in_comment {
                    self.comments += 1;
                } else {
                    self.import.after -= 1;
                    self.skipped_header += 1;
                }
                self.totals.commit(self.totals.count)?;
                continue;
            }
            if self.scan.dialect.skip_blank && matches!(self.record(), b"\n" | b"\r" | b"\r\n") {
                self.totals.commit(self.totals.count)?;
                self.blanks = self.blanks.checked_add(1).ok_or(Error::Overflow)?;
                continue;
            }
            if !self.import.trim.is_empty() || !self.import.columns.is_empty() {
                self.prepare_values();
            }
            return Ok(true);
        }
    }
    pub fn extra(&self) -> bool {
        self.scan.width() > self.width
    }
    pub fn values(&self) -> impl Iterator<Item = Operand<usize>> + '_ {
        self.slots.iter().map(|s| s.value)
    }

    /// Drain a bound report-only window. The caller supplies the same
    /// immutable field and exact-rule tables for the entire window.
    pub fn validate_window<'a, P: Copy + Into<ScalarType> + 'a, R: AsRef<ScalarRules> + 'a>(
        &mut self,
        input: &mut &[u8],
        eof: bool,
        field: impl Fn(usize) -> Option<CompiledField<'a, P, R>>,
        exact: impl Fn(usize) -> Option<&'a ExactRules>,
        scope: Option<&Scope>,
    ) -> Result<()> {
        if self.needs_header() {
            return Err(Error::Invalid);
        }
        // Hoist schema lookups out of the hot loop for flat, converted
        // columns. Complex settings, wider schemas and ragged records use
        // the ordinary row checker, with the same scanner and totals.
        // Avoid rebuilding the table for tiny producer chunks and EOF.
        let simple = input.len() >= 256
            && self.coerce
            && scope.is_none()
            && self.scan.tokens.is_empty()
            && self.import.columns.is_empty()
            && self.indices.len() <= WINDOW_FIELDS
            && (0..self.indices.len()).all(|i| exact(i).is_none());
        if !simple {
            while self.advance(input, eof)? {
                self.validate_only(&field, &exact, scope)?;
            }
            return Ok(());
        }
        let mut checks = [const { None }; WINDOW_FIELDS];
        let mut count = 0;
        for (index, &position) in self.indices.iter().enumerate() {
            let f = field(index).ok_or(Error::Invalid)?;
            let ty = f.spec().primitive.into();
            if ty == ScalarType::Utf8 && f.scalar_rules().is_none() {
                continue;
            }
            checks[count] = Some(WindowField {
                index,
                position,
                ty,
                field: f,
                failed: None,
            });
            count += 1;
        }
        let checks = &mut checks[..count];
        while self.advance(input, eof)? {
            if self.scan.width() != self.width {
                self.validate_only(&field, &exact, scope)?;
                continue;
            }
            let previous = self.totals.count;
            self.totals.local.clear();
            self.slots.clear();
            for c in checks.iter_mut().flatten() {
                let text = self.scan.text(c.position);
                let code = if let Some(last) = &c.failed
                    && last.matches(text)
                {
                    Some(last.code)
                } else if c.ty == ScalarType::Utf8 {
                    c.field
                        .scalar_rules()
                        .expect("constrained text")
                        .as_ref()
                        .check_text(text, &mut self.pattern)
                        .map_err(|_| Error::Memory)?
                } else {
                    converted_scalar(text, c.ty, c.field).1
                };
                if let Some(code) = code {
                    // Keep the first short failure. Do not keep rewriting
                    // the cache when every bad token is different.
                    if c.failed.is_none() {
                        c.failed = FailedToken::new(text, code);
                    }
                    self.totals.finding(Some(c.index), code, None)?;
                }
            }
            self.totals.commit(previous)?;
        }
        Ok(())
    }

    /// Without a projection or row predicates there is no need to retain
    /// operands. Emit diagnostics directly in schema order in that case.
    pub fn validate_only<'a, P: Copy + Into<ScalarType> + 'a, R: AsRef<ScalarRules> + 'a>(
        &mut self,
        field: impl Fn(usize) -> Option<CompiledField<'a, P, R>>,
        exact: impl Fn(usize) -> Option<&'a ExactRules>,
        scope: Option<&Scope>,
    ) -> Result<bool> {
        if scope.is_some() {
            self.validate(field, exact, scope)
        } else {
            self.check::<false, _, _>(field, exact, None)
        }
    }

    pub fn validate<'a, P: Copy + Into<ScalarType> + 'a, R: AsRef<ScalarRules> + 'a>(
        &mut self,
        field: impl Fn(usize) -> Option<CompiledField<'a, P, R>>,
        exact: impl Fn(usize) -> Option<&'a ExactRules>,
        scope: Option<&Scope>,
    ) -> Result<bool> {
        self.check::<true, _, _>(field, exact, scope)
    }

    fn check<'a, const STAGE: bool, P: Copy + Into<ScalarType> + 'a, R: AsRef<ScalarRules> + 'a>(
        &mut self,
        field: impl Fn(usize) -> Option<CompiledField<'a, P, R>>,
        exact: impl Fn(usize) -> Option<&'a ExactRules>,
        scope: Option<&Scope>,
    ) -> Result<bool> {
        let previous = self.totals.count;
        self.totals.local.clear();
        self.slots.clear();
        for (i, &pos) in self.indices.iter().enumerate() {
            let f = field(i).ok_or(Error::Invalid)?;
            let ty = f.spec().primitive.into();
            let (value, code) = if pos >= self.scan.width() {
                (Operand::Unavailable, Some(ErrorCode::MissingField))
            } else if ty == ScalarType::Utf8
                && f.scalar_rules().is_none()
                && self.scan.tokens.is_empty()
                && self.import.columns.is_empty()
            {
                // Syntax and UTF-8 were checked during scanning. No null
                // token or constraint can depend on this field's content.
                (Operand::Text(pos), None)
            } else if let Some(text) = Self::lookup(&self.scan, &self.import, pos) {
                if ty == ScalarType::Utf8 {
                    let code = match f.scalar_rules() {
                        Some(r) => r
                            .as_ref()
                            .check_text(text, &mut self.pattern)
                            .map_err(|_| Error::Memory)?,
                        None => None,
                    };
                    (Operand::Text(pos), code)
                } else if !self.coerce {
                    (Operand::Unavailable, Some(ErrorCode::TypeMismatch))
                } else if let Some(rules) = exact(i) {
                    let code = parse_host(text, rules).err();
                    let value = if scope.is_some() {
                        parse_predicate(text, rules, true)
                            .map(|v| Operand::Exact(v.into()))
                            .unwrap_or(Operand::Unavailable)
                    } else {
                        Operand::Text(pos)
                    };
                    (value, code)
                } else {
                    converted_scalar(text, ty, f)
                }
            } else if f.spec().nullable {
                (Operand::Null, None)
            } else {
                (Operand::Unavailable, Some(ErrorCode::NullNotAllowed))
            };
            if STAGE {
                self.slots.push(Slot { value, code });
            } else if let Some(code) = code {
                self.totals.finding(Some(i), code, None)?;
            }
        }
        if let Some(scope) = scope {
            let operand = |index: usize| {
                self.slots
                    .get(scope.references()[index].leaf)
                    .map(|slot| slot.value)
                    .ok_or(Error::Invalid)
            };
            scope.evaluate(
                |op, l, r| {
                    operand(l)?.compare(operand(r)?, op, |a, b| {
                        Ok(self.scan.text(a).cmp(self.scan.text(b)))
                    })
                },
                |id, code| {
                    self.totals
                        .finding(None, code, Some(id))
                        .map_err(Error::from)
                },
            )?;
        }
        if STAGE {
            for (i, slot) in self.slots.iter().enumerate() {
                if let Some(code) = slot.code {
                    self.totals.finding(Some(i), code, None)?;
                }
            }
        }
        if self.extra() {
            self.totals.finding(None, ErrorCode::ExtraField, None)?;
        }
        self.totals.commit(previous).map_err(Into::into)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{
        numeric::{Bound, BoundValue, ScalarValue},
        schema::{FieldSpec, ScalarSchema},
    };

    fn orders() -> ScalarSchema {
        let fields = [
            ("order_id", None),
            ("quantity", Some(1)),
            ("price_cents", Some(0)),
        ]
        .into_iter()
        .map(|(name, lower)| FieldSpec {
            name: name.into(),
            primitive: ScalarType::Int64,
            nullable: false,
            lower: lower.map(|n| Bound {
                value: BoundValue::Signed(n),
                inclusive: true,
            }),
            upper: None,
            rules: Default::default(),
        })
        .collect();
        ScalarSchema::compile(fields, vec![None, None, None]).unwrap()
    }

    fn assert_orders(t: &Totals, accepted: &[u64], cap: usize) {
        assert_eq!(accepted, [0, 2]);
        assert_eq!((t.rows, t.skipped, t.count), (4, 2, 3));
        let expected = [(1, Some(1)), (1, Some(2)), (3, Some(1))];
        assert_eq!(
            t.details
                .iter()
                .map(|d| (d.row, d.field))
                .collect::<Vec<_>>(),
            &expected[..cap]
        );
        assert_eq!(
            t.summary().collect::<Vec<_>>(),
            [
                (Some(1), ErrorCode::LowerBound, 2),
                (Some(2), ErrorCode::LowerBound, 1),
            ]
        );
    }

    #[test]
    fn predicate_null_requires_a_nullable_field() {
        for nullable in [false, true] {
            let mut fields = orders().fields()[..2].to_vec();
            fields[0].nullable = nullable;
            let model = ScalarSchema::compile(fields, vec![None, None]).unwrap();
            let predicates = crate::predicate::Plan::compile(
                None,
                |name| {
                    model
                        .field_index(name)
                        .map(|i| (i, model.fields()[i].nullable))
                },
                |_, _, _| Ok(()),
                vec![(
                    "ordered",
                    vec![],
                    true,
                    vec![(3, 0, vec!["order_id"], vec!["quantity"])],
                )],
            )
            .unwrap();
            let limits = Limits {
                chunk: 8,
                record: 8,
                fields: 2,
                rows: None,
                cap: 1,
                summary: true,
                filter: true,
            };
            let scanner = Scanner::new(limits, Dialect::default(), vec!["NA".into()]).unwrap();
            let mut pass = Pass::new(scanner, 2, 0, true).unwrap();
            pass.bind(vec![0, 1], 2).unwrap();
            assert!(pass.advance(&mut &b"NA,2\n"[..], false).unwrap());
            assert!(
                !pass
                    .validate(|i| model.field(i), |_| None, Some(predicates.row()))
                    .unwrap()
            );
            assert_eq!((pass.totals.count, pass.totals.skipped), (1, 1));
            let expected = if nullable {
                (None, ErrorCode::PredicateNull)
            } else {
                (Some(0), ErrorCode::NullNotAllowed)
            };
            let detail = &pass.totals.details[0];
            assert_eq!((detail.field, detail.code), expected);
            assert_eq!(
                pass.totals.summary().collect::<Vec<_>>(),
                [(expected.0, expected.1, 1)]
            );
        }
    }

    #[test]
    fn typed_batches_and_csv_admit_the_same_rows() {
        let model = orders();
        let typed = [[1, 2, 100], [2, 0, -1], [3, 1, 0], [4, 0, 25]];
        let data = b"1,\"2\",100\r\n2,0,-1\r\n3,1,0\r\n4,0,25";
        for cap in [0, 1, 3] {
            for batch in [1, 3, 4] {
                let mut totals = Totals::new(3, cap, true).unwrap();
                let mut accepted = Vec::new();
                for rows in typed.chunks(batch) {
                    for row in rows {
                        let before = totals.count;
                        for (i, field) in model.compiled_fields().enumerate() {
                            if let Some(code) = field.check_scalar(ScalarValue::Signed(row[i])) {
                                totals.finding(Some(i), code, None).unwrap();
                            }
                        }
                        if totals.commit(before).unwrap() {
                            accepted.push(totals.rows - 1);
                        }
                    }
                }
                assert_orders(&totals, &accepted, cap);
            }
            for chunk in 1..=data.len() {
                let limits = Limits {
                    chunk,
                    record: 16,
                    fields: 3,
                    rows: Some(4),
                    cap,
                    summary: true,
                    filter: true,
                };
                let scanner = Scanner::new(limits, Dialect::default(), vec![]).unwrap();
                let mut pass = Pass::new(scanner, 3, 0, true).unwrap();
                pass.bind(vec![0, 1, 2], 3).unwrap();
                let mut accepted = Vec::new();
                for mut bytes in data.chunks(chunk).chain([&[][..]]) {
                    let eof = bytes.is_empty();
                    while pass.advance(&mut bytes, eof).unwrap() {
                        if pass.validate(|i| model.field(i), |_| None, None).unwrap() {
                            accepted.push(pass.totals.rows - 1);
                        }
                    }
                }
                assert_orders(&pass.totals, &accepted, cap);
            }
        }
    }
}
