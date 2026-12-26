//! Call-local workspace shared by the record and JSON routes.
use std::{
    cmp::Ordering,
    collections::{BinaryHeap, HashMap},
    mem::size_of,
};

use licanius_core::{
    CoreError, ErrorCode, PatternScratch,
    nested::{MAX_SCHEMA_DEPTH, Segment},
};
use licanius_core::{
    ScalarValue,
    predicate::{self, Capture, Operand},
};
use licanius_engine::nested::CapturedName;
type Value = Operand<Vec<u8>>;

fn operand_bytes(contract: &Contract) -> usize {
    if contract.schema.predicates().is_none() {
        return 0;
    }
    predicate::stack_bytes(&contract.schema)
        + contract
            .schema
            .fields()
            .iter()
            .map(|field| {
                size_of::<Value>()
                    + if field.primitive.is_variable() {
                        1 << 20
                    } else {
                        0
                    }
            })
            .sum::<usize>()
}
use napi::bindgen_prelude::Either;

use crate::{
    contract::{Bindings, Contract, NameBinding, Unsupported},
    error::{Result, fail, limit, reserve},
    report::{self, Issue, Report},
    size,
};

#[napi_derive::napi(object, object_to_js = false)]
pub struct RowValidationOptions {
    pub max_errors: f64,
    pub memory_budget_bytes: f64,
    pub max_rows: f64,
    pub summarize: bool,
    pub coerce: bool,
}

pub struct RowOptions {
    pub max_errors: usize,
    pub memory_budget: usize,
    pub max_rows: usize,
    pub summarize: bool,
    pub coerce: bool,
}

impl TryFrom<RowValidationOptions> for RowOptions {
    type Error = crate::error::Failure;
    fn try_from(value: RowValidationOptions) -> Result<Self> {
        let max_errors = size(value.max_errors)?;
        if max_errors >= u32::MAX as usize {
            return Err(fail(
                "invalid_options",
                "maxErrors exceeds the native report limit",
            ));
        }
        Ok(Self {
            max_errors,
            memory_budget: size(value.memory_budget_bytes)?,
            max_rows: size(value.max_rows)?,
            summarize: value.summarize,
            coerce: value.coerce,
        })
    }
}

pub fn unsupported(contract: &Contract, json: bool) -> Option<&Unsupported> {
    let host = &contract.host;
    let reason = if json {
        &host.json_unsupported
    } else {
        &host.record_unsupported
    };
    reason.as_ref().or(host.unsupported.as_ref())
}

pub const MAX_FIELDS: usize = 4096;

// How the keys of the open object have resolved to one declared field.
const UNSEEN: u8 = 0;
const READ: u8 = 1;
const FORBIDDEN: u8 = 2;
const DUPLICATE: u8 = 3;
const REPORT_NEXT: u8 = 4;
const REPORTED: u8 = 5;

// Exact counts by root field, then code. The final group holds findings
// without a field. Row and JSON findings include the naming codes that the
// shared scalar summary leaves out.
struct Summary {
    groups: Vec<u64>,
    // Counts from the current row, which can still be replayed. They fit in
    // the per-group report staging, which is unused until the scan finishes.
    pending: HashMap<usize, u64>,
}

impl Summary {
    fn commit(&mut self) {
        for (slot, count) in self.pending.drain() {
            // The checked total bounds every group.
            self.groups[slot] += count;
        }
    }
}

#[derive(Clone, Copy, Default)]
pub struct Location {
    parts: [Segment; MAX_SCHEMA_DEPTH],
    order: [u32; MAX_SCHEMA_DEPTH],
    pub depth: usize,
    field: Option<u32>,
    rule: Option<u8>,
    malformed: bool,
    component: Option<licanius_core::exact::Component>,
}

impl Location {
    fn descend(mut self, part: Segment, order: u32) -> Self {
        self.parts[self.depth] = part;
        self.order[self.depth] = order;
        self.depth += 1;
        self
    }

    pub fn field(mut self, id: u32, index: usize) -> Self {
        if self.depth == 0 {
            self.field = Some(index as u32);
        }
        self.descend(Segment::Field(id), index as u32)
    }

    pub fn item(self, index: usize) -> Self {
        self.descend(Segment::Index(index), index as u32)
    }
}

struct Sample {
    row: u64,
    location: Location,
    source_name: Option<CapturedName>,
    code: ErrorCode,
    sequence: u64,
}

impl Sample {
    fn path_order(&self) -> &[u32] {
        &self.location.order[..self.location.depth]
    }
}

impl Ord for Sample {
    fn cmp(&self, other: &Self) -> Ordering {
        self.row.cmp(&other.row).then_with(|| {
            // A scope path sorts before its descendants, even when evaluated last.
            self.path_order()
                .cmp(other.path_order())
                .then(self.sequence.cmp(&other.sequence))
        })
    }
}
impl PartialOrd for Sample {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}
impl PartialEq for Sample {
    fn eq(&self, other: &Self) -> bool {
        self.cmp(other).is_eq()
    }
}
impl Eq for Sample {}

pub struct Scan<'a> {
    pub coerce: bool,
    pub contract: &'a Contract,
    pub row: u64,
    operands: Vec<Value>,
    managed: usize,
    base: usize,
    budget: usize,
    count: u64,
    cap: usize,
    samples: BinaryHeap<Sample>,
    summary: Option<Summary>,
    pub pattern: PatternScratch,
    pub embedded_parser: Option<licanius_engine::json_reader::ReaderWorkspace>,
    seen: Vec<u8>,
    row_start_count: u64,
    names_first: bool,
    replay: bool,
}

fn allocation_error() -> crate::error::Failure {
    fail(
        "memory_budget",
        "could not allocate row validation workspace",
    )
}

impl<'a> Scan<'a> {
    pub fn estimate(
        contract: &'a Contract,
        options: &RowOptions,
        input_workspace: usize,
    ) -> Result<(usize, usize)> {
        let input_workspace = if contract.host.embedded.is_some() {
            let (strings, keys, frames) =
                licanius_engine::json_reader::ReaderWorkspace::planned_bytes()
                    .ok_or(CoreError::WorkspaceOverflow)?;
            input_workspace
                .checked_add(strings + keys + frames)
                .ok_or(CoreError::WorkspaceOverflow)?
        } else {
            input_workspace
        };
        let roots = contract.bindings.fields.len();
        let states = contract.schema.max_pattern_states();
        // Native report staging includes bounded path strings and JS-facing issues.
        let sample_bytes = options.max_errors.checked_mul(size_of::<Sample>() + 1536);
        let groups = if options.summarize {
            (roots + 1) * ErrorCode::COUNT
        } else {
            0
        };
        let summary_bytes = groups * (size_of::<u64>() + 512);
        let managed = sample_bytes
            .and_then(|n| {
                n.checked_add(
                    input_workspace
                        + operand_bytes(contract)
                        + licanius_core::exact::arithmetic_bytes(&contract.schema),
                )
            })
            .and_then(|n| n.checked_add(summary_bytes + MAX_FIELDS + 4096))
            .and_then(|n| n.checked_add(PatternScratch::required_bytes(states)?))
            .ok_or(CoreError::WorkspaceOverflow)?;
        Ok((managed, groups))
    }

    pub fn new(
        contract: &'a Contract,
        options: &RowOptions,
        input_workspace: usize,
    ) -> Result<Self> {
        let (managed, groups) = Self::estimate(contract, options, input_workspace)?;
        let states = contract.schema.max_pattern_states();
        reserve(managed, options.memory_budget)?;
        let mut samples = BinaryHeap::new();
        samples
            .try_reserve_exact(options.max_errors)
            .map_err(|_| allocation_error())?;
        Ok(Self {
            contract,
            operands: if contract.schema.predicates().is_some() {
                (0..contract.schema.fields().len())
                    .map(|_| Operand::Unavailable)
                    .collect()
            } else {
                Vec::new()
            },
            coerce: options.coerce,
            row: 0,
            managed,
            base: managed,
            budget: options.memory_budget,
            count: 0,
            cap: options.max_errors,
            samples,
            summary: options.summarize.then(|| Summary {
                groups: vec![0; groups],
                pending: HashMap::new(),
            }),
            pattern: PatternScratch::try_new(states)?,
            embedded_parser: contract
                .host
                .embedded
                .is_some()
                .then(licanius_engine::json_reader::ReaderWorkspace::try_new)
                .transpose()
                .map_err(|_| allocation_error())?,
            seen: vec![UNSEEN; MAX_FIELDS],
            row_start_count: 0,
            names_first: false,
            replay: false,
        })
    }

    /// Start a row that may need a replay to resolve conflicting names.
    #[inline]
    pub fn begin_row(&mut self) {
        if let Some(summary) = &mut self.summary {
            summary.commit();
        }
        self.operands.fill_with(|| Operand::Unavailable);
        self.row_start_count = self.count;
        self.names_first = false;
    }

    /// Discard the current row if a second spelling arrived after the field's
    /// value was checked. Returns true when the caller must read it again.
    #[inline]
    pub fn restart_row(&mut self) -> bool {
        if !std::mem::take(&mut self.replay) {
            return false;
        }
        self.operands.fill_with(|| Operand::Unavailable);
        self.rollback_row();
        self.names_first = true;
        true
    }

    pub fn rollback_row(&mut self) {
        self.count = self.row_start_count;
        if let Some(summary) = &mut self.summary {
            summary.pending.clear();
        }
        // Findings arrive in row order, so this row can only have displaced
        // its own samples. Removing them restores the earlier rows' prefix.
        while self.samples.peek().is_some_and(|last| last.row == self.row) {
            self.samples.pop();
        }
    }

    fn request_replay<T>(&mut self) -> Result<T> {
        self.replay = true;
        Err(fail("execution", "row needs a replay to resolve its names"))
    }

    /// Resolve aliases on replay, or immediately if a tentative subtree
    /// might invoke a decoder with its own fatal input limits.
    pub fn names_first(&self, bindings: &Bindings) -> bool {
        (self.names_first || self.contract.host.embedded.is_some())
            && bindings.aliases.len() > bindings.fields.len()
    }

    pub fn resolve_name(&mut self, bindings: &Bindings, base: usize, key: &str) {
        match bindings.aliases.get(key) {
            Some(NameBinding::Active(index)) => {
                let seen = &mut self.seen[base + index];
                *seen = match *seen {
                    UNSEEN => READ,
                    READ => DUPLICATE,
                    conflict => conflict,
                };
            }
            Some(NameBinding::Forbidden(index)) => self.seen[base + index] = FORBIDDEN,
            _ => {}
        }
    }

    // Keep conflicts for the value pass, where the original spelling is
    // available without reserving another name buffer per field.
    pub fn finish_names(&mut self, base: usize, len: usize) {
        for state in &mut self.seen[base..base + len] {
            if *state == READ {
                *state = UNSEEN;
            }
        }
    }

    pub fn bindings(&self, node: &licanius_core::nested::Node, root: bool) -> &'a Bindings {
        if root {
            &self.contract.bindings
        } else {
            &self.contract.host.nested_bindings[&(std::ptr::from_ref(node) as usize)]
        }
    }

    pub fn begin(&mut self, base: usize, len: usize) {
        // Active edges were counted against the contract's expanded limit.
        self.seen[base..base + len].fill(UNSEEN);
    }

    /// Mark the leading fields that the JSON reader matched in order.
    pub fn mark_read(&mut self, base: usize, len: usize) {
        self.seen[base..base + len].fill(READ);
    }

    pub fn member(
        &mut self,
        fields: &[licanius_core::nested::Field],
        bindings: &Bindings,
        base: usize,
        location: Location,
        key: &str,
    ) -> Result<Option<(usize, Location)>> {
        let decision = bindings
            .aliases
            .get(key)
            .copied()
            .unwrap_or(if bindings.ignore_extras {
                NameBinding::Ignore
            } else {
                NameBinding::Extra
            });
        let child = |index: usize| location.field(fields[index].name_id, index);
        match decision {
            NameBinding::Active(index) => {
                match self.seen[base + index] {
                    UNSEEN => {
                        self.seen[base + index] = READ;
                        Ok(Some((index, child(index))))
                    }
                    READ => self.request_replay(),
                    DUPLICATE => {
                        self.seen[base + index] = REPORT_NEXT;
                        Ok(None)
                    }
                    REPORT_NEXT => {
                        self.seen[base + index] = REPORTED;
                        self.add(child(index), ErrorCode::DuplicateField, Some(key))?;
                        Ok(None)
                    }
                    // One naming error replaces the field's value checks.
                    _ => Ok(None),
                }
            }
            NameBinding::Forbidden(index) => {
                match self.seen[base + index] {
                    UNSEEN | FORBIDDEN => {
                        self.seen[base + index] = REPORTED;
                        self.add(child(index), ErrorCode::ForbiddenName, Some(key))?;
                    }
                    READ => return self.request_replay(),
                    _ => {}
                }
                Ok(None)
            }
            NameBinding::Ignore => Ok(None),
            NameBinding::Extra => {
                self.add(
                    location.descend(Segment::Extra, u32::MAX),
                    ErrorCode::ExtraField,
                    Some(key),
                )?;
                Ok(None)
            }
        }
    }

    pub fn missing(
        &mut self,
        fields: &[licanius_core::nested::Field],
        base: usize,
        location: Location,
    ) -> Result<()> {
        for (index, field) in fields.iter().enumerate() {
            if self.seen[base + index] == UNSEEN {
                self.record(
                    location.field(field.name_id, index),
                    ErrorCode::MissingField,
                )?;
            }
        }
        Ok(())
    }

    // At a row boundary no subsequent finding can replace a retained
    // sample from an earlier row. Summaries still require per-field codes.
    pub fn valid_so_far(&self) -> bool {
        self.count == 0
    }

    pub fn count_only(&self) -> bool {
        self.summary.is_none() && self.samples.len() == self.cap
    }

    pub fn advance_run(&mut self, rows: u32, failures: u64) -> Result<()> {
        debug_assert!(failures == 0 || self.count_only());
        self.count = self
            .count
            .checked_add(failures)
            .ok_or(CoreError::CountOverflow("row finding count overflow"))?;
        self.row += u64::from(rows);
        Ok(())
    }

    pub fn record(&mut self, location: Location, code: ErrorCode) -> Result<()> {
        self.add(location, code, None)
    }

    pub fn list_length(
        &mut self,
        location: Location,
        len: usize,
        min: Option<usize>,
        max: Option<usize>,
    ) -> Result<()> {
        if min.is_some_and(|n| len < n) {
            self.record(location, ErrorCode::MinLength)?;
        } else if max.is_some_and(|n| len > n) {
            self.record(location, ErrorCode::MaxLength)?;
        }
        Ok(())
    }

    fn add(&mut self, location: Location, code: ErrorCode, source: Option<&str>) -> Result<()> {
        self.count = self
            .count
            .checked_add(1)
            .ok_or(CoreError::CountOverflow("row finding count overflow"))?;
        if let Some(summary) = &mut self.summary {
            let group = location
                .field
                .filter(|_| code != ErrorCode::ExtraField)
                .map_or(self.contract.bindings.fields.len(), |f| f as usize);
            let slot = group * ErrorCode::COUNT + code as usize - 1;
            *summary.pending.entry(slot).or_default() += 1;
        }
        if self.cap == 0 {
            return Ok(());
        }
        let mut sample = Sample {
            row: self.row,
            location,
            code,
            source_name: None,
            sequence: self.count,
        };
        let full = self.samples.len() == self.cap;
        if full && self.samples.peek().is_some_and(|last| &sample >= last) {
            return Ok(());
        }
        sample.source_name = source.map(CapturedName::new);
        if full {
            *self.samples.peek_mut().expect("full sample heap") = sample;
        } else {
            self.samples.push(sample);
        }
        Ok(())
    }

    pub fn embedded_workspace(&mut self, bytes: usize) -> Result<()> {
        let peak = self
            .base
            .checked_add(bytes)
            .ok_or(CoreError::WorkspaceOverflow)?;
        reserve(peak, self.budget)?;
        self.managed = self.managed.max(peak);
        Ok(())
    }
    pub fn malformed(&mut self, mut loc: Location) -> Result<()> {
        // Embedded decoding never enables grouped counts. Keep the public
        // diagnostic local to the adapter, outside the shared scalar catalog.
        loc.malformed = true;
        self.record(loc, ErrorCode::TypeMismatch)
    }
    pub fn null(&mut self, loc: Location) {
        let Some(plan) = self.contract.schema.predicates() else {
            return;
        };
        let path = &loc.parts[..loc.depth];
        if let Some((row, capture)) = plan.capture(path) {
            match capture {
                Capture::Leaf { leaf, .. } => self.operands[*leaf] = Operand::Null,
                Capture::NullableStruct(slots) => {
                    let scope = if row {
                        plan.row()
                    } else {
                        let Some(scope) = (1..=path.len()).find_map(|n| plan.item(&path[..n]))
                        else {
                            return;
                        };
                        scope
                    };
                    for &slot in slots {
                        self.operands[scope.references()[slot].leaf] = Operand::Null;
                    }
                }
            }
        }
    }
    pub fn evaluate(&mut self, mut loc: Location) -> Result<()> {
        let Some(plan) = self.contract.schema.predicates() else {
            return Ok(());
        };
        let scope = if loc.depth == 0 {
            plan.row()
        } else {
            let Some(scope) = plan.item(&loc.parts[..loc.depth]) else {
                return Ok(());
            };
            scope
        };
        let mut operands = std::mem::take(&mut self.operands);
        let get = |slot: usize| operands[scope.references()[slot].leaf].as_ref();
        let result = scope.evaluate(
            |op, a, b| get(a).compare(get(b), op, |a, b| Ok(a.cmp(b))),
            |id, code| {
                loc.rule = Some(id);
                self.record(loc, code)
            },
        );
        for reference in scope.references() {
            operands[reference.leaf] = Operand::Unavailable;
        }
        self.operands = operands;
        result
    }

    pub fn exact(
        &mut self,
        index: usize,
        mut loc: Location,
        value: predicate::ExactValue,
    ) -> Result<()> {
        use predicate::ExactValue::*;
        let rules = self
            .contract
            .schema
            .exact_rules(index)
            .expect("exact field");
        let finding = match value {
            Ticks(ticks) => rules.check_ticks(ticks),
            Interval(parts) => rules.check_interval(parts),
            Decimal(coefficient) => rules.check_decimal(coefficient),
        };
        if !self.operands.is_empty()
            && !finding.is_some_and(|f| predicate::representation_failure(f.code))
        {
            self.operands[index] = Operand::Exact(value);
        }
        if let Some(f) = finding {
            loc.component = f.component;
            self.record(loc, f.code)?;
        }
        Ok(())
    }

    pub fn scalar(&mut self, index: usize, value: ScalarValue) -> Option<ErrorCode> {
        let field = self.contract.schema.field(index).expect("compiled field");
        let code = field.check_scalar(value);
        if !self.operands.is_empty() && !code.is_some_and(predicate::representation_failure) {
            self.operands[index] = Operand::Scalar(value);
        }
        code
    }
    // Invalid Unicode is a token error only for targets with a text parser.
    pub fn invalid_conversion_text(&self, index: usize) -> ErrorCode {
        if self
            .contract
            .schema
            .exact_rules(index)
            .is_some_and(|rules| !licanius_core::text_conversion::supports_rich(rules.layout()))
        {
            ErrorCode::TypeMismatch
        } else {
            ErrorCode::InvalidToken
        }
    }

    pub fn converted_text(&mut self, index: usize, value: &str) -> Option<ErrorCode> {
        let schema = &self.contract.schema;
        if let Some(rules) = schema.exact_rules(index) {
            let parsed = licanius_core::text_conversion::parse_rich(value, rules, true);
            if !self.operands.is_empty()
                && let Ok(v) = licanius_core::text_conversion::parse_predicate(value, rules, true)
            {
                self.operands[index] = Operand::Exact(v.into());
            }
            return parsed.err();
        }
        match licanius_engine::scalar_conversion::parse_text_value(
            value,
            schema.fields()[index].primitive.into(),
        ) {
            Ok(v) => self.scalar(index, v),
            Err(code) => Some(code),
        }
    }
    pub fn capture_bytes(&mut self, index: usize, value: &[u8]) {
        if !self.operands.is_empty() {
            self.operands[index] = Operand::Text(value.to_vec());
        }
    }

    pub fn text(&mut self, index: usize, value: &str) -> Result<Option<ErrorCode>> {
        self.capture_bytes(index, value.as_bytes());
        let Some(rules) = self.contract.schema.scalar_rules(index) else {
            return Ok(None);
        };
        Ok(rules.check_text(value, &mut self.pattern)?)
    }

    pub fn finish(self) -> Result<Report> {
        self.finish_records(false)
    }

    pub fn finish_records(self, used_issue_batch: bool) -> Result<Report> {
        let mut report = Report::data(self.row, self.count, self.summary.is_some(), self.managed);
        if let Some(mut summary) = self.summary {
            summary.commit();
            let roots = self.contract.bindings.fields.len();
            report.failure_summary = Some(report::summary(
                self.contract,
                summary
                    .groups
                    .iter()
                    .enumerate()
                    .filter(|(_, count)| **count != 0)
                    .filter_map(|(slot, &count)| {
                        let field = slot / ErrorCode::COUNT;
                        let code = ErrorCode::from_tag((slot % ErrorCode::COUNT + 1) as u8)?;
                        Some(((field < roots).then_some(field), code.as_str(), count))
                    }),
            )?);
        }
        // Only fixed field paths can share templates. Match the full
        // declaration path before any name truncation. A fallback row
        // with a source name or a non-field path disables compaction.
        let samples = self.samples.into_sorted_vec();
        let compact = used_issue_batch
            && samples.len() >= 8
            && samples.iter().all(|sample| {
                sample.location.field.is_some()
                    && sample.source_name.is_none()
                    && sample.location.parts[..sample.location.depth]
                        .iter()
                        .all(|part| matches!(part, Segment::Field(_)))
            });
        let mut templates = [0usize; 16];
        let mut refs = Vec::<u32>::new();
        if compact {
            // Two words per retained sample fit in the per-issue staging
            // allowance. Only search the first 16 templates, even for a
            // large detail cap. Further distinct issues travel individually.
            let words = samples
                .len()
                .checked_mul(2)
                .ok_or(CoreError::WorkspaceOverflow)?;
            refs.try_reserve_exact(words)
                .map_err(|_| allocation_error())?;
        }
        for (position, sample) in samples.iter().enumerate() {
            if compact {
                refs.push(sample.row as u32);
                let next = report.errors.len();
                if let Some(index) = templates[..next.min(templates.len())]
                    .iter()
                    .position(|&i| {
                        samples[i].code == sample.code
                            && samples[i].path_order() == sample.path_order()
                    })
                {
                    refs.push(index as u32);
                    continue;
                }
                if next < templates.len() {
                    templates[next] = position;
                }
                refs.push(next as u32);
            }
            let extra = sample.code == ErrorCode::ExtraField;
            let scope = if extra {
                "row"
            } else if sample.location.rule.is_some() && sample.location.depth != 0 {
                "item"
            } else if sample.location.depth == 0 {
                "row"
            } else {
                "field"
            };
            let mut issue = Issue::new(
                self.contract,
                Some(sample.row),
                sample.location.field.filter(|_| !extra),
                if sample.location.malformed {
                    "invalid_json"
                } else {
                    sample.code.as_str()
                },
                scope,
            );
            issue.component = sample.location.component.map(|c| c.as_str().to_owned());
            issue.rule_id = sample
                .location
                .rule
                .map(|id| self.contract.schema.predicates().unwrap().id(id).to_owned());
            let parts = sample.location.parts[..sample.location.depth]
                .iter()
                .filter_map(|part| match part {
                    Segment::Field(id) => {
                        Some(Either::A(self.contract.host.names[*id as usize].as_str()))
                    }
                    Segment::Index(index) => Some(Either::B(*index as u32)),
                    Segment::Extra | Segment::Empty => None,
                });
            (issue.path, issue.path_truncated) = report::bounded_path(parts);
            issue.source_name = sample
                .source_name
                .as_ref()
                .map(|name| name.display().to_owned());
            report.errors.push(issue);
        }
        if compact {
            report.issue_refs = Some(refs.into());
        }
        Ok(report)
    }
}

pub fn check_count(count: usize, max_rows: usize) -> Result<()> {
    if count > max_rows {
        return Err(limit("maxRows", max_rows));
    }
    Ok(())
}
