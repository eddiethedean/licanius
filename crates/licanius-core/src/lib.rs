//! Python-independent strict primitive validation engine.
//!
//! This crate owns only bounded diagnostic and traversal metadata. Arrow values
//! and bitmaps remain borrowed through Arrow Rust's imported array buffers.
#![deny(unsafe_code)]

use arrow_array::{
    Array, BooleanArray, Float32Array, Float64Array, Int8Array, Int16Array, Int32Array, Int64Array,
    RecordBatch, UInt8Array, UInt16Array, UInt32Array, UInt64Array,
};
use arrow_buffer::{BooleanBuffer, NullBuffer, bit_iterator::BitSliceIterator};
use arrow_schema::{DataType, Schema};
use std::collections::{HashMap, HashSet};
use std::mem::size_of;
use std::ops::Range;
use std::sync::Arc;

mod execution;
mod simd;
mod summary;
pub use execution::{ArrowExecution, PARALLEL_SAMPLE_CAP, WorkspacePlan};
use simd::{PORTABLE, Reducer};
pub use summary::FailureCounts;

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
    Boolean(bool),
}

#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct FieldRules {
    pub equal: Option<BoundValue>,
    pub not_equal: Option<BoundValue>,
    pub multiple_of: Option<BoundValue>,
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
    pub rules: FieldRules,
}

/// A field whose constraints have been checked by schema compilation.
#[derive(Clone, Copy)]
pub struct CompiledField<'a>(&'a FieldSpec);

impl<'a> CompiledField<'a> {
    pub fn spec(self) -> &'a FieldSpec {
        self.0
    }

    pub fn check_scalar(self, value: ScalarValue) -> Option<ErrorCode> {
        check_scalar(self.0, value)
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct CompiledSchema {
    fields: Vec<FieldSpec>,
    lookup: Option<HashMap<String, usize>>,
    arrow_rules: Vec<ArrowRule>,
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
            validate_rules(field)?;
        }
        let lookup = if fields.len() > 8 {
            let mut index = HashMap::new();
            index
                .try_reserve(fields.len())
                .map_err(|_| "could not reserve compiled field lookup".to_string())?;
            for (position, field) in fields.iter().enumerate() {
                // Schema-owned names only; hash lookups borrow source UTF-8.
                index.insert(field.name.clone(), position);
            }
            Some(index)
        } else {
            None
        };
        let mut arrow_rules = Vec::new();
        arrow_rules
            .try_reserve_exact(fields.len())
            .map_err(|_| "could not reserve compiled Arrow rules".to_string())?;
        arrow_rules.extend(fields.iter().map(ArrowRule::compile));
        Ok(Self {
            fields,
            lookup,
            arrow_rules,
        })
    }

    pub fn fields(&self) -> &[FieldSpec] {
        &self.fields
    }

    pub fn field(&self, index: usize) -> Option<CompiledField<'_>> {
        self.fields.get(index).map(CompiledField)
    }

    pub fn compiled_fields(&self) -> impl Iterator<Item = CompiledField<'_>> {
        self.fields.iter().map(CompiledField)
    }

    pub fn field_index(&self, name: &str) -> Option<usize> {
        match &self.lookup {
            Some(index) => index.get(name).copied(),
            None => self.fields.iter().position(|field| field.name == name),
        }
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

fn validate_rules(field: &FieldSpec) -> Result<(), String> {
    let check = |value: BoundValue| -> bool {
        match (field.primitive, value) {
            (PrimitiveType::UInt8, BoundValue::Integer(v)) => v <= u8::MAX as u64,
            (PrimitiveType::UInt16, BoundValue::Integer(v)) => v <= u16::MAX as u64,
            (PrimitiveType::UInt32, BoundValue::Integer(v)) => v <= u32::MAX as u64,
            (PrimitiveType::UInt64, BoundValue::Integer(_)) => true,
            (PrimitiveType::Int8, BoundValue::Signed(v)) => i8::try_from(v).is_ok(),
            (PrimitiveType::Int16, BoundValue::Signed(v)) => i16::try_from(v).is_ok(),
            (PrimitiveType::Int32, BoundValue::Signed(v)) => i32::try_from(v).is_ok(),
            (PrimitiveType::Int64, BoundValue::Signed(_)) => true,
            (PrimitiveType::Float32, BoundValue::Float(v)) => {
                v.is_finite() && (v as f32) as f64 == v
            }
            (PrimitiveType::Float32, BoundValue::Integer(v)) => (v as f32) as u128 == v as u128,
            (PrimitiveType::Float32, BoundValue::Signed(v)) => (v as f32) as i128 == v as i128,
            (PrimitiveType::Float64, BoundValue::Float(v)) => v.is_finite(),
            (PrimitiveType::Float64, BoundValue::Integer(v)) => (v as f64) as u128 == v as u128,
            (PrimitiveType::Float64, BoundValue::Signed(v)) => (v as f64) as i128 == v as i128,
            (PrimitiveType::Bool, BoundValue::Boolean(_)) => true,
            _ => false,
        }
    };
    for value in [
        field.rules.equal,
        field.rules.not_equal,
        field.rules.multiple_of,
    ]
    .into_iter()
    .flatten()
    {
        if !check(value) {
            return Err(format!(
                "constraint value is not representable for field '{}'",
                field.name
            ));
        }
    }
    if field.primitive == PrimitiveType::Bool && field.rules.multiple_of.is_some() {
        return Err(format!(
            "Bool field '{}' does not support MultipleOf",
            field.name
        ));
    }
    if let Some(divisor) = field.rules.multiple_of {
        let positive = match divisor {
            BoundValue::Integer(v) => v > 0,
            BoundValue::Signed(v) => v > 0,
            BoundValue::Float(v) => v.is_finite() && v > 0.0,
            BoundValue::Boolean(_) => false,
        };
        if !positive {
            return Err(format!(
                "MultipleOf for field '{}' must be strictly positive",
                field.name
            ));
        }
    }
    if let (Some(equal), Some(not_equal)) = (field.rules.equal, field.rules.not_equal)
        && equal == not_equal
    {
        return Err(format!("Eq and Ne conflict for field '{}'", field.name));
    }
    if let Some(equal) = field.rules.equal {
        if field
            .lower
            .is_some_and(|bound| !value_satisfies_bound(equal, bound, true))
            || field
                .upper
                .is_some_and(|bound| !value_satisfies_bound(equal, bound, false))
        {
            return Err(format!(
                "Eq for field '{}' conflicts with its bounds",
                field.name
            ));
        }
        if field
            .rules
            .multiple_of
            .is_some_and(|divisor| !value_is_multiple(equal, divisor))
        {
            return Err(format!(
                "Eq for field '{}' conflicts with MultipleOf",
                field.name
            ));
        }
    }
    // Singleton detection must use the effective representable interval, not
    // merely equal declared endpoints (exclusive adjacent bounds can also
    // select exactly one representable value).
    if let Some((first, last)) = effective_range(field)
        && bound_values_equal(first, last)
    {
        if field
            .rules
            .not_equal
            .is_some_and(|value| bound_values_equal(first, value))
        {
            return Err(format!(
                "bounds and Ne admit no value for field '{}'",
                field.name
            ));
        }
        if field
            .rules
            .multiple_of
            .is_some_and(|divisor| !value_is_multiple(first, divisor))
        {
            return Err(format!(
                "bounds and MultipleOf admit no value for field '{}'",
                field.name
            ));
        }
    }
    Ok(())
}

fn bound_values_equal(left: BoundValue, right: BoundValue) -> bool {
    match (left, right) {
        (BoundValue::Integer(a), BoundValue::Integer(b)) => a == b,
        (BoundValue::Signed(a), BoundValue::Signed(b)) => a == b,
        (BoundValue::Float(a), BoundValue::Float(b)) => a == b,
        (BoundValue::Boolean(a), BoundValue::Boolean(b)) => a == b,
        _ => false,
    }
}

fn value_satisfies_bound(value: BoundValue, bound: Bound, lower: bool) -> bool {
    let ordering = match (value, bound.value) {
        (BoundValue::Integer(a), BoundValue::Integer(b)) => a.cmp(&b),
        (BoundValue::Signed(a), BoundValue::Signed(b)) => a.cmp(&b),
        (BoundValue::Float(a), BoundValue::Float(b)) => {
            a.partial_cmp(&b).expect("validated finite rule values")
        }
        (BoundValue::Boolean(a), BoundValue::Boolean(b)) => a.cmp(&b),
        _ => return false,
    };
    if lower {
        ordering.is_gt() || (ordering.is_eq() && bound.inclusive)
    } else {
        ordering.is_lt() || (ordering.is_eq() && bound.inclusive)
    }
}

fn value_is_multiple(value: BoundValue, divisor: BoundValue) -> bool {
    match (value, divisor) {
        (BoundValue::Integer(value), BoundValue::Integer(divisor)) => value % divisor == 0,
        (BoundValue::Signed(value), BoundValue::Signed(divisor)) => value % divisor == 0,
        (BoundValue::Float(value), BoundValue::Float(divisor)) => float_is_multiple(value, divisor),
        _ => false,
    }
}

fn float_dyadic(value: f64) -> (u64, i32) {
    let bits = value.abs().to_bits();
    let exponent = ((bits >> 52) & 0x7ff) as i32;
    let fraction = bits & ((1u64 << 52) - 1);
    let (mut significand, mut power) = if exponent == 0 {
        (fraction, -1074)
    } else {
        ((1u64 << 52) | fraction, exponent - 1023 - 52)
    };
    if significand != 0 {
        let shift = significand.trailing_zeros();
        significand >>= shift;
        power += shift as i32;
    }
    (significand, power)
}

/// Tests exact divisibility for finite floats and a finite, nonzero divisor.
pub fn float_is_multiple(value: f64, divisor: f64) -> bool {
    if !value.is_finite() || !divisor.is_finite() || divisor == 0.0 {
        return false;
    }
    if value == 0.0 {
        return true;
    }
    let (numerator, numerator_power) = float_dyadic(value);
    let (denominator, denominator_power) = float_dyadic(divisor);
    numerator_power >= denominator_power && numerator % denominator == 0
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
            (PrimitiveType::Float32, BoundValue::Integer(v)) if (v as f32) as u128 == v as u128 => {
            }
            (PrimitiveType::Float32, BoundValue::Signed(v)) if (v as f32) as i128 == v as i128 => {}
            (PrimitiveType::Float64, BoundValue::Float(v)) if v.is_finite() => {}
            (PrimitiveType::Float64, BoundValue::Integer(v)) if (v as f64) as u128 == v as u128 => {
            }
            (PrimitiveType::Float64, BoundValue::Signed(v)) if (v as f64) as i128 == v as i128 => {}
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

    if effective_range(field).is_none() {
        return Err(format!(
            "bounds for field '{}' admit no representable value",
            field.name
        ));
    }
    Ok(())
}

/// Return the first and last representable values, including type limits.
/// Integer endpoint adjustment uses a wider signed domain, so no native-width
/// overflow occurs even at UInt64/Int64 extrema.
fn effective_range(field: &FieldSpec) -> Option<(BoundValue, BoundValue)> {
    macro_rules! integer_range {
        ($ty:ty, $variant:ident) => {{
            let first = match field.lower {
                None => <$ty>::MIN as i128,
                Some(Bound {
                    value: BoundValue::$variant(v),
                    inclusive,
                }) => v as i128 + i128::from(!inclusive),
                _ => return None,
            };
            let last = match field.upper {
                None => <$ty>::MAX as i128,
                Some(Bound {
                    value: BoundValue::$variant(v),
                    inclusive,
                }) => v as i128 - i128::from(!inclusive),
                _ => return None,
            };
            if first > last || first < <$ty>::MIN as i128 || last > <$ty>::MAX as i128 {
                None
            } else {
                Some((
                    BoundValue::$variant(first as _),
                    BoundValue::$variant(last as _),
                ))
            }
        }};
    }
    macro_rules! float_range {
        ($ty:ty) => {{
            let first = field.lower.map_or(<$ty>::MIN, |bound| {
                let value = bound_as_float(bound.value) as $ty;
                if bound.inclusive {
                    value
                } else {
                    value.next_up()
                }
            });
            let last = field.upper.map_or(<$ty>::MAX, |bound| {
                let value = bound_as_float(bound.value) as $ty;
                if bound.inclusive {
                    value
                } else {
                    value.next_down()
                }
            });
            if first.is_finite() && last.is_finite() && first <= last {
                Some((
                    BoundValue::Float(first as f64),
                    BoundValue::Float(last as f64),
                ))
            } else {
                None
            }
        }};
    }
    match field.primitive {
        PrimitiveType::UInt8 => integer_range!(u8, Integer),
        PrimitiveType::UInt16 => integer_range!(u16, Integer),
        PrimitiveType::UInt32 => integer_range!(u32, Integer),
        PrimitiveType::UInt64 => integer_range!(u64, Integer),
        PrimitiveType::Int8 => integer_range!(i8, Signed),
        PrimitiveType::Int16 => integer_range!(i16, Signed),
        PrimitiveType::Int32 => integer_range!(i32, Signed),
        PrimitiveType::Int64 => integer_range!(i64, Signed),
        PrimitiveType::Float32 => float_range!(f32),
        PrimitiveType::Float64 => float_range!(f64),
        PrimitiveType::Bool if field.lower.is_none() && field.upper.is_none() => {
            Some((BoundValue::Boolean(false), BoundValue::Boolean(true)))
        }
        PrimitiveType::Bool => None,
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum ErrorCode {
    NullNotAllowed = 1,
    NonFinite = 2,
    LowerBound = 3,
    UpperBound = 4,
    NotEqual = 5,
    ForbiddenValue = 6,
    NotMultipleOf = 7,
    TypeMismatch = 8,
    OutOfRange = 9,
    InvalidToken = 10,
    PrecisionLoss = 11,
    MissingField = 12,
    InvalidRow = 13,
    ExtraField = 14,
    InvalidKey = 15,
}

impl ErrorCode {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::NullNotAllowed => "null_not_allowed",
            Self::NonFinite => "non_finite",
            Self::LowerBound => "lower_bound",
            Self::UpperBound => "upper_bound",
            Self::NotEqual => "not_equal",
            Self::ForbiddenValue => "forbidden_value",
            Self::NotMultipleOf => "not_multiple_of",
            Self::TypeMismatch => "type_mismatch",
            Self::OutOfRange => "out_of_range",
            Self::InvalidToken => "invalid_token",
            Self::PrecisionLoss => "precision_loss",
            Self::MissingField => "missing_field",
            Self::InvalidRow => "invalid_row",
            Self::ExtraField => "extra_field",
            Self::InvalidKey => "invalid_key",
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

#[derive(Debug)]
struct Accumulator {
    samples: Vec<ErrorSample>,
    sample_limit: usize,
    error_count: u64,
    rows_examined: u64,
    summary: Option<FailureCounts>,
    backends: u8,
}

pub const REPORT_FIXED_BYTES: usize = size_of::<ArrowExecution<'static>>();
pub const FIELD_VIEW_BYTES: usize = 0;

impl Accumulator {
    fn try_new(max_errors: usize) -> Result<Self, String> {
        let mut samples = Vec::new();
        samples
            .try_reserve_exact(max_errors)
            .map_err(|_| "could not reserve the requested error sample capacity".to_string())?;
        Ok(Self {
            samples,
            sample_limit: max_errors,
            error_count: 0,
            rows_examined: 0,
            summary: None,
            backends: 0,
        })
    }

    fn sample_capacity_bytes(&self) -> Result<usize, String> {
        self.samples
            .capacity()
            .checked_mul(size_of::<ErrorSample>())
            .ok_or_else(|| "workspace size overflow".to_string())
    }

    #[cfg(test)]
    fn add_batch(&mut self, schema: &CompiledSchema, batch: &RecordBatch) -> Result<(), String> {
        let final_rows = self.preflight_batch(schema, batch)?;
        self.scan_batch(schema, batch, 0..batch.num_rows())?;
        self.rows_examined = final_rows;
        Ok(())
    }

    fn reset(&mut self, base: u64, cap: usize) {
        self.rows_examined = base;
        self.error_count = 0;
        self.sample_limit = cap;
        self.samples.clear();
        self.backends = 0;
        if let Some(summary) = &mut self.summary {
            summary.clear();
        }
    }

    fn merge(&mut self, local: &Self) -> Result<(), String> {
        self.error_count = self
            .error_count
            .checked_add(local.error_count)
            .ok_or_else(|| "error count overflow".to_string())?;
        let retained = local
            .samples
            .len()
            .min(self.sample_limit - self.samples.len());
        self.samples.extend_from_slice(&local.samples[..retained]);
        self.backends |= local.backends;
        if let (Some(total), Some(local)) = (&mut self.summary, &local.summary) {
            total.merge(local)?;
        }
        Ok(())
    }

    fn preflight_batch(&self, schema: &CompiledSchema, batch: &RecordBatch) -> Result<u64, String> {
        let batch_rows =
            u64::try_from(batch.num_rows()).map_err(|_| "row count overflow".to_string())?;
        let final_rows = self
            .rows_examined
            .checked_add(batch_rows)
            .ok_or_else(|| "row count overflow".to_string())?;
        let fields = batch.schema_ref().fields();
        if fields.len() != schema.fields.len() {
            return Err("record batch column count mismatch".into());
        }
        for (expected, actual) in schema.fields.iter().zip(fields) {
            if actual.name() != &expected.name {
                return Err("record batch field name or order mismatch".into());
            }
            if !matches_physical_type(expected, actual) {
                return Err("record batch physical type mismatch".into());
            }
        }

        // Each field contributes at most one error per row. Check the worst-case
        // addition once before using infallible per-column reductions.
        let cells = batch_rows
            .checked_mul(schema.fields.len() as u64)
            .ok_or_else(|| "error count overflow".to_string())?;
        self.error_count
            .checked_add(cells)
            .ok_or_else(|| "error count overflow".to_string())?;

        Ok(final_rows)
    }

    fn scan_batch(
        &mut self,
        schema: &CompiledSchema,
        batch: &RecordBatch,
        rows: Range<usize>,
    ) -> Result<(), String> {
        if rows.is_empty() {
            return Ok(());
        }
        macro_rules! scan_column {
            ($array_type:ty, $convert:expr, $checker:ident, $array:ident, $field:ident, $field_index:ident, $range:ident) => {{
                let values = $array
                    .as_any()
                    .downcast_ref::<$array_type>()
                    .ok_or_else(|| {
                        format!("physical {:?} array downcast failed", $field.primitive)
                    })?;
                let code =
                    |value| $checker(($convert)(value), $field.lower, $field.upper, $field.rules);
                self.scan_primitive(values, $field, $field_index, rows.clone(), $range, code)?;
            }};
        }
        for (field_index, rule) in schema.arrow_rules.iter().enumerate() {
            let field = &schema.fields[field_index];
            let array = batch.column(field_index);
            match *rule {
                ArrowRule::UInt8(range) => scan_column!(
                    UInt8Array,
                    |v: u8| v as u64,
                    check_integer,
                    array,
                    field,
                    field_index,
                    range
                ),
                ArrowRule::UInt16(range) => {
                    scan_column!(
                        UInt16Array,
                        |v: u16| v as u64,
                        check_integer,
                        array,
                        field,
                        field_index,
                        range
                    )
                }
                ArrowRule::UInt32(range) => {
                    scan_column!(
                        UInt32Array,
                        |v: u32| v as u64,
                        check_integer,
                        array,
                        field,
                        field_index,
                        range
                    )
                }
                ArrowRule::UInt64(range) => scan_column!(
                    UInt64Array,
                    |v: u64| v,
                    check_integer,
                    array,
                    field,
                    field_index,
                    range
                ),
                ArrowRule::Int8(range) => scan_column!(
                    Int8Array,
                    |v: i8| v as i64,
                    check_signed,
                    array,
                    field,
                    field_index,
                    range
                ),
                ArrowRule::Int16(range) => scan_column!(
                    Int16Array,
                    |v: i16| v as i64,
                    check_signed,
                    array,
                    field,
                    field_index,
                    range
                ),
                ArrowRule::Int32(range) => scan_column!(
                    Int32Array,
                    |v: i32| v as i64,
                    check_signed,
                    array,
                    field,
                    field_index,
                    range
                ),
                ArrowRule::Int64(range) => scan_column!(
                    Int64Array,
                    |v: i64| v,
                    check_signed,
                    array,
                    field,
                    field_index,
                    range
                ),
                ArrowRule::Float32(range) => {
                    scan_column!(
                        Float32Array,
                        |v: f32| v as f64,
                        check_float,
                        array,
                        field,
                        field_index,
                        range
                    )
                }
                ArrowRule::Float64(range) => scan_column!(
                    Float64Array,
                    |v: f64| v,
                    check_float,
                    array,
                    field,
                    field_index,
                    range
                ),
                ArrowRule::Bool(false_code, true_code) => {
                    let values = array
                        .as_any()
                        .downcast_ref::<BooleanArray>()
                        .ok_or_else(|| "physical Bool array downcast failed".to_string())?;
                    self.scan_boolean(
                        values,
                        field,
                        field_index,
                        rows.clone(),
                        false_code,
                        true_code,
                    )?;
                }
            }
        }
        Ok(())
    }

    /// Once a position cannot improve the prefix, later positions in this column cannot either.
    #[inline]
    fn can_sample(&self, row: u64, field_index: usize) -> bool {
        self.sample_limit != 0
            && (self.samples.len() < self.sample_limit
                || self
                    .samples
                    .last()
                    .is_some_and(|last| (row, field_index as u32) < (last.row, last.field_index)))
    }

    fn sample(&mut self, row: u64, field_index: usize, code: ErrorCode) {
        if !self.can_sample(row, field_index) {
            return;
        }
        let sample = ErrorSample {
            row,
            field_index: field_index as u32,
            code,
            reserved: [0; 3],
        };
        if self.samples.len() == self.sample_limit {
            self.samples.pop();
        }
        let at = self.samples.partition_point(|current| {
            (current.row, current.field_index) <= (sample.row, sample.field_index)
        });
        self.samples.insert(at, sample);
    }

    #[cfg(test)]
    fn record(&mut self, row: u64, field_index: usize, code: ErrorCode) -> Result<(), String> {
        self.error_count = self
            .error_count
            .checked_add(1)
            .ok_or_else(|| "error count overflow".to_string())?;
        self.sample(row, field_index, code);
        Ok(())
    }

    fn null_run(&mut self, start: usize, end: usize, field: usize) {
        self.error_count += (end - start) as u64;
        for index in start..end {
            let row = self.rows_examined + index as u64;
            if !self.can_sample(row, field) {
                break;
            }
            self.sample(row, field, ErrorCode::NullNotAllowed);
        }
    }

    /// Count contiguous values without constructing diagnostics; only revisit failing tiles
    /// while their positions can contribute to the global ordered prefix.
    fn scan_values<T: Copy, Counts: TileCounts>(
        &mut self,
        values: &[T],
        start: usize,
        field: usize,
        count: impl Fn(&[T]) -> Counts,
        code: impl Fn(T) -> Option<ErrorCode>,
    ) -> Result<(), String> {
        const TILE: usize = 1024;
        let mut offset = 0;
        while offset < values.len()
            && self.can_sample(self.rows_examined + (start + offset) as u64, field)
        {
            let end = offset.saturating_add(TILE).min(values.len());
            let block = &values[offset..end];
            let bad = count(block).accumulate(self, field)?;
            if bad != 0 {
                let mut remaining = bad;
                for (index, &value) in block.iter().enumerate() {
                    let row = self.rows_examined + (start + offset + index) as u64;
                    if !self.can_sample(row, field) {
                        break;
                    }
                    if let Some(reason) = code(value) {
                        self.sample(row, field, reason);
                        remaining -= 1;
                        if remaining == 0 {
                            break;
                        }
                    }
                }
            }
            offset = end;
        }
        if offset < values.len() {
            count(&values[offset..]).accumulate(self, field)?;
        }
        Ok(())
    }

    fn scan_primitive<A>(
        &mut self,
        array: &arrow_array::PrimitiveArray<A>,
        field: &FieldSpec,
        index: usize,
        rows: Range<usize>,
        range: Option<(A::Native, A::Native)>,
        code: impl Fn(A::Native) -> Option<ErrorCode> + Copy,
    ) -> Result<(), String>
    where
        A: arrow_array::types::ArrowPrimitiveType,
        A::Native: RangeKernel,
    {
        let (start_row, len) = (rows.start, rows.len());
        let values = &array.values()[rows];
        let nulls = array.nulls().filter(|n| n.null_count() != 0);
        let full_domain = range.is_some_and(|(lo, hi)| A::Native::full_domain(lo, hi));
        if full_domain && (field.nullable || nulls.is_none()) {
            return Ok(());
        }
        let validity = nulls.map(|n| BitmapView::new(n.inner(), start_row, len));
        let known_null_count = nulls.and_then(|n| known_null_count(n, len));
        if known_null_count == Some(len) {
            if !field.nullable {
                self.backends |= PORTABLE;
                self.null_run(start_row, start_row + len, index);
                if let Some(summary) = &mut self.summary {
                    summary.add(Some(index), ErrorCode::NullNotAllowed, len as u64)?;
                }
            }
            return Ok(());
        }
        if full_domain {
            return self.scan_required_nulls(
                validity.expect("required integral field has a bitmap"),
                start_row,
                index,
                known_null_count,
            );
        }
        if self.summary.is_some() {
            self.backends |= PORTABLE;
            if let (None, Some((lo, hi))) = (validity, range) {
                return self.scan_values(
                    values,
                    start_row,
                    index,
                    |slice| A::Native::summarize_range(slice, lo, hi),
                    code,
                );
            }
            let code_at = |local: usize| {
                if validity.is_some_and(|bits| !bits.value(local)) {
                    return (!field.nullable).then_some(ErrorCode::NullNotAllowed);
                }
                code(values[local])
            };
            return self.scan_summarized(index, start_row, len, code_at);
        }
        let (reducer, backend) = range.map_or(
            (A::Native::count as Reducer<A::Native>, PORTABLE),
            |(lo, hi)| A::Native::reducer(lo, hi, len, validity.is_none()),
        );
        self.backends |= backend;
        let count = |slice: &[A::Native]| match range {
            Some((lo, hi)) => reducer(slice, lo, hi),
            None => slice
                .iter()
                .fold(0, |n, &value| n + usize::from(code(value).is_some())),
        };
        // Read only valid payloads. For mostly-valid columns, long contiguous spans
        // keep the same vectorizable reducer as the no-null path. Dense or fragmented
        // validity uses bounded 64-bit words and visits only set (valid) bits.
        if let Some(validity) = validity {
            if known_null_count.is_some_and(|count| count <= len / 8) || {
                // Density alone is insufficient: a clustered 50% mask still has
                // long valid spans. Probe up to 16 words for run fragmentation.
                let chunks = validity.chunks();
                let (runs, words) = chunks
                    .iter_padded()
                    .take(16)
                    .fold((0, 0), |(runs, words), word| {
                        (runs + (word & !(word << 1)).count_ones(), words + 1)
                    });
                runs <= 2 * words
            } {
                let mut previous = 0;
                for (start, end) in validity.valid_slices() {
                    if !field.nullable {
                        self.null_run(start_row + previous, start_row + start, index);
                    }
                    self.scan_values(&values[start..end], start_row + start, index, count, code)?;
                    previous = end;
                }
                if !field.nullable {
                    self.null_run(start_row + previous, start_row + len, index);
                }
            } else {
                let chunks = validity.chunks();
                for (word_index, word) in chunks.iter_padded().enumerate() {
                    let start = word_index * 64;
                    let end = start.saturating_add(64).min(values.len());
                    let mask = low_bits(end - start);
                    let valid = word & mask;
                    if valid == mask {
                        self.scan_values(
                            &values[start..end],
                            start_row + start,
                            index,
                            count,
                            code,
                        )?;
                        continue;
                    }
                    let null_bad = if field.nullable { 0 } else { mask & !valid };
                    let values = &values[start..end];
                    // Count before producing diagnostic codes. Select the typed
                    // comparison once per word, and read only valid payloads.
                    let numeric_bad = match range {
                        Some((lo, hi)) => {
                            count_valid_word(values, valid, |v| A::Native::bad(v, lo, hi))
                        }
                        None => count_valid_word(values, valid, |v| code(v).is_some()),
                    };
                    let bad = numeric_bad + null_bad.count_ones() as usize;
                    self.error_count += bad as u64;
                    if bad == 0
                        || !self.can_sample(self.rows_examined + (start_row + start) as u64, index)
                    {
                        continue;
                    }
                    // If numeric count is zero, examine null positions only. Otherwise
                    // inspect valid and required-null positions to preserve row order.
                    let mut candidates = if numeric_bad == 0 {
                        null_bad
                    } else {
                        valid | null_bad
                    };
                    let mut remaining = bad;
                    while candidates != 0 {
                        let bit = candidates.trailing_zeros() as usize;
                        let row = self.rows_examined + (start_row + start + bit) as u64;
                        if !self.can_sample(row, index) {
                            break;
                        }
                        let reason = if valid & (1u64 << bit) == 0 {
                            Some(ErrorCode::NullNotAllowed)
                        } else {
                            code(values[bit])
                        };
                        if let Some(reason) = reason {
                            self.sample(row, index, reason);
                            remaining -= 1;
                            if remaining == 0 {
                                break;
                            }
                        }
                        candidates &= candidates - 1;
                    }
                }
            }
        } else {
            self.scan_values(values, start_row, index, count, code)?;
        }
        Ok(())
    }

    fn scan_required_nulls(
        &mut self,
        validity: BitmapView<'_>,
        start_row: usize,
        field: usize,
        known_count: Option<usize>,
    ) -> Result<(), String> {
        self.backends |= PORTABLE;
        let mut count = known_count.unwrap_or(0) as u64;
        for (word_index, word) in validity.chunks().iter_padded().enumerate() {
            let start = word_index * 64;
            let row = self.rows_examined + (start_row + start) as u64;
            let sample = self.can_sample(row, field);
            if !sample && known_count.is_some() {
                break;
            }
            let mut bad = !word & low_bits((validity.len - start).min(64));
            if known_count.is_none() {
                count += u64::from(bad.count_ones());
            }
            while sample && bad != 0 {
                let row = row + u64::from(bad.trailing_zeros());
                if !self.can_sample(row, field) {
                    break;
                }
                self.sample(row, field, ErrorCode::NullNotAllowed);
                bad &= bad - 1;
            }
        }
        self.error_count += count;
        if let Some(summary) = &mut self.summary {
            summary.add(Some(field), ErrorCode::NullNotAllowed, count)?;
        }
        Ok(())
    }

    fn scan_boolean(
        &mut self,
        array: &BooleanArray,
        field: &FieldSpec,
        index: usize,
        rows: Range<usize>,
        false_code: Option<ErrorCode>,
        true_code: Option<ErrorCode>,
    ) -> Result<(), String> {
        let len = rows.len();
        let nulls = array.nulls().filter(|n| n.null_count() != 0);
        if false_code.is_none() && true_code.is_none() && (field.nullable || nulls.is_none()) {
            return Ok(());
        }
        let validity = nulls.map(|n| BitmapView::new(n.inner(), rows.start, len));
        let known_count = nulls.and_then(|n| known_null_count(n, len));
        if known_count == Some(len) {
            if !field.nullable {
                self.backends |= PORTABLE;
                self.null_run(rows.start, rows.end, index);
                if let Some(summary) = &mut self.summary {
                    summary.add(Some(index), ErrorCode::NullNotAllowed, len as u64)?;
                }
            }
            return Ok(());
        }
        if false_code.is_none() && true_code.is_none() {
            return self.scan_required_nulls(
                validity.expect("required Boolean field has a bitmap"),
                rows.start,
                index,
                known_count,
            );
        }
        self.backends |= PORTABLE;
        let values = BitmapView::new(array.values(), rows.start, len);
        if self.summary.is_some() {
            return self.scan_summarized(index, rows.start, len, |pos| {
                if validity.is_some_and(|bits| !bits.value(pos)) {
                    (!field.nullable).then_some(ErrorCode::NullNotAllowed)
                } else if values.value(pos) {
                    true_code
                } else {
                    false_code
                }
            });
        }
        let mut scan = |start: usize, end: usize| {
            // BooleanBuffer::slice is a borrowed buffer view, not expanded values.
            let bad = match (false_code.is_some(), true_code.is_some()) {
                (false, false) => 0,
                (true, true) => end - start,
                (false, true) => values
                    .chunks()
                    .iter_padded()
                    .map(|word| word.count_ones() as usize)
                    .sum::<usize>(),
                (true, false) => {
                    end - start
                        - values
                            .chunks()
                            .iter_padded()
                            .map(|word| word.count_ones() as usize)
                            .sum::<usize>()
                }
            };
            self.error_count += bad as u64;
            if bad == 0 {
                return;
            }
            for pos in start..end {
                let row = self.rows_examined + (rows.start + pos) as u64;
                if !self.can_sample(row, index) {
                    break;
                }
                if let Some(code) = if values.value(pos) {
                    true_code
                } else {
                    false_code
                } {
                    self.sample(row, index, code);
                }
            }
        };
        if let Some(validity) = validity {
            let value_chunks = values.chunks();
            let valid_chunks = validity.chunks();
            for (word_index, (value_word, valid_word)) in value_chunks
                .iter_padded()
                .zip(valid_chunks.iter_padded())
                .enumerate()
            {
                let start = word_index * 64;
                let mask = low_bits((len - start).min(64));
                let valid = valid_word & mask;
                let mut bad = if field.nullable { 0 } else { !valid & mask };
                if false_code.is_some() {
                    bad |= !value_word & valid;
                }
                if true_code.is_some() {
                    bad |= value_word & valid;
                }
                self.error_count += bad.count_ones() as u64;
                while bad != 0 {
                    let bit = bad.trailing_zeros() as usize;
                    let row = self.rows_examined + (rows.start + start + bit) as u64;
                    if !self.can_sample(row, index) {
                        break;
                    }
                    let reason = if valid & (1u64 << bit) == 0 {
                        ErrorCode::NullNotAllowed
                    } else if value_word & (1u64 << bit) != 0 {
                        true_code.expect("true failure bit")
                    } else {
                        false_code.expect("false failure bit")
                    };
                    self.sample(row, index, reason);
                    bad &= bad - 1;
                }
            }
        } else {
            scan(0, len);
        }
        Ok(())
    }

    fn scan_summarized(
        &mut self,
        field: usize,
        start: usize,
        len: usize,
        code_at: impl Fn(usize) -> Option<ErrorCode>,
    ) -> Result<(), String> {
        for pos in 0..len {
            if let Some(code) = code_at(pos) {
                self.summary
                    .as_mut()
                    .expect("enabled summary")
                    .add(Some(field), code, 1)?;
                // Group and batch totals are bounded by preflight_batch.
                self.error_count += 1;
                self.sample(self.rows_examined + (start + pos) as u64, field, code);
            }
        }
        Ok(())
    }

    #[cfg(test)]
    fn finish(self, plan: WorkspacePlan) -> Result<ValidationReport, String> {
        Ok(ValidationReport {
            rows_examined: self.rows_examined,
            error_count: self.error_count,
            samples: self.samples,
            summary: self.summary,
            backends: self.backends,
            effective_workers: usize::from(self.rows_examined != 0),
            plan,
        })
    }
}

#[derive(Clone, Copy)]
struct BitmapView<'a> {
    buffer: &'a BooleanBuffer,
    offset: usize,
    len: usize,
}

impl<'a> BitmapView<'a> {
    fn new(buffer: &'a BooleanBuffer, offset: usize, len: usize) -> Self {
        debug_assert!(offset <= buffer.len() && len <= buffer.len() - offset);
        Self {
            buffer,
            offset,
            len,
        }
    }

    fn value(self, index: usize) -> bool {
        self.buffer.value(self.offset + index)
    }

    fn chunks(self) -> arrow_buffer::bit_chunk_iterator::BitChunks<'a> {
        self.buffer
            .inner()
            .bit_chunks(self.buffer.offset() + self.offset, self.len)
    }

    fn valid_slices(self) -> BitSliceIterator<'a> {
        BitSliceIterator::new(
            self.buffer.values(),
            self.buffer.offset() + self.offset,
            self.len,
        )
    }
}

fn known_null_count(nulls: &NullBuffer, len: usize) -> Option<usize> {
    if nulls.len() == len {
        Some(nulls.null_count())
    } else if nulls.null_count() == nulls.len() {
        Some(len)
    } else {
        None
    }
}

macro_rules! arrow_rules {
    ($($kind:ident: $native:ty),+ $(,)?) => {
        #[derive(Clone, Copy, Debug, PartialEq)]
        enum ArrowRule {
            $($kind(Option<($native, $native)>),)+
            Bool(Option<ErrorCode>, Option<ErrorCode>),
        }

        impl ArrowRule {
            fn compile(field: &FieldSpec) -> Self {
                let range_only = field.rules == FieldRules::default();
                match field.primitive {
                    $(PrimitiveType::$kind => Self::$kind(
                        if range_only { <$native>::range(field.lower, field.upper) } else { None }
                    ),)+
                    PrimitiveType::Bool => Self::Bool(check_bool(false, field.rules), check_bool(true, field.rules)),
                }
            }

            fn validates_values(self) -> bool {
                match self {
                    $(Self::$kind(range) => !range.is_some_and(|(lo, hi)| <$native>::full_domain(lo, hi)),)+
                    Self::Bool(false_code, true_code) => false_code.is_some() || true_code.is_some(),
                }
            }
        }
    };
}

arrow_rules!(
    UInt8: u8, UInt16: u16, UInt32: u32, UInt64: u64,
    Int8: i8, Int16: i16, Int32: i32, Int64: i64, Float32: f32, Float64: f64,
);

/// Range-only plans normalize exclusive endpoints to the first/last representable
/// value. The slow scalar checker remains authoritative for diagnostic codes and
/// for rule combinations; all ranges here are validated before entering the loop.
#[inline]
fn low_bits(len: usize) -> u64 {
    if len == 64 {
        u64::MAX
    } else {
        (1u64 << len) - 1
    }
}

/// Count selected positions without touching null payloads. Regular alternating
/// masks use a strided iterator; arbitrary words walk only their set bits.
#[inline]
fn count_valid_word<T: Copy>(values: &[T], valid: u64, bad: impl Fn(T) -> bool) -> usize {
    if valid == 0 {
        return 0;
    }
    let mask = low_bits(values.len());
    const EVEN: u64 = 0x5555_5555_5555_5555;
    if valid == mask & EVEN {
        return values
            .iter()
            .step_by(2)
            .fold(0, |n, &v| n + usize::from(bad(v)));
    }
    if valid == mask & !EVEN {
        return values[1..]
            .iter()
            .step_by(2)
            .fold(0, |n, &v| n + usize::from(bad(v)));
    }
    let mut bits = valid;
    let mut count = 0;
    while bits != 0 {
        let bit = bits.trailing_zeros() as usize;
        count += usize::from(bad(values[bit]));
        bits &= bits - 1;
    }
    count
}

trait TileCounts {
    fn accumulate(self, scan: &mut Accumulator, field: usize) -> Result<usize, String>;
}

impl TileCounts for usize {
    #[inline]
    fn accumulate(self, scan: &mut Accumulator, _field: usize) -> Result<usize, String> {
        scan.error_count += self as u64;
        Ok(self)
    }
}

#[derive(Default)]
struct RangeCounts {
    lower: usize,
    upper: usize,
    non_finite: usize,
}

impl TileCounts for RangeCounts {
    fn accumulate(self, scan: &mut Accumulator, field: usize) -> Result<usize, String> {
        let summary = scan.summary.as_mut().expect("enabled summary");
        summary.add(Some(field), ErrorCode::LowerBound, self.lower as u64)?;
        summary.add(Some(field), ErrorCode::UpperBound, self.upper as u64)?;
        summary.add(Some(field), ErrorCode::NonFinite, self.non_finite as u64)?;
        // The three predicates are disjoint and each tile was bounded in preflight.
        (self.lower + self.upper + self.non_finite).accumulate(scan, field)
    }
}

trait RangeKernel: Copy {
    fn range(lower: Option<Bound>, upper: Option<Bound>) -> Option<(Self, Self)>;
    fn count(values: &[Self], lo: Self, hi: Self) -> usize;
    fn full_domain(lo: Self, hi: Self) -> bool;
    fn summarize_range(values: &[Self], lo: Self, hi: Self) -> RangeCounts;
    fn bad(value: Self, lo: Self, hi: Self) -> bool;
    fn reducer(_lo: Self, _hi: Self, _len: usize, _native: bool) -> (Reducer<Self>, u8) {
        (Self::count, PORTABLE)
    }
}

macro_rules! integer_kernel {
    ($t:ty, $u:ty, $variant:ident $(, $reducer:path)?) => {
        impl RangeKernel for $t {
            $(
                fn reducer(lo: Self, hi: Self, len: usize, native: bool) -> (Reducer<Self>, u8) {
                    $reducer(lo, hi, len, native)
                }
            )?
            fn range(lower: Option<Bound>, upper: Option<Bound>) -> Option<(Self, Self)> {
                let lo = match lower {
                    None => Self::MIN,
                    Some(Bound {
                        value: BoundValue::$variant(v),
                        inclusive,
                    }) => {
                        let v = Self::try_from(v).ok()?;
                        if inclusive { v } else { v.checked_add(1)? }
                    }
                    _ => return None,
                };
                let hi = match upper {
                    None => Self::MAX,
                    Some(Bound {
                        value: BoundValue::$variant(v),
                        inclusive,
                    }) => {
                        let v = Self::try_from(v).ok()?;
                        if inclusive { v } else { v.checked_sub(1)? }
                    }
                    _ => return None,
                };
                (lo <= hi).then_some((lo, hi))
            }
            #[inline]
            fn full_domain(lo: Self, hi: Self) -> bool {
                lo == Self::MIN && hi == Self::MAX
            }
            #[inline]
            fn bad(value: Self, lo: Self, hi: Self) -> bool {
                (value.wrapping_sub(lo) as $u) > (hi.wrapping_sub(lo) as $u)
            }
            #[inline]
            fn summarize_range(values: &[Self], lo: Self, hi: Self) -> RangeCounts {
                let mut counts = RangeCounts::default();
                for &value in values {
                    counts.lower += usize::from(value < lo);
                    counts.upper += usize::from(value > hi);
                }
                counts
            }
            #[inline]
            fn count(values: &[Self], lo: Self, hi: Self) -> usize {
                if lo == Self::MIN && hi == Self::MAX {
                    0
                } else if lo == Self::MIN {
                    values.iter().fold(0, |n, &v| n + usize::from(v > hi))
                } else if hi == Self::MAX {
                    values.iter().fold(0, |n, &v| n + usize::from(v < lo))
                } else {
                    let width = hi.wrapping_sub(lo) as $u;
                    values.iter().fold(0, |n, &v| {
                        n + usize::from((v.wrapping_sub(lo) as $u) > width)
                    })
                }
            }
        }
    };
}
integer_kernel!(u8, u8, Integer);
integer_kernel!(u16, u16, Integer);
integer_kernel!(u32, u32, Integer);
integer_kernel!(u64, u64, Integer, simd::u64_reducer);
integer_kernel!(i8, u8, Signed);
integer_kernel!(i16, u16, Signed);
integer_kernel!(i32, u32, Signed);
integer_kernel!(i64, u64, Signed);

macro_rules! float_kernel {
    ($t:ty) => {
        impl RangeKernel for $t {
            fn range(lower: Option<Bound>, upper: Option<Bound>) -> Option<(Self, Self)> {
                let lo = lower.map_or(Self::MIN, |b| {
                    let v = bound_as_float(b.value) as Self;
                    if b.inclusive { v } else { v.next_up() }
                });
                let hi = upper.map_or(Self::MAX, |b| {
                    let v = bound_as_float(b.value) as Self;
                    if b.inclusive { v } else { v.next_down() }
                });
                (lo.is_finite() && hi.is_finite() && lo <= hi).then_some((lo, hi))
            }
            #[inline]
            fn full_domain(_: Self, _: Self) -> bool {
                false
            }
            #[inline]
            fn bad(value: Self, lo: Self, hi: Self) -> bool {
                !((value >= lo) & (value <= hi))
            }
            #[inline]
            fn summarize_range(values: &[Self], lo: Self, hi: Self) -> RangeCounts {
                let mut counts = RangeCounts::default();
                for &value in values {
                    let finite = value.is_finite();
                    counts.non_finite += usize::from(!finite);
                    counts.lower += usize::from(finite & (value < lo));
                    counts.upper += usize::from(finite & (value > hi));
                }
                counts
            }
            #[inline]
            fn count(values: &[Self], lo: Self, hi: Self) -> usize {
                // Both comparisons must hold, which rejects NaN and infinities.
                values
                    .iter()
                    .fold(0, |n, &v| n + usize::from(!((v >= lo) & (v <= hi))))
            }
        }
    };
}
float_kernel!(f32);
float_kernel!(f64);

fn check_integer(
    value: u64,
    lower: Option<Bound>,
    upper: Option<Bound>,
    rules: FieldRules,
) -> Option<ErrorCode> {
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
    if rules
        .equal
        .is_some_and(|expected| expected != BoundValue::Integer(value))
    {
        return Some(ErrorCode::NotEqual);
    }
    if rules.not_equal == Some(BoundValue::Integer(value)) {
        return Some(ErrorCode::ForbiddenValue);
    }
    if let Some(BoundValue::Integer(divisor)) = rules.multiple_of
        && !value.is_multiple_of(divisor)
    {
        return Some(ErrorCode::NotMultipleOf);
    }
    None
}

#[allow(clippy::manual_is_multiple_of)]
fn check_signed(
    value: i64,
    lower: Option<Bound>,
    upper: Option<Bound>,
    rules: FieldRules,
) -> Option<ErrorCode> {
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
    if rules
        .equal
        .is_some_and(|expected| expected != BoundValue::Signed(value))
    {
        return Some(ErrorCode::NotEqual);
    }
    if rules.not_equal == Some(BoundValue::Signed(value)) {
        return Some(ErrorCode::ForbiddenValue);
    }
    if let Some(BoundValue::Signed(divisor)) = rules.multiple_of
        && value % divisor != 0
    {
        return Some(ErrorCode::NotMultipleOf);
    }
    None
}

fn check_float(
    value: f64,
    lower: Option<Bound>,
    upper: Option<Bound>,
    rules: FieldRules,
) -> Option<ErrorCode> {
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
    if rules
        .equal
        .is_some_and(|expected| bound_as_float(expected) != value)
    {
        return Some(ErrorCode::NotEqual);
    }
    if rules
        .not_equal
        .is_some_and(|forbidden| bound_as_float(forbidden) == value)
    {
        return Some(ErrorCode::ForbiddenValue);
    }
    if let Some(BoundValue::Float(divisor)) = rules.multiple_of
        && !float_is_multiple(value, divisor)
    {
        return Some(ErrorCode::NotMultipleOf);
    }
    None
}

fn check_bool(value: bool, rules: FieldRules) -> Option<ErrorCode> {
    if rules
        .equal
        .is_some_and(|expected| expected != BoundValue::Boolean(value))
    {
        return Some(ErrorCode::NotEqual);
    }
    if rules.not_equal == Some(BoundValue::Boolean(value)) {
        return Some(ErrorCode::ForbiddenValue);
    }
    None
}

fn bound_as_float(bound: BoundValue) -> f64 {
    match bound {
        BoundValue::Integer(v) => v as f64,
        BoundValue::Signed(v) => v as f64,
        BoundValue::Float(v) => v,
        BoundValue::Boolean(v) => {
            if v {
                1.0
            } else {
                0.0
            }
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum ScalarValue {
    Unsigned(u64),
    Signed(i64),
    Float(f64),
    Boolean(bool),
}

/// Apply the compiled scalar contract after source parsing or coercion.
fn check_scalar(field: &FieldSpec, value: ScalarValue) -> Option<ErrorCode> {
    match (field.primitive, value) {
        (PrimitiveType::UInt8, ScalarValue::Unsigned(value)) if value <= u8::MAX as u64 => {
            check_integer(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::UInt16, ScalarValue::Unsigned(value)) if value <= u16::MAX as u64 => {
            check_integer(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::UInt32, ScalarValue::Unsigned(value)) if value <= u32::MAX as u64 => {
            check_integer(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::UInt64, ScalarValue::Unsigned(value)) => {
            check_integer(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::Int8, ScalarValue::Signed(value)) if i8::try_from(value).is_ok() => {
            check_signed(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::Int16, ScalarValue::Signed(value)) if i16::try_from(value).is_ok() => {
            check_signed(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::Int32, ScalarValue::Signed(value)) if i32::try_from(value).is_ok() => {
            check_signed(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::Int64, ScalarValue::Signed(value)) => {
            check_signed(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::Float32, ScalarValue::Float(value)) => {
            if !value.is_finite() {
                Some(ErrorCode::NonFinite)
            } else if value.abs() > f32::MAX as f64 {
                Some(ErrorCode::OutOfRange)
            } else {
                let narrowed = value as f32;
                if narrowed as f64 != value
                    || (value == 0.0 && narrowed.is_sign_negative() != value.is_sign_negative())
                {
                    Some(ErrorCode::PrecisionLoss)
                } else {
                    check_float(value, field.lower, field.upper, field.rules)
                }
            }
        }
        (PrimitiveType::Float64, ScalarValue::Float(value)) => {
            check_float(value, field.lower, field.upper, field.rules)
        }
        (PrimitiveType::Bool, ScalarValue::Boolean(value)) => check_bool(value, field.rules),
        (
            PrimitiveType::UInt8 | PrimitiveType::UInt16 | PrimitiveType::UInt32,
            ScalarValue::Unsigned(_),
        )
        | (
            PrimitiveType::Int8 | PrimitiveType::Int16 | PrimitiveType::Int32,
            ScalarValue::Signed(_),
        ) => Some(ErrorCode::OutOfRange),
        _ => Some(ErrorCode::TypeMismatch),
    }
}

#[derive(Debug)]
pub struct ValidationReport {
    pub rows_examined: u64,
    pub error_count: u64,
    pub samples: Vec<ErrorSample>,
    pub summary: Option<FailureCounts>,
    backends: u8,
    pub effective_workers: usize,
    pub plan: WorkspacePlan,
}

impl ValidationReport {
    pub fn simd_backends(&self) -> &'static [&'static str] {
        const BACKENDS: [&[&str]; 8] = [
            &[],
            &["portable"],
            &["neon"],
            &["portable", "neon"],
            &["avx2"],
            &["portable", "avx2"],
            &["neon", "avx2"],
            &["portable", "neon", "avx2"],
        ];
        BACKENDS[self.backends as usize]
    }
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
    /// Copies UTF-8 into an inline buffer whose capacity fits in a `u16`.
    ///
    /// ```compile_fail
    /// use licanius_core::BoundedText;
    /// let _ = BoundedText::<65_536>::new("too much capacity");
    /// ```
    pub fn new(value: &str) -> Self {
        const { assert!(N <= u16::MAX as usize, "bounded text capacity exceeds u16") };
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
        let required_bytes = size_of::<SchemaReport>()
            .checked_add(sample_bytes)
            .ok_or_else(|| "workspace size overflow".to_string())?;
        Ok(Self {
            required_bytes,
            report_bytes: size_of::<SchemaReport>(),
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

#[derive(Debug, Clone, Copy)]
pub struct SchemaBudget {
    pub other_bytes: usize,
    pub limit: usize,
}

#[derive(Debug)]
pub enum SchemaComparisonError {
    Core(String),
    MemoryBudget {
        required_bytes: usize,
        budget_bytes: usize,
    },
}

impl From<String> for SchemaComparisonError {
    fn from(error: String) -> Self {
        Self::Core(error)
    }
}

impl SchemaBudget {
    fn required(
        self,
        report_bytes: usize,
        scratch_bytes: usize,
    ) -> Result<usize, SchemaComparisonError> {
        let required_bytes = report_bytes
            .checked_add(scratch_bytes)
            .and_then(|bytes| bytes.checked_add(self.other_bytes))
            .ok_or_else(|| "workspace size overflow".to_string())?;
        if required_bytes > self.limit {
            return Err(self.reservation_error(required_bytes));
        }
        Ok(required_bytes)
    }

    fn reservation_error(self, required_bytes: usize) -> SchemaComparisonError {
        SchemaComparisonError::MemoryBudget {
            required_bytes,
            budget_bytes: self.limit,
        }
    }
}

struct SchemaDiagnostics {
    count: u64,
    cap: usize,
    issues: Vec<SchemaIssue>,
}

impl SchemaDiagnostics {
    fn add(&mut self, issue: impl FnOnce() -> SchemaIssue) -> Result<(), String> {
        self.count = self
            .count
            .checked_add(1)
            .ok_or_else(|| "schema issue count overflow".to_string())?;
        if self.issues.len() < self.cap {
            self.issues.push(issue());
        }
        Ok(())
    }

    fn check_type(
        &mut self,
        declaration_index: usize,
        field: &FieldSpec,
        source_index: usize,
        actual: &arrow_schema::Field,
    ) -> Result<(), String> {
        if !matches_physical_type(field, actual) {
            self.add(|| SchemaIssue {
                code: SchemaIssueCode::PhysicalType,
                name: BoundedText::new(&field.name),
                declaration_index: Some(declaration_index as u32),
                source_index: Some(source_index as u32),
                expected_type: Some(BoundedText::new(primitive_name(field.primitive))),
                actual_type: Some(BoundedText::new(data_type_name(actual.data_type()))),
            })?;
        }
        Ok(())
    }
}

fn matches_physical_type(expected: &FieldSpec, actual: &arrow_schema::Field) -> bool {
    actual.data_type() == &expected.primitive.arrow_type()
        && !actual.metadata().contains_key("ARROW:extension:name")
}

pub fn compare_schema(
    expected: &CompiledSchema,
    actual: &Schema,
    max_errors: usize,
    mut issues: Vec<SchemaIssue>,
    budget: SchemaBudget,
) -> Result<SchemaReport, SchemaComparisonError> {
    let source = actual.fields();
    if issues.capacity() < max_errors {
        return Err("schema issue reservation is smaller than the requested cap"
            .to_string()
            .into());
    }
    if source.len() > u32::MAX as usize {
        return Err("source field count exceeds the supported u32 index domain"
            .to_string()
            .into());
    }
    let plan = SchemaPlan::for_cap(issues.capacity())?;
    let report_bytes = plan.required_bytes;
    budget.required(report_bytes, 0)?;
    issues.clear();
    let mut diagnostics = SchemaDiagnostics {
        count: 0,
        cap: max_errors,
        issues,
    };

    // Identical ordered names imply uniqueness and matching ranks. Type-only
    // mismatches use the same linear, allocation-free path for name matching.
    let scratch_bytes = if source.len() == expected.fields.len()
        && source
            .iter()
            .zip(&expected.fields)
            .all(|(actual, field)| actual.name() == &field.name)
    {
        for (index, (actual, field)) in source.iter().zip(&expected.fields).enumerate() {
            diagnostics.check_type(index, field, index, actual)?;
        }
        0
    } else {
        compare_schema_names(expected, source, &mut diagnostics, report_bytes, budget)?
    };

    Ok(SchemaReport {
        issue_count: diagnostics.count,
        issues: diagnostics.issues,
        managed_bytes: report_bytes
            .checked_add(scratch_bytes)
            .ok_or_else(|| "workspace size overflow".to_string())?,
        report_bytes: plan.report_bytes,
        sample_bytes: plan.sample_bytes,
    })
}

#[derive(Clone, Copy)]
enum SourceMatch {
    Extra,
    FirstOfDuplicates,
    Duplicate,
    Declared(usize),
}

struct SourcePosition {
    index: usize,
    matches: SourceMatch,
}

#[derive(Clone, Copy)]
enum DeclarationMatch {
    Missing,
    Repeated,
    Unique {
        source_index: usize,
        source_rank: usize,
    },
}

fn name_workspace_bytes(source: usize, declared: usize) -> Result<usize, String> {
    source
        .checked_mul(size_of::<SourcePosition>())
        .and_then(|source_bytes| {
            let declaration_bytes = declared.checked_mul(size_of::<DeclarationMatch>())?;
            source_bytes.checked_add(declaration_bytes)
        })
        .ok_or_else(|| "workspace size overflow".to_string())
}

fn compare_schema_names(
    expected: &CompiledSchema,
    source: &[arrow_schema::FieldRef],
    diagnostics: &mut SchemaDiagnostics,
    report_bytes: usize,
    budget: SchemaBudget,
) -> Result<usize, SchemaComparisonError> {
    let field_count = expected.fields.len();
    let required = budget.required(
        report_bytes,
        name_workspace_bytes(source.len(), field_count)?,
    )?;
    let mut positions = Vec::new();
    positions
        .try_reserve_exact(source.len())
        .map_err(|_| budget.reservation_error(required))?;
    let mut declarations = Vec::new();
    declarations
        .try_reserve_exact(field_count)
        .map_err(|_| budget.reservation_error(required))?;
    let scratch_bytes = name_workspace_bytes(positions.capacity(), declarations.capacity())?;
    budget.required(report_bytes, scratch_bytes)?;

    positions.extend((0..source.len()).map(|index| SourcePosition {
        index,
        matches: SourceMatch::Extra,
    }));
    declarations.resize(field_count, DeclarationMatch::Missing);
    positions.sort_unstable_by_key(|pos| (source[pos.index].name(), pos.index));
    for same_name in positions.chunk_by_mut(|a, b| source[a.index].name() == source[b.index].name())
    {
        let (first, rest) = same_name.split_first_mut().expect("nonempty name group");
        let declared = expected.field_index(source[first.index].name());
        if rest.is_empty() {
            if let Some(index) = declared {
                first.matches = SourceMatch::Declared(index);
            }
        } else {
            first.matches = SourceMatch::FirstOfDuplicates;
            for pos in rest {
                pos.matches = SourceMatch::Duplicate;
            }
            if let Some(index) = declared {
                declarations[index] = DeclarationMatch::Repeated;
            }
        }
    }

    positions.sort_unstable_by_key(|pos| pos.index);
    let mut source_rank = 0;
    for pos in &positions {
        match pos.matches {
            SourceMatch::Duplicate => diagnostics.add(|| SchemaIssue {
                code: SchemaIssueCode::DuplicateField,
                name: BoundedText::new(source[pos.index].name()),
                declaration_index: None,
                source_index: Some(pos.index as u32),
                expected_type: None,
                actual_type: None,
            })?,
            SourceMatch::Declared(index) => {
                declarations[index] = DeclarationMatch::Unique {
                    source_index: pos.index,
                    source_rank,
                };
                source_rank += 1;
            }
            SourceMatch::Extra | SourceMatch::FirstOfDuplicates => {}
        }
    }

    for (declaration_index, matched) in declarations.iter().enumerate() {
        if matches!(matched, DeclarationMatch::Missing) {
            let field = &expected.fields[declaration_index];
            diagnostics.add(|| SchemaIssue {
                code: SchemaIssueCode::MissingField,
                name: BoundedText::new(&field.name),
                declaration_index: Some(declaration_index as u32),
                source_index: None,
                expected_type: Some(BoundedText::new(primitive_name(field.primitive))),
                actual_type: None,
            })?;
        }
    }
    for pos in &positions {
        if matches!(pos.matches, SourceMatch::Extra) {
            let field = &source[pos.index];
            diagnostics.add(|| SchemaIssue {
                code: SchemaIssueCode::ExtraField,
                name: BoundedText::new(field.name()),
                declaration_index: None,
                source_index: Some(pos.index as u32),
                expected_type: None,
                actual_type: Some(BoundedText::new(data_type_name(field.data_type()))),
            })?;
        }
    }

    let mut expected_rank = 0;
    for (declaration_index, matched) in declarations.iter().enumerate() {
        let DeclarationMatch::Unique {
            source_index,
            source_rank,
        } = *matched
        else {
            continue;
        };
        if source_rank != expected_rank {
            diagnostics.add(|| SchemaIssue {
                code: SchemaIssueCode::FieldOrder,
                name: BoundedText::new(&expected.fields[declaration_index].name),
                declaration_index: Some(declaration_index as u32),
                source_index: Some(source_index as u32),
                expected_type: None,
                actual_type: None,
            })?;
        }
        expected_rank += 1;
    }

    for (declaration_index, matched) in declarations.iter().enumerate() {
        if let DeclarationMatch::Unique { source_index, .. } = *matched {
            diagnostics.check_type(
                declaration_index,
                &expected.fields[declaration_index],
                source_index,
                &source[source_index],
            )?;
        }
    }
    Ok(scratch_bytes)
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
            rules: FieldRules::default(),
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
            size_of::<ArrowExecution>()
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
        let mut acc = Accumulator::try_new(3).unwrap();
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
    fn bounded_samples_keep_earliest_row_major_errors_after_column_scan() {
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
                PrimitiveType::UInt8,
                false,
                Some(Bound {
                    value: BoundValue::Integer(1),
                    inclusive: true,
                }),
                None,
            ),
        ])
        .unwrap();
        let arrow_schema = Arc::new(Schema::new(vec![
            Field::new("a", DataType::UInt8, false),
            Field::new("b", DataType::UInt8, false),
        ]));
        // Column-major scanning encounters (row 2, field 0) before
        // (row 0, field 1); the bounded prefix must still be row-major.
        let batch = RecordBatch::try_new(
            arrow_schema,
            vec![
                Arc::new(UInt8Array::from(vec![1, 1, 0])) as ArrayRef,
                Arc::new(UInt8Array::from(vec![0, 1, 1])) as ArrayRef,
            ],
        )
        .unwrap();
        let plan = WorkspacePlan::for_schema(&schema, 1).unwrap();
        let mut acc = Accumulator::try_new(1).unwrap();
        acc.add_batch(&schema, &batch).unwrap();
        let report = acc.finish(plan).unwrap();
        assert_eq!(report.error_count, 2);
        assert_eq!(
            report
                .samples
                .iter()
                .map(|e| (e.row, e.field_index, e.code))
                .collect::<Vec<_>>(),
            vec![(0, 1, ErrorCode::LowerBound)]
        );
    }

    #[test]
    fn exact_dyadic_float_multiple_handles_subnormals_and_signed_zero() {
        assert!(float_is_multiple(0.5, 0.25));
        assert!(!float_is_multiple(0.3, 0.1));
        assert!(float_is_multiple(-0.0, f64::from_bits(1)));
        assert!(float_is_multiple(f64::from_bits(1), f64::from_bits(1)));
        assert!(!float_is_multiple(f64::from_bits(1), f64::from_bits(2)));
    }

    #[test]
    fn float_multiple_rejects_zero_divisors_and_nonfinite_inputs() {
        for divisor in [0.0, -0.0, f64::INFINITY, f64::NEG_INFINITY, f64::NAN] {
            assert!(!float_is_multiple(4.0, divisor));
            assert!(!float_is_multiple(0.0, divisor));
        }
        for value in [f64::INFINITY, f64::NEG_INFINITY, f64::NAN] {
            assert!(!float_is_multiple(value, 2.0));
        }
    }

    #[test]
    fn bounded_text_handles_maximum_capacity_and_utf8_boundary() {
        let exact = "雪".repeat(21_845);
        assert_eq!(BoundedText::<65_535>::new(&exact).as_str(), exact);
        let truncated = BoundedText::<7>::new("雪雪雪");
        assert_eq!(truncated.as_str(), "雪…");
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
        let mut acc = Accumulator::try_new(0).unwrap();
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

        let mut rows = Accumulator::try_new(0).unwrap();
        rows.rows_examined = u64::MAX;
        assert_eq!(
            rows.add_batch(&schema, &batch).unwrap_err(),
            "row count overflow"
        );

        let mut errors = Accumulator::try_new(0).unwrap();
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
