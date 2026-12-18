//! Native-width range checks prepared from format-independent scalar declarations.
use crate::numeric::{Bound, BoundValue, FieldRules, bound_as_float, check_bool};
use crate::{ErrorCode, ScalarType, schema::FieldSpec};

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
            pub fn compile<P: Copy + Into<ScalarType>>(field: &FieldSpec<P>) -> Self {
                let range_only = field.rules == FieldRules::default();
                match field.primitive.into() {
                    $(ScalarType::$kind => Self::$kind(
                        if range_only { <$native>::prepare_range(field.lower, field.upper) } else { None }
                    ),)+
                    ScalarType::Bool => Self::Bool(check_bool(false, field.rules), check_bool(true, field.rules)),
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

impl PreparedRule {
    pub fn validates_values(self) -> bool {
        macro_rules! values_needed {
            ($($kind:ident: $native:ty),+ $(,)?) => {
                match self {
                    $(Self::$kind(range) => !range.is_some_and(|(lo, hi)| lo == <$native>::MIN && hi == <$native>::MAX),)+
                    Self::Bool(false_code, true_code) => false_code.is_some() || true_code.is_some(),
                    Self::Variable => false,
                    Self::Float32(_) | Self::Float64(_) => true,
                }
            };
        }
        values_needed!(
            UInt8: u8, UInt16: u16, UInt32: u32, UInt64: u64,
            Int8: i8, Int16: i16, Int32: i32, Int64: i64,
        )
    }
}
