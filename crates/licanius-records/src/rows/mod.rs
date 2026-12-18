//! Serial traversal of exact Python dictionaries and one-pass producers.
use crate::errors::internal_error;
use crate::row_engine as licanius_core;
use licanius_core::{CompiledSchema, ErrorCode, checked_count_add, prefix_has_room};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyBytes, PyDict, PyList, PyString, PyTuple};
use std::collections::HashMap;

use crate::errors::{
    InputLimit, NativeCountOverflowError, NativeUnsupportedInputError, invalid_option,
    map_core_error, memory_budget_error,
};
use crate::protocol::row_iterator;

mod exact;
pub(crate) mod nested;
mod output;
pub(crate) mod scalar;
mod text;
mod workspace;

use exact::{ExactRow, check_or_convert};
use licanius_core::text_conversion::HostConverted;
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

#[derive(Clone, Copy)]
pub(super) struct RowValidationConfig<'a> {
    pub(super) schema: &'a CompiledSchema,
    pub(super) field_keys: &'a [Py<PyString>],
    pub(super) field_key_index: &'a Option<HashMap<usize, usize>>,
    pub(super) max_field_name_chars: usize,
    pub(super) row_rules: &'a [RowRule],
    exact_rows: &'a [Option<ExactRow>],
    pub(super) max_errors: usize,
    pub(super) memory_budget: usize,
    pub(super) summarize: bool,
}

/// Prepared Python-row lookup and scalar rules for one compiled schema.
/// Python field objects remain owned by the schema boundary and are borrowed
/// only while a row call is active.
pub(super) struct PreparedSchema {
    field_key_index: Option<HashMap<usize, usize>>,
    max_field_name_chars: usize,
    row_rules: Vec<RowRule>,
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
            .max()
            .unwrap_or(0);

        Ok(Self {
            field_key_index,
            max_field_name_chars,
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
            exact_rows: &self.exact_rows,
            max_errors,
            memory_budget,
            summarize,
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

fn scan_row<'py, const COERCE: bool, const OUTPUT: bool, const SUMMARY: bool>(
    config: &RowValidationConfig<'_>,
    row: &Bound<'py, PyAny>,
    row_number: u64,
    build_output: bool,
    workspace: &mut RowWorkspace,
) -> PyResult<RowScanResult<'py>> {
    let py = row.py();
    workspace.clear_row(OUTPUT && build_output);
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
            schema_order &= position == index;
            let rule = config.row_rules[index];
            let (finding, replacement) = if value.is_none() {
                (
                    (!config.schema.fields()[index].nullable)
                        .then_some(ErrorCode::NullNotAllowed.into()),
                    None,
                )
            } else if let Some(Some(exact)) = config.exact_rows.get(index) {
                let rules = config
                    .schema
                    .exact_rules(index)
                    .ok_or_else(|| internal_error("missing prepared exact rules"))?;
                let (finding, replacement) = check_or_convert::<COERCE>(exact, &value, rules)?;
                (finding, replacement.map(HostConverted::Rich))
            } else if let Some(code) = rule.check_prepared::<COERCE>(&value) {
                (code.map(Into::into), None)
            } else {
                let field = config
                    .schema
                    .field(index)
                    .ok_or_else(|| internal_error("invalid compiled row field index"))?;
                if matches!(rule, RowRule::Variable) {
                    (
                        workspace.text.validate(&value, field)?.map(Into::into),
                        None,
                    )
                } else {
                    let (code, replacement) =
                        rule.validate_fallback::<COERCE>(&value, field.spec().primitive, || field);
                    (code.map(Into::into), replacement.map(HostConverted::Scalar))
                }
            };
            if OUTPUT && build_output && finding.is_none() {
                workspace.conversions[index] = replacement;
                changed_count += usize::from(replacement.is_some());
            }
            workspace.codes[index] = workspace::FieldFinding::new(finding);
            missing -= 1; // exact string keys in a dict are unique
            invalid += usize::from(finding.is_some());
        } else {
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
    if SUMMARY && field_errors != 0 {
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
    if field_errors != 0 && prefix_has_room(workspace.samples.len(), config.max_errors) {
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
    for issue in workspace.extras.drain(..) {
        if !prefix_has_room(workspace.samples.len(), config.max_errors) {
            break;
        }
        workspace.samples.push(issue);
    }

    // A row must be fully validated before any output dictionary is allocated.
    let changed_row = if OUTPUT && build_output && row_valid && changed_count != 0 {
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

    fn preflight(self) -> PyResult<bool> {
        let Self::Many { rows, max_rows } = self else {
            return Ok(false);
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
            if let Some(limit) = max_rows
                && list.len() > limit
            {
                return Err(InputLimit::Rows.exceeded(rows.py(), limit));
            }
            return Ok(true);
        }
        Ok(false)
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
        stop_at_list_limit: bool,
    ) -> PyResult<Option<Bound<'py, PyAny>>> {
        let py = self.source().py();
        if row_number.is_multiple_of(1024) {
            py.check_signals()?;
        }
        match self {
            Self::Single(row) => Ok((row_number == 0).then(|| row.clone())),
            Self::Many { max_rows, .. } => {
                let limit = max_rows.filter(|&limit| row_number >= limit);
                if limit.is_some() && stop_at_list_limit {
                    return Ok(None);
                }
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
        (false, false) => run::<false, false, false>(input, config, None),
        (true, false) => run::<true, false, false>(input, config, None),
        (false, true) => run::<false, false, true>(input, config, None),
        (true, true) => run::<true, false, true>(input, config, None),
    }?;
    Ok(report)
}

pub(super) fn normalize<'py>(
    rows: &Bound<'py, PyList>,
    max_rows: Option<usize>,
    config: RowValidationConfig<'_>,
) -> PyResult<(Py<PyTuple>, Option<Py<PyList>>)> {
    let input = RowInput::Many {
        rows: rows.as_any(),
        max_rows,
    };
    if config.summarize {
        run::<true, true, true>(input, config, Some(rows))
    } else {
        run::<true, true, false>(input, config, Some(rows))
    }
}

fn run<'py, const COERCE: bool, const OUTPUT: bool, const SUMMARY: bool>(
    input: RowInput<'_, 'py>,
    config: RowValidationConfig<'_>,
    output_source: Option<&Bound<'py, PyList>>,
) -> PyResult<(Py<PyTuple>, Option<Py<PyList>>)> {
    let source = input.source();
    let py = source.py();
    let schema = config.schema;
    let max_errors = config.max_errors;
    let memory_budget = config.memory_budget;
    let exact_list = input.preflight()?;
    let mode = if OUTPUT {
        RowWorkspaceMode::Normalize
    } else {
        RowWorkspaceMode::Report
    };
    let requested =
        RowWorkspaceLayout::new(schema, max_errors, mode, SUMMARY).map_err(invalid_option)?;
    if requested.required_bytes > memory_budget {
        return Err(memory_budget_error(
            py,
            requested.required_bytes,
            memory_budget,
        ));
    }
    let mut workspace = RowWorkspace::try_new(schema, requested)
        .map_err(|_| memory_budget_error(py, requested.required_bytes, memory_budget))?;
    if workspace.managed_bytes > memory_budget {
        return Err(memory_budget_error(
            py,
            workspace.managed_bytes,
            memory_budget,
        ));
    }

    let mut output = output_source.map(NormalizedRows::new);
    let mut next = input.open(exact_list)?;
    let mut row_number = 0usize;
    while let Some(row) = input.next(&mut next, row_number, exact_list)? {
        let row_index = u64::try_from(row_number)
            .map_err(|_| NativeCountOverflowError::new_err("row index overflow"))?;
        let scanned = scan_row::<COERCE, OUTPUT, SUMMARY>(
            &config,
            &row,
            row_index,
            output.is_some(),
            &mut workspace,
        )?;
        if let Some(normalized) = &mut output {
            if scanned.valid {
                normalized.push(&row, scanned.changed_row, row_number)?;
            } else {
                output = None;
            }
        }
        workspace.counters.rows_examined =
            checked_count_add(workspace.counters.rows_examined, 1)
                .ok_or_else(|| NativeCountOverflowError::new_err("row count overflow"))?;
        row_number = row_number
            .checked_add(1)
            .ok_or_else(|| NativeCountOverflowError::new_err("row count overflow"))?;
        drop(row);
    }
    py.check_signals()?;
    let report = render_row_report(py, &workspace, schema, workspace.managed_bytes)?;
    Ok((report, output.map(NormalizedRows::finish)))
}
