//! One native CSV pass per operation. Input views are borrowed for one
//! synchronous step. Async file and stream ownership lives in csv.cjs.
use crate::{
    NativeContract,
    error::{fail, reserve},
    report::{Issue, Report, summary},
    size, view,
};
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
}

#[napi(object, object_from_js = false)]
pub struct CsvStep {
    pub consumed: f64,
    pub header: Option<Vec<String>>,
    pub records: Vec<Vec<Option<String>>>,
    pub accepted: Option<Buffer>,
    pub extra: bool,
    pub invalid: bool,
    pub at_limit: bool,
}

#[napi]
impl NativeContract {
    #[napi]
    pub fn csv_blocked(&self) -> Option<u32> {
        self.0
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
            })
            .map(|i| i as u32)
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
        Ok(CsvCursor {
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
        let mut accepted = Vec::new();
        if self.limits.filter {
            accepted
                .try_reserve_exact(self.limits.chunk + self.limits.record)
                .map_err(|_| error(Error::Memory))?;
        }
        while pass.advance(&mut input, eof).map_err(error)? {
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
            consumed: (initial - input.len()) as f64,
            header,
            records,
            accepted: (!accepted.is_empty()).then(|| accepted.into()),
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
