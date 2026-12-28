//! Dictionary and run-end scans over the borrowed Arrow layout views.
use arrow_array::Array;
use arrow_buffer::{NullBuffer, bit_iterator::BitSliceIterator};
use std::ops::Range;

use crate::arrow_layout::{DictionaryView, INVALID_KEY, Runs, ScalarView, Values};
use crate::dictionary_cache::{DENSE_CACHE_SLOTS, DictionaryCache, DictionaryLookup, Outcome};
use crate::report::Accumulator;
use crate::simd::PORTABLE;
use crate::{ArrowStorage, CompiledField, CoreError, ErrorCode, PreparedRule};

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
        buffers: Option<&[arrow_buffer::Buffer]>,
    ) -> Result<(), CoreError> {
        let needs_utf8 = field.spec().primitive.is_text()
            && matches!(
                array.data_type(),
                arrow_schema::DataType::Binary | arrow_schema::DataType::LargeBinary
            );
        if field.spec().primitive.is_variable()
            && !field.spec().primitive.requires_view_buffers()
            && !needs_utf8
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
                view.extended_code(field, row, &mut scratch, buffers)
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
            && !DictionaryCache::fits_dense(view.values_len)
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
        let result = match cache.prepare(view.values_len) {
            DictionaryLookup::Dense(dense) => {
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
            DictionaryLookup::Keyed(mut lookup) => self.scan_dictionary(scan, |raw| {
                let key = checked_key(raw)?;
                Ok(lookup.keyed_outcome(key, || evaluate(key)))
            }),
            DictionaryLookup::Uncached => {
                self.scan_dictionary(scan, |raw| checked_key(raw).map(evaluate))
            }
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
        let result = if let Some(mut lookup) = cache.prepare_keyed() {
            self.scan_dictionary(scan, |raw| {
                let key = checked_key(raw)?;
                Ok(lookup.keyed_outcome(key, || evaluate(key)))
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
}
