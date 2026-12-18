//! Box a host-checked exact scalar only when output is requested.
use licanius_engine::exact_layout::TimeUnit;
use licanius_engine::text_conversion::{HostValue, calendar_date};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDate, PyDateTime, PyType, PyTzInfo};

use crate::errors::internal_error;

const MICROS_PER_DAY: i64 = 86_400_000_000;

pub fn box_rich(py: Python<'_>, value: HostValue) -> PyResult<Bound<'_, PyAny>> {
    match value {
        HostValue::Decimal { coefficient, scale } => {
            static DECIMAL: PyOnceLock<Py<PyType>> = PyOnceLock::new();
            let mut storage = [0; 79];
            let text = coefficient
                .fixed_point(scale, &mut storage)
                .ok_or_else(|| internal_error("invalid normalized decimal"))?;
            DECIMAL.import(py, "decimal", "Decimal")?.call1((text,))
        }
        HostValue::Date(days) => {
            let (year, month, day) = host_date(i64::from(days))?;
            Ok(PyDate::new(py, year, month, day)?.into_any())
        }
        HostValue::Timestamp { ticks, unit, utc } => {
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
