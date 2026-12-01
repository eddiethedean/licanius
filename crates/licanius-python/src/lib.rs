//! Thin PyO3 adapter. All C Data ownership transitions live in this crate.
use arrow_array::ffi::{FFI_ArrowArray, FFI_ArrowSchema, from_ffi};
use arrow_array::ffi_stream::RecordBatchStreamReader;
use arrow_array::{Array, RecordBatch, RecordBatchOptions, RecordBatchReader, StructArray};
use arrow_schema::Schema;
use licanius_core::{
    Accumulator, Bound as NumericBound, BoundValue, CompiledSchema, FieldRules, FieldSpec,
    PrimitiveType, SchemaPlan, WorkspacePlan, compare_schema, reserve_schema_issues,
};
use pyo3::create_exception;
use pyo3::exceptions::{PyException, PyMemoryError, PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyCapsule, PyDict, PyList, PyTuple};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::Arc;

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
    String,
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

struct StreamValidationContext<'a> {
    schema: &'a CompiledSchema,
    max_errors: usize,
    max_batches: Option<usize>,
    plan: WorkspacePlan,
    schema_plan: SchemaPlan,
    schema_issues: Vec<licanius_core::SchemaIssue>,
    peak_managed_bytes: usize,
}

#[pyclass(module = "licanius._native", frozen)]
struct NativeSchema {
    schema: CompiledSchema,
}

#[pymethods]
impl NativeSchema {
    #[new]
    fn new(fields: Vec<NativeFieldDeclaration>) -> PyResult<Self> {
        let mut compiled = Vec::new();
        compiled
            .try_reserve_exact(fields.len())
            .map_err(|_| PyMemoryError::new_err("could not allocate compiled schema fields"))?;
        for (name, primitive_name, nullable, lower, upper, rules) in fields {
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
        Ok(Self { schema })
    }

    fn field_descriptors(&self) -> Vec<NativeFieldDescriptor> {
        self.schema
            .fields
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

    fn estimate_workspace(&self, max_errors: usize) -> PyResult<Py<PyDict>> {
        validate_count(max_errors)?;
        let plan = WorkspacePlan::for_schema(&self.schema, max_errors)
            .map_err(NativeInvalidOptionError::new_err)?;
        Python::attach(|py| {
            let output = PyDict::new(py);
            output.set_item("required_bytes", plan.required_bytes)?;
            output.set_item("report_bytes", plan.report_bytes)?;
            output.set_item("field_view_bytes", plan.field_view_bytes)?;
            output.set_item("sample_bytes", plan.sample_bytes)?;
            output.set_item("schema_bytes", plan.schema_bytes)?;
            output.set_item("estimate", "exact_for_matching_declared_schemas")?;
            Ok(output.into())
        })
    }

    #[pyo3(signature = (source, *, max_errors=100, memory_budget=64 * 1024 * 1024, max_batches=None))]
    fn validate_many(
        &self,
        py: Python<'_>,
        source: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_batches: Option<usize>,
    ) -> PyResult<Py<PyDict>> {
        validate_count(max_errors)?;
        let plan = WorkspacePlan::for_schema(&self.schema, max_errors)
            .map_err(NativeInvalidOptionError::new_err)?;
        if plan.required_bytes > memory_budget {
            return Err(memory_budget_error(py, plan.required_bytes, memory_budget));
        }
        let accumulator = Accumulator::try_new(self.schema.fields.len(), max_errors)
            .map_err(|_| memory_budget_error(py, plan.required_bytes, memory_budget))?;
        let accumulator_bytes = accumulator
            .managed_bytes()
            .map_err(NativeInvalidOptionError::new_err)?;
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
        let actual_bytes = accumulator_bytes
            .checked_add(schema_bytes)
            .ok_or_else(|| NativeInvalidOptionError::new_err("workspace size overflow"))?;
        if actual_bytes > memory_budget {
            return Err(memory_budget_error(py, actual_bytes, memory_budget));
        }
        let work = AssertUnwindSafe(|| {
            let mut accumulator = accumulator;
            if let Ok(method) = source.getattr("__arrow_c_stream__") {
                let capsule = method.call0()?;
                validate_stream(
                    py,
                    capsule.as_any(),
                    StreamValidationContext {
                        schema: &self.schema,
                        max_errors,
                        max_batches,
                        plan,
                        schema_plan,
                        schema_issues,
                        peak_managed_bytes: actual_bytes,
                    },
                    accumulator,
                )
            } else {
                match source.getattr("__arrow_c_array__") {
                    Ok(method) => {
                        let result = method.call0()?;
                        let (schema_capsule, array_capsule) = unpack_capsule_pair(&result)?;
                        let ffi_schema = take_schema_capsule(py, &schema_capsule)?;
                        let arrow_schema = Schema::try_from(&ffi_schema)
                            .map_err(|e| NativeUnsupportedInputError::new_err(e.to_string()))?;
                        let report = compare_schema(
                            &self.schema,
                            &arrow_schema,
                            max_errors,
                            schema_plan,
                            schema_issues,
                        )
                        .map_err(NativeMemoryBudgetError::new_err)?;
                        if report.issue_count > 0 {
                            return Err(schema_mismatch(py, report));
                        }
                        if max_batches == Some(0) {
                            return Err(NativeLimitExceededError::new_err(
                                "max_batches exceeded (0)",
                            ));
                        }
                        let batch = import_array(py, &array_capsule, &ffi_schema)?;
                        accumulator
                            .add_batch(&self.schema, &batch)
                            .map_err(map_core_error)?;
                        let report = accumulator.finish(plan).map_err(map_core_error)?;
                        validation_report_to_dict(
                            py,
                            report,
                            &self.schema.fields,
                            actual_bytes,
                            schema_bytes,
                        )
                    }
                    Err(error)
                        if error.is_instance_of::<pyo3::exceptions::PyAttributeError>(py) =>
                    {
                        Err(NativeUnsupportedInputError::new_err(
                            "source implements neither __arrow_c_stream__ nor __arrow_c_array__",
                        ))
                    }
                    Err(error) => Err(error),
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
        let schema_capsule = metadata.call_method0("__arrow_c_schema__")?;
        let arrow_schema = import_schema_capsule(py, schema_capsule.as_any())?;
        let report = compare_schema(&self.schema, &arrow_schema, max_errors, plan, issues)
            .map_err(map_core_error)?;
        schema_report_to_dict(py, report)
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

fn validate_stream(
    py: Python<'_>,
    capsule: &Bound<'_, PyAny>,
    context: StreamValidationContext<'_>,
    mut accumulator: Accumulator,
) -> PyResult<Py<PyDict>> {
    let StreamValidationContext {
        schema,
        max_errors,
        max_batches,
        plan,
        schema_plan,
        schema_issues,
        peak_managed_bytes,
    } = context;
    let pointer = capsule_pointer(capsule, b"arrow_array_stream\0", py)?;
    // SAFETY: `capsule_pointer` has verified an Arrow stream capsule and the
    // Arrow C Stream contract requires its pointer to reference a live,
    // initialized FFI_ArrowArrayStream for the duration of this import. The
    // Rust reader takes ownership by nulling the producer release callback.
    let mut reader = unsafe { RecordBatchStreamReader::from_raw(pointer.cast()) }
        .map_err(|e| NativeProducerError::new_err(e.to_string()))?;
    let actual_schema = reader.schema();
    let report = compare_schema(
        schema,
        actual_schema.as_ref(),
        max_errors,
        schema_plan,
        schema_issues,
    )
    .map_err(map_core_error)?;
    if report.issue_count > 0 {
        return Err(schema_mismatch(py, report));
    }
    let mut batches = 0usize;
    loop {
        if max_batches.is_some_and(|limit| batches >= limit) {
            match reader.next() {
                None => break,
                Some(Ok(_extra)) => {
                    return Err(NativeLimitExceededError::new_err(format!(
                        "max_batches exceeded ({})",
                        max_batches.unwrap_or_default()
                    )));
                }
                Some(Err(error)) => return Err(NativeProducerError::new_err(error.to_string())),
            }
        }
        let Some(batch) = reader.next() else {
            break;
        };
        let batch = batch.map_err(|e| NativeProducerError::new_err(e.to_string()))?;
        accumulator
            .add_batch(schema, &batch)
            .map_err(map_core_error)?;
        batches = batches
            .checked_add(1)
            .ok_or_else(|| NativeCountOverflowError::new_err("batch count overflow"))?;
    }
    let report = accumulator.finish(plan).map_err(map_core_error)?;
    validation_report_to_dict(
        py,
        report,
        &schema.fields,
        peak_managed_bytes,
        plan.schema_bytes,
    )
}

fn import_schema_capsule(py: Python<'_>, capsule: &Bound<'_, PyAny>) -> PyResult<Schema> {
    let ffi_schema = take_schema_capsule(py, capsule)?;
    Schema::try_from(&ffi_schema).map_err(|e| NativeUnsupportedInputError::new_err(e.to_string()))
}

fn take_schema_capsule(py: Python<'_>, capsule: &Bound<'_, PyAny>) -> PyResult<FFI_ArrowSchema> {
    let pointer = capsule_pointer(capsule, b"arrow_schema\0", py)?;
    // SAFETY: the validated Arrow schema capsule owns a live initialized
    // FFI_ArrowSchema; Arrow's `from_raw` moves it out and clears its release
    // callback in the capsule so that exactly one owner releases it.
    Ok(unsafe { FFI_ArrowSchema::from_raw(pointer.cast()) })
}

fn import_array(
    py: Python<'_>,
    array_capsule: &Bound<'_, PyAny>,
    ffi_schema: &FFI_ArrowSchema,
) -> PyResult<RecordBatch> {
    let array_pointer = capsule_pointer(array_capsule, b"arrow_array\0", py)?;
    // SAFETY: the validated Arrow array capsule owns a live initialized
    // FFI_ArrowArray under the Arrow C Data contract. `from_raw` transfers its
    // release callback to this Rust value and clears the capsule's callback.
    let ffi_array = unsafe { FFI_ArrowArray::from_raw(array_pointer.cast()) };
    // SAFETY: `ffi_array` and `ffi_schema` were exported by the same
    // `__arrow_c_array__` call, satisfy the C Data layout contract, and remain
    // alive for this import. `from_ffi` consumes the array owner exactly once.
    let data = unsafe { from_ffi(ffi_array, ffi_schema) }
        .map_err(|e| NativeUnsupportedInputError::new_err(e.to_string()))?;
    let root = StructArray::from(data);
    if root.null_count() != 0 {
        return Err(NativeUnsupportedInputError::new_err(
            "Arrow record root may not contain null rows",
        ));
    }
    let row_count = root.len();
    let (fields, columns, _nulls) = root.into_parts();
    let record_schema = Arc::new(Schema::new(fields));
    RecordBatch::try_new_with_options(
        record_schema,
        columns,
        &RecordBatchOptions::new().with_row_count(Some(row_count)),
    )
    .map_err(|e| NativeUnsupportedInputError::new_err(e.to_string()))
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
    peak_managed_bytes: usize,
    schema_bytes: usize,
) -> PyResult<Py<PyDict>> {
    let output = PyDict::new(py);
    output.set_item("rows_examined", report.rows_examined)?;
    output.set_item("error_count", report.error_count)?;
    output.set_item("valid", report.error_count == 0)?;
    output.set_item(
        "truncated",
        report.error_count > report.samples.len() as u64,
    )?;
    output.set_item("managed_bytes", peak_managed_bytes)?;
    output.set_item("report_bytes", report.report_bytes)?;
    output.set_item("field_view_bytes", report.field_view_bytes)?;
    output.set_item("sample_bytes", report.sample_bytes)?;
    output.set_item("schema_bytes", schema_bytes)?;
    let errors = PyList::empty(py);
    for sample in report.samples {
        let item = PyDict::new(py);
        item.set_item("row", sample.row)?;
        item.set_item("field_index", sample.field_index)?;
        item.set_item(
            "field",
            licanius_core::bounded_text(&fields[sample.field_index as usize].name, 256),
        )?;
        item.set_item("code", sample.code.as_str())?;
        errors.append(item)?;
    }
    output.set_item("errors", errors)?;
    Ok(output.into())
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
    use arrow_array::ffi::{from_ffi, to_ffi};
    use arrow_array::{Array, UInt64Array};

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
