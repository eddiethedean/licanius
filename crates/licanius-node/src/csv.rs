//! One native CSV pass per operation. Input views are borrowed for one
//! synchronous step. Async file and stream ownership lives in csv.cjs.
use crate::{
    Contract, NativeContract,
    contract::Unsupported,
    error::{fail, reserve},
    report::{Issue, Report, summary},
    size, view,
};
use licanius_core::{ArrowStorage, PrimitiveType, nested::Node};
use licanius_engine::{
    csv::{self, Column, Dialect, Error, Import, Limits, Pass, Scanner},
    numeric::ScalarValue,
    predicate::Operand,
    text_conversion::supports_rich,
};
use napi::{
    JsString,
    bindgen_prelude::{Array, ArrayBuffer, BigInt, Buffer},
};
use napi_derive::napi;
use std::sync::Arc;

fn error(e: Error) -> napi::Error {
    match e {
        Error::Document(code, offset) => fail("invalid_csv", format!("{code} at byte {offset}")),
        Error::Limit(name, n) => fail("limit_exceeded", format!("{name} exceeded ({n})")),
        Error::Overflow => fail("count_overflow", "CSV count or size overflow"),
        Error::Memory => fail("memory_budget", "CSV workspace allocation failed"),
        Error::Invalid => fail("invalid_options", "Invalid CSV plan"),
    }
    .into()
}

#[napi(object, object_to_js = false)]
pub struct CsvColumn<'env> {
    pub field: u32,
    pub nulls: Option<Array<'env>>,
    pub yes: Array<'env>,
    pub no: Array<'env>,
    pub point: Option<u8>,
    pub group: Option<u8>,
    pub pattern: Option<String>,
}
#[napi(object, object_to_js = false)]
pub struct CsvOptions<'env> {
    pub columns: Vec<CsvColumn<'env>>,
    pub comment: Option<String>,
    pub trim: String,
    pub skip_rows: f64,
    pub skip_rows_after_header: f64,
    pub max_preamble_bytes: f64,
    pub import_bytes: f64,
    pub local_cap: f64,
    pub reject: bool,
    pub events: bool,
    pub max_record_bytes: f64,
    pub max_fields: f64,
    pub max_rows: f64,
    pub chunk_bytes: f64,
    pub max_errors: f64,
    pub memory_budget_bytes: f64,
    pub coerce: bool,
    pub summarize: bool,
    pub delimiter: String,
    pub quote_char: Option<String>,
    pub escape_char: Option<String>,
    pub double_quote: bool,
    pub skip_initial_space: bool,
    pub bare_cr: bool,
    pub allow_utf8_bom: bool,
    pub skip_blank_lines: bool,
    pub max_field_bytes: Option<f64>,
    pub typed: bool,
    // Borrow the validated JS snapshot until the workspace check succeeds.
    pub null_tokens: Array<'env>,
    pub filter: bool,
    pub normalize: bool,
}
impl CsvOptions<'_> {
    fn pass(&self, width: usize, states: usize, positional: Option<bool>) -> napi::Result<Pass> {
        let character = |s: &str| match s.as_bytes() {
            [b] => Ok(*b),
            _ => Err(error(Error::Invalid)),
        };
        let dialect = Dialect {
            delimiter: character(&self.delimiter)?,
            quote: self.quote_char.as_deref().map(character).transpose()?,
            escape: self.escape_char.as_deref().map(character).transpose()?,
            double_quote: self.double_quote,
            skip_space: self.skip_initial_space,
            bare_cr: self.bare_cr,
            bom: self.allow_utf8_bom,
            skip_blank: self.skip_blank_lines,
            field_limit: self.max_field_bytes.map(size).transpose()?,
        };

        let scanner = Scanner::new(
            self.limits()?,
            dialect,
            Self::copy_tokens(self.null_tokens)?,
        )
        .map_err(error)?;
        let import = Import {
            comment: self.comment.as_deref().map(character).transpose()?,
            skip: size(self.skip_rows)?,
            after: size(self.skip_rows_after_header)?,
            preamble: size(self.max_preamble_bytes)?,
            trim: self.trim.clone(),
            columns: self
                .columns
                .iter()
                .map(|c| {
                    Column::new(
                        c.field as usize,
                        c.nulls.map(Self::copy_tokens).transpose()?,
                        Self::copy_tokens(c.yes)?,
                        Self::copy_tokens(c.no)?,
                        c.point,
                        c.group,
                        c.pattern.clone(),
                    )
                    .map_err(error)
                })
                .collect::<napi::Result<_>>()?,
        };
        if let Some(header) = positional {
            return Pass::positional(scanner, import, header).map_err(error);
        }
        let mut pass = Pass::new(scanner, width, states, self.coerce).map_err(error)?;
        pass.configure(import, size(self.local_cap)?)
            .map_err(error)?;
        Ok(pass)
    }
    fn workspace(&self, plan: &NativeContract) -> napi::Result<usize> {
        let l = self.limits()?;
        let width = plan.0.bindings.fields.len();
        let mut total = l
            .workspace(width, plan.0.schema.max_pattern_states())
            .map_err(error)?;
        for i in 0..self.null_tokens.len() {
            let token = self
                .null_tokens
                .get::<JsString<'_>>(i)?
                .ok_or_else(|| error(Error::Invalid))?;
            let token_len = token.utf8_len()?;
            total = total
                .checked_add(32)
                .and_then(|n| n.checked_add(token_len))
                .ok_or_else(|| error(Error::Overflow))?;
        }
        if self.normalize || self.typed || plan.0.host.embedded.is_some() {
            // Primitive typed rows use 16 bytes per field plus one charge
            // word, a record of text and a chunk of input within this bound.
            // Temporary decoded strings for projection have a bounded record
            // count and byte span, independent of the source or output size.
            total = total
                .checked_add(
                    width
                        .checked_mul(if self.typed { 64 } else { 128 * 64 })
                        .ok_or_else(|| error(Error::Overflow))?,
                )
                .and_then(|n| n.checked_add(l.record.checked_mul(8)?))
                .and_then(|n| n.checked_add(l.chunk.checked_mul(8)?))
                .ok_or_else(|| error(Error::Overflow))?;
        }
        total = total
            .checked_add(size(self.import_bytes)?)
            .ok_or_else(|| error(Error::Overflow))?;
        Ok(total)
    }

    fn copy_tokens(array: Array<'_>) -> napi::Result<Vec<String>> {
        let mut tokens = Vec::new();
        tokens
            .try_reserve_exact(array.len() as usize)
            .map_err(|_| error(Error::Memory))?;
        for i in 0..array.len() {
            tokens.push(
                array
                    .get::<String>(i)?
                    .ok_or_else(|| error(Error::Invalid))?,
            );
        }
        Ok(tokens)
    }

    fn limits(&self) -> napi::Result<Limits> {
        Ok(Limits {
            record: size(self.max_record_bytes)?,
            fields: size(self.max_fields)?,
            rows: Some(size(self.max_rows)?),
            chunk: size(self.chunk_bytes)?,
            cap: size(self.max_errors)?,
            summary: self.summarize,
            filter: self.filter,
        })
    }
}

#[napi]
pub struct CsvCursor {
    // Bind the immutable plan once, including for the final report.
    plan: Arc<Contract>,
    pass: Pass,
    limits: Limits,
    managed: usize,
    normalize: bool,
    typed: bool,
    embedded: bool,
    forwarding: Vec<u8>,
    reject: bool,
    events: bool,
}

#[napi(object, object_from_js = false)]
pub struct CsvStep {
    pub consumed: f64,
    pub failure: Option<String>,
    pub header: Option<Vec<String>>,
    pub records: Vec<Vec<Option<String>>>,
    pub accepted: Option<Buffer>,
    pub extra: bool,
    pub invalid: bool,
    pub at_limit: bool,
}

// Use napi's typed-array slice conversion rather than a class reference.
// JS supplies a private, non-shared buffer for this synchronous call.
type Scratch<'a> = &'a mut [u8];

// Private one-row layout shared with primitiveRows in readers.cjs. Native
// endian words are read through JS typed arrays. The first word charges
// variable output, then each field has a tag and payload, followed by UTF-8.
// Tags: null, number, i64, u64, boolean, text (payload = byte count).
fn write_row(
    pass: &Pass,
    schema: &licanius_core::CompiledSchema,
    output: &mut [u8],
) -> napi::Result<()> {
    let invalid = || error(Error::Invalid);
    let (charge, rest) = output.split_at_mut_checked(8).ok_or_else(invalid)?;
    let (slots, text) = rest
        .split_at_mut_checked(pass.indices.len() * 16)
        .ok_or_else(invalid)?;
    let mut end = 0;
    let mut extra = 0;
    for ((slot, field), value) in slots
        .chunks_exact_mut(16)
        .zip(schema.fields())
        .zip(pass.values())
    {
        let (tag, data): (f64, _) = match value {
            Operand::Null => (0., [0; 8]),
            Operand::Scalar(ScalarValue::Unsigned(n))
                if field.primitive == PrimitiveType::UInt64 =>
            {
                (3., n.to_ne_bytes())
            }
            Operand::Scalar(ScalarValue::Signed(n)) if field.primitive == PrimitiveType::Int64 => {
                (2., n.to_ne_bytes())
            }
            Operand::Scalar(ScalarValue::Unsigned(n)) => (1., (n as f64).to_ne_bytes()),
            Operand::Scalar(ScalarValue::Signed(n)) => (1., (n as f64).to_ne_bytes()),
            Operand::Scalar(ScalarValue::Float(n)) => (1., n.to_ne_bytes()),
            Operand::Scalar(ScalarValue::Boolean(b)) => (4., f64::from(b).to_ne_bytes()),
            Operand::Text(pos) => {
                let bytes = pass.scan.text(pos).as_bytes();
                let len = bytes.len();
                text.get_mut(end..end + len)
                    .ok_or_else(invalid)?
                    .copy_from_slice(bytes);
                end += len;
                extra += 32 + len;
                (5., (len as f64).to_ne_bytes())
            }
            _ => return Err(invalid()),
        };
        slot[..8].copy_from_slice(&tag.to_ne_bytes());
        slot[8..].copy_from_slice(&data);
    }
    charge.copy_from_slice(&(extra as f64).to_ne_bytes());
    Ok(())
}

fn validate(pass: &mut Pass, schema: &licanius_core::CompiledSchema) -> napi::Result<bool> {
    pass.validate(
        |i| schema.field(i),
        |i| schema.exact_rules(i).map(AsRef::as_ref),
        schema.predicates().map(|p| p.row()),
    )
    .map_err(error)
}

// Schema leaves can be shared by several paths. Walk the host tree in
// declaration order and report the first actual use of the rejected leaf.
fn leaf_path(node: &Node, target: usize, names: &[String]) -> Option<Vec<String>> {
    match node {
        Node::Nullable { inner, .. } => leaf_path(inner, target, names),
        Node::List { item, .. } => leaf_path(item, target, names),
        Node::Struct { fields, .. } => fields.iter().find_map(|field| {
            let mut path = leaf_path(&field.node, target, names)?;
            path.push(names[field.name_id as usize].clone());
            Some(path)
        }),
        Node::Scalar { index } => (*index == target).then(Vec::new),
    }
}

#[napi]
impl NativeContract {
    #[napi]
    pub fn csv_blocked(&self, unbound: Option<String>) -> Option<Report> {
        let reject = |path| {
            Report::unsupported(&Unsupported {
                feature: "csv_target",
                path,
            })
        };
        if let Some(name) = unbound {
            return Some(reject(vec![name]));
        }
        // Flat encodings live on the scalar schema. Nested encodings,
        // extensions and Arrow-specific collection layouts live on the tree.
        let schema = &self.0.schema;
        if self.0.host.tree.has_collections()
            || (0..schema.fields().len()).any(|i| schema.arrow_storage(i) != ArrowStorage::Flat)
        {
            return Some(Report::unsupported(&Unsupported {
                feature: "csv_storage",
                path: Vec::new(),
            }));
        }
        let blocked = self
            .0
            .schema
            .fields()
            .iter()
            .enumerate()
            .position(|(i, f)| {
                if let Some(rule) = self.0.schema.exact_rules(i) {
                    !supports_rich(rule.layout())
                } else {
                    f.primitive != licanius_core::PrimitiveType::Utf8
                        && !f.primitive.supports_text_conversion()
                }
            })?;
        let host = &self.0.host;
        let mut path = leaf_path(&host.tree, blocked, &host.names).unwrap_or_default();
        path.reverse();
        Some(reject(path))
    }
    #[napi]
    pub fn estimate_csv(&self, opts: CsvOptions<'_>) -> napi::Result<f64> {
        Ok(opts.workspace(self)? as f64)
    }
    #[napi]
    pub fn start_csv(&self, opts: CsvOptions<'_>) -> napi::Result<CsvCursor> {
        let l = opts.limits()?;
        let managed = opts.workspace(self)?;
        reserve(managed, size(opts.memory_budget_bytes)?)?;
        let pass = opts.pass(
            self.0.bindings.fields.len(),
            self.0.schema.max_pattern_states(),
            None,
        )?;
        let mut forwarding = Vec::new();
        if l.filter {
            let capacity = l
                .chunk
                .checked_add(l.record)
                .and_then(|n| n.checked_add(3)) // BOM forwarded across skipped records
                .ok_or_else(|| error(Error::Overflow))?;
            forwarding
                .try_reserve_exact(capacity)
                .map_err(|_| error(Error::Memory))?;
        }
        Ok(CsvCursor {
            plan: self.0.clone(),
            forwarding,
            reject: opts.reject,
            events: opts.events,
            pass,
            limits: l,
            managed,
            normalize: opts.normalize,
            typed: opts.typed,
            embedded: self.0.host.embedded.is_some(),
        })
    }
}

#[napi]
impl CsvCursor {
    #[napi]
    pub fn bind(&mut self, indices: Vec<u32>, width: u32) -> napi::Result<bool> {
        self.pass
            .bind(
                indices.into_iter().map(|i| i as usize).collect(),
                width as usize,
            )
            .map_err(error)?;
        Ok(self.pass.at_limit())
    }

    #[napi]
    pub fn at_limit(&self) -> bool {
        self.pass.at_limit()
    }

    // The private scratch holds one projected row and a bounded input
    // window. A negative result means the window contained no accepted row.
    // Zero is a valid consumption count for EOF and pending bare CR.
    #[napi]
    pub fn typed_row(&mut self, scratch: Scratch<'_>, remaining: f64) -> napi::Result<f64> {
        let pass = &mut self.pass;
        if !self.typed || self.embedded || pass.needs_header() {
            return Err(error(Error::Invalid));
        }
        // JS places the unread input at the end. Only the EOF flush
        // passes zero bytes. Never retain a borrow between calls.
        let initial = size(remaining)?;
        let split = scratch
            .len()
            .checked_sub(initial)
            .ok_or_else(|| error(Error::Invalid))?;
        let (output, window) = scratch.split_at_mut(split);
        let mut input = &*window;
        let eof = initial == 0;
        let schema = &self.plan.schema;
        while pass.advance(&mut input, eof).map_err(error)? {
            if validate(pass, schema)? {
                write_row(pass, schema, output)?;
                return Ok((initial - input.len()) as f64);
            }
        }
        Ok(-1.)
    }

    #[napi]
    pub fn feed(
        &mut self,
        offset: f64,
        length: f64,
        buffer: ArrayBuffer<'_>,
        eof: bool,
    ) -> napi::Result<CsvStep> {
        let mut input = view(&buffer, offset, length)?;
        let initial = input.len();
        let pass = &mut self.pass;
        let mut header = None;
        let mut records = Vec::new();
        let accepted = &mut self.forwarding;
        accepted.clear();
        let mut failure = None;
        loop {
            if !self.limits.filter
                && !self.typed
                && !self.normalize
                && !self.embedded
                && !pass.needs_header()
            {
                let schema = &self.plan.schema;
                pass.validate_window(
                    &mut input,
                    eof,
                    |i| schema.field(i),
                    |i| schema.exact_rules(i).map(AsRef::as_ref),
                    schema.predicates().map(|p| p.row()),
                )
                .map_err(error)?;
                break;
            }
            match pass.advance(&mut input, eof) {
                Ok(false) => break,
                Ok(true) => {}
                // Project or forward completed rows before surfacing a later
                // framing or limit error, regardless of the input window.
                Err(e) if !records.is_empty() || !accepted.is_empty() => {
                    failure = Some(error(e).reason);
                    break;
                }
                Err(e) => return Err(error(e)),
            }
            if pass.needs_header() {
                header = Some(
                    (0..pass.scan.width())
                        .map(|i| pass.scan.text(i).to_owned())
                        .collect(),
                );
                if self.limits.filter {
                    pass.forward_header(accepted);
                }
                break;
            }
            let valid = if self.embedded {
                pass.totals
                    .commit(pass.totals.count)
                    .map_err(|e| error(e.into()))?
            } else {
                // This path projects from the original text. Only typed_row
                // above needs converted operands after validation.
                let schema = &self.plan.schema;
                pass.validate_only(
                    |i| schema.field(i),
                    |i| schema.exact_rules(i).map(AsRef::as_ref),
                    schema.predicates().map(|p| p.row()),
                )
                .map_err(error)?
            };
            if self.limits.filter && (self.embedded || valid != self.reject) {
                accepted.extend_from_slice(pass.scan.raw());
                if !self.embedded && accepted.len() >= self.limits.chunk {
                    break;
                }
            }
            if !valid {
                if self.events {
                    records.push(vec![]);
                    break;
                }
                continue;
            }
            if self.reject && !self.embedded {
                continue;
            }
            if self.typed || self.embedded || (self.normalize && pass.totals.count == 0) {
                let row = if self.embedded {
                    (0..pass.scan.width())
                        .map(|i| pass.value(i).map(str::to_owned))
                        .collect()
                } else {
                    pass.indices
                        .iter()
                        .map(|&i| pass.value(i).map(str::to_owned))
                        .collect()
                };
                records.push(row);
            }
            if self.typed
                || self.embedded
                || records.len() == 128
                || accepted.len() >= self.limits.chunk
            {
                break;
            }
        }
        Ok(CsvStep {
            failure,
            consumed: (initial - input.len()) as f64,
            header,
            records,
            // Copy only the emitted bytes. The cursor retains its reserved
            // window even when the consumer holds many small output chunks.
            accepted: (!accepted.is_empty()).then(|| Buffer::from(accepted.as_slice())),
            extra: pass.extra(),
            invalid: pass.totals.count != 0,
            at_limit: pass.at_limit(),
        })
    }
    #[napi]
    pub fn blanks(&self) -> BigInt {
        self.pass.blanks.into()
    }
    #[napi]
    pub fn skipped(&self) -> BigInt {
        self.pass.totals.skipped.into()
    }
    #[napi]
    pub fn progress(&self) -> Vec<BigInt> {
        progress(&self.pass)
    }
    #[napi]
    pub fn raw(&self) -> Buffer {
        Buffer::from(self.pass.record())
    }
    #[napi]
    pub fn location(&self) -> Vec<BigInt> {
        location(&self.pass)
    }
    #[napi]
    pub fn local(&self) -> napi::Result<Report> {
        self.make_report(true)
    }
    #[napi]
    pub fn report(&self) -> napi::Result<Report> {
        self.make_report(false)
    }
}
impl CsvCursor {
    fn make_report(&self, local: bool) -> napi::Result<Report> {
        let c = &self.plan;
        let t = &self.pass.totals;
        let mut result = Report::data(
            t.rows,
            if local { t.last_count } else { t.count },
            !local && self.limits.summary,
            self.managed,
        );
        for d in if local { &t.local } else { &t.details } {
            let mut issue = Issue::new(
                c,
                Some(d.row),
                d.field.map(|i| i as u32),
                d.code.as_str(),
                if d.field.is_some() { "field" } else { "row" },
            );
            issue.rule_id = d
                .rule
                .and_then(|id| c.schema.predicates().map(|p| p.id(id).to_owned()));
            result.errors.push(issue);
        }
        if !local && self.limits.summary {
            result.failure_summary = Some(summary(
                c,
                t.summary().map(|(i, code, n)| (i, code.as_str(), n)),
            )?);
        }
        Ok(result)
    }
}

fn progress(p: &Pass) -> Vec<BigInt> {
    [
        p.processed,
        p.totals.rows,
        p.totals.skipped,
        p.comments,
        p.skipped_header,
        p.blanks,
    ]
    .map(BigInt::from)
    .to_vec()
}
fn location(p: &Pass) -> Vec<BigInt> {
    let (a, b) = p.position();
    vec![(p.totals.rows - 1).into(), a.into(), b.into()]
}
#[napi]
pub struct CsvStrings {
    pass: Pass,
    last: Option<[u64; 3]>,
}
#[napi]
impl CsvStrings {
    #[napi(constructor)]
    pub fn new(opts: CsvOptions<'_>, header: bool, path: bool) -> napi::Result<Self> {
        let limits = opts.limits()?;
        // A path source reads into its own window before the copy to scratch.
        let managed = limits
            .workspace(1, 0)
            .and_then(|n| {
                n.checked_add(if path { limits.chunk } else { 0 })
                    .ok_or(Error::Overflow)
            })
            .map_err(error)?;
        reserve(managed, size(opts.memory_budget_bytes)?)?;
        Ok(Self {
            pass: opts.pass(1, 0, Some(header))?,
            last: None,
        })
    }
    #[napi]
    pub fn at_limit(&self) -> bool {
        self.pass.at_limit()
    }
    #[napi]
    pub fn progress(&self) -> Vec<BigInt> {
        progress(&self.pass)
    }
    #[napi]
    pub fn location(&self) -> Option<Vec<BigInt>> {
        self.last
            .map(|loc| loc.into_iter().map(BigInt::from).collect())
    }
    // One row per request, as in typed_row. The output prefix contains
    // native-endian Float64 words for width and byte lengths, then UTF-8.
    // No borrowed input, scratch or decoded strings escape the call.
    #[napi]
    pub fn feed(&mut self, scratch: Scratch<'_>, remaining: f64) -> napi::Result<f64> {
        let invalid = || error(Error::Invalid);
        let initial = size(remaining)?;
        let split = scratch.len().checked_sub(initial).ok_or_else(invalid)?;
        let (output, window) = scratch.split_at_mut(split);
        let mut rest = &*window;
        let pass = &mut self.pass;
        let header = pass.needs_header();
        if !pass
            .advance_fields(&mut rest, initial == 0)
            .map_err(error)?
        {
            return Ok(-1.);
        }
        let width = pass.scan.width();
        let (words, text) = output
            .split_at_mut_checked((width + 1) * 8)
            .ok_or_else(invalid)?;
        words[..8].copy_from_slice(&(width as f64).to_ne_bytes());
        let mut start = 0;
        for (i, word) in words[8..].chunks_exact_mut(8).enumerate() {
            let bytes = pass.scan.text(i).as_bytes();
            word.copy_from_slice(&(bytes.len() as f64).to_ne_bytes());
            let end = start + bytes.len();
            text.get_mut(start..end)
                .ok_or_else(invalid)?
                .copy_from_slice(bytes);
            start = end;
        }
        if !header {
            let (start, end) = pass.position();
            self.last = Some([pass.totals.rows - 1, start, end]);
        }
        Ok((initial - rest.len()) as f64)
    }
}
#[napi(object, object_from_js = false)]
pub struct CsvGuess {
    pub delimiter: String,
    pub quote_char: Option<String>,
    pub escape_char: Option<String>,
    pub records: u32,
    pub width: u32,
}
#[napi]
pub fn sniff_csv(offset: f64, length: f64, buffer: ArrayBuffer<'_>) -> napi::Result<Vec<CsvGuess>> {
    let sample = view(&buffer, offset, length)?;
    let ch = |b: u8| char::from(b).to_string();
    Ok(csv::sniff(sample)
        .map_err(error)?
        .into_iter()
        .map(|s| CsvGuess {
            delimiter: ch(s.delimiter),
            quote_char: s.quote.map(ch),
            escape_char: s.escape.map(ch),
            records: s.records as u32,
            width: s.width as u32,
        })
        .collect())
}
