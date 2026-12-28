//! Arrow worker policy: partition sizing, range assignment, and worker lifecycle.
use arrow_array::{Array, GenericBinaryArray, OffsetSizeTrait, RecordBatch};
use arrow_schema::DataType;
use rayon::prelude::*;
use std::mem::size_of;
use std::ops::Range;
use std::thread::{self, JoinHandle};

use crate::arrow_layout;
use crate::exact::TickScan;
use crate::{ArrowStorage, CompiledSchema, CoreError, PrimitiveType};

const MIN_PARTITION_BYTES: usize = 4 * 1024 * 1024;
const UTF8_ROW_WORK: usize = 8;

#[derive(Default)]
pub(super) struct Executor {
    pub(super) pool: Option<rayon::ThreadPool>,
    pub(super) threads: Vec<JoinHandle<()>>,
}

impl Drop for Executor {
    fn drop(&mut self) {
        // Pool drop first signals termination, including after a partial
        // pool build. Its worker threads hold no batch references when idle.
        self.stop();
    }
}

impl Executor {
    fn stop(&mut self) {
        drop(self.pool.take());
        for thread in self.threads.drain(..) {
            let _ = thread.join();
        }
    }

    pub(super) fn start(&mut self, workers: usize) -> Result<&rayon::ThreadPool, CoreError> {
        if self
            .pool
            .as_ref()
            .is_none_or(|pool| pool.current_num_threads() < workers)
        {
            self.stop();
            self.pool = Some(
                rayon::ThreadPoolBuilder::new()
                    .num_threads(workers)
                    .spawn_handler(|worker| {
                        let thread = thread::Builder::new().spawn(move || worker.run())?;
                        self.threads.push(thread);
                        Ok(())
                    })
                    .build()
                    .map_err(|_| CoreError::Execution("could not start native Arrow workers"))?,
            );
        }
        Ok(self.pool.as_ref().expect("worker pool started"))
    }

    pub(super) fn for_each_partition<T, F>(
        &mut self,
        active: usize,
        partitions: &mut [T],
        operation: F,
    ) -> Result<(), CoreError>
    where
        T: Send,
        F: Fn(usize, &mut T) -> Result<(), CoreError> + Sync + Send,
    {
        let pool = self.start(active)?;
        pool.install(|| {
            partitions
                .par_iter_mut()
                .enumerate()
                .try_for_each(|(index, partition)| operation(index, partition))
        })
    }
}

pub(super) fn active_partitions(
    schema: &CompiledSchema,
    batch: &RecordBatch,
    max_workers: usize,
    summarize: bool,
) -> Result<usize, CoreError> {
    let rows = batch.num_rows();
    if max_workers == 1 {
        return Ok(1);
    }
    Ok(
        (estimated_work(schema, batch, summarize)? / MIN_PARTITION_BYTES)
            .clamp(1, max_workers)
            .min(rows),
    )
}

pub(super) fn text_partitions(
    schema: &CompiledSchema,
    batch: &RecordBatch,
    mapping: &[Option<PrimitiveType>],
    max_workers: usize,
    summarize: bool,
) -> Result<usize, CoreError> {
    if max_workers == 1 {
        return Ok(1);
    }
    let mut work = estimated_work(schema, batch, summarize)?;
    for (index, source) in mapping.iter().enumerate() {
        let array = batch.column(index);
        let present = array.len() - array.null_count();
        let bytes = match source {
            Some(PrimitiveType::Utf8View) => present.saturating_mul(16 + UTF8_ROW_WORK),
            Some(PrimitiveType::Utf8) => {
                utf8_validation_work::<i32>(array.as_ref(), present, PrimitiveType::Utf8)?
            }
            Some(PrimitiveType::LargeUtf8) => {
                utf8_validation_work::<i64>(array.as_ref(), present, PrimitiveType::LargeUtf8)?
            }
            _ => 0,
        };
        work = work.saturating_add(bytes);
    }
    Ok((work / MIN_PARTITION_BYTES)
        .clamp(1, max_workers)
        .min(batch.num_rows()))
}

pub(super) fn partition(rows: usize, active: usize, index: usize) -> Range<usize> {
    let width = rows / active;
    let remainder = rows % active;
    // Division and the distributed remainder bound both offsets by rows.
    let start = index * width + index.min(remainder);
    let len = width + usize::from(index < remainder);
    start..start + len
}

pub(super) fn available_details(remaining: usize, count: u64) -> usize {
    remaining.min(usize::try_from(count).unwrap_or(usize::MAX))
}

// Estimate touched input, with a cost weight for combined scalar rules.
// Skip vacuous fields, all-null payloads and all-valid bitmaps.
pub(super) fn estimated_work(
    schema: &CompiledSchema,
    batch: &RecordBatch,
    summarize: bool,
) -> Result<usize, CoreError> {
    let rows = batch.num_rows();
    schema
        .fields()
        .iter()
        .zip(schema.prepared_rules())
        .zip(batch.columns())
        .enumerate()
        .try_fold(0usize, |total, (index, ((field, rule), array))| {
            let storage = schema.arrow_storage(index);
            if storage != ArrowStorage::Flat {
                return Ok(total.saturating_add(arrow_layout::estimated_work(
                    array.as_ref(),
                    field,
                    storage,
                )?));
            }
            let nulls = array.null_count();
            let value_work = if let Some(rule) = schema.exact_rules(index) {
                if matches!(
                    rule.simple_tick_scan(nulls, summarize),
                    Some(TickScan::Skip)
                ) {
                    0
                } else {
                    (rows - nulls).saturating_mul(rule.layout().kind.stride())
                }
            } else if field.primitive.requires_view_buffers() {
                (rows - nulls).saturating_mul(16 + UTF8_ROW_WORK)
            } else if let PrimitiveType::FixedSizeBinary(width) = field.primitive {
                (rows - nulls).saturating_mul(width as usize)
            } else if field.primitive == PrimitiveType::Float16 {
                (rows - nulls).saturating_mul(2)
            } else if field.primitive == PrimitiveType::Null {
                rows
            } else if field.primitive.is_variable() {
                let bytes_per_offset = match field.primitive {
                    PrimitiveType::LargeUtf8 | PrimitiveType::LargeBinary => 8,
                    _ => 4,
                };
                if schema.scalar_rules(index).is_some() {
                    (rows - nulls).saturating_mul(bytes_per_offset + UTF8_ROW_WORK)
                } else {
                    match (field.primitive, array.data_type()) {
                        (PrimitiveType::Utf8, DataType::Binary) => utf8_validation_work::<i32>(
                            array.as_ref(),
                            rows - nulls,
                            field.primitive,
                        )?,
                        (PrimitiveType::LargeUtf8, DataType::LargeBinary) => {
                            utf8_validation_work::<i64>(
                                array.as_ref(),
                                rows - nulls,
                                field.primitive,
                            )?
                        }
                        _ => 0,
                    }
                }
            } else if rule.validates_values() || schema.scalar_rules(index).is_some() {
                let bytes = match field.primitive {
                    PrimitiveType::Bool => (rows - nulls).div_ceil(8),
                    _ => (rows - nulls).saturating_mul(
                        field
                            .primitive
                            .arrow_type()
                            .primitive_width()
                            .expect("fixed-width type"),
                    ),
                };
                let rules = field.rules;
                let weight = 1
                    + usize::from(rules.equal.is_some() || rules.not_equal.is_some())
                    + 3 * usize::from(rules.multiple_of.is_some());
                bytes.saturating_mul(weight)
            } else {
                0
            };
            let validity_work =
                if nulls != 0 && nulls != rows && (!field.nullable || value_work != 0) {
                    rows.saturating_add(array.nulls().map_or(0, |n| n.offset() % 8))
                        .div_ceil(8)
                } else {
                    0
                };
            Ok(total
                .saturating_add(value_work)
                .saturating_add(validity_work))
        })
}

fn utf8_validation_work<O: OffsetSizeTrait>(
    array: &dyn Array,
    present: usize,
    primitive: PrimitiveType,
) -> Result<usize, CoreError> {
    if present == 0 {
        return Ok(0);
    }
    let binary = array
        .as_any()
        .downcast_ref::<GenericBinaryArray<O>>()
        .ok_or(CoreError::PhysicalType(primitive))?;
    let offsets = binary.value_offsets();
    // These are the endpoints of the sliced array. With mixed validity the
    // span is an upper bound, so estimating work needs no additional pass.
    let payload = offsets[binary.len()].as_usize() - offsets[0].as_usize();
    // Many short or empty values still incur per-value scan work.
    let value_work = payload.max(present.saturating_mul(UTF8_ROW_WORK));
    Ok(present
        .saturating_mul(size_of::<O>())
        .saturating_add(value_work))
}

#[cfg(test)]
mod tests {
    use super::partition;

    #[test]
    fn partitions_cover_each_row_once_and_stay_balanced() {
        for rows in [1, 2, 7, 101] {
            for active in 1..=rows {
                let mut next = 0;
                let mut min_width = usize::MAX;
                let mut max_width = 0;
                for index in 0..active {
                    let range = partition(rows, active, index);
                    assert_eq!(range.start, next);
                    assert!(range.end > range.start);
                    next = range.end;
                    min_width = min_width.min(range.len());
                    max_width = max_width.max(range.len());
                }
                assert_eq!(next, rows);
                assert!(max_width - min_width <= 1);
            }
        }
    }
}
