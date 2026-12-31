//! Incremental UTF-8 CSV framing and row-local validation. A pass keeps the
//! original record alive until the consumer has decided whether to forward it.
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
    Cr,
}

struct Cell {
    start: usize,
    end: usize,
    quoted: bool,
}

pub struct Scanner {
    limits: Limits,
    delimiter: u8,
    tokens: Vec<String>,
    raw: Vec<u8>,
    decoded: Vec<u8>,
    cells: Vec<Cell>,
    state: State,
    start: usize,
    quoted: bool,
    offset: u64,
    complete: bool,
    utf8_left: u8,
    utf8_first: u64,
    min: u8,
    max: u8,
}

impl Scanner {
    pub fn new(limits: Limits, delimiter: u8, tokens: Vec<String>) -> Result<Self> {
        if !delimiter.is_ascii()
            || matches!(delimiter, b'"' | b'\n' | b'\r')
            || limits.fields == 0
            || limits.record == 0
        {
            return Err(Error::Invalid);
        }
        Ok(Self {
            limits,
            delimiter,
            tokens,
            raw: buffer(limits.record)?,
            decoded: buffer(limits.record)?,
            cells: buffer(limits.fields)?,
            state: State::Start,
            start: 0,
            quoted: false,
            offset: 0,
            complete: false,
            utf8_left: 0,
            utf8_first: 0,
            min: 0,
            max: 0,
        })
    }

    pub fn record_limit(&self) -> usize {
        self.limits.record
    }
    pub fn raw(&self) -> &[u8] {
        &self.raw
    }
    pub fn width(&self) -> usize {
        self.cells.len()
    }
    pub fn text(&self, i: usize) -> &str {
        let c = &self.cells[i];
        std::str::from_utf8(&self.decoded[c.start..c.end]).expect("validated CSV text")
    }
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

    /// Consume at most one record. The caller keeps the unread suffix.
    pub fn advance(&mut self, input: &mut &[u8], eof: bool) -> Result<bool> {
        if self.complete {
            self.complete = false;
            self.raw.clear();
            self.decoded.clear();
            self.cells.clear();
            self.start = 0;
        }
        while let Some((&b, rest)) = input.split_first() {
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
            if b >= 128 || self.utf8_left != 0 {
                self.unicode(b, at)?;
            }
            if self.state == State::Quoted {
                if b == b'"' {
                    self.state = State::Closed;
                } else {
                    self.decoded.push(b);
                }
            } else if b == self.delimiter {
                if self.cells.len() + 1 >= self.limits.fields {
                    return Err(Error::Limit("max_fields", self.limits.fields));
                }
                self.close_field();
            } else if b == b'\n' {
                return Ok(self.finish());
            } else if b == b'\r' {
                self.state = State::Cr;
            } else if b == b'"' {
                match self.state {
                    State::Start => self.quoted = true,
                    State::Closed => self.decoded.push(b'"'),
                    _ => return Err(Error::Document("unexpected_quote", at)),
                }
                self.state = State::Quoted;
            } else if self.state == State::Closed {
                return Err(Error::Document("after_quote", at));
            } else {
                self.state = State::Plain;
                self.decoded.push(b);
            }
        }
        if !eof || self.raw.is_empty() {
            return Ok(false);
        }
        if self.utf8_left != 0 {
            return Err(Error::Document("invalid_utf8", self.utf8_first));
        }
        match self.state {
            State::Cr => Err(Error::Document("bare_cr", self.offset - 1)),
            State::Quoted => Err(Error::Document("unclosed_quote", self.offset)),
            _ => Ok(self.finish()),
        }
    }
}

struct Slot {
    value: Operand<usize>,
    code: Option<ErrorCode>,
}
pub struct Pass {
    pub scan: Scanner,
    pub totals: Totals,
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
        self.indices = indices;
        self.width = width;
        Ok(())
    }
    pub fn needs_header(&self) -> bool {
        self.width == 0
    }
    pub fn at_limit(&self) -> bool {
        !self.needs_header()
            && self
                .scan
                .limits
                .rows
                .is_some_and(|n| self.totals.rows >= n as u64)
    }
    pub fn advance(&mut self, input: &mut &[u8], eof: bool) -> Result<bool> {
        if self.at_limit() && !input.is_empty() {
            return Err(Error::Limit("max_rows", self.scan.limits.rows.unwrap()));
        }
        let ready = self.scan.advance(input, eof)?;
        if !ready && eof && self.needs_header() {
            return Err(Error::Document("missing_header", 0));
        }
        Ok(ready)
    }
    pub fn extra(&self) -> bool {
        self.scan.width() > self.width
    }
    pub fn values(&self) -> impl Iterator<Item = Operand<usize>> + '_ {
        self.slots.iter().map(|s| s.value)
    }

    pub fn validate<'a, P: Copy + Into<ScalarType> + 'a, R: AsRef<ScalarRules> + 'a>(
        &mut self,
        field: impl Fn(usize) -> Option<CompiledField<'a, P, R>>,
        exact: impl Fn(usize) -> Option<&'a ExactRules>,
        scope: Option<&Scope>,
    ) -> Result<bool> {
        let previous = self.totals.count;
        self.slots.clear();
        for (i, &pos) in self.indices.iter().enumerate() {
            let f = field(i).ok_or(Error::Invalid)?;
            let ty = f.spec().primitive.into();
            let (value, code) = if pos >= self.scan.width() {
                (Operand::Unavailable, Some(ErrorCode::MissingField))
            } else if let Some(text) = self.scan.value(pos) {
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
                    match parse_text_value(text, ty) {
                        Ok(value) => {
                            let code = f.check_scalar(value);
                            (Operand::scalar(code, value), code)
                        }
                        Err(code) => (Operand::Unavailable, Some(code)),
                    }
                }
            } else if f.spec().nullable {
                (Operand::Null, None)
            } else {
                (Operand::Unavailable, Some(ErrorCode::NullNotAllowed))
            };
            self.slots.push(Slot { value, code });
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
        for (i, slot) in self.slots.iter().enumerate() {
            if let Some(code) = slot.code {
                self.totals.finding(Some(i), code, None)?;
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
            let scanner = Scanner::new(limits, b',', vec!["NA".into()]).unwrap();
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
                let scanner = Scanner::new(limits, b',', vec![]).unwrap();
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
