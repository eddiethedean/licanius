//! Explicit Arrow text-source selection and bounded conversion.
use std::mem::size_of;
use std::sync::Arc;

use arrow_array::RecordBatch;
use arrow_array::ffi::FFI_ArrowSchema;
use arrow_schema::Schema;
use licanius_core::exact::{ExactKind, IntervalKind};
use licanius_core::text_conversion::supports_rich;
use licanius_core::{
    ArrowExecution, ArrowStorage, CompiledSchema, CoreError, PrimitiveType, WorkspacePlan,
};
use pyo3::exceptions::PyImportError;
use pyo3::types::{PyDict, PyString, PyTuple};
use pyo3::{intern, prelude::*};

use super::{
    ArrowRequest, ImportSchema, RecordSchema, RecordStream, SchemaReservation, array,
    take_array_capsule, take_schema_capsule, take_stream_capsule, unpack_capsule_pair,
};
use crate::errors::{
    InputLimit, NativeCountOverflowError, NativeInvalidOptionError, NativeProducerError,
    NativeUnsupportedInputError, invalid_option, map_core_error,
};
use crate::{protocol::optional_protocol, reports::render_validation_report, validate_count};

mod output;

pub(crate) use output::import_pyarrow;

pub(crate) struct Selection {
    fields: Vec<Option<PrimitiveType>>,
    scratch: usize,
}

impl Selection {
    pub(crate) fn new(
        schema: &CompiledSchema,
        nested: bool,
        mapping: &Bound<'_, PyAny>,
    ) -> PyResult<Self> {
        let dict = mapping
            .cast_exact::<PyDict>()
            .map_err(|_| NativeInvalidOptionError::new_err("text_sources must be an exact dict"))?;
        if dict.is_empty() {
            return Err(NativeInvalidOptionError::new_err(
                "text_sources must not be empty",
            ));
        }
        if nested {
            return Err(unsupported("Arrow text conversion requires a flat schema"));
        }
        let columns = schema.fields();
        if dict.len() > columns.len() {
            return Err(NativeInvalidOptionError::new_err(
                "unknown text source field",
            ));
        }
        let mut fields = Vec::new();
        fields.try_reserve_exact(columns.len()).map_err(|_| {
            pyo3::exceptions::PyMemoryError::new_err("could not allocate text mapping")
        })?;
        fields.resize(columns.len(), None);
        let max_name = columns
            .iter()
            .map(|field| field.name.len())
            .max()
            .unwrap_or(0);
        for (key, value) in dict.iter() {
            let name = key
                .cast_exact::<PyString>()
                .ok()
                .filter(|key| key.len().is_ok_and(|len| len <= max_name))
                .and_then(|key| key.to_str().ok())
                .and_then(|key| schema.field_index(key))
                .ok_or_else(|| NativeInvalidOptionError::new_err("unknown text source field"))?;
            let kind = value
                .cast_exact::<PyString>()
                .ok()
                .and_then(|text| text.to_str().ok());
            fields[name] = Some(match kind {
                Some("Utf8") => PrimitiveType::Utf8,
                Some("LargeUtf8") => PrimitiveType::LargeUtf8,
                _ => {
                    return Err(NativeInvalidOptionError::new_err(
                        "invalid text source layout",
                    ));
                }
            });
        }
        let mut scratch = 0usize;
        for (index, source) in fields.iter().enumerate() {
            if let Some(feature) = column_blocker(schema, index, source.is_some()) {
                return Err(unsupported(feature));
            }
            // Hold the call-local selector, schema field copies, Arc and hash
            // entries while the mapped import schema is alive. Names are
            // reused or included conservatively at each copy site.
            scratch = scratch
                .checked_add(size_of::<Option<PrimitiveType>>() + 1024)
                .and_then(|bytes| bytes.checked_add(4usize.checked_mul(columns[index].name.len())?))
                .ok_or_else(|| invalid_option(CoreError::WorkspaceOverflow))?;
            if let Some(layout) = schema.exact_rules(index).map(|rule| rule.layout()) {
                scratch = scratch
                    .checked_add(4 * layout.zone.map_or(0, str::len))
                    .ok_or_else(|| invalid_option(CoreError::WorkspaceOverflow))?;
            }
        }
        Ok(Self { fields, scratch })
    }

    pub(super) fn metadata_bytes(&self) -> usize {
        self.fields.capacity() * size_of::<Option<PrimitiveType>>()
    }

    pub(super) fn layouts(&self) -> &[Option<PrimitiveType>] {
        &self.fields
    }

    fn import_schema(&self, schema: &CompiledSchema) -> ImportSchema {
        let logical = schema.arrow_import_schema();
        let fields: Vec<_> = logical
            .fields()
            .iter()
            .zip(&self.fields)
            .map(|(field, source)| match source {
                Some(source) => Arc::new(arrow_schema::Field::new(
                    field.name(),
                    source.arrow_type(),
                    field.is_nullable(),
                )),
                None => Arc::clone(field),
            })
            .collect();
        ImportSchema::new(Arc::new(Schema::new(fields)))
    }

    pub(crate) fn plan(
        &self,
        schema: &CompiledSchema,
        cap: usize,
        workers: usize,
        summarize: bool,
    ) -> PyResult<WorkspacePlan> {
        let mut plan = WorkspacePlan::with_deferred_schema_issues(schema, cap, workers, summarize)
            .map_err(invalid_option)?;
        plan.required_bytes = plan
            .required_bytes
            .checked_add(self.scratch)
            .ok_or_else(|| invalid_option(CoreError::WorkspaceOverflow))?;
        plan.field_view_bytes = self.scratch;
        Ok(plan)
    }
}

pub(crate) fn column_blocker(
    schema: &CompiledSchema,
    index: usize,
    mapped: bool,
) -> Option<&'static str> {
    if schema.arrow_storage(index) != ArrowStorage::Flat {
        return Some("encoded_arrow_text");
    }
    if let Some(exact) = schema.exact_rules(index) {
        let layout = exact.layout();
        if mapped && !supports_rich(layout) {
            return Some("arrow_text_target");
        }
        if matches!(
            layout.kind,
            ExactKind::Interval(IntervalKind::YearMonth | IntervalKind::DayTime)
        ) {
            return Some("arrow_text_interval");
        }
    } else if mapped && schema.fields()[index].primitive.is_variable() {
        return Some("arrow_text_target");
    }
    None
}

fn unsupported(message: &'static str) -> PyErr {
    NativeUnsupportedInputError::new_err(message)
}

struct Scan<'a, 'py> {
    schema: &'a CompiledSchema,
    selected: &'a Selection,
    import_schema: std::cell::OnceCell<ImportSchema>,
    execution: ArrowExecution<'a>,
    reservation: Option<SchemaReservation>,
    output: Option<output::Table<'py>>,
    request: ArrowRequest,
    full_output_accounting: bool,
    defer_output_limit: bool,
    output_error: Option<PyErr>,
}

impl<'a, 'py> Scan<'a, 'py> {
    fn import_schema(&self) -> &ImportSchema {
        self.import_schema
            .get_or_init(|| self.selected.import_schema(self.schema))
    }

    fn check_schema(&mut self, py: Python<'_>, ffi: &FFI_ArrowSchema) -> PyResult<()> {
        let budget = self.request.metadata.memory_budget;
        let actual = RecordSchema::new(ffi).map_err(|error| map_core_error(py, error, budget))?;
        self.reservation
            .take()
            .expect("one schema per call")
            .require_match(
                py,
                self.schema,
                &actual,
                self.execution.plan(),
                budget,
                &self.selected.fields,
            )
    }

    fn batch(&mut self, py: Python<'py>, batch: &RecordBatch) -> PyResult<()> {
        let budget = self.request.metadata.memory_budget;
        if !self.full_output_accounting
            && let Some(table) = &mut self.output
        {
            // The older allocation-only ceiling is also used by the native
            // adapter's legacy entry point.
            py.detach(|| {
                licanius_core::check_text_buffers(self.schema, batch, &self.selected.fields)
            })
            .map_err(|error| map_core_error(py, error, budget))?;
            table.charge_converted(py, self.schema, &self.selected.fields, batch.num_rows())?;
        }
        py.detach(|| self.execution.add_text_batch(batch, &self.selected.fields))
            .map_err(|error| map_core_error(py, error, budget))?;
        if self.execution.has_findings() {
            if self.full_output_accounting {
                self.output = None;
            } else if let Some(table) = &mut self.output {
                table.discard()?;
            }
        } else if let Some(table) = &mut self.output
            && batch.num_rows() != 0
        {
            if self.full_output_accounting
                && let Err(error) =
                    table.charge_batch(py, self.schema, &self.selected.fields, batch)
            {
                if !self.defer_output_limit
                    || !error.is_instance_of::<crate::errors::NativeLimitExceededError>(py)
                {
                    return Err(error);
                }
                self.output_error = Some(error);
                self.output = None;
                return Ok(());
            }
            table
                .push(py, self.schema, &self.selected.fields, batch)
                .map_err(|error| output::construction_error(py, error))?;
        }
        Ok(())
    }

    fn stream(&mut self, source: &Bound<'py, PyAny>) -> PyResult<()> {
        let py = source.py();
        if let Some(export) = optional_protocol(source, intern!(py, "__arrow_c_stream__"))? {
            let capsule = export.call0()?;
            let mut stream = RecordStream::try_new(take_stream_capsule(py, &capsule)?)?;
            self.check_schema(py, &stream.read_schema()?)?;
            let mut batches = 0usize;
            loop {
                py.check_signals()?;
                if let Some(limit) = self.request.max_batches.filter(|&limit| batches >= limit) {
                    if stream.probe_batch()? {
                        return Err(InputLimit::Batches.exceeded(py, limit));
                    }
                    break;
                }
                let Some(array) = stream.next_array()? else {
                    break;
                };
                let batch = array::import_batch(array, self.import_schema())?;
                self.batch(py, &batch)?;
                batches = batches
                    .checked_add(1)
                    .ok_or_else(|| NativeCountOverflowError::new_err("batch count overflow"))?;
            }
        } else if let Some(export) = optional_protocol(source, intern!(py, "__arrow_c_array__"))? {
            let pair = export.call0()?;
            let (schema, array) = unpack_capsule_pair(&pair)?;
            self.check_schema(py, &take_schema_capsule(py, &schema)?)?;
            if self.request.max_batches == Some(0) {
                return Err(InputLimit::Batches.exceeded(py, 0));
            }
            let batch = array::import_batch(take_array_capsule(py, &array)?, self.import_schema())?;
            self.batch(py, &batch)?;
        } else {
            return Err(unsupported(
                "source implements neither Arrow capsule protocol",
            ));
        }
        py.check_signals()
    }
}

pub(crate) fn run(
    schema: &CompiledSchema,
    selected: Selection,
    names: &[Py<PyString>],
    source: &Bound<'_, PyAny>,
    request: ArrowRequest,
    limits: Option<(usize, Option<usize>)>,
    defer_output_limit: bool,
) -> PyResult<(Py<PyTuple>, Option<Py<PyAny>>)> {
    let py = source.py();
    let cap = request.metadata.max_errors;
    let budget = request.metadata.memory_budget;
    validate_count(cap)?;
    let required = selected
        .plan(schema, cap, request.workers, request.summarize)?
        .required_bytes;
    if required > budget {
        return Err(crate::errors::memory_budget_error(py, required, budget));
    }
    let (mut execution, issues) = ArrowExecution::try_new_with_deferred_schema_issues(
        schema,
        cap,
        request.workers,
        request.summarize,
        budget,
    )
    .map_err(|error| map_core_error(py, error, budget))?;
    execution
        .account_text_workspace(selected.scratch, budget)
        .map_err(|error| map_core_error(py, error, budget))?;
    let output = limits
        .map(|(limit, schema_bytes)| output::Table::new(py, limit, schema_bytes.unwrap_or(0)))
        .transpose()?;
    let mut call = Scan {
        schema,
        selected: &selected,
        import_schema: std::cell::OnceCell::new(),
        execution,
        output,
        full_output_accounting: limits.is_some_and(|(_, schema_bytes)| schema_bytes.is_some()),
        defer_output_limit,
        output_error: None,
        reservation: Some(SchemaReservation {
            max_errors: cap,
            issues,
            summarize: request.summarize,
        }),
        request,
    };
    match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| call.stream(source))) {
        Ok(Err(error)) if error.is_instance_of::<PyImportError>(py) => {
            let producer_error = NativeProducerError::new_err("producer or export callback failed");
            producer_error.set_cause(py, Some(error));
            return Err(producer_error);
        }
        Ok(result) => result?,
        Err(_) => {
            return Err(NativeProducerError::new_err(
                "native Arrow text scan failed after a panic",
            ));
        }
    }
    let report = call
        .execution
        .finish()
        .map_err(|error| map_core_error(py, error, budget))?;
    let typed = if report.error_count == 0 {
        if let Some(error) = call.output_error {
            return Err(error);
        }
        call.output
            .map(|table| {
                table
                    .finish(py, schema)
                    .map_err(|error| output::construction_error(py, error))
            })
            .transpose()?
    } else {
        None
    };
    Ok((
        render_validation_report(py, report, schema, names, None, None)?,
        typed,
    ))
}
