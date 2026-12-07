//! Serial traversal of exact Python dictionaries and one-pass producers.
use licanius_core::{CompiledSchema, ErrorCode, checked_count_add, prefix_has_room};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyBytes, PyDict, PyList, PyString};
use std::collections::HashMap;

use crate::errors::{
    InputLimit, NativeCountOverflowError, NativeUnsupportedInputError, invalid_option,
    map_core_error, memory_budget_error,
};
use crate::protocol::row_iterator;

pub(crate) mod nested;
mod output;
pub(crate) mod scalar;
mod text;
mod workspace;

use output::{NormalizedRows, changed_dictionary};
pub(super) use scalar::RowRule;
use workspace::{RowIssue, RowWorkspace, row_report_to_dict};
pub(super) use workspace::{RowWorkspaceLayout, RowWorkspaceMode};

#[derive(Clone, Copy)]
pub(super) struct RowValidationConfig<'a> {
    pub(super) schema: &'a CompiledSchema,
    pub(super) field_keys: &'a [Py<PyString>],
    pub(super) field_key_index: &'a Option<HashMap<usize, usize>>,
    pub(super) max_field_name_chars: usize,
    pub(super) row_rules: &'a [RowRule],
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
}

impl PreparedSchema {
    pub(super) fn new(schema: &CompiledSchema, field_keys: &[Py<PyString>]) -> PyResult<Self> {
        let mut row_rules = Vec::new();
        row_rules
            .try_reserve_exact(schema.fields().len())
            .map_err(|_| {
                pyo3::exceptions::PyMemoryError::new_err("could not reserve compiled row rules")
            })?;
        row_rules.extend(
            schema
                .prepared_rules()
                .iter()
                .enumerate()
                .map(|(index, &rule)| RowRule::prepare(rule, schema.scalar_rules(index).is_some())),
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
        })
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
            .record(RowIssue {
                row: row_number,
                field_index: None,
                extra_name: None,
                code: ErrorCode::InvalidRow,
            })
            .map_err(|error| map_core_error(py, error, config.memory_budget))?;
        if SUMMARY {
            workspace
                .summary
                .as_mut()
                .expect("enabled summary")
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
            // Reject keys that cannot match a declared name before requesting
            // UTF-8, which can allocate a full encoding cache for Unicode.
            // SAFETY: the key is a live exact str and Python is attached.
            // The stable ABI Unicode length accessor cannot fail for this type.
            let length = unsafe { pyo3::ffi::PyUnicode_GetLength(string.as_ptr()) } as usize;
            if length <= config.max_field_name_chars {
                string.to_str().ok().and_then(|name| {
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
                })
            } else {
                None
            }
        } else {
            None
        };
        if let Some(index) = index {
            schema_order &= position == index;
            let rule = config.row_rules[index];
            let (code, replacement) = if value.is_none() {
                (
                    (!config.schema.fields()[index].nullable).then_some(ErrorCode::NullNotAllowed),
                    None,
                )
            } else if let Some(code) = rule.check_prepared::<COERCE>(&value) {
                (code, None)
            } else {
                let field = || {
                    config
                        .schema
                        .field(index)
                        .expect("resolved schema field index")
                };
                if matches!(rule, RowRule::Variable) {
                    (workspace.text.validate(&value, field())?, None)
                } else {
                    let primitive = config.schema.fields()[index].primitive;
                    rule.validate_fallback::<COERCE>(&value, primitive, field)
                }
            };
            if OUTPUT && build_output && code.is_none() {
                workspace.conversions[index] = replacement;
                changed_count += usize::from(replacement.is_some());
            }
            workspace.codes[index] = code;
            missing -= 1; // exact string keys in a dict are unique
            invalid += usize::from(code.is_some());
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
                    .expect("enabled summary")
                    .add(None, code, 1)
                    .map_err(|error| map_core_error(py, error, config.memory_budget))?;
            }
            workspace.extra_sample(row_number, string_key.then_some(&key), py)?;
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
        let summary = workspace.summary.as_mut().expect("enabled summary");
        for (index, code) in workspace.codes.iter().enumerate() {
            if let Some(code) = code {
                summary
                    .add(Some(index), *code, 1)
                    .map_err(|error| map_core_error(py, error, config.memory_budget))?;
            }
        }
    }
    if field_errors != 0 && prefix_has_room(workspace.samples.len(), workspace.max_errors) {
        for (index, code) in workspace.codes.iter().enumerate() {
            if !prefix_has_room(workspace.samples.len(), workspace.max_errors) {
                break;
            }
            if let Some(code) = code {
                workspace.samples.push(RowIssue {
                    row: row_number,
                    field_index: Some(index as u32),
                    extra_name: None,
                    code: *code,
                });
            }
        }
    }
    for issue in workspace.extras.drain(..) {
        if !prefix_has_room(workspace.samples.len(), workspace.max_errors) {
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

pub(super) fn validate<'py>(
    input: RowInput<'_, 'py>,
    config: RowValidationConfig<'_>,
    coerce: bool,
) -> PyResult<Py<PyDict>> {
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
) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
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
) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
    let (source, single, max_rows) = match input {
        RowInput::Single(row) => (row, true, None),
        RowInput::Many { rows, max_rows } => (rows, false, max_rows),
    };
    let py = source.py();
    let schema = config.schema;
    let max_errors = config.max_errors;
    let memory_budget = config.memory_budget;
    if !single
        && (source.is_instance_of::<PyDict>()
            || source.is_instance_of::<PyString>()
            || source.is_instance_of::<PyBytes>())
    {
        return Err(NativeUnsupportedInputError::new_err(
            "rows must be an iterable of exact dictionaries",
        ));
    }
    let source_list = if !single && source.is_exact_instance_of::<PyList>() {
        Some(
            source
                .cast::<PyList>()
                .map_err(|_| NativeUnsupportedInputError::new_err("rows must be an exact list"))?,
        )
    } else {
        None
    };
    if let (Some(list), Some(limit)) = (source_list.as_ref(), max_rows)
        && list.len() > limit
    {
        return Err(InputLimit::Rows.exceeded(py, limit));
    }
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
    let mut iterator = if single {
        None
    } else if source_list.is_some() {
        Some(source.try_iter()?)
    } else {
        Some(row_iterator(source)?)
    };
    const ROW_SIGNAL_CHECK_INTERVAL: usize = 1024;
    let mut row_number = 0usize;
    loop {
        if row_number.is_multiple_of(ROW_SIGNAL_CHECK_INTERVAL) {
            py.check_signals()?;
        }
        let row = if single {
            if row_number > 0 {
                break;
            }
            source.clone()
        } else {
            if max_rows.is_some_and(|limit| row_number >= limit) {
                if source_list.is_some() {
                    break;
                }
                match iterator.as_mut().expect("row iterator exists").next() {
                    None => break,
                    Some(Err(error)) => return Err(error),
                    Some(Ok(_probe)) => {
                        let limit = max_rows.unwrap_or_default();
                        return Err(InputLimit::Rows.exceeded(py, limit));
                    }
                }
            }
            match iterator.as_mut().expect("row iterator exists").next() {
                None => break,
                Some(Err(error)) => return Err(error),
                Some(Ok(row)) => row,
            }
        };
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
    let report = row_report_to_dict(py, &workspace, schema, workspace.managed_bytes)?;
    Ok((report, output.map(NormalizedRows::finish)))
}
