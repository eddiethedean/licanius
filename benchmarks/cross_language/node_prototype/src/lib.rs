//! Benchmark-only Node-API bridge for trusted, uncompressed Arrow IPC streams.
#![deny(unsafe_code)]

use std::panic::{AssertUnwindSafe, catch_unwind};

use arrow_array::RecordBatch;
use arrow_buffer::Buffer;
use arrow_ipc::reader::StreamDecoder;
use arrow_ipc::{MessageHeader, root_as_message};
use arrow_schema::extension::EXTENSION_TYPE_NAME_KEY;
use arrow_schema::{DataType, Schema, SchemaRef};
use licanius_core::{
    ArrowExecution, Bound, BoundValue, CompiledSchema, CoreError, FieldRules, FieldSpec,
    PrimitiveType, SchemaBudget, SchemaIssue, ValidationReport, WorkspacePlan, bounded_text,
    check_record_root, compare_schema,
};
use napi::bindgen_prelude::BufferSlice;
use napi::{Error, Result};
use napi_derive::napi;

const MAX_IPC_BYTES: usize = 128 * 1024 * 1024;
const MAX_FIELDS: usize = 64;
const MAX_BATCHES: usize = 4096;
const CONTINUATION: [u8; 4] = [255; 4];
const INCOMPLETE_IPC: &str = "expected a complete Arrow IPC stream of at most 128 MiB";

#[napi(object)]
pub struct FieldDeclaration {
    pub name: String,
    pub kind: String,
    pub nullable: Option<bool>,
    pub minimum: Option<String>,
    pub maximum: Option<String>,
}

#[napi(object)]
pub struct Options {
    pub max_errors: Option<f64>,
    pub memory_budget: Option<f64>,
    pub workers: Option<f64>,
}

#[derive(Clone, Copy)]
struct RunOptions {
    cap: usize,
    budget: usize,
    workers: usize,
}

impl RunOptions {
    fn parse(options: Option<Options>) -> Result<Self> {
        let options = options.unwrap_or(Options {
            max_errors: None,
            memory_budget: None,
            workers: None,
        });
        Ok(Self {
            cap: option_int("maxErrors", options.max_errors, 100, 1024)?,
            budget: option_int(
                "memoryBudget",
                options.memory_budget,
                64 * 1024 * 1024,
                u32::MAX as usize,
            )?,
            workers: option_int("workers", options.workers, 1, 64)?,
        })
    }
}

#[napi(object)]
pub struct Finding {
    pub row: f64,
    pub field_index: u32,
    pub code: String,
}

#[napi(object)]
pub struct Report {
    pub rows_examined: f64,
    pub error_count: f64,
    pub valid: bool,
    pub truncated: bool,
    pub errors: Vec<Finding>,
    pub managed_bytes: f64,
    pub effective_workers: u32,
    pub simd_backends: Vec<String>,
}

#[napi]
pub struct PreparedArrow {
    schema: SchemaRef,
    batches: Vec<RecordBatch>,
}

#[napi]
pub struct Validator {
    schema: CompiledSchema,
}

#[napi]
impl Validator {
    #[napi(constructor)]
    pub fn new(fields: Vec<FieldDeclaration>) -> Result<Self> {
        if fields.is_empty() || fields.len() > MAX_FIELDS {
            return Err(Error::from_reason("declare between 1 and 64 fields"));
        }
        let fields = fields
            .into_iter()
            .map(compile_field)
            .collect::<Result<_>>()?;
        let schema = CompiledSchema::new(fields).map_err(native_error)?;
        Ok(Self { schema })
    }

    #[napi]
    pub fn check_budget(&self, options: Option<Options>) -> Result<()> {
        let request = RunOptions::parse(options)?;
        let plan = WorkspacePlan::new(
            self.schema.fields().len(),
            request.cap,
            request.workers,
            false,
        )
        .map_err(native_error)?;
        if plan.required_bytes > request.budget {
            return Err(native_error(CoreError::MemoryBudget {
                required_bytes: plan.required_bytes,
                budget_bytes: request.budget,
            }));
        }
        Ok(())
    }

    #[napi]
    pub fn validate_prepared(
        &self,
        input: &PreparedArrow,
        options: Option<Options>,
    ) -> Result<Report> {
        let request = RunOptions::parse(options)?;
        let (mut execution, issues) = self.start(request)?;
        self.check_schema(&input.schema, issues, request, execution.plan())?;
        for batch in &input.batches {
            execution.add_batch(batch).map_err(native_error)?;
        }
        finish(execution)
    }

    #[napi]
    pub fn validate_ipc(&self, input: BufferSlice<'_>, options: Option<Options>) -> Result<Report> {
        let request = RunOptions::parse(options)?;
        let (mut execution, issues) = self.start(request)?;
        let plan = execution.plan();
        decode_ipc(
            &input,
            |actual| self.check_schema(actual, issues, request, plan),
            |batch| execution.add_batch(&batch).map_err(native_error),
        )?;
        finish(execution)
    }
}

impl Validator {
    fn start(&self, request: RunOptions) -> Result<(ArrowExecution<'_>, Vec<SchemaIssue>)> {
        ArrowExecution::try_new(
            &self.schema,
            request.cap,
            request.workers,
            false,
            request.budget,
        )
        .map_err(native_error)
    }

    fn check_schema(
        &self,
        actual: &Schema,
        issues: Vec<SchemaIssue>,
        request: RunOptions,
        plan: WorkspacePlan,
    ) -> Result<()> {
        let report = compare_schema(
            &self.schema,
            actual,
            request.cap,
            issues,
            SchemaBudget {
                other_bytes: plan.required_bytes - plan.schema_bytes,
                limit: request.budget,
            },
        )
        .map_err(|error| native_error(format!("{error:?}")))?;
        if report.issue_count == 0 {
            return Ok(());
        }
        let first = report
            .issues
            .first()
            .map_or("", |issue| issue.code.as_str());
        Err(native_error(format!(
            "Arrow schema mismatch ({} issues) {first}",
            report.issue_count
        )))
    }
}

#[napi]
pub fn prepare_ipc(input: BufferSlice<'_>) -> Result<PreparedArrow> {
    let mut batches = Vec::new();
    let schema = decode_ipc(
        &input,
        |_| Ok(()),
        |batch| {
            batches.try_reserve(1).map_err(native_error)?;
            batches.push(batch);
            Ok(())
        },
    )?;
    Ok(PreparedArrow { schema, batches })
}

fn decode_ipc(
    input: &[u8],
    inspect: impl FnOnce(&Schema) -> Result<()>,
    mut visit: impl FnMut(RecordBatch) -> Result<()>,
) -> Result<SchemaRef> {
    if input.len() > MAX_IPC_BYTES {
        return Err(Error::from_reason(INCOMPLETE_IPC));
    }
    // Own the input before decoding so prepared arrays never retain a Node-owned pointer.
    let mut bytes = Vec::new();
    bytes.try_reserve_exact(input.len()).map_err(native_error)?;
    bytes.extend_from_slice(input);
    let mut bytes = Buffer::from_vec(bytes);
    let mut decoder = StreamDecoder::new();
    let parse = AssertUnwindSafe(|| {
        check_ipc_framing(&bytes)?;
        let mut inspect = Some(|schema: &Schema| {
            check_source_layout(schema)?;
            inspect(schema)
        });
        while let Some(batch) = decoder.decode(&mut bytes).map_err(native_error)? {
            if let Some(inspect) = inspect.take() {
                inspect(batch.schema_ref())?;
            }
            visit(batch)?;
        }
        decoder.finish().map_err(native_error)?;
        let schema = decoder
            .schema()
            .ok_or_else(|| Error::from_reason("IPC stream has no schema"))?;
        if let Some(inspect) = inspect {
            inspect(&schema)?;
        }
        Ok(schema)
    });
    catch_unwind(parse).map_err(|_| Error::from_reason("native Arrow IPC processing failed"))?
}

fn check_ipc_framing(mut bytes: &[u8]) -> Result<()> {
    let incomplete = || Error::from_reason(INCOMPLETE_IPC);
    let mut batches = 0;
    while !bytes.is_empty() {
        // Arrow accepts a legacy four-byte length as well as a continuation
        // marker followed by the length. This bridge requires a modern EOS.
        let continued = bytes.starts_with(&CONTINUATION);
        if continued {
            bytes = &bytes[CONTINUATION.len()..];
        }
        let (length, rest) = bytes.split_first_chunk::<4>().ok_or_else(incomplete)?;
        let length = u32::from_le_bytes(*length) as usize;
        if length == 0 {
            if !rest.is_empty() {
                return Err(Error::from_reason(
                    "Unexpected EOS before the end of the IPC input",
                ));
            }
            return if continued { Ok(()) } else { Err(incomplete()) };
        }
        let (metadata, body) = rest.split_at_checked(length).ok_or_else(incomplete)?;
        let message = root_as_message(metadata).map_err(native_error)?;
        let body_len = usize::try_from(message.bodyLength()).map_err(native_error)?;
        bytes = body.get(body_len..).ok_or_else(incomplete)?;
        if message.header_type() == MessageHeader::RecordBatch {
            batches += 1;
            if batches > MAX_BATCHES {
                return Err(Error::from_reason(format!(
                    "stream exceeds {MAX_BATCHES} batches"
                )));
            }
        }
    }
    Err(incomplete())
}

fn check_source_layout(schema: &Schema) -> Result<()> {
    check_record_root(schema.metadata().contains_key(EXTENSION_TYPE_NAME_KEY))
        .map_err(native_error)?;
    if schema.fields().is_empty()
        || schema.fields().len() > MAX_FIELDS
        || schema.fields().iter().any(|field| {
            field.metadata().contains_key(EXTENSION_TYPE_NAME_KEY)
                || !matches!(
                    field.data_type(),
                    DataType::UInt32 | DataType::UInt64 | DataType::Float64 | DataType::Boolean
                )
        })
    {
        return Err(Error::from_reason("unsupported prototype Arrow layout"));
    }
    Ok(())
}

fn compile_field(field: FieldDeclaration) -> Result<FieldSpec> {
    if field.name.len() > 256 {
        return Err(Error::from_reason(
            "field names are limited to 256 UTF-8 bytes",
        ));
    }
    let primitive = match field.kind.as_str() {
        "uint32" => PrimitiveType::UInt32,
        "uint64" => PrimitiveType::UInt64,
        "float64" => PrimitiveType::Float64,
        "bool" => PrimitiveType::Bool,
        _ => return Err(Error::from_reason("unsupported prototype field kind")),
    };
    let parse = |value: String| -> Result<Bound> {
        let value = match primitive {
            PrimitiveType::UInt32 | PrimitiveType::UInt64 => {
                value.parse().ok().map(BoundValue::Integer)
            }
            PrimitiveType::Float64 => value.parse().ok().map(BoundValue::Float),
            _ => None,
        }
        .ok_or_else(|| Error::from_reason("invalid inclusive numeric bound"))?;
        Ok(Bound {
            value,
            inclusive: true,
        })
    };
    Ok(FieldSpec {
        name: field.name,
        primitive,
        nullable: field.nullable.unwrap_or(false),
        lower: field.minimum.map(parse).transpose()?,
        upper: field.maximum.map(parse).transpose()?,
        rules: FieldRules::default(),
    })
}

fn option_int(name: &str, value: Option<f64>, default: usize, maximum: usize) -> Result<usize> {
    let Some(value) = value else {
        return Ok(default);
    };
    if !value.is_finite() || value.fract() != 0.0 || value < 0.0 || value > maximum as f64 {
        return Err(native_error(format!(
            "{name} must be an exact integer from 0 through {maximum}"
        )));
    }
    Ok(value as usize)
}

fn finish(execution: ArrowExecution<'_>) -> Result<Report> {
    let report: ValidationReport = execution.finish().map_err(native_error)?;
    let errors = report
        .samples
        .iter()
        .map(|sample| {
            Ok(Finding {
                row: js_count(sample.row)?,
                field_index: sample.field_index,
                code: sample.code.as_str().to_owned(),
            })
        })
        .collect::<Result<Vec<_>>>()?;
    Ok(Report {
        rows_examined: js_count(report.rows_examined)?,
        error_count: js_count(report.error_count)?,
        valid: report.error_count == 0,
        truncated: report.error_count > errors.len() as u64,
        errors,
        managed_bytes: js_count(report.plan.required_bytes as u64)?,
        effective_workers: report.effective_workers as u32,
        simd_backends: report
            .simd_backends()
            .iter()
            .map(|value| (*value).to_owned())
            .collect(),
    })
}

fn js_count(value: u64) -> Result<f64> {
    if value > (1u64 << 53) - 1 {
        return Err(Error::from_reason(
            "report counter exceeds JavaScript's safe integer range",
        ));
    }
    Ok(value as f64)
}

fn native_error(error: impl ToString) -> Error {
    Error::from_reason(bounded_text(&error.to_string(), 1024))
}
