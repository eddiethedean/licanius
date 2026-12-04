//! Borrowed encoded-column views, weighted counting and ordered report cursors.
use arrow_array::{
    Array, BinaryArray, BooleanArray, Float32Array, Float64Array, Int8Array, Int16Array,
    Int32Array, Int64Array, LargeBinaryArray, LargeStringArray, RecordBatch, StringArray,
    UInt8Array, UInt16Array, UInt32Array, UInt64Array,
    cast::AsArray,
    types::{Int16Type, Int32Type, Int64Type},
};
use arrow_buffer::{NullBuffer, bit_iterator::BitSliceIterator};
use std::cmp::Reverse;
use std::collections::BinaryHeap;
use std::mem::size_of;
use std::ops::Range;
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};

use crate::numeric::check_scalar;
use crate::report::Accumulator;
use crate::simd::PORTABLE;
use crate::{
    ArrowStorage, CompiledField, CompiledSchema, CoreError, ErrorCode, ErrorSample, FieldSpec,
    PatternScratch, PreparedRule, PrimitiveType, ScalarValue,
};

const KEYED_CACHE_SLOTS: usize = 64;
const DENSE_CACHE_SLOTS: usize = 128;
const INVALID_KEY: CoreError =
    CoreError::BatchSchema("Arrow dictionary key outside the dictionary");

type Outcome = Option<Option<ErrorCode>>;

struct CacheStorage {
    keys: [usize; KEYED_CACHE_SLOTS],
    outcomes: [Outcome; DENSE_CACHE_SLOTS],
}

#[derive(Default)]
pub(crate) struct DictionaryCache(Vec<CacheStorage>);

impl std::fmt::Debug for DictionaryCache {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("DictionaryCache")
            .field("bytes", &self.bytes())
            .finish()
    }
}

impl DictionaryCache {
    pub(crate) const RESERVED_BYTES: usize = if cfg!(feature = "dictionary-uncached") {
        0
    } else {
        size_of::<CacheStorage>()
    };

    pub(crate) fn try_new() -> Result<Self, CoreError> {
        let mut storage = Vec::new();
        if Self::RESERVED_BYTES != 0 {
            storage
                .try_reserve_exact(1)
                .map_err(|_| CoreError::Reservation("could not reserve dictionary outcomes"))?;
            storage.push(CacheStorage {
                keys: [usize::MAX; KEYED_CACHE_SLOTS],
                outcomes: [None; DENSE_CACHE_SLOTS],
            });
        }
        Ok(Self(storage))
    }

    pub(crate) fn bytes(&self) -> usize {
        self.0.capacity() * size_of::<CacheStorage>()
    }
}

impl CacheStorage {
    #[inline]
    fn keyed_outcome(
        &mut self,
        key: usize,
        evaluate: impl FnOnce() -> Option<ErrorCode>,
    ) -> Option<ErrorCode> {
        let slot = key % KEYED_CACHE_SLOTS;
        if self.keys[slot] != key {
            self.keys[slot] = key;
            self.outcomes[slot] = Some(evaluate());
        }
        self.outcomes[slot].flatten()
    }
}

// Each variant borrows a full typed view once per scan. No expanded values or masks.
macro_rules! scalar_views {
    ($($primitive:ident, $array:ty, $native:ty, $variant:ident, $converted:ty;)+) => {
        enum Values<'a> {
            $($primitive(&'a [$native]),)+
            Bool(&'a BooleanArray),
            Utf8(&'a StringArray),
            LargeUtf8(&'a LargeStringArray),
            Binary(&'a BinaryArray),
            LargeBinary(&'a LargeBinaryArray),

        }
        impl<'a> Values<'a> {
            fn new(array: &'a dyn Array, primitive: PrimitiveType) -> Result<Self, CoreError> {
                let err = || CoreError::PhysicalType(primitive);
                Ok(match primitive {
                    $(PrimitiveType::$primitive => Self::$primitive(
                        array.as_any().downcast_ref::<$array>().ok_or_else(err)?.values(),
                    ),)+
                    PrimitiveType::Bool => Self::Bool(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::Utf8 if array.data_type() == &arrow_schema::DataType::Binary =>
                        Self::Binary(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::LargeUtf8 if array.data_type() == &arrow_schema::DataType::LargeBinary =>
                        Self::LargeBinary(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::Utf8 => Self::Utf8(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::LargeUtf8 => Self::LargeUtf8(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::Binary => Self::Binary(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::LargeBinary => Self::LargeBinary(array.as_any().downcast_ref().ok_or_else(err)?),

                })
            }

            fn scalar(&self, index: usize) -> ScalarValue {
                match self {
                    $(Self::$primitive(values) => ScalarValue::$variant(values[index] as $converted),)+
                    Self::Bool(values) => ScalarValue::Boolean(values.value(index)),
                    _ => unreachable!("fixed-width scalar view required"),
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

    fn extended_code(
        &self,
        field: CompiledField<'_>,
        index: usize,
        scratch: &mut PatternScratch,
    ) -> Result<Option<ErrorCode>, CoreError> {
        if self.nulls.is_some_and(|nulls| nulls.is_null(index)) {
            return Ok((!field.spec().nullable).then_some(ErrorCode::NullNotAllowed));
        }
        let rules = field.scalar_rules();
        let check_bytes = |bytes: &[u8], scratch: &mut PatternScratch| {
            if field.spec().primitive.is_text() {
                let text = std::str::from_utf8(bytes).map_err(|_| {
                    CoreError::BatchSchema("invalid UTF-8 in a present Arrow string")
                })?;
                Ok(rules.and_then(|rules| rules.check_text(text, scratch)))
            } else {
                Ok(rules.and_then(|rules| rules.check_binary(bytes)))
            }
        };
        match &self.values {
            Values::Utf8(values) => {
                Ok(rules.and_then(|rules| rules.check_text(values.value(index), scratch)))
            }
            Values::LargeUtf8(values) => {
                Ok(rules.and_then(|rules| rules.check_text(values.value(index), scratch)))
            }
            Values::Binary(values) => check_bytes(values.value(index), scratch),
            Values::LargeBinary(values) => check_bytes(values.value(index), scratch),
            _ => Ok(field.check_scalar(self.values.scalar(index))),
        }
    }

    fn encoded_code(&self, field: CompiledField<'_>, index: usize) -> Option<ErrorCode> {
        if self.nulls.is_some_and(|nulls| nulls.is_null(index)) {
            return (!field.spec().nullable).then_some(ErrorCode::NullNotAllowed);
        }
        field.check_scalar(self.values.scalar(index))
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
            .ok_or(INVALID_KEY)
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

// A short probe can establish that every dictionary entry passes. Its
// remaining live keys then need only a bounds check, including at cap zero.
#[inline]
fn scan_clean_dictionary<K: Copy>(
    keys: &[K],
    outcomes: &mut [Outcome],
    evaluate: impl Fn(usize) -> Option<ErrorCode>,
) -> Result<bool, CoreError>
where
    usize: TryFrom<K>,
{
    let len = outcomes.len();
    let mut remaining = len;
    for (row, &raw) in keys.iter().take(2 * DENSE_CACHE_SLOTS).enumerate() {
        let key = usize::try_from(raw)
            .ok()
            .filter(|&key| key < len)
            .ok_or(INVALID_KEY)?;
        let entry = &mut outcomes[key];
        if entry.is_none() {
            let code = evaluate(key);
            *entry = Some(code);
            if code.is_some() {
                return Ok(false);
            }
            remaining -= 1;
            if remaining == 0 {
                for tile in keys[row + 1..].chunks(4096) {
                    let valid = tile.iter().copied().fold(true, |valid, key| {
                        valid & usize::try_from(key).is_ok_and(|key| key < len)
                    });
                    if !valid {
                        return Err(INVALID_KEY);
                    }
                }
                return Ok(true);
            }
        }
    }
    Ok(false)
}

struct DictionaryScan<'a, K> {
    keys: &'a [K],
    nulls: Option<&'a NullBuffer>,
    null_code: Option<ErrorCode>,
    index: usize,
    rows: Range<usize>,
}

impl Accumulator {
    pub(crate) fn scan_extended_flat(
        &mut self,
        array: &dyn Array,
        field: CompiledField<'_>,
        index: usize,
        rows: Range<usize>,
    ) -> Result<(), CoreError> {
        let needs_utf8 = field.spec().primitive.is_text()
            && matches!(
                array.data_type(),
                arrow_schema::DataType::Binary | arrow_schema::DataType::LargeBinary
            );
        if !needs_utf8
            && field.scalar_rules().is_none()
            && (field.spec().nullable || array.null_count() == 0)
        {
            return Ok(());
        }
        let view = ScalarView::new(array, field.spec().primitive)?;
        self.backends |= PORTABLE;
        let mut scratch = std::mem::take(&mut self.pattern_scratch);
        let result = self.scan_key_outcomes(
            index,
            rows.map(|row| {
                view.extended_code(field, row, &mut scratch)
                    .map(|code| (row, code))
            }),
        );
        self.pattern_scratch = scratch;
        result
    }

    pub(crate) fn scan_encoded(
        &mut self,
        array: &dyn Array,
        field: CompiledField<'_>,
        index: usize,
        rule: PreparedRule,
        storage: ArrowStorage,
        rows: Range<usize>,
    ) -> Result<(), CoreError> {
        self.backends |= PORTABLE;
        match storage {
            ArrowStorage::RunEndEncoded(end_type) => {
                let runs = Runs::new(array, end_type, field.spec().primitive)?;
                let mut physical = runs.physical_index(rows.start);
                let mut start = rows.start;
                while start < rows.end {
                    let end = runs.end(physical, rows.end);
                    if let Some(code) = runs.values.encoded_code(field, physical) {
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
                let view = DictionaryView::new(array, key_type, field.spec().primitive)?;
                macro_rules! scan {
                    ($keys:expr) => {{
                        self.scan_keys($keys, &view, field, index, rule, rows)?;
                    }};
                }
                match view.keys.values {
                    Values::Int8(keys) => scan!(keys),
                    Values::Int16(keys) => scan!(keys),
                    Values::Int32(keys) => scan!(keys),
                    Values::Int64(keys) => scan!(keys),
                    Values::UInt8(keys) => scan!(keys),
                    Values::UInt16(keys) => scan!(keys),
                    Values::UInt32(keys) => scan!(keys),
                    Values::UInt64(keys) => scan!(keys),
                    _ => return Err(INVALID_KEY),
                }
            }
            ArrowStorage::Flat => unreachable!("encoded field required"),
        }
        Ok(())
    }

    fn scan_keys<K: Copy>(
        &mut self,
        keys: &[K],
        view: &DictionaryView<'_>,
        field: CompiledField<'_>,
        index: usize,
        rule: PreparedRule,
        rows: Range<usize>,
    ) -> Result<(), CoreError>
    where
        usize: TryFrom<K>,
    {
        let scan = DictionaryScan {
            keys,
            nulls: view.keys.nulls.filter(|bits| bits.null_count() != 0),
            null_code: (!field.spec().nullable).then_some(ErrorCode::NullNotAllowed),
            index,
            rows,
        };
        if field.scalar_rules().is_none()
            && view.values_len > DENSE_CACHE_SLOTS
            && view.values.nulls.is_none_or(|bits| bits.null_count() == 0)
            && let (Values::Float64(values), PreparedRule::Float64(Some(bounds))) =
                (&view.values.values, rule)
        {
            return self.scan_prepared_float_keys(scan, values, bounds);
        }

        let mut cache = std::mem::take(&mut self.dictionary_cache);
        let evaluate = |key| view.values.encoded_code(field, key);
        let checked_key = |raw: K| {
            usize::try_from(raw)
                .ok()
                .filter(|&key| key < view.values_len)
                .ok_or(INVALID_KEY)
        };
        let result = match cache.0.first_mut() {
            Some(storage) if view.values_len <= DENSE_CACHE_SLOTS => {
                let dense = &mut storage.outcomes[..view.values_len];
                dense.fill(None);
                let clean = if scan.nulls.is_none() && scan.rows.len() >= 4096 {
                    scan_clean_dictionary(&keys[scan.rows.clone()], dense, evaluate)
                } else {
                    Ok(false)
                };
                clean.and_then(|clean| {
                    if clean {
                        return Ok(());
                    }
                    self.scan_dictionary(scan, |raw| {
                        usize::try_from(raw)
                            .ok()
                            .and_then(|key| {
                                dense
                                    .get_mut(key)
                                    .map(|entry| *entry.get_or_insert_with(|| evaluate(key)))
                            })
                            .ok_or(INVALID_KEY)
                    })
                })
            }
            Some(storage) => {
                storage.keys.fill(usize::MAX);
                self.scan_dictionary(scan, |raw| {
                    let key = checked_key(raw)?;
                    Ok(storage.keyed_outcome(key, || evaluate(key)))
                })
            }
            None => self.scan_dictionary(scan, |raw| checked_key(raw).map(evaluate)),
        };
        self.dictionary_cache = cache;
        result
    }

    // Keep the large-dictionary evaluator separate from the compact-cache loops.
    #[inline(never)]
    fn scan_prepared_float_keys<K: Copy>(
        &mut self,
        scan: DictionaryScan<'_, K>,
        values: &[f64],
        (lo, hi): (f64, f64),
    ) -> Result<(), CoreError>
    where
        usize: TryFrom<K>,
    {
        let mut cache = std::mem::take(&mut self.dictionary_cache);
        let checked_key = |raw: K| {
            usize::try_from(raw)
                .ok()
                .filter(|&key| key < values.len())
                .ok_or(INVALID_KEY)
        };
        let evaluate = |key: usize| {
            let value = values[key];
            // Prepared endpoints are finite, so a matching value is finite too.
            if (value >= lo) & (value <= hi) {
                None
            } else if !value.is_finite() {
                Some(ErrorCode::NonFinite)
            } else if value < lo {
                Some(ErrorCode::LowerBound)
            } else {
                Some(ErrorCode::UpperBound)
            }
        };
        let result = if let Some(storage) = cache.0.first_mut() {
            storage.keys.fill(usize::MAX);
            self.scan_dictionary(scan, |raw| {
                let key = checked_key(raw)?;
                Ok(storage.keyed_outcome(key, || evaluate(key)))
            })
        } else {
            self.scan_dictionary(scan, |raw| checked_key(raw).map(evaluate))
        };
        self.dictionary_cache = cache;
        result
    }

    #[inline]
    fn scan_dictionary<K: Copy>(
        &mut self,
        scan: DictionaryScan<'_, K>,
        mut lookup: impl FnMut(K) -> Result<Option<ErrorCode>, CoreError>,
    ) -> Result<(), CoreError> {
        let DictionaryScan {
            keys,
            nulls,
            null_code,
            index,
            rows,
        } = scan;
        let start = rows.start;
        let keys = &keys[rows];
        let Some(nulls) = nulls else {
            return self.scan_key_outcomes(
                index,
                (start..)
                    .zip(keys.iter().copied())
                    .map(|(row, key)| lookup(key).map(|code| (row, code))),
            );
        };
        let null_count = nulls.null_count();
        if null_count.min(nulls.len() - null_count) > nulls.len() / 64 {
            return self.scan_key_outcomes(
                index,
                (start..).zip(keys.iter().copied()).map(|(row, key)| {
                    if nulls.is_null(row) {
                        Ok((row, null_code))
                    } else {
                        lookup(key).map(|code| (row, code))
                    }
                }),
            );
        }

        // Long live spans use the same tight loop as bitmap-free keys. Count
        // null gaps in bulk and only visit their rows for retained details.
        let live =
            BitSliceIterator::new(nulls.inner().values(), nulls.offset() + start, keys.len());
        let mut previous = 0;
        for (lo, hi) in live {
            self.scan_null_keys(index, null_code, start + previous..start + lo)?;
            self.scan_key_outcomes(
                index,
                (start + lo..)
                    .zip(keys[lo..hi].iter().copied())
                    .map(|(row, key)| lookup(key).map(|code| (row, code))),
            )?;
            previous = hi;
        }
        self.scan_null_keys(index, null_code, start + previous..start + keys.len())
    }

    fn scan_null_keys(
        &mut self,
        index: usize,
        code: Option<ErrorCode>,
        rows: Range<usize>,
    ) -> Result<(), CoreError> {
        if let Some(code) = code
            && !rows.is_empty()
        {
            self.add_group(index, code, rows.len() as u64)?;
            for row in rows {
                let row = self.rows_examined + row as u64;
                if !self.can_sample(row, index) {
                    break;
                }
                self.sample(row, index, code);
            }
        }
        Ok(())
    }

    #[inline]
    fn scan_key_outcomes(
        &mut self,
        index: usize,
        mut outcomes: impl Iterator<Item = Result<(usize, Option<ErrorCode>), CoreError>>,
    ) -> Result<(), CoreError> {
        let mut failures = 0;
        if self.sample_limit != 0 {
            for outcome in outcomes.by_ref() {
                let (row, code) = outcome?;
                if let Some(code) = code {
                    failures += 1;
                    if let Some(summary) = &mut self.summary {
                        summary.add(Some(index), code, 1)?;
                    }
                    let row = self.rows_examined + row as u64;
                    if !self.can_sample(row, index) {
                        // The ordered prefix cannot admit this or any later key.
                        break;
                    }
                    self.sample(row, index, code);
                }
            }
        }
        if let Some(summary) = &mut self.summary {
            for outcome in outcomes {
                if let Some(code) = outcome?.1 {
                    failures += 1;
                    summary.add(Some(index), code, 1)?;
                }
            }
        } else {
            for outcome in outcomes {
                failures += u64::from(outcome?.1.is_some());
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

pub(crate) struct ReportPartition {
    pub(crate) rows: Range<usize>,
    pub(crate) index: usize,
    pub(crate) failures: u64,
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
        partition: ReportPartition,
        accumulator: &mut Accumulator,
        quota: usize,
    ) -> Result<u8, CoreError> {
        let output = &mut accumulator.samples;
        let row_base = accumulator.rows_examined;
        if quota == 0 {
            return Ok(0);
        }
        if quota > output.capacity() - output.len() {
            return Err(CoreError::Execution(
                "detail fill exceeds the reserved prefix",
            ));
        }
        let ReportPartition {
            rows,
            index,
            failures,
        } = partition;
        // The count pass has joined before the fill borrows the masks.
        let bit = 1u64 << index;
        // This shortcut is for narrow flat schemas. Try a bounded row window
        // when at least half the partition's cells failed. If the failures
        // cluster outside that window, fall back to the skipping cursors.
        const DENSE_FIELDS: usize = 8;
        let fields = schema.fields().len();
        if fields <= DENSE_FIELDS
            && failures
                >= (rows.len() as u64)
                    .saturating_mul(fields as u64)
                    .div_ceil(2)
            && (0..fields).all(|index| {
                schema.arrow_storage(index) == ArrowStorage::Flat
                    && !schema.fields()[index].primitive.is_variable()
                    && schema.scalar_rules(index).is_none()
            })
        {
            let mut views: [Option<(usize, &FieldSpec, ScalarView<'_>)>; DENSE_FIELDS] =
                std::array::from_fn(|_| None);
            let mut used = 0;
            let mut start = rows.end;
            for (index, field) in self.fields.iter_mut().enumerate() {
                if *field.failing_partitions.get_mut() & bit != 0 {
                    let spec = &schema.fields()[index];
                    let view = ScalarView::new(batch.column(index).as_ref(), spec.primitive)?;
                    views[used] = Some((index, spec, view));
                    used += 1;
                    start = start.min(rows.start.max(*field.first_failure_span.get_mut()));
                }
            }

            if used != 0 {
                let original_len = output.len();
                let stop = original_len + quota;
                let window = quota.saturating_mul(2).div_ceil(used).max(64);
                let limit = rows.end.min(start.saturating_add(window));
                for row in start..limit {
                    for (index, field, view) in views[..used].iter().flatten() {
                        if let Some(code) = view.code(field, row) {
                            output.push(ErrorSample {
                                row: row_base + row as u64,
                                field_index: *index as u32,
                                code,
                                reserved: [0; 3],
                            });
                            if output.len() == stop {
                                return Ok(PORTABLE);
                            }
                        }
                    }
                }
                output.truncate(original_len);
            }
        }

        self.heads.clear();
        let mut backends = PORTABLE;
        for (index, field) in self.fields.iter_mut().enumerate() {
            if *field.failing_partitions.get_mut() & bit == 0 {
                continue;
            }
            let cursor = &mut field.cursor;
            *cursor = FailureCursor {
                row: rows.start.max(*field.first_failure_span.get_mut()),
                ..FailureCursor::default()
            };
            backends |= cursor.seek(
                schema,
                batch,
                index,
                rows.end,
                &mut accumulator.pattern_scratch,
            )?;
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
                backends |= cursor.seek(
                    schema,
                    batch,
                    index,
                    rows.end,
                    &mut accumulator.pattern_scratch,
                )?;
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
        scratch: &mut PatternScratch,
    ) -> Result<u8, CoreError> {
        if self.run.is_some() && self.row < self.end {
            return Ok(0);
        }
        self.code = None;
        if self.row == limit {
            return Ok(0);
        }
        let array = batch.column(index).as_ref();
        let compiled = schema.field(index).expect("known field index");
        let field = compiled.spec();
        let row = self.row;
        match schema.arrow_storage(index) {
            ArrowStorage::Flat
                if field.primitive.is_variable() || compiled.scalar_rules().is_some() =>
            {
                let view = ScalarView::new(array, field.primitive)?;
                self.find_cell(row..limit, |pos| view.extended_code(compiled, pos, scratch))?;
            }
            ArrowStorage::Flat => {
                return self.seek_flat(array, field, index, schema.prepared_rules()[index], limit);
            }
            ArrowStorage::Dictionary(key) => {
                let view = DictionaryView::new(array, key, field.primitive)?;
                self.find_cell(row..limit, |pos| {
                    if view.keys.nulls.is_some_and(|nulls| nulls.is_null(pos)) {
                        return Ok((!field.nullable).then_some(ErrorCode::NullNotAllowed));
                    }
                    Ok(view.values.encoded_code(compiled, view.key(pos)?))
                })?;
            }
            ArrowStorage::RunEndEncoded(end) => {
                let runs = Runs::new(array, end, field.primitive)?;
                let mut physical = self.run.unwrap_or_else(|| runs.physical_index(row));
                while self.row < limit {
                    self.end = runs.end(physical, limit);
                    let code = runs.values.encoded_code(compiled, physical);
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
    fn clean_dictionary_probe_checks_the_tail_and_leaves_unused_entries_unevaluated() {
        let mut outcomes = [None; 2];
        let result = scan_clean_dictionary(&[0i16, 1, 0, 0, -1], &mut outcomes, |_| None);
        assert!(matches!(result, Err(CoreError::BatchSchema(_))));

        let mut outcomes = [None; 2];
        let clean = scan_clean_dictionary(&[0i16; 300], &mut outcomes, |key| {
            assert_eq!(key, 0);
            None
        })
        .unwrap();
        assert!(!clean);
        assert_eq!(outcomes, [Some(None), None]);
    }

    #[test]
    fn keyed_cache_checks_collisions_and_resets_between_columns() {
        if DictionaryCache::RESERVED_BYTES == 0 {
            return;
        }
        let mut cache = DictionaryCache::try_new().unwrap();
        let storage = &mut cache.0[0];
        assert_eq!(
            storage.keyed_outcome(0, || Some(ErrorCode::LowerBound)),
            Some(ErrorCode::LowerBound)
        );
        assert_eq!(
            storage.keyed_outcome(0, || panic!("duplicate lookup")),
            Some(ErrorCode::LowerBound)
        );
        assert_eq!(storage.keyed_outcome(KEYED_CACHE_SLOTS, || None), None);
        assert_eq!(
            storage.keyed_outcome(0, || Some(ErrorCode::UpperBound)),
            Some(ErrorCode::UpperBound)
        );
        storage.keys.fill(usize::MAX);
        assert_eq!(storage.keyed_outcome(0, || None), None);
    }
}
