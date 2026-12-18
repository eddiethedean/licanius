//! Exact scalar rules shared by the format-specific validators.
use crate::ErrorCode;

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum BoundValue {
    Integer(u64),
    Signed(i64),
    Float(f64),
    Boolean(bool),
}

#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct FieldRules {
    pub equal: Option<BoundValue>,
    pub not_equal: Option<BoundValue>,
    pub multiple_of: Option<BoundValue>,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Bound {
    pub value: BoundValue,
    pub inclusive: bool,
}

fn float_dyadic(value: f64) -> (u64, i32) {
    let bits = value.abs().to_bits();
    let exponent = ((bits >> 52) & 0x7ff) as i32;
    let fraction = bits & ((1u64 << 52) - 1);
    let (mut significand, mut power) = if exponent == 0 {
        (fraction, -1074)
    } else {
        ((1u64 << 52) | fraction, exponent - 1023 - 52)
    };
    if significand != 0 {
        let shift = significand.trailing_zeros();
        significand >>= shift;
        power += shift as i32;
    }
    (significand, power)
}

/// Tests exact divisibility for finite floats and a finite, nonzero divisor.
pub fn float_is_multiple(value: f64, divisor: f64) -> bool {
    if !value.is_finite() || !divisor.is_finite() || divisor == 0.0 {
        return false;
    }
    if value == 0.0 {
        return true;
    }
    let (numerator, numerator_power) = float_dyadic(value);
    let (denominator, denominator_power) = float_dyadic(divisor);
    numerator_power >= denominator_power && numerator % denominator == 0
}

/// Apply bounds and constraints to an unsigned value in their declared order.
#[inline]
pub fn check_integer(
    value: u64,
    lower: Option<Bound>,
    upper: Option<Bound>,
    rules: FieldRules,
) -> Option<ErrorCode> {
    if let Some(bound) = lower {
        let BoundValue::Integer(limit) = bound.value else {
            return Some(ErrorCode::LowerBound);
        };
        if value < limit || (value == limit && !bound.inclusive) {
            return Some(ErrorCode::LowerBound);
        }
    }
    if let Some(bound) = upper {
        let BoundValue::Integer(limit) = bound.value else {
            return Some(ErrorCode::UpperBound);
        };
        if value > limit || (value == limit && !bound.inclusive) {
            return Some(ErrorCode::UpperBound);
        }
    }
    if rules
        .equal
        .is_some_and(|expected| expected != BoundValue::Integer(value))
    {
        return Some(ErrorCode::NotEqual);
    }
    if rules.not_equal == Some(BoundValue::Integer(value)) {
        return Some(ErrorCode::ForbiddenValue);
    }
    if let Some(BoundValue::Integer(divisor)) = rules.multiple_of
        && (divisor == 0 || !value.is_multiple_of(divisor))
    {
        return Some(ErrorCode::NotMultipleOf);
    }
    None
}

#[allow(clippy::manual_is_multiple_of)]
/// Apply bounds and constraints to a signed value in their declared order.
#[inline]
pub fn check_signed(
    value: i64,
    lower: Option<Bound>,
    upper: Option<Bound>,
    rules: FieldRules,
) -> Option<ErrorCode> {
    if let Some(bound) = lower {
        let BoundValue::Signed(limit) = bound.value else {
            return Some(ErrorCode::LowerBound);
        };
        if value < limit || (value == limit && !bound.inclusive) {
            return Some(ErrorCode::LowerBound);
        }
    }
    if let Some(bound) = upper {
        let BoundValue::Signed(limit) = bound.value else {
            return Some(ErrorCode::UpperBound);
        };
        if value > limit || (value == limit && !bound.inclusive) {
            return Some(ErrorCode::UpperBound);
        }
    }
    if rules
        .equal
        .is_some_and(|expected| expected != BoundValue::Signed(value))
    {
        return Some(ErrorCode::NotEqual);
    }
    if rules.not_equal == Some(BoundValue::Signed(value)) {
        return Some(ErrorCode::ForbiddenValue);
    }
    if let Some(BoundValue::Signed(divisor)) = rules.multiple_of
        && (divisor <= 0 || value % divisor != 0)
    {
        return Some(ErrorCode::NotMultipleOf);
    }
    None
}

/// Evaluate finite floating-point values and their declared rules.
#[inline]
pub fn check_float(
    value: f64,
    lower: Option<Bound>,
    upper: Option<Bound>,
    rules: FieldRules,
) -> Option<ErrorCode> {
    if !value.is_finite() {
        return Some(ErrorCode::NonFinite);
    }
    if let Some(bound) = lower {
        let limit = bound_as_float(bound.value);
        if value < limit || (value == limit && !bound.inclusive) {
            return Some(ErrorCode::LowerBound);
        }
    }
    if let Some(bound) = upper {
        let limit = bound_as_float(bound.value);
        if value > limit || (value == limit && !bound.inclusive) {
            return Some(ErrorCode::UpperBound);
        }
    }
    if rules
        .equal
        .is_some_and(|expected| bound_as_float(expected) != value)
    {
        return Some(ErrorCode::NotEqual);
    }
    if rules
        .not_equal
        .is_some_and(|forbidden| bound_as_float(forbidden) == value)
    {
        return Some(ErrorCode::ForbiddenValue);
    }
    if let Some(BoundValue::Float(divisor)) = rules.multiple_of
        && !float_is_multiple(value, divisor)
    {
        return Some(ErrorCode::NotMultipleOf);
    }
    None
}

/// Apply equality and inequality constraints to a Boolean.
#[inline]
pub fn check_bool(value: bool, rules: FieldRules) -> Option<ErrorCode> {
    if rules
        .equal
        .is_some_and(|expected| expected != BoundValue::Boolean(value))
    {
        return Some(ErrorCode::NotEqual);
    }
    if rules.not_equal == Some(BoundValue::Boolean(value)) {
        return Some(ErrorCode::ForbiddenValue);
    }
    None
}

pub fn bound_as_float(bound: BoundValue) -> f64 {
    match bound {
        BoundValue::Integer(v) => v as f64,
        BoundValue::Signed(v) => v as f64,
        BoundValue::Float(v) => v,
        BoundValue::Boolean(v) => {
            if v {
                1.0
            } else {
                0.0
            }
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum ScalarValue {
    Unsigned(u64),
    Signed(i64),
    Float(f64),
    Boolean(bool),
}
