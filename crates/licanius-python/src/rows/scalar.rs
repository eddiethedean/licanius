//! Canonical Python scalar checks and explicit conversion to the declared type.
use licanius_core::{
    Bound as NumericBound, BoundValue, ErrorCode, FieldRules, FieldSpec, PrimitiveType,
    ScalarValue, check_scalar,
};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyBoolMethods, PyFloat, PyFloatMethods, PyInt, PyString};

/// Prepared range-only rules for canonical Python values. Combined rules and
/// conversions retain the existing general scalar contract. Preparation happens
/// when the exact schema is compiled, never per row.
#[derive(Clone, Copy)]
pub(crate) enum RowRule {
    U8(u8, u8),
    U16(u16, u16),
    U32(u32, u32),
    U64(u64, u64),
    I8(i8, i8),
    I16(i16, i16),
    I32(i32, i32),
    I64(i64, i64),
    F32(f32, f32),
    F64(f64, f64),
    Bool(Option<ErrorCode>, Option<ErrorCode>),
    General,
}

#[inline]
fn range_code<T: PartialOrd>(value: T, lo: T, hi: T) -> Option<ErrorCode> {
    if value < lo {
        Some(ErrorCode::LowerBound)
    } else if value > hi {
        Some(ErrorCode::UpperBound)
    } else {
        None
    }
}

impl RowRule {
    pub(crate) fn compile(field: &FieldSpec) -> Self {
        if field.primitive == PrimitiveType::Bool {
            return Self::Bool(
                check_scalar(field, ScalarValue::Boolean(false)),
                check_scalar(field, ScalarValue::Boolean(true)),
            );
        }
        if field.rules != FieldRules::default() {
            return Self::General;
        }
        macro_rules! integer {
            ($t:ty, $bound:ident, $variant:ident) => {{
                let lo = match field.lower {
                    None => Some(<$t>::MIN),
                    Some(NumericBound {
                        value: BoundValue::$bound(v),
                        inclusive,
                    }) => <$t>::try_from(v)
                        .ok()
                        .and_then(|v| if inclusive { Some(v) } else { v.checked_add(1) }),
                    _ => None,
                };
                let hi = match field.upper {
                    None => Some(<$t>::MAX),
                    Some(NumericBound {
                        value: BoundValue::$bound(v),
                        inclusive,
                    }) => <$t>::try_from(v)
                        .ok()
                        .and_then(|v| if inclusive { Some(v) } else { v.checked_sub(1) }),
                    _ => None,
                };
                match (lo, hi) {
                    (Some(lo), Some(hi)) if lo <= hi => Self::$variant(lo, hi),
                    _ => Self::General,
                }
            }};
        }
        macro_rules! float {
            ($t:ty, $variant:ident) => {{
                // Native compilation canonicalizes floating endpoints to Float.
                // Retain the general checker for any alternate representation.
                let lo = match field.lower {
                    None => Some(<$t>::MIN),
                    Some(NumericBound {
                        value: BoundValue::Float(v),
                        inclusive,
                    }) => {
                        let v = v as $t;
                        Some(if inclusive { v } else { v.next_up() })
                    }
                    _ => None,
                };
                let hi = match field.upper {
                    None => Some(<$t>::MAX),
                    Some(NumericBound {
                        value: BoundValue::Float(v),
                        inclusive,
                    }) => {
                        let v = v as $t;
                        Some(if inclusive { v } else { v.next_down() })
                    }
                    _ => None,
                };
                match (lo, hi) {
                    (Some(lo), Some(hi)) if lo.is_finite() && hi.is_finite() && lo <= hi => {
                        Self::$variant(lo, hi)
                    }
                    _ => Self::General,
                }
            }};
        }
        match field.primitive {
            PrimitiveType::UInt8 => integer!(u8, Integer, U8),
            PrimitiveType::UInt16 => integer!(u16, Integer, U16),
            PrimitiveType::UInt32 => integer!(u32, Integer, U32),
            PrimitiveType::UInt64 => integer!(u64, Integer, U64),
            PrimitiveType::Int8 => integer!(i8, Signed, I8),
            PrimitiveType::Int16 => integer!(i16, Signed, I16),
            PrimitiveType::Int32 => integer!(i32, Signed, I32),
            PrimitiveType::Int64 => integer!(i64, Signed, I64),
            PrimitiveType::Float32 => float!(f32, F32),
            PrimitiveType::Float64 => float!(f64, F64),
            PrimitiveType::Bool => unreachable!("Bool handled above"),
        }
    }

    #[inline]
    fn strict(self, value: &Bound<'_, PyAny>) -> Option<ErrorCode> {
        macro_rules! integer {
            ($t:ty, $lo:ident, $hi:ident) => {{
                if !value.is_exact_instance_of::<PyInt>() {
                    Some(ErrorCode::TypeMismatch)
                } else {
                    match value.extract::<$t>() {
                        Ok(v) => range_code(v, $lo, $hi),
                        Err(_) => Some(ErrorCode::OutOfRange),
                    }
                }
            }};
        }
        match self {
            Self::U8(lo, hi) => integer!(u8, lo, hi),
            Self::U16(lo, hi) => integer!(u16, lo, hi),
            Self::U32(lo, hi) => integer!(u32, lo, hi),
            Self::U64(lo, hi) => integer!(u64, lo, hi),
            Self::I8(lo, hi) => integer!(i8, lo, hi),
            Self::I16(lo, hi) => integer!(i16, lo, hi),
            Self::I32(lo, hi) => integer!(i32, lo, hi),
            Self::I64(lo, hi) => integer!(i64, lo, hi),
            Self::F32(lo, hi) => match value.cast_exact::<PyFloat>() {
                Err(_) => Some(ErrorCode::TypeMismatch),
                Ok(v) => {
                    let v = v.value();
                    if !v.is_finite() {
                        Some(ErrorCode::NonFinite)
                    } else if v.abs() > f32::MAX as f64 {
                        Some(ErrorCode::OutOfRange)
                    } else if (v as f32) as f64 != v {
                        Some(ErrorCode::PrecisionLoss)
                    } else {
                        range_code(v as f32, lo, hi)
                    }
                }
            },
            Self::F64(lo, hi) => match value.cast_exact::<PyFloat>() {
                Err(_) => Some(ErrorCode::TypeMismatch),
                Ok(v) => {
                    let v = v.value();
                    if !v.is_finite() {
                        Some(ErrorCode::NonFinite)
                    } else {
                        range_code(v, lo, hi)
                    }
                }
            },
            Self::Bool(f, t) => match value.cast_exact::<PyBool>() {
                Err(_) => Some(ErrorCode::TypeMismatch),
                Ok(v) => {
                    if v.is_true() {
                        t
                    } else {
                        f
                    }
                }
            },
            Self::General => unreachable!("general path selected by caller"),
        }
    }

    #[inline]
    fn converted(self, scalar: ScalarValue, field: &FieldSpec) -> Option<ErrorCode> {
        macro_rules! integer {
            ($t:ty, $value:ident, $lo:ident, $hi:ident) => {
                match <$t>::try_from($value) {
                    Ok(value) => range_code(value, $lo, $hi),
                    Err(_) => Some(ErrorCode::OutOfRange),
                }
            };
        }
        match (self, scalar) {
            (Self::U8(lo, hi), ScalarValue::Unsigned(v)) => integer!(u8, v, lo, hi),
            (Self::U16(lo, hi), ScalarValue::Unsigned(v)) => integer!(u16, v, lo, hi),
            (Self::U32(lo, hi), ScalarValue::Unsigned(v)) => integer!(u32, v, lo, hi),
            (Self::U64(lo, hi), ScalarValue::Unsigned(v)) => range_code(v, lo, hi),
            (Self::I8(lo, hi), ScalarValue::Signed(v)) => integer!(i8, v, lo, hi),
            (Self::I16(lo, hi), ScalarValue::Signed(v)) => integer!(i16, v, lo, hi),
            (Self::I32(lo, hi), ScalarValue::Signed(v)) => integer!(i32, v, lo, hi),
            (Self::I64(lo, hi), ScalarValue::Signed(v)) => range_code(v, lo, hi),
            // The text/conversion parser already enforces finite, representable floats.
            (Self::F32(lo, hi), ScalarValue::Float(v)) => range_code(v as f32, lo, hi),
            (Self::F64(lo, hi), ScalarValue::Float(v)) => range_code(v, lo, hi),
            (Self::Bool(f, t), ScalarValue::Boolean(v)) => {
                if v {
                    t
                } else {
                    f
                }
            }
            _ => check_scalar(field, scalar),
        }
    }

    #[inline]
    pub(super) fn validate<const COERCE: bool>(
        self,
        value: &Bound<'_, PyAny>,
        field: &FieldSpec,
    ) -> (Option<ErrorCode>, Option<ScalarValue>) {
        if !matches!(self, Self::General) {
            let code = self.strict(value);
            if !COERCE || code != Some(ErrorCode::TypeMismatch) {
                return (code, None);
            }
        }
        if COERCE && let Ok(string) = value.cast_exact::<PyString>() {
            return match parse_text_string(string, field.primitive) {
                Ok(scalar) => (self.converted(scalar, field), Some(scalar)),
                Err(code) => (Some(code), None),
            };
        }
        match parse_row_scalar(value, field, COERCE) {
            Err(code) => (Some(code), None),
            Ok((scalar, replacement)) => (self.converted(scalar, field), replacement),
        }
    }
}

fn parse_row_scalar(
    value: &Bound<'_, PyAny>,
    field: &FieldSpec,
    coerce: bool,
) -> Result<(ScalarValue, Option<ScalarValue>), ErrorCode> {
    let primitive = field.primitive;
    if primitive == PrimitiveType::Bool {
        if value.is_exact_instance_of::<PyBool>() {
            return value
                .extract::<bool>()
                .map(|value| (ScalarValue::Boolean(value), None))
                .map_err(|_| ErrorCode::TypeMismatch);
        }
        if coerce && value.is_exact_instance_of::<PyString>() {
            let parsed = parse_text_scalar(value, primitive)?;
            return Ok((parsed, Some(parsed)));
        }
        if coerce && value.is_exact_instance_of::<PyInt>() {
            let integer = value.extract::<i64>().map_err(|_| ErrorCode::OutOfRange)?;
            return match integer {
                0 => Ok((
                    ScalarValue::Boolean(false),
                    Some(ScalarValue::Boolean(false)),
                )),
                1 => Ok((ScalarValue::Boolean(true), Some(ScalarValue::Boolean(true)))),
                _ => Err(ErrorCode::OutOfRange),
            };
        }
        return Err(ErrorCode::TypeMismatch);
    }

    if primitive.supports_integer() {
        if value.is_exact_instance_of::<PyInt>() {
            let parsed = if primitive.supports_unsigned() {
                ScalarValue::Unsigned(value.extract::<u64>().map_err(|_| ErrorCode::OutOfRange)?)
            } else {
                ScalarValue::Signed(value.extract::<i64>().map_err(|_| ErrorCode::OutOfRange)?)
            };
            return Ok((parsed, None));
        }
        if coerce && value.is_exact_instance_of::<PyString>() {
            let parsed = parse_text_scalar(value, primitive)?;
            return Ok((parsed, Some(parsed)));
        }
        if coerce && value.is_exact_instance_of::<PyFloat>() {
            let number = value
                .extract::<f64>()
                .map_err(|_| ErrorCode::TypeMismatch)?;
            if !number.is_finite() {
                return Err(ErrorCode::NonFinite);
            }
            let parsed = float_to_integer(number, primitive)?;
            return Ok((parsed, Some(parsed)));
        }
        return Err(ErrorCode::TypeMismatch);
    }

    if value.is_exact_instance_of::<PyFloat>() {
        let number = value
            .extract::<f64>()
            .map_err(|_| ErrorCode::TypeMismatch)?;
        if !number.is_finite() {
            return Err(ErrorCode::NonFinite);
        }
        let parsed = float_for_target(number, primitive)?;
        return Ok((parsed, None));
    }
    if coerce && value.is_exact_instance_of::<PyString>() {
        let parsed = parse_text_scalar(value, primitive)?;
        return Ok((parsed, Some(parsed)));
    }
    if coerce && value.is_exact_instance_of::<PyInt>() {
        let number = if let Ok(signed) = value.extract::<i64>() {
            let converted = signed as f64;
            if converted as i128 != signed as i128 {
                return Err(ErrorCode::PrecisionLoss);
            }
            converted
        } else if let Ok(unsigned) = value.extract::<u64>() {
            let converted = unsigned as f64;
            if converted as u128 != unsigned as u128 {
                return Err(ErrorCode::PrecisionLoss);
            }
            converted
        } else {
            return Err(ErrorCode::OutOfRange);
        };
        let parsed = float_for_target(number, primitive)?;
        return Ok((parsed, Some(parsed)));
    }
    Err(ErrorCode::TypeMismatch)
}

trait PrimitiveTypeExt {
    fn supports_integer(self) -> bool;
    fn supports_unsigned(self) -> bool;
}

impl PrimitiveTypeExt for PrimitiveType {
    fn supports_integer(self) -> bool {
        matches!(
            self,
            PrimitiveType::UInt8
                | PrimitiveType::UInt16
                | PrimitiveType::UInt32
                | PrimitiveType::UInt64
                | PrimitiveType::Int8
                | PrimitiveType::Int16
                | PrimitiveType::Int32
                | PrimitiveType::Int64
        )
    }

    fn supports_unsigned(self) -> bool {
        matches!(
            self,
            PrimitiveType::UInt8
                | PrimitiveType::UInt16
                | PrimitiveType::UInt32
                | PrimitiveType::UInt64
        )
    }
}

fn float_for_target(value: f64, primitive: PrimitiveType) -> Result<ScalarValue, ErrorCode> {
    if !value.is_finite() {
        return Err(ErrorCode::NonFinite);
    }
    if primitive == PrimitiveType::Float64 {
        return Ok(ScalarValue::Float(value));
    }
    if value.abs() > f32::MAX as f64 {
        return Err(ErrorCode::OutOfRange);
    }
    let narrowed = value as f32;
    if narrowed as f64 != value
        || (value == 0.0 && narrowed.is_sign_negative() != value.is_sign_negative())
    {
        return Err(ErrorCode::PrecisionLoss);
    }
    Ok(ScalarValue::Float(narrowed as f64))
}

fn float_to_integer(value: f64, primitive: PrimitiveType) -> Result<ScalarValue, ErrorCode> {
    // Narrow integer maxima are exactly representable in binary64. For the
    // 64-bit domains, the upper-exclusive power of two is exact instead.
    let in_range = match primitive {
        PrimitiveType::UInt8 => (0.0..=u8::MAX as f64).contains(&value),
        PrimitiveType::UInt16 => (0.0..=u16::MAX as f64).contains(&value),
        PrimitiveType::UInt32 => (0.0..=u32::MAX as f64).contains(&value),
        PrimitiveType::UInt64 => (0.0..18_446_744_073_709_551_616.0).contains(&value),
        PrimitiveType::Int8 => (i8::MIN as f64..=i8::MAX as f64).contains(&value),
        PrimitiveType::Int16 => (i16::MIN as f64..=i16::MAX as f64).contains(&value),
        PrimitiveType::Int32 => (i32::MIN as f64..=i32::MAX as f64).contains(&value),
        PrimitiveType::Int64 => {
            (-9_223_372_036_854_775_808.0..9_223_372_036_854_775_808.0).contains(&value)
        }
        _ => return Err(ErrorCode::TypeMismatch),
    };
    if !in_range {
        return Err(ErrorCode::OutOfRange);
    }
    if value.fract() != 0.0 {
        return Err(ErrorCode::PrecisionLoss);
    }
    if primitive.supports_unsigned() {
        Ok(ScalarValue::Unsigned(value as u64))
    } else {
        Ok(ScalarValue::Signed(value as i64))
    }
}

fn parse_text_scalar(
    value: &Bound<'_, PyAny>,
    primitive: PrimitiveType,
) -> Result<ScalarValue, ErrorCode> {
    let string = value
        .cast_exact::<PyString>()
        .map_err(|_| ErrorCode::InvalidToken)?;
    parse_text_string(string, primitive)
}

fn parse_text_string(
    string: &Bound<'_, PyString>,
    primitive: PrimitiveType,
) -> Result<ScalarValue, ErrorCode> {
    if string.as_any().len().map_err(|_| ErrorCode::InvalidToken)? > 128 {
        return Err(ErrorCode::InvalidToken);
    }
    let text = string.to_str().map_err(|_| ErrorCode::InvalidToken)?;
    // All successful grammar/parser paths consume ASCII only, including bool matching.
    let token = text
        .trim_matches(|character| matches!(character, ' ' | '\t' | '\n' | '\r' | '\x0b' | '\x0c'));
    if token.is_empty() {
        return Err(ErrorCode::InvalidToken);
    }
    if primitive == PrimitiveType::Bool {
        if token.eq_ignore_ascii_case("true") {
            return Ok(ScalarValue::Boolean(true));
        }
        if token.eq_ignore_ascii_case("false") {
            return Ok(ScalarValue::Boolean(false));
        }
        return match token {
            "0" => Ok(ScalarValue::Boolean(false)),
            "1" => Ok(ScalarValue::Boolean(true)),
            _ => Err(ErrorCode::InvalidToken),
        };
    }
    if primitive.supports_integer() {
        // Rust's successful fixed-width integer parses are a subset of the
        // specified decimal grammar. Only failures need the full lexical pass
        // to distinguish invalid tokens from well-formed overflow.
        if primitive.supports_unsigned() {
            if let Ok(number) = token.parse::<u64>() {
                return Ok(ScalarValue::Unsigned(number));
            }
            if !integer_grammar(token.as_bytes()) {
                return Err(ErrorCode::InvalidToken);
            }
            if token
                .strip_prefix('-')
                .is_some_and(|digits| digits.bytes().all(|b| b == b'0'))
            {
                return Ok(ScalarValue::Unsigned(0));
            }
        } else {
            if let Ok(number) = token.parse::<i64>() {
                return Ok(ScalarValue::Signed(number));
            }
            if !integer_grammar(token.as_bytes()) {
                return Err(ErrorCode::InvalidToken);
            }
        }
        return Err(ErrorCode::OutOfRange);
    }
    // Successful finite Rust float parsing accepts the decimal grammar. For
    // nonfinite results, distinguish numeric overflow from forbidden NaN/inf
    // spellings using the explicit grammar.
    match token.parse::<f64>() {
        Ok(parsed) if parsed.is_finite() || float_grammar(token.as_bytes()) => {
            float_for_target(parsed, primitive)
        }
        _ => Err(ErrorCode::InvalidToken),
    }
}

fn integer_grammar(bytes: &[u8]) -> bool {
    let digits = if matches!(bytes.first(), Some(b'+') | Some(b'-')) {
        &bytes[1..]
    } else {
        bytes
    };
    !digits.is_empty() && digits.iter().all(u8::is_ascii_digit)
}

fn float_grammar(bytes: &[u8]) -> bool {
    let mut index = 0;
    if matches!(bytes.first(), Some(b'+') | Some(b'-')) {
        index += 1;
    }
    let mut integer_digits = 0;
    while bytes.get(index).is_some_and(u8::is_ascii_digit) {
        integer_digits += 1;
        index += 1;
    }
    let mut fraction_digits = 0;
    if bytes.get(index) == Some(&b'.') {
        index += 1;
        while bytes.get(index).is_some_and(u8::is_ascii_digit) {
            fraction_digits += 1;
            index += 1;
        }
    }
    if integer_digits + fraction_digits == 0 {
        return false;
    }
    if matches!(bytes.get(index), Some(b'e') | Some(b'E')) {
        index += 1;
        if matches!(bytes.get(index), Some(b'+') | Some(b'-')) {
            index += 1;
        }
        let start = index;
        while bytes.get(index).is_some_and(u8::is_ascii_digit) {
            index += 1;
        }
        if index == start {
            return false;
        }
    }
    index == bytes.len()
}
