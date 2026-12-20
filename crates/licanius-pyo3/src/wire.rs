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

#[derive(Clone, Copy, PartialEq, Eq)]
pub struct ValidationLayout {
    pub field_capacity: &'static str,
    pub row_capacities: bool,
}

#[derive(Clone, Copy, Default, PartialEq, Eq)]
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
        let entries = [
            ("report", self.report, true),
            (layout.field_capacity, self.fields, true),
            ("sample_records", self.samples, true),
            (
                "extra_key_samples",
                self.extra_samples,
                layout.row_capacities,
            ),
            (
                "conversion_values",
                self.conversion,
                layout.row_capacities && self.conversion != 0,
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

/// One immutable tuple per compiled plan. The key includes every measured
/// capacity and the layout. No input, issue or per-call report is retained.
#[derive(Default)]
pub struct CapacityCache {
    first: std::sync::OnceLock<(ValidationLayout, ReportCapacities, Py<PyTuple>)>,
}

impl CapacityCache {
    fn pack<'py>(
        &self,
        py: Python<'py>,
        layout: ValidationLayout,
        capacities: &ReportCapacities,
    ) -> PyResult<Bound<'py, PyTuple>> {
        if let Some((saved_layout, saved, packed)) = self.first.get() {
            if *saved_layout == layout && saved == capacities {
                return Ok(packed.bind(py).clone());
            }
            return capacities.pack(py, layout);
        }
        // Construct Python objects outside initialization. A competing
        // first call may win, in which case we still return our own tuple.
        let packed = capacities.pack(py, layout)?;
        let _ = self
            .first
            .set((layout, *capacities, packed.clone().unbind()));
        Ok(packed)
    }
}

/// Private result tag at slot zero of a protocol 2 data tuple.
pub const DATA_TAG: &str = "data";

/// Number of slots in a protocol 2 data tuple, including the tag.
pub const DATA_WIDTH: usize = 9;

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
        cache: Option<&CapacityCache>,
    ) -> PyResult<Py<PyTuple>> {
        self.pack_tuple(issues.as_sequence().to_tuple()?, backends, summary, cache)
    }

    /// Pack a prefix whose final length was known before building its items.
    pub fn pack_tuple<'py>(
        &self,
        issues: Bound<'py, PyTuple>,
        backends: &[&str],
        summary: Option<Bound<'py, PyList>>,
        cache: Option<&CapacityCache>,
    ) -> PyResult<Py<PyTuple>> {
        let py = issues.py();
        let capacities = match cache {
            Some(cache) => cache.pack(py, self.layout, &self.capacities)?,
            None => self.capacities.pack(py, self.layout)?,
        };
        // Protocol 2 data layout: the exact tag, then the fields in payloads.toml
        // order. The requested worker ceiling comes from the request.
        let report = (
            pyo3::intern!(py, DATA_TAG),
            self.rows,
            self.count,
            issues,
            self.managed,
            capacities,
            self.effective,
            PyTuple::new(py, backends.iter().copied())?,
            summary
                .map(|items| items.as_sequence().to_tuple())
                .transpose()?,
        );
        Ok(report.into_pyobject(py)?.unbind())
    }
}

pub fn workspace_data<'py>(
    raw: &Bound<'py, PyDict>,
    layout: ValidationLayout,
) -> PyResult<Bound<'py, PyDict>> {
    let result = PyDict::new(raw.py());
    for name in [
        "required_bytes",
        "estimate",
        "effective_workers_upper_bound",
    ] {
        result.set_item(name, required(raw, name)?)?;
    }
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
    if let Some(summary) = raw.get_item("failure_summary")? {
        report.set_item("failure_summary", summary)?;
    }
    let mut values = vec![
        ("schema_report", capacity(raw, "report_bytes")?),
        ("schema_issue_samples", capacity(raw, "sample_bytes")?),
    ];
    let lookup = capacity(raw, "schema_name_lookup_bytes")?;
    if lookup != 0 {
        values.push(("schema_name_lookup", lookup));
    }
    let concurrent = capacity(raw, "concurrent_workspace_bytes")?;
    if concurrent != 0 {
        values.push(("concurrent_workspace", concurrent));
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
    workers: u64,
) -> PyResult<Option<&'static str>> {
    check_wire(data, cap, workers, &mut false)
}

/// Classify repeated flat findings during the Arrow wire check. An invalid
/// payload never supplies a hint, even if only the final header check fails.
#[pyfunction]
pub fn check_arrow_wire(
    data: &Bound<'_, PyTuple>,
    cap: u64,
    workers: u64,
) -> PyResult<(Option<&'static str>, bool)> {
    let mut repeated = true;
    let reason = check_wire(data, cap, workers, &mut repeated)?;
    Ok((reason, reason.is_none() && repeated))
}

fn check_wire(
    data: &Bound<'_, PyTuple>,
    cap: u64,
    workers: u64,
    repeated: &mut bool,
) -> PyResult<Option<&'static str>> {
    if data.len() != DATA_WIDTH {
        return Ok(Some("fields"));
    }
    let tag = data.get_borrowed_item(0)?;
    if !tag
        .cast_exact::<pyo3::types::PyString>()
        .is_ok_and(|text| matches!(text.to_str(), Ok(DATA_TAG)))
    {
        return Ok(Some("tag"));
    }
    let (Some(rows), Some(count)) = (
        unsigned::<u64>(&*data.get_borrowed_item(1)?),
        unsigned::<u64>(&*data.get_borrowed_item(2)?),
    ) else {
        return Ok(Some("counts"));
    };
    let items = data.get_borrowed_item(3)?;
    let Ok(items) = items.cast_exact::<PyTuple>() else {
        return Ok(Some("diagnostic prefix"));
    };
    if items.len() as u64 != cap.min(count) {
        return Ok(Some("diagnostic prefix"));
    }
    if let Some(reason) = check_prefix(&items, rows, repeated)? {
        return Ok(Some(reason));
    }
    let capacities = data.get_borrowed_item(5)?;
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
    let (Some(managed), Some(effective)) = (
        unsigned::<isize>(&*data.get_borrowed_item(4)?),
        unsigned::<u8>(&*data.get_borrowed_item(6)?),
    ) else {
        return Ok(Some("runtime metadata"));
    };
    if managed < 0 || u64::from(effective) > workers.min(64) {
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

fn check_prefix(
    issues: &Bound<'_, PyTuple>,
    rows: u64,
    repeated: &mut bool,
) -> PyResult<Option<&'static str>> {
    *repeated &= issues.len() > 1;
    let mut first_index = None;
    let mut previous = 0;
    let mut last_name: Option<Bound<'_, PyAny>> = None;
    let mut last_code: Option<Bound<'_, PyAny>> = None;
    for item in issues.iter_borrowed() {
        let Ok(item) = item.cast_exact::<PyTuple>() else {
            return Ok(Some("issue fields"));
        };
        let width = item.len();
        if !matches!(width, 4 | 6 | 7 | 8 | 9) {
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
        let index = unsigned::<u32>(&field);
        if !field.is_none() && index.is_none() {
            return Ok(Some("issue coordinates"));
        }
        // Longer items carry additional coordinates. A change of either
        // checked string object below also rules out a shared template.
        if *repeated {
            *repeated = width == 4
                && !name.is_none()
                && index.is_some_and(|i| *first_index.get_or_insert(i) == i);
        }
        if !name.is_none() && last_name.as_ref().is_none_or(|cached| !cached.is(&*name)) {
            *repeated &= last_name.is_none();
            if !bounded_text(&name, 256) {
                return Ok(Some("issue coordinates"));
            }
            last_name = Some(name.to_owned());
        }
        let code = item.get_borrowed_item(3)?;
        if last_code.as_ref().is_none_or(|cached| !cached.is(&*code)) {
            *repeated &= last_code.is_none();
            if !identifier(&code, false) {
                return Ok(Some("issue coordinates"));
            }
            last_code = Some(code.to_owned());
        }
        if width == 4 {
            continue;
        }
        let path = item.get_borrowed_item(4)?;
        let truncated = item.get_borrowed_item(5)?;
        let Ok(truncated) = truncated.cast_exact::<pyo3::types::PyBool>() else {
            return Ok(Some("issue coordinates"));
        };
        if !path.is_none()
            && !path
                .cast_exact::<PyTuple>()
                .is_ok_and(|path| crate::diagnostic_path::path_fits(&path, truncated.is_true()))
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
        if width == 9 {
            let location = item.get_borrowed_item(8)?;
            let Ok(code) = code.cast_exact::<pyo3::types::PyString>() else {
                return Ok(Some("issue coordinates"));
            };
            let Ok(code) = code.to_str() else {
                return Ok(Some("issue coordinates"));
            };
            let Ok(location) = location.cast_exact::<PyTuple>() else {
                return Ok(Some("issue coordinates"));
            };
            let root = if location.is_empty() {
                None
            } else {
                let first = location.get_borrowed_item(0)?;
                let Some(position) = unsigned::<isize>(&first)
                    .filter(|&part| part < 0)
                    .and_then(|part| u32::try_from(-1 - part).ok())
                else {
                    return Ok(Some("issue coordinates"));
                };
                Some(position)
            };
            let rule = item.get_borrowed_item(7)?;
            let component = item.get_borrowed_item(6)?;
            let predicate = matches!(code, "predicate_failed" | "predicate_null");
            let extra = code == "extra_field";
            let last = if location.is_empty() {
                None
            } else {
                unsigned::<isize>(&*location.get_borrowed_item(location.len() - 1)?)
            };
            if !truncated.is_true()
                || path.is_none()
                || (predicate && (!identifier(&rule, true) || !component.is_none()))
                || (predicate && last.is_none_or(|part| part < 0))
                || (extra
                    && (!rule.is_exact_instance_of::<pyo3::types::PyBool>()
                        || !component.is_none()))
                || (!predicate && !extra && !rule.is_none())
                || root != index
                || location.len() > licanius_engine::nested::MAX_SCHEMA_DEPTH
                || !location
                    .iter_borrowed()
                    .all(|part| unsigned::<isize>(&part).is_some())
                || (code == "missing_field" && last.is_none_or(|part| part >= 0))
            {
                return Ok(Some("issue coordinates"));
            }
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
