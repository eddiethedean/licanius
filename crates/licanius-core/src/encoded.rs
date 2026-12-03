//! Borrowed encoded-column views, weighted counting and ordered report cursors.
use arrow_array::{
    Array, BooleanArray, Float32Array, Float64Array, Int8Array, Int16Array, Int32Array, Int64Array,
    RecordBatch, UInt8Array, UInt16Array, UInt32Array, UInt64Array,
    cast::AsArray,
    types::{Int16Type, Int32Type, Int64Type},
};
use arrow_buffer::NullBuffer;
use std::cmp::Reverse;
use std::collections::BinaryHeap;
use std::mem::size_of;
use std::ops::Range;
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};

use crate::numeric::check_scalar;
use crate::report::Accumulator;
use crate::simd::PORTABLE;
use crate::{
    ArrowStorage, CompiledSchema, CoreError, ErrorCode, ErrorSample, FieldSpec, PreparedRule,
    PrimitiveType, ScalarValue,
};

pub(crate) const CACHE_SLOTS: usize = if cfg!(feature = "dictionary-uncached") {
    0
} else {
    64
};

#[derive(Clone, Copy, Debug)]
pub(crate) struct CacheEntry {
    key: usize,
    code: Option<ErrorCode>,
}

impl CacheEntry {
    const EMPTY: Self = Self {
        key: usize::MAX,
        code: None,
    };
}

#[derive(Default, Debug)]
pub(crate) struct DictionaryCache(Vec<CacheEntry>);

impl DictionaryCache {
    pub(crate) fn try_new() -> Result<Self, CoreError> {
        let mut entries = Vec::new();
        entries
            .try_reserve_exact(CACHE_SLOTS)
            .map_err(|_| CoreError::Reservation("could not reserve dictionary outcomes"))?;
        entries.resize(CACHE_SLOTS, CacheEntry::EMPTY);
        Ok(Self(entries))
    }

    pub(crate) fn bytes(&self) -> usize {
        self.0.capacity() * size_of::<CacheEntry>()
    }

    fn reset(&mut self) {
        self.0.fill(CacheEntry::EMPTY);
    }

    fn outcome(
        &mut self,
        key: usize,
        len: usize,
        evaluate: impl FnOnce() -> Option<ErrorCode>,
    ) -> Option<ErrorCode> {
        let slots = self.0.len();
        if slots == 0 {
            return evaluate();
        }
        let slot = if len <= slots { key } else { key % slots };
        let entry = &mut self.0[slot];
        if entry.key != key {
            *entry = CacheEntry {
                key,
                code: evaluate(),
            };
        }
        entry.code
    }
}

// Each variant borrows a full typed view once per scan. No expanded values or masks.
macro_rules! scalar_views {
    ($($primitive:ident, $array:ty, $native:ty, $variant:ident, $converted:ty;)+) => {
        enum Values<'a> {
            $($primitive(&'a [$native]),)+
            Bool(&'a BooleanArray),
        }
        impl<'a> Values<'a> {
            fn new(array: &'a dyn Array, primitive: PrimitiveType) -> Result<Self, CoreError> {
                let err = || CoreError::PhysicalType(primitive);
                Ok(match primitive {
                    $(PrimitiveType::$primitive => Self::$primitive(
                        array.as_any().downcast_ref::<$array>().ok_or_else(err)?.values(),
                    ),)+
                    PrimitiveType::Bool => Self::Bool(array.as_any().downcast_ref().ok_or_else(err)?),
                })
            }

            fn scalar(&self, index: usize) -> ScalarValue {
                match self {
                    $(Self::$primitive(values) => ScalarValue::$variant(values[index] as $converted),)+
                    Self::Bool(values) => ScalarValue::Boolean(values.value(index)),
                }
            }
        }
    };
}

scalar_views! {
    UInt8, UInt8Array, u8, Unsigned, u64;
    UInt16, UInt16Array, u16, Unsigned, u64;
    UInt32, UInt32Array, u32, Unsigned, u64;
    UInt64, UInt64Array, u64, Unsigned, u64;
    Int8, Int8Array, i8, Signed, i64;
    Int16, Int16Array, i16, Signed, i64;
    Int32, Int32Array, i32, Signed, i64;
    Int64, Int64Array, i64, Signed, i64;
    Float32, Float32Array, f32, Float, f64;
    Float64, Float64Array, f64, Float, f64;
}

struct ScalarView<'a> {
    values: Values<'a>,
    nulls: Option<&'a NullBuffer>,
}

impl<'a> ScalarView<'a> {
    fn new(array: &'a dyn Array, primitive: PrimitiveType) -> Result<Self, CoreError> {
        Ok(Self {
            values: Values::new(array, primitive)?,
            nulls: array.nulls(),
        })
    }

    fn code(&self, field: &FieldSpec, index: usize) -> Option<ErrorCode> {
        if self.nulls.is_some_and(|nulls| nulls.is_null(index)) {
            return (!field.nullable).then_some(ErrorCode::NullNotAllowed);
        }
        check_scalar(field, self.values.scalar(index))
    }
}

struct DictionaryView<'a> {
    keys: ScalarView<'a>,
    values: ScalarView<'a>,
    values_len: usize,
}

impl<'a> DictionaryView<'a> {
    fn new(
        array: &'a dyn Array,
        key: PrimitiveType,
        primitive: PrimitiveType,
    ) -> Result<Self, CoreError> {
        let dictionary = array
            .as_any_dictionary_opt()
            .ok_or(CoreError::PhysicalType(primitive))?;
        Ok(Self {
            keys: ScalarView::new(dictionary.keys(), key)?,
            values: ScalarView::new(dictionary.values().as_ref(), primitive)?,
            values_len: dictionary.values().len(),
        })
    }

    fn key(&self, row: usize) -> Result<usize, CoreError> {
        let index = match self.keys.values.scalar(row) {
            ScalarValue::Unsigned(key) => usize::try_from(key).ok(),
            ScalarValue::Signed(key) => usize::try_from(key).ok(),
            _ => None,
        };
        index
            .filter(|&key| key < self.values_len)
            .ok_or(CoreError::BatchSchema(
                "Arrow dictionary key outside the dictionary",
            ))
    }
}

enum Ends<'a> {
    I16(&'a [i16]),
    I32(&'a [i32]),
    I64(&'a [i64]),
}

impl Ends<'_> {
    fn physical_index(&self, logical: usize) -> usize {
        match self {
            Self::I16(ends) => ends.partition_point(|&end| end as usize <= logical),
            Self::I32(ends) => ends.partition_point(|&end| end as usize <= logical),
            Self::I64(ends) => ends.partition_point(|&end| end as usize <= logical),
        }
    }

    fn end(&self, physical: usize) -> usize {
        match self {
            Self::I16(ends) => ends[physical] as usize,
            Self::I32(ends) => ends[physical] as usize,
            Self::I64(ends) => ends[physical] as usize,
        }
    }
}

struct Runs<'a> {
    offset: usize,
    ends: Ends<'a>,
    values: ScalarView<'a>,
}

impl<'a> Runs<'a> {
    fn new(
        array: &'a dyn Array,
        end_type: PrimitiveType,
        primitive: PrimitiveType,
    ) -> Result<Self, CoreError> {
        macro_rules! view {
            ($index:ty, $variant:ident) => {{
                let array = array
                    .as_run_opt::<$index>()
                    .ok_or(CoreError::PhysicalType(primitive))?;
                let ends = array.run_ends();
                (
                    ends.offset(),
                    Ends::$variant(ends.values()),
                    array.values().as_ref(),
                )
            }};
        }
        let (offset, ends, values) = match end_type {
            PrimitiveType::Int16 => view!(Int16Type, I16),
            PrimitiveType::Int32 => view!(Int32Type, I32),
            PrimitiveType::Int64 => view!(Int64Type, I64),
            _ => return Err(CoreError::PhysicalType(primitive)),
        };
        Ok(Self {
            offset,
            ends,
            values: ScalarView::new(values, primitive)?,
        })
    }

    fn physical_index(&self, row: usize) -> usize {
        self.ends.physical_index(self.offset + row)
    }

    fn end(&self, physical: usize, partition_end: usize) -> usize {
        self.ends
            .end(physical)
            .saturating_sub(self.offset)
            .min(partition_end)
    }
}

impl Accumulator {
    pub(crate) fn scan_encoded(
        &mut self,
        array: &dyn Array,
        field: &FieldSpec,
        index: usize,
        storage: ArrowStorage,
        rows: Range<usize>,
    ) -> Result<(), CoreError> {
        self.backends |= PORTABLE;
        match storage {
            ArrowStorage::RunEndEncoded(end_type) => {
                let runs = Runs::new(array, end_type, field.primitive)?;
                let mut physical = runs.physical_index(rows.start);
                let mut start = rows.start;
                while start < rows.end {
                    let end = runs.end(physical, rows.end);
                    if let Some(code) = runs.values.code(field, physical) {
                        self.add_group(index, code, (end - start) as u64)?;
                        for row in start..end {
                            let row = self.rows_examined + row as u64;
                            if !self.can_sample(row, index) {
                                break;
                            }
                            self.sample(row, index, code);
                        }
                    }
                    start = end;
                    physical += 1;
                }
            }
            ArrowStorage::Dictionary(key_type) => {
                let view = DictionaryView::new(array, key_type, field.primitive)?;
                self.dictionary_cache.reset();
                if let Some(nulls) = view.keys.nulls {
                    self.scan_keys::<true>(&view, Some(nulls), field, index, rows)?;
                } else {
                    self.scan_keys::<false>(&view, None, field, index, rows)?;
                }
            }
            ArrowStorage::Flat => unreachable!("encoded field required"),
        }
        Ok(())
    }

    fn scan_keys<const NULLABLE_KEYS: bool>(
        &mut self,
        view: &DictionaryView<'_>,
        nulls: Option<&NullBuffer>,
        field: &FieldSpec,
        index: usize,
        rows: Range<usize>,
    ) -> Result<(), CoreError> {
        // The range bounds this local total. Only commit it once per field.
        let mut failures = 0u64;
        for pos in rows {
            let code = if NULLABLE_KEYS && nulls.is_some_and(|bitmap| bitmap.is_null(pos)) {
                (!field.nullable).then_some(ErrorCode::NullNotAllowed)
            } else {
                let key = view.key(pos)?;
                self.dictionary_cache
                    .outcome(key, view.values_len, || view.values.code(field, key))
            };
            if let Some(code) = code {
                failures += 1;
                if let Some(summary) = &mut self.summary {
                    summary.add(Some(index), code, 1)?;
                }
                self.sample(self.rows_examined + pos as u64, index, code);
            }
        }
        self.add_errors(failures)
    }
}

pub(crate) fn estimated_work(
    array: &dyn Array,
    field: &FieldSpec,
    storage: ArrowStorage,
) -> Result<usize, CoreError> {
    Ok(match storage {
        ArrowStorage::RunEndEncoded(end) => {
            let runs = Runs::new(array, end, field.primitive)?;
            let touched = runs.physical_index(array.len() - 1) + 1 - runs.physical_index(0);
            touched.saturating_mul(16)
        }
        ArrowStorage::Dictionary(key) => {
            let key_width = key
                .arrow_type()
                .primitive_width()
                .expect("integer key width");
            let value_width = field.primitive.arrow_type().primitive_width().unwrap_or(1);
            array.len().saturating_mul(key_width + value_width)
        }
        ArrowStorage::Flat => unreachable!("encoded field required"),
    })
}

/// Head of one ordered failure stream. A run can yield several adjacent cells.
#[derive(Clone, Copy, Default)]
pub(crate) struct FailureCursor {
    row: usize,
    end: usize,
    run: Option<usize>,
    code: Option<ErrorCode>,
}

type Head = Reverse<(usize, usize)>;

#[derive(Default)]
struct FieldCursor {
    cursor: FailureCursor,
    failing_partitions: AtomicU64,
    first_failure_span: AtomicUsize,
}

#[derive(Clone, Copy)]
pub(crate) struct PartitionFailures<'a> {
    fields: &'a [FieldCursor],
    bit: u64,
}

impl PartitionFailures<'_> {
    pub(crate) fn mark(self, index: usize, first_possible: usize) {
        let field = &self.fields[index];
        field
            .first_failure_span
            .fetch_min(first_possible, Ordering::Relaxed);
        field
            .failing_partitions
            .fetch_or(self.bit, Ordering::Relaxed);
    }
}

#[derive(Default)]
pub(crate) struct PrefixFill {
    fields: Vec<FieldCursor>,
    heads: BinaryHeap<Head>,
}

impl PrefixFill {
    pub(crate) fn required_bytes(fields: usize) -> Option<usize> {
        fields.checked_mul(size_of::<FieldCursor>() + size_of::<Head>())
    }

    pub(crate) fn try_new(fields: usize) -> Result<Self, CoreError> {
        let mut scratch = Self::default();
        let error = |_| CoreError::Reservation("could not reserve report fill cursors");
        scratch.fields.try_reserve_exact(fields).map_err(error)?;
        scratch.heads.try_reserve_exact(fields).map_err(error)?;
        scratch.fields.resize_with(fields, FieldCursor::default);
        Ok(scratch)
    }

    pub(crate) fn bytes(&self) -> usize {
        self.fields.capacity() * size_of::<FieldCursor>()
            + self.heads.capacity() * size_of::<Head>()
    }

    pub(crate) fn clear_partitions(&mut self) {
        for field in &mut self.fields {
            *field.failing_partitions.get_mut() = 0;
            *field.first_failure_span.get_mut() = usize::MAX;
        }
    }

    pub(crate) fn partition_failures(&self, partition: usize) -> PartitionFailures<'_> {
        PartitionFailures {
            fields: &self.fields,
            bit: 1u64 << partition,
        }
    }

    pub(crate) fn append(
        &mut self,
        schema: &CompiledSchema,
        batch: &RecordBatch,
        partition: (Range<usize>, usize),
        output: &mut Vec<ErrorSample>,
        row_base: u64,
        quota: usize,
    ) -> Result<u8, CoreError> {
        if quota == 0 {
            return Ok(0);
        }
        if quota > output.capacity() - output.len() {
            return Err(CoreError::Execution(
                "detail fill exceeds the reserved prefix",
            ));
        }
        let (rows, partition) = partition;
        self.heads.clear();
        let mut backends = PORTABLE;
        // The count pass has joined before the fill borrows the masks.
        let bit = 1u64 << partition;
        for (index, field) in self.fields.iter_mut().enumerate() {
            if *field.failing_partitions.get_mut() & bit == 0 {
                continue;
            }
            let cursor = &mut field.cursor;
            *cursor = FailureCursor {
                row: rows.start.max(*field.first_failure_span.get_mut()),
                ..FailureCursor::default()
            };
            backends |= cursor.seek(schema, batch, index, rows.end)?;
            if cursor.code.is_some() {
                self.heads.push(Reverse((cursor.row, index)));
            }
        }
        for slot in 0..quota {
            let Reverse((row, index)) = self.heads.pop().ok_or(CoreError::Execution(
                "detail fill did not match partition count",
            ))?;
            let cursor = &mut self.fields[index].cursor;
            output.push(ErrorSample {
                row: row_base + row as u64,
                field_index: index as u32,
                code: cursor.code.expect("queued failing cell"),
                reserved: [0; 3],
            });
            if slot + 1 < quota {
                cursor.row += 1;
                backends |= cursor.seek(schema, batch, index, rows.end)?;
                if cursor.code.is_some() {
                    self.heads.push(Reverse((cursor.row, index)));
                }
            }
        }
        Ok(backends)
    }
}

impl FailureCursor {
    fn seek(
        &mut self,
        schema: &CompiledSchema,
        batch: &RecordBatch,
        index: usize,
        limit: usize,
    ) -> Result<u8, CoreError> {
        if self.run.is_some() && self.row < self.end {
            return Ok(0);
        }
        self.code = None;
        if self.row == limit {
            return Ok(0);
        }
        let array = batch.column(index).as_ref();
        let field = &schema.fields()[index];
        let row = self.row;
        match schema.arrow_storage(index) {
            ArrowStorage::Flat => {
                return self.seek_flat(array, field, index, schema.prepared_rules()[index], limit);
            }
            ArrowStorage::Dictionary(key) => {
                let view = DictionaryView::new(array, key, field.primitive)?;
                self.find_cell(row..limit, |pos| {
                    if view.keys.nulls.is_some_and(|nulls| nulls.is_null(pos)) {
                        return Ok((!field.nullable).then_some(ErrorCode::NullNotAllowed));
                    }
                    Ok(view.values.code(field, view.key(pos)?))
                })?;
            }
            ArrowStorage::RunEndEncoded(end) => {
                let runs = Runs::new(array, end, field.primitive)?;
                let mut physical = self.run.unwrap_or_else(|| runs.physical_index(row));
                while self.row < limit {
                    self.end = runs.end(physical, limit);
                    let code = runs.values.code(field, physical);
                    physical += 1;
                    if code.is_some() {
                        self.code = code;
                        self.run = Some(physical);
                        break;
                    }
                    self.row = self.end;
                }
            }
        }
        Ok(0)
    }

    fn seek_flat(
        &mut self,
        array: &dyn Array,
        field: &FieldSpec,
        index: usize,
        rule: PreparedRule,
        limit: usize,
    ) -> Result<u8, CoreError> {
        // Nearby failures are common in dense reports. Keep the direct path
        // for those and reuse a tile's bounds after finding its first failure.
        const LOOKAHEAD: usize = 8;
        const TILE: usize = 8 * 1024;
        let view = ScalarView::new(array, field.primitive)?;
        let code = |pos| Ok(view.code(field, pos));
        let start = self.row;
        let next = self.end.max(start.saturating_add(LOOKAHEAD)).min(limit);
        self.find_cell(start..next, code)?;
        if self.code.is_some() || next == limit {
            return Ok(0);
        }

        // A zero-cap accumulator reuses the typed count kernels without heap
        // storage or updates to the call's exact counts and summaries.
        let mut probe = Accumulator::try_new(0)?;
        for start in (next..limit).step_by(TILE) {
            let end = start.saturating_add(TILE).min(limit);
            probe.scan_flat(array, field, index, rule, start..end)?;
            if probe.error_count != 0 {
                self.end = end;
                self.find_cell(start..end, code)?;
                break;
            }
        }
        Ok(probe.backends)
    }

    fn find_cell(
        &mut self,
        rows: Range<usize>,
        mut code_at: impl FnMut(usize) -> Result<Option<ErrorCode>, CoreError>,
    ) -> Result<(), CoreError> {
        for row in rows {
            if let Some(code) = code_at(row)? {
                self.row = row;
                self.code = Some(code);
                break;
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cache_checks_keys_and_resets_outcomes_between_fields() {
        let mut cache = DictionaryCache::try_new().unwrap();
        let mut evaluations = 0;
        let mut check = |cache: &mut DictionaryCache, key, len| {
            cache.outcome(key, len, || {
                evaluations += 1;
                (key == 0).then_some(ErrorCode::LowerBound)
            })
        };
        let slots = CACHE_SLOTS.max(1);
        assert_eq!(check(&mut cache, 0, slots), Some(ErrorCode::LowerBound));
        assert_eq!(check(&mut cache, 0, slots), Some(ErrorCode::LowerBound));
        cache.reset();
        assert_eq!(check(&mut cache, 0, slots + 1), Some(ErrorCode::LowerBound));
        assert_eq!(check(&mut cache, slots, slots + 1), None);
        assert_eq!(check(&mut cache, 0, slots + 1), Some(ErrorCode::LowerBound));
        assert_eq!(evaluations, if CACHE_SLOTS == 0 { 5 } else { 4 });
    }
}
