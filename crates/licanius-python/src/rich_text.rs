//! Box a host-checked exact scalar only when output is requested.
use licanius_core::text_conversion::RichValue;
use pyo3::prelude::*;

pub(crate) fn box_rich(py: Python<'_>, value: RichValue) -> PyResult<Bound<'_, PyAny>> {
    match value {
        RichValue::Decimal { coefficient, scale } => py
            .import("decimal")?
            .getattr("Decimal")?
            .call1((format!("{coefficient}e-{scale}"),)),
        RichValue::Date(days) => py
            .import("datetime")?
            .getattr("date")?
            .call_method1("fromordinal", (i64::from(days) + 719_163,)),
        RichValue::Timestamp { ticks, unit, utc } => {
            let dt = py.import("datetime")?;
            let micros =
                (i128::from(ticks) * 1_000_000 / i128::from(unit.ticks_per_second())) as i64;
            let delta = dt.getattr("timedelta")?.call1((0, 0, micros))?;
            let tz = if utc {
                dt.getattr("timezone")?.getattr("utc")?
            } else {
                py.None().into_bound(py)
            };
            dt.getattr("datetime")?
                .call1((1970, 1, 1, 0, 0, 0, 0, tz))?
                .add(delta)
        }
    }
}
