//! Bounded scanner for one flat JSON record array.
//!
//! JSON framing and values are scanned in Rust. Report-only calls retain no
//! Python rows or scalar objects. The source byte slice is borrowed for the
//! complete call and is never retained by the report.

mod nested;
mod output;
mod reader;
mod report;
mod validation;

use reader::{ReadError, ReaderWorkspace};
use validation::JsonScanner;

use std::mem::size_of;

use licanius_core::{
    ArrowStorage, BoundedText, CompiledSchema, ErrorCode, PatternScratch, PrimitiveType,
    checked_count_add, prefix_has_room,
};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyBytes, PyDict, PyList, PyString};

use crate::errors::{
    NativeCountOverflowError, NativeJsonDocumentError, NativeLimitExceededError,
    NativeMemoryBudgetError, NativeSchemaError, NativeUnsupportedInputError, map_core_error,
    memory_budget_error,
};

struct PendingExtra {
    name: BoundedText<256>,
}

struct JsonIssue {
    row: u64,
    field_index: Option<u32>,
    extra_name: Option<u32>,
    code: ErrorCode,
}

const PREDICTED_POSITIONS: usize = 8;
const PRESENCE_MASK_FIELDS: usize = u64::BITS as usize;
const KEY_LOOKUP_SLOTS: usize = 128;
const NO_KEY: u8 = u8::MAX;

struct JsonWorkspace {
    output_text_cache: output::OutputTextCache,
    key_lookup: [u8; KEY_LOOKUP_SLOTS],
    key_predictions: [[Option<u32>; 2]; PREDICTED_POSITIONS],
    samples: Vec<JsonIssue>,
    pending_extras: Vec<PendingExtra>,
    extra_names: Vec<BoundedText<256>>,
    field_codes: Vec<Option<ErrorCode>>,
    seen_fields: Vec<bool>,
    output_values: Vec<Option<Py<PyAny>>>,
    reader: ReaderWorkspace,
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
        let seen_capacity = if fields <= PRESENCE_MASK_FIELDS {
            0
        } else {
            fields
        };
        let (json_string, json_keys, json_state) = ReaderWorkspace::planned_bytes()?;
        Some(JsonComponents {
            max_errors,
            field_capacity: fields,
            seen_capacity,
            output_capacity: if output { fields } else { 0 },
            output,
            sample_capacity: max_errors,
            extra_capacity: max_errors,
            report: size_of::<Self>(),
            sample: max_errors.checked_mul(size_of::<JsonIssue>())?,
            extra_samples: max_errors
                .checked_mul(size_of::<PendingExtra>())?
                .checked_add(max_errors.checked_mul(size_of::<BoundedText<256>>())?)?,
            field_view: fields
                .checked_mul(size_of::<Option<ErrorCode>>())?
                .checked_add(seen_capacity.checked_mul(size_of::<bool>())?)?,
            conversion: if output {
                fields.checked_mul(size_of::<Option<Py<PyAny>>>())?
            } else {
                0
            },
            json_string,
            json_keys,
            json_state,
            nested_path_bytes: 0,
            member_span_bytes: 0,
            text_scratch: PatternScratch::required_bytes(schema.max_pattern_states())?,
        })
    }

    fn try_new(
        schema: &CompiledSchema,
        plan: JsonComponents,
        memory_budget: usize,
        py: Python<'_>,
    ) -> PyResult<Self> {
        let required = plan.total().ok_or_else(|| {
            NativeMemoryBudgetError::new_err("managed JSON workspace size overflow")
        })?;
        if required > memory_budget {
            return Err(memory_budget_error(py, required, memory_budget));
        }

        let mut workspace = Self {
            output_text_cache: Default::default(),
            key_lookup: [NO_KEY; KEY_LOOKUP_SLOTS],
            key_predictions: [[None; 2]; PREDICTED_POSITIONS],
            samples: Vec::new(),
            pending_extras: Vec::new(),
            extra_names: Vec::new(),
            field_codes: Vec::new(),
            seen_fields: Vec::new(),
            output_values: Vec::new(),
            reader: ReaderWorkspace::try_new()
                .map_err(|_| memory_budget_error(py, required, memory_budget))?,
            pattern: PatternScratch::try_new(schema.max_pattern_states())
                .map_err(|error| map_core_error(py, error, memory_budget))?,
            pending_extra_count: 0,
            rows_examined: 0,
            error_count: 0,
            max_errors: plan.max_errors,
            output: plan.output,
        };
        workspace
            .samples
            .try_reserve_exact(plan.sample_capacity)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace
            .pending_extras
            .try_reserve_exact(plan.extra_capacity)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace
            .extra_names
            .try_reserve_exact(plan.extra_capacity)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace
            .field_codes
            .try_reserve_exact(plan.field_capacity)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace.field_codes.resize(plan.field_capacity, None);
        workspace
            .seen_fields
            .try_reserve_exact(plan.seen_capacity)
            .map_err(|_| memory_budget_error(py, required, memory_budget))?;
        workspace.seen_fields.resize(plan.seen_capacity, false);
        if plan.output {
            workspace
                .output_values
                .try_reserve_exact(plan.output_capacity)
                .map_err(|_| memory_budget_error(py, required, memory_budget))?;
            workspace
                .output_values
                .resize_with(plan.output_capacity, || None);
        }
        let actual = workspace.checked_managed_bytes().ok_or_else(|| {
            NativeMemoryBudgetError::new_err("managed JSON workspace size overflow")
        })?;
        if actual > memory_budget {
            return Err(memory_budget_error(py, actual, memory_budget));
        }
        Ok(workspace)
    }

    fn managed_bytes(&self) -> usize {
        self.checked_managed_bytes()
            .expect("JSON workspace accounting was checked during reservation")
    }

    fn checked_managed_bytes(&self) -> Option<usize> {
        [
            size_of::<Self>(),
            self.samples
                .capacity()
                .checked_mul(size_of::<JsonIssue>())?,
            self.pending_extras
                .capacity()
                .checked_mul(size_of::<PendingExtra>())?,
            self.extra_names
                .capacity()
                .checked_mul(size_of::<BoundedText<256>>())?,
            self.field_codes
                .capacity()
                .checked_mul(size_of::<Option<ErrorCode>>())?,
            self.seen_fields.capacity().checked_mul(size_of::<bool>())?,
            self.output_values
                .capacity()
                .checked_mul(size_of::<Option<Py<PyAny>>>())?,
            self.reader.managed_bytes(),
            self.pattern.bytes(),
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
    }

    fn begin_row(&mut self) {
        self.pending_extras.clear();
        self.pending_extra_count = 0;
        self.seen_fields.fill(false);
    }

    fn record(&mut self, row: u64, field_index: Option<u32>, code: ErrorCode) -> Result<(), ()> {
        self.error_count = checked_count_add(self.error_count, 1).ok_or(())?;
        if prefix_has_room(self.samples.len(), self.max_errors) {
            self.samples.push(JsonIssue {
                row,
                field_index,
                extra_name: None,
                code,
            });
        }
        Ok(())
    }

    fn finish_object_row(&mut self, row: u64, presence: Option<u64>) -> Result<(), ()> {
        for index in 0..self.field_codes.len() {
            let seen = match presence {
                Some(mask) => mask & (1 << index) != 0,
                None => self.seen_fields[index],
            };
            // Every seen field has written its code for this row.
            let code = if seen {
                self.field_codes[index]
            } else {
                Some(ErrorCode::MissingField)
            };
            if let Some(code) = code {
                self.record(row, Some(index as u32), code)?;
            }
        }
        self.error_count =
            checked_count_add(self.error_count, self.pending_extra_count).ok_or(())?;
        for pending in self.pending_extras.drain(..) {
            if !prefix_has_room(self.samples.len(), self.max_errors) {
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
        Ok(())
    }

    fn record_invalid_row(&mut self, row: u64) -> Result<(), ()> {
        self.record(row, None, ErrorCode::InvalidRow)
    }

    fn push_extra(&mut self, name: BoundedText<256>) -> Result<(), JsonError> {
        self.pending_extra_count =
            checked_count_add(self.pending_extra_count, 1).ok_or(JsonError::CountOverflow)?;
        if prefix_has_room(self.pending_extras.len(), self.max_errors) {
            self.pending_extras.push(PendingExtra { name });
        }
        Ok(())
    }
}

pub(super) struct JsonComponents {
    max_errors: usize,
    field_capacity: usize,
    seen_capacity: usize,
    output_capacity: usize,
    output: bool,
    sample_capacity: usize,
    extra_capacity: usize,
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
            self.nested_path_bytes,
            self.member_span_bytes,
            self.text_scratch,
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
    }
}

#[derive(Debug)]
enum JsonError {
    Reader(ReadError),
    CountOverflow,
    Python(PyErr),
}

impl From<ReadError> for JsonError {
    fn from(error: ReadError) -> Self {
        Self::Reader(error)
    }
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
    nested_schema: Option<&crate::rows::nested::NestedSchema>,
    max_errors: usize,
    output: bool,
) -> PyResult<JsonComponents> {
    if let Some(nested_schema) = nested_schema {
        return nested::estimate_workspace(schema, nested_schema, max_errors, output);
    }
    check_supported_schema(schema)?;
    plan_workspace(schema, max_errors, output)
}

fn plan_workspace(
    schema: &CompiledSchema,
    max_errors: usize,
    output: bool,
) -> PyResult<JsonComponents> {
    JsonWorkspace::components(schema, max_errors, output)
        .ok_or_else(|| NativeMemoryBudgetError::new_err("managed JSON workspace size overflow"))
}

pub(super) fn validate(
    schema: &CompiledSchema,
    nested_schema: Option<&crate::rows::nested::NestedSchema>,
    field_keys: &[Py<PyString>],
    source: &Bound<'_, PyAny>,
    options: JsonOptions,
) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
    if let Some(nested_schema) = nested_schema {
        return nested::validate(schema, nested_schema, source, options);
    }
    let py = source.py();
    check_supported_schema(schema)?;
    let bytes = source.cast_exact::<PyBytes>().map_err(|_| {
        NativeUnsupportedInputError::new_err("JSON validation requires exact immutable UTF-8 bytes")
    })?;
    let plan = plan_workspace(schema, options.max_errors, options.output)?;
    let mut workspace = JsonWorkspace::try_new(schema, plan, options.memory_budget, py)?;
    let mut scanner = JsonScanner::new(
        bytes.as_bytes(),
        schema,
        field_keys,
        &mut workspace,
        py,
        options,
    );
    scanner.scan().map_err(|error| match error {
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
        JsonError::Reader(ReadError::Interrupted) => crate::scan_signal_error(None),
        JsonError::CountOverflow | JsonError::Reader(ReadError::CountOverflow) => {
            NativeCountOverflowError::new_err("JSON row or error count overflow")
        }
        JsonError::Python(error) => error,
    })?;
    let output_rows = scanner.take_output_rows();
    drop(scanner);
    Ok((report::render(&workspace, py, schema)?, output_rows))
}
