//! Thin PyO3 adapter. All C Data ownership transitions live in this crate.
use licanius_core::{
    Bound as NumericBound, BoundValue, CompiledSchema, FieldRules, FieldSpec, PrimitiveType,
    SchemaComparisonError, WorkspacePlan,
};
use pyo3::create_exception;
use pyo3::exceptions::{PyException, PyMemoryError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyList, PyString};
use std::collections::HashMap;

mod arrow;
mod protocol;
mod reports;
mod rows;

use rows::{RowRule, RowValidationConfig, RowWorkspaceLayout, run_row_validation};

create_exception!(_native, NativeInvalidOptionError, PyValueError);
create_exception!(_native, NativeMemoryBudgetError, PyException);
create_exception!(_native, NativeUnsupportedInputError, PyException);
create_exception!(_native, NativeSchemaMismatchError, PyException);
create_exception!(_native, NativeProducerError, PyException);
create_exception!(_native, NativeCountOverflowError, PyException);
create_exception!(_native, NativeLimitExceededError, PyException);

type BoundDeclaration = Option<(String, bool)>;
type NativeRuleDeclaration = (String, String);
type NativeFieldDeclaration = (
    Py<PyString>,
    String,
    bool,
    BoundDeclaration,
    BoundDeclaration,
    Vec<NativeRuleDeclaration>,
);
type NativeFieldDescriptor = (
    String,
    String,
    bool,
    BoundDeclaration,
    BoundDeclaration,
    Vec<NativeRuleDeclaration>,
);

#[pyclass(module = "licanius._native", frozen)]
struct NativeSchema {
    schema: CompiledSchema,
    field_keys: Vec<Py<PyString>>,
    field_key_index: Option<HashMap<usize, usize>>,
    max_field_name_chars: usize,
    row_rules: Vec<RowRule>,
}

#[pymethods]
impl NativeSchema {
    #[new]
    fn new(py: Python<'_>, fields: Vec<NativeFieldDeclaration>) -> PyResult<Self> {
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
        let schema = CompiledSchema::new(compiled).map_err(PyValueError::new_err)?;
        let mut row_rules = Vec::new();
        row_rules
            .try_reserve_exact(schema.fields().len())
            .map_err(|_| PyMemoryError::new_err("could not reserve compiled row rules"))?;
        for field in schema.fields() {
            row_rules.push(RowRule::compile(field));
        }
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
        Ok(Self {
            schema,
            field_keys,
            row_rules,
            field_key_index,
            max_field_name_chars,
        })
    }

    fn field_descriptors(&self) -> Vec<NativeFieldDescriptor> {
        self.schema
            .fields()
            .iter()
            .map(|field| {
                let encode = |bound: Option<NumericBound>| {
                    bound.map(|bound| {
                        let value = match bound.value {
                            BoundValue::Integer(v) => v.to_string(),
                            BoundValue::Signed(v) => v.to_string(),
                            BoundValue::Float(v) => v.to_string(),
                            BoundValue::Boolean(v) => v.to_string(),
                        };
                        (value, bound.inclusive)
                    })
                };
                let rules = [
                    ("eq", field.rules.equal),
                    ("ne", field.rules.not_equal),
                    ("multiple_of", field.rules.multiple_of),
                ]
                .into_iter()
                .filter_map(|(kind, value)| {
                    value.map(|value| {
                        let value = match value {
                            BoundValue::Integer(v) => v.to_string(),
                            BoundValue::Signed(v) => v.to_string(),
                            BoundValue::Float(v) => v.to_string(),
                            BoundValue::Boolean(v) => v.to_string(),
                        };
                        (kind.to_string(), value)
                    })
                })
                .collect();
                (
                    field.name.clone(),
                    format!("{:?}", field.primitive),
                    field.nullable,
                    encode(field.lower),
                    encode(field.upper),
                    rules,
                )
            })
            .collect()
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
        let row_layout = match mode {
            "arrow" => None,
            "rows" | "rows_coerce" => Some(
                RowWorkspaceLayout::new(self.schema.fields().len(), max_errors, false, summarize)
                    .map_err(NativeInvalidOptionError::new_err)?,
            ),
            "rows_output" => Some(
                RowWorkspaceLayout::new(self.schema.fields().len(), max_errors, true, summarize)
                    .map_err(NativeInvalidOptionError::new_err)?,
            ),
            _ => {
                return Err(NativeInvalidOptionError::new_err(
                    "mode must be arrow, rows, rows_coerce, or rows_output",
                ));
            }
        };
        let arrow_plan = if row_layout.is_none() {
            Some(
                WorkspacePlan::new(self.schema.fields().len(), max_errors, workers, summarize)
                    .map_err(NativeInvalidOptionError::new_err)?,
            )
        } else {
            None
        };
        Python::attach(|py| {
            let output = PyDict::new(py);
            if let Some(plan) = arrow_plan {
                output.set_item("required_bytes", plan.required_bytes)?;
                output.set_item("report_bytes", plan.report_bytes)?;
                output.set_item("field_view_bytes", plan.field_view_bytes)?;
                output.set_item("sample_bytes", plan.sample_bytes)?;
                output.set_item("extra_sample_bytes", 0)?;
                output.set_item("conversion_bytes", 0)?;
                output.set_item("schema_bytes", plan.schema_bytes)?;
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
            } else if let Some(layout) = row_layout {
                output.set_item("required_bytes", layout.required_bytes)?;
                output.set_item("report_bytes", layout.report_bytes)?;
                output.set_item("field_view_bytes", layout.field_slot_bytes)?;
                output.set_item("sample_bytes", layout.sample_bytes)?;
                output.set_item("extra_sample_bytes", layout.extra_sample_bytes)?;
                output.set_item("conversion_bytes", layout.conversion_bytes)?;
                output.set_item("schema_bytes", 0)?;
                output.set_item("summary_bytes", layout.summary_bytes)?;
                output.set_item("effective_workers_upper_bound", 1)?;
                output.set_item("estimate", "exact_for_reserved_rust_vectors")?;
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
            source,
            max_errors,
            memory_budget,
            max_batches,
            workers,
            summarize,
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
        let py = rows.py();
        validate_count(max_errors)?;
        let (report, _) = run_row_validation(
            rows,
            RowValidationConfig {
                py,
                schema: &self.schema,
                field_keys: &self.field_keys,
                field_key_index: &self.field_key_index,
                max_field_name_chars: self.max_field_name_chars,
                row_rules: &self.row_rules,
                max_errors,
                memory_budget,
                max_rows,
                coerce,
                build_output: false,
                single: false,
                summarize,
            },
        )?;
        Ok(report)
    }

    #[pyo3(signature = (row, *, max_errors=100, memory_budget=64 * 1024 * 1024, coerce=false, summarize=false))]
    fn validate_row(
        &self,
        py: Python<'_>,
        row: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        coerce: bool,
        summarize: bool,
    ) -> PyResult<Py<PyDict>> {
        validate_count(max_errors)?;
        let (report, _) = run_row_validation(
            row,
            RowValidationConfig {
                py,
                schema: &self.schema,
                field_keys: &self.field_keys,
                field_key_index: &self.field_key_index,
                max_field_name_chars: self.max_field_name_chars,
                row_rules: &self.row_rules,
                max_errors,
                memory_budget,
                max_rows: Some(1),
                coerce,
                build_output: false,
                single: true,
                summarize,
            },
        )?;
        Ok(report)
    }

    #[pyo3(signature = (rows, *, max_errors=100, memory_budget=64 * 1024 * 1024, max_rows=None, summarize=false))]
    fn coerce_rows(
        &self,
        py: Python<'_>,
        rows: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
        summarize: bool,
    ) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
        validate_count(max_errors)?;
        run_row_validation(
            rows,
            RowValidationConfig {
                py,
                schema: &self.schema,
                field_keys: &self.field_keys,
                field_key_index: &self.field_key_index,
                max_field_name_chars: self.max_field_name_chars,
                row_rules: &self.row_rules,
                max_errors,
                memory_budget,
                max_rows,
                coerce: true,
                build_output: true,
                single: false,
                summarize,
            },
        )
    }

    #[pyo3(signature = (metadata, *, max_errors=100, memory_budget=64 * 1024 * 1024))]
    fn check_schema(
        &self,
        py: Python<'_>,
        metadata: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
    ) -> PyResult<Py<PyDict>> {
        arrow::check_schema(&self.schema, py, metadata, max_errors, memory_budget)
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
    }
}

fn memory_budget_error(py: Python<'_>, required: usize, budget: usize) -> PyErr {
    let error = NativeMemoryBudgetError::new_err(format!(
        "managed workspace requires {required} bytes; budget is {budget} bytes"
    ));
    let _ = error.value(py).setattr("required_bytes", required);
    let _ = error.value(py).setattr("budget_bytes", budget);
    error
}

fn map_schema_error(py: Python<'_>, error: SchemaComparisonError) -> PyErr {
    match error {
        SchemaComparisonError::Core(error) => map_core_error(error),
        SchemaComparisonError::MemoryBudget {
            required_bytes,
            budget_bytes,
        } => memory_budget_error(py, required_bytes, budget_bytes),
    }
}

fn map_core_error(error: String) -> PyErr {
    if error.contains("count overflow") || error.contains("issue count overflow") {
        NativeCountOverflowError::new_err(error)
    } else if error.contains("workspace") || error.contains("capacity") || error.contains("reserve")
    {
        NativeMemoryBudgetError::new_err(error)
    } else {
        NativeProducerError::new_err(error)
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
    module.add("SAMPLE_BYTES", licanius_core::SAMPLE_BYTES)?;
    module.add("REPORT_FIXED_BYTES", licanius_core::REPORT_FIXED_BYTES)?;
    module.add("FIELD_VIEW_BYTES", licanius_core::FIELD_VIEW_BYTES)?;
    Ok(())
}
