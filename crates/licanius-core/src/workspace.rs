//! Checked workspace formulas for Arrow validation and metadata comparison.
use std::mem::size_of;
use std::thread::JoinHandle;

#[cfg(test)]
use crate::CompiledSchema;
use crate::report::Accumulator;
use crate::{
    ArrowExecution, FailureCounts, SAMPLE_BYTES, SchemaComparisonError, SchemaIssue, SchemaReport,
};

pub const MAX_WORKERS: usize = 64;
pub const PARALLEL_SAMPLE_CAP: usize = 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct WorkspacePlan {
    pub report_bytes: usize,
    pub field_view_bytes: usize,
    pub sample_bytes: usize,
    pub schema_bytes: usize,
    pub partition_bytes: usize,
    pub scheduler_bytes: usize,
    pub summary_bytes: usize,
    pub required_bytes: usize,
    pub requested_workers: usize,
    pub effective_workers_upper_bound: usize,
    pub(crate) summarize: bool,
}

impl WorkspacePlan {
    #[cfg(test)]
    pub fn for_schema(schema: &CompiledSchema, max_errors: usize) -> Result<Self, String> {
        Self::new(schema.fields().len(), max_errors, 1, false)
    }

    pub fn new(
        fields: usize,
        max_errors: usize,
        workers: usize,
        summarize: bool,
    ) -> Result<Self, String> {
        if !(1..=MAX_WORKERS).contains(&workers) {
            return Err("workers must be between 1 and 64".into());
        }
        let bound = if max_errors > PARALLEL_SAMPLE_CAP {
            1
        } else {
            workers
        };
        let locals = if bound > 1 { bound } else { 0 };
        let report_bytes = REPORT_FIXED_BYTES;
        let schema_bytes = SchemaPlan::for_cap(max_errors)?.required_bytes;
        let planned = (|| {
            let sample_bytes = max_errors.checked_mul(SAMPLE_BYTES)?;
            let partition_bytes =
                locals.checked_mul(size_of::<Accumulator>().checked_add(sample_bytes)?)?;
            let scheduler_bytes = locals.checked_mul(size_of::<JoinHandle<()>>())?;
            let summary_bytes = if summarize {
                FailureCounts::required_bytes(fields, false)
                    .ok()?
                    .checked_mul(1 + locals)?
            } else {
                0
            };
            let required_bytes = report_bytes
                .checked_add(sample_bytes)?
                .checked_add(schema_bytes)?
                .checked_add(partition_bytes)?
                .checked_add(scheduler_bytes)?
                .checked_add(summary_bytes)?;
            Some(Self {
                report_bytes,
                field_view_bytes: FIELD_VIEW_BYTES,
                sample_bytes,
                schema_bytes,
                partition_bytes,
                scheduler_bytes,
                summary_bytes,
                required_bytes,
                requested_workers: workers,
                effective_workers_upper_bound: bound,
                summarize,
            })
        })();
        planned.ok_or_else(|| "workspace size overflow".to_string())
    }

    pub(crate) fn with_reservations(
        self,
        total: &Accumulator,
        partitions: &[Accumulator],
        partition_capacity: usize,
        handle_capacity: usize,
        schema_bytes: usize,
    ) -> Result<Self, String> {
        let mut plan = self;
        plan.schema_bytes = schema_bytes;
        plan.sample_bytes = total.sample_capacity_bytes()?;
        plan.partition_bytes = partition_capacity * size_of::<Accumulator>();
        plan.summary_bytes = total.summary.as_ref().map_or(0, FailureCounts::bytes);
        plan.scheduler_bytes = handle_capacity * size_of::<JoinHandle<()>>();
        for local in partitions {
            plan.partition_bytes = plan
                .partition_bytes
                .checked_add(local.sample_capacity_bytes()?)
                .ok_or_else(|| "workspace size overflow".to_string())?;
            plan.summary_bytes = plan
                .summary_bytes
                .checked_add(local.summary.as_ref().map_or(0, FailureCounts::bytes))
                .ok_or_else(|| "workspace size overflow".to_string())?;
        }
        plan.required_bytes = [
            plan.report_bytes,
            plan.field_view_bytes,
            plan.sample_bytes,
            plan.schema_bytes,
            plan.partition_bytes,
            plan.scheduler_bytes,
            plan.summary_bytes,
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
        .ok_or_else(|| "workspace size overflow".to_string())?;
        Ok(plan)
    }
}

pub const REPORT_FIXED_BYTES: usize = size_of::<ArrowExecution>();
pub const FIELD_VIEW_BYTES: usize = 0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SchemaPlan {
    pub required_bytes: usize,
    pub report_bytes: usize,
    pub sample_bytes: usize,
}

impl SchemaPlan {
    pub fn for_cap(max_errors: usize) -> Result<Self, String> {
        let sample_bytes = max_errors
            .checked_mul(size_of::<SchemaIssue>())
            .ok_or_else(|| "workspace size overflow".to_string())?;
        let required_bytes = size_of::<SchemaReport>()
            .checked_add(sample_bytes)
            .ok_or_else(|| "workspace size overflow".to_string())?;
        Ok(Self {
            required_bytes,
            report_bytes: size_of::<SchemaReport>(),
            sample_bytes,
        })
    }
}

pub fn reserve_schema_issues(max_errors: usize) -> Result<Vec<SchemaIssue>, String> {
    let mut issues = Vec::new();
    issues
        .try_reserve_exact(max_errors)
        .map_err(|_| "could not reserve schema issue sample capacity".to_string())?;
    Ok(issues)
}

#[derive(Debug, Clone, Copy)]
pub struct SchemaBudget {
    pub other_bytes: usize,
    pub limit: usize,
}

impl SchemaBudget {
    pub(crate) fn required(
        self,
        report_bytes: usize,
        scratch_bytes: usize,
    ) -> Result<usize, SchemaComparisonError> {
        let required_bytes = report_bytes
            .checked_add(scratch_bytes)
            .and_then(|bytes| bytes.checked_add(self.other_bytes))
            .ok_or_else(|| "workspace size overflow".to_string())?;
        if required_bytes > self.limit {
            return Err(self.reservation_error(required_bytes));
        }
        Ok(required_bytes)
    }

    pub(crate) fn reservation_error(self, required_bytes: usize) -> SchemaComparisonError {
        SchemaComparisonError::MemoryBudget {
            required_bytes,
            budget_bytes: self.limit,
        }
    }
}
