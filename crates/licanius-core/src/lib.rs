//! Python-independent strict primitive validation engine for phase 0.1.
//!
//! This crate owns only bounded diagnostic and traversal metadata. Arrow values
//! and bitmaps remain borrowed through Arrow Rust's imported array buffers.
#![forbid(unsafe_code)]

use arrow_array::{
    Array, BooleanArray, Float32Array, Float64Array, Int8Array, Int16Array, Int32Array, Int64Array,
    RecordBatch, UInt8Array, UInt16Array, UInt32Array, UInt64Array,
};
use arrow_schema::{DataType, Schema};
use std::collections::HashSet;
use std::mem::size_of;
use std::sync::Arc;

pub const SAMPLE_BYTES: usize = size_of::<ErrorSample>();

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PrimitiveType {
    UInt8,
    UInt16,
    UInt32,
    UInt64,
    Int8,
    Int16,
    Int32,
    Int64,
    Float32,
    Float64,
    Bool,
}

impl PrimitiveType {
    pub fn parse(value: &str) -> Result<Self, String> {
        match value {
            "UInt8" => Ok(Self::UInt8),
            "UInt16" => Ok(Self::UInt16),
            "UInt32" => Ok(Self::UInt32),
            "UInt64" => Ok(Self::UInt64),
            "Int8" => Ok(Self::Int8),
            "Int16" => Ok(Self::Int16),
            "Int32" => Ok(Self::Int32),
            "Int64" => Ok(Self::Int64),
            "Float32" => Ok(Self::Float32),
            "Float64" => Ok(Self::Float64),
            "Bool" => Ok(Self::Bool),
            _ => Err(format!("unsupported fixed-width primitive type: {value}")),
        }
    }

    pub fn arrow_type(self) -> DataType {
        match self {
            Self::UInt8 => DataType::UInt8,
            Self::UInt16 => DataType::UInt16,
            Self::UInt32 => DataType::UInt32,
            Self::UInt64 => DataType::UInt64,
            Self::Int8 => DataType::Int8,
            Self::Int16 => DataType::Int16,
            Self::Int32 => DataType::Int32,
            Self::Int64 => DataType::Int64,
            Self::Float32 => DataType::Float32,
            Self::Float64 => DataType::Float64,
            Self::Bool => DataType::Boolean,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum BoundValue {
    Integer(u64),
    Signed(i64),
    Float(f64),
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Bound {
    pub value: BoundValue,
    pub inclusive: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct FieldSpec {
    pub name: String,
    pub primitive: PrimitiveType,
    pub nullable: bool,
    pub lower: Option<Bound>,
    pub upper: Option<Bound>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct CompiledSchema {
    pub fields: Vec<FieldSpec>,
}

impl CompiledSchema {
    pub fn new(fields: Vec<FieldSpec>) -> Result<Self, String> {
        if fields.is_empty() {
            return Err("a ValidationModel must declare at least one supported field".into());
        }
        if fields.len() > u32::MAX as usize {
            return Err("schema has more fields than the supported u32 index domain".into());
        }
        let mut names = HashSet::with_capacity(fields.len());
        for field in &fields {
            if field.name.is_empty() {
                return Err("field names must not be empty".into());
            }
            if !names.insert(field.name.as_str()) {
                return Err(format!("duplicate field name: {}", field.name));
            }
            validate_bounds(field)?;
        }
        Ok(Self { fields })
    }

    pub fn arrow_schema(&self) -> Arc<Schema> {
        Arc::new(Schema::new(
            self.fields
                .iter()
                .map(|field| {
                    arrow_schema::Field::new(
                        &field.name,
                        field.primitive.arrow_type(),
                        field.nullable,
                    )
                })
                .collect::<Vec<_>>(),
        ))
    }
}

fn validate_bounds(field: &FieldSpec) -> Result<(), String> {
    for bound in [field.lower, field.upper].into_iter().flatten() {
        match (field.primitive, bound.value) {
            (PrimitiveType::UInt8, BoundValue::Integer(v)) if v <= u8::MAX as u64 => {}
            (PrimitiveType::UInt16, BoundValue::Integer(v)) if v <= u16::MAX as u64 => {}
            (PrimitiveType::UInt32, BoundValue::Integer(v)) if v <= u32::MAX as u64 => {}
            (PrimitiveType::UInt64, BoundValue::Integer(_)) => {}
            (PrimitiveType::Int8, BoundValue::Signed(v)) if i8::try_from(v).is_ok() => {}
            (PrimitiveType::Int16, BoundValue::Signed(v)) if i16::try_from(v).is_ok() => {}
            (PrimitiveType::Int32, BoundValue::Signed(v)) if i32::try_from(v).is_ok() => {}
            (PrimitiveType::Int64, BoundValue::Signed(_)) => {}
            (PrimitiveType::Float32, BoundValue::Float(v))
                if v.is_finite() && (v as f32) as f64 == v => {}
            (PrimitiveType::Float32, BoundValue::Integer(v)) if (v as f32) as f64 == v as f64 => {}
            (PrimitiveType::Float32, BoundValue::Signed(v)) if (v as f32) as f64 == v as f64 => {}
            (PrimitiveType::Float64, BoundValue::Float(v)) if v.is_finite() => {}
            (PrimitiveType::Float64, BoundValue::Integer(v)) if (v as f64) as u64 == v => {}
            (PrimitiveType::Float64, BoundValue::Signed(v)) if (v as f64) as i64 == v => {}
            (PrimitiveType::Bool, _) => {
                return Err(format!(
                    "Bool field '{}' cannot have numeric bounds",
                    field.name
                ));
            }
            _ => {
                return Err(format!(
                    "bound is not representable for field '{}'",
                    field.name
                ));
            }
        }
    }

    let one_sided_empty = match field.primitive {
        PrimitiveType::UInt8 | PrimitiveType::UInt16 | PrimitiveType::UInt32 | PrimitiveType::UInt64 | PrimitiveType::Int8 | PrimitiveType::Int16 | PrimitiveType::Int32 | PrimitiveType::Int64 | PrimitiveType::Bool => {
            field.lower.is_some_and(|b| {
                matches!(b.value, BoundValue::Integer(v) if !b.inclusive && v == if field.primitive == PrimitiveType::UInt8 { u8::MAX as u64 } else { u64::MAX })
            }) || field.upper.is_some_and(|b| {
                matches!(b.value, BoundValue::Integer(0) if !b.inclusive)
            })
        }
        PrimitiveType::Float32 | PrimitiveType::Float64 => {
            field.lower.is_some_and(|b| {
                matches!(b.value, BoundValue::Float(v) if !b.inclusive && if field.primitive == PrimitiveType::Float32 { !(v as f32).next_up().is_finite() } else { !v.next_up().is_finite() })
            }) || field.upper.is_some_and(|b| {
                matches!(b.value, BoundValue::Float(v) if !b.inclusive && if field.primitive == PrimitiveType::Float32 { !(v as f32).next_down().is_finite() } else { !v.next_down().is_finite() })
            })
        }
    };
    if one_sided_empty {
        return Err(format!(
            "bounds for field '{}' admit no representable value",
            field.name
        ));
    }

    if let (Some(lower), Some(upper)) = (field.lower, field.upper) {
        let empty = match (field.primitive, lower.value, upper.value) {
            (
                PrimitiveType::UInt8
                | PrimitiveType::UInt16
                | PrimitiveType::UInt32
                | PrimitiveType::UInt64,
                BoundValue::Integer(lo),
                BoundValue::Integer(hi),
            ) => lo > hi || (lo == hi && !(lower.inclusive && upper.inclusive)),
            (
                PrimitiveType::Int8
                | PrimitiveType::Int16
                | PrimitiveType::Int32
                | PrimitiveType::Int64,
                BoundValue::Signed(lo),
                BoundValue::Signed(hi),
            ) => lo > hi || (lo == hi && !(lower.inclusive && upper.inclusive)),
            (
                PrimitiveType::Float32 | PrimitiveType::Float64,
                BoundValue::Float(lo),
                BoundValue::Float(hi),
            ) => {
                if field.primitive == PrimitiveType::Float32 {
                    let first = if lower.inclusive {
                        lo as f32
                    } else {
                        (lo as f32).next_up()
                    };
                    let last = if upper.inclusive {
                        hi as f32
                    } else {
                        (hi as f32).next_down()
                    };
                    !first.is_finite() || !last.is_finite() || first > last
                } else {
                    !float_interval_nonempty(lo, lower.inclusive, hi, upper.inclusive)
                }
            }
            (
                PrimitiveType::Float32 | PrimitiveType::Float64,
                BoundValue::Integer(lo),
                BoundValue::Float(hi),
            ) => !float_interval_nonempty(lo as f64, lower.inclusive, hi, upper.inclusive),
            (
                PrimitiveType::Float32 | PrimitiveType::Float64,
                BoundValue::Float(lo),
                BoundValue::Integer(hi),
            ) => !float_interval_nonempty(lo, lower.inclusive, hi as f64, upper.inclusive),
            (
                PrimitiveType::Float32 | PrimitiveType::Float64,
                BoundValue::Integer(lo),
                BoundValue::Integer(hi),
            ) => !float_interval_nonempty(lo as f64, lower.inclusive, hi as f64, upper.inclusive),
            _ => true,
        };
        if empty {
            return Err(format!(
                "bounds for field '{}' admit no representable value",
                field.name
            ));
        }
    }
    Ok(())
}

fn float_interval_nonempty(lo: f64, lo_inclusive: bool, hi: f64, hi_inclusive: bool) -> bool {
    let first = if lo_inclusive { lo } else { lo.next_up() };
    let last = if hi_inclusive { hi } else { hi.next_down() };
    first.is_finite() && last.is_finite() && first <= last
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum ErrorCode {
    NullNotAllowed = 1,
    NonFinite = 2,
    LowerBound = 3,
    UpperBound = 4,
}

impl ErrorCode {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::NullNotAllowed => "null_not_allowed",
            Self::NonFinite => "non_finite",
            Self::LowerBound => "lower_bound",
            Self::UpperBound => "upper_bound",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(C)]
pub struct ErrorSample {
    pub row: u64,
    pub field_index: u32,
    pub code: ErrorCode,
    pub reserved: [u8; 3],
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct WorkspacePlan {
    pub report_bytes: usize,
    pub field_view_bytes: usize,
    pub sample_bytes: usize,
    pub schema_bytes: usize,
    pub required_bytes: usize,
}

impl WorkspacePlan {
    pub fn for_schema(schema: &CompiledSchema, max_errors: usize) -> Result<Self, String> {
        let field_view_bytes = schema
            .fields
            .len()
            .checked_mul(FIELD_VIEW_BYTES)
            .ok_or_else(|| "workspace size overflow".to_string())?;
        let sample_bytes = max_errors
            .checked_mul(SAMPLE_BYTES)
            .ok_or_else(|| "workspace size overflow".to_string())?;
        let schema_bytes = SchemaPlan::for_cap(max_errors)?.required_bytes;
        let required_bytes = REPORT_FIXED_BYTES
            .checked_add(field_view_bytes)
            .and_then(|n| n.checked_add(sample_bytes))
            .and_then(|n| n.checked_add(schema_bytes))
            .ok_or_else(|| "workspace size overflow".to_string())?;
        Ok(Self {
            report_bytes: REPORT_FIXED_BYTES,
            field_view_bytes,
            sample_bytes,
            schema_bytes,
            required_bytes,
        })
    }
}

#[derive(Debug)]
pub struct Accumulator {
    samples: Vec<ErrorSample>,
    field_views: Vec<FieldView>,
    sample_limit: usize,
    error_count: u64,
    rows_examined: u64,
    _report_scratch: [u8; 192],
}

#[derive(Debug, Clone, Copy)]
#[repr(C)]
struct FieldView {
    index: u32,
    reserved: [usize; 3],
}

pub const REPORT_FIXED_BYTES: usize = size_of::<Accumulator>();
pub const FIELD_VIEW_BYTES: usize = size_of::<FieldView>();

impl Accumulator {
    pub fn try_new(field_count: usize, max_errors: usize) -> Result<Self, String> {
        let mut samples = Vec::new();
        samples
            .try_reserve_exact(max_errors)
            .map_err(|_| "could not reserve the requested error sample capacity".to_string())?;
        let mut field_views = Vec::new();
        field_views
            .try_reserve_exact(field_count)
            .map_err(|_| "could not reserve primitive field traversal metadata".to_string())?;
        for index in 0..field_count {
            field_views.push(FieldView {
                index: u32::try_from(index)
                    .map_err(|_| "field index exceeds supported range".to_string())?,
                reserved: [0; 3],
            });
        }
        Ok(Self {
            samples,
            field_views,
            sample_limit: max_errors,
            error_count: 0,
            rows_examined: 0,
            _report_scratch: [0; 192],
        })
    }

    pub fn managed_bytes(&self) -> Result<usize, String> {
        size_of::<Self>()
            .checked_add(
                self.samples
                    .capacity()
                    .checked_mul(size_of::<ErrorSample>())
                    .ok_or_else(|| "workspace size overflow".to_string())?,
            )
            .and_then(|n| {
                n.checked_add(
                    self.field_views
                        .capacity()
                        .checked_mul(size_of::<FieldView>())?,
                )
            })
            .ok_or_else(|| "workspace size overflow".to_string())
    }

    pub fn sample_capacity_bytes(&self) -> Result<usize, String> {
        self.samples
            .capacity()
            .checked_mul(size_of::<ErrorSample>())
            .ok_or_else(|| "workspace size overflow".to_string())
    }

    pub fn add_batch(
        &mut self,
        schema: &CompiledSchema,
        batch: &RecordBatch,
    ) -> Result<(), String> {
        let batch_rows =
            u64::try_from(batch.num_rows()).map_err(|_| "row count overflow".to_string())?;
        let final_rows = self
            .rows_examined
            .checked_add(batch_rows)
            .ok_or_else(|| "row count overflow".to_string())?;
        if batch.num_columns() != schema.fields.len() {
            return Err("record batch column count changed after schema preflight".into());
        }

        for local_row in 0..batch.num_rows() {
            let row = self.rows_examined + local_row as u64;
            for view_index in 0..self.field_views.len() {
                let field_index = self.field_views[view_index].index as usize;
                let field = &schema.fields[field_index];
                let array = batch.column(field_index);
                if array.is_null(local_row) {
                    if !field.nullable {
                        self.record(row, field_index, ErrorCode::NullNotAllowed)?;
                    }
                    continue;
                }
                let code = match field.primitive {
                    PrimitiveType::UInt8 => {
                        let values = array
                            .as_any()
                            .downcast_ref::<UInt8Array>()
                            .ok_or_else(|| "physical UInt8 array downcast failed".to_string())?;
                        check_integer(values.value(local_row) as u64, field.lower, field.upper)
                    }
                    PrimitiveType::UInt16 => {
                        let values = array
                            .as_any()
                            .downcast_ref::<UInt16Array>()
                            .ok_or_else(|| "physical UInt16 array downcast failed".to_string())?;
                        check_integer(values.value(local_row) as u64, field.lower, field.upper)
                    }
                    PrimitiveType::UInt32 => {
                        let values = array
                            .as_any()
                            .downcast_ref::<UInt32Array>()
                            .ok_or_else(|| "physical UInt32 array downcast failed".to_string())?;
                        check_integer(values.value(local_row) as u64, field.lower, field.upper)
                    }
                    PrimitiveType::UInt64 => {
                        let values = array
                            .as_any()
                            .downcast_ref::<UInt64Array>()
                            .ok_or_else(|| "physical UInt64 array downcast failed".to_string())?;
                        check_integer(values.value(local_row), field.lower, field.upper)
                    }
                    PrimitiveType::Int8 => {
                        let values = array
                            .as_any()
                            .downcast_ref::<Int8Array>()
                            .ok_or_else(|| "physical Int8 array downcast failed".to_string())?;
                        check_signed(values.value(local_row) as i64, field.lower, field.upper)
                    }
                    PrimitiveType::Int16 => {
                        let values = array
                            .as_any()
                            .downcast_ref::<Int16Array>()
                            .ok_or_else(|| "physical Int16 array downcast failed".to_string())?;
                        check_signed(values.value(local_row) as i64, field.lower, field.upper)
                    }
                    PrimitiveType::Int32 => {
                        let values = array
                            .as_any()
                            .downcast_ref::<Int32Array>()
                            .ok_or_else(|| "physical Int32 array downcast failed".to_string())?;
                        check_signed(values.value(local_row) as i64, field.lower, field.upper)
                    }
                    PrimitiveType::Int64 => {
                        let values = array
                            .as_any()
                            .downcast_ref::<Int64Array>()
                            .ok_or_else(|| "physical Int64 array downcast failed".to_string())?;
                        check_signed(values.value(local_row), field.lower, field.upper)
                    }
                    PrimitiveType::Float32 => {
                        let values = array
                            .as_any()
                            .downcast_ref::<Float32Array>()
                            .ok_or_else(|| "physical Float32 array downcast failed".to_string())?;
                        check_float(values.value(local_row) as f64, field.lower, field.upper)
                    }
                    PrimitiveType::Bool => {
                        let _values = array
                            .as_any()
                            .downcast_ref::<BooleanArray>()
                            .ok_or_else(|| "physical Bool array downcast failed".to_string())?;
                        None
                    }
                    PrimitiveType::Float64 => {
                        let values = array
                            .as_any()
                            .downcast_ref::<Float64Array>()
                            .ok_or_else(|| "physical Float64 array downcast failed".to_string())?;
                        check_float(values.value(local_row), field.lower, field.upper)
                    }
                };
                if let Some(code) = code {
                    self.record(row, field_index, code)?;
                }
            }
        }
        self.rows_examined = final_rows;
        Ok(())
    }

    fn record(&mut self, row: u64, field_index: usize, code: ErrorCode) -> Result<(), String> {
        self.error_count = self
            .error_count
            .checked_add(1)
            .ok_or_else(|| "error count overflow".to_string())?;
        if self.samples.len() < self.sample_limit {
            self.samples.push(ErrorSample {
                row,
                field_index: u32::try_from(field_index)
                    .map_err(|_| "field index exceeds supported range".to_string())?,
                code,
                reserved: [0; 3],
            });
        }
        Ok(())
    }

    pub fn finish(self, plan: WorkspacePlan) -> Result<ValidationReport, String> {
        let used_sample_bytes = self.sample_capacity_bytes()?;
        let used_field_view_bytes = self
            .field_views
            .capacity()
            .checked_mul(size_of::<FieldView>())
            .ok_or_else(|| "workspace size overflow".to_string())?;
        let managed_bytes = self.managed_bytes()?;
        Ok(ValidationReport {
            rows_examined: self.rows_examined,
            error_count: self.error_count,
            samples: self.samples,
            managed_bytes,
            report_bytes: size_of::<Self>(),
            field_view_bytes: used_field_view_bytes,
            sample_bytes: used_sample_bytes,
            _plan: plan,
        })
    }
}

fn check_integer(value: u64, lower: Option<Bound>, upper: Option<Bound>) -> Option<ErrorCode> {
    if let Some(bound) = lower {
        let BoundValue::Integer(limit) = bound.value else {
            return Some(ErrorCode::LowerBound);
        };
        if value < limit || (value == limit && !bound.inclusive) {
            return Some(ErrorCode::LowerBound);
        }
    }
    if let Some(bound) = upper {
        let BoundValue::Integer(limit) = bound.value else {
            return Some(ErrorCode::UpperBound);
        };
        if value > limit || (value == limit && !bound.inclusive) {
            return Some(ErrorCode::UpperBound);
        }
    }
    None
}

fn check_signed(value: i64, lower: Option<Bound>, upper: Option<Bound>) -> Option<ErrorCode> {
    if let Some(bound) = lower {
        let BoundValue::Signed(limit) = bound.value else {
            return Some(ErrorCode::LowerBound);
        };
        if value < limit || (value == limit && !bound.inclusive) {
            return Some(ErrorCode::LowerBound);
        }
    }
    if let Some(bound) = upper {
        let BoundValue::Signed(limit) = bound.value else {
            return Some(ErrorCode::UpperBound);
        };
        if value > limit || (value == limit && !bound.inclusive) {
            return Some(ErrorCode::UpperBound);
        }
    }
    None
}

fn check_float(value: f64, lower: Option<Bound>, upper: Option<Bound>) -> Option<ErrorCode> {
    if !value.is_finite() {
        return Some(ErrorCode::NonFinite);
    }
    if let Some(bound) = lower {
        let limit = bound_as_float(bound.value);
        if value < limit || (value == limit && !bound.inclusive) {
            return Some(ErrorCode::LowerBound);
        }
    }
    if let Some(bound) = upper {
        let limit = bound_as_float(bound.value);
        if value > limit || (value == limit && !bound.inclusive) {
            return Some(ErrorCode::UpperBound);
        }
    }
    None
}

fn bound_as_float(bound: BoundValue) -> f64 {
    match bound {
        BoundValue::Integer(v) => v as f64,
        BoundValue::Signed(v) => v as f64,
        BoundValue::Float(v) => v,
    }
}

#[derive(Debug)]
pub struct ValidationReport {
    pub rows_examined: u64,
    pub error_count: u64,
    pub samples: Vec<ErrorSample>,
    pub managed_bytes: usize,
    pub report_bytes: usize,
    pub field_view_bytes: usize,
    pub sample_bytes: usize,
    _plan: WorkspacePlan,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SchemaIssueCode {
    DuplicateField,
    MissingField,
    ExtraField,
    FieldOrder,
    PhysicalType,
}

impl SchemaIssueCode {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::DuplicateField => "duplicate_field",
            Self::MissingField => "missing_field",
            Self::ExtraField => "extra_field",
            Self::FieldOrder => "field_order",
            Self::PhysicalType => "physical_type",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BoundedText<const N: usize> {
    bytes: [u8; N],
    len: u16,
}

impl<const N: usize> BoundedText<N> {
    pub fn new(value: &str) -> Self {
        let truncated = value.len() > N;
        let limit = if truncated { N.saturating_sub(3) } else { N };
        let mut end = value.len().min(limit);
        while !value.is_char_boundary(end) {
            end -= 1;
        }
        let mut bytes = [0; N];
        bytes[..end].copy_from_slice(&value.as_bytes()[..end]);
        if truncated && N >= 3 {
            bytes[end..end + 3].copy_from_slice("…".as_bytes());
            end += 3;
        }
        Self {
            bytes,
            len: end as u16,
        }
    }

    pub fn as_str(&self) -> &str {
        std::str::from_utf8(&self.bytes[..self.len as usize])
            .expect("bounded text copies valid UTF-8")
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SchemaIssue {
    pub code: SchemaIssueCode,
    pub name: BoundedText<256>,
    pub declaration_index: Option<u32>,
    pub source_index: Option<u32>,
    pub expected_type: Option<BoundedText<128>>,
    pub actual_type: Option<BoundedText<128>>,
}

pub const SCHEMA_ISSUE_BYTES: usize = size_of::<SchemaIssue>();

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SchemaReport {
    pub issue_count: u64,
    pub issues: Vec<SchemaIssue>,
    pub managed_bytes: usize,
    pub report_bytes: usize,
    pub sample_bytes: usize,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SchemaPlan {
    pub required_bytes: usize,
    pub report_bytes: usize,
    pub sample_bytes: usize,
}

impl SchemaPlan {
    pub fn for_cap(max_errors: usize) -> Result<Self, String> {
        let sample_bytes = max_errors
            .checked_mul(size_of::<SchemaIssue>())
            .ok_or_else(|| "workspace size overflow".to_string())?;
        let required_bytes = REPORT_FIXED_BYTES
            .checked_add(sample_bytes)
            .ok_or_else(|| "workspace size overflow".to_string())?;
        Ok(Self {
            required_bytes,
            report_bytes: REPORT_FIXED_BYTES,
            sample_bytes,
        })
    }
}

pub fn reserve_schema_issues(max_errors: usize) -> Result<Vec<SchemaIssue>, String> {
    let mut issues = Vec::new();
    issues
        .try_reserve_exact(max_errors)
        .map_err(|_| "could not reserve schema issue sample capacity".to_string())?;
    Ok(issues)
}

pub fn compare_schema(
    expected: &CompiledSchema,
    actual: &Schema,
    max_errors: usize,
    plan: SchemaPlan,
    mut issues: Vec<SchemaIssue>,
) -> Result<SchemaReport, String> {
    let source = actual.fields();
    let mut issue_count = 0u64;
    if issues.capacity() < max_errors {
        return Err("schema issue reservation is smaller than the requested cap".into());
    }
    let mut add = |issue: SchemaIssue| -> Result<(), String> {
        issue_count = issue_count
            .checked_add(1)
            .ok_or_else(|| "issue count overflow".to_string())?;
        if issues.len() < max_errors {
            issues.push(issue);
        }
        Ok(())
    };

    for source_index in 0..source.len() {
        let name = source[source_index].name();
        if source[..source_index]
            .iter()
            .any(|field| field.name() == name)
        {
            add(SchemaIssue {
                code: SchemaIssueCode::DuplicateField,
                name: BoundedText::new(name),
                declaration_index: None,
                source_index: Some(source_index as u32),
                expected_type: None,
                actual_type: None,
            })?;
        }
    }

    for (declaration_index, field) in expected.fields.iter().enumerate() {
        if !source
            .iter()
            .any(|source_field| source_field.name().as_str() == field.name.as_str())
        {
            add(SchemaIssue {
                code: SchemaIssueCode::MissingField,
                name: BoundedText::new(&field.name),
                declaration_index: Some(declaration_index as u32),
                source_index: None,
                expected_type: Some(BoundedText::new(primitive_name(field.primitive))),
                actual_type: None,
            })?;
        }
    }
    for (source_index, field) in source.iter().enumerate() {
        let unique = !source[..source_index]
            .iter()
            .any(|previous| previous.name() == field.name());
        let duplicated_later = source[source_index + 1..]
            .iter()
            .any(|next| next.name() == field.name());
        let declared = expected
            .fields
            .iter()
            .any(|declared| declared.name.as_str() == field.name().as_str());
        if unique && !duplicated_later && !declared {
            add(SchemaIssue {
                code: SchemaIssueCode::ExtraField,
                name: BoundedText::new(field.name()),
                declaration_index: None,
                source_index: Some(source_index as u32),
                expected_type: None,
                actual_type: Some(BoundedText::new(data_type_name(field.data_type()))),
            })?;
        }
    }

    for (declaration_index, field) in expected.fields.iter().enumerate() {
        let Some(source_index) = unique_source_index(source, &field.name) else {
            continue;
        };
        let expected_rank = expected.fields[..declaration_index]
            .iter()
            .filter(|previous| unique_source_index(source, &previous.name).is_some())
            .count();
        let actual_rank = source[..source_index]
            .iter()
            .filter(|previous| {
                unique_source_index(source, previous.name()).is_some()
                    && expected
                        .fields
                        .iter()
                        .any(|declared| declared.name.as_str() == previous.name().as_str())
            })
            .count();
        if actual_rank != expected_rank {
            add(SchemaIssue {
                code: SchemaIssueCode::FieldOrder,
                name: BoundedText::new(&field.name),
                declaration_index: Some(declaration_index as u32),
                source_index: Some(source_index as u32),
                expected_type: None,
                actual_type: None,
            })?;
        }
    }

    for (declaration_index, field) in expected.fields.iter().enumerate() {
        let Some(source_index) = unique_source_index(source, &field.name) else {
            continue;
        };
        let actual_field = &source[source_index];
        let extension = actual_field
            .metadata()
            .get("ARROW:extension:name")
            .is_some();
        if extension || actual_field.data_type() != &field.primitive.arrow_type() {
            add(SchemaIssue {
                code: SchemaIssueCode::PhysicalType,
                name: BoundedText::new(&field.name),
                declaration_index: Some(declaration_index as u32),
                source_index: Some(source_index as u32),
                expected_type: Some(BoundedText::new(primitive_name(field.primitive))),
                actual_type: Some(BoundedText::new(data_type_name(actual_field.data_type()))),
            })?;
        }
    }

    let sample_bytes = issues.capacity() * size_of::<SchemaIssue>();
    let managed_bytes = plan
        .report_bytes
        .checked_add(sample_bytes)
        .ok_or_else(|| "workspace size overflow".to_string())?;
    Ok(SchemaReport {
        issue_count,
        issues,
        managed_bytes,
        report_bytes: plan.report_bytes,
        sample_bytes,
    })
}

fn unique_source_index(source: &[arrow_schema::FieldRef], name: &str) -> Option<usize> {
    let mut found = None;
    for (index, field) in source.iter().enumerate() {
        if field.name() == name {
            if found.is_some() {
                return None;
            }
            found = Some(index);
        }
    }
    found
}

fn primitive_name(primitive: PrimitiveType) -> &'static str {
    match primitive {
        PrimitiveType::UInt8 => "UInt8",
        PrimitiveType::UInt16 => "UInt16",
        PrimitiveType::UInt32 => "UInt32",
        PrimitiveType::UInt64 => "UInt64",
        PrimitiveType::Int8 => "Int8",
        PrimitiveType::Int16 => "Int16",
        PrimitiveType::Int32 => "Int32",
        PrimitiveType::Int64 => "Int64",
        PrimitiveType::Float32 => "Float32",
        PrimitiveType::Float64 => "Float64",
        PrimitiveType::Bool => "Boolean",
    }
}

fn data_type_name(data_type: &DataType) -> &'static str {
    match data_type {
        DataType::UInt8 => "UInt8",
        DataType::UInt16 => "UInt16",
        DataType::UInt32 => "UInt32",
        DataType::UInt64 => "UInt64",
        DataType::Int8 => "Int8",
        DataType::Int16 => "Int16",
        DataType::Int32 => "Int32",
        DataType::Int64 => "Int64",
        DataType::Float32 => "Float32",
        DataType::Float64 => "Float64",
        DataType::Null => "Null",
        DataType::Boolean => "Boolean",
        DataType::Float16 => "Float16",
        DataType::Utf8 => "Utf8",
        DataType::LargeUtf8 => "LargeUtf8",
        DataType::Binary => "Binary",
        DataType::LargeBinary => "LargeBinary",
        DataType::Date32 => "Date32",
        DataType::Date64 => "Date64",
        DataType::Timestamp(_, _) => "Timestamp",
        DataType::Time32(_) => "Time32",
        DataType::Time64(_) => "Time64",
        DataType::Duration(_) => "Duration",
        DataType::Decimal128(_, _) => "Decimal128",
        DataType::Decimal256(_, _) => "Decimal256",
        DataType::List(_) => "List",
        DataType::LargeList(_) => "LargeList",
        DataType::FixedSizeList(_, _) => "FixedSizeList",
        DataType::Struct(_) => "Struct",
        DataType::Map(_, _) => "Map",
        DataType::Dictionary(_, _) => "Dictionary",
        _ => "unsupported",
    }
}

pub fn bounded_text(value: &str, max_bytes: usize) -> String {
    if value.len() <= max_bytes {
        return value.to_owned();
    }
    const MARKER: &str = "…";
    let usable = max_bytes.saturating_sub(MARKER.len());
    let mut end = usable.min(value.len());
    while !value.is_char_boundary(end) {
        end -= 1;
    }
    let mut out = String::with_capacity(end + MARKER.len());
    out.push_str(&value[..end]);
    if max_bytes >= MARKER.len() {
        out.push_str(MARKER);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use arrow_array::{ArrayRef, Float64Array, RecordBatch, UInt8Array, UInt64Array};
    use arrow_schema::{Field, Schema};
    use std::sync::Arc;

    fn field(
        name: &str,
        primitive: PrimitiveType,
        nullable: bool,
        lower: Option<Bound>,
        upper: Option<Bound>,
    ) -> FieldSpec {
        FieldSpec {
            name: name.into(),
            primitive,
            nullable,
            lower,
            upper,
        }
    }

    #[test]
    fn workspace_formula_and_sample_layout_are_fixed() {
        assert_eq!(SAMPLE_BYTES, 16);
        let schema =
            CompiledSchema::new(vec![field("a", PrimitiveType::UInt8, false, None, None)]).unwrap();
        let plan = WorkspacePlan::for_schema(&schema, 100).unwrap();
        assert_eq!(
            plan.required_bytes,
            REPORT_FIXED_BYTES
                + FIELD_VIEW_BYTES
                + 100 * SAMPLE_BYTES
                + SchemaPlan::for_cap(100).unwrap().required_bytes
        );
    }

    #[test]
    fn phase_02_fixed_width_types_map_to_exact_arrow_types() {
        let expected = [
            (PrimitiveType::UInt8, DataType::UInt8),
            (PrimitiveType::UInt16, DataType::UInt16),
            (PrimitiveType::UInt32, DataType::UInt32),
            (PrimitiveType::UInt64, DataType::UInt64),
            (PrimitiveType::Int8, DataType::Int8),
            (PrimitiveType::Int16, DataType::Int16),
            (PrimitiveType::Int32, DataType::Int32),
            (PrimitiveType::Int64, DataType::Int64),
            (PrimitiveType::Float32, DataType::Float32),
            (PrimitiveType::Float64, DataType::Float64),
            (PrimitiveType::Bool, DataType::Boolean),
        ];
        for (primitive, arrow) in expected {
            assert_eq!(
                PrimitiveType::parse(match primitive {
                    PrimitiveType::UInt8 => "UInt8",
                    PrimitiveType::UInt16 => "UInt16",
                    PrimitiveType::UInt32 => "UInt32",
                    PrimitiveType::UInt64 => "UInt64",
                    PrimitiveType::Int8 => "Int8",
                    PrimitiveType::Int16 => "Int16",
                    PrimitiveType::Int32 => "Int32",
                    PrimitiveType::Int64 => "Int64",
                    PrimitiveType::Float32 => "Float32",
                    PrimitiveType::Float64 => "Float64",
                    PrimitiveType::Bool => "Bool",
                })
                .unwrap(),
                primitive
            );
            assert_eq!(primitive.arrow_type(), arrow);
        }
    }

    #[test]
    fn exclusive_float_endpoints_reject_empty_representable_interval() {
        let lo = 1.0f64;
        let hi = lo.next_up();
        let result = CompiledSchema::new(vec![field(
            "x",
            PrimitiveType::Float64,
            false,
            Some(Bound {
                value: BoundValue::Float(lo),
                inclusive: false,
            }),
            Some(Bound {
                value: BoundValue::Float(hi),
                inclusive: false,
            }),
        )]);
        assert!(result.is_err());
    }

    #[test]
    fn independent_scalar_scan_preserves_row_major_primary_errors_and_counts() {
        let schema = CompiledSchema::new(vec![
            field(
                "a",
                PrimitiveType::UInt8,
                false,
                Some(Bound {
                    value: BoundValue::Integer(1),
                    inclusive: true,
                }),
                None,
            ),
            field(
                "b",
                PrimitiveType::Float64,
                true,
                Some(Bound {
                    value: BoundValue::Float(0.0),
                    inclusive: false,
                }),
                None,
            ),
        ])
        .unwrap();
        let arrow_schema = Arc::new(Schema::new(vec![
            Field::new("a", DataType::UInt8, false),
            Field::new("b", DataType::Float64, true),
        ]));
        let batch = RecordBatch::try_new(
            arrow_schema,
            vec![
                Arc::new(UInt8Array::from(vec![0, 2, 3])) as ArrayRef,
                Arc::new(Float64Array::from(vec![
                    Some(f64::NAN),
                    Some(-0.0),
                    Some(1.0),
                ])) as ArrayRef,
            ],
        )
        .unwrap();
        let plan = WorkspacePlan::for_schema(&schema, 3).unwrap();
        let mut acc = Accumulator::try_new(schema.fields.len(), 3).unwrap();
        acc.add_batch(&schema, &batch).unwrap();
        let report = acc.finish(plan).unwrap();
        assert_eq!(report.rows_examined, 3);
        assert_eq!(report.error_count, 3);
        assert_eq!(
            report
                .samples
                .iter()
                .map(|e| (e.row, e.field_index, e.code))
                .collect::<Vec<_>>(),
            vec![
                (0, 0, ErrorCode::LowerBound),
                (0, 1, ErrorCode::NonFinite),
                (1, 1, ErrorCode::LowerBound),
            ]
        );
    }

    #[test]
    fn integer_upper_bounds_do_not_overflow_at_max() {
        let schema = CompiledSchema::new(vec![field(
            "x",
            PrimitiveType::UInt64,
            false,
            Some(Bound {
                value: BoundValue::Integer(u64::MAX),
                inclusive: false,
            }),
            None,
        )]);
        assert!(schema.is_err());
        let schema = CompiledSchema::new(vec![field(
            "x",
            PrimitiveType::UInt64,
            false,
            None,
            Some(Bound {
                value: BoundValue::Integer(u64::MAX),
                inclusive: false,
            }),
        )])
        .unwrap();
        assert_eq!(
            schema.fields[0].upper.unwrap().value,
            BoundValue::Integer(u64::MAX)
        );
    }

    #[test]
    fn empty_batch_does_not_increment_rows() {
        let schema =
            CompiledSchema::new(vec![field("x", PrimitiveType::UInt64, false, None, None)])
                .unwrap();
        let arrow_schema = Arc::new(Schema::new(vec![Field::new("x", DataType::UInt64, false)]));
        let batch = RecordBatch::try_new(
            arrow_schema,
            vec![Arc::new(UInt64Array::from(Vec::<u64>::new())) as ArrayRef],
        )
        .unwrap();
        let mut acc = Accumulator::try_new(schema.fields.len(), 0).unwrap();
        acc.add_batch(&schema, &batch).unwrap();
        assert_eq!(
            acc.finish(WorkspacePlan::for_schema(&schema, 0).unwrap())
                .unwrap()
                .rows_examined,
            0
        );
    }

    #[test]
    fn synthetic_row_and_error_counters_fail_closed_on_overflow() {
        let schema =
            CompiledSchema::new(vec![field("x", PrimitiveType::UInt64, false, None, None)])
                .unwrap();
        let arrow_schema = Arc::new(Schema::new(vec![Field::new("x", DataType::UInt64, false)]));
        let batch = RecordBatch::try_new(
            arrow_schema,
            vec![Arc::new(UInt64Array::from(vec![1])) as ArrayRef],
        )
        .unwrap();

        let mut rows = Accumulator::try_new(1, 0).unwrap();
        rows.rows_examined = u64::MAX;
        assert_eq!(
            rows.add_batch(&schema, &batch).unwrap_err(),
            "row count overflow"
        );

        let mut errors = Accumulator::try_new(1, 0).unwrap();
        errors.error_count = u64::MAX;
        assert_eq!(
            errors.record(0, 0, ErrorCode::LowerBound).unwrap_err(),
            "error count overflow"
        );
    }

    #[test]
    fn fixed_bounded_schema_text_is_utf8_safe_and_marked() {
        let text = "列".repeat(120);
        let bounded = BoundedText::<256>::new(&text);
        assert!(bounded.as_str().ends_with('…'));
        assert!(bounded.as_str().len() <= 256);
        assert!(bounded.as_str().is_char_boundary(bounded.as_str().len()));
    }
}
