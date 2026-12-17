//! Numeric dispatch for the Arrow engine.
use crate::{Bound, BoundValue, ErrorCode, FieldRules, FieldSpec, PrimitiveType, ScalarValue};
use licanius_engine::numeric::{bound_as_float, check_bool};
pub(crate) use licanius_engine::numeric::{check_float, check_integer, check_signed};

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
