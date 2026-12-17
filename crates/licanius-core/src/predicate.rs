//! Compiled row and list-item comparisons.
pub(crate) mod arrow;

use std::cmp::Ordering;

use licanius_engine::predicate::Plan as SharedPlan;
#[cfg(feature = "capture-index-test")]
pub use licanius_engine::predicate::capture_index_test;
pub(crate) use licanius_engine::predicate::valid_id;
pub use licanius_engine::predicate::{
    Capture, Declaration, Instruction, Reference, Scope, Step, Truth, compare_scalar,
    representation_failure,
};

use crate::nested::{NestedSchema, Segment};
use crate::{ArrowStorage, CompiledField, CompiledSchema, ScalarValue};

// Bounded expression recursion and temporary canonical operands.
pub const STACK_BYTES: usize = 8192;

pub fn stack_bytes(schema: &CompiledSchema) -> usize {
    if schema.predicates().is_some() {
        STACK_BYTES
    } else {
        0
    }
}

#[derive(Clone, Debug, PartialEq)]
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
            |left, right, op| check_types(schema, left, right, op),
            declarations,
        )
        .map(Self)
    }

    pub fn row(&self) -> &Scope {
        self.0.row()
    }

    pub fn item(&self, path: &[Segment]) -> Option<&Scope> {
        self.0.item(path)
    }

    pub fn capture(&self, path: &[Segment]) -> Option<(bool, &Capture)> {
        self.0.capture(path)
    }

    pub fn host_operand_slots(&self) -> (usize, usize) {
        self.0.host_operand_slots()
    }

    pub fn retained_bytes(&self) -> usize {
        self.0.retained_bytes()
    }

    pub(crate) fn contains_id(&self, id: &str) -> bool {
        self.0.contains_id(id)
    }

    pub fn id(&self, index: u8) -> &str {
        self.0.id(index)
    }
}

fn check_types(
    schema: &CompiledSchema,
    left: usize,
    right: usize,
    op: u8,
) -> Result<(), &'static str> {
    use crate::{PrimitiveType::*, exact::ExactKind::Interval};
    if [left, right]
        .iter()
        .any(|&index| schema.arrow_storage(index) != ArrowStorage::Flat)
    {
        return Err("predicate operands must be unencoded");
    }
    let ordered = match (schema.exact_rules(left), schema.exact_rules(right)) {
        (Some(left), Some(right)) if left.layout() == right.layout() => {
            !matches!(left.layout().kind, Interval(_))
        }
        (None, None) if schema.fields()[left].primitive == schema.fields()[right].primitive => {
            !matches!(
                schema.fields()[left].primitive,
                Bool | Utf8 | LargeUtf8 | Binary | LargeBinary
            )
        }
        _ => return Err("predicate operands require matching canonical scalar types"),
    };
    if op > 1 && !ordered {
        return Err("predicate operand type only supports equality");
    }
    Ok(())
}

/// Only valid canonical values appear in a comparison.
#[derive(Clone, Copy)]
pub enum ExactValue {
    Ticks(i64),
    Decimal(arrow_buffer::i256),
    Interval([i64; 3]),
}

impl From<crate::text_conversion::RichValue> for ExactValue {
    fn from(value: crate::text_conversion::RichValue) -> Self {
        use crate::text_conversion::RichValue;
        match value {
            RichValue::Date(value) => Self::Ticks(i64::from(value)),
            RichValue::Timestamp { ticks, .. } => Self::Ticks(ticks),
            RichValue::Decimal { coefficient, .. } => Self::Decimal(coefficient),
        }
    }
}

impl ExactValue {
    pub fn compare(self, other: Self) -> Option<Ordering> {
        match (self, other) {
            (Self::Ticks(a), Self::Ticks(b)) => Some(a.cmp(&b)),
            (Self::Decimal(a), Self::Decimal(b)) => Some(a.cmp(&b)),
            (Self::Interval(a), Self::Interval(b)) => Some(a.cmp(&b)),
            _ => None,
        }
    }
}

#[derive(Clone, Copy)]
pub enum Operand<T> {
    Unavailable,
    Null,
    Scalar(ScalarValue),
    Exact(ExactValue),
    Text(T),
}

impl<T> Operand<T> {
    fn map_text<U>(self, map: impl FnOnce(T) -> U) -> Operand<U> {
        match self {
            Self::Unavailable => Operand::Unavailable,
            Self::Null => Operand::Null,
            Self::Scalar(value) => Operand::Scalar(value),
            Self::Exact(value) => Operand::Exact(value),
            Self::Text(value) => Operand::Text(map(value)),
        }
    }

    pub fn scalar(field: CompiledField<'_>, value: ScalarValue) -> Self {
        if field
            .check_scalar(value)
            .is_some_and(representation_failure)
        {
            Self::Unavailable
        } else {
            Self::Scalar(value)
        }
    }

    pub fn as_ref(&self) -> Operand<&T> {
        match self {
            Self::Unavailable => Operand::Unavailable,
            Self::Null => Operand::Null,
            Self::Scalar(value) => Operand::Scalar(*value),
            Self::Exact(value) => Operand::Exact(*value),
            Self::Text(value) => Operand::Text(value),
        }
    }

    pub fn compare<E>(
        self,
        other: Self,
        operator: u8,
        text: impl FnOnce(T, T) -> Result<Ordering, E>,
    ) -> Result<Truth, E> {
        let ordering = match (self, other) {
            (Self::Unavailable, _) | (_, Self::Unavailable) => return Ok(Truth::Unavailable),
            (Self::Null, _) | (_, Self::Null) => return Ok(Truth::Unknown),
            (Self::Scalar(a), Self::Scalar(b)) => compare_scalar(a, b),
            (Self::Exact(a), Self::Exact(b)) => a.compare(b),
            (Self::Text(a), Self::Text(b)) => Some(text(a, b)?),
            _ => None,
        };
        Ok(ordering.map_or(Truth::Unavailable, |order| Truth::compare(order, operator)))
    }
}
