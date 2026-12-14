//! Typed Arrow scans over borrowed values and validity bitmaps.
use arrow_array::{
    Array, BooleanArray, Float32Array, Float64Array, Int8Array, Int16Array, Int32Array, Int64Array,
    RecordBatch, UInt8Array, UInt16Array, UInt32Array, UInt64Array,
};
use arrow_buffer::{BooleanBuffer, NullBuffer, bit_iterator::BitSliceIterator};
use arrow_schema::extension::EXTENSION_TYPE_NAME_KEY;
use std::ops::Range;

use crate::CoreError;
use crate::exact::ExactArrowView;
use crate::numeric::{PreparedRule, check_float, check_integer, check_signed};
use crate::report::Accumulator;
use crate::report_prefix::PartitionFailures;
use crate::schema_match::{check_record_root, matches_physical_type};
use crate::simd::{self, PORTABLE, Reducer};
use crate::{ArrowStorage, CompiledSchema, ErrorCode, FieldSpec, PrimitiveType};

impl Accumulator {
    #[cfg(test)]
    pub(crate) fn add_batch(
        &mut self,
        schema: &CompiledSchema,
        batch: &RecordBatch,
    ) -> Result<(), CoreError> {
        let final_rows = self.preflight_batch(schema, batch, false)?;
        self.scan_batch(schema, batch, 0..batch.num_rows(), None)?;
        self.rows_examined = final_rows;
        Ok(())
    }

    pub(crate) fn preflight_batch(
        &self,
        schema: &CompiledSchema,
        batch: &RecordBatch,
        binary_text: bool,
    ) -> Result<u64, CoreError> {
        let actual = batch.schema_ref();
        check_record_root(actual.metadata().contains_key(EXTENSION_TYPE_NAME_KEY))?;
        let fields = actual.fields();
        if fields.len() != schema.fields().len() {
            return Err(CoreError::BatchSchema("record batch column count mismatch"));
        }
        for (index, (expected, actual)) in schema.fields().iter().zip(fields).enumerate() {
            if actual.name() != &expected.name {
                return Err(CoreError::BatchSchema(
                    "record batch field name or order mismatch",
                ));
            }
            let matches = schema.exact_rules(index).map_or_else(
                || {
                    matches_physical_type(
                        expected,
                        schema.arrow_storage(index),
                        actual,
                        binary_text,
                    )
                },
                |rule| binary_text && rule.matches_import(actual),
            );
            if !matches {
                return Err(CoreError::BatchSchema(
                    "record batch physical type mismatch",
                ));
            }
        }

        let batch_rows = u64::try_from(batch.num_rows())
            .map_err(|_| CoreError::CountOverflow("row count overflow"))?;
        self.rows_examined
            .checked_add(batch_rows)
            .ok_or(CoreError::CountOverflow("row count overflow"))
    }

    pub(crate) fn scan_batch(
        &mut self,
        schema: &CompiledSchema,
        batch: &RecordBatch,
        rows: Range<usize>,
        partition_failures: Option<PartitionFailures<'_>>,
    ) -> Result<(), CoreError> {
        if rows.is_empty() {
            return Ok(());
        }
        for (field_index, &rule) in schema.prepared_rules().iter().enumerate() {
            let compiled = schema.field(field_index).expect("known field index");
            let field = compiled.spec();
            let array = batch.column(field_index).as_ref();
            let storage = schema.arrow_storage(field_index);
            let previous = self.error_count;
            let first_possible = match storage {
                ArrowStorage::Flat if let Some(exact) = schema.exact_rules(field_index) => {
                    self.scan_exact(array, exact, field.nullable, field_index, rows.clone())?;
                    rows.start
                }
                ArrowStorage::Flat
                    if field.primitive.is_variable() || compiled.scalar_rules().is_some() =>
                {
                    self.scan_extended_flat(array, compiled, field_index, rows.clone())?;
                    rows.start
                }
                ArrowStorage::Flat if partition_failures.is_some() => {
                    self.scan_flat_for_prefix(array, field, field_index, rule, rows.clone())?
                }
                ArrowStorage::Flat => {
                    self.scan_flat(array, field, field_index, rule, rows.clone())?;
                    rows.start
                }
                _ => {
                    self.scan_encoded(array, compiled, field_index, rule, storage, rows.clone())?;
                    rows.start
                }
            };
            if let Some(failures) = partition_failures
                && self.error_count != previous
            {
                failures.mark(field_index, first_possible);
            }
        }
        Ok(())
    }

    #[inline(never)]
    fn scan_exact(
        &mut self,
        array: &dyn Array,
        exact: &crate::exact::ExactRules,
        nullable: bool,
        field_index: usize,
        rows: Range<usize>,
    ) -> Result<(), CoreError> {
        let view = ExactArrowView::new(array, exact, nullable)?;
        if self.summary.is_none()
            && let Some((values, lo, hi)) = view.simple_ticks()
        {
            if lo != i64::MIN || hi != i64::MAX {
                self.scan_values(
                    &values[rows.clone()],
                    rows.start,
                    field_index,
                    |block| {
                        let mut counts = 0usize;
                        for &bytes in block {
                            let ticks = i64::from_ne_bytes(bytes);
                            counts += usize::from(ticks < lo || ticks > hi);
                        }
                        counts
                    },
                    |bytes| {
                        let ticks = i64::from_ne_bytes(bytes);
                        if ticks < lo {
                            Some(ErrorCode::LowerBound)
                        } else if ticks > hi {
                            Some(ErrorCode::UpperBound)
                        } else {
                            None
                        }
                    },
                )?;
            }
        } else {
            for row in rows.clone() {
                if let Some(finding) = view.check(row) {
                    self.add_group(field_index, finding.code, 1)?;
                    self.sample_finding(self.rows_examined + row as u64, field_index, finding);
                }
            }
        }
        self.backends |= PORTABLE;
        Ok(())
    }

    fn scan_flat_for_prefix(
        &mut self,
        array: &dyn Array,
        field: &FieldSpec,
        index: usize,
        rule: PreparedRule,
        rows: Range<usize>,
    ) -> Result<usize, CoreError> {
        const SPAN: usize = 64 * 1024;
        if !rule.validates_values() && (field.nullable || array.null_count() == 0) {
            return Ok(rows.start);
        }

        // Count the first span with failures separately. Once found, the
        // remaining positions can use the uninterrupted count path.
        let previous = self.error_count;
        for start in (rows.start..rows.end).step_by(SPAN) {
            let end = start.saturating_add(SPAN).min(rows.end);
            self.scan_flat(array, field, index, rule, start..end)?;
            if self.error_count != previous {
                if end < rows.end {
                    self.scan_flat(array, field, index, rule, end..rows.end)?;
                }
                return Ok(start);
            }
        }
        Ok(rows.start)
    }

    pub(crate) fn scan_flat(
        &mut self,
        array: &dyn Array,
        field: &FieldSpec,
        field_index: usize,
        rule: PreparedRule,
        rows: Range<usize>,
    ) -> Result<(), CoreError> {
        macro_rules! scan_column {
            ($array_type:ty, $convert:expr, $checker:ident, $array:ident, $field:ident, $field_index:ident, $range:ident) => {{
                let values = $array
                    .as_any()
                    .downcast_ref::<$array_type>()
                    .ok_or(CoreError::PhysicalType($field.primitive))?;
                let code =
                    |value| $checker(($convert)(value), $field.lower, $field.upper, $field.rules);
                self.scan_primitive(values, $field, $field_index, rows, $range, code)?;
            }};
        }
        match rule {
            PreparedRule::UInt8(range) => scan_column!(
                UInt8Array,
                |v: u8| v as u64,
                check_integer,
                array,
                field,
                field_index,
                range
            ),
            PreparedRule::UInt16(range) => {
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
            PreparedRule::UInt32(range) => {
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
            PreparedRule::UInt64(range) => scan_column!(
                UInt64Array,
                |v: u64| v,
                check_integer,
                array,
                field,
                field_index,
                range
            ),
            PreparedRule::Int8(range) => scan_column!(
                Int8Array,
                |v: i8| v as i64,
                check_signed,
                array,
                field,
                field_index,
                range
            ),
            PreparedRule::Int16(range) => scan_column!(
                Int16Array,
                |v: i16| v as i64,
                check_signed,
                array,
                field,
                field_index,
                range
            ),
            PreparedRule::Int32(range) => scan_column!(
                Int32Array,
                |v: i32| v as i64,
                check_signed,
                array,
                field,
                field_index,
                range
            ),
            PreparedRule::Int64(range) => scan_column!(
                Int64Array,
                |v: i64| v,
                check_signed,
                array,
                field,
                field_index,
                range
            ),
            PreparedRule::Float32(range) => {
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
            PreparedRule::Float64(range) => scan_column!(
                Float64Array,
                |v: f64| v,
                check_float,
                array,
                field,
                field_index,
                range
            ),
            PreparedRule::Bool(false_code, true_code) => {
                let values = array
                    .as_any()
                    .downcast_ref::<BooleanArray>()
                    .ok_or(CoreError::PhysicalType(PrimitiveType::Bool))?;
                self.scan_boolean(values, field, field_index, rows, false_code, true_code)?;
            }
            PreparedRule::Variable => {
                unreachable!("variable-width scans use the borrowed scalar view")
            }
        }
        Ok(())
    }

    fn null_run(&mut self, start: usize, end: usize, field: usize) -> Result<(), CoreError> {
        self.add_group(field, ErrorCode::NullNotAllowed, (end - start) as u64)?;
        for index in start..end {
            let row = self.rows_examined + index as u64;
            if !self.can_sample(row, field) {
                break;
            }
            self.sample(row, field, ErrorCode::NullNotAllowed);
        }
        Ok(())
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
    ) -> Result<(), CoreError> {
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

    // Keep the masked summary loop out of the shared primitive scan.
    #[inline(never)]
    fn try_scan_range_summary_spans<T: RangeKernel>(
        &mut self,
        values: &[T],
        validity: BitmapView<'_>,
        nullable: bool,
        field: usize,
        (lo, hi): (T, T),
        code: impl Fn(T) -> Option<ErrorCode>,
    ) -> Result<bool, CoreError> {
        if !validity.has_bounded_runs() {
            return Ok(false);
        }
        let start_row = validity.offset;
        let mut previous = 0;
        for (start, end) in validity.valid_slices() {
            if !nullable && start != previous {
                self.null_run(start_row + previous, start_row + start, field)?;
            }
            self.scan_values(
                &values[start..end],
                start_row + start,
                field,
                |slice| T::summarize_range(slice, lo, hi),
                &code,
            )?;
            previous = end;
        }
        if !nullable && previous != values.len() {
            self.null_run(start_row + previous, start_row + values.len(), field)?;
        }
        Ok(true)
    }

    fn scan_primitive<A>(
        &mut self,
        array: &arrow_array::PrimitiveArray<A>,
        field: &FieldSpec,
        index: usize,
        rows: Range<usize>,
        range: Option<(A::Native, A::Native)>,
        code: impl Fn(A::Native) -> Option<ErrorCode> + Copy,
    ) -> Result<(), CoreError>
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
                self.null_run(start_row, start_row + len, index)?;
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
            if let (Some(validity), Some(bounds)) = (validity, range)
                && self.try_scan_range_summary_spans(
                    values,
                    validity,
                    field.nullable,
                    index,
                    bounds,
                    code,
                )?
            {
                return Ok(());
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
                        self.null_run(start_row + previous, start_row + start, index)?;
                    }
                    self.scan_values(&values[start..end], start_row + start, index, count, code)?;
                    previous = end;
                }
                if !field.nullable {
                    self.null_run(start_row + previous, start_row + len, index)?;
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
                    self.add_errors(bad as u64)?;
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
    ) -> Result<(), CoreError> {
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
        self.add_group(field, ErrorCode::NullNotAllowed, count)
    }

    fn scan_boolean(
        &mut self,
        array: &BooleanArray,
        field: &FieldSpec,
        index: usize,
        rows: Range<usize>,
        false_code: Option<ErrorCode>,
        true_code: Option<ErrorCode>,
    ) -> Result<(), CoreError> {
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
                self.null_run(rows.start, rows.end, index)?;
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
        let mut scan = |start: usize, end: usize| -> Result<(), CoreError> {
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
            self.add_errors(bad as u64)?;
            if bad == 0 {
                return Ok(());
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
            Ok(())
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
                self.add_errors(bad.count_ones() as u64)?;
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
            scan(0, len)?;
        }
        Ok(())
    }

    fn scan_summarized(
        &mut self,
        field: usize,
        start: usize,
        len: usize,
        code_at: impl Fn(usize) -> Option<ErrorCode>,
    ) -> Result<(), CoreError> {
        for pos in 0..len {
            if let Some(code) = code_at(pos) {
                self.add_group(field, code, 1)?;
                self.sample(self.rows_examined + (start + pos) as u64, field, code);
            }
        }
        Ok(())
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

    /// Avoid expensive short runs in the summary path even if the first bitmap
    /// words happen to be clustered. Allow one valid run per 32 rows, rounded
    /// up for a partial block. Track cross-word runs in constant space.
    fn has_bounded_runs(self) -> bool {
        let limit = self.len.div_ceil(32);
        let mut runs = 0;
        let mut previous_high_bit = 0;
        for word in self.chunks().iter_padded() {
            runs += (word & !((word << 1) | previous_high_bit)).count_ones() as usize;
            if runs > limit {
                return false;
            }
            previous_high_bit = word >> 63;
        }
        true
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

impl PreparedRule {
    pub(crate) fn validates_values(self) -> bool {
        macro_rules! values_needed {
            ($($kind:ident: $native:ty),+ $(,)?) => {
                match self {
                    $(Self::$kind(range) => !range.is_some_and(|(lo, hi)| <$native>::full_domain(lo, hi)),)+
                    Self::Bool(false_code, true_code) => false_code.is_some() || true_code.is_some(),
                    Self::Variable => false,
                }
            };
        }
        values_needed!(
            UInt8: u8, UInt16: u16, UInt32: u32, UInt64: u64,
            Int8: i8, Int16: i16, Int32: i32, Int64: i64, Float32: f32, Float64: f64,
        )
    }
}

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
    fn accumulate(self, scan: &mut Accumulator, field: usize) -> Result<usize, CoreError>;
}

impl TileCounts for usize {
    #[inline]
    fn accumulate(self, scan: &mut Accumulator, _field: usize) -> Result<usize, CoreError> {
        scan.add_errors(self as u64)?;
        Ok(self)
    }
}

#[derive(Default)]
pub(crate) struct RangeCounts {
    lower: usize,
    upper: usize,
    non_finite: usize,
}

impl TileCounts for RangeCounts {
    fn accumulate(self, scan: &mut Accumulator, field: usize) -> Result<usize, CoreError> {
        let summary = scan.summary.as_mut().expect("enabled summary");
        summary.add(Some(field), ErrorCode::LowerBound, self.lower as u64)?;
        summary.add(Some(field), ErrorCode::UpperBound, self.upper as u64)?;
        summary.add(Some(field), ErrorCode::NonFinite, self.non_finite as u64)?;
        // The three predicates are disjoint within the tile.
        (self.lower + self.upper + self.non_finite).accumulate(scan, field)
    }
}

pub(crate) trait RangeKernel: Copy {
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
