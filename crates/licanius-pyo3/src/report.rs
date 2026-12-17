use licanius_engine::ErrorCode;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};

/// Render the common exact counters and truncation state for validation routes.
/// Sampling buffers and ordering remain owned by each route's report adapter.
pub fn set_validation_report_summary(
    output: &Bound<'_, PyDict>,
    rows_examined: u64,
    error_count: u64,
    retained_errors: usize,
) -> PyResult<()> {
    output.set_item("rows_examined", rows_examined)?;
    output.set_item("error_count", error_count)?;
    output.set_item("valid", error_count == 0)?;
    output.set_item("truncated", error_count > retained_errors as u64)?;
    Ok(())
}

/// Pack one flat finding in the common native tuple shape.
pub fn append_flat_issue(
    output: &Bound<'_, PyList>,
    row: u64,
    field_index: Option<u32>,
    field: Option<&str>,
    code: ErrorCode,
) -> PyResult<()> {
    output.append((row, field_index, field, code.as_str()))
}
