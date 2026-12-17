//! Scalar conversions for the existing Arrow-facing Rust API.

use crate::{ErrorCode, PrimitiveType, ScalarValue};
use licanius_engine::scalar_conversion as shared;

pub use shared::{
    JsonNumberKind, MAX_TEXT_TOKEN_CHARS, signed_integer_to_float, unsigned_integer_to_float,
};

#[cfg(test)]
thread_local! {
    pub(crate) static TEXT_PARSE_CALLS: std::cell::Cell<usize> = const { std::cell::Cell::new(0) };
}

#[inline]
pub fn supports_integer(primitive: PrimitiveType) -> bool {
    shared::supports_integer(primitive.into())
}

#[inline]
pub fn supports_unsigned(primitive: PrimitiveType) -> bool {
    shared::supports_unsigned(primitive.into())
}

#[inline]
pub fn float_for_target(value: f64, primitive: PrimitiveType) -> Result<ScalarValue, ErrorCode> {
    shared::float_for_target(value, primitive.into())
}

#[inline]
pub fn float_to_integer(value: f64, primitive: PrimitiveType) -> Result<ScalarValue, ErrorCode> {
    shared::float_to_integer(value, primitive.into())
}

#[inline]
pub fn parse_text_value(text: &str, primitive: PrimitiveType) -> Result<ScalarValue, ErrorCode> {
    #[cfg(test)]
    TEXT_PARSE_CALLS.with(|calls| calls.set(calls.get() + 1));
    shared::parse_text_value(text, primitive.into())
}

#[inline]
pub fn parse_json_number(
    token: &str,
    kind: JsonNumberKind,
    primitive: PrimitiveType,
    coerce: bool,
) -> Result<ScalarValue, ErrorCode> {
    shared::parse_json_number(token, kind, primitive.into(), coerce)
}
