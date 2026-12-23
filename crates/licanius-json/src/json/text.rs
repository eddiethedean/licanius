//! Shared semantics for decoded JSON strings. Traversal and output ownership
//! stay with the flat and nested scanners.
use super::{is_numeric_or_bool, schema::OutputValue};
use crate::row_engine::{
    CompiledField, CoreError, ErrorCode, PatternScratch, scalar_conversion::parse_text_value,
    text_conversion,
};
use licanius_engine::exact_rules::ExactRules;

#[inline]
pub(super) fn validate<'a>(
    field: CompiledField<'_>,
    exact: Option<&ExactRules>,
    text: &'a str,
    invalid_unicode: bool,
    coerce: bool,
    pattern: &mut PatternScratch,
) -> Result<Result<OutputValue<'a>, ErrorCode>, CoreError> {
    if let Some(exact) = exact {
        return Ok(
            if !coerce || !text_conversion::supports_rich(exact.layout()) {
                Err(ErrorCode::TypeMismatch)
            } else if invalid_unicode {
                Err(ErrorCode::InvalidToken)
            } else {
                text_conversion::parse_host(text, exact).map(OutputValue::Rich)
            },
        );
    }
    let primitive = field.spec().primitive;
    if invalid_unicode {
        let code = if primitive.is_text() {
            ErrorCode::InvalidUnicode
        } else if coerce && is_numeric_or_bool(primitive) {
            ErrorCode::InvalidToken
        } else {
            ErrorCode::TypeMismatch
        };
        return Ok(Err(code));
    }
    if primitive.is_text() {
        if let Some(rules) = field.scalar_rules()
            && let Some(code) = rules.check_text(text, pattern)?
        {
            return Ok(Err(code));
        }
        return Ok(Ok(OutputValue::Text(text)));
    }
    if !coerce || !is_numeric_or_bool(primitive) {
        return Ok(Err(ErrorCode::TypeMismatch));
    }
    Ok(parse_text_value(text, primitive).and_then(|scalar| {
        field
            .check_scalar(scalar)
            .map_or(Ok(OutputValue::Scalar(scalar)), Err)
    }))
}
