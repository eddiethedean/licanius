//! Scan conversion columns in row order, keeping the same bounded report.
use std::ops::Range;

use arrow_array::{Array, BinaryArray, LargeBinaryArray, RecordBatch};

use crate::arrow_layout::ScalarView;
use crate::exact::ExactArrowView;
use crate::report::Accumulator;
use crate::text_conversion::{Converted, convert_text};
use crate::{CompiledSchema, CoreError, ErrorCode, PrimitiveType};

#[cfg(test)]
thread_local! {
    pub(crate) static UTF8_BYTES_CHECKED: std::cell::Cell<usize> = const { std::cell::Cell::new(0) };
}

pub(crate) fn validate_utf8(bytes: &[u8]) -> Result<&str, CoreError> {
    #[cfg(test)]
    UTF8_BYTES_CHECKED.with(|count| count.set(count.get() + bytes.len()));
    std::str::from_utf8(bytes)
        .map_err(|_| CoreError::BatchSchema("invalid UTF-8 in a present Arrow string"))
}

pub fn text_at(array: &dyn Array, row: usize) -> Result<&str, CoreError> {
    let data = if let Some(array) = array.as_any().downcast_ref::<BinaryArray>() {
        array.value(row)
    } else if let Some(array) = array.as_any().downcast_ref::<LargeBinaryArray>() {
        array.value(row)
    } else {
        return Err(CoreError::BatchSchema(
            "expected borrowed Arrow text offsets",
        ));
    };
    validate_utf8(data)
}

/// Run before output quota checks, including unmapped text.
pub fn check_text_buffers(
    schema: &CompiledSchema,
    batch: &RecordBatch,
    mapped: &[Option<PrimitiveType>],
) -> Result<(), CoreError> {
    for (index, array) in batch.columns().iter().enumerate() {
        if mapped[index].is_some() || schema.fields()[index].primitive.is_text() {
            for row in 0..array.len() {
                if !array.is_null(row) {
                    text_at(array.as_ref(), row)?;
                }
            }
        }
    }
    Ok(())
}

pub fn converted_value(
    schema: &CompiledSchema,
    field: usize,
    array: &dyn Array,
    row: usize,
) -> Result<Result<Option<Converted>, ErrorCode>, CoreError> {
    let compiled = schema.field(field).expect("validated field index");
    if array.is_null(row) {
        return Ok(if compiled.spec().nullable {
            Ok(None)
        } else {
            Err(ErrorCode::NullNotAllowed)
        });
    }
    let token = text_at(array, row)?;
    Ok(convert_text(token, compiled, schema.exact_rules(field), false).map(Some))
}

pub(super) fn scan(
    schema: &CompiledSchema,
    batch: &RecordBatch,
    mapped: &[Option<PrimitiveType>],
    rows: Range<usize>,
    acc: &mut Accumulator,
) -> Result<(), CoreError> {
    for row in rows {
        for (index, array) in batch.columns().iter().enumerate() {
            let field = schema.field(index).expect("validated field index");
            let finding = if mapped[index].is_some() {
                converted_value(schema, index, array.as_ref(), row)?
                    .err()
                    .map(Into::into)
            } else if let Some(exact) = schema.exact_rules(index) {
                ExactArrowView::new(array.as_ref(), exact, field.spec().nullable)?.check(row)
            } else {
                ScalarView::new(array.as_ref(), field.spec().primitive)?
                    .extended_code(field, row, &mut acc.pattern_scratch)?
                    .map(Into::into)
            };
            if let Some(finding) = finding {
                acc.add_group(index, finding.code, 1)?;
                acc.sample_finding(acc.rows_examined + row as u64, index, finding);
            }
        }
    }
    Ok(())
}
