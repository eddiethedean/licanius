//! Exact Python scalar extraction and prepared checks for row inputs.
use crate::row_engine as licanius_core;
use licanius_core::{CompiledField, ErrorCode, PreparedRule, PrimitiveType, ScalarValue};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyBoolMethods, PyFloat, PyFloatMethods, PyInt, PyString};

use licanius_core::scalar_conversion::{
    MAX_TEXT_TOKEN_CHARS, float_for_target, float_to_integer, parse_text_value,
    signed_integer_to_float, supports_integer, supports_unsigned, unsigned_integer_to_float,
};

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
    Variable,
}

#[inline]
pub(super) fn range_code<T: PartialOrd>(value: T, lo: T, hi: T) -> Option<ErrorCode> {
    if value < lo {
        Some(ErrorCode::LowerBound)
    } else if value > hi {
        Some(ErrorCode::UpperBound)
    } else {
        None
    }
}

#[derive(Clone, Copy)]
pub(super) enum NumericRange {
    I64(i64, i64),
    F64(f64, f64),
}

impl NumericRange {
    pub(super) fn from_rule(rule: RowRule) -> Option<Self> {
        match rule {
            RowRule::I64(lo, hi) => Some(Self::I64(lo, hi)),
            RowRule::F64(lo, hi) => Some(Self::F64(lo, hi)),
            _ => None,
        }
    }

    #[inline]
    pub(super) fn check(self, item: &Bound<'_, PyAny>) -> Option<ErrorCode> {
        match self {
            Self::I64(lo, hi) => check_i64(item, lo, hi),
            Self::F64(lo, hi) => check_f64(item, lo, hi),
        }
    }
}

/// These checks may run on borrowed entries under a container lock. They
/// inspect only exact built-ins and never allocate exceptions or call Python.
#[inline]
pub(super) fn check_i64(item: &Bound<'_, PyAny>, lo: i64, hi: i64) -> Option<ErrorCode> {
    if !item.is_exact_instance_of::<PyInt>() {
        return Some(ErrorCode::TypeMismatch);
    }
    let mut overflow = 0;
    // SAFETY: The exact int stays live. No __index__ can run and overflow
    // is reported via the flag without raising a Python exception.
    let n = unsafe { pyo3::ffi::PyLong_AsLongLongAndOverflow(item.as_ptr(), &mut overflow) };
    if overflow != 0 {
        return Some(ErrorCode::OutOfRange);
    }
    range_code(n, lo, hi)
}

#[inline]
pub(super) fn check_f64(item: &Bound<'_, PyAny>, lo: f64, hi: f64) -> Option<ErrorCode> {
    let Ok(number) = item.cast_exact::<PyFloat>() else {
        return Some(ErrorCode::TypeMismatch);
    };
    let n = number.value();
    if !n.is_finite() {
        return Some(ErrorCode::NonFinite);
    }
    range_code(n, lo, hi)
}

impl RowRule {
    /// The full accepted range, including the storage type's limits.
    pub(super) fn signed_bounds(self) -> Option<(i64, i64)> {
        match self {
            Self::I8(lo, hi) => Some((lo.into(), hi.into())),
            Self::I16(lo, hi) => Some((lo.into(), hi.into())),
            Self::I32(lo, hi) => Some((lo.into(), hi.into())),
            Self::I64(lo, hi) => Some((lo, hi)),
            _ => None,
        }
    }

    pub(crate) fn prepare(rule: PreparedRule, has_scalar_rules: bool) -> Self {
        match rule {
            PreparedRule::Variable => Self::Variable,
            _ if has_scalar_rules => Self::General,
            PreparedRule::UInt8(Some((lo, hi))) => Self::U8(lo, hi),
            PreparedRule::UInt16(Some((lo, hi))) => Self::U16(lo, hi),
            PreparedRule::UInt32(Some((lo, hi))) => Self::U32(lo, hi),
            PreparedRule::UInt64(Some((lo, hi))) => Self::U64(lo, hi),
            PreparedRule::Int8(Some((lo, hi))) => Self::I8(lo, hi),
            PreparedRule::Int16(Some((lo, hi))) => Self::I16(lo, hi),
            PreparedRule::Int32(Some((lo, hi))) => Self::I32(lo, hi),
            PreparedRule::Int64(Some((lo, hi))) => Self::I64(lo, hi),
            PreparedRule::Float32(Some((lo, hi))) => Self::F32(lo, hi),
            PreparedRule::Float64(Some((lo, hi))) => Self::F64(lo, hi),
            PreparedRule::Bool(false_code, true_code) => Self::Bool(false_code, true_code),
            _ => Self::General,
        }
    }

    #[inline]
    fn strict(self, value: &Bound<'_, PyAny>) -> Option<Option<ErrorCode>> {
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
        Some(match self {
            Self::U8(lo, hi) => integer!(u8, lo, hi),
            Self::U16(lo, hi) => integer!(u16, lo, hi),
            Self::U32(lo, hi) => integer!(u32, lo, hi),
            Self::U64(lo, hi) => integer!(u64, lo, hi),
            Self::I8(lo, hi) => integer!(i8, lo, hi),
            Self::I16(lo, hi) => integer!(i16, lo, hi),
            Self::I32(lo, hi) => integer!(i32, lo, hi),
            Self::I64(lo, hi) => check_i64(value, lo, hi),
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
            Self::F64(lo, hi) => check_f64(value, lo, hi),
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
            Self::General | Self::Variable => return None,
        })
    }

    #[inline]
    fn converted<'a>(
        self,
        scalar: ScalarValue,
        field: impl FnOnce() -> CompiledField<'a>,
    ) -> Option<ErrorCode> {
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
            _ => field().check_scalar(scalar),
        }
    }

    /// The outer option is present when the prepared rule finishes the check.
    #[inline]
    pub(super) fn check_prepared<const COERCE: bool>(
        self,
        value: &Bound<'_, PyAny>,
    ) -> Option<Option<ErrorCode>> {
        let code = self.strict(value)?;
        (!COERCE || code != Some(ErrorCode::TypeMismatch)).then_some(code)
    }

    pub(super) fn validate_fallback<'a, const COERCE: bool>(
        self,
        value: &Bound<'_, PyAny>,
        primitive: PrimitiveType,
        field: impl FnOnce() -> CompiledField<'a>,
    ) -> (Option<ErrorCode>, Option<ScalarValue>) {
        if COERCE && let Ok(string) = value.cast_exact::<PyString>() {
            return match parse_text_string(string, primitive) {
                Ok(scalar) => (self.converted(scalar, field), Some(scalar)),
                Err(code) => (Some(code), None),
            };
        }
        match extract_python_scalar(value, primitive, COERCE) {
            Err(code) => (Some(code), None),
            Ok((scalar, replacement)) => (self.converted(scalar, field), replacement),
        }
    }
}

pub(super) fn extract_python_scalar(
    value: &Bound<'_, PyAny>,
    primitive: PrimitiveType,
    coerce: bool,
) -> Result<(ScalarValue, Option<ScalarValue>), ErrorCode> {
    if primitive == PrimitiveType::Bool {
        if value.is_exact_instance_of::<PyBool>() {
            return value
                .extract::<bool>()
                .map(|value| (ScalarValue::Boolean(value), None))
                .map_err(|_| ErrorCode::TypeMismatch);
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

    if supports_integer(primitive) {
        if value.is_exact_instance_of::<PyInt>() {
            let parsed = if supports_unsigned(primitive) {
                ScalarValue::Unsigned(value.extract::<u64>().map_err(|_| ErrorCode::OutOfRange)?)
            } else {
                ScalarValue::Signed(value.extract::<i64>().map_err(|_| ErrorCode::OutOfRange)?)
            };
            return Ok((parsed, None));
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
    if coerce && value.is_exact_instance_of::<PyInt>() {
        let number = if let Ok(signed) = value.extract::<i64>() {
            signed_integer_to_float(signed)?
        } else if let Ok(unsigned) = value.extract::<u64>() {
            unsigned_integer_to_float(unsigned)?
        } else {
            return Err(ErrorCode::OutOfRange);
        };
        let parsed = float_for_target(number, primitive)?;
        return Ok((parsed, Some(parsed)));
    }
    Err(ErrorCode::TypeMismatch)
}

pub(super) fn parse_text_string(
    string: &Bound<'_, PyString>,
    primitive: PrimitiveType,
) -> Result<ScalarValue, ErrorCode> {
    // CPython can cache an encoded copy when exporting a Unicode string.
    if string.as_any().len().map_err(|_| ErrorCode::InvalidToken)? > MAX_TEXT_TOKEN_CHARS {
        return Err(ErrorCode::InvalidToken);
    }
    let text = string.to_str().map_err(|_| ErrorCode::InvalidToken)?;
    parse_text_value(text, primitive)
}
