//! Thin PyO3 adapter. All C Data ownership transitions live in this crate.
use arrow_array::ffi::{FFI_ArrowArray, FFI_ArrowSchema, from_ffi_and_data_type};
use arrow_array::ffi_stream::FFI_ArrowArrayStream;
use arrow_array::{Array, RecordBatch, RecordBatchOptions, StructArray};
use arrow_schema::{DataType, Schema};
use licanius_core::{
    ArrowExecution, Bound as NumericBound, BoundValue, BoundedText, CompiledSchema, ErrorCode,
    FailureCounts, FieldRules, FieldSpec, PrimitiveType, ScalarValue, SchemaBudget,
    SchemaComparisonError, SchemaPlan, WorkspacePlan, check_scalar, compare_schema,
    reserve_schema_issues,
};
use pyo3::create_exception;
use pyo3::exceptions::{PyAttributeError, PyException, PyMemoryError, PyTypeError, PyValueError};
use pyo3::ffi;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{
    PyAny, PyBool, PyBoolMethods, PyBytes, PyCapsule, PyDict, PyFloat, PyFloatMethods, PyInt,
    PyIterator, PyList, PySlice, PyString, PyTuple, PyType,
};
use std::collections::HashMap;
use std::mem::size_of;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::Arc;

mod arrow_metadata;
mod arrow_stream;
use arrow_metadata::import_record_schema;
use arrow_stream::RecordStream;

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

#[derive(Clone)]
struct RowIssue {
    row: u64,
    field_index: Option<u32>,
    extra_name: Option<u32>,
    code: ErrorCode,
}

struct RowCounters {
    rows_examined: u64,
    error_count: u64,
}

struct RowWorkspace {
    counters: RowCounters,
    summary: Option<FailureCounts>,
    samples: Vec<RowIssue>,
    extras: Vec<RowIssue>,
    codes: Vec<Option<ErrorCode>>,
    extra_names: Vec<BoundedText<256>>,
    conversions: Vec<Option<ScalarValue>>,
    managed_bytes: usize,
    max_errors: usize,
    wide_key_reuse: bool,
}

#[derive(Clone, Copy)]
struct RowValidationConfig<'a, 'py> {
    py: Python<'py>,
    schema: &'a CompiledSchema,
    field_keys: &'a [Py<PyString>],
    field_key_index: &'a Option<HashMap<usize, usize>>,
    max_field_name_chars: usize,
    row_rules: &'a [RowRule],
    max_errors: usize,
    memory_budget: usize,
    max_rows: Option<usize>,
    coerce: bool,
    build_output: bool,
    single: bool,
    summarize: bool,
}

impl RowWorkspace {
    fn try_new(
        field_count: usize,
        max_errors: usize,
        output: bool,
        summarize: bool,
    ) -> Result<Self, String> {
        let mut samples = Vec::new();
        samples
            .try_reserve_exact(max_errors)
            .map_err(|_| "could not reserve row error samples".to_string())?;
        let mut extras = Vec::new();
        extras
            .try_reserve_exact(max_errors)
            .map_err(|_| "could not reserve row extra-key samples".to_string())?;
        let mut codes = Vec::new();
        codes
            .try_reserve_exact(field_count)
            .map_err(|_| "could not reserve row field slots".to_string())?;
        codes.resize(field_count, Some(ErrorCode::MissingField));
        let mut extra_names = Vec::new();
        extra_names
            .try_reserve_exact(max_errors)
            .map_err(|_| "could not reserve extra-key names".to_string())?;
        let mut conversions = Vec::new();
        if output {
            conversions
                .try_reserve_exact(field_count)
                .map_err(|_| "could not reserve row conversion slots".to_string())?;
            conversions.resize_with(field_count, || None);
        }
        let summary = if summarize {
            Some(FailureCounts::try_new(field_count, true)?)
        } else {
            None
        };
        let managed_bytes = size_of::<Self>()
            .checked_add(
                samples
                    .capacity()
                    .checked_mul(size_of::<RowIssue>())
                    .ok_or_else(|| "workspace size overflow".to_string())?,
            )
            .and_then(|value| {
                value
                    .checked_add(extras.capacity().checked_mul(size_of::<RowIssue>())?)
                    .and_then(|value| {
                        value.checked_add(
                            extra_names
                                .capacity()
                                .checked_mul(size_of::<BoundedText<256>>())?,
                        )
                    })
            })
            .and_then(|value| {
                value.checked_add(
                    codes
                        .capacity()
                        .checked_mul(size_of::<Option<ErrorCode>>())?,
                )
            })
            .and_then(|value| {
                value.checked_add(
                    conversions
                        .capacity()
                        .checked_mul(size_of::<Option<ScalarValue>>())?,
                )
            })
            .and_then(|n| n.checked_add(summary.as_ref().map_or(0, FailureCounts::bytes)))
            .ok_or_else(|| "workspace size overflow".to_string())?;
        Ok(Self {
            counters: RowCounters {
                rows_examined: 0,
                error_count: 0,
            },
            summary,
            samples,
            extras,
            codes,
            extra_names,
            conversions,
            managed_bytes,
            max_errors,
            wide_key_reuse: false,
        })
    }

    fn record(&mut self, issue: RowIssue) -> Result<(), String> {
        self.counters.error_count = self
            .counters
            .error_count
            .checked_add(1)
            .ok_or_else(|| "validation error count overflow".to_string())?;
        if self.samples.len() < self.max_errors {
            self.samples.push(issue);
        }
        Ok(())
    }

    fn clear_row(&mut self, output: bool) {
        self.codes.fill(Some(ErrorCode::MissingField));
        if output {
            self.conversions.fill(None);
        }
        self.extras.clear();
    }

    fn extra_sample(
        &mut self,
        row: u64,
        key: Option<&Bound<'_, PyAny>>,
        py: Python<'_>,
    ) -> PyResult<()> {
        if self.extras.len() >= self.max_errors - self.samples.len() {
            return Ok(());
        }
        let extra_name = key.and_then(|key| bounded_extra_name(py, key)).map(|name| {
            // Only retained or pending extras get a name slot. Together they cannot exceed cap.
            let index = self.extra_names.len() as u32;
            self.extra_names.push(name);
            index
        });
        self.extras.push(RowIssue {
            row,
            field_index: None,
            extra_name,
            code: if key.is_some() {
                ErrorCode::ExtraField
            } else {
                ErrorCode::InvalidKey
            },
        });
        Ok(())
    }
}

#[derive(Clone, Copy)]
struct RowWorkspaceLayout {
    report_bytes: usize,
    field_slot_bytes: usize,
    sample_bytes: usize,
    extra_sample_bytes: usize,
    conversion_bytes: usize,
    summary_bytes: usize,
    required_bytes: usize,
}

impl RowWorkspaceLayout {
    fn new(
        field_count: usize,
        max_errors: usize,
        output: bool,
        summarize: bool,
    ) -> Result<Self, String> {
        let report_bytes = size_of::<RowWorkspace>();
        let field_slot_bytes = field_count
            .checked_mul(size_of::<Option<ErrorCode>>())
            .ok_or_else(|| "workspace size overflow".to_string())?;
        let sample_bytes = max_errors
            .checked_mul(size_of::<RowIssue>())
            .ok_or_else(|| "workspace size overflow".to_string())?;
        let extra_sample_bytes = max_errors
            .checked_mul(size_of::<BoundedText<256>>() + size_of::<RowIssue>())
            .ok_or_else(|| "workspace size overflow".to_string())?;
        let conversion_bytes = if output {
            field_count
                .checked_mul(size_of::<Option<ScalarValue>>())
                .ok_or_else(|| "workspace size overflow".to_string())?
        } else {
            0
        };
        let summary_bytes = if summarize {
            FailureCounts::required_bytes(field_count, true)?
        } else {
            0
        };
        let required_bytes = report_bytes
            .checked_add(field_slot_bytes)
            .and_then(|value| value.checked_add(sample_bytes))
            .and_then(|value| value.checked_add(extra_sample_bytes))
            .and_then(|value| value.checked_add(conversion_bytes))
            .and_then(|value| value.checked_add(summary_bytes))
            .ok_or_else(|| "workspace size overflow".to_string())?;
        Ok(Self {
            report_bytes,
            field_slot_bytes,
            sample_bytes,
            extra_sample_bytes,
            conversion_bytes,
            summary_bytes,
            required_bytes,
        })
    }
}

struct StreamValidationContext<'a> {
    schema: &'a CompiledSchema,
    max_errors: usize,
    max_batches: Option<usize>,
    memory_budget: usize,
    plan: WorkspacePlan,
    schema_plan: SchemaPlan,
    schema_issues: Vec<licanius_core::SchemaIssue>,
}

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
        let py = source.py();
        validate_count(max_errors)?;
        let plan = WorkspacePlan::new(self.schema.fields().len(), max_errors, workers, summarize)
            .map_err(NativeInvalidOptionError::new_err)?;
        if plan.required_bytes > memory_budget {
            return Err(memory_budget_error(py, plan.required_bytes, memory_budget));
        }
        let execution = ArrowExecution::try_new(self.schema.fields().len(), max_errors, plan)
            .map_err(|_| memory_budget_error(py, plan.required_bytes, memory_budget))?;
        let schema_plan =
            SchemaPlan::for_cap(max_errors).map_err(NativeInvalidOptionError::new_err)?;
        let schema_issues = reserve_schema_issues(max_errors)
            .map_err(|_| memory_budget_error(py, plan.required_bytes, memory_budget))?;
        let schema_bytes = schema_plan
            .report_bytes
            .checked_add(
                schema_issues
                    .capacity()
                    .checked_mul(licanius_core::SCHEMA_ISSUE_BYTES)
                    .ok_or_else(|| NativeInvalidOptionError::new_err("workspace size overflow"))?,
            )
            .ok_or_else(|| NativeInvalidOptionError::new_err("workspace size overflow"))?;
        let plan = execution
            .actual_plan(schema_bytes)
            .map_err(NativeInvalidOptionError::new_err)?;
        if plan.required_bytes > memory_budget {
            return Err(memory_budget_error(py, plan.required_bytes, memory_budget));
        }
        let work = AssertUnwindSafe(|| {
            let mut execution = execution;
            let stream = optional_protocol(source, intern!(py, "__arrow_c_stream__"))?;
            if let Some(method) = stream {
                let capsule = method.call0()?;
                validate_stream(
                    py,
                    capsule.as_any(),
                    StreamValidationContext {
                        schema: &self.schema,
                        max_errors,
                        max_batches,
                        memory_budget,
                        plan,
                        schema_plan,
                        schema_issues,
                    },
                    execution,
                )
            } else {
                match optional_protocol(source, intern!(py, "__arrow_c_array__"))? {
                    Some(method) => {
                        let result = method.call0()?;
                        let (schema_capsule, array_capsule) = unpack_capsule_pair(&result)?;
                        let ffi_schema = take_schema_capsule(py, &schema_capsule)?;
                        let arrow_schema = import_record_schema(&ffi_schema, |error| {
                            NativeUnsupportedInputError::new_err(error.to_string())
                        })?;
                        let report = compare_schema(
                            &self.schema,
                            &arrow_schema,
                            max_errors,
                            schema_plan,
                            schema_issues,
                            SchemaBudget {
                                other_bytes: plan.required_bytes - plan.schema_bytes,
                                limit: memory_budget,
                            },
                        )
                        .map_err(|error| map_schema_error(py, error))?;
                        if report.issue_count > 0 {
                            return Err(schema_mismatch(py, report));
                        }
                        if max_batches == Some(0) {
                            return Err(NativeLimitExceededError::new_err(
                                "max_batches exceeded (0)",
                            ));
                        }
                        let batch = import_array(py, &array_capsule, arrow_schema)?;
                        scan_arrow_batch(py, &self.schema, &batch, &mut execution)?;
                        validation_report_to_dict(py, execution.finish(plan), self.schema.fields())
                    }
                    None => Err(NativeUnsupportedInputError::new_err(
                        "source implements neither __arrow_c_stream__ nor __arrow_c_array__",
                    )),
                }
            }
        });
        match catch_unwind(work) {
            Ok(result) => result,
            Err(_) => Err(NativeProducerError::new_err(
                "native validation failed safely after an internal panic",
            )),
        }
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
        validate_count(max_errors)?;
        let plan = SchemaPlan::for_cap(max_errors).map_err(NativeInvalidOptionError::new_err)?;
        if plan.required_bytes > memory_budget {
            return Err(memory_budget_error(py, plan.required_bytes, memory_budget));
        }
        let issues = reserve_schema_issues(max_errors)
            .map_err(|_| memory_budget_error(py, plan.required_bytes, memory_budget))?;
        let actual_required = plan
            .report_bytes
            .checked_add(
                issues
                    .capacity()
                    .checked_mul(licanius_core::SCHEMA_ISSUE_BYTES)
                    .ok_or_else(|| NativeInvalidOptionError::new_err("workspace size overflow"))?,
            )
            .ok_or_else(|| NativeInvalidOptionError::new_err("workspace size overflow"))?;
        if actual_required > memory_budget {
            return Err(memory_budget_error(py, actual_required, memory_budget));
        }
        let method =
            optional_protocol(metadata, intern!(py, "__arrow_c_schema__"))?.ok_or_else(|| {
                NativeUnsupportedInputError::new_err(
                    "metadata does not implement __arrow_c_schema__",
                )
            })?;
        let schema_capsule = method.call0()?;
        let arrow_schema = import_schema_capsule(py, schema_capsule.as_any())?;
        let report = compare_schema(
            &self.schema,
            &arrow_schema,
            max_errors,
            plan,
            issues,
            SchemaBudget {
                other_bytes: 0,
                limit: memory_budget,
            },
        )
        .map_err(|error| map_schema_error(py, error))?;
        schema_report_to_dict(py, report)
    }
}

/// Only a genuinely absent protocol may select another input path. A
/// declared property/descriptor raising AttributeError is still a failure.
fn optional_protocol<'py>(
    source: &Bound<'py, PyAny>,
    name: &Bound<'py, PyString>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    // The getter can add or remove a declaration while it runs.
    let was_declared = arrow_protocol_is_declared(source, name)?;
    match source.getattr(name) {
        Ok(method) => Ok(Some(method)),
        Err(error)
            if !was_declared
                && error.is_instance_of::<PyAttributeError>(source.py())
                && !arrow_protocol_is_declared(source, name)? =>
        {
            Ok(None)
        }
        Err(error) => Err(error),
    }
}

fn arrow_protocol_is_declared(
    source: &Bound<'_, PyAny>,
    name: &Bound<'_, PyString>,
) -> PyResult<bool> {
    if protocol_namespace(&source.get_type(), name)?.is_some() {
        return Ok(true);
    }
    // Ordinary attribute lookup on a class also searches that class's MRO.
    match source.cast::<PyType>() {
        Ok(class) => Ok(protocol_namespace(class, name)?.is_some()),
        Err(_) => Ok(false),
    }
}

fn protocol_namespace<'py>(
    class: &Bound<'py, PyType>,
    name: &Bound<'py, PyString>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    // Bind the built-in getters once. Read the current MRO and namespaces
    // on each lookup so producer mutations are observed without binding
    // their protocol descriptors.
    static TYPE_GETTERS: PyOnceLock<(Py<PyAny>, Py<PyAny>)> = PyOnceLock::new();
    let py = class.py();
    let (get_mro, get_namespace) = TYPE_GETTERS.get_or_try_init(py, || -> PyResult<_> {
        let namespace = py.get_type::<PyType>().getattr("__dict__")?;
        Ok((
            namespace.get_item("__mro__")?.getattr("__get__")?.unbind(),
            namespace.get_item("__dict__")?.getattr("__get__")?.unbind(),
        ))
    })?;
    let mro = get_mro.bind(py).call1((class,))?.cast_into::<PyTuple>()?;
    for base in mro.iter() {
        let namespace = get_namespace.bind(py).call1((base,))?;
        if namespace.contains(name)? {
            return Ok(Some(namespace));
        }
    }
    Ok(None)
}

fn row_iterator<'py>(source: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyIterator>> {
    let unsupported = || NativeUnsupportedInputError::new_err("rows must be iterable");
    let iter_name = intern!(source.py(), "__iter__");
    if let Some(namespace) = protocol_namespace(&source.get_type(), iter_name)? {
        let method = namespace.get_item(iter_name)?;
        if method.is_none() {
            return Err(unsupported());
        }
        // CPython's iterator slot can replace a descriptor binding failure
        // with a generic TypeError. Bind the actual special method just once.
        let py = source.py();
        let descriptor_type = method.get_type();
        // SAFETY: this is a live PyType and a stable ABI slot identifier.
        let slot =
            unsafe { ffi::PyType_GetSlot(descriptor_type.as_type_ptr(), ffi::Py_tp_descr_get) };
        let bound = if slot.is_null() {
            method
        } else {
            // SAFETY: Py_tp_descr_get has the descrgetfunc signature. The
            // descriptor, instance and type stay alive and Python is attached.
            // The slot returns a new reference or NULL with the original error.
            let get: ffi::descrgetfunc = unsafe { std::mem::transmute(slot) };
            let owner = source.get_type();
            unsafe {
                Bound::from_owned_ptr_or_err(
                    py,
                    get(method.as_ptr(), source.as_ptr(), owner.as_ptr()),
                )?
            }
        };
        return bound
            .call0()?
            .cast_into::<PyIterator>()
            .map_err(|_| PyTypeError::new_err("__iter__ returned a non-iterator"));
    }
    match source.try_iter() {
        Err(error) if error.is_instance_of::<PyTypeError>(source.py()) => {
            let getitem_name = intern!(source.py(), "__getitem__");
            if let Some(namespace) = protocol_namespace(&source.get_type(), getitem_name)?
                && !namespace.get_item(getitem_name)?.is_none()
            {
                return Err(error);
            }
            Err(unsupported())
        }
        result => result,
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

/// Prepared range-only rules for canonical Python values. Combined rules and
/// conversions retain the existing general scalar contract. Preparation happens
/// when the exact schema is compiled, never per row.
#[derive(Clone, Copy)]
enum RowRule {
    U8(u8, u8),
    U16(u16, u16),
    U32(u32, u32),
    U64(u64, u64),
    I8(i8, i8),
    I16(i16, i16),
    I32(i32, i32),
    I64(i64, i64),
    F32(f32, f32),
    F64(f64, f64),
    Bool(Option<ErrorCode>, Option<ErrorCode>),
    General,
}

#[inline]
fn range_code<T: PartialOrd>(value: T, lo: T, hi: T) -> Option<ErrorCode> {
    if value < lo {
        Some(ErrorCode::LowerBound)
    } else if value > hi {
        Some(ErrorCode::UpperBound)
    } else {
        None
    }
}

impl RowRule {
    fn compile(field: &FieldSpec) -> Self {
        if field.primitive == PrimitiveType::Bool {
            return Self::Bool(
                check_scalar(field, ScalarValue::Boolean(false)),
                check_scalar(field, ScalarValue::Boolean(true)),
            );
        }
        if field.rules != FieldRules::default() {
            return Self::General;
        }
        macro_rules! integer {
            ($t:ty, $bound:ident, $variant:ident) => {{
                let lo = match field.lower {
                    None => Some(<$t>::MIN),
                    Some(NumericBound {
                        value: BoundValue::$bound(v),
                        inclusive,
                    }) => <$t>::try_from(v)
                        .ok()
                        .and_then(|v| if inclusive { Some(v) } else { v.checked_add(1) }),
                    _ => None,
                };
                let hi = match field.upper {
                    None => Some(<$t>::MAX),
                    Some(NumericBound {
                        value: BoundValue::$bound(v),
                        inclusive,
                    }) => <$t>::try_from(v)
                        .ok()
                        .and_then(|v| if inclusive { Some(v) } else { v.checked_sub(1) }),
                    _ => None,
                };
                match (lo, hi) {
                    (Some(lo), Some(hi)) if lo <= hi => Self::$variant(lo, hi),
                    _ => Self::General,
                }
            }};
        }
        macro_rules! float {
            ($t:ty, $variant:ident) => {{
                // Native compilation canonicalizes floating endpoints to Float.
                // Retain the general checker for any alternate representation.
                let lo = match field.lower {
                    None => Some(<$t>::MIN),
                    Some(NumericBound {
                        value: BoundValue::Float(v),
                        inclusive,
                    }) => {
                        let v = v as $t;
                        Some(if inclusive { v } else { v.next_up() })
                    }
                    _ => None,
                };
                let hi = match field.upper {
                    None => Some(<$t>::MAX),
                    Some(NumericBound {
                        value: BoundValue::Float(v),
                        inclusive,
                    }) => {
                        let v = v as $t;
                        Some(if inclusive { v } else { v.next_down() })
                    }
                    _ => None,
                };
                match (lo, hi) {
                    (Some(lo), Some(hi)) if lo.is_finite() && hi.is_finite() && lo <= hi => {
                        Self::$variant(lo, hi)
                    }
                    _ => Self::General,
                }
            }};
        }
        match field.primitive {
            PrimitiveType::UInt8 => integer!(u8, Integer, U8),
            PrimitiveType::UInt16 => integer!(u16, Integer, U16),
            PrimitiveType::UInt32 => integer!(u32, Integer, U32),
            PrimitiveType::UInt64 => integer!(u64, Integer, U64),
            PrimitiveType::Int8 => integer!(i8, Signed, I8),
            PrimitiveType::Int16 => integer!(i16, Signed, I16),
            PrimitiveType::Int32 => integer!(i32, Signed, I32),
            PrimitiveType::Int64 => integer!(i64, Signed, I64),
            PrimitiveType::Float32 => float!(f32, F32),
            PrimitiveType::Float64 => float!(f64, F64),
            PrimitiveType::Bool => unreachable!("Bool handled above"),
        }
    }

    #[inline]
    fn strict(self, value: &Bound<'_, PyAny>) -> Option<ErrorCode> {
        macro_rules! integer {
            ($t:ty, $lo:ident, $hi:ident) => {{
                if !value.is_exact_instance_of::<PyInt>() {
                    Some(ErrorCode::TypeMismatch)
                } else {
                    match value.extract::<$t>() {
                        Ok(v) => range_code(v, $lo, $hi),
                        Err(_) => Some(ErrorCode::OutOfRange),
                    }
                }
            }};
        }
        match self {
            Self::U8(lo, hi) => integer!(u8, lo, hi),
            Self::U16(lo, hi) => integer!(u16, lo, hi),
            Self::U32(lo, hi) => integer!(u32, lo, hi),
            Self::U64(lo, hi) => integer!(u64, lo, hi),
            Self::I8(lo, hi) => integer!(i8, lo, hi),
            Self::I16(lo, hi) => integer!(i16, lo, hi),
            Self::I32(lo, hi) => integer!(i32, lo, hi),
            Self::I64(lo, hi) => integer!(i64, lo, hi),
            Self::F32(lo, hi) => match value.cast_exact::<PyFloat>() {
                Err(_) => Some(ErrorCode::TypeMismatch),
                Ok(v) => {
                    let v = v.value();
                    if !v.is_finite() {
                        Some(ErrorCode::NonFinite)
                    } else if v.abs() > f32::MAX as f64 {
                        Some(ErrorCode::OutOfRange)
                    } else if (v as f32) as f64 != v {
                        Some(ErrorCode::PrecisionLoss)
                    } else {
                        range_code(v as f32, lo, hi)
                    }
                }
            },
            Self::F64(lo, hi) => match value.cast_exact::<PyFloat>() {
                Err(_) => Some(ErrorCode::TypeMismatch),
                Ok(v) => {
                    let v = v.value();
                    if !v.is_finite() {
                        Some(ErrorCode::NonFinite)
                    } else {
                        range_code(v, lo, hi)
                    }
                }
            },
            Self::Bool(f, t) => match value.cast_exact::<PyBool>() {
                Err(_) => Some(ErrorCode::TypeMismatch),
                Ok(v) => {
                    if v.is_true() {
                        t
                    } else {
                        f
                    }
                }
            },
            Self::General => unreachable!("general path selected by caller"),
        }
    }

    #[inline]
    fn converted(self, scalar: ScalarValue, field: &FieldSpec) -> Option<ErrorCode> {
        macro_rules! integer {
            ($t:ty, $value:ident, $lo:ident, $hi:ident) => {
                match <$t>::try_from($value) {
                    Ok(value) => range_code(value, $lo, $hi),
                    Err(_) => Some(ErrorCode::OutOfRange),
                }
            };
        }
        match (self, scalar) {
            (Self::U8(lo, hi), ScalarValue::Unsigned(v)) => integer!(u8, v, lo, hi),
            (Self::U16(lo, hi), ScalarValue::Unsigned(v)) => integer!(u16, v, lo, hi),
            (Self::U32(lo, hi), ScalarValue::Unsigned(v)) => integer!(u32, v, lo, hi),
            (Self::U64(lo, hi), ScalarValue::Unsigned(v)) => range_code(v, lo, hi),
            (Self::I8(lo, hi), ScalarValue::Signed(v)) => integer!(i8, v, lo, hi),
            (Self::I16(lo, hi), ScalarValue::Signed(v)) => integer!(i16, v, lo, hi),
            (Self::I32(lo, hi), ScalarValue::Signed(v)) => integer!(i32, v, lo, hi),
            (Self::I64(lo, hi), ScalarValue::Signed(v)) => range_code(v, lo, hi),
            // The text/conversion parser already enforces finite, representable floats.
            (Self::F32(lo, hi), ScalarValue::Float(v)) => range_code(v as f32, lo, hi),
            (Self::F64(lo, hi), ScalarValue::Float(v)) => range_code(v, lo, hi),
            (Self::Bool(f, t), ScalarValue::Boolean(v)) => {
                if v {
                    t
                } else {
                    f
                }
            }
            _ => check_scalar(field, scalar),
        }
    }

    #[inline]
    fn validate<const COERCE: bool>(
        self,
        value: &Bound<'_, PyAny>,
        field: &FieldSpec,
    ) -> (Option<ErrorCode>, Option<ScalarValue>) {
        if !matches!(self, Self::General) {
            let code = self.strict(value);
            if !COERCE || code != Some(ErrorCode::TypeMismatch) {
                return (code, None);
            }
        }
        if COERCE && let Ok(string) = value.cast_exact::<PyString>() {
            return match parse_text_string(string, field.primitive) {
                Ok(scalar) => (self.converted(scalar, field), Some(scalar)),
                Err(code) => (Some(code), None),
            };
        }
        match parse_row_scalar(value, field, COERCE) {
            Err(code) => (Some(code), None),
            Ok((scalar, replacement)) => (self.converted(scalar, field), replacement),
        }
    }
}

fn parse_row_scalar(
    value: &Bound<'_, PyAny>,
    field: &FieldSpec,
    coerce: bool,
) -> Result<(ScalarValue, Option<ScalarValue>), ErrorCode> {
    let primitive = field.primitive;
    if primitive == PrimitiveType::Bool {
        if value.is_exact_instance_of::<PyBool>() {
            return value
                .extract::<bool>()
                .map(|value| (ScalarValue::Boolean(value), None))
                .map_err(|_| ErrorCode::TypeMismatch);
        }
        if coerce && value.is_exact_instance_of::<PyString>() {
            let parsed = parse_text_scalar(value, primitive)?;
            return Ok((parsed, Some(parsed)));
        }
        if coerce && value.is_exact_instance_of::<PyInt>() {
            let integer = value.extract::<i64>().map_err(|_| ErrorCode::OutOfRange)?;
            return match integer {
                0 => Ok((
                    ScalarValue::Boolean(false),
                    Some(ScalarValue::Boolean(false)),
                )),
                1 => Ok((ScalarValue::Boolean(true), Some(ScalarValue::Boolean(true)))),
                _ => Err(ErrorCode::OutOfRange),
            };
        }
        return Err(ErrorCode::TypeMismatch);
    }

    if primitive.supports_integer() {
        if value.is_exact_instance_of::<PyInt>() {
            let parsed = if primitive.supports_unsigned() {
                ScalarValue::Unsigned(value.extract::<u64>().map_err(|_| ErrorCode::OutOfRange)?)
            } else {
                ScalarValue::Signed(value.extract::<i64>().map_err(|_| ErrorCode::OutOfRange)?)
            };
            return Ok((parsed, None));
        }
        if coerce && value.is_exact_instance_of::<PyString>() {
            let parsed = parse_text_scalar(value, primitive)?;
            return Ok((parsed, Some(parsed)));
        }
        if coerce && value.is_exact_instance_of::<PyFloat>() {
            let number = value
                .extract::<f64>()
                .map_err(|_| ErrorCode::TypeMismatch)?;
            if !number.is_finite() {
                return Err(ErrorCode::NonFinite);
            }
            let parsed = float_to_integer(number, primitive)?;
            return Ok((parsed, Some(parsed)));
        }
        return Err(ErrorCode::TypeMismatch);
    }

    if value.is_exact_instance_of::<PyFloat>() {
        let number = value
            .extract::<f64>()
            .map_err(|_| ErrorCode::TypeMismatch)?;
        if !number.is_finite() {
            return Err(ErrorCode::NonFinite);
        }
        let parsed = float_for_target(number, primitive)?;
        return Ok((parsed, None));
    }
    if coerce && value.is_exact_instance_of::<PyString>() {
        let parsed = parse_text_scalar(value, primitive)?;
        return Ok((parsed, Some(parsed)));
    }
    if coerce && value.is_exact_instance_of::<PyInt>() {
        let number = if let Ok(signed) = value.extract::<i64>() {
            let converted = signed as f64;
            if converted as i128 != signed as i128 {
                return Err(ErrorCode::PrecisionLoss);
            }
            converted
        } else if let Ok(unsigned) = value.extract::<u64>() {
            let converted = unsigned as f64;
            if converted as u128 != unsigned as u128 {
                return Err(ErrorCode::PrecisionLoss);
            }
            converted
        } else {
            return Err(ErrorCode::OutOfRange);
        };
        let parsed = float_for_target(number, primitive)?;
        return Ok((parsed, Some(parsed)));
    }
    Err(ErrorCode::TypeMismatch)
}

trait PrimitiveTypeExt {
    fn supports_integer(self) -> bool;
    fn supports_unsigned(self) -> bool;
}

impl PrimitiveTypeExt for PrimitiveType {
    fn supports_integer(self) -> bool {
        matches!(
            self,
            PrimitiveType::UInt8
                | PrimitiveType::UInt16
                | PrimitiveType::UInt32
                | PrimitiveType::UInt64
                | PrimitiveType::Int8
                | PrimitiveType::Int16
                | PrimitiveType::Int32
                | PrimitiveType::Int64
        )
    }

    fn supports_unsigned(self) -> bool {
        matches!(
            self,
            PrimitiveType::UInt8
                | PrimitiveType::UInt16
                | PrimitiveType::UInt32
                | PrimitiveType::UInt64
        )
    }
}

fn float_for_target(value: f64, primitive: PrimitiveType) -> Result<ScalarValue, ErrorCode> {
    if !value.is_finite() {
        return Err(ErrorCode::NonFinite);
    }
    if primitive == PrimitiveType::Float64 {
        return Ok(ScalarValue::Float(value));
    }
    if value.abs() > f32::MAX as f64 {
        return Err(ErrorCode::OutOfRange);
    }
    let narrowed = value as f32;
    if narrowed as f64 != value
        || (value == 0.0 && narrowed.is_sign_negative() != value.is_sign_negative())
    {
        return Err(ErrorCode::PrecisionLoss);
    }
    Ok(ScalarValue::Float(narrowed as f64))
}

fn float_to_integer(value: f64, primitive: PrimitiveType) -> Result<ScalarValue, ErrorCode> {
    // Narrow integer maxima are exactly representable in binary64. For the
    // 64-bit domains, the upper-exclusive power of two is exact instead.
    let in_range = match primitive {
        PrimitiveType::UInt8 => (0.0..=u8::MAX as f64).contains(&value),
        PrimitiveType::UInt16 => (0.0..=u16::MAX as f64).contains(&value),
        PrimitiveType::UInt32 => (0.0..=u32::MAX as f64).contains(&value),
        PrimitiveType::UInt64 => (0.0..18_446_744_073_709_551_616.0).contains(&value),
        PrimitiveType::Int8 => (i8::MIN as f64..=i8::MAX as f64).contains(&value),
        PrimitiveType::Int16 => (i16::MIN as f64..=i16::MAX as f64).contains(&value),
        PrimitiveType::Int32 => (i32::MIN as f64..=i32::MAX as f64).contains(&value),
        PrimitiveType::Int64 => {
            (-9_223_372_036_854_775_808.0..9_223_372_036_854_775_808.0).contains(&value)
        }
        _ => return Err(ErrorCode::TypeMismatch),
    };
    if !in_range {
        return Err(ErrorCode::OutOfRange);
    }
    if value.fract() != 0.0 {
        return Err(ErrorCode::PrecisionLoss);
    }
    if primitive.supports_unsigned() {
        Ok(ScalarValue::Unsigned(value as u64))
    } else {
        Ok(ScalarValue::Signed(value as i64))
    }
}

fn parse_text_scalar(
    value: &Bound<'_, PyAny>,
    primitive: PrimitiveType,
) -> Result<ScalarValue, ErrorCode> {
    let string = value
        .cast_exact::<PyString>()
        .map_err(|_| ErrorCode::InvalidToken)?;
    parse_text_string(string, primitive)
}

fn parse_text_string(
    string: &Bound<'_, PyString>,
    primitive: PrimitiveType,
) -> Result<ScalarValue, ErrorCode> {
    if string.as_any().len().map_err(|_| ErrorCode::InvalidToken)? > 128 {
        return Err(ErrorCode::InvalidToken);
    }
    let text = string.to_str().map_err(|_| ErrorCode::InvalidToken)?;
    // All successful grammar/parser paths consume ASCII only, including bool matching.
    let token = text
        .trim_matches(|character| matches!(character, ' ' | '\t' | '\n' | '\r' | '\x0b' | '\x0c'));
    if token.is_empty() {
        return Err(ErrorCode::InvalidToken);
    }
    if primitive == PrimitiveType::Bool {
        if token.eq_ignore_ascii_case("true") {
            return Ok(ScalarValue::Boolean(true));
        }
        if token.eq_ignore_ascii_case("false") {
            return Ok(ScalarValue::Boolean(false));
        }
        return match token {
            "0" => Ok(ScalarValue::Boolean(false)),
            "1" => Ok(ScalarValue::Boolean(true)),
            _ => Err(ErrorCode::InvalidToken),
        };
    }
    if primitive.supports_integer() {
        // Rust's successful fixed-width integer parses are a subset of the
        // specified decimal grammar. Only failures need the full lexical pass
        // to distinguish invalid tokens from well-formed overflow.
        if primitive.supports_unsigned() {
            if let Ok(number) = token.parse::<u64>() {
                return Ok(ScalarValue::Unsigned(number));
            }
            if !integer_grammar(token.as_bytes()) {
                return Err(ErrorCode::InvalidToken);
            }
            if token
                .strip_prefix('-')
                .is_some_and(|digits| digits.bytes().all(|b| b == b'0'))
            {
                return Ok(ScalarValue::Unsigned(0));
            }
        } else {
            if let Ok(number) = token.parse::<i64>() {
                return Ok(ScalarValue::Signed(number));
            }
            if !integer_grammar(token.as_bytes()) {
                return Err(ErrorCode::InvalidToken);
            }
        }
        return Err(ErrorCode::OutOfRange);
    }
    // Successful finite Rust float parsing accepts the decimal grammar. For
    // nonfinite results, distinguish numeric overflow from forbidden NaN/inf
    // spellings using the explicit grammar.
    match token.parse::<f64>() {
        Ok(parsed) if parsed.is_finite() || float_grammar(token.as_bytes()) => {
            float_for_target(parsed, primitive)
        }
        _ => Err(ErrorCode::InvalidToken),
    }
}

fn integer_grammar(bytes: &[u8]) -> bool {
    let digits = if matches!(bytes.first(), Some(b'+') | Some(b'-')) {
        &bytes[1..]
    } else {
        bytes
    };
    !digits.is_empty() && digits.iter().all(u8::is_ascii_digit)
}

fn float_grammar(bytes: &[u8]) -> bool {
    let mut index = 0;
    if matches!(bytes.first(), Some(b'+') | Some(b'-')) {
        index += 1;
    }
    let mut integer_digits = 0;
    while bytes.get(index).is_some_and(u8::is_ascii_digit) {
        integer_digits += 1;
        index += 1;
    }
    let mut fraction_digits = 0;
    if bytes.get(index) == Some(&b'.') {
        index += 1;
        while bytes.get(index).is_some_and(u8::is_ascii_digit) {
            fraction_digits += 1;
            index += 1;
        }
    }
    if integer_digits + fraction_digits == 0 {
        return false;
    }
    if matches!(bytes.get(index), Some(b'e') | Some(b'E')) {
        index += 1;
        if matches!(bytes.get(index), Some(b'+') | Some(b'-')) {
            index += 1;
        }
        let start = index;
        while bytes.get(index).is_some_and(u8::is_ascii_digit) {
            index += 1;
        }
        if index == start {
            return false;
        }
    }
    index == bytes.len()
}

struct RowScanResult<'py> {
    valid: bool,
    changed_row: Option<Bound<'py, PyDict>>,
}

fn bounded_extra_name(py: Python<'_>, key: &Bound<'_, PyAny>) -> Option<BoundedText<256>> {
    let prefix = key.get_item(PySlice::new(py, 0, 257, 1)).ok()?;
    let prefix = prefix.cast::<PyString>().ok()?;
    let display = prefix.to_string_lossy();
    Some(BoundedText::new(&display))
}

fn lookup_compiled_field(schema: &CompiledSchema, name: &str) -> Option<usize> {
    if schema.fields().len() <= 8 {
        schema.fields().iter().position(|field| field.name == name)
    } else {
        schema.field_index(name)
    }
}

fn box_scalar(py: Python<'_>, value: ScalarValue) -> PyResult<Bound<'_, PyAny>> {
    match value {
        ScalarValue::Unsigned(value) => value
            .into_pyobject(py)
            .map(Bound::into_any)
            .map_err(Into::into),
        ScalarValue::Signed(value) => value
            .into_pyobject(py)
            .map(Bound::into_any)
            .map_err(Into::into),
        ScalarValue::Float(value) => value
            .into_pyobject(py)
            .map(Bound::into_any)
            .map_err(Into::into),
        ScalarValue::Boolean(value) => Ok(PyBool::new(py, value).to_owned().into_any()),
    }
}

fn scan_row<'py, const COERCE: bool, const OUTPUT: bool, const SUMMARY: bool>(
    config: &RowValidationConfig<'_, 'py>,
    row: &Bound<'py, PyAny>,
    row_number: u64,
    build_output: bool,
    workspace: &mut RowWorkspace,
) -> PyResult<RowScanResult<'py>> {
    let py = config.py;
    workspace.clear_row(OUTPUT && build_output);
    let Ok(dictionary) = row.cast_exact::<PyDict>() else {
        workspace
            .record(RowIssue {
                row: row_number,
                field_index: None,
                extra_name: None,
                code: ErrorCode::InvalidRow,
            })
            .map_err(map_core_error)?;
        if SUMMARY {
            workspace
                .summary
                .as_mut()
                .expect("enabled summary")
                .add(None, ErrorCode::InvalidRow, 1)
                .map_err(map_core_error)?;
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
            if string
                .as_any()
                .len()
                .is_ok_and(|len| len <= config.max_field_name_chars)
            {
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
            let field = &config.schema.fields()[index];
            let (code, replacement) = if value.is_none() {
                ((!field.nullable).then_some(ErrorCode::NullNotAllowed), None)
            } else {
                config.row_rules[index].validate::<COERCE>(&value, field)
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
                    .map_err(map_core_error)?;
            }
            workspace.extra_sample(row_number, string_key.then_some(&key), py)?;
            extra_count = extra_count
                .checked_add(1)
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
    workspace.counters.error_count = workspace
        .counters
        .error_count
        .checked_add(field_errors)
        .and_then(|n| n.checked_add(extra_count))
        .ok_or_else(|| NativeCountOverflowError::new_err("validation error count overflow"))?;
    if SUMMARY && field_errors != 0 {
        let summary = workspace.summary.as_mut().expect("enabled summary");
        for (index, code) in workspace.codes.iter().enumerate() {
            if let Some(code) = code {
                summary.add(Some(index), *code, 1).map_err(map_core_error)?;
            }
        }
    }
    if field_errors != 0 && workspace.samples.len() < workspace.max_errors {
        for (index, code) in workspace.codes.iter().enumerate() {
            if workspace.samples.len() == workspace.max_errors {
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
        if workspace.samples.len() == workspace.max_errors {
            break;
        }
        workspace.samples.push(issue);
    }

    // A row must be fully validated before any output dictionary is allocated.
    let changed_row = if OUTPUT && build_output && row_valid && changed_count != 0 {
        if all_keys_identical && changed_count == config.schema.fields().len() {
            let changed = PyDict::new(py);
            for (key, conversion) in config.field_keys.iter().zip(&workspace.conversions) {
                // Every slot is present and changed, and original key identity was verified.
                let value = conversion.expect("all field values changed");
                changed.set_item(key.bind(py), box_scalar(py, value)?)?;
            }
            Some(changed)
        } else if schema_order && changed_count > config.schema.fields().len() / 2 {
            // Dense changes: create the final dictionary once after complete
            // validation, retaining the original key objects and order.
            let changed = PyDict::new(py);
            for ((key, value), conversion) in dictionary.iter().zip(&workspace.conversions) {
                if let Some(value) = conversion {
                    changed.set_item(&key, box_scalar(py, *value)?)?;
                } else {
                    changed.set_item(&key, &value)?;
                }
            }
            Some(changed)
        } else {
            let copied = dictionary.copy()?;
            for (index, value) in workspace.conversions.iter().enumerate() {
                if let Some(value) = value {
                    copied.set_item(config.field_keys[index].bind(py), box_scalar(py, *value)?)?;
                }
            }
            Some(copied)
        }
    } else {
        None
    };
    Ok(RowScanResult {
        valid: row_valid,
        changed_row,
    })
}

fn row_report_to_dict(
    py: Python<'_>,
    workspace: &RowWorkspace,
    schema: &CompiledSchema,
    managed_bytes: usize,
) -> PyResult<Py<PyDict>> {
    let output = PyDict::new(py);
    let errors = PyList::empty(py);
    for issue in &workspace.samples {
        if let Some(index) = issue.field_index {
            let field = BoundedText::<256>::new(&schema.fields()[index as usize].name);
            errors.append((
                issue.row,
                issue.field_index,
                Some(field.as_str()),
                issue.code.as_str(),
            ))?;
        } else {
            let field = issue
                .extra_name
                .map(|index| workspace.extra_names[index as usize].as_str());
            errors.append((issue.row, issue.field_index, field, issue.code.as_str()))?;
        }
    }
    output.set_item("rows_examined", workspace.counters.rows_examined)?;
    output.set_item("error_count", workspace.counters.error_count)?;
    output.set_item("errors", errors)?;
    output.set_item("valid", workspace.counters.error_count == 0)?;
    output.set_item(
        "truncated",
        workspace.counters.error_count > workspace.samples.len() as u64,
    )?;
    output.set_item("managed_bytes", managed_bytes)?;
    output.set_item("report_bytes", size_of::<RowWorkspace>())?;
    output.set_item(
        "field_view_bytes",
        workspace.codes.capacity() * size_of::<Option<ErrorCode>>(),
    )?;
    output.set_item(
        "sample_bytes",
        workspace.samples.capacity() * size_of::<RowIssue>(),
    )?;
    output.set_item(
        "extra_sample_bytes",
        workspace.extras.capacity() * size_of::<RowIssue>()
            + workspace.extra_names.capacity() * size_of::<BoundedText<256>>(),
    )?;
    output.set_item(
        "conversion_bytes",
        workspace.conversions.capacity() * size_of::<Option<ScalarValue>>(),
    )?;
    output.set_item("schema_bytes", 0)?;
    output.set_item("row_mode", true)?;
    output.set_item(
        "effective_workers",
        usize::from(workspace.counters.rows_examined != 0),
    )?;
    if let Some(summary) = &workspace.summary {
        output.set_item("summary_bytes", summary.bytes())?;
        output.set_item(
            "failure_summary",
            render_failure_summary(py, summary, schema.fields())?,
        )?;
    }
    Ok(output.into())
}

fn run_row_validation<'py>(
    source: &Bound<'py, PyAny>,
    config: RowValidationConfig<'_, 'py>,
) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
    match (config.coerce, config.build_output, config.summarize) {
        (false, false, false) => run_row_validation_mode::<false, false, false>(source, config),
        (true, false, false) => run_row_validation_mode::<true, false, false>(source, config),
        (true, true, false) => run_row_validation_mode::<true, true, false>(source, config),
        (false, false, true) => run_row_validation_mode::<false, false, true>(source, config),
        (true, false, true) => run_row_validation_mode::<true, false, true>(source, config),
        (true, true, true) => run_row_validation_mode::<true, true, true>(source, config),
        (false, true, _) => unreachable!("output requires coercion"),
    }
}

fn run_row_validation_mode<'py, const COERCE: bool, const OUTPUT: bool, const SUMMARY: bool>(
    source: &Bound<'py, PyAny>,
    config: RowValidationConfig<'_, 'py>,
) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
    let py = config.py;
    let schema = config.schema;
    let max_errors = config.max_errors;
    let memory_budget = config.memory_budget;
    let max_rows = config.max_rows;
    let build_output = OUTPUT;
    let single = config.single;
    if build_output && !source.is_exact_instance_of::<PyList>() {
        return Err(NativeUnsupportedInputError::new_err(
            "coerce_rows requires an exact list of dictionaries",
        ));
    }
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
        return Err(NativeLimitExceededError::new_err(format!(
            "max_rows exceeded ({limit})"
        )));
    }
    let requested =
        RowWorkspaceLayout::new(schema.fields().len(), max_errors, build_output, SUMMARY)
            .map_err(NativeInvalidOptionError::new_err)?;
    if requested.required_bytes > memory_budget {
        return Err(memory_budget_error(
            py,
            requested.required_bytes,
            memory_budget,
        ));
    }
    let mut workspace =
        RowWorkspace::try_new(schema.fields().len(), max_errors, build_output, SUMMARY)
            .map_err(|_| memory_budget_error(py, requested.required_bytes, memory_budget))?;
    if workspace.managed_bytes > memory_budget {
        return Err(memory_budget_error(
            py,
            workspace.managed_bytes,
            memory_budget,
        ));
    }

    let mut output_rows: Option<Bound<'_, PyList>> = None;
    let mut output_active = build_output;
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
                        return Err(NativeLimitExceededError::new_err(format!(
                            "max_rows exceeded ({limit})"
                        )));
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
            output_active,
            &mut workspace,
        )?;
        if output_active {
            if !scanned.valid {
                output_active = false;
                output_rows = None;
            } else {
                let normalized = if let Some(changed) = scanned.changed_row {
                    if output_rows.is_none() {
                        let source_list = source_list.expect("coerce output requires a list");
                        // A single fallible built-in slice shares unchanged row references.
                        let prefix = source_list.as_any().get_item(PySlice::new(
                            py,
                            0,
                            row_number as isize,
                            1,
                        ))?;
                        output_rows = Some(prefix.cast_into::<PyList>().map_err(|_| {
                            NativeProducerError::new_err("list slice returned a non-list")
                        })?);
                    }
                    Some(changed)
                } else {
                    None
                };
                if let Some(output) = &output_rows {
                    if let Some(normalized) = normalized {
                        output.append(normalized)?;
                    } else {
                        output.append(&row)?;
                    }
                }
            }
        }
        workspace.counters.rows_examined = workspace
            .counters
            .rows_examined
            .checked_add(1)
            .ok_or_else(|| NativeCountOverflowError::new_err("row count overflow"))?;
        row_number = row_number
            .checked_add(1)
            .ok_or_else(|| NativeCountOverflowError::new_err("row count overflow"))?;
        drop(row);
    }
    py.check_signals()?;
    let report = row_report_to_dict(py, &workspace, schema, workspace.managed_bytes)?;
    let normalized = if !build_output || workspace.counters.error_count > 0 {
        None
    } else if let Some(output) = output_rows {
        Some(output.unbind())
    } else {
        Some(
            source_list
                .expect("coerce output requires a list")
                .clone()
                .unbind(),
        )
    };
    Ok((report, normalized))
}

fn validate_stream(
    py: Python<'_>,
    capsule: &Bound<'_, PyAny>,
    context: StreamValidationContext<'_>,
    mut execution: ArrowExecution,
) -> PyResult<Py<PyDict>> {
    let StreamValidationContext {
        schema,
        max_errors,
        max_batches,
        memory_budget,
        plan,
        schema_plan,
        schema_issues,
    } = context;
    let pointer = capsule_pointer(capsule, b"arrow_array_stream\0", py)?;
    // SAFETY: `capsule_pointer` has verified an Arrow stream capsule and the
    // Arrow C Stream contract requires its pointer to reference a live,
    // initialized FFI_ArrowArrayStream for the duration of this import. Moving
    // it into Rust clears the capsule's producer release callback.
    let stream = unsafe { FFI_ArrowArrayStream::from_raw(pointer.cast()) };
    let mut reader = RecordStream::try_new(stream)?;
    let actual_schema = reader.schema();
    let report = compare_schema(
        schema,
        actual_schema.as_ref(),
        max_errors,
        schema_plan,
        schema_issues,
        SchemaBudget {
            other_bytes: plan.required_bytes - plan.schema_bytes,
            limit: memory_budget,
        },
    )
    .map_err(|error| map_schema_error(py, error))?;
    if report.issue_count > 0 {
        return Err(schema_mismatch(py, report));
    }
    let mut batches = 0usize;
    loop {
        py.check_signals()?;
        if let Some(limit) = max_batches.filter(|&limit| batches >= limit) {
            if reader.probe_batch()? {
                return Err(NativeLimitExceededError::new_err(format!(
                    "max_batches exceeded ({limit})"
                )));
            }
            break;
        }
        let Some(batch) = reader.next_batch()? else {
            break;
        };
        scan_arrow_batch(py, schema, &batch, &mut execution)?;
        batches = batches
            .checked_add(1)
            .ok_or_else(|| NativeCountOverflowError::new_err("batch count overflow"))?;
    }
    py.check_signals()?;
    validation_report_to_dict(py, execution.finish(plan), schema.fields())
}

fn scan_arrow_batch(
    py: Python<'_>,
    schema: &CompiledSchema,
    batch: &RecordBatch,
    execution: &mut ArrowExecution,
) -> PyResult<()> {
    // The scoped native operation borrows the imported batch. All tasks
    // complete before detach returns and before the attached owner can drop.
    py.check_signals()?;
    if batch.num_rows() != 0 {
        py.detach(|| execution.add_batch(schema, batch))
            .map_err(map_core_error)?;
    }
    py.check_signals()
}

fn import_schema_capsule(py: Python<'_>, capsule: &Bound<'_, PyAny>) -> PyResult<Schema> {
    let ffi_schema = take_schema_capsule(py, capsule)?;
    import_record_schema(&ffi_schema, |error| {
        NativeUnsupportedInputError::new_err(error.to_string())
    })
}

fn take_schema_capsule(py: Python<'_>, capsule: &Bound<'_, PyAny>) -> PyResult<FFI_ArrowSchema> {
    let pointer = capsule_pointer(capsule, b"arrow_schema\0", py)?;
    // SAFETY: the validated Arrow schema capsule owns a live initialized
    // FFI_ArrowSchema; Arrow's `from_raw` moves it out and clears its release
    // callback in the capsule so that exactly one owner releases it.
    let schema = unsafe { FFI_ArrowSchema::from_raw(pointer.cast()) };
    ensure_live_schema(&schema).map_err(NativeUnsupportedInputError::new_err)?;
    Ok(schema)
}

fn ensure_live_schema(schema: &FFI_ArrowSchema) -> Result<(), &'static str> {
    if schema.release().is_none() {
        return Err("Arrow schema capsule does not own a live schema");
    }
    Ok(())
}

fn ensure_live_array(array: &FFI_ArrowArray) -> Result<(), &'static str> {
    if array.is_released() {
        return Err("Arrow array capsule does not own a live array");
    }
    Ok(())
}

fn import_array(
    py: Python<'_>,
    array_capsule: &Bound<'_, PyAny>,
    schema: Schema,
) -> PyResult<RecordBatch> {
    let array_pointer = capsule_pointer(array_capsule, b"arrow_array\0", py)?;
    // SAFETY: the validated Arrow array capsule owns a live initialized
    // FFI_ArrowArray under the Arrow C Data contract. `from_raw` transfers its
    // release callback to this Rust value and clears the capsule's callback.
    let ffi_array = unsafe { FFI_ArrowArray::from_raw(array_pointer.cast()) };
    ensure_live_array(&ffi_array).map_err(NativeUnsupportedInputError::new_err)?;
    let data_type = DataType::Struct(schema.fields().clone());
    // SAFETY: the validated record schema and array came from the same C
    // Data export, so their physical layouts agree. The import takes ownership
    // of the array and releases it exactly once.
    let data = unsafe { from_ffi_and_data_type(ffi_array, data_type) }
        .map_err(|e| NativeUnsupportedInputError::new_err(e.to_string()))?;
    let root = StructArray::from(data);
    ensure_nonnull_record_root(&root)?;
    let row_count = root.len();
    let (_, columns, _) = root.into_parts();
    RecordBatch::try_new_with_options(
        Arc::new(schema),
        columns,
        &RecordBatchOptions::new().with_row_count(Some(row_count)),
    )
    .map_err(|e| NativeUnsupportedInputError::new_err(e.to_string()))
}

fn ensure_nonnull_record_root(root: &StructArray) -> PyResult<()> {
    if root.null_count() != 0 {
        return Err(NativeUnsupportedInputError::new_err(
            "Arrow record root may not contain null rows",
        ));
    }
    Ok(())
}

fn unpack_capsule_pair<'py>(
    result: &Bound<'py, PyAny>,
) -> PyResult<(Bound<'py, PyAny>, Bound<'py, PyAny>)> {
    let tuple = result
        .cast::<PyTuple>()
        .map_err(|_| PyTypeError::new_err("__arrow_c_array__ must return a pair of PyCapsules"))?;
    if tuple.len() != 2 {
        return Err(PyTypeError::new_err(
            "__arrow_c_array__ must return a pair of PyCapsules",
        ));
    }
    Ok((tuple.get_item(0)?, tuple.get_item(1)?))
}

fn capsule_pointer(
    capsule: &Bound<'_, PyAny>,
    expected_name: &[u8],
    py: Python<'_>,
) -> PyResult<*mut std::ffi::c_void> {
    if !capsule.is_instance_of::<PyCapsule>() {
        return Err(NativeUnsupportedInputError::new_err(
            "Arrow protocol did not return a PyCapsule",
        ));
    }
    // SAFETY: PyCapsule_GetPointer is called only for an actual PyCapsule, and
    // `expected_name` is one of this adapter's static NUL-terminated protocol
    // names. A non-null pointer is still trusted only as an Arrow protocol
    // object; arbitrary or malformed native addresses cannot be validated.
    let pointer =
        unsafe { pyo3::ffi::PyCapsule_GetPointer(capsule.as_ptr(), expected_name.as_ptr().cast()) };
    if pointer.is_null() {
        let error = PyErr::fetch(py);
        return Err(NativeUnsupportedInputError::new_err(format!(
            "invalid Arrow capsule: {error}"
        )));
    }
    Ok(pointer)
}

fn validation_report_to_dict(
    py: Python<'_>,
    report: licanius_core::ValidationReport,
    fields: &[FieldSpec],
) -> PyResult<Py<PyDict>> {
    let output = PyDict::new(py);
    output.set_item("rows_examined", report.rows_examined)?;
    output.set_item("error_count", report.error_count)?;
    output.set_item("valid", report.error_count == 0)?;
    output.set_item(
        "truncated",
        report.error_count > report.samples.len() as u64,
    )?;
    let plan = report.plan;
    output.set_item("managed_bytes", plan.required_bytes)?;
    output.set_item("report_bytes", plan.report_bytes)?;
    output.set_item("field_view_bytes", plan.field_view_bytes)?;
    output.set_item("sample_bytes", plan.sample_bytes)?;
    output.set_item("schema_bytes", plan.schema_bytes)?;
    if plan.partition_bytes != 0 {
        output.set_item("partition_bytes", plan.partition_bytes)?;
        output.set_item("scheduler_bytes", plan.scheduler_bytes)?;
    }
    if plan.requested_workers != 1 {
        output.set_item("requested_workers", plan.requested_workers)?;
    }
    output.set_item("effective_workers", report.effective_workers)?;
    let backends = report.simd_backends();
    if !backends.is_empty() {
        output.set_item("simd_backends", PyTuple::new(py, backends.iter().copied())?)?;
    }
    if let Some(summary) = &report.summary {
        output.set_item("summary_bytes", plan.summary_bytes)?;
        output.set_item(
            "failure_summary",
            render_failure_summary(py, summary, fields)?,
        )?;
    }
    let errors = PyList::empty(py);
    for sample in report.samples {
        errors.append((
            sample.row,
            sample.field_index,
            licanius_core::bounded_text(&fields[sample.field_index as usize].name, 256),
            sample.code.as_str(),
        ))?;
    }
    output.set_item("errors", errors)?;
    Ok(output.into())
}

fn render_failure_summary<'py>(
    py: Python<'py>,
    summary: &FailureCounts,
    fields: &[FieldSpec],
) -> PyResult<Bound<'py, PyList>> {
    let output = PyList::empty(py);
    for (index, code, count) in summary.entries() {
        let name = index.map(|index| BoundedText::<256>::new(&fields[index].name));
        output.append((
            index,
            name.as_ref().map(BoundedText::as_str),
            code.as_str(),
            count,
        ))?;
    }
    Ok(output)
}

fn schema_report_to_dict(
    py: Python<'_>,
    report: licanius_core::SchemaReport,
) -> PyResult<Py<PyDict>> {
    let output = PyDict::new(py);
    output.set_item("issue_count", report.issue_count)?;
    output.set_item("valid", report.issue_count == 0)?;
    output.set_item("truncated", report.issue_count > report.issues.len() as u64)?;
    output.set_item("managed_bytes", report.managed_bytes)?;
    output.set_item("report_bytes", report.report_bytes)?;
    output.set_item("sample_bytes", report.sample_bytes)?;
    let lookup_bytes = report.managed_bytes - report.report_bytes - report.sample_bytes;
    if lookup_bytes != 0 {
        output.set_item("schema_name_lookup_bytes", lookup_bytes)?;
    }
    let issues = PyList::empty(py);
    for issue in report.issues {
        let item = PyDict::new(py);
        item.set_item("code", issue.code.as_str())?;
        item.set_item("name", issue.name.as_str())?;
        item.set_item("declaration_index", issue.declaration_index)?;
        item.set_item("source_index", issue.source_index)?;
        item.set_item(
            "expected_type",
            issue.expected_type.as_ref().map(|value| value.as_str()),
        )?;
        item.set_item(
            "actual_type",
            issue.actual_type.as_ref().map(|value| value.as_str()),
        )?;
        issues.append(item)?;
    }
    output.set_item("issues", issues)?;
    Ok(output.into())
}

fn schema_mismatch(py: Python<'_>, report: licanius_core::SchemaReport) -> PyErr {
    let error = NativeSchemaMismatchError::new_err(format!(
        "Arrow schema has {} compatibility issue(s)",
        report.issue_count
    ));
    if let Ok(details) = schema_report_to_dict(py, report) {
        let _ = error.value(py).setattr("report", details);
    }
    error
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

#[cfg(test)]
mod ffi_tests {
    use super::{ensure_live_array, ensure_live_schema};
    use arrow_array::ffi::{FFI_ArrowArray, FFI_ArrowSchema, from_ffi, to_ffi};
    use arrow_array::{Array, UInt64Array};

    #[test]
    fn empty_ffi_owners_are_rejected_before_import() {
        assert!(ensure_live_schema(&FFI_ArrowSchema::empty()).is_err());
        assert!(ensure_live_array(&FFI_ArrowArray::empty()).is_err());
    }

    #[test]
    fn c_data_import_keeps_value_and_validity_buffers_zero_copy() {
        let source = UInt64Array::from(vec![Some(1), None, Some(3)]);
        let value_address = source.values().as_ptr();
        let validity_address = source.nulls().unwrap().buffer().as_ptr();
        let (ffi_array, ffi_schema) = to_ffi(&source.to_data()).unwrap();

        // Safety: both FFI structs come directly from Arrow Rust's exporter above,
        // and `from_ffi` consumes the array's release callback exactly once.
        let imported_data = unsafe { from_ffi(ffi_array, &ffi_schema) }.unwrap();
        let imported = UInt64Array::from(imported_data);

        assert_eq!(source.value(0), imported.value(0));
        assert_eq!(value_address, imported.values().as_ptr());
        assert_eq!(
            validity_address,
            imported.nulls().unwrap().buffer().as_ptr()
        );
    }
}
