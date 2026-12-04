//! Scalar numeric rules shared by column kernels and the Python adapter.
use crate::{Bound, BoundValue, ErrorCode, FieldRules, FieldSpec, PrimitiveType};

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

pub(crate) fn check_integer(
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
        && !value.is_multiple_of(divisor)
    {
        return Some(ErrorCode::NotMultipleOf);
    }
    None
}

#[allow(clippy::manual_is_multiple_of)]
pub(crate) fn check_signed(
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
        && value % divisor != 0
    {
        return Some(ErrorCode::NotMultipleOf);
    }
    None
}

pub(crate) fn check_float(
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

pub(crate) fn check_bool(value: bool, rules: FieldRules) -> Option<ErrorCode> {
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

pub(crate) fn bound_as_float(bound: BoundValue) -> f64 {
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

/// Apply the compiled scalar contract after source parsing or coercion.
pub(crate) fn check_scalar(field: &FieldSpec, value: ScalarValue) -> Option<ErrorCode> {
    match (field.primitive, value) {
        (PrimitiveType::UInt8, ScalarValue::Unsigned(value)) if value <= u8::MAX as u64 => {
            check_integer(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::UInt16, ScalarValue::Unsigned(value)) if value <= u16::MAX as u64 => {
            check_integer(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::UInt32, ScalarValue::Unsigned(value)) if value <= u32::MAX as u64 => {
            check_integer(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::UInt64, ScalarValue::Unsigned(value)) => {
            check_integer(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::Int8, ScalarValue::Signed(value)) if i8::try_from(value).is_ok() => {
            check_signed(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::Int16, ScalarValue::Signed(value)) if i16::try_from(value).is_ok() => {
            check_signed(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::Int32, ScalarValue::Signed(value)) if i32::try_from(value).is_ok() => {
            check_signed(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::Int64, ScalarValue::Signed(value)) => {
            check_signed(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::Float32, ScalarValue::Float(value)) => {
            if !value.is_finite() {
                Some(ErrorCode::NonFinite)
            } else if value.abs() > f32::MAX as f64 {
                Some(ErrorCode::OutOfRange)
            } else {
                let narrowed = value as f32;
                if narrowed as f64 != value
                    || (value == 0.0 && narrowed.is_sign_negative() != value.is_sign_negative())
                {
                    Some(ErrorCode::PrecisionLoss)
                } else {
                    check_float(value, field.lower, field.upper, field.rules)
                }
            }
        }
        (PrimitiveType::Float64, ScalarValue::Float(value)) => {
            check_float(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::Bool, ScalarValue::Boolean(value)) => check_bool(value, field.rules),
        (
            PrimitiveType::UInt8 | PrimitiveType::UInt16 | PrimitiveType::UInt32,
            ScalarValue::Unsigned(_),
        )
        | (
            PrimitiveType::Int8 | PrimitiveType::Int16 | PrimitiveType::Int32,
            ScalarValue::Signed(_),
        ) => Some(ErrorCode::OutOfRange),
        _ => Some(ErrorCode::TypeMismatch),
    }
}

// Normalize exclusive endpoints once to the first or last representable value.
trait PrepareRange: Sized {
    fn prepare_range(lower: Option<Bound>, upper: Option<Bound>) -> Option<(Self, Self)>;
}

macro_rules! prepare_integer_ranges {
    ($variant:ident: $($t:ty),+) => {
        $(
            impl PrepareRange for $t {
                fn prepare_range(lower: Option<Bound>, upper: Option<Bound>) -> Option<(Self, Self)> {
                    let lo = match lower {
                        None => Self::MIN,
                        Some(Bound {
                            value: BoundValue::$variant(v),
                            inclusive,
                        }) => {
                            let v = Self::try_from(v).ok()?;
                            if inclusive { v } else { v.checked_add(1)? }
                        }
                        _ => return None,
                    };
                    let hi = match upper {
                        None => Self::MAX,
                        Some(Bound {
                            value: BoundValue::$variant(v),
                            inclusive,
                        }) => {
                            let v = Self::try_from(v).ok()?;
                            if inclusive { v } else { v.checked_sub(1)? }
                        }
                        _ => return None,
                    };
                    (lo <= hi).then_some((lo, hi))
                }
            }
        )+
    };
}
prepare_integer_ranges!(Integer: u8, u16, u32, u64);
prepare_integer_ranges!(Signed: i8, i16, i32, i64);

macro_rules! prepare_float_ranges {
    ($($t:ty),+) => {
        $(
            impl PrepareRange for $t {
                fn prepare_range(lower: Option<Bound>, upper: Option<Bound>) -> Option<(Self, Self)> {
                    let lo = lower.map_or(Self::MIN, |b| {
                        let v = bound_as_float(b.value) as Self;
                        if b.inclusive { v } else { v.next_up() }
                    });
                    let hi = upper.map_or(Self::MAX, |b| {
                        let v = bound_as_float(b.value) as Self;
                        if b.inclusive { v } else { v.next_down() }
                    });
                    (lo.is_finite() && hi.is_finite() && lo <= hi).then_some((lo, hi))
                }
            }
        )+
    };
}
prepare_float_ranges!(f32, f64);

/// Rules prepared from a checked field for typed Arrow and Python scans.
macro_rules! prepared_rules {
    ($($kind:ident: $native:ty),+ $(,)?) => {
        #[derive(Clone, Copy, Debug, PartialEq)]
        pub enum PreparedRule {
            $($kind(Option<($native, $native)>),)+
            Bool(Option<ErrorCode>, Option<ErrorCode>),
            Variable,
        }

        impl PreparedRule {
            pub(crate) fn compile(field: &FieldSpec) -> Self {
                let range_only = field.rules == FieldRules::default();
                match field.primitive {
                    $(PrimitiveType::$kind => Self::$kind(
                        if range_only { <$native>::prepare_range(field.lower, field.upper) } else { None }
                    ),)+
                    PrimitiveType::Bool => Self::Bool(check_bool(false, field.rules), check_bool(true, field.rules)),
                    _ => Self::Variable,
                }
            }
        }
    };
}

prepared_rules!(
    UInt8: u8, UInt16: u16, UInt32: u32, UInt64: u64,
    Int8: i8, Int16: i16, Int32: i32, Int64: i64, Float32: f32, Float64: f64,
);
