//! Exact scalar parsing shared by Arrow, Python and JSON conversion.
use arrow_buffer::i256;

use crate::exact::{ExactKind, ExactLayout, ExactRules, TimeUnit};
use crate::{CompiledField, ErrorCode, ScalarValue, scalar_conversion::parse_text_value};

const NS: i128 = 1_000_000_000;
const DAY_SECONDS: i64 = 86_400;

#[derive(Clone, Copy)]
pub enum RichValue {
    Date(i32),
    Timestamp {
        ticks: i64,
        unit: TimeUnit,
        utc: bool,
    },
    Decimal {
        coefficient: i256,
        scale: i32,
    },
}

#[derive(Clone, Copy)]
pub enum Converted {
    Scalar(ScalarValue),
    Rich(RichValue),
}

pub fn supports_rich(layout: ExactLayout<'_>) -> bool {
    match layout.kind {
        ExactKind::Date32 => true,
        ExactKind::Timestamp(_) => matches!(layout.zone, None | Some("UTC")),
        ExactKind::Decimal {
            precision, scale, ..
        } => (0..=i32::from(precision)).contains(&scale),
        _ => false,
    }
}

pub fn convert_text(
    text: &str,
    field: CompiledField<'_>,
    exact: Option<&ExactRules>,
    host: bool,
) -> Result<Converted, ErrorCode> {
    if let Some(exact) = exact {
        return parse_rich(text, exact, host).map(Converted::Rich);
    }
    let value = parse_text_value(text, field.spec().primitive)?;
    field
        .check_scalar(value)
        .map_or(Ok(Converted::Scalar(value)), Err)
}

pub fn parse_rich(text: &str, rules: &ExactRules, host: bool) -> Result<RichValue, ErrorCode> {
    let layout = rules.layout();
    if !supports_rich(layout) {
        return Err(ErrorCode::TypeMismatch);
    }
    if text.len() > 128 || !text.is_ascii() {
        return Err(ErrorCode::InvalidToken);
    }
    let bytes = text.as_bytes();
    let (value, finding) = match layout.kind {
        ExactKind::Date32 => {
            let days = parse_date(bytes)? as i32;
            (RichValue::Date(days), rules.check_ticks(i64::from(days)))
        }
        ExactKind::Timestamp(unit) => {
            let utc = layout.zone.is_some();
            let ticks = parse_timestamp(bytes, unit, utc, host)?;
            (
                RichValue::Timestamp { ticks, unit, utc },
                rules.check_ticks(ticks),
            )
        }
        ExactKind::Decimal {
            precision, scale, ..
        } => {
            let coefficient = parse_decimal(bytes, precision, scale as usize)?;
            (
                RichValue::Decimal { coefficient, scale },
                rules.check_decimal(coefficient),
            )
        }
        _ => return Err(ErrorCode::TypeMismatch),
    };
    finding.map_or(Ok(value), |finding| Err(finding.code))
}

fn digits(bytes: &[u8]) -> Result<i64, ErrorCode> {
    bytes.iter().try_fold(0, |number, &byte| {
        if !byte.is_ascii_digit() {
            return Err(ErrorCode::InvalidToken);
        }
        Ok(number * 10 + i64::from(byte - b'0'))
    })
}

fn month_starts(year: i64) -> &'static [i64; 13] {
    const COMMON: [i64; 13] = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334, 365];
    const LEAP: [i64; 13] = [0, 31, 60, 91, 121, 152, 182, 213, 244, 274, 305, 335, 366];
    if year % 4 == 0 && (year % 100 != 0 || year % 400 == 0) {
        &LEAP
    } else {
        &COMMON
    }
}

pub fn calendar_days(year: i64, month: i64, day: i64) -> Option<i64> {
    if !(1..=9999).contains(&year) || !(1..=12).contains(&month) {
        return None;
    }
    let previous = year - 1;
    let months = month_starts(year);
    let start = months[month as usize - 1];
    let length = months[month as usize] - start;
    if !(1..=length).contains(&day) {
        return None;
    }
    Some(
        365 * previous + previous / 4 - previous / 100 + previous / 400 + start + day - 1 - 719_162,
    )
}

/// Convert signed epoch days to the host calendar domain, years 1–9999.
pub fn calendar_date(days: i64) -> Option<(i32, u8, u8)> {
    let ordinal = days.checked_add(719_162)?;
    if !(0..3_652_059).contains(&ordinal) {
        return None;
    }
    // Decompose the zero-based ordinal into Gregorian cycles. A leap
    // cycle's final ordinal still belongs to its last year.
    let cycles = ordinal / 146_097;
    let within_cycle = ordinal % 146_097;
    let centuries = (within_cycle / 36_524).min(3);
    let within_century = within_cycle - centuries * 36_524;
    let leap_cycles = within_century / 1_461;
    let within_leap_cycle = within_century % 1_461;
    let years = (within_leap_cycle / 365).min(3);
    let year = cycles * 400 + centuries * 100 + leap_cycles * 4 + years + 1;
    let day_of_year = within_leap_cycle - years * 365;
    let months = month_starts(year);
    let month = months.partition_point(|&start| start <= day_of_year);
    Some((
        year as i32,
        month as u8,
        (day_of_year - months[month - 1] + 1) as u8,
    ))
}

fn parse_date(bytes: &[u8]) -> Result<i64, ErrorCode> {
    if bytes.len() != 10 || bytes[4] != b'-' || bytes[7] != b'-' {
        return Err(ErrorCode::InvalidToken);
    }
    calendar_days(
        digits(&bytes[..4])?,
        digits(&bytes[5..7])?,
        digits(&bytes[8..])?,
    )
    .ok_or(ErrorCode::InvalidToken)
}

fn parse_timestamp(bytes: &[u8], unit: TimeUnit, utc: bool, host: bool) -> Result<i64, ErrorCode> {
    if bytes.len() < 19 || bytes[10] != b'T' || bytes[13] != b':' || bytes[16] != b':' {
        return Err(ErrorCode::InvalidToken);
    }
    let days = parse_date(&bytes[..10])?;
    let hours = digits(&bytes[11..13])?;
    let minutes = digits(&bytes[14..16])?;
    let seconds = digits(&bytes[17..19])?;
    if hours >= 24 || minutes >= 60 || seconds >= 60 {
        return Err(ErrorCode::InvalidToken);
    }
    let mut suffix = &bytes[19..];
    let mut fractional = 0;
    if let Some(rest) = suffix.strip_prefix(b".") {
        let count = rest.iter().take_while(|byte| byte.is_ascii_digit()).count();
        if !(1..=9).contains(&count) {
            return Err(ErrorCode::InvalidToken);
        }
        fractional = digits(&rest[..count])? * 10_i64.pow((9 - count) as u32);
        suffix = &rest[count..];
    }
    let offset = match (utc, suffix) {
        (false, []) | (true, b"Z") => 0,
        (true, [sign @ (b'+' | b'-'), a, b, b':', c, d]) => {
            let hour = digits(&[*a, *b])?;
            let minute = digits(&[*c, *d])?;
            if hour >= 24 || minute >= 60 || (*sign == b'-' && hour == 0 && minute == 0) {
                return Err(ErrorCode::InvalidToken);
            }
            (hour * 3600 + minute * 60) * if *sign == b'-' { -1 } else { 1 }
        }
        _ => return Err(ErrorCode::InvalidToken),
    };
    let instant = i128::from(days * DAY_SECONDS + hours * 3600 + minutes * 60 + seconds - offset)
        * NS
        + i128::from(fractional);
    let stride = NS / i128::from(unit.ticks_per_second());
    let native = i128::from(i64::MIN) * stride..=i128::from(i64::MAX) * stride;
    let host_range = -62_135_596_800 * NS..=253_402_300_800 * NS - 1000;
    if !native.contains(&instant) || (host && !host_range.contains(&instant)) {
        return Err(ErrorCode::OutOfRange);
    }
    if instant % stride != 0 || (host && instant % 1000 != 0) {
        return Err(ErrorCode::PrecisionLoss);
    }
    Ok((instant / stride) as i64)
}

fn parse_decimal(bytes: &[u8], precision: u8, scale: usize) -> Result<i256, ErrorCode> {
    const CHUNK_DIGITS: u32 = 19;
    const CHUNK_BASE: i256 = i256::from_i128(10_i128.pow(CHUNK_DIGITS));
    let (negative, bytes) = match bytes {
        [b'-', rest @ ..] => (true, rest),
        [b'+', rest @ ..] => (false, rest),
        bytes => (false, bytes),
    };
    let point = bytes
        .iter()
        .position(|&byte| byte == b'.')
        .unwrap_or(bytes.len());
    let whole = &bytes[..point];
    let fraction = bytes.get(point.saturating_add(1)..).unwrap_or_default();
    if whole.is_empty()
        || (point != bytes.len() && fraction.is_empty())
        || !whole.iter().chain(fraction).all(u8::is_ascii_digit)
    {
        return Err(ErrorCode::InvalidToken);
    }
    let kept = fraction.len().min(scale);
    let extra = fraction[kept..].iter().any(|&digit| digit != b'0');
    let digits = whole
        .iter()
        .chain(&fraction[..kept])
        .copied()
        .chain(std::iter::repeat_n(b'0', scale - kept))
        .skip_while(|&digit| digit == b'0');
    let mut coefficient = i256::ZERO;
    let mut chunk = 0_u64;
    let mut chunk_digits = 0;
    let mut count = 0;
    let mut all_nines = true;
    for byte in digits {
        count += 1;
        if count > precision {
            return Err(ErrorCode::OutOfRange);
        }
        all_nines &= byte == b'9';
        // Each 19-digit group fits in u64. Only the assembled coefficient
        // needs wide arithmetic, and 76 digits fit in a signed i256.
        chunk = chunk * 10 + u64::from(byte - b'0');
        chunk_digits += 1;
        if chunk_digits == CHUNK_DIGITS {
            coefficient = coefficient * CHUNK_BASE + i256::from_i128(i128::from(chunk));
            chunk = 0;
            chunk_digits = 0;
        }
    }
    if extra {
        return Err(if count == precision && all_nines {
            ErrorCode::OutOfRange
        } else {
            ErrorCode::PrecisionLoss
        });
    }
    if chunk_digits != 0 {
        coefficient = coefficient * i256::from_i128(10_i128.pow(chunk_digits))
            + i256::from_i128(i128::from(chunk));
    }
    Ok(if negative { -coefficient } else { coefficient })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decimal_chunks_keep_exact_digits_at_every_group_boundary() {
        for precision in [1, 18, 19, 20, 37, 38, 39, 56, 57, 58, 75, 76] {
            let coefficient: String = (0..precision).map(|i| char::from(b'1' + i % 9)).collect();
            for scale in [0, precision / 2, precision] {
                let (whole, fraction) = coefficient.split_at(usize::from(precision - scale));
                let text = match (whole, fraction) {
                    (_, "") => format!("-000{whole}"),
                    _ => format!("-000{whole}.{fraction}00"),
                };
                let expected = format!("-{coefficient}").parse::<i256>().unwrap();
                assert_eq!(
                    parse_decimal(text.as_bytes(), precision, usize::from(scale)),
                    Ok(expected)
                );
            }
        }
        assert_eq!(parse_decimal(b"0.991", 2, 2), Err(ErrorCode::OutOfRange));
        assert_eq!(parse_decimal(b"0.989", 2, 2), Err(ErrorCode::PrecisionLoss));
    }
}
