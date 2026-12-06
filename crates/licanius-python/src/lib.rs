//! Thin PyO3 adapter. All C Data ownership transitions live in this crate.
use licanius_core::{
    ArrowStorage, Bound as NumericBound, BoundValue, CompiledSchema, FieldRules, FieldSpec,
    PrimitiveType, ScalarRuleDeclaration, WorkspacePlan,
};
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyList, PyString};
use std::collections::HashMap;
use std::sync::OnceLock;

mod arrow;
mod errors;
mod json;
mod protocol;
mod reports;
mod rows;
mod scalar_declarations;

use errors::{
    NativeCountOverflowError, NativeInvalidOptionError, NativeJsonDocumentError,
    NativeLimitExceededError, NativeMemoryBudgetError, NativeProducerError, NativeSchemaError,
    NativeSchemaMismatchError, NativeUnsupportedInputError, invalid_option,
};
use rows::{RowInput, RowRule, RowValidationConfig, RowWorkspaceLayout, RowWorkspaceMode};

type BoundDeclaration = Option<(String, bool)>;
type NativeRuleDeclaration = (String, String);
type NativeStorageDeclaration = Option<(String, String)>;
type NativeFieldDeclaration = (
    Py<PyString>,
    String,
    bool,
    BoundDeclaration,
    BoundDeclaration,
    Vec<NativeRuleDeclaration>,
);

#[pyclass(module = "licanius._native", frozen)]
struct NativeSchema {
    schema: CompiledSchema,
    import_schema: OnceLock<arrow::ImportSchema>,
    field_keys: Vec<Py<PyString>>,
    bounded_report_names: Option<Vec<Py<PyString>>>,
    field_key_index: Option<HashMap<usize, usize>>,
    max_field_name_chars: usize,
    row_rules: Vec<RowRule>,
}

#[pymethods]
impl NativeSchema {
    #[new]
    #[pyo3(signature = (fields, storage=None, scalar_rules=None))]
    fn new(
        py: Python<'_>,
        fields: Vec<NativeFieldDeclaration>,
        storage: Option<Vec<NativeStorageDeclaration>>,
        scalar_rules: Option<&Bound<'_, PyList>>,
    ) -> PyResult<Self> {
        let mut compiled = Vec::new();
        compiled
            .try_reserve_exact(fields.len())
            .map_err(|_| PyMemoryError::new_err("could not allocate compiled schema fields"))?;
        let mut field_keys = Vec::new();
        field_keys
            .try_reserve_exact(fields.len())
            .map_err(|_| PyMemoryError::new_err("could not reserve compiled field keys"))?;
        for (key, primitive_name, nullable, lower, upper, rules) in fields {
            let name = key
                .bind(py)
                .as_any()
                .cast_exact::<PyString>()
                .map_err(|_| PyValueError::new_err("field name must be an exact str"))?
                .to_str()?
                .to_owned();
            // Retain the immutable schema's own key object; do not intern any names.
            field_keys.push(key);
            let primitive = PrimitiveType::parse(&primitive_name).map_err(PyValueError::new_err)?;
            let lower = parse_bound(lower, primitive)?;
            let upper = parse_bound(upper, primitive)?;
            let mut compiled_rules = FieldRules::default();
            for (kind, value) in rules {
                let parsed = parse_rule_value(&value, primitive)?;
                let target = match kind.as_str() {
                    "eq" => &mut compiled_rules.equal,
                    "ne" => &mut compiled_rules.not_equal,
                    "multiple_of" => &mut compiled_rules.multiple_of,
                    _ => return Err(PyValueError::new_err("unknown numeric constraint")),
                };
                if target.replace(parsed).is_some() {
                    return Err(PyValueError::new_err(
                        "duplicate compiled numeric constraint",
                    ));
                }
            }
            compiled.push(FieldSpec {
                name,
                primitive,
                nullable,
                lower,
                upper,
                rules: compiled_rules,
            });
        }
        let storage = storage
            .unwrap_or_default()
            .into_iter()
            .map(|layout| {
                let Some((kind, width)) = layout else {
                    return Ok(ArrowStorage::Flat);
                };
                let width = PrimitiveType::parse(&width).map_err(PyValueError::new_err)?;
                match kind.as_str() {
                    "dictionary" => Ok(ArrowStorage::Dictionary(width)),
                    "run_end" => Ok(ArrowStorage::RunEndEncoded(width)),
                    _ => Err(PyValueError::new_err("unknown Arrow storage marker")),
                }
            })
            .collect::<PyResult<Vec<_>>>()?;
        let mut rules = Vec::new();
        if let Some(scalar_rules) = scalar_rules {
            if scalar_rules.len() != compiled.len() {
                return Err(PyValueError::new_err(
                    "scalar rule count must match declared fields",
                ));
            }
            let mut budget = scalar_declarations::InputBudget::new();
            budget.charge(ScalarRuleDeclaration::table_bytes(scalar_rules.len()))?;
            rules.try_reserve_exact(scalar_rules.len()).map_err(|_| {
                PyMemoryError::new_err("could not reserve scalar rule declarations")
            })?;
            budget.charge(ScalarRuleDeclaration::table_bytes(
                rules.capacity() - scalar_rules.len(),
            ))?;
            for (rule, field) in scalar_rules.iter().zip(&compiled) {
                let declaration = if rule.is_none() {
                    None
                } else {
                    Some(scalar_declarations::parse(
                        rule.cast_exact::<PyDict>()?,
                        field.primitive,
                        &mut budget,
                    )?)
                };
                rules.push(declaration);
            }
        }
        let schema = CompiledSchema::with_scalar_rules(compiled, storage, rules)
            .map_err(PyValueError::new_err)?;
        let mut row_rules = Vec::new();
        row_rules
            .try_reserve_exact(schema.fields().len())
            .map_err(|_| PyMemoryError::new_err("could not reserve compiled row rules"))?;
        row_rules.extend(
            schema
                .prepared_rules()
                .iter()
                .enumerate()
                .map(|(index, &rule)| RowRule::prepare(rule, schema.scalar_rules(index).is_some())),
        );
        // The map contains addresses of owned schema keys only, never caller
        // keys. Equality with a live schema object proves exact string identity.
        let field_key_index = if field_keys.len() > 8 {
            let mut index = HashMap::new();
            index.try_reserve(field_keys.len()).map_err(|_| {
                PyMemoryError::new_err("could not reserve compiled key identity lookup")
            })?;
            for (i, key) in field_keys.iter().enumerate() {
                index.insert(key.as_ptr() as usize, i);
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
        // Most schemas can reuse their immutable Python field keys verbatim.
        // Only schemas with long names need a separate bounded display table.
        let bounded_report_names = if schema.fields().iter().any(|field| field.name.len() > 256) {
            let mut names = Vec::new();
            names
                .try_reserve_exact(field_keys.len())
                .map_err(|_| PyMemoryError::new_err("could not reserve report field names"))?;
            for (field, key) in schema.fields().iter().zip(&field_keys) {
                let name = if field.name.len() <= 256 {
                    key.clone_ref(py)
                } else {
                    let bounded = licanius_core::BoundedText::<256>::new(&field.name);
                    PyString::new(py, bounded.as_str()).unbind()
                };
                names.push(name);
            }
            Some(names)
        } else {
            None
        };
        Ok(Self {
            schema,
            import_schema: OnceLock::new(),
            field_keys,
            bounded_report_names,
            row_rules,
            field_key_index,
            max_field_name_chars,
        })
    }

    #[getter]
    fn prepared_scalar_bytes(&self) -> usize {
        self.schema.prepared_scalar_bytes()
    }

    #[pyo3(signature = (max_errors=100, mode="arrow", workers=1, summarize=false))]
    fn estimate_workspace(
        &self,
        max_errors: usize,
        mode: &str,
        workers: usize,
        summarize: bool,
    ) -> PyResult<Py<PyDict>> {
        validate_count(max_errors)?;
        if mode != "arrow" && workers != 1 {
            return Err(NativeInvalidOptionError::new_err(
                "row modes require workers=1",
            ));
        }
        enum Estimate {
            Arrow(WorkspacePlan),
            Rows(RowWorkspaceLayout),
        }
        let estimate = match mode {
            "arrow" => Estimate::Arrow(
                WorkspacePlan::with_deferred_schema_issues(
                    &self.schema,
                    max_errors,
                    workers,
                    summarize,
                )
                .map_err(invalid_option)?,
            ),
            "rows" | "rows_coerce" | "rows_output" => {
                let mode = if mode == "rows_output" {
                    RowWorkspaceMode::Normalize
                } else {
                    RowWorkspaceMode::Report
                };
                Estimate::Rows(
                    RowWorkspaceLayout::new(&self.schema, max_errors, mode, summarize)
                        .map_err(invalid_option)?,
                )
            }
            "json" | "json_coerce" | "json_output" => {
                let output = mode == "json_output";
                let estimate = json::estimate_workspace(&self.schema, max_errors, output)?;
                let required = estimate.total().ok_or_else(|| {
                    NativeMemoryBudgetError::new_err("managed JSON workspace size overflow")
                })?;
                return Python::attach(|py| {
                    let output_data = PyDict::new(py);
                    output_data.set_item("required_bytes", required)?;
                    output_data.set_item("report_bytes", estimate.report)?;
                    output_data.set_item("field_view_bytes", estimate.field_view)?;
                    output_data.set_item("sample_bytes", estimate.sample)?;
                    output_data.set_item("extra_sample_bytes", estimate.extra_samples)?;
                    output_data.set_item("conversion_bytes", estimate.conversion)?;
                    output_data.set_item("schema_bytes", 0)?;
                    output_data.set_item("summary_bytes", 0)?;
                    output_data.set_item("text_scratch_bytes", estimate.text_scratch)?;
                    output_data.set_item("json_string_scratch_bytes", estimate.json_string)?;
                    output_data.set_item("json_duplicate_key_bytes", estimate.json_keys)?;
                    output_data.set_item("json_parser_state_bytes", estimate.json_state)?;
                    output_data.set_item("effective_workers_upper_bound", 1)?;
                    output_data.set_item("estimate", "exact_for_reserved_json_vectors")?;
                    output_data.set_item("mode", mode)?;
                    Ok(output_data.into())
                });
            }
            _ => {
                return Err(NativeInvalidOptionError::new_err(
                    "mode must be arrow, rows, rows_coerce, or rows_output",
                ));
            }
        };
        Python::attach(|py| {
            let output = PyDict::new(py);
            match estimate {
                Estimate::Arrow(plan) => {
                    output.set_item("required_bytes", plan.required_bytes)?;
                    output.set_item("report_bytes", plan.report_bytes)?;
                    output.set_item("field_view_bytes", plan.field_view_bytes)?;
                    output.set_item("report_fill_bytes", plan.report_fill_bytes)?;
                    output.set_item("sample_bytes", plan.sample_bytes)?;
                    output.set_item("extra_sample_bytes", 0)?;
                    output.set_item("conversion_bytes", 0)?;
                    output.set_item("schema_bytes", plan.schema_bytes)?;
                    output.set_item("dictionary_cache_bytes", plan.dictionary_cache_bytes)?;
                    output.set_item("text_scratch_bytes", plan.pattern_bytes)?;
                    output.set_item("summary_bytes", plan.summary_bytes)?;
                    output.set_item("partition_bytes", plan.partition_bytes)?;
                    output.set_item("scheduler_bytes", plan.scheduler_bytes)?;
                    output.set_item(
                        "effective_workers_upper_bound",
                        plan.effective_workers_upper_bound,
                    )?;
                    output.set_item(
                        "estimate",
                        if plan.effective_workers_upper_bound > 1 {
                            "conservative_for_requested_workers"
                        } else {
                            "exact_for_matching_declared_schemas"
                        },
                    )?;
                }
                Estimate::Rows(layout) => {
                    output.set_item("required_bytes", layout.required_bytes)?;
                    output.set_item("report_bytes", layout.report_bytes)?;
                    output.set_item("field_view_bytes", layout.field_slot_bytes)?;
                    output.set_item("sample_bytes", layout.sample_bytes)?;
                    output.set_item("extra_sample_bytes", layout.extra_sample_bytes)?;
                    output.set_item("conversion_bytes", layout.conversion_bytes)?;
                    output.set_item("schema_bytes", 0)?;
                    output.set_item("summary_bytes", layout.summary_bytes)?;
                    output.set_item("text_scratch_bytes", layout.text_scratch_bytes)?;
                    output.set_item("effective_workers_upper_bound", 1)?;
                    output.set_item("estimate", "exact_for_reserved_rust_vectors")?;
                }
            }
            output.set_item("mode", mode)?;
            Ok(output.into())
        })
    }

    #[pyo3(signature = (source, *, max_errors=100, memory_budget=64 * 1024 * 1024, max_batches=None, workers=1, summarize=false))]
    fn validate_many(
        &self,
        source: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_batches: Option<usize>,
        workers: usize,
        summarize: bool,
    ) -> PyResult<Py<PyDict>> {
        arrow::validate_many(
            &self.schema,
            &self.import_schema,
            self.bounded_report_names
                .as_deref()
                .unwrap_or(&self.field_keys),
            source,
            arrow::ArrowRequest {
                metadata: arrow::SchemaRequest {
                    max_errors,
                    memory_budget,
                },
                max_batches,
                workers,
                summarize,
            },
        )
    }

    #[pyo3(signature = (rows, *, max_errors=100, memory_budget=64 * 1024 * 1024, max_rows=None, coerce=false, summarize=false))]
    fn validate_rows(
        &self,
        rows: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
        coerce: bool,
        summarize: bool,
    ) -> PyResult<Py<PyDict>> {
        validate_count(max_errors)?;
        rows::validate(
            RowInput::Many { rows, max_rows },
            self.row_config(max_errors, memory_budget, summarize),
            coerce,
        )
    }

    #[pyo3(signature = (row, *, max_errors=100, memory_budget=64 * 1024 * 1024, coerce=false, summarize=false))]
    fn validate_row(
        &self,
        row: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        coerce: bool,
        summarize: bool,
    ) -> PyResult<Py<PyDict>> {
        validate_count(max_errors)?;
        rows::validate(
            RowInput::Single(row),
            self.row_config(max_errors, memory_budget, summarize),
            coerce,
        )
    }

    #[pyo3(signature = (rows, *, max_errors=100, memory_budget=64 * 1024 * 1024, max_rows=None, summarize=false))]
    fn coerce_rows(
        &self,
        rows: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
        summarize: bool,
    ) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
        validate_count(max_errors)?;
        let rows = rows.cast_exact::<PyList>().map_err(|_| {
            NativeUnsupportedInputError::new_err(
                "coerce_rows requires an exact list of dictionaries",
            )
        })?;
        rows::normalize(
            rows,
            max_rows,
            self.row_config(max_errors, memory_budget, summarize),
        )
    }

    #[pyo3(signature = (source, *, max_errors=100, memory_budget=64 * 1024 * 1024, max_rows=None, coerce=false))]
    fn validate_json(
        &self,
        source: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
        coerce: bool,
    ) -> PyResult<Py<PyDict>> {
        validate_count(max_errors)?;
        json::validate(
            &self.schema,
            &self.field_keys,
            source,
            json::JsonOptions {
                max_errors,
                memory_budget,
                max_rows,
                coerce,
                output: false,
            },
        )
        .map(|(report, _)| report)
    }

    #[pyo3(signature = (source, *, max_errors=100, memory_budget=64 * 1024 * 1024, max_rows=None))]
    fn coerce_json(
        &self,
        source: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
    ) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
        validate_count(max_errors)?;
        json::validate(
            &self.schema,
            &self.field_keys,
            source,
            json::JsonOptions {
                max_errors,
                memory_budget,
                max_rows,
                coerce: true,
                output: true,
            },
        )
    }

    #[pyo3(signature = (metadata, *, max_errors=100, memory_budget=64 * 1024 * 1024))]
    fn check_schema(
        &self,
        metadata: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
    ) -> PyResult<Py<PyDict>> {
        arrow::check_schema(
            &self.schema,
            metadata,
            arrow::SchemaRequest {
                max_errors,
                memory_budget,
            },
        )
    }
}

impl NativeSchema {
    fn row_config(
        &self,
        max_errors: usize,
        memory_budget: usize,
        summarize: bool,
    ) -> RowValidationConfig<'_> {
        RowValidationConfig {
            schema: &self.schema,
            field_keys: &self.field_keys,
            field_key_index: &self.field_key_index,
            max_field_name_chars: self.max_field_name_chars,
            row_rules: &self.row_rules,
            max_errors,
            memory_budget,
            summarize,
        }
    }
}

fn validate_count(count: usize) -> PyResult<()> {
    if count > u32::MAX as usize {
        return Err(NativeInvalidOptionError::new_err(
            "max_errors exceeds the supported u32 field and sample domain",
        ));
    }
    Ok(())
}

fn parse_bound(
    bound: Option<(String, bool)>,
    primitive: PrimitiveType,
) -> PyResult<Option<NumericBound>> {
    let Some((value, inclusive)) = bound else {
        return Ok(None);
    };
    let parsed =
        match primitive {
            PrimitiveType::UInt8
            | PrimitiveType::UInt16
            | PrimitiveType::UInt32
            | PrimitiveType::UInt64 => BoundValue::Integer(
                value
                    .parse::<u64>()
                    .map_err(|_| PyValueError::new_err("integer bound is outside UInt64 domain"))?,
            ),
            PrimitiveType::Int8
            | PrimitiveType::Int16
            | PrimitiveType::Int32
            | PrimitiveType::Int64 => BoundValue::Signed(value.parse::<i64>().map_err(|_| {
                PyValueError::new_err("signed integer bound is outside Int64 domain")
            })?),
            PrimitiveType::Float32 | PrimitiveType::Float64 => BoundValue::Float(
                value
                    .parse::<f64>()
                    .map_err(|_| PyValueError::new_err("invalid Float64 bound"))?,
            ),
            PrimitiveType::Bool => {
                return Err(PyValueError::new_err(
                    "Bool fields do not accept numeric bounds",
                ));
            }
            _ => {
                return Err(PyValueError::new_err(
                    "variable-width scalars do not accept numeric bounds",
                ));
            }
        };
    Ok(Some(NumericBound {
        value: parsed,
        inclusive,
    }))
}

fn parse_rule_value(value: &str, primitive: PrimitiveType) -> PyResult<BoundValue> {
    match primitive {
        PrimitiveType::UInt8
        | PrimitiveType::UInt16
        | PrimitiveType::UInt32
        | PrimitiveType::UInt64 => value
            .parse::<u64>()
            .map(BoundValue::Integer)
            .map_err(|_| PyValueError::new_err("invalid unsigned numeric constraint")),
        PrimitiveType::Int8
        | PrimitiveType::Int16
        | PrimitiveType::Int32
        | PrimitiveType::Int64 => value
            .parse::<i64>()
            .map(BoundValue::Signed)
            .map_err(|_| PyValueError::new_err("invalid signed numeric constraint")),
        PrimitiveType::Float32 | PrimitiveType::Float64 => value
            .parse::<f64>()
            .map(BoundValue::Float)
            .map_err(|_| PyValueError::new_err("invalid floating numeric constraint")),
        PrimitiveType::Bool => match value {
            "true" => Ok(BoundValue::Boolean(true)),
            "false" => Ok(BoundValue::Boolean(false)),
            _ => Err(PyValueError::new_err(
                "Bool Eq/Ne constraints require true or false",
            )),
        },
        _ => Err(PyValueError::new_err(
            "variable-width scalars do not accept numeric rules",
        )),
    }
}

#[pymodule]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<NativeSchema>()?;
    module.add(
        "NativeInvalidOptionError",
        module.py().get_type::<NativeInvalidOptionError>(),
    )?;
    module.add(
        "NativeMemoryBudgetError",
        module.py().get_type::<NativeMemoryBudgetError>(),
    )?;
    module.add(
        "NativeUnsupportedInputError",
        module.py().get_type::<NativeUnsupportedInputError>(),
    )?;
    module.add(
        "NativeSchemaMismatchError",
        module.py().get_type::<NativeSchemaMismatchError>(),
    )?;
    module.add(
        "NativeProducerError",
        module.py().get_type::<NativeProducerError>(),
    )?;
    module.add(
        "NativeCountOverflowError",
        module.py().get_type::<NativeCountOverflowError>(),
    )?;
    module.add(
        "NativeLimitExceededError",
        module.py().get_type::<NativeLimitExceededError>(),
    )?;
    module.add(
        "NativeSchemaError",
        module.py().get_type::<NativeSchemaError>(),
    )?;
    module.add(
        "NativeJsonDocumentError",
        module.py().get_type::<NativeJsonDocumentError>(),
    )?;
    module.add("SAMPLE_BYTES", licanius_core::SAMPLE_BYTES)?;
    module.add("REPORT_FIXED_BYTES", licanius_core::REPORT_FIXED_BYTES)?;
    module.add("FIELD_VIEW_BYTES", licanius_core::FIELD_VIEW_BYTES)?;
    Ok(())
}
