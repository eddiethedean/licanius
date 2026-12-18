//! Exact Python representations for temporal, decimal and interval fields.
use crate::row_engine as licanius_core;

use licanius_core::exact::{
    Component, DecimalRowCheck, ExactKind, ExactRules, Finding, IntervalKind, TimeUnit,
};
use licanius_core::predicate::{ExactValue, representation_failure};
use licanius_core::{CompiledSchema, ErrorCode};
use licanius_core::{DecimalCoefficient, decimal_coefficient_from_small};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDate, PyDateTime, PyDelta, PyInt, PyTime, PyTuple, PyType};

const DAY_US: i128 = 86_400_000_000;

pub(super) enum ExactRow {
    Date,
    Time,
    Duration,
    Timestamp {
        utc: Option<Py<PyAny>>,
    },
    ArrowOnly,
    Decimal {
        class: Py<PyAny>,
        quantum: Py<PyAny>,
        check: DecimalRowCheck,
    },
    Interval {
        class: Py<PyAny>,
    },
}

impl ExactRow {
    pub(super) fn prepare(
        py: Python<'_>,
        schema: &CompiledSchema,
        interval_types: Option<&Bound<'_, PyTuple>>,
    ) -> PyResult<Vec<Option<Self>>> {
        let mut rows = Vec::new();
        if !schema.has_exact_rules() {
            return Ok(rows);
        }
        rows.try_reserve_exact(schema.fields().len()).map_err(|_| {
            pyo3::exceptions::PyMemoryError::new_err("could not reserve exact Python row types")
        })?;
        for index in 0..schema.fields().len() {
            rows.push(
                schema
                    .exact_rules(index)
                    .map(|rule| Self::for_rule(py, rule, interval_types))
                    .transpose()?,
            );
        }
        Ok(rows)
    }

    fn for_rule(
        py: Python<'_>,
        rule: &ExactRules,
        interval_types: Option<&Bound<'_, PyTuple>>,
    ) -> PyResult<Self> {
        let layout = rule.layout();
        Ok(match layout.kind {
            ExactKind::Date32 | ExactKind::Date64 => Self::Date,
            ExactKind::Time32(_) | ExactKind::Time64(_) => Self::Time,
            ExactKind::Duration(_) => Self::Duration,
            ExactKind::Timestamp(_) => match layout.zone {
                None => Self::Timestamp { utc: None },
                Some("UTC") => Self::Timestamp {
                    utc: Some(
                        py.import("datetime")?
                            .getattr("timezone")?
                            .getattr("utc")?
                            .unbind(),
                    ),
                },
                Some(_) => Self::ArrowOnly,
            },
            ExactKind::Decimal { scale, .. } => {
                let class = py.import("decimal")?.getattr("Decimal")?;
                // A zero with the requested exponent carries the quantum
                // without allocating a coefficient proportional to the scale.
                let quantum = class.call1(((0, (0,), -i64::from(scale)),))?.unbind();
                Self::Decimal {
                    class: class.unbind(),
                    quantum,
                    check: rule.decimal_row_check(),
                }
            }
            ExactKind::Interval(kind) => {
                let index = match kind {
                    IntervalKind::YearMonth => 0,
                    IntervalKind::DayTime => 1,
                    IntervalKind::MonthDayNano => 2,
                };
                let class = match interval_types {
                    Some(types) => types
                        .get_item(index)?
                        .cast_into::<PyType>()?
                        .into_any()
                        .unbind(),
                    None => {
                        return Err(crate::errors::NativeSchemaError::new_err(
                            "record interval validation requires the interface's declared host types",
                        ));
                    }
                };
                Self::Interval { class }
            }
        })
    }

    pub(super) fn require_supported(prepared: &[Option<Self>]) -> PyResult<()> {
        if prepared
            .iter()
            .any(|row| matches!(row, Some(Self::ArrowOnly)))
        {
            return Err(crate::errors::NativeSchemaError::new_err(
                "Python row timestamps require an absent timezone or the UTC label",
            ));
        }
        Ok(())
    }

    pub(super) fn check(
        &self,
        value: &Bound<'_, PyAny>,
        rule: &ExactRules,
    ) -> PyResult<Option<Finding>> {
        self.inspect(value, rule, None)
    }

    pub(super) fn predicate_value(
        &self,
        value: &Bound<'_, PyAny>,
        rule: &ExactRules,
    ) -> PyResult<Option<ExactValue>> {
        let mut canonical = None;
        if self
            .inspect(value, rule, Some(&mut canonical))?
            .is_some_and(|finding| representation_failure(finding.code))
        {
            return Ok(None);
        }
        Ok(canonical)
    }

    fn inspect(
        &self,
        value: &Bound<'_, PyAny>,
        rule: &ExactRules,
        canonical: Option<&mut Option<ExactValue>>,
    ) -> PyResult<Option<Finding>> {
        let py = value.py();
        let result = match (self, rule.layout().kind) {
            (Self::Date, kind @ (ExactKind::Date32 | ExactKind::Date64)) => {
                let Ok(value) = value.cast_exact::<PyDate>() else {
                    return mismatch();
                };
                let Some(days) = calendar_days(value.as_any())? else {
                    return out_of_range();
                };
                let ticks = if kind == ExactKind::Date64 {
                    days * 86_400_000
                } else {
                    days
                };
                remember(canonical, ExactValue::Ticks(ticks));
                rule.check_ticks(ticks)
            }
            (Self::Time, ExactKind::Time32(unit) | ExactKind::Time64(unit)) => {
                let Ok(value) = value.cast_exact::<PyTime>() else {
                    return mismatch();
                };
                let value = value.as_any();
                if !value.getattr(intern!(py, "tzinfo"))?.is_none() || fold(value)? {
                    return mismatch();
                }
                let Some(micros) = clock_micros(value)? else {
                    return out_of_range();
                };
                check_micros(micros, unit, rule, canonical)
            }
            (Self::Duration, ExactKind::Duration(unit)) => {
                let Ok(value) = value.cast_exact::<PyDelta>() else {
                    return mismatch();
                };
                let value = value.as_any();
                let micros = i128::from(attribute(value, intern!(py, "days"))?) * DAY_US
                    + i128::from(attribute(value, intern!(py, "seconds"))?) * 1_000_000
                    + i128::from(attribute(value, intern!(py, "microseconds"))?);
                check_micros(micros, unit, rule, canonical)
            }
            (Self::Timestamp { utc }, ExactKind::Timestamp(unit)) => {
                let Ok(value) = value.cast_exact::<PyDateTime>() else {
                    return mismatch();
                };
                let value = value.as_any();
                let tz = value.getattr(intern!(py, "tzinfo"))?;
                if fold(value)?
                    || !utc
                        .as_ref()
                        .map_or_else(|| tz.is_none(), |utc| tz.is(utc.bind(py)))
                {
                    return mismatch();
                }
                let (Some(days), Some(micros)) = (calendar_days(value)?, clock_micros(value)?)
                else {
                    return out_of_range();
                };
                check_micros(i128::from(days) * DAY_US + micros, unit, rule, canonical)
            }
            (
                Self::Decimal {
                    class,
                    quantum,
                    check,
                },
                ExactKind::Decimal {
                    precision, scale, ..
                },
            ) => {
                if !value.get_type().is(class.bind(py)) {
                    return mismatch();
                }
                return check_decimal(
                    value,
                    quantum.bind(py),
                    precision,
                    scale,
                    rule,
                    *check,
                    canonical,
                );
            }
            (Self::Interval { class }, ExactKind::Interval(kind)) => {
                if !value.get_type().is(class.bind(py)) {
                    return mismatch();
                }
                let mut parts = [0; 3];
                let mut overflowed = false;
                for (index, component) in kind.components().iter().enumerate() {
                    let part = value.getattr(component.as_str())?;
                    if !part.is_exact_instance_of::<PyInt>() {
                        return mismatch();
                    }
                    let number = if *component == Component::Nanoseconds {
                        part.extract::<i64>()
                    } else {
                        part.extract::<i32>().map(i64::from)
                    };
                    match number {
                        Ok(number) => parts[index] = number,
                        // Check the types of later components before reporting overflow.
                        Err(_) => overflowed = true,
                    }
                }
                if overflowed {
                    return out_of_range();
                }
                remember(canonical, ExactValue::Interval(parts));
                rule.check_interval(parts)
            }
            _ => {
                return Err(crate::errors::internal_error(
                    "invalid prepared exact Python scalar",
                ));
            }
        };
        Ok(result)
    }
}

pub(super) fn check_or_convert<const COERCE: bool>(
    exact: &ExactRow,
    value: &Bound<'_, PyAny>,
    rules: &ExactRules,
) -> PyResult<(
    Option<Finding>,
    Option<licanius_core::text_conversion::HostValue>,
)> {
    if COERCE && let Ok(text) = value.cast_exact::<pyo3::types::PyString>() {
        use licanius_core::text_conversion::{parse_host, supports_rich};
        if supports_rich(rules.layout()) {
            if text.as_any().len()? > 128 {
                return Ok((Some(ErrorCode::InvalidToken.into()), None));
            }
            let token = match text.to_str() {
                Ok(token) => token,
                Err(err)
                    if err.is_instance_of::<pyo3::exceptions::PyUnicodeEncodeError>(value.py()) =>
                {
                    return Ok((Some(ErrorCode::InvalidToken.into()), None));
                }
                Err(err) => return Err(err),
            };
            return Ok(match parse_host(token, rules) {
                Ok(output) => (None, Some(output)),
                Err(code) => (Some(code.into()), None),
            });
        }
    }
    Ok((exact.check(value, rules)?, None))
}

fn mismatch() -> PyResult<Option<Finding>> {
    Ok(Some(ErrorCode::TypeMismatch.into()))
}

fn out_of_range() -> PyResult<Option<Finding>> {
    Ok(Some(ErrorCode::OutOfRange.into()))
}

fn attribute(value: &Bound<'_, PyAny>, name: &Bound<'_, pyo3::types::PyString>) -> PyResult<i64> {
    value.getattr(name)?.extract()
}

fn fold(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    Ok(attribute(value, intern!(value.py(), "fold"))? != 0)
}

// Serialized-state constructors can restore exact date/time objects with
// out-of-range components. Check them before computing ticks through the stable ABI.
fn calendar_days(value: &Bound<'_, PyAny>) -> PyResult<Option<i64>> {
    let py = value.py();
    let year = attribute(value, intern!(py, "year"))?;
    let month = attribute(value, intern!(py, "month"))?;
    let day = attribute(value, intern!(py, "day"))?;
    Ok(licanius_core::text_conversion::calendar_days(
        year, month, day,
    ))
}

fn clock_micros(value: &Bound<'_, PyAny>) -> PyResult<Option<i128>> {
    let py = value.py();
    let hour = attribute(value, intern!(py, "hour"))?;
    let minute = attribute(value, intern!(py, "minute"))?;
    let second = attribute(value, intern!(py, "second"))?;
    let subsecond = attribute(value, intern!(py, "microsecond"))?;
    if !(0..24).contains(&hour)
        || !(0..60).contains(&minute)
        || !(0..60).contains(&second)
        || !(0..1_000_000).contains(&subsecond)
    {
        return Ok(None);
    }
    Ok(Some(i128::from(
        ((hour * 60 + minute) * 60 + second) * 1_000_000 + subsecond,
    )))
}

fn remember(slot: Option<&mut Option<ExactValue>>, value: ExactValue) {
    if let Some(slot) = slot {
        *slot = Some(value);
    }
}

fn check_micros(
    micros: i128,
    unit: TimeUnit,
    rule: &ExactRules,
    canonical: Option<&mut Option<ExactValue>>,
) -> Option<Finding> {
    // Widen before multiplying. Python's datetime/timedelta component ranges
    // are bounded well below the widened intermediate's i128 domain.
    let numerator = micros * i128::from(unit.ticks_per_second());
    if numerator % 1_000_000 != 0 {
        return Some(ErrorCode::PrecisionLoss.into());
    }
    match i64::try_from(numerator / 1_000_000) {
        Ok(ticks) => {
            remember(canonical, ExactValue::Ticks(ticks));
            rule.check_ticks(ticks)
        }
        Err(_) => Some(ErrorCode::OutOfRange.into()),
    }
}

fn check_decimal(
    value: &Bound<'_, PyAny>,
    quantum: &Bound<'_, PyAny>,
    precision: u8,
    scale: i32,
    rule: &ExactRules,
    check: DecimalRowCheck,
    canonical: Option<&mut Option<ExactValue>>,
) -> PyResult<Option<Finding>> {
    let py = value.py();
    if !value
        .call_method0(intern!(py, "is_finite"))?
        .extract::<bool>()?
    {
        return Ok(Some(ErrorCode::NonFinite.into()));
    }
    if !value
        .call_method1(intern!(py, "same_quantum"), (quantum,))?
        .extract::<bool>()?
    {
        return mismatch();
    }
    let adjusted = value
        .call_method0(intern!(py, "adjusted"))?
        .extract::<i64>()?;
    if adjusted >= i64::from(precision) - i64::from(scale) {
        return Ok(Some(ErrorCode::OutOfRange.into()));
    }
    // For a finite Decimal at exponent -scale, adjusted() is the
    // coefficient's digit count minus 1 and scale, including signed zero.
    // The precision check above also bounds the declared storage width.
    if canonical.is_none() && matches!(check, DecimalRowCheck::Domain) {
        return Ok(None);
    }
    if canonical.is_none() && matches!(check, DecimalRowCheck::Nonnegative) {
        let negative = value.call_method0(intern!(py, "is_signed"))?.is_truthy()?
            && !value.call_method0(intern!(py, "is_zero"))?.is_truthy()?;
        return Ok(negative.then_some(ErrorCode::LowerBound.into()));
    }
    if canonical.is_none()
        && matches!(check, DecimalRowCheck::MultipleOfFive)
        && let Some(digit) = fixed_point_last_digit(value, scale)?
    {
        return Ok((digit % 5 != 0).then_some(ErrorCode::NotMultipleOf.into()));
    }
    // adjusted() and same_quantum() inspect the exact Decimal without making
    // a digit tuple. The conversion below is therefore bounded by precision.
    let parts = value
        .call_method0(intern!(py, "as_tuple"))?
        .cast_into::<PyTuple>()?;
    let digits = parts.get_item(1)?.cast_into_exact::<PyTuple>()?;
    if digits.len() > usize::from(precision) {
        return Ok(Some(ErrorCode::OutOfRange.into()));
    }
    if canonical.is_none() && matches!(check, DecimalRowCheck::MultipleOfFive) {
        // The exact Decimal tuple has at least one digit. Divisibility of
        // the coefficient depends on its last digit regardless of its sign.
        let last = digits.get_item(digits.len() - 1)?.extract::<u8>()?;
        return Ok((last % 5 != 0).then_some(ErrorCode::NotMultipleOf.into()));
    }
    let negative = parts.get_item(0)?.extract::<u8>()? != 0;
    let mut coefficient = DecimalCoefficient::ZERO;
    for digit in digits.iter() {
        coefficient = coefficient * decimal_coefficient_from_small(10)
            + decimal_coefficient_from_small(i128::from(digit.extract::<u8>()?));
    }
    let coefficient = if negative { -coefficient } else { coefficient };
    remember(canonical, ExactValue::Decimal(coefficient));
    Ok(rule.check_decimal(coefficient))
}

fn fixed_point_last_digit(value: &Bound<'_, PyAny>, scale: i32) -> PyResult<Option<u8>> {
    if !(0..=6).contains(&scale) {
        return Ok(None);
    }
    // The domain checks bound the digit count. At exponent -6..=0,
    // an exact Decimal's string uses fixed point with all trailing zeros.
    let text = value.str()?;
    Ok(fixed_point_digit(text.to_str()?.as_bytes(), scale as usize))
}

fn fixed_point_digit(bytes: &[u8], scale: usize) -> Option<u8> {
    let unsigned = bytes.strip_prefix(b"-").unwrap_or(bytes);
    if scale == 0 {
        return unsigned
            .last()
            .filter(|_| unsigned.iter().all(u8::is_ascii_digit))
            .map(|digit| digit - b'0');
    }
    let radix = unsigned.len().checked_sub(scale + 1)?;
    let (whole, fraction) = unsigned.split_at(radix);
    let fraction = fraction.strip_prefix(b".")?;
    if whole.is_empty() || !whole.iter().chain(fraction).all(u8::is_ascii_digit) {
        return None;
    }
    fraction.last().map(|digit| digit - b'0')
}

#[cfg(test)]
mod tests {
    use super::fixed_point_digit;

    #[test]
    fn fixed_point_guard_requires_exact_fraction_width_and_ascii_digits() {
        for (bytes, scale, expected) in [
            (&b"-0"[..], 0, Some(0)),
            (&b"-0.000000"[..], 6, Some(0)),
            (&b"0.05"[..], 2, Some(5)),
            (&b"-100.50"[..], 2, Some(0)),
            (&b"12345"[..], 0, Some(5)),
            (&b"1E+0"[..], 0, None),
            (&b"1e-2"[..], 2, None),
            (&b"-"[..], 0, None),
            (&b"+15"[..], 0, None),
            (&b".05"[..], 2, None),
            (&b"1005"[..], 2, None),
            (&b"1.5"[..], 2, None),
            (&b"1.500"[..], 2, None),
            ("1.é".as_bytes(), 2, None),
        ] {
            assert_eq!(fixed_point_digit(bytes, scale), expected);
        }
    }
}
