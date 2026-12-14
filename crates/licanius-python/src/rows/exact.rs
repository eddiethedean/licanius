//! Exact Python representations for temporal, decimal and interval fields.

use arrow_buffer::i256;
use licanius_core::exact::{Component, ExactKind, ExactRules, Finding, IntervalKind, TimeUnit};
use licanius_core::{CompiledSchema, ErrorCode};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDate, PyDateTime, PyDelta, PyInt, PyTime, PyTuple};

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
    },
    Interval {
        class: Py<PyAny>,
    },
}

impl ExactRow {
    pub(super) fn prepare(py: Python<'_>, schema: &CompiledSchema) -> PyResult<Vec<Option<Self>>> {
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
                    .map(|rule| Self::for_rule(py, rule))
                    .transpose()?,
            );
        }
        Ok(rows)
    }

    fn for_rule(py: Python<'_>, rule: &ExactRules) -> PyResult<Self> {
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
                }
            }
            ExactKind::Interval(kind) => {
                let name = match kind {
                    IntervalKind::YearMonth => "YearMonthInterval",
                    IntervalKind::DayTime => "DayTimeInterval",
                    IntervalKind::MonthDayNano => "MonthDayNanoInterval",
                };
                let class = py.import("licanius._exact")?.getattr(name)?.unbind();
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
        let py = value.py();
        let result = match (self, rule.layout().kind) {
            (Self::Date, kind @ (ExactKind::Date32 | ExactKind::Date64)) => {
                let Ok(value) = value.cast_exact::<PyDate>() else {
                    return mismatch();
                };
                let days = calendar_days(value.as_any())?;
                let ticks = if kind == ExactKind::Date64 {
                    days * 86_400_000
                } else {
                    days
                };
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
                check_micros(clock_micros(value)?, unit, rule)
            }
            (Self::Duration, ExactKind::Duration(unit)) => {
                let Ok(value) = value.cast_exact::<PyDelta>() else {
                    return mismatch();
                };
                let value = value.as_any();
                let micros = i128::from(attribute(value, intern!(py, "days"))?) * DAY_US
                    + i128::from(attribute(value, intern!(py, "seconds"))?) * 1_000_000
                    + i128::from(attribute(value, intern!(py, "microseconds"))?);
                check_micros(micros, unit, rule)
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
                let micros = i128::from(calendar_days(value)?) * DAY_US + clock_micros(value)?;
                check_micros(micros, unit, rule)
            }
            (
                Self::Decimal { class, quantum },
                ExactKind::Decimal {
                    precision, scale, ..
                },
            ) => {
                if !value.get_type().is(class.bind(py)) {
                    return mismatch();
                }
                return check_decimal(value, quantum.bind(py), precision, scale, rule);
            }
            (Self::Interval { class }, ExactKind::Interval(kind)) => {
                if !value.get_type().is(class.bind(py)) {
                    return mismatch();
                }
                let mut parts = [0; 3];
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
                    let Ok(number) = number else {
                        return Ok(Some(ErrorCode::OutOfRange.into()));
                    };
                    parts[index] = number;
                }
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

fn mismatch() -> PyResult<Option<Finding>> {
    Ok(Some(ErrorCode::TypeMismatch.into()))
}

fn attribute(value: &Bound<'_, PyAny>, name: &Bound<'_, pyo3::types::PyString>) -> PyResult<i64> {
    value.getattr(name)?.extract()
}

fn fold(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    Ok(attribute(value, intern!(value.py(), "fold"))? != 0)
}

// Only exact standard-library date/time objects reach these fixed attribute
// accesses, which also work through CPython's minimum stable ABI.
fn calendar_days(value: &Bound<'_, PyAny>) -> PyResult<i64> {
    let py = value.py();
    let year = attribute(value, intern!(py, "year"))?;
    let month = attribute(value, intern!(py, "month"))? as usize;
    let day = attribute(value, intern!(py, "day"))?;
    let previous = year - 1;
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let month_start = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334];
    Ok(365 * previous + previous / 4 - previous / 100
        + previous / 400
        + month_start[month - 1]
        + i64::from(leap && month > 2)
        + day
        - 1
        - 719_162)
}

fn clock_micros(value: &Bound<'_, PyAny>) -> PyResult<i128> {
    let py = value.py();
    let hour = attribute(value, intern!(py, "hour"))?;
    let minute = attribute(value, intern!(py, "minute"))?;
    let second = attribute(value, intern!(py, "second"))?;
    let subsecond = attribute(value, intern!(py, "microsecond"))?;
    Ok(i128::from(
        ((hour * 60 + minute) * 60 + second) * 1_000_000 + subsecond,
    ))
}

fn check_micros(micros: i128, unit: TimeUnit, rule: &ExactRules) -> Option<Finding> {
    // Widen before multiplying. Python's datetime/timedelta component ranges
    // are bounded well below the widened intermediate's i128 domain.
    let numerator = micros * i128::from(unit.ticks_per_second());
    if numerator % 1_000_000 != 0 {
        return Some(ErrorCode::PrecisionLoss.into());
    }
    match i64::try_from(numerator / 1_000_000) {
        Ok(ticks) => rule.check_ticks(ticks),
        Err(_) => Some(ErrorCode::OutOfRange.into()),
    }
}

fn check_decimal(
    value: &Bound<'_, PyAny>,
    quantum: &Bound<'_, PyAny>,
    precision: u8,
    scale: i32,
    rule: &ExactRules,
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
    // adjusted() and same_quantum() inspect the exact Decimal without making
    // a digit tuple. The conversion below is therefore bounded by precision.
    let parts = value
        .call_method0(intern!(py, "as_tuple"))?
        .cast_into::<PyTuple>()?;
    let negative = parts.get_item(0)?.extract::<u8>()? != 0;
    let digits = parts.get_item(1)?.cast_into_exact::<PyTuple>()?;
    if digits.len() > usize::from(precision) {
        return Ok(Some(ErrorCode::OutOfRange.into()));
    }
    let mut coefficient = i256::ZERO;
    for digit in digits.iter() {
        coefficient =
            coefficient * i256::from_i128(10) + i256::from_i128(i128::from(digit.extract::<u8>()?));
    }
    Ok(rule.check_decimal(if negative { -coefficient } else { coefficient }))
}
