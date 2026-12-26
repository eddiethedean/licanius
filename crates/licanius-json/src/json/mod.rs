//! Bounded scanner for one flat JSON record array.
//!
//! JSON framing and values are scanned in Rust. Report-only calls retain no
//! Python rows or scalar objects. The source byte slice is borrowed for the
//! complete call and is never retained by the report.
use crate::row_engine as licanius_core;

mod nested;
mod output;
mod predicate;
use licanius_engine::json_reader as reader;
mod schema;
pub(super) use schema::{Binding, NestedJsonFields};
mod report;
mod summary;
mod text;
mod validation;

use crate::nested_schema::NestedDeclaration;
use output::{BASE_TEXT_SLOTS, LARGE_TEXT_SLOTS};
use reader::{JsonReader, ReadError};
use validation::{FlatOutput, JsonScanner, JsonWorkspace};

use std::mem::size_of;

use licanius_core::{ArrowStorage, CompiledSchema, CoreError, PrimitiveType};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyBytes, PyList, PyString, PyTuple};

use crate::errors::{
    NativeCountOverflowError, NativeInvalidOptionError, NativeJsonDocumentError,
    NativeLimitExceededError, NativeMemoryBudgetError, NativeSchemaError,
    NativeUnsupportedInputError, map_core_error, memory_budget_error,
};

pub(super) struct JsonComponents {
    max_errors: usize,
    field_capacity: usize,
    seen_capacity: usize,
    output_capacity: usize,
    sample_capacity: usize,
    extra_capacity: usize,
    pub(super) summary: usize,
    pub(super) report: usize,
    pub(super) sample: usize,
    pub(super) extra_samples: usize,
    pub(super) field_view: usize,
    pub(super) conversion: usize,
    pub(super) json_string: usize,
    pub(super) json_keys: usize,
    pub(super) json_state: usize,
    pub(super) nested_path_bytes: usize,
    pub(super) member_span_bytes: usize,
    pub(super) predicate_bytes: usize,
    pub(super) text_scratch: usize,
}

impl JsonComponents {
    pub(super) fn total(&self) -> Option<usize> {
        [
            self.summary,
            self.report,
            self.sample,
            self.extra_samples,
            self.field_view,
            self.conversion,
            self.json_string,
            self.json_keys,
            self.json_state,
            self.nested_path_bytes,
            self.member_span_bytes,
            self.predicate_bytes,
            self.text_scratch,
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
    }
}

#[derive(Debug)]
enum JsonError<E> {
    Reader(ReadError),
    CountOverflow,
    Core(CoreError),
    Output(E),
}

impl<E> From<ReadError> for JsonError<E> {
    fn from(error: ReadError) -> Self {
        Self::Reader(error)
    }
}

#[derive(Clone, Copy)]
pub(super) struct JsonOptions {
    pub(super) max_errors: usize,
    pub(super) memory_budget: usize,
    pub(super) max_rows: Option<usize>,
    pub(super) coerce: bool,
    pub(super) summarize: bool,
    pub(super) output: bool,
    /// Ceiling on the least accounted output, checked as the output grows.
    pub(super) max_output_bytes: Option<usize>,
    pub(super) large_string_cache: bool,
}

pub(super) fn large_string_cache_unavailable() -> PyErr {
    NativeInvalidOptionError::new_err("large_string_cache requires nested JSON output")
}

pub(super) fn check_supported_schema(schema: &CompiledSchema) -> PyResult<()> {
    if (0..schema.fields().len()).any(|index| schema.arrow_storage(index) != ArrowStorage::Flat) {
        return Err(NativeSchemaError::new_err(
            "native JSON requires unencoded scalar fields",
        ));
    }
    Ok(())
}

pub(super) fn estimate_workspace(
    schema: &CompiledSchema,
    nested_schema: Option<&NestedDeclaration>,
    max_errors: usize,
    output: bool,
    large_string_cache: bool,
    summarize: bool,
) -> PyResult<JsonComponents> {
    if let Some(nested_schema) = nested_schema {
        check_supported_schema(schema)?;
        let conversion = match (output, large_string_cache) {
            (true, true) => size_of::<output::NestedOutputCache<LARGE_TEXT_SLOTS>>(),
            (true, false) => size_of::<output::NestedOutputCache<BASE_TEXT_SLOTS>>(),
            (false, _) => 0,
        };
        let mut plan = nested::estimate_workspace(schema, nested_schema, max_errors, conversion)
            .map_err(NativeMemoryBudgetError::new_err)?;
        if summarize {
            plan.summary = summary::Summary::required(
                nested_schema.logical.root_field_count(),
                nested_schema.json.checkpoints.len(),
            )
            .ok_or_else(|| NativeMemoryBudgetError::new_err("JSON summary size overflow"))?;
        }
        return Ok(plan);
    }
    check_supported_schema(schema)?;
    plan_workspace(schema, max_errors, output, summarize)
}

fn plan_workspace(
    schema: &CompiledSchema,
    max_errors: usize,
    output: bool,
    summarize: bool,
) -> PyResult<JsonComponents> {
    let output_bytes = if output {
        output::JsonOutputBuilder::planned_bytes(schema.fields().len()).ok_or_else(|| {
            NativeMemoryBudgetError::new_err("managed JSON workspace size overflow")
        })?
    } else {
        0
    };
    let mut plan = JsonWorkspace::components(schema, max_errors, output_bytes)
        .ok_or_else(|| NativeMemoryBudgetError::new_err("managed JSON workspace size overflow"))?;
    if summarize {
        plan.summary = summary::Summary::required(schema.fields().len(), 0)
            .ok_or_else(|| NativeMemoryBudgetError::new_err("JSON summary size overflow"))?;
    }
    Ok(plan)
}

pub(super) fn validate(
    schema: &CompiledSchema,
    nested_schema: Option<&crate::nested_schema::NestedDeclaration>,
    field_keys: &[Py<PyString>],
    source: &Bound<'_, PyAny>,
    options: JsonOptions,
) -> PyResult<(Py<PyTuple>, Option<Py<PyList>>)> {
    if let Some(nested_schema) = nested_schema {
        return validate_nested(schema, nested_schema, source, options);
    }
    if options.large_string_cache {
        return Err(large_string_cache_unavailable());
    }
    let py = source.py();
    check_supported_schema(schema)?;
    let bytes = source.cast_exact::<PyBytes>().map_err(|_| {
        NativeUnsupportedInputError::new_err("JSON validation requires exact immutable UTF-8 bytes")
    })?;
    let plan = plan_workspace(
        schema,
        options.max_errors,
        options.output,
        options.summarize,
    )?;
    let required = plan
        .total()
        .ok_or_else(|| NativeMemoryBudgetError::new_err("managed JSON workspace size overflow"))?;
    if required > options.memory_budget {
        return Err(memory_budget_error(py, required, options.memory_budget));
    }
    let mut output = options
        .output
        .then(|| output::JsonOutputBuilder::new(py, plan.output_capacity, options.max_output_bytes))
        .transpose()
        .map_err(|_| memory_budget_error(py, required, options.memory_budget))?;
    let output_bytes = output
        .as_ref()
        .map_or(0, output::JsonOutputBuilder::scratch_bytes);
    let mut workspace = JsonWorkspace::try_new(schema, plan, options.memory_budget, output_bytes)
        .map_err(|error| map_core_error(py, error, options.memory_budget))?;
    let mut send_output = |event: FlatOutput<'_>| {
        let builder = output
            .as_mut()
            .ok_or_else(|| crate::errors::internal_error("JSON output was not reserved"))?;
        match event {
            FlatOutput::Value(index, value) => builder.stage(index, value),
            FlatOutput::Row => builder.append_row(field_keys),
            FlatOutput::Discard => {
                builder.discard();
                Ok(())
            }
        }
    };
    JsonScanner::new(
        bytes.as_bytes(),
        schema,
        &mut workspace,
        options,
        options.output.then_some(&mut send_output),
    )
    .scan()
    .map_err(|error| map_scan_error(py, error, None, options.memory_budget, |error| error))?;
    let output_rows = if workspace.error_count == 0 {
        output
            .map(output::JsonOutputBuilder::into_rows)
            .transpose()?
            .flatten()
    } else {
        None
    };
    Ok((report::render(&workspace, py, schema)?, output_rows))
}

fn validate_nested(
    schema: &CompiledSchema,
    declaration: &NestedDeclaration,
    source: &Bound<'_, PyAny>,
    options: JsonOptions,
) -> PyResult<(Py<PyTuple>, Option<Py<PyList>>)> {
    let nested = &declaration.logical;
    let py = source.py();
    let bytes = source.cast_exact::<PyBytes>().map_err(|_| {
        NativeUnsupportedInputError::new_err("JSON validation requires exact immutable UTF-8 bytes")
    })?;
    let plan = estimate_workspace(
        schema,
        Some(declaration),
        options.max_errors,
        options.output,
        options.large_string_cache,
        options.summarize,
    )?;
    let mut workspace =
        nested::Workspace::new(schema, &declaration.json, plan, options.memory_budget)
            .map_err(|error| map_core_error(py, error, options.memory_budget))?;
    let payload = bytes.as_bytes();
    py.check_signals()?;
    let output = if options.output {
        if options.large_string_cache {
            normalize_nested::<LARGE_TEXT_SLOTS>(
                py,
                schema,
                declaration,
                payload,
                options,
                &mut workspace,
            )?
        } else {
            normalize_nested::<BASE_TEXT_SLOTS>(
                py,
                schema,
                declaration,
                payload,
                options,
                &mut workspace,
            )?
        }
    } else {
        let mut signal = None;
        // The attached owner of these exact immutable bytes outlives the
        // detached borrow. ReportOnly carries no Python objects.
        let result = py.detach(|| {
            nested::Scanner {
                reader: JsonReader::with_checkpoint(payload, || {
                    crate::check_scan_signals(&mut signal)
                }),
                schema,
                nested,
                json_fields: &declaration.json,
                workspace: &mut workspace,
                builder: nested::ReportOnly,
                coerce: options.coerce,
                max_rows: options.max_rows,
                output: None,
            }
            .scan()
        });
        result.map_err(|error| {
            map_scan_error(py, error, signal, options.memory_budget, |err| match err {})
        })?;
        None
    };
    py.check_signals()?;
    let report = report::render_nested(py, nested, &workspace, schema.predicates())?;
    Ok((report, output))
}

// Separate stack frames keep the larger inline array out of default calls.
#[inline(never)]
fn normalize_nested<const SLOTS: usize>(
    py: Python<'_>,
    schema: &CompiledSchema,
    declaration: &NestedDeclaration,
    payload: &[u8],
    options: JsonOptions,
    workspace: &mut nested::Workspace,
) -> PyResult<Option<Py<PyList>>> {
    let mut signal = None;
    let mut scanner = nested::Scanner {
        reader: JsonReader::with_checkpoint(payload, || crate::check_scan_signals(&mut signal)),
        schema,
        nested: &declaration.logical,
        json_fields: &declaration.json,
        workspace,
        builder: output::PythonOutput(
            py,
            &declaration.python_names,
            output::NestedOutputCache::<SLOTS>::new(),
            output::OutputCharge::new(options.max_output_bytes),
        ),
        coerce: options.coerce,
        max_rows: options.max_rows,
        output: Some(PyList::empty(py)),
    };
    scanner.builder.start();
    let result = scanner.scan();
    let output = scanner.output.map(Bound::unbind);
    let charge = scanner.builder.3;
    result.map_err(|error| map_scan_error(py, error, signal, options.memory_budget, |err| err))?;
    if workspace.error_count == 0 {
        charge.finish(py)?;
    }
    Ok(output)
}

fn map_scan_error<E>(
    py: Python<'_>,
    error: JsonError<E>,
    signal: Option<PyErr>,
    memory_budget: usize,
    output_error: impl FnOnce(E) -> PyErr,
) -> PyErr {
    match error {
        JsonError::Reader(ReadError::Document { code, offset }) => {
            let exception = NativeJsonDocumentError::new_err(format!("{code} at byte {offset}"));
            let value = exception.value(py);
            let _ = value.setattr("code", code);
            let _ = value.setattr("byte_offset", offset);
            exception
        }
        JsonError::Reader(ReadError::Limit { name, value }) => {
            let exception = NativeLimitExceededError::new_err(format!("{name} exceeded ({value})"));
            let object = exception.value(py);
            let _ = object.setattr("limit_name", name);
            let _ = object.setattr("limit", value);
            exception
        }
        JsonError::Reader(ReadError::CountOverflow) | JsonError::CountOverflow => {
            NativeCountOverflowError::new_err("JSON row or error count overflow")
        }
        JsonError::Reader(ReadError::Interrupted) => crate::scan_signal_error(signal),
        JsonError::Core(error) => map_core_error(py, error, memory_budget),
        JsonError::Output(error) => output_error(error),
    }
}
fn is_numeric_or_bool(primitive: PrimitiveType) -> bool {
    matches!(
        primitive,
        PrimitiveType::UInt8
            | PrimitiveType::UInt16
            | PrimitiveType::UInt32
            | PrimitiveType::UInt64
            | PrimitiveType::Int8
            | PrimitiveType::Int16
            | PrimitiveType::Int32
            | PrimitiveType::Int64
            | PrimitiveType::Float32
            | PrimitiveType::Float64
            | PrimitiveType::Bool
    )
}
