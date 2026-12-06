//! Bounded scanner for one flat JSON record array.
//!
//! JSON framing and values are scanned in Rust. Report-only calls retain no
//! Python rows or scalar objects. The source byte slice is borrowed for the
//! complete call and is never retained by the report.

mod output;
mod reader;
mod report;
mod validation;

use reader::{ContainerFrame, KeyEntry};
use validation::JsonScanner;

use std::mem::size_of;

use licanius_core::{
    ArrowStorage, BoundedText, CompiledSchema, ErrorCode, PatternScratch, PrimitiveType,
};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyBytes, PyDict, PyList, PyString};

use crate::errors::{
    NativeCountOverflowError, NativeJsonDocumentError, NativeLimitExceededError,
    NativeMemoryBudgetError, NativeSchemaError, NativeUnsupportedInputError, map_core_error,
    memory_budget_error,
};

const MAX_RECORD_BYTES: usize = 1_048_576;
const MAX_STRING_TOKEN_BYTES: usize = 262_144;
const MAX_NUMBER_TOKEN_BYTES: usize = 1_024;
const MAX_DEPTH: usize = 32;
const MAX_RECORD_MEMBERS: usize = 4_096;

struct PendingExtra {
    name: BoundedText<256>,
}

struct JsonIssue {
    row: u64,
    field_index: Option<u32>,
    extra_name: Option<u32>,
    code: ErrorCode,
}

struct JsonWorkspace {
    samples: Vec<JsonIssue>,
    pending_extras: Vec<PendingExtra>,
    extra_names: Vec<BoundedText<256>>,
    field_codes: Vec<Option<ErrorCode>>,
    seen_fields: Vec<bool>,
    output_values: Vec<Option<Py<PyAny>>>,
    reader: reader::ReaderWorkspace,
    pattern: PatternScratch,
    pending_extra_count: u64,
    rows_examined: u64,
    error_count: u64,
    max_errors: usize,
    output: bool,
}

impl JsonWorkspace {
    fn components(
        schema: &CompiledSchema,
        max_errors: usize,
        output: bool,
    ) -> Option<JsonComponents> {
        let fields = schema.fields().len();
        Some(JsonComponents {
            report: size_of::<Self>(),
            sample: max_errors.checked_mul(size_of::<JsonIssue>())?,
            extra_samples: max_errors
                .checked_mul(size_of::<PendingExtra>())?
                .checked_add(max_errors.checked_mul(size_of::<BoundedText<256>>())?)?,
            field_view: fields
                .checked_mul(size_of::<Option<ErrorCode>>())?
                .checked_add(fields.checked_mul(size_of::<bool>())?)?,
            conversion: if output {
                fields.checked_mul(size_of::<Option<Py<PyAny>>>())?
            } else {
                0
            },
            json_string: MAX_STRING_TOKEN_BYTES,
            json_keys: MAX_RECORD_BYTES
                .checked_add(MAX_RECORD_MEMBERS.checked_mul(size_of::<KeyEntry>())?)?,
            json_state: (MAX_DEPTH + 1).checked_mul(size_of::<ContainerFrame>())?,
            text_scratch: PatternScratch::required_bytes(schema.max_pattern_states())?,
        })
    }

    fn required_bytes(schema: &CompiledSchema, max_errors: usize, output: bool) -> Option<usize> {
        Self::components(schema, max_errors, output)?.total()
    }

    fn try_new(
        schema: &CompiledSchema,
        max_errors: usize,
        output: bool,
        memory_budget: usize,
        py: Python<'_>,
    ) -> PyResult<Self> {
        let required = Self::required_bytes(schema, max_errors, output).ok_or_else(|| {
            NativeMemoryBudgetError::new_err("managed JSON workspace size overflow")
        })?;
        if required > memory_budget {
            return Err(memory_budget_error(py, required, memory_budget));
        }

        let mut workspace = Self {
            samples: Vec::new(),
            pending_extras: Vec::new(),
            extra_names: Vec::new(),
            field_codes: Vec::new(),
            seen_fields: Vec::new(),
            output_values: Vec::new(),
            reader: reader::ReaderWorkspace::try_new(py, required, memory_budget)?,
            pattern: PatternScratch::try_new(schema.max_pattern_states())
                .map_err(|error| map_core_error(py, error, memory_budget))?,
            pending_extra_count: 0,
            rows_examined: 0,
            error_count: 0,
            max_errors,
            output,
        };
        workspace
            .samples
            .try_reserve_exact(max_errors)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace
            .pending_extras
            .try_reserve_exact(max_errors)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace
            .extra_names
            .try_reserve_exact(max_errors)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace
            .field_codes
            .try_reserve_exact(schema.fields().len())
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace.field_codes.resize(schema.fields().len(), None);
        workspace
            .seen_fields
            .try_reserve_exact(schema.fields().len())
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace.seen_fields.resize(schema.fields().len(), false);
        if output {
            workspace
                .output_values
                .try_reserve_exact(schema.fields().len())
                .map_err(|_| memory_budget_error(py, required, memory_budget))?;
            workspace
                .output_values
                .resize_with(schema.fields().len(), || None);
        }
        let actual = workspace.managed_bytes();
        if actual > memory_budget {
            return Err(memory_budget_error(py, actual, memory_budget));
        }
        Ok(workspace)
    }

    fn managed_bytes(&self) -> usize {
        size_of::<Self>()
            + self.samples.capacity() * size_of::<JsonIssue>()
            + self.pending_extras.capacity() * size_of::<PendingExtra>()
            + self.extra_names.capacity() * size_of::<BoundedText<256>>()
            + self.field_codes.capacity() * size_of::<Option<ErrorCode>>()
            + self.seen_fields.capacity() * size_of::<bool>()
            + self.output_values.capacity() * size_of::<Option<Py<PyAny>>>()
            + self.reader.managed_bytes()
            + self.pattern.bytes()
    }

    fn begin_row(&mut self) {
        self.pending_extras.clear();
        self.pending_extra_count = 0;
        self.reader.begin_row();
        self.field_codes.fill(None);
        self.seen_fields.fill(false);
        self.output_values
            .iter_mut()
            .for_each(|value| *value = None);
    }

    fn record(&mut self, row: u64, field_index: Option<u32>, code: ErrorCode) -> Result<(), ()> {
        self.error_count = self.error_count.checked_add(1).ok_or(())?;
        if self.samples.len() < self.max_errors {
            self.samples.push(JsonIssue {
                row,
                field_index,
                extra_name: None,
                code,
            });
        }
        Ok(())
    }

    fn finish_object_row(&mut self, row: u64) -> Result<(), ()> {
        let mut row_valid = true;
        for index in 0..self.field_codes.len() {
            let code = if self.seen_fields[index] {
                self.field_codes[index]
            } else {
                Some(ErrorCode::MissingField)
            };
            if let Some(code) = code {
                row_valid = false;
                self.record(row, Some(index as u32), code)?;
            }
        }
        self.error_count = self
            .error_count
            .checked_add(self.pending_extra_count)
            .ok_or(())?;
        if self.pending_extra_count != 0 {
            row_valid = false;
        }
        for pending in self.pending_extras.drain(..) {
            if self.samples.len() >= self.max_errors {
                break;
            }
            let name_index = self.extra_names.len() as u32;
            self.extra_names.push(pending.name);
            self.samples.push(JsonIssue {
                row,
                field_index: None,
                extra_name: Some(name_index),
                code: ErrorCode::ExtraField,
            });
        }
        if !row_valid {
            self.output_values
                .iter_mut()
                .for_each(|value| *value = None);
        }
        Ok(())
    }

    fn record_invalid_row(&mut self, row: u64) -> Result<(), ()> {
        self.record(row, None, ErrorCode::InvalidRow)
    }

    fn push_extra(&mut self, name: BoundedText<256>) -> Result<(), JsonError> {
        self.pending_extra_count = self
            .pending_extra_count
            .checked_add(1)
            .ok_or(JsonError::CountOverflow)?;
        if self.pending_extras.len() < self.max_errors {
            self.pending_extras.push(PendingExtra { name });
        }
        Ok(())
    }
}

pub(super) struct JsonComponents {
    pub(super) report: usize,
    pub(super) sample: usize,
    pub(super) extra_samples: usize,
    pub(super) field_view: usize,
    pub(super) conversion: usize,
    pub(super) json_string: usize,
    pub(super) json_keys: usize,
    pub(super) json_state: usize,
    pub(super) text_scratch: usize,
}

impl JsonComponents {
    pub(super) fn total(&self) -> Option<usize> {
        [
            self.report,
            self.sample,
            self.extra_samples,
            self.field_view,
            self.conversion,
            self.json_string,
            self.json_keys,
            self.json_state,
            self.text_scratch,
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
    }
}

#[derive(Debug)]
enum JsonError {
    Document { code: &'static str, offset: usize },
    Limit { name: &'static str, value: usize },
    CountOverflow,
    Python(PyErr),
}

pub(super) struct JsonOptions {
    pub(super) max_errors: usize,
    pub(super) memory_budget: usize,
    pub(super) max_rows: Option<usize>,
    pub(super) coerce: bool,
    pub(super) output: bool,
}

pub(super) fn check_supported_schema(schema: &CompiledSchema) -> PyResult<()> {
    if schema.fields().iter().enumerate().any(|(index, field)| {
        schema.arrow_storage(index) != ArrowStorage::Flat
            || matches!(
                field.primitive,
                PrimitiveType::Binary | PrimitiveType::LargeBinary
            )
    }) {
        return Err(NativeSchemaError::new_err(
            "native JSON supports unencoded text, Boolean, and numeric scalar fields",
        ));
    }
    Ok(())
}

pub(super) fn estimate_workspace(
    schema: &CompiledSchema,
    max_errors: usize,
    output: bool,
) -> PyResult<JsonComponents> {
    check_supported_schema(schema)?;
    JsonWorkspace::components(schema, max_errors, output)
        .ok_or_else(|| NativeMemoryBudgetError::new_err("managed JSON workspace size overflow"))
}

pub(super) fn validate(
    schema: &CompiledSchema,
    field_keys: &[Py<PyString>],
    source: &Bound<'_, PyAny>,
    options: JsonOptions,
) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
    let py = source.py();
    check_supported_schema(schema)?;
    let bytes = source.cast_exact::<PyBytes>().map_err(|_| {
        NativeUnsupportedInputError::new_err("JSON validation requires exact immutable UTF-8 bytes")
    })?;
    let mut workspace = JsonWorkspace::try_new(
        schema,
        options.max_errors,
        options.output,
        options.memory_budget,
        py,
    )?;
    let mut scanner = JsonScanner::new(
        bytes.as_bytes(),
        schema,
        field_keys,
        &mut workspace,
        py,
        options,
    );
    scanner.scan().map_err(|error| match error {
        JsonError::Document { code, offset } => {
            let exception = NativeJsonDocumentError::new_err(format!("{code} at byte {offset}"));
            let value = exception.value(py);
            let _ = value.setattr("code", code);
            let _ = value.setattr("byte_offset", offset);
            exception
        }
        JsonError::Limit { name, value } => {
            let exception = NativeLimitExceededError::new_err(format!("{name} exceeded ({value})"));
            let object = exception.value(py);
            let _ = object.setattr("limit_name", name);
            let _ = object.setattr("limit", value);
            exception
        }
        JsonError::CountOverflow => {
            NativeCountOverflowError::new_err("JSON row or error count overflow")
        }
        JsonError::Python(error) => error,
    })?;
    let output_rows = scanner.take_output_rows();
    drop(scanner);
    Ok((report::render(&workspace, py, schema)?, output_rows))
}
