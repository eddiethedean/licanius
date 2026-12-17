//! Assemble planner fields into the shared native workspace dictionary.
use pyo3::{prelude::*, types::PyDict};

#[derive(Default)]
pub struct EstimateFields {
    pub required_bytes: usize,
    pub report_bytes: usize,
    pub field_view_bytes: usize,
    pub sample_bytes: usize,
    pub extra_sample_bytes: usize,
    pub conversion_bytes: usize,
    pub schema_bytes: usize,
    pub summary_bytes: usize,
    pub text_scratch_bytes: usize,
    pub exact_arithmetic_bytes: usize,
    pub predicate_bytes: usize,
    pub dataset_bytes: usize,
    pub effective_workers_upper_bound: usize,
    pub estimate: &'static str,
    pub route_fields: [Option<(&'static str, usize)>; 5],
}

impl EstimateFields {
    pub fn serial() -> Self {
        Self {
            effective_workers_upper_bound: 1,
            ..Self::default()
        }
    }
}

/// Assemble the stable flat native estimate dictionary at the Python boundary.
/// Each route supplies its own categories and capability-specific fields.
pub fn workspace_estimate_to_dict(
    py: Python<'_>,
    mode: &str,
    fields: EstimateFields,
) -> PyResult<Py<PyDict>> {
    let output = PyDict::new(py);
    output.set_item("required_bytes", fields.required_bytes)?;
    output.set_item("report_bytes", fields.report_bytes)?;
    output.set_item("field_view_bytes", fields.field_view_bytes)?;
    output.set_item("sample_bytes", fields.sample_bytes)?;
    output.set_item("extra_sample_bytes", fields.extra_sample_bytes)?;
    output.set_item("conversion_bytes", fields.conversion_bytes)?;
    output.set_item("schema_bytes", fields.schema_bytes)?;
    output.set_item("summary_bytes", fields.summary_bytes)?;
    output.set_item("text_scratch_bytes", fields.text_scratch_bytes)?;
    if fields.exact_arithmetic_bytes != 0 {
        output.set_item("exact_arithmetic_bytes", fields.exact_arithmetic_bytes)?;
    }
    output.set_item(
        "effective_workers_upper_bound",
        fields.effective_workers_upper_bound,
    )?;
    output.set_item("estimate", fields.estimate)?;
    if fields.predicate_bytes != 0 {
        output.set_item("predicate_bytes", fields.predicate_bytes)?;
    }
    if fields.dataset_bytes != 0 {
        output.set_item("dataset_bytes", fields.dataset_bytes)?;
    }
    for (name, value) in fields.route_fields.into_iter().flatten() {
        output.set_item(name, value)?;
    }
    output.set_item("mode", mode)?;
    Ok(output.into())
}
