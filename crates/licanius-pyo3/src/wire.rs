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

#[derive(Clone, Copy)]
pub enum ValidationLayout {
    Records,
    Json,
    Arrow,
}

#[derive(Default)]
pub struct ReportCapacities {
    pub report: usize,
    pub fields: usize,
    pub samples: usize,
    pub extra_samples: usize,
    pub conversion: usize,
    pub schema: usize,
    pub partitions: usize,
    pub scheduler: usize,
    pub dataset: usize,
    pub predicates: usize,
    pub summary: usize,
    pub exact_arithmetic: usize,
    pub text: usize,
    pub json_strings: usize,
    pub json_keys: usize,
    pub json_parser: usize,
    pub dictionary_cache: usize,
    pub report_fill: usize,
    pub nested_path: usize,
    pub json_members: usize,
}

impl ReportCapacities {
    fn from_estimate(data: &Bound<'_, PyDict>) -> PyResult<Self> {
        Ok(Self {
            report: capacity(data, "report_bytes")?,
            fields: capacity(data, "field_view_bytes")?,
            samples: capacity(data, "sample_bytes")?,
            extra_samples: capacity(data, "extra_sample_bytes")?,
            conversion: capacity(data, "conversion_bytes")?,
            schema: capacity(data, "schema_bytes")?,
            partitions: capacity(data, "partition_bytes")?,
            scheduler: capacity(data, "scheduler_bytes")?,
            dataset: capacity(data, "dataset_bytes")?,
            predicates: capacity(data, "predicate_bytes")?,
            summary: capacity(data, "summary_bytes")?,
            exact_arithmetic: capacity(data, "exact_arithmetic_bytes")?,
            text: capacity(data, "text_scratch_bytes")?,
            json_strings: capacity(data, "json_string_scratch_bytes")?,
            json_keys: capacity(data, "json_duplicate_key_bytes")?,
            json_parser: capacity(data, "json_parser_state_bytes")?,
            dictionary_cache: capacity(data, "dictionary_cache_bytes")?,
            report_fill: capacity(data, "report_fill_bytes")?,
            nested_path: capacity(data, "nested_path_bytes")?,
            json_members: capacity(data, "json_member_span_bytes")?,
        })
    }

    pub fn pack<'py>(
        &self,
        py: Python<'py>,
        layout: ValidationLayout,
    ) -> PyResult<Bound<'py, PyTuple>> {
        let rows = !matches!(layout, ValidationLayout::Arrow);
        let fields = match layout {
            ValidationLayout::Records => "row_field_slots",
            ValidationLayout::Json => "json_field_state",
            ValidationLayout::Arrow => "primitive_field_views",
        };
        let entries = [
            ("report", self.report, true),
            (fields, self.fields, true),
            ("sample_records", self.samples, true),
            ("extra_key_samples", self.extra_samples, rows),
            (
                "conversion_values",
                self.conversion,
                rows && self.conversion != 0,
            ),
            ("schema_compatibility", self.schema, true),
            ("worker_partitions", self.partitions, self.partitions != 0),
            ("worker_handles", self.scheduler, self.partitions != 0),
            ("dataset_rules", self.dataset, self.dataset != 0),
            ("predicates", self.predicates, self.predicates != 0),
            ("failure_summary", self.summary, self.summary != 0),
            (
                "exact_arithmetic",
                self.exact_arithmetic,
                self.exact_arithmetic != 0,
            ),
            ("text_scratch", self.text, self.text != 0),
            (
                "json_string_scratch",
                self.json_strings,
                self.json_strings != 0,
            ),
            ("json_duplicate_keys", self.json_keys, self.json_keys != 0),
            ("json_parser_state", self.json_parser, self.json_parser != 0),
            (
                "dictionary_cache",
                self.dictionary_cache,
                self.dictionary_cache != 0,
            ),
            ("report_fill", self.report_fill, self.report_fill != 0),
            (
                "nested_path",
                self.nested_path,
                self.nested_path != 0 || self.json_members != 0,
            ),
            (
                "json_member_spans",
                self.json_members,
                self.json_members != 0,
            ),
        ];
        // A fixed stack buffer supplies PyTuple::new's exact iterator length.
        let mut retained = [("", 0); 20];
        let mut length = 0;
        for (name, bytes, include) in entries {
            if include {
                retained[length] = (name, bytes);
                length += 1;
            }
        }
        PyTuple::new(py, retained[..length].iter().copied())
    }
}

pub struct ValidationWire {
    pub rows: u64,
    pub count: u64,
    pub managed: usize,
    pub requested: usize,
    pub effective: usize,
    pub capacities: ReportCapacities,
    pub layout: ValidationLayout,
}

impl ValidationWire {
    pub fn pack<'py>(
        &self,
        issues: Bound<'py, PyList>,
        backends: &[&str],
        summary: Option<Bound<'py, PyList>>,
    ) -> PyResult<Py<PyTuple>> {
        let py = issues.py();
        let report = (
            self.rows,
            self.count,
            PyTuple::new(py, issues.iter())?,
            self.managed,
            self.capacities.pack(py, self.layout)?,
            self.requested,
            self.effective,
            PyTuple::new(py, backends.iter().copied())?,
            summary
                .map(|items| PyTuple::new(py, items.iter()))
                .transpose()?,
        );
        Ok(report.into_pyobject(py)?.unbind())
    }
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
    let layout = match mode {
        "arrow" => ValidationLayout::Arrow,
        "json" => ValidationLayout::Json,
        _ => ValidationLayout::Records,
    };
    result.set_item(
        "capacities",
        ReportCapacities::from_estimate(raw)?.pack(raw.py(), layout)?,
    )?;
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

/// Validate the complete-report header and retained findings without constructing
/// any public Python objects. Summary totals are checked by the interface.
#[pyfunction]
pub fn check_validation_wire(
    data: &Bound<'_, PyTuple>,
    cap: u64,
) -> PyResult<Option<&'static str>> {
    if data.len() != 9 {
        return Ok(Some("fields"));
    }
    let (Some(rows), Some(count)) = (
        unsigned::<u64>(&*data.get_borrowed_item(0)?),
        unsigned::<u64>(&*data.get_borrowed_item(1)?),
    ) else {
        return Ok(Some("counts"));
    };
    let items = data.get_borrowed_item(2)?;
    let Ok(items) = items.cast_exact::<PyTuple>() else {
        return Ok(Some("diagnostic prefix"));
    };
    if items.len() as u64 != cap.min(count) {
        return Ok(Some("diagnostic prefix"));
    }
    if let Some(reason) = check_issue_prefix(&items, rows)? {
        return Ok(Some(reason));
    }
    let capacities = data.get_borrowed_item(4)?;
    let Ok(capacities) = capacities.cast_exact::<PyTuple>() else {
        return Ok(Some("capacities"));
    };
    if capacities.len() > 64 {
        return Ok(Some("capacities"));
    }
    for item in capacities.iter_borrowed() {
        let Ok(entry) = item.cast_exact::<PyTuple>() else {
            return Ok(Some("capacities"));
        };
        if entry.len() != 2
            || !identifier(&*entry.get_borrowed_item(0)?, false)
            || unsigned::<isize>(&*entry.get_borrowed_item(1)?).is_none_or(|bytes| bytes < 0)
        {
            return Ok(Some("capacities"));
        }
    }
    let (Some(managed), Some(requested), Some(effective)) = (
        unsigned::<isize>(&*data.get_borrowed_item(3)?),
        unsigned::<u8>(&*data.get_borrowed_item(5)?),
        unsigned::<u8>(&*data.get_borrowed_item(6)?),
    ) else {
        return Ok(Some("runtime metadata"));
    };
    if managed < 0 || !(1..=64).contains(&requested) || effective > requested {
        return Ok(Some("runtime metadata"));
    }
    let backends = data.get_borrowed_item(7)?;
    let Ok(backends) = backends.cast_exact::<PyTuple>() else {
        return Ok(Some("runtime metadata"));
    };
    if backends.len() > 3
        || !backends.iter_borrowed().all(|name| {
            name.cast_exact::<pyo3::types::PyString>()
                .is_ok_and(|text| matches!(text.to_str(), Ok("portable" | "neon" | "avx2")))
        })
    {
        return Ok(Some("runtime metadata"));
    }
    Ok(None)
}

/// Check a diagnostic payload as plain Python values. The interface keeps
/// ownership of its public issue types and constructs them after this check.
#[pyfunction]
pub fn check_issue_prefix(
    issues: &Bound<'_, PyTuple>,
    rows: u64,
) -> PyResult<Option<&'static str>> {
    let mut previous = 0;
    let mut last_name: Option<Bound<'_, PyAny>> = None;
    let mut last_code: Option<Bound<'_, PyAny>> = None;
    for item in issues.iter_borrowed() {
        let Ok(item) = item.cast_exact::<PyTuple>() else {
            return Ok(Some("issue fields"));
        };
        let width = item.len();
        if !matches!(width, 4 | 6 | 7 | 8) {
            return Ok(Some("issue fields"));
        }
        let row = item.get_borrowed_item(0)?;
        let Some(row) = unsigned::<u64>(&row) else {
            return Ok(Some("issue row"));
        };
        if row < previous || row >= rows {
            return Ok(Some("issue row"));
        }
        previous = row;
        let field = item.get_borrowed_item(1)?;
        let name = item.get_borrowed_item(2)?;
        if !field.is_none() && unsigned::<u32>(&field).is_none() {
            return Ok(Some("issue coordinates"));
        }
        if !name.is_none() && last_name.as_ref().is_none_or(|cached| !cached.is(&*name)) {
            if !bounded_text(&name, 256) {
                return Ok(Some("issue coordinates"));
            }
            last_name = Some(name.to_owned());
        }
        let code = item.get_borrowed_item(3)?;
        if last_code.as_ref().is_none_or(|cached| !cached.is(&*code)) {
            if !identifier(&code, false) {
                return Ok(Some("issue coordinates"));
            }
            last_code = Some(code.to_owned());
        }
        if width == 4 {
            continue;
        }
        let path = item.get_borrowed_item(4)?;
        if !path.is_none() {
            let Ok(path) = path.cast_exact::<PyTuple>() else {
                return Ok(Some("issue coordinates"));
            };
            if path.len() > 16
                || !path.iter_borrowed().all(|segment| {
                    unsigned::<usize>(&segment).is_some_and(|value| value <= isize::MAX as usize)
                        || bounded_text(&segment, 256)
                })
            {
                return Ok(Some("issue coordinates"));
            }
        }
        if !item
            .get_borrowed_item(5)?
            .is_exact_instance_of::<pyo3::types::PyBool>()
        {
            return Ok(Some("issue coordinates"));
        }
        if width >= 7 {
            let component = item.get_borrowed_item(6)?;
            if !component.is_none() && (width == 8 || !identifier(&component, false)) {
                return Ok(Some("issue coordinates"));
            }
        }
        if width == 8 && !identifier(&*item.get_borrowed_item(7)?, true) {
            return Ok(Some("issue coordinates"));
        }
    }
    Ok(None)
}

fn bounded_text(value: &Bound<'_, PyAny>, limit: usize) -> bool {
    value
        .cast_exact::<pyo3::types::PyString>()
        .is_ok_and(|text| {
            text.len().is_ok_and(|len| len <= limit)
                && text.to_str().is_ok_and(|text| text.len() <= limit)
        })
}

fn identifier(value: &Bound<'_, PyAny>, rule: bool) -> bool {
    let Ok(text) = value.cast_exact::<pyo3::types::PyString>() else {
        return false;
    };
    if !text.len().is_ok_and(|len| len <= 64) {
        return false;
    }
    let Ok(text) = text.to_str() else {
        return false;
    };
    let bytes = text.as_bytes();
    !bytes.is_empty()
        && (!rule || !bytes[0].is_ascii_digit())
        && bytes
            .iter()
            .all(|byte| byte.is_ascii_alphanumeric() || *byte == b'_')
}

fn unsigned<'py, T: FromPyObject<'py, 'py>>(value: &'py Bound<'py, PyAny>) -> Option<T> {
    value
        .cast_exact::<pyo3::types::PyInt>()
        .ok()?
        .extract()
        .ok()
}
