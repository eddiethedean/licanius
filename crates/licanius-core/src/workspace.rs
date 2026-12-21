//! Checked workspace formulas for Arrow validation and metadata comparison.
use std::mem::size_of;
use std::thread::JoinHandle;

use crate::CompiledSchema;
use crate::dictionary_cache::DictionaryCache;
use crate::report::Accumulator;
use crate::report_prefix::PrefixFill;
use crate::{
    ArrowExecution, CoreError, FailureCounts, SAMPLE_BYTES, SchemaComparisonError, SchemaIssue,
    SchemaReport,
};

pub const MAX_WORKERS: usize = 64;
pub const PARALLEL_SAMPLE_CAP: usize = 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct WorkspacePlan {
    pub report_bytes: usize,
    pub field_view_bytes: usize,
    pub report_fill_bytes: usize,
    pub sample_bytes: usize,
    pub schema_bytes: usize,
    pub partition_bytes: usize,
    pub scheduler_bytes: usize,
    pub summary_bytes: usize,
    pub dictionary_cache_bytes: usize,
    pub pattern_bytes: usize,
    pub exact_arithmetic_bytes: usize,
    pub predicate_bytes: usize,
    pub required_bytes: usize,
    pub requested_workers: usize,
    pub effective_workers_upper_bound: usize,
}

impl WorkspacePlan {
    #[cfg(test)]
    pub fn for_schema(schema: &CompiledSchema, max_errors: usize) -> Result<Self, CoreError> {
        Self::new(schema.fields().len(), max_errors, 1, false)
    }

    pub fn new(
        fields: usize,
        max_errors: usize,
        workers: usize,
        summarize: bool,
    ) -> Result<Self, CoreError> {
        Self::plan(fields, max_errors, workers, summarize, false, max_errors)
    }

    /// Plan preflight using the same compiled schema and options as execution.
    ///
    /// ```
    /// use licanius_core::{ArrowExecution, CompiledSchema, CoreError, WorkspacePlan};
    ///
    /// fn reserve(schema: &CompiledSchema) -> Result<(), CoreError> {
    ///     let plan = WorkspacePlan::for_arrow_schema(schema, 100, 1, false)?;
    ///     let _ = ArrowExecution::try_new(schema, 100, 1, false, plan.required_bytes)?;
    ///     Ok(())
    /// }
    /// ```
    ///
    /// ```compile_fail
    /// use licanius_core::WorkspacePlan;
    ///
    /// // A field count lacks the layout information needed for this estimate.
    /// let _ = WorkspacePlan::for_arrow_schema(3, 100, 1, false);
    /// ```
    pub fn for_arrow_schema(
        schema: &CompiledSchema,
        max_errors: usize,
        workers: usize,
        summarize: bool,
    ) -> Result<Self, CoreError> {
        Self::plan(
            schema.fields().len(),
            max_errors,
            workers,
            summarize,
            schema.has_dictionary(),
            max_errors,
        )?
        .with_schema_scratch(schema, max_errors, summarize)
    }

    /// Reserves a count-only structural report for large cell caps. The caller
    /// must budget and reserve structural details if it finds a mismatch.
    pub fn with_deferred_schema_issues(
        schema: &CompiledSchema,
        max_errors: usize,
        workers: usize,
        summarize: bool,
    ) -> Result<Self, CoreError> {
        Self::plan(
            schema.fields().len(),
            max_errors,
            workers,
            summarize,
            schema.has_dictionary(),
            validation_schema_cap(max_errors),
        )?
        .with_schema_scratch(schema, max_errors, summarize)
    }

    fn with_schema_scratch(
        mut self,
        schema: &CompiledSchema,
        cap: usize,
        summarize: bool,
    ) -> Result<Self, CoreError> {
        if schema.predicates().is_some() {
            self.predicate_bytes = crate::predicate::arrow::Operands::required_bytes(schema)
                .and_then(|bytes| bytes.checked_add(crate::predicate::STACK_BYTES))
                .and_then(|bytes| bytes.checked_add(cap.checked_mul(SAMPLE_BYTES)?))
                .ok_or(CoreError::WorkspaceOverflow)?;
            if summarize {
                self.summary_bytes = self
                    .summary_bytes
                    .checked_add(FailureCounts::required_bytes(0, true)?)
                    .ok_or(CoreError::WorkspaceOverflow)?;
                self.required_bytes = self
                    .required_bytes
                    .checked_add(FailureCounts::required_bytes(0, true)?)
                    .ok_or(CoreError::WorkspaceOverflow)?;
            }
        }
        let locals = if self.requested_workers > 1 {
            self.requested_workers
        } else {
            0
        };
        self.pattern_bytes = crate::PatternScratch::required_bytes(schema.max_pattern_states())
            .and_then(|bytes| bytes.checked_mul(1 + locals))
            .ok_or(CoreError::WorkspaceOverflow)?;
        let schema_scratch = crate::exact::SCHEMA_PREFLIGHT_BYTES;
        self.schema_bytes = self
            .schema_bytes
            .checked_add(schema_scratch)
            .ok_or(CoreError::WorkspaceOverflow)?;
        self.exact_arithmetic_bytes = crate::exact::arithmetic_bytes(schema)
            .checked_mul(1 + locals)
            .ok_or(CoreError::WorkspaceOverflow)?;
        self.required_bytes = self
            .required_bytes
            .checked_add(self.predicate_bytes)
            .and_then(|bytes| bytes.checked_add(self.pattern_bytes))
            .and_then(|bytes| bytes.checked_add(schema_scratch))
            .and_then(|bytes| bytes.checked_add(self.exact_arithmetic_bytes))
            .ok_or(CoreError::WorkspaceOverflow)?;
        Ok(self)
    }

    fn plan(
        fields: usize,
        max_errors: usize,
        workers: usize,
        summarize: bool,
        has_dictionary: bool,
        schema_cap: usize,
    ) -> Result<Self, CoreError> {
        if !(1..=MAX_WORKERS).contains(&workers) {
            return Err(CoreError::InvalidOption("workers must be between 1 and 64"));
        }
        let quota_fill = max_errors > PARALLEL_SAMPLE_CAP;
        let locals = if workers > 1 { workers } else { 0 };
        let report_bytes = REPORT_FIXED_BYTES;
        let schema_bytes = SchemaPlan::for_cap(schema_cap)?.required_bytes;
        let planned = (|| {
            let sample_bytes = max_errors.checked_mul(SAMPLE_BYTES)?;
            let local_samples = if quota_fill { 0 } else { sample_bytes };
            let partition_bytes =
                locals.checked_mul(size_of::<Accumulator>().checked_add(local_samples)?)?;
            let scheduler_bytes = locals.checked_mul(size_of::<JoinHandle<()>>())?;
            let report_fill_bytes = if quota_fill {
                PrefixFill::required_bytes(fields)?
            } else {
                0
            };
            let dictionary_cache_bytes = if has_dictionary {
                (1 + locals).checked_mul(DictionaryCache::RESERVED_BYTES)?
            } else {
                0
            };
            let summary_bytes = if summarize {
                FailureCounts::required_bytes(fields, false)
                    .ok()?
                    .checked_mul(1 + locals)?
            } else {
                0
            };
            let required_bytes = report_bytes
                .checked_add(FIELD_VIEW_BYTES)?
                .checked_add(report_fill_bytes)?
                .checked_add(sample_bytes)?
                .checked_add(schema_bytes)?
                .checked_add(partition_bytes)?
                .checked_add(scheduler_bytes)?
                .checked_add(summary_bytes)?
                .checked_add(dictionary_cache_bytes)?;
            Some(Self {
                report_bytes,
                field_view_bytes: FIELD_VIEW_BYTES,
                report_fill_bytes,
                sample_bytes,
                schema_bytes,
                partition_bytes,
                scheduler_bytes,
                summary_bytes,
                dictionary_cache_bytes,
                pattern_bytes: 0,
                exact_arithmetic_bytes: 0,
                predicate_bytes: 0,
                required_bytes,
                requested_workers: workers,
                effective_workers_upper_bound: workers,
            })
        })();
        planned.ok_or(CoreError::WorkspaceOverflow)
    }

    pub(crate) fn check_budget(self, limit: usize) -> Result<Self, CoreError> {
        licanius_engine::workspace::check_budget(self.required_bytes, limit).map_err(|error| {
            CoreError::MemoryBudget {
                required_bytes: error.required_bytes,
                budget_bytes: error.budget_bytes,
            }
        })?;
        Ok(self)
    }

    pub(crate) fn with_reservations(
        self,
        total: &Accumulator,
        partitions: &[Accumulator],
        partition_capacity: usize,
        handle_capacity: usize,
        schema_bytes: usize,
        report_fill_bytes: usize,
    ) -> Result<Self, CoreError> {
        let mut plan = self;
        plan.schema_bytes = schema_bytes;
        plan.report_fill_bytes = report_fill_bytes;
        plan.sample_bytes = total.sample_capacity_bytes()?;
        plan.partition_bytes = partition_capacity
            .checked_mul(size_of::<Accumulator>())
            .ok_or(CoreError::WorkspaceOverflow)?;
        plan.summary_bytes = total.summary.as_ref().map_or(0, FailureCounts::bytes);
        plan.scheduler_bytes = handle_capacity
            .checked_mul(size_of::<JoinHandle<()>>())
            .ok_or(CoreError::WorkspaceOverflow)?;
        plan.dictionary_cache_bytes = total.dictionary_cache.bytes();
        plan.pattern_bytes = total.pattern_scratch.bytes();
        for local in partitions {
            plan.pattern_bytes = plan
                .pattern_bytes
                .checked_add(local.pattern_scratch.bytes())
                .ok_or(CoreError::WorkspaceOverflow)?;
            plan.partition_bytes = plan
                .partition_bytes
                .checked_add(local.sample_capacity_bytes()?)
                .ok_or(CoreError::WorkspaceOverflow)?;
            plan.summary_bytes = plan
                .summary_bytes
                .checked_add(local.summary.as_ref().map_or(0, FailureCounts::bytes))
                .ok_or(CoreError::WorkspaceOverflow)?;
            plan.dictionary_cache_bytes = plan
                .dictionary_cache_bytes
                .checked_add(local.dictionary_cache.bytes())
                .ok_or(CoreError::WorkspaceOverflow)?;
        }
        plan.required_bytes = [
            plan.report_bytes,
            plan.field_view_bytes,
            plan.report_fill_bytes,
            plan.sample_bytes,
            plan.schema_bytes,
            plan.partition_bytes,
            plan.scheduler_bytes,
            plan.summary_bytes,
            plan.dictionary_cache_bytes,
            plan.pattern_bytes,
            plan.exact_arithmetic_bytes,
            plan.predicate_bytes,
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
        .ok_or(CoreError::WorkspaceOverflow)?;
        Ok(plan)
    }
}

pub const REPORT_FIXED_BYTES: usize = size_of::<ArrowExecution<'static>>();
pub const FIELD_VIEW_BYTES: usize = 0;

// Large caps reserve the cell prefix before export. The size of a structural
// report becomes known from metadata, so the large path initially counts it.
pub(crate) fn validation_schema_cap(max_errors: usize) -> usize {
    if max_errors > PARALLEL_SAMPLE_CAP {
        0
    } else {
        max_errors
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SchemaPlan {
    pub required_bytes: usize,
    pub report_bytes: usize,
    pub sample_bytes: usize,
}

impl SchemaPlan {
    pub fn for_cap(max_errors: usize) -> Result<Self, CoreError> {
        let sample_bytes = max_errors
            .checked_mul(size_of::<SchemaIssue>())
            .ok_or(CoreError::WorkspaceOverflow)?;
        let required_bytes = size_of::<SchemaReport>()
            .checked_add(sample_bytes)
            .ok_or(CoreError::WorkspaceOverflow)?;
        Ok(Self {
            required_bytes,
            report_bytes: size_of::<SchemaReport>(),
            sample_bytes,
        })
    }
}

pub fn reserve_schema_issues(max_errors: usize) -> Result<Vec<SchemaIssue>, CoreError> {
    let mut issues = Vec::new();
    issues
        .try_reserve_exact(max_errors)
        .map_err(|_| CoreError::Reservation("could not reserve schema issue sample capacity"))?;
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
            .ok_or(CoreError::WorkspaceOverflow)?;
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
