//! Exact, bounded validation state for a single ordered Arrow call.

use std::{cmp::Ordering, mem::size_of};

use crate::arrow_layout::Values;
use crate::exact::ExactArrowView;
use crate::nested::NestedSchema;
use crate::predicate::{ExactValue, Operand};
use crate::{ArrowStorage, CompiledSchema, CoreError, ErrorCode, ScalarValue};
use arrow_array::RecordBatch;

pub use licanius_engine::dataset::Declaration;
use licanius_engine::dataset::{Field, OperandSpec, Operation, Plan as SharedPlan, Rule, Wide};

fn read(
    field: Field,
    schema: &CompiledSchema,
    batch: &RecordBatch,
    row: usize,
) -> Result<Value, CoreError> {
    let array = batch.column(field.column).as_ref();
    if array.is_null(row) {
        return Ok(if field.nullable {
            Value::Null
        } else {
            Value::Unavailable
        });
    }
    if let Some(rule) = schema.exact_rules(field.leaf) {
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
    Ok(scalar(
        Values::new(array, schema.fields()[field.leaf].primitive)?.scalar(row),
    ))
}

fn scalar(value: ScalarValue) -> Value {
    match value {
        ScalarValue::Signed(value) => Value::Integer(value.into()),
        ScalarValue::Unsigned(value) => Value::Integer(value.into()),
        ScalarValue::Float(value) if value.is_finite() => Value::Float(value),
        _ => Value::Unavailable,
    }
}

fn adjacent(rule: &Rule, value: Value, previous: Value) -> Option<ErrorCode> {
    if matches!(value, Value::Null) && rule.fail_null {
        return Some(ErrorCode::DatasetNull);
    }
    match rule.operation {
        Operation::Monotonic(strict)
            if value
                .cmp(previous)
                .is_some_and(|cmp| cmp.is_lt() || strict && cmp.is_eq()) =>
        {
            Some(ErrorCode::NotMonotonic)
        }
        Operation::Step(step) if matches!((value, previous), (Value::Integer(a), Value::Integer(b)) if a - b != step) => {
            Some(ErrorCode::SequenceStep)
        }
        _ => None,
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
            (Self::Decimal(a), Self::Decimal(b)) => Some(a.compare(b)),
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

#[derive(Clone, Debug, Default, PartialEq)]
#[repr(transparent)]
pub struct Plan(SharedPlan);

impl Plan {
    pub fn compile(
        schema: &CompiledSchema,
        nested: Option<&NestedSchema>,
        declarations: Vec<Declaration<'_>>,
    ) -> Result<Self, &'static str> {
        SharedPlan::compile(
            nested.map(NestedSchema::logical),
            |name| {
                let index = schema.field_index(name)?;
                Some((index, schema.fields()[index].nullable))
            },
            |index| {
                Some(OperandSpec {
                    primitive: schema.fields().get(index)?.primitive.into(),
                    exact: schema.exact_rules(index).map(|rule| rule.layout().kind),
                    encoded: schema.arrow_storage(index) != ArrowStorage::Flat,
                })
            },
            |id| schema.predicates().is_some_and(|plan| plan.contains_id(id)),
            declarations,
        )
        .map(Self)
    }

    pub fn retained_bytes(&self) -> usize {
        self.0.retained_bytes()
    }

    pub fn id(&self, ordinal: usize) -> &str {
        self.0.id(ordinal)
    }

    pub fn capacity(
        &self,
        root_fields: usize,
        cap: usize,
        summarize: bool,
    ) -> Result<Capacity, CoreError> {
        Capacity::for_slots(
            [self.0.fields().len(); 2],
            self.0.groups().len(),
            self.0.rules().len(),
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
            previous: allocate(plan.0.fields().len(), || Value::Unavailable)?,
            current: allocate(plan.0.fields().len(), || Value::Unavailable)?,
            groups: allocate(plan.0.groups().len(), || Group {
                key: [Wide::default(); 8],
                count: 0,
                transition: Transition::New,
            })?,
            sums: allocate(plan.0.rules().len(), || Some(Wide::default()))?,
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
        // A single adjacent operand needs only the previous value across batches.
        // Borrow the sliced primitive view once, retaining no producer buffers.
        if let [field] = plan.0.fields()
            && self.groups.is_empty()
            && schema.exact_rules(field.leaf).is_none()
            && batch.num_rows() != 0
        {
            let array = batch.column(field.column).as_ref();
            let values = Values::new(array, schema.fields()[field.leaf].primitive)?;
            let nulls = array.nulls();
            for row in 0..batch.num_rows() {
                if row % 4096 == 0 && !check_signals() {
                    return Ok(false);
                }
                let value = if nulls.is_some_and(|mask| mask.is_null(row)) {
                    if field.nullable {
                        Value::Null
                    } else {
                        Value::Unavailable
                    }
                } else {
                    scalar(values.scalar(row))
                };
                for (ordinal, rule) in plan.0.rules().iter().enumerate() {
                    if let Some(code) = adjacent(rule, value, self.previous[0]) {
                        self.record(self.rows, Some(field.column), code, ordinal)?;
                    }
                }
                self.increment_rows()?;
                self.previous[0] = value;
            }
            return Ok(true);
        }
        for row in 0..batch.num_rows() {
            if row % 4096 == 0 && !check_signals() {
                return Ok(false);
            }
            for (slot, field) in self.current.iter_mut().zip(plan.0.fields()) {
                *slot = read(*field, schema, batch, row)?;
            }
            self.advance(plan)?;
            self.increment_rows()?;
            std::mem::swap(&mut self.previous, &mut self.current);
        }
        Ok(true)
    }

    fn increment_rows(&mut self) -> Result<(), CoreError> {
        self.rows = self
            .rows
            .checked_add(1)
            .ok_or(CoreError::CountOverflow("dataset row count overflow"))?;
        Ok(())
    }

    fn advance(&mut self, plan: &Plan) -> Result<(), CoreError> {
        for (group, keys) in self.groups.iter_mut().zip(plan.0.groups()) {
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
                    .map(|(a, b)| a.compare(b))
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
        for (ordinal, rule) in plan.0.rules().iter().enumerate() {
            let field = rule.field.map(|slot| plan.0.fields()[slot].column);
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
                                        .map(|(sum, value)| {
                                            sum.try_add(value).map_err(CoreError::from_engine)
                                        })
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
            } else {
                let previous = self.previous[rule.field.expect("adjacent operand")];
                adjacent(rule, value, previous).map(|code| (field, code))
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
        for (ordinal, rule) in plan.0.rules().iter().enumerate() {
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
            .try_add(single.negate())
            .unwrap();
        let full = maximum.scale(u64::MAX);
        assert!(full.compare(maximum).is_gt());
        assert!(full.compare(Wide::default()).is_gt());
        assert_eq!(full.try_add(full.negate()).unwrap(), Wide::default());
        assert_eq!(
            maximum
                .try_add(maximum)
                .unwrap()
                .try_add(maximum.negate())
                .unwrap(),
            maximum
        );
        let signed_max = Wide([u64::MAX, u64::MAX, u64::MAX, u64::MAX, i64::MAX as u64]);
        let signed_min = Wide([0, 0, 0, 0, 1 << 63]);
        assert!(matches!(
            signed_max.try_add(single),
            Err(licanius_engine::EngineError::CountOverflow(_))
        ));
        assert!(matches!(
            signed_min.try_add(single.negate()),
            Err(licanius_engine::EngineError::CountOverflow(_))
        ));
        assert!(signed_min.compare(full.negate()).is_lt());
    }

    #[test]
    fn row_group_and_capacity_overflow_are_distinct() {
        use arrow_array::{ArrayRef, Int64Array};
        use std::sync::Arc;

        let schema = CompiledSchema::new(vec![crate::FieldSpec {
            name: "key".into(),
            primitive: crate::PrimitiveType::Int64,
            nullable: false,
            lower: None,
            upper: None,
            rules: crate::FieldRules::default(),
        }])
        .unwrap();
        let plan = Plan::compile(
            &schema,
            None,
            vec![Declaration {
                kind: "GroupCount",
                id: "count",
                field: None,
                keys: vec!["key"],
                fail_null: false,
                strict: false,
                step: 0,
                lower: Some((false, [0; 40])),
                upper: None,
            }],
        )
        .unwrap();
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
