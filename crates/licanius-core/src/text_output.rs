//! Owned physical output for a validated text column. Exact values use
//! fixed-size byte views until the binding attaches its export schema.
use crate::text_conversion::{Converted, RichValue};
use crate::{CompiledSchema, CoreError, PrimitiveType, ScalarValue};
use arrow_array::{ArrayRef, BooleanArray, FixedSizeBinaryArray};
use arrow_buffer::{BooleanBuffer, MutableBuffer, NullBuffer};
use std::sync::Arc;

pub fn width(schema: &CompiledSchema, index: usize) -> usize {
    use PrimitiveType::*;
    if let Some(exact) = schema.exact_rules(index) {
        return exact.layout().kind.stride();
    }
    match schema.fields()[index].primitive {
        Bool => 0,
        Int8 | UInt8 => 1,
        Int16 | UInt16 => 2,
        Int32 | UInt32 | Float32 => 4,
        Int64 | UInt64 | Float64 => 8,
        _ => unreachable!("validated text output type"),
    }
}

fn zeros(len: usize) -> Result<MutableBuffer, CoreError> {
    let mut buffer = MutableBuffer::new(0);
    buffer
        .try_resize(len, 0)
        .map_err(|_| CoreError::Reservation("could not allocate Arrow output buffer"))?;
    Ok(buffer)
}

pub fn convert_column(
    schema: &CompiledSchema,
    index: usize,
    input: &ArrayRef,
    buffers: Option<&[arrow_buffer::Buffer]>,
) -> Result<ArrayRef, CoreError> {
    let rows = input.len();
    let stride = width(schema, index);
    let bitmap = rows.div_ceil(8);
    let payload = if stride == 0 {
        bitmap
    } else {
        rows.checked_mul(stride)
            .ok_or(CoreError::WorkspaceOverflow)?
    };
    // The output charge checked the multiplication before staging.
    let mut values = zeros(payload)?;
    let mut validity = (input.null_count() != 0)
        .then(|| zeros(bitmap))
        .transpose()?;
    for row in 0..rows {
        let value = crate::converted_value(schema, index, input.as_ref(), row, buffers)
            .map_err(|_| CoreError::Execution("Arrow text changed during materialization"))?
            .map_err(|_| CoreError::Execution("validated token changed during materialization"))?;
        let Some(value) = value else {
            continue;
        };
        if let Some(bits) = &mut validity {
            set_bit(bits, row);
        }
        if stride == 0 {
            if let Converted::Scalar(ScalarValue::Boolean(true)) = value {
                set_bit(&mut values, row);
            }
        } else {
            write_value(&mut values[row * stride..(row + 1) * stride], value);
        }
    }
    let nulls = validity.map(|bits| NullBuffer::new(BooleanBuffer::new(bits.into(), 0, rows)));
    if stride == 0 {
        Ok(Arc::new(BooleanArray::new(
            BooleanBuffer::new(values.into(), 0, rows),
            nulls,
        )))
    } else {
        FixedSizeBinaryArray::try_new(stride as i32, values.into(), nulls)
            .map(|array| Arc::new(array) as ArrayRef)
            .map_err(|_| CoreError::Execution("could not assemble converted Arrow values"))
    }
}

fn set_bit(buffer: &mut MutableBuffer, row: usize) {
    buffer[row / 8] |= 1 << (row % 8);
}

fn write_value(out: &mut [u8], value: Converted) {
    // Numeric storage uses native byte order. Arrow decimals use the
    // same byte layout as the strict fixed-width exact import path.
    match value {
        Converted::Scalar(ScalarValue::Signed(value)) => write_integer(out, i128::from(value)),
        Converted::Scalar(ScalarValue::Unsigned(value)) => write_integer(out, i128::from(value)),
        Converted::Scalar(ScalarValue::Float(value)) if out.len() == 4 => {
            out.copy_from_slice(&(value as f32).to_ne_bytes());
        }
        Converted::Scalar(ScalarValue::Float(value)) => out.copy_from_slice(&value.to_ne_bytes()),
        Converted::Rich(RichValue::Date(days)) => out.copy_from_slice(&days.to_ne_bytes()),
        Converted::Rich(RichValue::Timestamp { ticks, .. }) => {
            out.copy_from_slice(&ticks.to_ne_bytes())
        }
        Converted::Rich(RichValue::Decimal { coefficient, .. }) if out.len() == 32 => {
            if cfg!(target_endian = "little") {
                out.copy_from_slice(&coefficient.to_le_bytes());
            } else {
                out.copy_from_slice(&coefficient.to_be_bytes());
            }
        }
        Converted::Rich(RichValue::Decimal { coefficient, .. }) => {
            write_integer(
                out,
                coefficient
                    .to_i128()
                    .expect("coefficient fits declared width"),
            );
        }
        Converted::Scalar(ScalarValue::Boolean(_)) => unreachable!("boolean output is bit packed"),
    }
}

fn write_integer(out: &mut [u8], value: i128) {
    let bytes = value.to_ne_bytes();
    if cfg!(target_endian = "little") {
        out.copy_from_slice(&bytes[..out.len()]);
    } else {
        out.copy_from_slice(&bytes[bytes.len() - out.len()..]);
    }
}

use crate::{
    ArrowStorage,
    exact::{ExactKind, IntervalKind},
    text_conversion::supports_rich,
};
pub fn column_blocker(schema: &CompiledSchema, index: usize, mapped: bool) -> Option<&'static str> {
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
    } else if mapped
        && (schema.fields()[index].primitive.arrow_only()
            || schema.fields()[index].primitive.is_variable())
    {
        return Some("arrow_text_target");
    }
    None
}
