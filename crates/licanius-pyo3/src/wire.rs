//! Pack adapter results and failures in the interface's plain Python shape.
use pyo3::{
    exceptions::PyKeyError,
    prelude::*,
    types::{PyDict, PyList, PyTuple},
};

use crate::errors::*;

fn required<'py>(data: &Bound<'py, PyDict>, name: &'static str) -> PyResult<Bound<'py, PyAny>> {
    data.get_item(name)?
        .ok_or_else(|| PyKeyError::new_err(name))
}

fn capacity(data: &Bound<'_, PyDict>, name: &'static str) -> PyResult<usize> {
    data.get_item(name)?.map_or(Ok(0), |item| item.extract())
}

fn capacities<'py>(data: &Bound<'py, PyDict>, mode: &str) -> PyResult<Bound<'py, PyTuple>> {
    let rows = !mode.starts_with("arrow");
    let field_kind = if mode.starts_with("json") {
        "json_field_state"
    } else if rows {
        "row_field_slots"
    } else {
        "primitive_field_views"
    };
    let mut values = Vec::new();
    values.try_reserve_exact(24).map_err(|_| {
        pyo3::exceptions::PyMemoryError::new_err("could not reserve adapter capacity entries")
    })?;
    for (name, key) in [
        ("report", "report_bytes"),
        (field_kind, "field_view_bytes"),
        ("sample_records", "sample_bytes"),
    ] {
        values.push((name, capacity(data, key)?));
    }
    if rows {
        values.push(("extra_key_samples", capacity(data, "extra_sample_bytes")?));
        let conversion = capacity(data, "conversion_bytes")?;
        if conversion != 0 {
            values.push(("conversion_values", conversion));
        }
    }
    values.push(("schema_compatibility", capacity(data, "schema_bytes")?));
    let partitions = capacity(data, "partition_bytes")?;
    if partitions != 0 {
        values.push(("worker_partitions", partitions));
        values.push(("worker_handles", capacity(data, "scheduler_bytes")?));
    }
    for (name, key) in [
        ("dataset_rules", "dataset_bytes"),
        ("predicates", "predicate_bytes"),
        ("failure_summary", "summary_bytes"),
        ("exact_arithmetic", "exact_arithmetic_bytes"),
        ("text_scratch", "text_scratch_bytes"),
        ("json_string_scratch", "json_string_scratch_bytes"),
        ("json_duplicate_keys", "json_duplicate_key_bytes"),
        ("json_parser_state", "json_parser_state_bytes"),
        ("dictionary_cache", "dictionary_cache_bytes"),
        ("report_fill", "report_fill_bytes"),
    ] {
        let value = capacity(data, key)?;
        if value != 0 {
            values.push((name, value));
        }
    }
    let path = capacity(data, "nested_path_bytes")?;
    let spans = capacity(data, "json_member_span_bytes")?;
    if path != 0 || spans != 0 {
        values.push(("nested_path", path));
    }
    if spans != 0 {
        values.push(("json_member_spans", spans));
    }
    PyTuple::new(data.py(), values)
}

#[pyfunction]
pub fn validation_data<'py>(raw: &Bound<'py, PyDict>, mode: &str) -> PyResult<Bound<'py, PyDict>> {
    let py = raw.py();
    let report = PyDict::new(py);
    for name in [
        "rows_examined",
        "error_count",
        "managed_bytes",
        "effective_workers",
    ] {
        report.set_item(name, required(raw, name)?)?;
    }
    let errors = PyList::empty(py);
    let none = py.None().into_bound(py);
    for item in required(raw, "errors")?.cast::<PyList>()?.iter() {
        let item = item.cast::<PyTuple>()?;
        let issue = PyDict::new(py);
        for (index, name) in ["row", "field_index", "field", "code"]
            .into_iter()
            .enumerate()
        {
            issue.set_item(name, item.get_item(index)?)?;
        }
        issue.set_item("path", item.get_item(4).unwrap_or_else(|_| none.clone()))?;
        issue.set_item(
            "path_truncated",
            item.get_item(5)
                .map_or(Ok(false), |value| value.extract())?,
        )?;
        issue.set_item(
            "component",
            item.get_item(6).unwrap_or_else(|_| none.clone()),
        )?;
        issue.set_item("rule_id", item.get_item(7).unwrap_or_else(|_| none.clone()))?;
        errors.append(issue)?;
    }
    report.set_item("errors", PyTuple::new(py, errors.iter())?)?;
    report.set_item("capacities", capacities(raw, mode)?)?;
    report.set_item(
        "requested_workers",
        raw.get_item("requested_workers")?
            .map_or(Ok(1), |value| value.extract::<usize>())?,
    )?;
    report.set_item(
        "simd_backends",
        raw.get_item("simd_backends")?
            .unwrap_or_else(|| PyTuple::empty(py).into_any()),
    )?;
    if let Some(summary) = raw.get_item("failure_summary")? {
        report.set_item(
            "failure_summary",
            PyTuple::new(py, summary.cast::<PyList>()?.iter())?,
        )?;
    } else {
        report.set_item("failure_summary", &none)?;
    }
    Ok(report)
}

#[pyfunction]
pub fn workspace_data<'py>(raw: &Bound<'py, PyDict>, mode: &str) -> PyResult<Bound<'py, PyDict>> {
    let result = PyDict::new(raw.py());
    for name in [
        "required_bytes",
        "estimate",
        "effective_workers_upper_bound",
    ] {
        result.set_item(name, required(raw, name)?)?;
    }
    result.set_item("capacities", capacities(raw, mode)?)?;
    Ok(result)
}

#[pyfunction]
pub fn schema_data<'py>(raw: &Bound<'py, PyDict>) -> PyResult<Bound<'py, PyDict>> {
    let py = raw.py();
    let report = PyDict::new(py);
    report.set_item("issue_count", required(raw, "issue_count")?)?;
    report.set_item("managed_bytes", required(raw, "managed_bytes")?)?;
    let issues = required(raw, "issues")?;
    report.set_item("issues", PyTuple::new(py, issues.cast::<PyList>()?.iter())?)?;
    let mut values = vec![
        ("schema_report", capacity(raw, "report_bytes")?),
        ("schema_issue_samples", capacity(raw, "sample_bytes")?),
    ];
    let lookup = capacity(raw, "schema_name_lookup_bytes")?;
    if lookup != 0 {
        values.push(("schema_name_lookup", lookup));
    }
    report.set_item("capacities", PyTuple::new(py, values)?)?;
    Ok(report)
}

#[pyfunction]
pub fn failure_data<'py>(cause: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyDict>> {
    let py = cause.py();
    let result = PyDict::new(py);
    let code = if cause.is_instance_of::<NativeLimitExceededError>() {
        result.set_item(
            "detail",
            (cause.getattr("limit_name")?, cause.getattr("limit")?),
        )?;
        "limit"
    } else if cause.is_instance_of::<NativeMemoryBudgetError>() {
        let required = cause.getattr("required_bytes").ok();
        let budget = cause
            .getattr("budget_bytes")
            .and_then(|value| value.extract::<usize>())
            .unwrap_or(0);
        result.set_item("detail", (required, budget))?;
        "memory_budget"
    } else if cause.is_instance_of::<NativeSchemaMismatchError>() {
        if let Ok(report) = cause.getattr("report") {
            result.set_item("detail", schema_data(report.cast::<PyDict>()?)?)?;
            "schema_mismatch"
        } else {
            result.set_item("detail", cause.str()?)?;
            "unsupported_input"
        }
    } else if cause.is_instance_of::<NativeJsonDocumentError>() {
        result.set_item(
            "detail",
            (cause.getattr("code")?, cause.getattr("byte_offset")?),
        )?;
        "json_document"
    } else {
        let code = if cause.is_instance_of::<NativeUnsupportedInputError>() {
            "unsupported_input"
        } else if cause.is_instance_of::<NativeInvalidOptionError>() {
            "invalid_option"
        } else if cause.is_instance_of::<NativeCountOverflowError>() {
            "count_overflow"
        } else if cause.is_instance_of::<NativeSchemaError>() {
            "invalid_schema"
        } else {
            "producer"
        };
        if code == "producer" && !cause.is_instance_of::<NativeProducerError>() {
            result.set_item("detail", "producer or export callback failed")?;
        } else {
            result.set_item("detail", cause.str()?)?;
        }
        code
    };
    result.set_item("failure", code)?;
    result.set_item("cause", cause)?;
    Ok(result)
}
