//! Serial traversal of exact Python dictionaries and one-pass producers.
use crate::columns::{ColumnRows, FlatOutput};
use crate::errors::internal_error;
use crate::row_engine as licanius_core;
use licanius_core::{CompiledSchema, ErrorCode, checked_count_add, prefix_has_room};
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::critical_section::with_critical_section;
use pyo3::types::{PyAny, PyBytes, PyDict, PyList, PyString, PyTuple};
use std::collections::HashMap;

use crate::errors::{
    InputLimit, NativeCountOverflowError, NativeUnsupportedInputError, invalid_option,
    map_core_error, memory_budget_error,
};
use crate::protocol::row_iterator;

mod column_scan;
mod exact;
pub(crate) mod nested;
mod output;
pub(crate) mod scalar;
mod workspace;

use exact::{ExactRow, check_or_convert};
use licanius_core::text_conversion::HostConverted;
use licanius_pyo3::output::{RepeatedRows, repeat_flat_record};
use licanius_pyo3::text::SHORT_TEXT_POINTS;
use output::{NormalizedRows, changed_dictionary};
pub(super) use scalar::RowRule;
use workspace::{RowIssue, RowWorkspace, render_row_report};
pub(super) use workspace::{RowWorkspaceLayout, RowWorkspaceMode};

fn lookup_key(
    key: &Bound<'_, PyString>,
    max_chars: usize,
    lookup: impl FnOnce(&str) -> Option<usize>,
) -> PyResult<Option<usize>> {
    #[cfg(test)]
    crate::row_engine::count_python_key();
    // The caller established the exact str type, so len cannot dispatch to user code.
    if key.as_any().len()? > max_chars {
        return Ok(None);
    }
    match key.to_str() {
        Ok(name) => Ok(lookup(name)),
        Err(error) if error.is_instance_of::<pyo3::exceptions::PyUnicodeEncodeError>(key.py()) => {
            Ok(None)
        }
        Err(error) => Err(error),
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum OrderedScan {
    Disabled,
    Fixed,
    Text,
}

impl OrderedScan {
    fn prepare(rules: &[RowRule]) -> Self {
        let mut scan = Self::Fixed;
        for rule in rules {
            match rule {
                // A non-null general field would force a replay of every
                // preceding check, including potentially expensive patterns.
                RowRule::General => return Self::Disabled,
                RowRule::Variable => scan = Self::Text,
                _ => {}
            }
        }
        scan
    }
}

#[derive(Clone, Copy)]
pub(super) struct RowValidationConfig<'a> {
    pub(super) schema: &'a CompiledSchema,
    pub(super) field_keys: &'a [Py<PyString>],
    pub(super) field_key_index: &'a Option<HashMap<usize, usize>>,
    pub(super) max_field_name_chars: usize,
    pub(super) row_rules: &'a [RowRule],
    ordered_scan: OrderedScan,
    exact_rows: &'a [Option<ExactRow>],
    pub(super) max_errors: usize,
    pub(super) memory_budget: usize,
    pub(super) summarize: bool,
    pub(super) prebound_columns: bool,
}

/// Prepared Python-row lookup and scalar rules for one compiled schema.
/// Python field objects remain owned by the schema boundary and are borrowed
/// only while a row call is active.
pub(super) struct PreparedSchema {
    field_key_index: Option<HashMap<usize, usize>>,
    max_field_name_chars: usize,
    row_rules: Vec<RowRule>,
    ordered_scan: OrderedScan,
    exact_rows: Vec<Option<ExactRow>>,
}

impl PreparedSchema {
    pub(super) fn new(
        py: Python<'_>,
        schema: &CompiledSchema,
        field_keys: &[Py<PyString>],
        interval_types: Option<&Bound<'_, PyTuple>>,
    ) -> PyResult<Self> {
        let mut row_rules = Vec::new();
        row_rules
            .try_reserve_exact(schema.fields().len())
            .map_err(|_| {
                pyo3::exceptions::PyMemoryError::new_err("could not reserve compiled row rules")
            })?;
        row_rules.extend(
            crate::row_engine::prepared_rules(schema)
                .enumerate()
                .map(|(index, rule)| RowRule::prepare(rule, schema.scalar_rules(index).is_some())),
        );

        // This map contains addresses of owned schema keys only, never caller
        // keys. Equality with a live schema object proves exact string identity.
        let field_key_index = if field_keys.len() > 8 {
            let mut index = HashMap::new();
            index.try_reserve(field_keys.len()).map_err(|_| {
                pyo3::exceptions::PyMemoryError::new_err(
                    "could not reserve compiled key identity lookup",
                )
            })?;
            for (position, key) in field_keys.iter().enumerate() {
                index.insert(key.as_ptr() as usize, position);
            }
            Some(index)
        } else {
            None
        };
        let max_field_name_chars = schema
            .fields()
            .iter()
            .map(|field| field.name.chars().count())
            .chain(
                schema
                    .rejected_names()
                    .iter()
                    .map(|(name, _)| name.chars().count()),
            )
            .max()
            .unwrap_or(0);

        Ok(Self {
            field_key_index,
            max_field_name_chars,
            ordered_scan: OrderedScan::prepare(&row_rules),
            row_rules,
            exact_rows: ExactRow::prepare(py, schema, interval_types)?,
        })
    }

    pub(super) fn require_supported_rows(&self) -> PyResult<()> {
        ExactRow::require_supported(&self.exact_rows)
    }

    pub(super) fn validation_config<'a>(
        &'a self,
        schema: &'a CompiledSchema,
        field_keys: &'a [Py<PyString>],
        max_errors: usize,
        memory_budget: usize,
        summarize: bool,
    ) -> RowValidationConfig<'a> {
        RowValidationConfig {
            schema,
            field_keys,
            field_key_index: &self.field_key_index,
            max_field_name_chars: self.max_field_name_chars,
            row_rules: &self.row_rules,
            ordered_scan: self.ordered_scan,
            exact_rows: &self.exact_rows,
            max_errors,
            memory_budget,
            summarize,
            prebound_columns: false,
        }
    }
}

struct RowScanResult<'py> {
    valid: bool,
    changed_row: Option<Bound<'py, PyDict>>,
}

fn lookup_compiled_field(schema: &CompiledSchema, name: &str) -> Option<usize> {
    if schema.fields().len() <= 8 {
        schema.fields().iter().position(|field| field.name == name)
    } else {
        schema.field_index(name)
    }
}

fn emit_fields<const SUMMARY: bool, const POINTS: usize>(
    py: Python<'_>,
    config: &RowValidationConfig<'_>,
    row_number: u64,
    workspace: &mut RowWorkspace<POINTS>,
) -> PyResult<()> {
    if SUMMARY {
        let summary = workspace
            .summary
            .as_mut()
            .ok_or_else(|| internal_error("row summary was not reserved"))?;
        for (index, finding) in workspace.codes.iter().enumerate() {
            if let Some(finding) = finding.get() {
                summary
                    .add(Some(index), finding.code, 1)
                    .map_err(|error| map_core_error(py, error, config.memory_budget))?;
            }
        }
    }
    if prefix_has_room(workspace.samples.len(), config.max_errors) {
        for (index, finding) in workspace.codes.iter().enumerate() {
            if !prefix_has_room(workspace.samples.len(), config.max_errors) {
                break;
            }
            if let Some(finding) = finding.get() {
                workspace.samples.push(RowIssue {
                    row: row_number,
                    field_index: Some(index as u32),
                    extra_name: None,
                    finding,
                });
            }
        }
    }
    Ok(())
}

/// Exact keys in declaration order prove presence, uniqueness and absence
/// of extras. A probe stops at the first failure and lets the caller replay
/// that row for diagnostics. Only a complete scan can commit staged findings.
#[inline]
fn ordered_fields<const COERCE: bool, const PROBE: bool, const POINTS: usize>(
    config: &RowValidationConfig<'_>,
    row: &Bound<'_, PyAny>,
    workspace: &mut RowWorkspace<POINTS>,
    text: bool,
) -> PyResult<Option<u64>> {
    let Ok(dictionary) = row.cast_exact::<PyDict>() else {
        return Ok(None);
    };
    with_critical_section(dictionary, || {
        if dictionary.len() != config.field_keys.len() {
            return Ok(None);
        }
        let mut errors = 0;
        let mut position = 0;
        for (index, expected) in config.field_keys.iter().enumerate() {
            let mut key = std::ptr::null_mut();
            let mut value = std::ptr::null_mut();
            // SAFETY: Python is attached and the exact dict is live and
            // locked. Keep the borrowed entries inside this critical section.
            if unsafe { ffi::PyDict_Next(dictionary.as_ptr(), &mut position, &mut key, &mut value) }
                == 0
            {
                return Ok(None);
            }
            // SAFETY: PyDict_Next succeeded and the dictionary is still locked.
            let borrowed = unsafe { pyo3::Borrowed::from_ptr(row.py(), value) };
            let rule = config.row_rules[index];
            let code = if !COERCE
                && key == expected.as_ptr()
                && let Some(range) = scalar::NumericRange::from_rule(rule)
                && !borrowed.is_none()
            {
                // Exact numeric checks need neither allocation nor callbacks.
                range.check(&borrowed)
            } else {
                // Retain the value before any other extraction or comparison.
                let value = borrowed.to_owned();
                if key != expected.as_ptr() {
                    if !text {
                        return Ok(None);
                    }
                    // SAFETY: Only an incref intervened since PyDict_Next.
                    // Exact strings cannot dispatch user-defined equality.
                    let key = unsafe { Bound::from_borrowed_ptr(row.py(), key) };
                    if !key.is_exact_instance_of::<PyString>() || !key.eq(expected.bind(row.py()))?
                    {
                        return Ok(None);
                    }
                }
                if value.is_none() {
                    (!config.schema.fields()[index].nullable).then_some(ErrorCode::NullNotAllowed)
                } else if text && matches!(rule, RowRule::Variable) {
                    let field = config
                        .schema
                        .field(index)
                        .ok_or_else(|| internal_error("invalid compiled row field index"))?;
                    workspace.text.validate(&value, field)?
                } else if let Some(code) = rule.check_prepared::<COERCE>(&value) {
                    code
                } else {
                    return Ok(None);
                }
            };
            if PROBE {
                if code.is_some() {
                    return Ok(None);
                }
            } else {
                errors += u64::from(code.is_some());
                workspace.codes[index] = workspace::FieldFinding::new(code.map(Into::into));
            }
        }
        Ok(Some(errors))
    })
}

// Let the scan discard unused conversion state when it only needs findings.
#[inline(always)]
fn check_cell<const COERCE: bool, const POINTS: usize>(
    config: &RowValidationConfig<'_>,
    index: usize,
    value: &Bound<'_, PyAny>,
    text: &mut licanius_pyo3::text::UnicodeScratch<POINTS>,
    text_size: Option<&mut Option<u64>>,
) -> PyResult<(Option<licanius_core::exact::Finding>, Option<HostConverted>)> {
    let rule = config.row_rules[index];
    let (finding, replacement) = if value.is_none() {
        (
            (!config.schema.fields()[index].nullable).then_some(ErrorCode::NullNotAllowed.into()),
            None,
        )
    } else if let Some(Some(exact)) = config.exact_rows.get(index) {
        let rules = config
            .schema
            .exact_rules(index)
            .ok_or_else(|| internal_error("missing prepared exact rules"))?;
        let (finding, replacement) = check_or_convert::<COERCE>(exact, value, rules)?;
        (finding, replacement.map(HostConverted::Rich))
    } else if let Some(code) = rule.check_prepared::<COERCE>(value) {
        (code.map(Into::into), None)
    } else {
        let field = config
            .schema
            .field(index)
            .ok_or_else(|| internal_error("invalid compiled row field index"))?;
        if matches!(rule, RowRule::Variable) {
            (
                text.validate_measured(value, field, text_size)?
                    .map(Into::into),
                None,
            )
        } else {
            let (code, replacement) =
                rule.validate_fallback::<COERCE>(value, field.spec().primitive, || field);
            (code.map(Into::into), replacement.map(HostConverted::Scalar))
        }
    };
    Ok((finding, replacement))
}

fn scan_row<
    'py,
    const COERCE: bool,
    const OUTPUT: bool,
    const SUMMARY: bool,
    const POINTS: usize,
>(
    config: &RowValidationConfig<'_>,
    row: &Bound<'py, PyAny>,
    row_number: u64,
    build_output: bool,
    workspace: &mut RowWorkspace<POINTS>,
) -> PyResult<RowScanResult<'py>> {
    let py = row.py();
    let Ok(dictionary) = row.cast_exact::<PyDict>() else {
        workspace
            .record(
                config.max_errors,
                RowIssue {
                    row: row_number,
                    field_index: None,
                    extra_name: None,
                    finding: ErrorCode::InvalidRow.into(),
                },
            )
            .map_err(|error| map_core_error(py, error, config.memory_budget))?;
        if SUMMARY {
            workspace
                .summary
                .as_mut()
                .ok_or_else(|| internal_error("row summary was not reserved"))?
                .add(None, ErrorCode::InvalidRow, 1)
                .map_err(|error| map_core_error(py, error, config.memory_budget))?;
        }
        return Ok(RowScanResult {
            valid: false,
            changed_row: None,
        });
    };
    if COERCE
        && OUTPUT
        && build_output
        && config.exact_rows.is_empty()
        && let ([key], [rule]) = (config.field_keys, config.row_rules)
        && !matches!(rule, RowRule::Variable)
        && let Some(value) = with_critical_section(dictionary, || {
            if dictionary.len() != 1 {
                return None;
            }
            let (name, value) = dictionary.iter().next()?;
            (name.is(key) && value.is_exact_instance_of::<PyString>()).then_some(value)
        })
    {
        let field = config.schema.field(0).expect("one compiled row field");
        let (code, replacement) =
            rule.validate_fallback::<true>(&value, field.spec().primitive, || field);
        if code.is_none()
            && let Some(replacement) = replacement
        {
            let changed = PyDict::new(py);
            changed.set_item(
                key.bind(py),
                output::box_scalar(py, HostConverted::Scalar(replacement))?,
            )?;
            return Ok(RowScanResult {
                valid: true,
                changed_row: Some(changed),
            });
        }
    }
    workspace.clear_row(OUTPUT && build_output);
    let mut extra_count = 0u64;
    let mut missing = config.schema.fields().len();
    let mut invalid = 0usize;
    let mut schema_order = true;
    let mut all_keys_identical = true;
    let mut changed_count = 0usize;
    // Probe at row zero and periodically thereafter. Only out-of-position keys
    // need the identity map, and a low hit rate bypasses it on ordinary rows.
    // This per-call decision holds no source references and consumes constant scratch.
    const PROBE_INTERVAL: u64 = 128;
    let probe = config.field_key_index.is_some() && row_number.is_multiple_of(PROBE_INTERVAL);
    let identity_lookup = if probe || workspace.wide_key_reuse {
        config.field_key_index.as_ref()
    } else {
        None
    };
    let mut identity_hits = 0usize;
    let mut identity_attempts = 0usize;
    for (position, (key, value)) in dictionary.iter().enumerate() {
        // Identity with a compiled exact str is already proof of type and contents.
        // Nonidentical keys still use exact type and content checks; do not hash
        // arbitrary Python keys or invoke Python equality.
        let identical = config
            .field_keys
            .get(position)
            .is_some_and(|expected| key.is(expected.bind(py)));
        all_keys_identical &= identical;
        let reordered_identity = if identical {
            None
        } else if config.field_keys.len() <= 8 {
            config
                .field_keys
                .iter()
                .position(|expected| key.is(expected.bind(py)))
        } else if let Some(index) = identity_lookup {
            let found = index.get(&(key.as_ptr() as usize)).copied();
            if probe {
                identity_attempts += 1;
                identity_hits += usize::from(found.is_some());
            }
            found
        } else {
            None
        };
        let index = if identical {
            Some(position)
        } else if reordered_identity.is_some() {
            reordered_identity
        } else if let Ok(string) = key.cast_exact::<PyString>() {
            lookup_key(string, config.max_field_name_chars, |name| {
                if config
                    .schema
                    .fields()
                    .get(position)
                    .is_some_and(|field| field.name == name)
                {
                    Some(position)
                } else {
                    lookup_compiled_field(config.schema, name)
                }
            })?
        } else {
            None
        };
        if let Some(index) = index {
            // The rejected spelling takes precedence in either input order.
            if workspace.codes[index].is_forbidden() {
                continue;
            }
            schema_order &= position == index;
            let (finding, replacement) =
                check_cell::<COERCE, POINTS>(config, index, &value, &mut workspace.text, None)?;
            if OUTPUT && build_output && finding.is_none() {
                workspace.conversions[index] = replacement;
                changed_count += usize::from(replacement.is_some());
            }
            workspace.codes[index] = workspace::FieldFinding::new(finding);
            missing -= 1; // exact string keys in a dict are unique
            invalid += usize::from(finding.is_some());
        } else {
            if !config.schema.rejected_names().is_empty()
                && let Ok(string) = key.cast_exact::<PyString>()
                && let Some(index) = lookup_key(string, config.max_field_name_chars, |name| {
                    config.schema.rejected_index(name)
                })?
            {
                match workspace.codes[index].get().map(|finding| finding.code) {
                    Some(ErrorCode::MissingField) => {
                        missing -= 1;
                        invalid += 1;
                    }
                    None => invalid += 1,
                    Some(_) => {} // Replace an existing failure for the same field.
                }
                workspace.codes[index] = workspace::FieldFinding::FORBIDDEN;
                continue;
            }
            if config.prebound_columns {
                return Err(internal_error("unexpected key in a bound column row"));
            }
            let string_key = key.is_exact_instance_of::<PyString>();
            if SUMMARY {
                let code = if string_key {
                    ErrorCode::ExtraField
                } else {
                    ErrorCode::InvalidKey
                };
                workspace
                    .summary
                    .as_mut()
                    .ok_or_else(|| internal_error("row summary was not reserved"))?
                    .add(None, code, 1)
                    .map_err(|error| map_core_error(py, error, config.memory_budget))?;
            }
            workspace.extra_sample(config.max_errors, row_number, string_key.then_some(&key))?;
            extra_count = checked_count_add(extra_count, 1)
                .ok_or_else(|| NativeCountOverflowError::new_err("row issue count overflow"))?;
        }
    }

    if probe && identity_attempts != 0 {
        // Require a majority of matching identities to avoid the cost of failed
        // hash lookups for runtime-created or deserialized keys.
        workspace.wide_key_reuse = identity_hits > identity_attempts / 2;
    }

    // Emission is still in schema order, followed by unexpected keys in input order.
    let mut row_valid = extra_count == 0;
    let field_errors = (missing + invalid) as u64;
    row_valid &= field_errors == 0;
    workspace.counters.error_count =
        checked_count_add(workspace.counters.error_count, field_errors)
            .and_then(|count| checked_count_add(count, extra_count))
            .ok_or_else(|| NativeCountOverflowError::new_err("validation error count overflow"))?;
    if field_errors != 0 {
        emit_fields::<SUMMARY, POINTS>(py, config, row_number, workspace)?;
    }
    for issue in workspace.extras.drain(..) {
        if !prefix_has_room(workspace.samples.len(), config.max_errors) {
            break;
        }
        workspace.samples.push(issue);
    }

    // A row must be fully validated before any output dictionary is allocated.
    let changed_row =
        if OUTPUT && build_output && row_valid && (changed_count != 0 || !schema_order) {
            Some(changed_dictionary(
                dictionary,
                config.field_keys,
                &workspace.conversions,
                changed_count,
                all_keys_identical,
                schema_order,
            )?)
        } else {
            None
        };
    Ok(RowScanResult {
        valid: row_valid,
        changed_row,
    })
}

#[derive(Clone, Copy)]
pub(super) enum RowInput<'a, 'py> {
    Single(&'a Bound<'py, PyAny>),
    Many {
        rows: &'a Bound<'py, PyAny>,
        max_rows: Option<usize>,
    },
}

impl<'a, 'py> RowInput<'a, 'py> {
    fn source(self) -> &'a Bound<'py, PyAny> {
        match self {
            Self::Single(row) | Self::Many { rows: row, .. } => row,
        }
    }

    fn preflight(self) -> PyResult<Option<(&'a Bound<'py, PyList>, usize)>> {
        let Self::Many { rows, max_rows } = self else {
            return Ok(None);
        };
        if rows.is_instance_of::<PyDict>()
            || rows.is_instance_of::<PyString>()
            || rows.is_instance_of::<PyBytes>()
        {
            return Err(NativeUnsupportedInputError::new_err(
                "rows must be an iterable of exact dictionaries",
            ));
        }
        if let Ok(list) = rows.cast_exact::<PyList>() {
            let length = list.len();
            if let Some(limit) = max_rows
                && length > limit
            {
                return Err(InputLimit::Rows.exceeded(rows.py(), limit));
            }
            return Ok(Some((list, length)));
        }
        Ok(None)
    }

    fn open(self, exact_list: bool) -> PyResult<Option<Bound<'py, pyo3::types::PyIterator>>> {
        match self {
            Self::Single(_) => Ok(None),
            Self::Many { rows, .. } if exact_list => rows.try_iter().map(Some),
            Self::Many { rows, .. } => row_iterator(rows).map(Some),
        }
    }

    fn next(
        self,
        iterator: &mut Option<Bound<'py, pyo3::types::PyIterator>>,
        row_number: usize,
    ) -> PyResult<Option<Bound<'py, PyAny>>> {
        let py = self.source().py();
        if row_number.is_multiple_of(1024) {
            py.check_signals()?;
        }
        match self {
            Self::Single(row) => Ok((row_number == 0).then(|| row.clone())),
            Self::Many { max_rows, .. } => {
                let limit = max_rows.filter(|&limit| row_number >= limit);
                let next = iterator
                    .as_mut()
                    .ok_or_else(|| internal_error("row iterator was not opened"))?
                    .next()
                    .transpose()?;
                if let Some(limit) = limit
                    && next.is_some()
                {
                    return Err(InputLimit::Rows.exceeded(py, limit));
                }
                Ok(next)
            }
        }
    }
}

pub(super) fn validate<'py>(
    input: RowInput<'_, 'py>,
    config: RowValidationConfig<'_>,
    coerce: bool,
) -> PyResult<Py<PyTuple>> {
    let (report, _) = match (coerce, config.summarize) {
        (false, false) => run::<false, false, false>(input, config, None, None, None),
        (true, false) => run::<true, false, false>(input, config, None, None, None),
        (false, true) => run::<false, false, true>(input, config, None, None, None),
        (true, true) => run::<true, false, true>(input, config, None, None, None),
    }?;
    Ok(report)
}

pub(super) fn normalize<'py>(
    rows: &Bound<'py, PyList>,
    max_rows: Option<usize>,
    config: RowValidationConfig<'_>,
    coerce: bool,
    repeat_limit: Option<u64>,
) -> PyResult<(Py<PyTuple>, Option<Py<PyAny>>)> {
    let input = RowInput::Many {
        rows: rows.as_any(),
        max_rows,
    };
    // Strict normalization uses report workspace. It never stages conversions.
    match (coerce, config.summarize) {
        (false, false) => run::<false, false, false>(input, config, Some(rows), repeat_limit, None),
        (false, true) => run::<false, false, true>(input, config, Some(rows), repeat_limit, None),
        (true, false) => run::<true, true, false>(input, config, Some(rows), repeat_limit, None),
        (true, true) => run::<true, true, true>(input, config, Some(rows), repeat_limit, None),
    }
}

pub(super) fn normalize_stream<'py>(
    input: RowInput<'_, 'py>,
    config: RowValidationConfig<'_>,
    coerce: bool,
    emit: &Bound<'py, PyAny>,
) -> PyResult<Py<PyTuple>> {
    let (report, _) = match (coerce, config.summarize) {
        (false, false) => run::<false, false, false>(input, config, None, None, Some(emit)),
        (false, true) => run::<false, false, true>(input, config, None, None, Some(emit)),
        (true, false) => run::<true, true, false>(input, config, None, None, Some(emit)),
        (true, true) => run::<true, true, true>(input, config, None, None, Some(emit)),
    }?;
    Ok(report)
}

enum SingleField<'py> {
    Valid,
    Check(Bound<'py, PyAny>),
    Other,
}

/// Return the borrowed value while the caller holds the dictionary lock.
/// Only pointer comparisons are allowed before taking a strong reference
/// or reading an exact integer without invoking Python.
#[inline]
fn single_value(dict: &Bound<'_, PyDict>, key: *mut ffi::PyObject) -> Option<*mut ffi::PyObject> {
    if dict.len() != 1 {
        return None;
    }
    let mut position = 0;
    let mut name = std::ptr::null_mut();
    let mut value = std::ptr::null_mut();
    // SAFETY: The exact dictionary is live and locked. The key is checked
    // by identity without hashing, equality callbacks or mutation.
    let found = unsafe { ffi::PyDict_Next(dict.as_ptr(), &mut position, &mut name, &mut value) };
    (found != 0 && name == key).then_some(value)
}

/// Keep several independent dictionary reads in flight on large Linux lists.
/// Return the first unconfirmed index. The scalar loop locates any mismatch
/// within that group and handles the short tail.
#[cfg(all(target_os = "linux", target_arch = "x86_64", not(Py_GIL_DISABLED)))]
fn matching_groups(
    source: &Bound<'_, PyList>,
    mut start: usize,
    limit: usize,
    key: *mut ffi::PyObject,
    checked: *mut ffi::PyObject,
) -> PyResult<usize> {
    use std::arch::x86_64::{_MM_HINT_T0, _mm_prefetch};
    use std::ptr::null_mut;

    // Four keeps independent reads in flight while reducing the number
    // of pending fields and the rows revisited on a miss.
    const WIDTH: usize = 4;
    let py = source.py();
    // Resolve the exact dictionary's length operation once for the run.
    // SAFETY: Py_mp_length is a stable ABI slot on this live built-in type.
    let slot =
        unsafe { ffi::PyType_GetSlot(py.get_type::<PyDict>().as_type_ptr(), ffi::Py_mp_length) };
    if slot.is_null() {
        return Ok(start);
    }
    // SAFETY: The signature of Py_mp_length is lenfunc. Only pass exact
    // dictionaries to this function while holding the GIL.
    let size: ffi::lenfunc = unsafe { std::mem::transmute(slot) };
    while start + WIDTH <= limit {
        // Check before the group containing each signal boundary.
        if (start + WIDTH - 1) % 1024 < WIDTH {
            py.check_signals()?;
        }
        let mut rows = [null_mut(); WIDTH];
        for (offset, row) in rows.iter_mut().enumerate() {
            // SAFETY: The exact list owns each borrowed object under the
            // GIL. No callback or signal check runs while the group is live.
            *row = unsafe { ffi::PyList_GetItem(source.as_ptr(), (start + offset) as isize) };
            if row.is_null() {
                return Err(PyErr::fetch(py));
            }
            // SAFETY: The hint addresses a live object. SSE is baseline on x86-64.
            unsafe { _mm_prefetch(row.cast(), _MM_HINT_T0) };
        }
        // SAFETY: Only exact dictionaries reach the size and iteration
        // calls. Neither can dispatch Python code or change this list.
        if rows
            .iter()
            .any(|&row| unsafe { ffi::PyDict_CheckExact(row) == 0 || size(row) != 1 })
        {
            break;
        }
        let mut fields = [(0, null_mut(), null_mut()); WIDTH];
        let mut mismatch = false;
        for (row, (pos, name, value)) in rows.into_iter().zip(&mut fields) {
            // SAFETY: Each cursor starts at zero. Only compare the borrowed
            // field pointers while the list still owns the dictionaries.
            mismatch |= unsafe { ffi::PyDict_Next(row, pos, name, value) } == 0;
        }
        for (_, name, value) in fields {
            mismatch |= name != key || value != checked;
        }
        if mismatch {
            break;
        }
        start += WIDTH;
    }
    Ok(start)
}

/// Consume a run with the same single field and the same checked value.
/// Leave the first nonmatching row to the ordinary single-field scan.
#[cfg(not(Py_GIL_DISABLED))]
fn matching_end(
    source: &Bound<'_, PyList>,
    start: usize,
    limit: usize,
    key: *mut ffi::PyObject,
    checked: &Bound<'_, PyAny>,
) -> PyResult<usize> {
    let py = source.py();
    #[cfg(all(target_os = "linux", target_arch = "x86_64", not(Py_GIL_DISABLED)))]
    let start = if limit >= 16_384 {
        matching_groups(source, start, limit, key, checked.as_ptr())?
    } else {
        start
    };
    for index in start..limit {
        if index.is_multiple_of(1024) {
            py.check_signals()?;
        }
        // SAFETY: This exact list and the checked scalar stay alive under
        // the GIL. Nothing allocates or runs Python between the borrowed
        // lookup and the identity checks on an exact dictionary.
        let row = unsafe {
            pyo3::Borrowed::from_ptr_or_err(
                py,
                ffi::PyList_GetItem(source.as_ptr(), index as isize),
            )?
        };
        let Ok(dict) = row.cast_exact::<PyDict>() else {
            return Ok(index);
        };
        if single_value(&dict, key) != Some(checked.as_ptr()) {
            return Ok(index);
        }
    }
    Ok(limit)
}

struct UniformOutput {
    limit: Option<u64>,
    rows: Option<Py<PyList>>,
}

#[cfg(not(Py_GIL_DISABLED))]
impl UniformOutput {
    /// The first row already passed its rule. Probe both ends so a change
    /// near the end cannot force a nearly complete output to be discarded.
    fn scan<'py>(
        &mut self,
        source: &Bound<'py, PyList>,
        key: &Bound<'py, PyString>,
        value: &Bound<'py, PyAny>,
        limit: usize,
    ) -> PyResult<usize> {
        #[cfg(all(target_os = "linux", target_arch = "x86_64"))]
        if limit >= 16_384
            && let Some(budget) = self.limit
        {
            const PROBE: usize = 1024;
            let prefix = matching_end(source, 1, PROBE, key.as_ptr(), value)?;
            if prefix < PROBE {
                return Ok(prefix);
            }
            // The suffix is only a hint. Inspect exact objects by identity
            // without publishing findings or advancing the input cursor.
            // On a miss the ordinary scan still finds the first difference.
            source.py().check_signals()?;
            if matching_end(source, limit - PROBE, limit, key.as_ptr(), value)? != limit {
                return matching_end(source, prefix, limit, key.as_ptr(), value);
            }
            source.py().check_signals()?;
            return match repeat_flat_record(key, value, limit, budget, Some(source))? {
                RepeatedRows::Complete(rows) => {
                    self.rows = Some(rows);
                    Ok(limit)
                }
                RepeatedRows::Mismatch(index) => Ok(index),
                RepeatedRows::Unavailable => {
                    matching_end(source, prefix, limit, key.as_ptr(), value)
                }
            };
        }
        matching_end(source, 1, limit, key.as_ptr(), value)
    }
}

/// Retain a source key that is exactly equal to the compiled key for this
/// run. Artifact names may come from a different string allocation.
fn equivalent_single_key<'py>(
    source: &Bound<'py, PyList>,
    start: usize,
    expected: &Bound<'py, PyString>,
) -> PyResult<Option<Bound<'py, PyString>>> {
    let row = source.get_item(start)?;
    let Ok(dict) = row.cast_exact::<PyDict>() else {
        return Ok(None);
    };
    if dict.len() != 1 {
        return Ok(None);
    }
    let Some((key, _)) = dict.iter().next() else {
        return Ok(None);
    };
    let Ok(key) = key.cast_into_exact::<PyString>() else {
        return Ok(None);
    };
    if !key.is(expected) && key.as_any().eq(expected.as_any())? {
        return Ok(Some(key));
    }
    Ok(None)
}

/// Scan an exact list by index. The cursor always points at the first
/// unconsumed row, including when a conversion or a diagnostic ends the run.
fn valid_run<'py, const POINTS: usize>(
    config: &RowValidationConfig<'_>,
    source: &Bound<'py, PyList>,
    workspace: &mut RowWorkspace<POINTS>,
    start: usize,
    limit: usize,
    staging: Option<&Bound<'py, PyList>>,
    uniform: &mut UniformOutput,
) -> PyResult<(usize, Option<Bound<'py, PyAny>>)> {
    let py = source.py();
    let observed = if let [key] = config.field_keys
        && start < limit
        && staging.is_none()
        && uniform.limit.is_none()
    {
        equivalent_single_key(source, start, key.bind(py))?
    } else {
        None
    };
    let single = match (config.field_keys, config.row_rules) {
        ([key], [rule]) => Some((
            observed.as_ref().map_or(key.as_ptr(), Bound::as_ptr),
            *rule,
            config.schema.fields()[0].nullable,
        )),
        _ => None,
    };
    let signed = single.and_then(|(_, rule, _)| rule.signed_bounds());
    // Keep at most two checked immutable values alive for identity comparisons.
    let mut first: Option<Bound<'_, PyAny>> = None;
    let mut second: Option<Bound<'_, PyAny>> = None;
    let mut cursor = start;
    while cursor < limit {
        let index = cursor;
        cursor += 1;
        if index.is_multiple_of(1024) {
            py.check_signals()?;
        }
        let Some((key, rule, nullable)) = single else {
            let row = source.get_item(index)?;
            if ordered_fields::<false, true, POINTS>(config, &row, workspace, false)?.is_none() {
                return Ok((index, Some(row)));
            }
            if let Some(list) = staging {
                list.append(row)?;
            }
            continue;
        };
        #[cfg(Py_GIL_DISABLED)]
        let owned = source.get_item(index)?;
        #[cfg(Py_GIL_DISABLED)]
        let row = owned.as_borrowed();
        #[cfg(not(Py_GIL_DISABLED))]
        // SAFETY: The GIL protects this exact list. Until the borrow ends
        // we only inspect exact types, read exact ints and take strong
        // references. No allocation, signal check or callback may intervene.
        let row = unsafe {
            pyo3::Borrowed::from_ptr_or_err(
                py,
                ffi::PyList_GetItem(source.as_ptr(), index as isize),
            )?
        };
        let Ok(dict) = row.cast_exact::<PyDict>() else {
            return Ok((index, Some(row.to_owned())));
        };
        let field = with_critical_section(&dict, || {
            let Some(value) = single_value(&dict, key) else {
                return SingleField::Other;
            };
            if first.as_ref().is_some_and(|v| v.as_ptr() == value)
                || second.as_ref().is_some_and(|v| v.as_ptr() == value)
            {
                return SingleField::Valid;
            }
            if second.is_some()
                && let Some((lo, hi)) = signed
            {
                // SAFETY: The locked dictionary keeps the value live for
                // the exact integer check, which cannot call Python.
                let item = unsafe { pyo3::Borrowed::from_ptr(py, value) };
                return if scalar::check_i64(&item, lo, hi).is_none() {
                    SingleField::Valid
                } else {
                    SingleField::Other
                };
            }
            // SAFETY: The dictionary still owns this entry. Acquire a
            // strong reference before the lock is released.
            SingleField::Check(unsafe { Bound::from_borrowed_ptr(py, value) })
        });
        match field {
            SingleField::Valid => {
                if let Some(list) = staging {
                    list.append(row.to_owned())?;
                }
            }
            SingleField::Other => return Ok((index, Some(row.to_owned()))),
            SingleField::Check(value) => {
                let row = row.to_owned();
                let valid = if value.is_none() {
                    nullable
                } else {
                    rule.check_prepared::<false>(&value) == Some(None)
                };
                if !valid {
                    return Ok((index, Some(row)));
                }
                if first.is_none() {
                    #[cfg(not(Py_GIL_DISABLED))]
                    if start == 0 && staging.is_none() && limit >= 1024 {
                        let key = observed.as_ref().unwrap_or(config.field_keys[0].bind(py));
                        cursor = uniform.scan(source, key, &value, limit)?;
                        if uniform.rows.is_some() {
                            return Ok((limit, None));
                        }
                    }
                    first = Some(value);
                } else if second.is_none() {
                    second = Some(value);
                }
                if let Some(list) = staging {
                    list.append(row)?;
                }
            }
        }
    }
    if start == 0
        && second.is_none()
        && let (Some(budget), Some(value), [key]) = (uniform.limit, first, config.field_keys)
        && let RepeatedRows::Complete(rows) =
            repeat_flat_record(key.bind(py), &value, limit, budget, None)?
    {
        uniform.rows = Some(rows);
    }
    Ok((limit, None))
}

fn run<'py, const COERCE: bool, const OUTPUT: bool, const SUMMARY: bool>(
    input: RowInput<'_, 'py>,
    config: RowValidationConfig<'_>,
    output_source: Option<&Bound<'py, PyList>>,
    repeat_limit: Option<u64>,
    emit: Option<&Bound<'py, PyAny>>,
) -> PyResult<(Py<PyTuple>, Option<Py<PyAny>>)> {
    if config.prebound_columns {
        run_with_text::<COERCE, OUTPUT, SUMMARY, 0>(
            input,
            config,
            output_source,
            repeat_limit,
            emit,
        )
    } else {
        run_with_text::<COERCE, OUTPUT, SUMMARY, SHORT_TEXT_POINTS>(
            input,
            config,
            output_source,
            repeat_limit,
            emit,
        )
    }
}

fn run_with_text<
    'py,
    const COERCE: bool,
    const OUTPUT: bool,
    const SUMMARY: bool,
    const POINTS: usize,
>(
    input: RowInput<'_, 'py>,
    config: RowValidationConfig<'_>,
    output_source: Option<&Bound<'py, PyList>>,
    repeat_limit: Option<u64>,
    mut emit: Option<&Bound<'py, PyAny>>,
) -> PyResult<(Py<PyTuple>, Option<Py<PyAny>>)> {
    let source = input.source();
    let py = source.py();
    let schema = config.schema;
    let max_errors = config.max_errors;
    let memory_budget = config.memory_budget;
    let list = input.preflight()?;
    let compact_columns = if matches!(input, RowInput::Many { max_rows: None, .. })
        && output_source.is_none()
        && let Ok(columns) = source.cast_exact::<ColumnRows>()
        && let Some(iter) = columns.borrow().flat(py)
    {
        Some((iter, columns.borrow().length))
    } else {
        None
    };
    if config.prebound_columns && compact_columns.is_none() {
        return Err(internal_error("expected a flat column source"));
    }
    let mode = if OUTPUT && compact_columns.is_none() {
        RowWorkspaceMode::Normalize
    } else {
        RowWorkspaceMode::Report
    };
    let requested =
        RowWorkspaceLayout::new(schema, max_errors, mode, SUMMARY, config.prebound_columns)
            .map_err(invalid_option)?;
    if requested.required_bytes > memory_budget {
        return Err(memory_budget_error(
            py,
            requested.required_bytes,
            memory_budget,
        ));
    }
    let mut workspace = RowWorkspace::<POINTS>::try_new(schema, requested)
        .map_err(|_| memory_budget_error(py, requested.required_bytes, memory_budget))?;
    if workspace.managed_bytes > memory_budget {
        return Err(memory_budget_error(
            py,
            workspace.managed_bytes,
            memory_budget,
        ));
    }

    if let Some((columns, length)) = compact_columns {
        let report = if emit.is_some() {
            run_columns::<COERCE, POINTS, true>(config, columns, length, workspace, emit)?
        } else {
            run_columns::<COERCE, POINTS, false>(config, columns, length, workspace, None)?
        };
        return Ok((report, None));
    }
    let mut output = output_source.map(NormalizedRows::new);
    let mut next = if list.is_some() {
        None
    } else {
        input.open(false)?
    };
    // Avoid probing every row of a stream that needs the general path.
    let mut ordered = config.exact_rows.is_empty() && config.ordered_scan != OrderedScan::Disabled;
    let mut row_number = 0usize;
    // Text already needs the Unicode scratch. Validate it once, bypassing
    // the numeric list probe, and periodically retry after irregular rows.
    let ordered_text =
        ordered && !COERCE && !OUTPUT && emit.is_none() && config.ordered_scan == OrderedScan::Text;
    let mut probe_list = ordered && !ordered_text && list.is_some() && emit.is_none();
    let mut uniform = UniformOutput {
        limit: repeat_limit,
        rows: None,
    };
    loop {
        let row = if probe_list && let Some((rows, length)) = list {
            let (index, row) = valid_run(
                &config,
                rows,
                &mut workspace,
                row_number,
                length,
                output.as_ref().and_then(NormalizedRows::staging),
                &mut uniform,
            )?;
            // Retry after an isolated conversion, including at row zero.
            // Two consecutive misses end probing for this pass.
            probe_list = index == 0 || index > row_number;
            row_number = index;
            let Some(row) = row else {
                break;
            };
            row
        } else if let Some((rows, length)) = list {
            if row_number >= length {
                break;
            }
            if row_number.is_multiple_of(1024) {
                py.check_signals()?;
            }
            rows.get_item(row_number)?
        } else if let Some(row) = input.next(&mut next, row_number)? {
            row
        } else {
            break;
        };
        let row_index = u64::try_from(row_number)
            .map_err(|_| NativeCountOverflowError::new_err("row index overflow"))?;
        if emit.is_none()
            && (ordered || (ordered_text && row_number.is_multiple_of(16)))
            && let Some(errors) = ordered_fields::<COERCE, false, POINTS>(
                &config,
                &row,
                &mut workspace,
                ordered_text,
            )?
        {
            ordered = true;
            if errors != 0 {
                workspace.counters.error_count =
                    checked_count_add(workspace.counters.error_count, errors).ok_or_else(|| {
                        NativeCountOverflowError::new_err("validation error count overflow")
                    })?;
                emit_fields::<SUMMARY, POINTS>(py, &config, row_index, &mut workspace)?;
                output = None;
            } else if let Some(staging) = output.as_ref().and_then(NormalizedRows::staging) {
                staging.append(&row)?;
            }
        } else {
            ordered = probe_list;
            let scanned = scan_row::<COERCE, OUTPUT, SUMMARY, POINTS>(
                &config,
                &row,
                row_index,
                output.is_some() || emit.is_some(),
                &mut workspace,
            )?;
            if let Some(callback) = emit {
                if scanned.valid {
                    let value = scanned
                        .changed_row
                        .as_ref()
                        .map_or(&row, |value| value.as_any());
                    if !callback.call1((value,))?.is_truthy()? {
                        emit = None;
                    }
                } else {
                    callback.call1((py.None(),))?;
                    emit = None;
                }
            }
            if let Some(normalized) = &mut output {
                if scanned.valid {
                    normalized.push(&row, scanned.changed_row, row_number)?;
                } else {
                    output = None;
                }
            }
        }
        row_number = row_number
            .checked_add(1)
            .ok_or_else(|| NativeCountOverflowError::new_err("row count overflow"))?;
        drop(row);
    }
    py.check_signals()?;
    workspace.counters.rows_examined = u64::try_from(row_number)
        .map_err(|_| NativeCountOverflowError::new_err("row count overflow"))?;
    let report = render_row_report(py, &workspace, schema, workspace.managed_bytes)?;
    if let Some(rows) = uniform.rows {
        // This path already checked the caller's output ceiling and built
        // independently owned records with their requested output keys.
        return Ok((report, Some((rows,).into_pyobject(py)?.unbind().into_any())));
    }
    Ok((report, output.map(|rows| rows.finish().into_any())))
}

/// Scan one pinned sequence at a time. The bounded max-heap keeps the
/// earliest row-major findings even when a later field fails on an earlier row.
/// Specialize validation so output accounting stays out of its cell loop.
fn run_columns<'py, const COERCE: bool, const POINTS: usize, const EMIT: bool>(
    config: RowValidationConfig<'_>,
    mut columns: Bound<'py, pyo3::types::PyIterator>,
    length: usize,
    mut workspace: RowWorkspace<POINTS>,
    emit: Option<&Bound<'py, PyAny>>,
) -> PyResult<Py<PyTuple>> {
    let py = columns.py();
    let mut sink = if EMIT {
        emit.map(|value| value.extract::<PyRefMut<'_, FlatOutput>>())
            .transpose()?
    } else {
        None
    };
    let output = sink.as_ref().map(|sink| sink.targets.bind(py).clone());
    let mut targets = output.as_ref().map(|dict| dict.iter());
    let cost = sink
        .as_ref()
        .map(|sink| licanius_pyo3::output::scalar_list_item_cost(sink.decimal.bind(py)));
    let mut remaining = sink.as_ref().and_then(|sink| sink.remaining);
    // Reuse the exact, already charged sample allocation. Never push past cap.
    let mut samples = std::collections::BinaryHeap::from(std::mem::take(&mut workspace.samples));
    for index in 0..config.row_rules.len() {
        let column = columns
            .next()
            .ok_or_else(|| internal_error("missing input column"))??;
        let mut dest = targets
            .as_mut()
            .map(|iter| {
                let (_, list) = iter
                    .next()
                    .ok_or_else(|| internal_error("missing output column"))?;
                list.cast_into_exact::<PyList>().map_err(PyErr::from)
            })
            .transpose()?;
        let numeric_range = if !EMIT
            && !COERCE
            && length >= column_scan::MIN_ROWS
            && !matches!(config.exact_rows.get(index), Some(Some(_)))
        {
            scalar::NumericRange::from_rule(config.row_rules[index])
        } else {
            None
        };
        let mut next_probe = 0;
        let mut cursor = 0;
        while cursor < length {
            if cursor == next_probe
                && let Some(range) = numeric_range
            {
                let stop = range.valid_prefix(&column, cursor, length)?;
                if stop == length {
                    break;
                }
                // Give the ordinary checker one block after a short run. A single
                // early error must not disable acceleration for the whole column.
                next_probe = if stop - cursor < 8 {
                    stop.saturating_add(column_scan::CHECK_INTERVAL)
                } else {
                    stop + 1
                };
                cursor = stop;
            }
            let row = cursor;
            cursor += 1;
            if row.is_multiple_of(1024) {
                py.check_signals()?;
            }
            let value = crate::columns::cell(&column, row)?;
            let mut text_size = None;
            let (finding, replacement) = check_cell::<COERCE, POINTS>(
                &config,
                index,
                &value,
                &mut workspace.text,
                dest.as_ref().map(|_| &mut text_size),
            )?;
            if let Some(finding) = finding {
                workspace.counters.error_count =
                    checked_count_add(workspace.counters.error_count, 1).ok_or_else(|| {
                        NativeCountOverflowError::new_err("validation error count overflow")
                    })?;
                let field = Some(index as u32);
                if let Some(summary) = &mut workspace.summary {
                    summary
                        .add(Some(index), finding.code, 1)
                        .map_err(|error| map_core_error(py, error, config.memory_budget))?;
                }
                let issue = RowIssue {
                    row: row as u64,
                    field_index: field,
                    extra_name: None,
                    finding,
                };
                if samples.len() < config.max_errors {
                    samples.push(issue);
                } else if let Some(mut latest) = samples.peek_mut()
                    && issue < *latest
                {
                    *latest = issue;
                }
            } else if let (Some(list), Some(cost), Some(left)) = (&dest, &cost, remaining) {
                remaining = left.checked_sub(cost(&value, replacement.as_ref(), text_size)?);
                if remaining.is_some() {
                    let item = match replacement {
                        Some(value) => output::box_scalar(py, value)?,
                        None => value,
                    };
                    list.append(item)?;
                }
            }
            if (finding.is_some() || remaining.is_none()) && dest.take().is_some() {
                targets = None;
                if let Some(dict) = &output {
                    dict.clear();
                }
            }
        }
    }
    py.check_signals()?;
    if let Some(sink) = &mut sink {
        sink.remaining = remaining;
    }
    workspace.samples = samples.into_sorted_vec();
    workspace.counters.rows_examined = length as u64;
    render_row_report(py, &workspace, config.schema, workspace.managed_bytes)
}

#[cfg(test)]
mod tests {
    use super::{OrderedScan, RowRule};

    #[test]
    fn general_rules_disable_ordered_scanning_regardless_of_field_order() {
        let text = RowRule::Variable;
        let general = RowRule::General;
        let number = RowRule::I64(0, 10);
        for rules in [[text, general], [general, text], [number, general]] {
            assert_eq!(OrderedScan::prepare(&rules), OrderedScan::Disabled);
        }
        assert_eq!(OrderedScan::prepare(&[text, number]), OrderedScan::Text);
        assert_eq!(OrderedScan::prepare(&[number]), OrderedScan::Fixed);
    }
}
