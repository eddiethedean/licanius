//! Scan conversion columns in row order, keeping the same bounded report.
use std::ops::Range;

use arrow_array::{Array, BinaryArray, LargeBinaryArray};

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

pub fn text_at<'a>(
    array: &'a dyn Array,
    row: usize,
    buffers: Option<&'a [arrow_buffer::Buffer]>,
) -> Result<&'a str, CoreError> {
    let data = if let Some(array) = array.as_any().downcast_ref::<BinaryArray>() {
        array.value(row)
    } else if let Some(array) = array.as_any().downcast_ref::<LargeBinaryArray>() {
        array.value(row)
    } else if let Some(array) = array
        .as_any()
        .downcast_ref::<arrow_array::StringViewArray>()
    {
        return Ok(array.value(row));
    } else if let Some(slots) = array
        .as_any()
        .downcast_ref::<arrow_array::FixedSizeBinaryArray>()
    {
        crate::byte_views::value(slots, row, buffers)?
    } else {
        return Err(CoreError::BatchSchema(
            "expected borrowed Arrow text offsets",
        ));
    };
    validate_utf8(data)
}

pub fn converted_value(
    schema: &CompiledSchema,
    field: usize,
    array: &dyn Array,
    row: usize,
    buffers: Option<&[arrow_buffer::Buffer]>,
) -> Result<Result<Option<Converted>, ErrorCode>, CoreError> {
    let compiled = schema.field(field).expect("validated field index");
    if array.is_null(row) {
        return Ok(if compiled.spec().nullable {
            Ok(None)
        } else {
            Err(ErrorCode::NullNotAllowed)
        });
    }
    let token = text_at(array, row, buffers)?;
    Ok(convert_text(token, compiled, schema.exact_rules(field), false).map(Some))
}

pub(super) fn scan(
    schema: &CompiledSchema,
    batch: crate::byte_views::ScanBatch<'_>,
    mapped: &[Option<PrimitiveType>],
    rows: Range<usize>,
    acc: &mut Accumulator,
) -> Result<(), CoreError> {
    for row in rows {
        for (index, array) in batch.columns().iter().enumerate() {
            let field = schema.field(index).expect("validated field index");
            let finding = if mapped[index].is_some() {
                converted_value(
                    schema,
                    index,
                    array.as_ref(),
                    row,
                    batch.views.get(array.as_ref()),
                )?
                .err()
                .map(Into::into)
            } else if let Some(exact) = schema.exact_rules(index) {
                ExactArrowView::new(array.as_ref(), exact, field.spec().nullable)?.check(row)
            } else {
                ScalarView::new(array.as_ref(), field.spec().primitive)?
                    .extended_code(
                        field,
                        row,
                        &mut acc.pattern_scratch,
                        batch.views.get(array.as_ref()),
                    )?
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
