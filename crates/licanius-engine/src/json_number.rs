//! Translate a bounded JSON number token to a scalar for validation.
//! Syntax errors abort the document. Conversion errors belong to the field.
use crate::{
    ErrorCode, ScalarType,
    json_reader::{JsonReader, ReadError},
    numeric::ScalarValue,
    scalar_conversion::{float_for_target, parse_json_number},
};

/// Consume one number, preserving the distinction between integer and
/// fractional tokens. Each shortcut commits only after proving its delimiter
/// and record bounds. On a miss the full parser still sees the original token.
#[inline]
pub fn read<F: FnMut() -> bool>(
    reader: &mut JsonReader<'_, F>,
    target: ScalarType,
    coerce: bool,
) -> Result<Result<ScalarValue, ErrorCode>, ReadError> {
    use ScalarType::*;
    match target {
        UInt8 | UInt16 | UInt32 | UInt64 => {
            if let Some(n) = reader.try_unsigned_integer() {
                return Ok(Ok(ScalarValue::Unsigned(n)));
            }
        }
        Int8 | Int16 | Int32 | Int64 => {
            if let Some(n) = reader.try_single_digit_integer() {
                return Ok(Ok(ScalarValue::Signed(n)));
            }
            if let Some(n) = reader.try_unsigned_integer() {
                return Ok(i64::try_from(n)
                    .map(ScalarValue::Signed)
                    .map_err(|_| ErrorCode::OutOfRange));
            }
        }
        Float32 | Float64 => {
            if let Some(n) = reader.try_short_decimal() {
                return Ok(float_for_target(n, target));
            }
        }
        _ => {}
    }
    let (token, kind) = reader.read_number()?;
    Ok(parse_json_number(token, kind, target, coerce))
}
