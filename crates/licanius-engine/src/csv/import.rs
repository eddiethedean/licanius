//! Optional CSV lexical rules. Keep the canonical scalar parser authoritative.
use super::{Dialect, Error, Limits, Pass, Result, Scanner, buffer};

#[derive(Default)]
pub struct Import {
    pub comment: Option<u8>,
    pub skip: usize,
    pub after: usize,
    pub preamble: usize,
    pub trim: String,
    pub columns: Vec<Column>,
}

pub struct Column {
    pub(super) field: usize,
    pub(super) position: usize,
    nulls: Option<Vec<String>>,
    format: Format,
    converted: String,
    null: bool,
}

enum Format {
    Text,
    Boolean(Vec<String>, Vec<String>),
    Number(u8, Option<u8>),
    Temporal(String),
}

impl Column {
    pub fn new(
        field: usize,
        nulls: Option<Vec<String>>,
        yes: Vec<String>,
        no: Vec<String>,
        point: Option<u8>,
        group: Option<u8>,
        pattern: Option<String>,
    ) -> Result<Self> {
        let format = if !yes.is_empty() || !no.is_empty() {
            if yes.is_empty()
                || no.is_empty()
                || point.is_some()
                || group.is_some()
                || pattern.is_some()
                || yes.iter().any(|s| no.contains(s))
            {
                return Err(Error::Invalid);
            }
            Format::Boolean(yes, no)
        } else if let Some(pattern) = pattern {
            if point.is_some()
                || group.is_some()
                || !matches!(
                    pattern.get(..10),
                    Some("YYYY-MM-DD" | "DD/MM/YYYY" | "MM/DD/YYYY")
                )
            {
                return Err(Error::Invalid);
            }
            Format::Temporal(pattern)
        } else if let Some(ch) = point {
            if !matches!(ch, b',' | b'.')
                || group == Some(ch)
                || group.is_some_and(|g| !matches!(g, b',' | b'.' | b' ' | b'\'' | b'_'))
            {
                return Err(Error::Invalid);
            }
            Format::Number(ch, group)
        } else {
            if group.is_some() {
                return Err(Error::Invalid);
            }
            Format::Text
        };
        Ok(Self {
            field,
            position: 0,
            nulls,
            format,
            converted: String::from_utf8(buffer(128)?).unwrap(),
            null: false,
        })
    }
    fn prepare(&mut self, scan: &Scanner) {
        let i = self.position;
        if i >= scan.width() {
            return;
        }
        let text = scan.text(i);
        self.null = !scan.cells[i].quoted
            && self
                .nulls
                .as_ref()
                .unwrap_or(&scan.tokens)
                .iter()
                .any(|t| t == text);
        if self.null || matches!(self.format, Format::Text) {
            return;
        }
        // Empty text is always invalid for the supported non-text targets.
        // Null matching has already completed against the source spelling.
        let out = &mut self.converted;
        out.clear();
        if text.chars().take(129).count() > 128 {
            return;
        }
        match &self.format {
            Format::Boolean(yes, no) => {
                if yes.iter().any(|v| v == text) {
                    out.push_str("true")
                } else if no.iter().any(|v| v == text) {
                    out.push_str("false")
                }
            }
            Format::Number(point, group) => {
                if !text.is_ascii() {
                    return;
                }
                let body = text.strip_prefix(['-', '+']).unwrap_or(text);
                let whole = body.split([*point as char, 'e', 'E']).next().unwrap();
                if let Some(g) = group.map(char::from)
                    && body.contains(g)
                {
                    let mut parts = whole.split(g);
                    let first = parts.next().unwrap();
                    if !(1..=3).contains(&first.len())
                        || !first.bytes().all(|b| b.is_ascii_digit())
                        || parts.any(|p| p.len() != 3 || !p.bytes().all(|b| b.is_ascii_digit()))
                        || body[whole.len()..].contains(g)
                    {
                        return;
                    }
                }
                for b in text.bytes() {
                    if Some(b) == *group {
                        continue;
                    }
                    if b == *point {
                        out.push('.')
                    } else if b == b'.' || b == b',' {
                        out.clear();
                        return;
                    } else {
                        out.push(b as char)
                    }
                }
            }
            Format::Temporal(pattern) => {
                if !text.is_ascii() || text.len() != pattern.len() {
                    return;
                }
                for (b, p) in text.bytes().zip(pattern.bytes()) {
                    if matches!(p, b'Y' | b'M' | b'D' | b'H' | b'm' | b's' | b'S') {
                        if !b.is_ascii_digit() {
                            return;
                        }
                    } else if b != p {
                        return;
                    }
                }
                if pattern.starts_with("YYYY") {
                    out.push_str(&text[..10])
                } else {
                    let (day, month) = if pattern.starts_with("DD") {
                        (0, 3)
                    } else {
                        (3, 0)
                    };
                    out.push_str(&text[6..10]);
                    out.push('-');
                    out.push_str(&text[month..month + 2]);
                    out.push('-');
                    out.push_str(&text[day..day + 2]);
                }
                if text.len() > 10 {
                    out.push('T');
                    out.push_str(&text[11..])
                }
            }
            Format::Text => {}
        }
    }
}

impl Pass {
    pub fn positional(scan: Scanner, options: Import, header: bool) -> Result<Self> {
        let mut pass = Self::new(scan, 1, 0, false)?;
        pass.configure(options, 0)?;
        if !header {
            pass.bind(vec![0], 1)?;
        }
        Ok(pass)
    }
    /// Leave the decoded fields in the scanner until the next pull. Bindings
    /// can copy directly into their owned result without staging Rust strings.
    pub fn advance_fields(&mut self, input: &mut &[u8], eof: bool) -> Result<bool> {
        if !self.advance(input, eof)? {
            return Ok(false);
        }
        if self.needs_header() {
            self.bind(vec![0], 1)?;
        } else {
            self.totals.commit(0)?;
        }
        Ok(true)
    }
    pub fn configure(&mut self, options: Import, local_cap: usize) -> Result<()> {
        self.scan.comment = options.comment;
        self.import = options;
        self.totals.capture_rows(local_cap)?;
        Ok(())
    }
    pub fn position(&self) -> (u64, u64) {
        let start = self.processed - self.scan.raw().len() as u64;
        (
            if start == 0 && self.had_bom { 3 } else { start },
            self.processed,
        )
    }
    pub fn record(&self) -> &[u8] {
        let (start, end) = self.position();
        &self.scan.raw()[self.scan.raw().len() - (end - start) as usize..]
    }
    // Header bytes may follow a discarded BOM-bearing preamble.
    pub fn forward_header(&self, bytes: &mut Vec<u8>) {
        if self.had_bom {
            bytes.extend_from_slice(b"\xef\xbb\xbf")
        }
        bytes.extend_from_slice(self.record());
    }
    pub fn value(&self, i: usize) -> Option<&str> {
        Self::lookup(&self.scan, &self.import, i)
    }
    #[inline]
    pub(super) fn lookup<'a>(scan: &'a Scanner, options: &'a Import, i: usize) -> Option<&'a str> {
        if !options.columns.is_empty()
            && let Ok(index) = options.columns.binary_search_by_key(&i, |c| c.position)
        {
            let c = &options.columns[index];
            return if c.null {
                None
            } else if matches!(c.format, Format::Text) {
                Some(scan.text(i))
            } else {
                Some(&c.converted)
            };
        }
        scan.value(i)
    }
    pub(super) fn prepare_values(&mut self) {
        if !self.import.trim.is_empty() {
            let left = self.import.trim != "right";
            let right = self.import.trim != "left";
            for i in 0..self.scan.width() {
                if self.scan.cells[i].quoted {
                    continue;
                }
                let text = self.scan.text(i).as_bytes();
                let mut start = 0;
                let mut end = text.len();
                if left {
                    while start < end && matches!(text[start], b' ' | b'\t') {
                        start += 1
                    }
                }
                if right {
                    while end > start && matches!(text[end - 1], b' ' | b'\t') {
                        end -= 1
                    }
                }
                let c = &mut self.scan.cells[i];
                c.end = c.start + end;
                c.start += start;
            }
        }
        for c in &mut self.import.columns {
            c.prepare(&self.scan)
        }
    }
    pub(super) fn advance_record(&mut self, input: &mut &[u8], eof: bool) -> Result<bool> {
        let before_header = self.needs_header() && self.import.comment.is_some();
        if self.import.skip == 0 && !before_header {
            return self.scan.advance(input, eof);
        }
        let cap = self.import.preamble;
        let skipped = self.import.skip > 0;
        // Allow the actual header at the boundary, and stop a long comment
        // or skipped record as soon as it would exceed the byte budget.
        let remaining = cap.saturating_sub(self.scan.offset as usize);
        let n = input.len().min(remaining);
        let mut part = &input[..n];
        let ready = self.scan.advance(&mut part, eof && n == input.len())?;
        *input = &input[n - part.len()..];
        if ready {
            return Ok(true);
        }
        if input.is_empty() {
            return Ok(false);
        }
        // A BOM can straddle the ceiling. Resolve it before deciding whether
        // the following byte starts the header or another skipped comment.
        if !skipped && self.scan.dialect.bom && !self.scan.signature(input, eof, false)? {
            return Ok(false);
        }
        if skipped
            || self.scan.in_comment
            || (self.scan.cells.is_empty()
                && self.scan.field_start == self.scan.raw.len()
                && input.first().copied() == self.scan.comment)
        {
            if self.scan.state == super::State::Cr
                && self.scan.dialect.bare_cr
                && input.first() != Some(&b'\n')
            {
                return Ok(self.scan.finish());
            }
            return Err(Error::Limit("max_preamble_bytes", cap));
        }
        self.scan.advance(input, eof)
    }
}

pub struct Suggestion {
    pub delimiter: u8,
    pub records: usize,
    pub width: usize,
    pub quote: Option<u8>,
    pub escape: Option<u8>,
}

/// A prefix is not necessarily the whole file. Only count terminated
/// records, and never assume a quoting convention when several fit.
pub fn sniff(sample: &[u8]) -> Result<Vec<Suggestion>> {
    if sample.len() > 65536 {
        return Err(Error::Limit("sample_bytes", 65536));
    }
    // A sample may end partway through a scalar, but malformed bytes
    // inside it are never a valid dialect.
    if let Err(e) = std::str::from_utf8(sample)
        && e.error_len().is_some()
    {
        return Err(Error::Document("invalid_utf8", e.valid_up_to() as u64));
    }
    let limits = Limits {
        record: 65536,
        fields: 4096,
        rows: None,
        chunk: 65536,
        cap: 0,
        summary: false,
        filter: false,
    };
    let mut candidates = Vec::new();
    let mut best = 0;
    for delimiter in [b',', b'\t', b';', b'|'] {
        for quote in [Some(b'"'), Some(b'\''), None] {
            for escape in [None, Some(b'\\')] {
                let dialect = Dialect {
                    delimiter,
                    quote,
                    escape,
                    bom: true,
                    bare_cr: true,
                    ..Dialect::default()
                };
                let mut scan = Scanner::new(limits, dialect, vec![])?;
                let mut input = sample;
                let mut width = 0;
                let mut records = 0;
                loop {
                    match scan.advance(&mut input, false) {
                        Ok(true) => {
                            if scan.width() < 2 || (width > 0 && width != scan.width()) {
                                records = 0;
                                break;
                            }
                            width = scan.width();
                            records += 1;
                        }
                        Ok(false) => break,
                        Err(Error::Memory) => return Err(Error::Memory),
                        Err(_) => {
                            records = 0;
                            break;
                        }
                    }
                }
                if records < 2 || records < best {
                    continue;
                }
                if records > best {
                    best = records;
                    candidates.clear()
                }
                candidates.push(Suggestion {
                    delimiter,
                    records,
                    width,
                    quote,
                    escape,
                });
            }
        }
    }
    Ok(candidates)
}
