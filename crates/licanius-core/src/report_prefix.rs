//! Bounded, globally ordered diagnostic reconstruction after parallel Arrow scans.
use arrow_array::Array;
use std::cmp::Reverse;
use std::collections::BinaryHeap;
use std::mem::size_of;
use std::ops::Range;
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};

use crate::arrow_layout::{DictionaryView, Runs, ScalarView};
use crate::exact::{Component, ExactArrowView};
use crate::report::Accumulator;
use crate::simd::PORTABLE;
use crate::{
    ArrowStorage, CompiledSchema, CoreError, ErrorCode, ErrorSample, FieldSpec, PatternScratch,
    PreparedRule,
};

/// Head of one ordered failure stream. A run can yield several adjacent cells.
#[derive(Clone, Copy, Default)]
pub(crate) struct FailureCursor {
    row: usize,
    end: usize,
    run: Option<usize>,
    code: Option<ErrorCode>,
    component: Option<Component>,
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
        batch: crate::byte_views::ScanBatch<'_>,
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
                    && !schema.fields()[index].primitive.arrow_only()
                    && !schema.fields()[index].primitive.is_variable()
                    && schema.scalar_rules(index).is_none()
                    && schema.exact_rules(index).is_none()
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
                reserved: [
                    cursor.component.map_or(0, |component| component as u8),
                    0,
                    0,
                ],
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
        batch: crate::byte_views::ScanBatch<'_>,
        index: usize,
        limit: usize,
        scratch: &mut PatternScratch,
    ) -> Result<u8, CoreError> {
        if self.run.is_some() && self.row < self.end {
            return Ok(0);
        }
        self.code = None;
        self.component = None;
        if self.row == limit {
            return Ok(0);
        }
        let array = batch.column(index).as_ref();
        let compiled = schema.field(index).expect("known field index");
        let field = compiled.spec();
        let row = self.row;
        match schema.arrow_storage(index) {
            ArrowStorage::Flat if let Some(exact) = schema.exact_rules(index) => {
                let view = ExactArrowView::new(array, exact, field.nullable)?;
                for position in row..limit {
                    if let Some(finding) = view.check(position) {
                        self.row = position;
                        self.code = Some(finding.code);
                        self.component = finding.component;
                        break;
                    }
                }
            }
            ArrowStorage::Flat
                if field.primitive.arrow_only()
                    || field.primitive.is_variable()
                    || compiled.scalar_rules().is_some() =>
            {
                let view = ScalarView::new(array, field.primitive)?;
                self.find_cell(row..limit, |pos| {
                    view.extended_code(compiled, pos, scratch, batch.views.get(array))
                })?;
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
