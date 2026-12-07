//! Ordered report reduction after serial or partitioned Arrow scans.
use arrow_array::RecordBatch;

use super::policy::{available_details, partition};
use crate::report::Accumulator;
use crate::report_prefix::{PrefixFill, ReportPartition};
use crate::{CompiledSchema, CoreError};

pub(super) struct ReportReduction<'a> {
    schema: &'a CompiledSchema,
    batch: &'a RecordBatch,
    rows: usize,
    quota_fill: bool,
    tracking: bool,
    remaining: usize,
}

impl<'a> ReportReduction<'a> {
    pub(super) fn new(
        schema: &'a CompiledSchema,
        batch: &'a RecordBatch,
        rows: usize,
        quota_fill: bool,
        tracking: bool,
        remaining: usize,
    ) -> Self {
        Self {
            schema,
            batch,
            rows,
            quota_fill,
            tracking,
            remaining,
        }
    }

    pub(super) fn scan_serial(
        &self,
        fill: &mut PrefixFill,
        total: &mut Accumulator,
    ) -> Result<(), CoreError> {
        if !self.quota_fill {
            return total.scan_batch(self.schema, self.batch, 0..self.rows, None);
        }

        let cap = total.sample_limit;
        let previous = total.error_count;
        total.sample_limit = 0;
        total.scan_batch(
            self.schema,
            self.batch,
            0..self.rows,
            self.tracking.then(|| fill.partition_failures(0)),
        )?;
        total.sample_limit = cap;
        let failures = total.error_count - previous;
        let quota = available_details(self.remaining, failures);
        let backends = fill.append(
            self.schema,
            self.batch,
            ReportPartition {
                rows: 0..self.rows,
                index: 0,
                failures,
            },
            total,
            quota,
        )?;
        total.backends |= backends;
        Ok(())
    }

    pub(super) fn merge_partitions(
        &self,
        active: usize,
        partitions: &[Accumulator],
        fill: &mut PrefixFill,
        total: &mut Accumulator,
    ) -> Result<(), CoreError> {
        for local in partitions {
            total.merge(local)?;
        }
        if self.tracking {
            let mut unfilled = self.remaining;
            for (index, local) in partitions.iter().enumerate() {
                let quota = available_details(unfilled, local.error_count);
                let backends = fill.append(
                    self.schema,
                    self.batch,
                    ReportPartition {
                        rows: partition(self.rows, active, index),
                        index,
                        failures: local.error_count,
                    },
                    total,
                    quota,
                )?;
                total.backends |= backends;
                unfilled -= quota;
                if unfilled == 0 {
                    break;
                }
            }
        }
        Ok(())
    }
}
