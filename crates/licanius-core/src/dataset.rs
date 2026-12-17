//! Exact, bounded validation state for a single ordered Arrow call.

use std::{cmp::Ordering, mem::size_of};

use crate::arrow_layout::Values;
use crate::exact::{ExactArrowView, ExactKind};
use crate::nested::{NestedSchema, Node};
use crate::predicate::{ExactValue, Operand};
use crate::{ArrowStorage, CompiledSchema, CoreError, ErrorCode, PrimitiveType, ScalarValue};
use arrow_array::RecordBatch;

/// Signed two's-complement arithmetic, wide enough for u64::MAX Decimal256 rows.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
struct Wide([u64; 5]);

impl Wide {
    fn from_bytes(bytes: [u8; 40]) -> Self {
        Self(std::array::from_fn(|i| {
            u64::from_le_bytes(bytes[i * 8..(i + 1) * 8].try_into().expect("limb width"))
        }))
    }

    fn from_i128(n: i128) -> Self {
        let mut bytes = [if n < 0 { 255 } else { 0 }; 40];
        bytes[..16].copy_from_slice(&n.to_le_bytes());
        Self::from_bytes(bytes)
    }

    fn negative(self) -> bool {
        self.0[4] >> 63 != 0
    }

    fn negate(self) -> Self {
        let mut carry = true;
        Self(self.0.map(|word| {
            let (word, next) = (!word).overflowing_add(u64::from(carry));
            carry = next;
            word
        }))
    }

    fn cmp(self, other: Self) -> Ordering {
        other
            .negative()
            .cmp(&self.negative())
            .then_with(|| self.0.iter().rev().cmp(other.0.iter().rev()))
    }

    fn add(self, other: Self) -> Result<Self, CoreError> {
        let mut carry = false;
        let result = Self(std::array::from_fn(|i| {
            let total = u128::from(self.0[i]) + u128::from(other.0[i]) + u128::from(carry);
            carry = total >> 64 != 0;
            total as u64
        }));
        if self.negative() == other.negative() && result.negative() != self.negative() {
            return Err(CoreError::CountOverflow("dataset sum overflow"));
        }
        Ok(result)
    }

    // The caller supplies a nonnegative single-cell magnitude (at most 253 bits).
    fn scale(self, count: u64) -> Self {
        let mut carry = 0;
        Self(self.0.map(|word| {
            let product = u128::from(word) * u128::from(count) + carry;
            carry = product >> 64;
            product as u64
        }))
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum Domain {
    Integer(i128, i128),
    Float,
    Ticks,
    Decimal(u8),
}

#[derive(Clone, Copy, Debug, PartialEq)]
struct Field {
    column: usize,
    leaf: usize,
    nullable: bool,
    domain: Domain,
}

impl Field {
    fn bind(
        schema: &CompiledSchema,
        nested: Option<&NestedSchema>,
        name: &str,
    ) -> Result<Self, &'static str> {
        let (column, leaf, nullable) = if let Some(tree) = nested {
            let column = tree.root_field_index(name).ok_or("unknown dataset field")?;
            let Node::Struct { fields, .. } = tree.root() else {
                return Err("invalid dataset record root");
            };
            let (node, nullable) = match fields[column].node.as_ref() {
                Node::Nullable { inner, nullable } => (inner.as_ref(), *nullable),
                node => (node, false),
            };
            let Node::Scalar { index } = node else {
                return Err("dataset operands require top-level scalar fields");
            };
            (column, *index, nullable)
        } else {
            let column = schema.field_index(name).ok_or("unknown dataset field")?;
            (column, column, schema.fields()[column].nullable)
        };
        if schema.arrow_storage(leaf) != ArrowStorage::Flat {
            return Err("dataset operands require unencoded fields");
        }
        let spec = &schema.fields()[leaf];
        let domain = if let Some(rule) = schema.exact_rules(leaf) {
            match rule.layout().kind {
                ExactKind::Decimal { precision, .. } => Domain::Decimal(precision),
                ExactKind::Interval(_) => return Err("intervals are unsupported dataset operands"),
                _ => Domain::Ticks,
            }
        } else {
            use PrimitiveType::*;
            macro_rules! integer {
                ($ty:ty) => {
                    Domain::Integer(<$ty>::MIN as i128, <$ty>::MAX as i128)
                };
            }
            match spec.primitive {
                UInt8 => integer!(u8),
                UInt16 => integer!(u16),
                UInt32 => integer!(u32),
                UInt64 => integer!(u64),
                Int8 => integer!(i8),
                Int16 => integer!(i16),
                Int32 => integer!(i32),
                Int64 => integer!(i64),
                Float32 | Float64 => Domain::Float,
                _ => return Err("unsupported dataset operand type"),
            }
        };
        Ok(Self {
            column,
            leaf,
            nullable,
            domain,
        })
    }

    fn read(
        self,
        schema: &CompiledSchema,
        batch: &RecordBatch,
        row: usize,
    ) -> Result<Value, CoreError> {
        let array = batch.column(self.column).as_ref();
        if array.is_null(row) {
            return Ok(if self.nullable {
                Value::Null
            } else {
                Value::Unavailable
            });
        }
        if let Some(rule) = schema.exact_rules(self.leaf) {
            return Ok(
                match ExactArrowView::new(array, rule, false)?.predicate_value(row) {
                    Operand::Exact(ExactValue::Ticks(ticks)) => Value::Integer(i128::from(ticks)),
                    Operand::Exact(ExactValue::Decimal(value)) => {
                        let mut bytes = [if value.is_negative() { 255 } else { 0 }; 40];
                        bytes[..32].copy_from_slice(&value.to_le_bytes());
                        Value::Decimal(Wide::from_bytes(bytes))
                    }
                    _ => Value::Unavailable,
                },
            );
        }
        Ok(
            match Values::new(array, schema.fields()[self.leaf].primitive)?.scalar(row) {
                ScalarValue::Signed(value) => Value::Integer(value.into()),
                ScalarValue::Unsigned(value) => Value::Integer(value.into()),
                ScalarValue::Float(value) if value.is_finite() => Value::Float(value),
                _ => Value::Unavailable,
            },
        )
    }
}

#[derive(Clone, Copy, Debug)]
enum Value {
    Integer(i128),
    Decimal(Wide),
    Float(f64),
    Null,
    Unavailable,
}

impl Value {
    fn cmp(self, other: Self) -> Option<Ordering> {
        match (self, other) {
            (Self::Integer(a), Self::Integer(b)) => Some(a.cmp(&b)),
            (Self::Decimal(a), Self::Decimal(b)) => Some(a.cmp(b)),
            (Self::Float(a), Self::Float(b)) => a.partial_cmp(&b),
            _ => None,
        }
    }

    fn exact(self) -> Option<Wide> {
        match self {
            Self::Integer(value) => Some(Wide::from_i128(value)),
            Self::Decimal(value) => Some(value),
            _ => None,
        }
    }
}

pub type Literal = (bool, [u8; 40]);

#[derive(Clone, Debug, PartialEq)]
struct Bounds {
    lower: Option<Wide>,
    upper: Option<Wide>,
}

impl Bounds {
    fn compile(
        lower: Option<Literal>,
        upper: Option<Literal>,
        domain: Option<Domain>,
    ) -> Result<Self, &'static str> {
        let (decimal, low, high) = match domain {
            None => (
                false,
                Wide::default(),
                Wide::from_i128(i128::from(u64::MAX)),
            ),
            Some(Domain::Integer(lo, hi)) => (
                false,
                Wide::from_i128(-lo).scale(u64::MAX).negate(),
                Wide::from_i128(hi).scale(u64::MAX),
            ),
            Some(Domain::Decimal(precision)) => {
                let magnitude = Wide::from_i128(1);
                let ten_pow = (0..precision).fold(magnitude, |value, _| value.scale(10));
                let max = ten_pow
                    .add(Wide::from_i128(-1))
                    .expect("decimal precision")
                    .scale(u64::MAX);
                (true, max.negate(), max)
            }
            _ => return Err("group sums require an integer or decimal operand"),
        };
        let convert = |(tag, bytes)| {
            let value = Wide::from_bytes(bytes);
            if tag != decimal || value.cmp(low).is_lt() || value.cmp(high).is_gt() {
                Err("dataset bound is outside the exact total domain")
            } else {
                Ok(value)
            }
        };
        let lower = lower.map(convert).transpose()?;
        let upper = upper.map(convert).transpose()?;
        if (lower.is_none() && upper.is_none())
            || lower.zip(upper).is_some_and(|(lo, hi)| lo.cmp(hi).is_gt())
        {
            return Err("dataset bounds require a nonempty inclusive range");
        }
        Ok(Self { lower, upper })
    }

    fn fails(&self, value: Wide) -> bool {
        self.lower.is_some_and(|lo| value.cmp(lo).is_lt())
            || self.upper.is_some_and(|hi| value.cmp(hi).is_gt())
    }
}

#[derive(Clone, Debug, PartialEq)]
enum Operation {
    Monotonic(bool),
    Step(i128),
    Count(Bounds),
    Sum(Bounds),
}

#[derive(Clone, Debug, PartialEq)]
struct Rule {
    id: String,
    field: Option<usize>,
    group: Option<usize>,
    fail_null: bool,
    operation: Operation,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Plan {
    fields: Vec<Field>,
    groups: Vec<Vec<usize>>,
    rules: Vec<Rule>,
}

pub struct Declaration<'a> {
    pub kind: &'a str,
    pub id: &'a str,
    pub field: Option<&'a str>,
    pub keys: Vec<&'a str>,
    pub fail_null: bool,
    pub strict: bool,
    pub step: i128,
    pub lower: Option<Literal>,
    pub upper: Option<Literal>,
}

impl Plan {
    pub fn compile(
        schema: &CompiledSchema,
        nested: Option<&NestedSchema>,
        declarations: Vec<Declaration<'_>>,
    ) -> Result<Self, &'static str> {
        if declarations.len() > 128 {
            return Err("too many dataset rules");
        }
        let mut plan = Self::default();
        for declaration in declarations {
            let id = declaration.id;
            if !crate::predicate::valid_id(id)
                || plan.rules.iter().any(|rule| rule.id == id)
                || schema
                    .predicates()
                    .is_some_and(|predicates| predicates.contains_id(id))
            {
                return Err("invalid or duplicate dataset rule ID");
            }
            let mut bind = |name| {
                let field = Field::bind(schema, nested, name)?;
                Ok::<_, &'static str>(
                    plan.fields
                        .iter()
                        .position(|item| item.column == field.column)
                        .unwrap_or_else(|| {
                            plan.fields.push(field);
                            plan.fields.len() - 1
                        }),
                )
            };
            let field = declaration.field.map(&mut bind).transpose()?;
            let keys = declaration
                .keys
                .into_iter()
                .map(bind)
                .collect::<Result<Vec<_>, _>>()?;
            let domain = field.map(|index| plan.fields[index].domain);
            let group = if matches!(declaration.kind, "GroupSum" | "GroupCount") {
                if !(1..=8).contains(&keys.len())
                    || keys.iter().enumerate().any(|(i, key)| {
                        let field = plan.fields[*key];
                        field.nullable
                            || matches!(field.domain, Domain::Float)
                            || keys[..i].contains(key)
                    })
                {
                    return Err("dataset keys require distinct nonnullable ordered fields");
                }
                Some(
                    plan.groups
                        .iter()
                        .position(|group| *group == keys)
                        .unwrap_or_else(|| {
                            plan.groups.push(keys);
                            plan.groups.len() - 1
                        }),
                )
            } else {
                None
            };
            let operation = match (declaration.kind, domain) {
                ("Monotonic", Some(_)) => Operation::Monotonic(declaration.strict),
                ("SequenceStep", Some(Domain::Integer(lo, hi)))
                    if (lo - hi..=hi - lo).contains(&declaration.step) =>
                {
                    Operation::Step(declaration.step)
                }
                ("GroupCount", None) => {
                    Operation::Count(Bounds::compile(declaration.lower, declaration.upper, None)?)
                }
                ("GroupSum", Some(domain)) => Operation::Sum(Bounds::compile(
                    declaration.lower,
                    declaration.upper,
                    Some(domain),
                )?),
                _ => return Err("invalid dataset declaration or operand domain"),
            };
            plan.rules.push(Rule {
                id: id.into(),
                field,
                group,
                fail_null: declaration.fail_null,
                operation,
            });
        }
        Ok(plan)
    }

    pub fn retained_bytes(&self) -> usize {
        size_of::<Self>()
            + self.fields.capacity() * size_of::<Field>()
            + self.groups.capacity() * size_of::<Vec<usize>>()
            + self
                .groups
                .iter()
                .map(|keys| keys.capacity() * size_of::<usize>())
                .sum::<usize>()
            + self.rules.capacity() * size_of::<Rule>()
            + self
                .rules
                .iter()
                .map(|rule| rule.id.capacity())
                .sum::<usize>()
    }

    pub fn id(&self, ordinal: usize) -> &str {
        &self.rules[ordinal].id
    }

    pub fn capacity(
        &self,
        root_fields: usize,
        cap: usize,
        summarize: bool,
    ) -> Result<Capacity, CoreError> {
        Capacity::for_slots(
            [self.fields.len(); 2],
            self.groups.len(),
            self.rules.len(),
            cap,
            if summarize {
                Summary::required_bytes(root_fields)?
            } else {
                0
            },
        )
    }
}

#[derive(Clone, Copy, Default)]
pub struct Capacity {
    pub state: usize,
    pub samples: usize,
    pub summary: usize,
    pub total: usize,
}

impl Capacity {
    fn for_slots(
        values: [usize; 2],
        groups: usize,
        sums: usize,
        cap: usize,
        summary: usize,
    ) -> Result<Self, CoreError> {
        let overflow = || CoreError::WorkspaceOverflow;
        let state = [
            size_of::<Workspace>(),
            size_of::<[Wide; 8]>(), // Temporary lexicographic key for the current row.
            values[0]
                .checked_add(values[1])
                .and_then(|slots| slots.checked_mul(size_of::<Value>()))
                .ok_or_else(overflow)?,
            size_of::<Group>()
                .checked_mul(groups)
                .ok_or_else(overflow)?,
            size_of::<Option<Wide>>()
                .checked_mul(sums)
                .ok_or_else(overflow)?,
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
        .ok_or_else(overflow)?;
        let samples = size_of::<Sample>().checked_mul(cap).ok_or_else(overflow)?;
        let total = state
            .checked_add(samples)
            .and_then(|bytes| bytes.checked_add(summary))
            .ok_or_else(overflow)?;
        Ok(Self {
            state,
            samples,
            summary,
            total,
        })
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Transition {
    Same,
    New,
    Close,
    Reversed,
    Disabled,
}

struct Group {
    key: [Wide; 8],
    count: u64,
    transition: Transition,
}

pub struct Sample {
    pub row: u64,
    pub field: Option<usize>,
    pub code: ErrorCode,
    pub rule: usize,
}

pub struct Workspace {
    previous: Vec<Value>,
    current: Vec<Value>,
    groups: Vec<Group>,
    sums: Vec<Option<Wide>>,
    rows: u64,
    pub error_count: u64,
    pub samples: Vec<Sample>,
    pub counts: Option<Summary>,
    pub capacity: Capacity,
    pub cap: usize,
}

impl Workspace {
    pub fn new(
        plan: &Plan,
        root_fields: usize,
        cap: usize,
        summarize: bool,
    ) -> Result<Self, CoreError> {
        fn allocate<T>(len: usize, init: impl FnMut() -> T) -> Result<Vec<T>, CoreError> {
            let mut values = Vec::new();
            values.try_reserve_exact(len).map_err(|_| {
                CoreError::Reservation("could not reserve ordered dataset workspace")
            })?;
            values.resize_with(len, init);
            Ok(values)
        }
        let mut samples = Vec::new();
        samples
            .try_reserve_exact(cap)
            .map_err(|_| CoreError::Reservation("could not reserve dataset samples"))?;
        let mut workspace = Self {
            previous: allocate(plan.fields.len(), || Value::Unavailable)?,
            current: allocate(plan.fields.len(), || Value::Unavailable)?,
            groups: allocate(plan.groups.len(), || Group {
                key: [Wide::default(); 8],
                count: 0,
                transition: Transition::New,
            })?,
            sums: allocate(plan.rules.len(), || Some(Wide::default()))?,
            rows: 0,
            error_count: 0,
            samples,
            counts: summarize.then(|| Summary::new(root_fields)).transpose()?,
            capacity: Capacity::default(),
            cap,
        };
        workspace.capacity = Capacity::for_slots(
            [workspace.previous.capacity(), workspace.current.capacity()],
            workspace.groups.capacity(),
            workspace.sums.capacity(),
            workspace.samples.capacity(),
            workspace.counts.as_ref().map_or(0, |counts| {
                counts.0.capacity() * size_of::<[u64; SUMMARY_CODES.len()]>()
            }),
        )?;
        Ok(workspace)
    }

    pub fn scan(
        &mut self,
        plan: &Plan,
        schema: &CompiledSchema,
        batch: &RecordBatch,
        check_signals: &mut dyn FnMut() -> bool,
    ) -> Result<bool, CoreError> {
        for row in 0..batch.num_rows() {
            if row % 4096 == 0 && !check_signals() {
                return Ok(false);
            }
            for (slot, field) in self.current.iter_mut().zip(&plan.fields) {
                *slot = field.read(schema, batch, row)?;
            }
            self.advance(plan)?;
            self.rows = self
                .rows
                .checked_add(1)
                .ok_or(CoreError::CountOverflow("dataset row count overflow"))?;
            std::mem::swap(&mut self.previous, &mut self.current);
        }
        Ok(true)
    }

    fn advance(&mut self, plan: &Plan) -> Result<(), CoreError> {
        for (group, keys) in self.groups.iter_mut().zip(&plan.groups) {
            if group.transition == Transition::Disabled {
                continue;
            }
            let mut key = [Wide::default(); 8];
            let mut available = true;
            for (slot, index) in key.iter_mut().zip(keys) {
                if let Some(value) = self.current[*index].exact() {
                    *slot = value;
                } else {
                    available = false;
                    break;
                }
            }
            group.transition = if !available {
                Transition::Disabled
            } else if group.count == 0 {
                Transition::New
            } else {
                match key
                    .iter()
                    .zip(group.key)
                    .map(|(a, b)| a.cmp(b))
                    .find(|order| !order.is_eq())
                {
                    Some(Ordering::Less) => Transition::Reversed,
                    Some(Ordering::Greater) => Transition::Close,
                    _ => Transition::Same,
                }
            };
            group.key = key;
        }
        self.close(plan, false)?;
        for group in &mut self.groups {
            match group.transition {
                Transition::Close | Transition::New => group.count = 1,
                Transition::Same => {
                    group.count = group
                        .count
                        .checked_add(1)
                        .ok_or(CoreError::CountOverflow("dataset group count overflow"))?
                }
                _ => {}
            }
        }
        for (ordinal, rule) in plan.rules.iter().enumerate() {
            let field = rule.field.map(|slot| plan.fields[slot].column);
            let value = rule
                .field
                .map_or(Value::Unavailable, |slot| self.current[slot]);
            let code = if let Some(group) = rule.group {
                match self.groups[group].transition {
                    Transition::Reversed => Some((None, ErrorCode::GroupKeyOrder)),
                    Transition::Disabled => None,
                    transition => {
                        if let Operation::Sum(_) = rule.operation {
                            if matches!(transition, Transition::New | Transition::Close) {
                                self.sums[ordinal] = Some(Wide::default());
                            }
                            match value {
                                Value::Null if !rule.fail_null => {}
                                _ => {
                                    self.sums[ordinal] = self.sums[ordinal]
                                        .zip(value.exact())
                                        .map(|(sum, value)| sum.add(value))
                                        .transpose()?
                                }
                            }
                            if matches!(value, Value::Null) && rule.fail_null {
                                self.record(self.rows, field, ErrorCode::DatasetNull, ordinal)?;
                            }
                        }
                        None
                    }
                }
            } else if matches!(value, Value::Null) && rule.fail_null {
                Some((field, ErrorCode::DatasetNull))
            } else {
                let previous = self.previous[rule.field.expect("adjacent operand")];
                match rule.operation {
                    Operation::Monotonic(strict)
                        if value
                            .cmp(previous)
                            .is_some_and(|cmp| cmp.is_lt() || strict && cmp.is_eq()) =>
                    {
                        Some((field, ErrorCode::NotMonotonic))
                    }
                    Operation::Step(step) if matches!((value, previous), (Value::Integer(a), Value::Integer(b)) if a - b != step) => {
                        Some((field, ErrorCode::SequenceStep))
                    }
                    _ => None,
                }
            };
            if let Some((field, code)) = code {
                self.record(self.rows, field, code, ordinal)?;
            }
        }
        for group in &mut self.groups {
            if group.transition == Transition::Reversed {
                group.transition = Transition::Disabled;
            }
        }
        Ok(())
    }

    pub fn finish(&mut self, plan: &Plan) -> Result<(), CoreError> {
        self.close(plan, true)
    }

    fn close(&mut self, plan: &Plan, eof: bool) -> Result<(), CoreError> {
        for (ordinal, rule) in plan.rules.iter().enumerate() {
            let Some(group) = rule.group.map(|index| &self.groups[index]) else {
                continue;
            };
            if if eof {
                group.count != 0 && group.transition != Transition::Disabled
            } else {
                group.transition == Transition::Close
            } {
                let code = match &rule.operation {
                    Operation::Count(bounds)
                        if bounds.fails(Wide::from_i128(group.count.into())) =>
                    {
                        Some(ErrorCode::GroupCountBounds)
                    }
                    Operation::Sum(bounds)
                        if self.sums[ordinal].is_some_and(|sum| bounds.fails(sum)) =>
                    {
                        Some(ErrorCode::GroupSumBounds)
                    }
                    _ => None,
                };
                if let Some(code) = code {
                    self.record(self.rows - 1, None, code, ordinal)?;
                }
            }
        }
        Ok(())
    }

    fn record(
        &mut self,
        row: u64,
        field: Option<usize>,
        code: ErrorCode,
        rule: usize,
    ) -> Result<(), CoreError> {
        self.error_count = self
            .error_count
            .checked_add(1)
            .ok_or(CoreError::CountOverflow("dataset error count overflow"))?;
        if self.samples.len() < self.cap {
            self.samples.push(Sample {
                row,
                field,
                code,
                rule,
            });
        }
        if let Some(counts) = &mut self.counts {
            counts.add(field, code)?;
        }
        Ok(())
    }
}

const SUMMARY_CODES: [ErrorCode; 6] = [
    ErrorCode::DatasetNull,
    ErrorCode::GroupCountBounds,
    ErrorCode::GroupKeyOrder,
    ErrorCode::GroupSumBounds,
    ErrorCode::NotMonotonic,
    ErrorCode::SequenceStep,
];

pub struct Summary(Vec<[u64; SUMMARY_CODES.len()]>);

impl Summary {
    fn required_bytes(fields: usize) -> Result<usize, CoreError> {
        fields
            .checked_add(1)
            .and_then(|groups| groups.checked_mul(size_of::<[u64; SUMMARY_CODES.len()]>()))
            .ok_or(CoreError::WorkspaceOverflow)
    }

    fn new(fields: usize) -> Result<Self, CoreError> {
        Self::required_bytes(fields)?;
        let mut slots = Vec::new();
        slots
            .try_reserve_exact(fields + 1)
            .map_err(|_| CoreError::Reservation("could not reserve dataset summary"))?;
        slots.resize(fields + 1, [0; SUMMARY_CODES.len()]);
        Ok(Self(slots))
    }

    fn add(&mut self, field: Option<usize>, code: ErrorCode) -> Result<(), CoreError> {
        let group = field.unwrap_or(self.0.len() - 1);
        let index = code as usize - ErrorCode::DatasetNull as usize;
        let count = &mut self.0[group][index];
        *count = count
            .checked_add(1)
            .ok_or(CoreError::CountOverflow("dataset summary count overflow"))?;
        Ok(())
    }

    pub fn entries(&self) -> impl Iterator<Item = (Option<usize>, ErrorCode, u64)> + '_ {
        self.0.iter().enumerate().flat_map(|(group, counts)| {
            let field = (group != self.0.len() - 1).then_some(group);
            SUMMARY_CODES
                .into_iter()
                .zip(counts)
                .filter_map(move |(code, &count)| (count != 0).then_some((field, code, count)))
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn widened_signed_totals_cross_limb_and_cell_boundaries() {
        let single = Wide::from_i128(1);
        let maximum = (0..76)
            .fold(single, |value, _| value.scale(10))
            .add(single.negate())
            .unwrap();
        let full = maximum.scale(u64::MAX);
        assert!(full.cmp(maximum).is_gt());
        assert!(!full.negative());
        assert_eq!(full.add(full.negate()).unwrap(), Wide::default());
        assert_eq!(
            maximum.add(maximum).unwrap().add(maximum.negate()).unwrap(),
            maximum
        );
        let signed_max = Wide([u64::MAX, u64::MAX, u64::MAX, u64::MAX, i64::MAX as u64]);
        let signed_min = Wide([0, 0, 0, 0, 1 << 63]);
        assert!(matches!(
            signed_max.add(single),
            Err(CoreError::CountOverflow(_))
        ));
        assert!(matches!(
            signed_min.add(single.negate()),
            Err(CoreError::CountOverflow(_))
        ));
        assert!(signed_min.cmp(full.negate()).is_lt());
    }

    #[test]
    fn row_group_and_capacity_overflow_are_distinct() {
        use arrow_array::{ArrayRef, Int64Array};
        use std::sync::Arc;

        let schema = CompiledSchema::new(vec![crate::FieldSpec {
            name: "key".into(),
            primitive: PrimitiveType::Int64,
            nullable: false,
            lower: None,
            upper: None,
            rules: crate::FieldRules::default(),
        }])
        .unwrap();
        let plan = Plan {
            fields: vec![Field::bind(&schema, None, "key").unwrap()],
            groups: vec![vec![0]],
            ..Plan::default()
        };
        let values: ArrayRef = Arc::new(Int64Array::from(vec![7]));
        let batch = RecordBatch::try_from_iter([("key", values)]).unwrap();
        let mut workspace = Workspace::new(&plan, 1, 0, false).unwrap();
        workspace.rows = u64::MAX;
        assert!(matches!(
            workspace.scan(&plan, &schema, &batch, &mut || true),
            Err(CoreError::CountOverflow("dataset row count overflow"))
        ));
        workspace.groups[0].count = u64::MAX;
        assert!(matches!(
            workspace.scan(&plan, &schema, &batch, &mut || true),
            Err(CoreError::CountOverflow("dataset group count overflow"))
        ));
        assert!(matches!(
            plan.capacity(1, usize::MAX, false),
            Err(CoreError::WorkspaceOverflow)
        ));
        assert!(matches!(
            plan.capacity(usize::MAX, 0, true),
            Err(CoreError::WorkspaceOverflow)
        ));
    }

    #[test]
    fn fixed_report_and_summary_counts_fail_on_overflow() {
        let mut workspace = Workspace::new(&Plan::default(), 1, 0, true).unwrap();
        workspace.error_count = u64::MAX;
        assert!(matches!(
            workspace.record(0, Some(0), ErrorCode::DatasetNull, 0),
            Err(CoreError::CountOverflow(_))
        ));
        let summary = workspace.counts.as_mut().unwrap();
        summary.0[0][0] = u64::MAX;
        assert!(matches!(
            summary.add(Some(0), ErrorCode::DatasetNull),
            Err(CoreError::CountOverflow(_))
        ));
    }
}
