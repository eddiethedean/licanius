//! One native CSV pass per operation. Input views are borrowed for one
//! synchronous step. Async file and stream ownership lives in csv.cjs.
use crate::{
    NativeContract,
    contract::Unsupported,
    error::{fail, reserve},
    report::{Issue, Report, summary},
    size, view,
};
use licanius_core::{ArrowStorage, nested::Node};
use licanius_engine::{
    csv::{Error, Limits, Pass, Scanner},
    text_conversion::supports_rich,
};
use napi::bindgen_prelude::{ArrayBuffer, BigInt, Buffer};
use napi_derive::napi;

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
#[derive(Clone)]
pub struct CsvOptions {
    pub max_record_bytes: f64,
    pub max_fields: f64,
    pub max_rows: f64,
    pub chunk_bytes: f64,
    pub max_errors: f64,
    pub memory_budget_bytes: f64,
    pub coerce: bool,
    pub summarize: bool,
    pub delimiter: String,
    pub null_tokens: Vec<String>,
    pub filter: bool,
    pub normalize: bool,
}
impl CsvOptions {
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
    pass: Pass,
    limits: Limits,
    managed: usize,
    normalize: bool,
    embedded: bool,
    forwarding: Vec<u8>,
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
    pub fn estimate_csv(&self, opts: CsvOptions) -> napi::Result<f64> {
        let l = opts.limits()?;
        let width = self.0.bindings.fields.len();
        let base = l
            .workspace(width, self.0.schema.max_pattern_states())
            .map_err(error)?;
        let mut total = opts
            .null_tokens
            .iter()
            .try_fold(base, |n, s| n.checked_add(32 + s.len()))
            .ok_or_else(|| error(Error::Overflow))?;
        if opts.normalize || self.0.host.embedded.is_some() {
            // Temporary decoded strings for projection have a bounded record
            // count and byte span, independent of the source or output size.
            total = total
                .checked_add(width * 128 * 64)
                .and_then(|n| n.checked_add(l.record.checked_mul(8)?))
                .and_then(|n| n.checked_add(l.chunk.checked_mul(8)?))
                .ok_or_else(|| error(Error::Overflow))?;
        }
        Ok(total as f64)
    }
    #[napi]
    pub fn start_csv(&self, opts: CsvOptions) -> napi::Result<CsvCursor> {
        let l = opts.limits()?;
        let managed = size(self.estimate_csv(opts.clone())?)?;
        reserve(managed, size(opts.memory_budget_bytes)?)?;
        let delimiter = *opts
            .delimiter
            .as_bytes()
            .first()
            .ok_or_else(|| error(Error::Invalid))?;
        let scanner = Scanner::new(l, delimiter, opts.null_tokens).map_err(error)?;
        let pass = Pass::new(
            scanner,
            self.0.bindings.fields.len(),
            self.0.schema.max_pattern_states(),
            opts.coerce,
        )
        .map_err(error)?;
        let mut forwarding = Vec::new();
        if l.filter {
            let capacity = l
                .chunk
                .checked_add(l.record)
                .ok_or_else(|| error(Error::Overflow))?;
            forwarding
                .try_reserve_exact(capacity)
                .map_err(|_| error(Error::Memory))?;
        }
        Ok(CsvCursor {
            forwarding,
            pass,
            limits: l,
            managed,
            normalize: opts.normalize,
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
    pub fn feed(
        &mut self,
        plan: &NativeContract,
        offset: f64,
        length: f64,
        buffer: ArrayBuffer<'_>,
        eof: bool,
    ) -> napi::Result<CsvStep> {
        let mut input = view(&buffer, offset, length)?;
        let initial = input.len();
        let schema = &plan.0.schema;
        let pass = &mut self.pass;
        let mut header = None;
        let mut records = Vec::new();
        let accepted = &mut self.forwarding;
        accepted.clear();
        let mut failure = None;
        loop {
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
                    accepted.extend_from_slice(pass.scan.raw());
                }
                break;
            }
            let valid = if self.embedded {
                pass.totals
                    .commit(pass.totals.count)
                    .map_err(|e| error(e.into()))?
            } else {
                pass.validate(
                    |i| schema.field(i),
                    |i| schema.exact_rules(i).map(AsRef::as_ref),
                    schema.predicates().map(|p| p.row()),
                )
                .map_err(error)?
            };
            if !valid {
                continue;
            }
            if self.limits.filter {
                accepted.extend_from_slice(pass.scan.raw());
            }
            if self.embedded || (self.normalize && pass.totals.count == 0) {
                let row = if self.embedded {
                    (0..pass.scan.width())
                        .map(|i| pass.scan.value(i).map(str::to_owned))
                        .collect()
                } else {
                    pass.indices
                        .iter()
                        .map(|&i| pass.scan.value(i).map(str::to_owned))
                        .collect()
                };
                records.push(row);
            }
            if self.embedded || records.len() == 128 || accepted.len() >= self.limits.chunk {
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
    pub fn skipped(&self) -> BigInt {
        self.pass.totals.skipped.into()
    }
    #[napi]
    pub fn report(&self, plan: &NativeContract) -> napi::Result<Report> {
        let c = &plan.0;
        let t = &self.pass.totals;
        let mut result = Report::data(t.rows, t.count, self.limits.summary, self.managed);
        for d in &t.details {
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
        if self.limits.summary {
            result.failure_summary = Some(summary(
                c,
                t.summary().map(|(i, code, n)| (i, code.as_str(), n)),
            )?);
        }
        Ok(result)
    }
}
