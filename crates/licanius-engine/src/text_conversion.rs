//! Exact text conversion for supported date, timestamp and decimal domains.
use crate::{
    ErrorCode,
    exact_layout::{ExactKind, ExactLayout, TimeUnit},
    exact_rules::ExactRules,
    numeric::ScalarValue,
};
use ethnum::I256;

mod decimal;
pub use decimal::HostDecimal;
pub type HostValue = RichValue<HostDecimal>;
pub type HostConverted = Converted<HostDecimal>;

const NS: i128 = 1_000_000_000;
const DAY_SECONDS: i64 = 86_400;

#[derive(Clone, Copy)]
pub enum RichValue<D = I256> {
    Date(i32),
    Timestamp {
        ticks: i64,
        unit: TimeUnit,
        utc: bool,
    },
    Decimal {
        coefficient: D,
        scale: i32,
    },
}

#[derive(Clone, Copy)]
pub enum Converted<D = I256> {
    Scalar(ScalarValue),
    Rich(RichValue<D>),
}

impl<D> RichValue<D> {
    /// Convert only the decimal representation at a binding boundary.
    pub fn map_decimal<E>(self, convert: impl FnOnce(D) -> E) -> RichValue<E> {
        match self {
            Self::Date(days) => RichValue::Date(days),
            Self::Timestamp { ticks, unit, utc } => RichValue::Timestamp { ticks, unit, utc },
            Self::Decimal { coefficient, scale } => RichValue::Decimal {
                coefficient: convert(coefficient),
                scale,
            },
        }
    }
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

pub fn parse_rich(text: &str, rules: &ExactRules, host: bool) -> Result<RichValue, ErrorCode> {
    parse_with_decimal(text, rules, host, true, decimal::checked_coefficient)
}

/// Validate in the host domain and retain scaled decimal digits for Python output.
pub fn parse_host(text: &str, rules: &ExactRules) -> Result<HostValue, ErrorCode> {
    parse_with_decimal(text, rules, true, true, HostDecimal::checked)
}

/// Parse the canonical representation independently of leaf constraints.
pub fn parse_predicate(text: &str, rules: &ExactRules, host: bool) -> Result<RichValue, ErrorCode> {
    parse_with_decimal(text, rules, host, false, |negative, digits, _| {
        Ok(decimal::coefficient(negative, digits))
    })
}

fn parse_with_decimal<D>(
    text: &str,
    rules: &ExactRules,
    host: bool,
    apply_constraints: bool,
    check: impl FnOnce(bool, &[u8], &ExactRules) -> Result<D, ErrorCode>,
) -> Result<RichValue<D>, ErrorCode> {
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
            let mut storage = [b'0'; 76];
            let (negative, digits) =
                decimal::decimal_digits(bytes, precision, scale as usize, &mut storage)?;
            let coefficient = check(negative, digits, rules)?;
            return Ok(RichValue::Decimal { coefficient, scale });
        }
        _ => return Err(ErrorCode::TypeMismatch),
    };
    match finding.filter(|finding| {
        apply_constraints || crate::predicate::representation_failure(finding.code)
    }) {
        Some(finding) => Err(finding.code),
        None => Ok(value),
    }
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
    let seconds = days * DAY_SECONDS + hours * 3600 + minutes * 60 + seconds - offset;
    // Even with a zone offset, only nanosecond ticks can exceed i64
    // in this four-digit year domain. Compare exact instants before
    // rejecting fractional precision, including at the host endpoints.
    let instant = i128::from(seconds) * NS + i128::from(fractional);
    let host_range = -62_135_596_800 * NS..=253_402_300_800 * NS - 1000;
    if host && !host_range.contains(&instant) {
        return Err(ErrorCode::OutOfRange);
    }
    let (ticks, remainder) = match unit {
        TimeUnit::Second => (seconds, fractional),
        TimeUnit::Millisecond => (
            seconds * 1_000 + fractional / 1_000_000,
            fractional % 1_000_000,
        ),
        TimeUnit::Microsecond => (seconds * 1_000_000 + fractional / 1_000, fractional % 1_000),
        TimeUnit::Nanosecond => (
            i64::try_from(instant).map_err(|_| ErrorCode::OutOfRange)?,
            if host { fractional % 1_000 } else { 0 },
        ),
    };
    if remainder != 0 {
        return Err(ErrorCode::PrecisionLoss);
    }
    Ok(ticks)
}
