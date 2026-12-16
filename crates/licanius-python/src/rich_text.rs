//! Box a host-checked exact scalar only when output is requested.
use std::io::Write;

use arrow_buffer::i256;
use licanius_core::exact::TimeUnit;
use licanius_core::text_conversion::{RichValue, calendar_date};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDate, PyDateTime, PyType, PyTzInfo};

use crate::errors::internal_error;

const MICROS_PER_DAY: i64 = 86_400_000_000;

pub(crate) fn box_rich(py: Python<'_>, value: RichValue) -> PyResult<Bound<'_, PyAny>> {
    match value {
        RichValue::Decimal { coefficient, scale } => {
            static DECIMAL: PyOnceLock<Py<PyType>> = PyOnceLock::new();
            // Sign, at most 76 digits, and at most four suffix bytes.
            let mut storage = [0; 81];
            let text = decimal_text(&mut storage, coefficient, scale)?;
            DECIMAL.import(py, "decimal", "Decimal")?.call1((text,))
        }
        RichValue::Date(days) => {
            let (year, month, day) = host_date(i64::from(days))?;
            Ok(PyDate::new(py, year, month, day)?.into_any())
        }
        RichValue::Timestamp { ticks, unit, utc } => {
            // Parsing checked the datetime range and whole microseconds.
            let micros = match unit {
                TimeUnit::Second => ticks * 1_000_000,
                TimeUnit::Millisecond => ticks * 1_000,
                TimeUnit::Microsecond => ticks,
                TimeUnit::Nanosecond => ticks / 1_000,
            };
            let (year, month, day) = host_date(micros.div_euclid(MICROS_PER_DAY))?;
            let time = micros.rem_euclid(MICROS_PER_DAY);
            let seconds = time / 1_000_000;
            let tz = utc.then(|| PyTzInfo::utc(py)).transpose()?;
            Ok(PyDateTime::new(
                py,
                year,
                month,
                day,
                (seconds / 3_600) as u8,
                ((seconds / 60) % 60) as u8,
                (seconds % 60) as u8,
                (time % 1_000_000) as u32,
                tz.as_deref(),
            )?
            .into_any())
        }
    }
}

fn host_date(days: i64) -> PyResult<(i32, u8, u8)> {
    calendar_date(days).ok_or_else(|| internal_error("normalized date exceeds the Python range"))
}

fn decimal_text(storage: &mut [u8; 81], coefficient: i256, scale: i32) -> PyResult<&str> {
    let mut remaining = storage.as_mut_slice();
    write_coefficient(&mut remaining, coefficient)
        .and_then(|()| write!(remaining, "e-{scale}"))
        .map_err(|_| internal_error("normalized decimal exceeds its text buffer"))?;
    let unused = remaining.len();
    std::str::from_utf8(&storage[..storage.len() - unused])
        .map_err(|_| internal_error("could not encode normalized decimal"))
}

fn write_coefficient(output: &mut &mut [u8], coefficient: i256) -> std::io::Result<()> {
    const HALF_BASE: i256 = i256::from_i128(10_i128.pow(38));
    const ZEROS: [u8; 38] = [b'0'; 38];
    if coefficient.is_negative() {
        output.write_all(b"-")?;
    }
    let magnitude = coefficient.wrapping_abs();
    if magnitude < HALF_BASE {
        return write!(output, "{}", magnitude.as_i128());
    }
    // Both 38-digit groups fit in i128. Write any leading zeroes in
    // one copy so values near a power of ten don't pad digit by digit.
    let (high, low) = magnitude.wrapping_div_rem(HALF_BASE);
    let low = low.as_i128();
    let digits = (low.checked_ilog10().unwrap_or(0) + 1) as usize;
    write!(output, "{}", high.as_i128())?;
    output.write_all(&ZEROS[..38 - digits])?;
    write!(output, "{low}")
}
