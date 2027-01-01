//! Pure scalar conversions shared by exact Python rows and the JSON reader.
//!
//! Python object extraction stays at the row adapter boundary. JSON numbers
//! retain their source lexeme and token kind, while decoded numeric strings
//! use the separate text grammar below.
use crate::{ErrorCode, ScalarType, numeric::ScalarValue};

pub const MAX_TEXT_TOKEN_CHARS: usize = 128;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JsonNumberKind {
    Integer,
    FractionOrExponent,
}

pub fn supports_integer(primitive: ScalarType) -> bool {
    matches!(
        primitive,
        ScalarType::UInt8
            | ScalarType::UInt16
            | ScalarType::UInt32
            | ScalarType::UInt64
            | ScalarType::Int8
            | ScalarType::Int16
            | ScalarType::Int32
            | ScalarType::Int64
    )
}

pub fn supports_unsigned(primitive: ScalarType) -> bool {
    matches!(
        primitive,
        ScalarType::UInt8 | ScalarType::UInt16 | ScalarType::UInt32 | ScalarType::UInt64
    )
}

pub fn signed_integer_to_float(value: i64) -> Result<f64, ErrorCode> {
    let converted = value as f64;
    if converted as i128 != value as i128 {
        return Err(ErrorCode::PrecisionLoss);
    }
    Ok(converted)
}

pub fn unsigned_integer_to_float(value: u64) -> Result<f64, ErrorCode> {
    let converted = value as f64;
    if converted as u128 != value as u128 {
        return Err(ErrorCode::PrecisionLoss);
    }
    Ok(converted)
}

pub fn float_for_target(value: f64, primitive: ScalarType) -> Result<ScalarValue, ErrorCode> {
    if !matches!(primitive, ScalarType::Float32 | ScalarType::Float64) {
        return Err(ErrorCode::TypeMismatch);
    }
    if !value.is_finite() {
        return Err(ErrorCode::NonFinite);
    }
    if primitive == ScalarType::Float64 {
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

pub fn float_to_integer(value: f64, primitive: ScalarType) -> Result<ScalarValue, ErrorCode> {
    // Narrow integer maxima are exactly representable in binary64. For the
    // 64-bit domains, the upper-exclusive power of two is exact instead.
    let in_range = match primitive {
        ScalarType::UInt8 => (0.0..=u8::MAX as f64).contains(&value),
        ScalarType::UInt16 => (0.0..=u16::MAX as f64).contains(&value),
        ScalarType::UInt32 => (0.0..=u32::MAX as f64).contains(&value),
        ScalarType::UInt64 => (0.0..18_446_744_073_709_551_616.0).contains(&value),
        ScalarType::Int8 => (i8::MIN as f64..=i8::MAX as f64).contains(&value),
        ScalarType::Int16 => (i16::MIN as f64..=i16::MAX as f64).contains(&value),
        ScalarType::Int32 => (i32::MIN as f64..=i32::MAX as f64).contains(&value),
        ScalarType::Int64 => {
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
    if supports_unsigned(primitive) {
        Ok(ScalarValue::Unsigned(value as u64))
    } else {
        Ok(ScalarValue::Signed(value as i64))
    }
}

/// Convert decoded numeric text. This grammar intentionally remains separate
/// from JSON number lexemes: strings such as `"1.0"` are not integer tokens.
pub fn parse_text_value(text: &str, primitive: ScalarType) -> Result<ScalarValue, ErrorCode> {
    if !primitive.supports_text_conversion() {
        return Err(ErrorCode::TypeMismatch);
    }
    if text.len() > MAX_TEXT_TOKEN_CHARS && text.chars().count() > MAX_TEXT_TOKEN_CHARS {
        return Err(ErrorCode::InvalidToken);
    }
    // All successful grammar/parser paths consume ASCII only, including bool matching.
    let token = match text.as_bytes() {
        [first, .., last] if *first > b' ' && *last > b' ' => text,
        [only] if *only > b' ' => text,
        _ => text.trim_matches(|character| {
            matches!(character, ' ' | '\t' | '\n' | '\r' | '\x0b' | '\x0c')
        }),
    };
    if token.is_empty() {
        return Err(ErrorCode::InvalidToken);
    }
    if primitive == ScalarType::Bool {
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
    if supports_integer(primitive) {
        // Rust's successful fixed-width integer parses are a subset of the
        // specified decimal grammar. Only failures need the full lexical pass
        // to distinguish invalid tokens from well-formed overflow.
        if supports_unsigned(primitive) {
            if let Ok(number) = token.parse::<u64>() {
                return Ok(ScalarValue::Unsigned(number));
            }
            if !integer_grammar(token.as_bytes()) {
                return Err(ErrorCode::InvalidToken);
            }
            if token
                .strip_prefix('-')
                .is_some_and(|digits| digits.bytes().all(|byte| byte == b'0'))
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

/// Convert a scanned JSON numeric lexeme without first erasing its token kind.
pub fn parse_json_number(
    token: &str,
    kind: JsonNumberKind,
    primitive: ScalarType,
    coerce: bool,
) -> Result<ScalarValue, ErrorCode> {
    if !primitive.supports_text_conversion() {
        return Err(ErrorCode::TypeMismatch);
    }
    let integer_token = kind == JsonNumberKind::Integer;
    if primitive == ScalarType::Bool {
        if !integer_token || !coerce {
            return Err(ErrorCode::TypeMismatch);
        }
        let value = token.parse::<i64>().map_err(|_| ErrorCode::OutOfRange)?;
        return match value {
            0 => Ok(ScalarValue::Boolean(false)),
            1 => Ok(ScalarValue::Boolean(true)),
            _ => Err(ErrorCode::OutOfRange),
        };
    }

    if supports_integer(primitive) {
        if integer_token {
            let parsed = if supports_unsigned(primitive) {
                if token.starts_with('-') {
                    let value = token.parse::<i64>().map_err(|_| ErrorCode::OutOfRange)?;
                    if value != 0 {
                        return Err(ErrorCode::OutOfRange);
                    }
                    ScalarValue::Unsigned(0)
                } else {
                    ScalarValue::Unsigned(token.parse::<u64>().map_err(|_| ErrorCode::OutOfRange)?)
                }
            } else {
                ScalarValue::Signed(token.parse::<i64>().map_err(|_| ErrorCode::OutOfRange)?)
            };
            return Ok(parsed);
        }
        if !coerce {
            return Err(ErrorCode::TypeMismatch);
        }
        let value = token.parse::<f64>().map_err(|_| ErrorCode::InvalidToken)?;
        if !value.is_finite() {
            return Err(ErrorCode::NonFinite);
        }
        return float_to_integer(value, primitive);
    }

    if integer_token {
        if !coerce {
            return Err(ErrorCode::TypeMismatch);
        }
        let number = if token.starts_with('-') {
            signed_integer_to_float(token.parse::<i64>().map_err(|_| ErrorCode::OutOfRange)?)?
        } else {
            unsigned_integer_to_float(token.parse::<u64>().map_err(|_| ErrorCode::OutOfRange)?)?
        };
        return float_for_target(number, primitive);
    }

    let value = token.parse::<f64>().map_err(|_| ErrorCode::InvalidToken)?;
    if !value.is_finite() {
        return Err(ErrorCode::NonFinite);
    }
    float_for_target(value, primitive)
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

#[cfg(test)]
mod tests {
    use super::{
        JsonNumberKind, float_for_target, float_to_integer, parse_json_number, parse_text_value,
    };
    use crate::{ErrorCode, ScalarType, numeric::ScalarValue};

    #[test]
    fn json_lexeme_kind_and_decoded_numeric_text_remain_distinct() {
        assert_eq!(
            parse_json_number("1", JsonNumberKind::Integer, ScalarType::Int64, false),
            Ok(ScalarValue::Signed(1)),
        );
        assert_eq!(
            parse_json_number(
                "1.0",
                JsonNumberKind::FractionOrExponent,
                ScalarType::Int64,
                false,
            ),
            Err(ErrorCode::TypeMismatch),
        );
        assert_eq!(
            parse_json_number(
                "1.0",
                JsonNumberKind::FractionOrExponent,
                ScalarType::Int64,
                true,
            ),
            Ok(ScalarValue::Signed(1)),
        );
        assert_eq!(
            parse_text_value("1.0", ScalarType::Int64),
            Err(ErrorCode::InvalidToken),
        );
    }

    #[test]
    fn float32_conversion_preserves_signed_zero_and_reports_underflow_precision() {
        let ScalarValue::Float(json_zero) = parse_json_number(
            "-0.0",
            JsonNumberKind::FractionOrExponent,
            ScalarType::Float32,
            false,
        )
        .unwrap() else {
            panic!("expected a float");
        };
        let ScalarValue::Float(text_zero) = parse_text_value("-0", ScalarType::Float32).unwrap()
        else {
            panic!("expected a float");
        };
        assert_eq!(json_zero.to_bits(), (-0.0_f64).to_bits());
        assert_eq!(text_zero.to_bits(), (-0.0_f64).to_bits());
        assert_eq!(
            float_for_target(1e-46, ScalarType::Float32),
            Err(ErrorCode::PrecisionLoss),
        );
    }

    #[test]
    fn integer_conversion_checks_range_before_fractional_precision() {
        assert_eq!(
            float_to_integer(300.5, ScalarType::UInt8),
            Err(ErrorCode::OutOfRange),
        );
        assert_eq!(
            float_to_integer(0.5, ScalarType::UInt8),
            Err(ErrorCode::PrecisionLoss),
        );
    }
}
