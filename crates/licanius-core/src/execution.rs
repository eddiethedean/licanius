use crate::{
    Accumulator, CompiledSchema, FIELD_VIEW_BYTES, FailureCounts, PrimitiveType,
    REPORT_FIXED_BYTES, SAMPLE_BYTES, SchemaPlan, ValidationReport,
};
use arrow_array::RecordBatch;
use rayon::prelude::*;
use std::mem::size_of;
use std::thread::{self, JoinHandle};

pub const MAX_WORKERS: usize = 64;
pub const PARALLEL_SAMPLE_CAP: usize = 1024;
const MIN_PARTITION_BYTES: usize = 4 * 1024 * 1024;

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
    summarize: bool,
}

impl WorkspacePlan {
    #[cfg(test)]
    pub fn for_schema(schema: &CompiledSchema, max_errors: usize) -> Result<Self, String> {
        Self::new(schema.fields.len(), max_errors, 1, false)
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
}

#[derive(Default)]
struct Executor {
    pool: Option<rayon::ThreadPool>,
    threads: Vec<JoinHandle<()>>,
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

    fn start(&mut self, workers: usize) -> Result<&rayon::ThreadPool, String> {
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
                    .map_err(|_| "could not start native Arrow workers".to_string())?,
            );
        }
        Ok(self.pool.as_ref().expect("worker pool started"))
    }
}

pub struct ArrowExecution {
    total: Accumulator,
    partitions: Vec<Accumulator>,
    executor: Executor,
    plan: WorkspacePlan,
    max_workers: usize,
    effective_workers: usize,
}

impl ArrowExecution {
    pub fn try_new(fields: usize, cap: usize, plan: WorkspacePlan) -> Result<Self, String> {
        let mut total = Accumulator::try_new(cap)?;
        let bound = plan.effective_workers_upper_bound;
        let locals = if bound > 1 { bound } else { 0 };
        let max_workers = if locals == 0 {
            1
        } else {
            bound.min(thread::available_parallelism().map_or(1, |count| count.get()))
        };
        let mut partitions = Vec::new();
        let mut executor = Executor::default();
        partitions
            .try_reserve_exact(locals)
            .map_err(|_| "could not reserve Arrow partitions".to_string())?;
        executor
            .threads
            .try_reserve_exact(locals)
            .map_err(|_| "could not reserve Arrow worker handles".to_string())?;
        if plan.summarize {
            total.summary = Some(FailureCounts::try_new(fields, false)?);
        }
        for _ in 0..locals {
            let mut local = Accumulator::try_new(cap)?;
            if plan.summarize {
                local.summary = Some(FailureCounts::try_new(fields, false)?);
            }
            partitions.push(local);
        }
        Ok(Self {
            total,
            partitions,
            executor,
            plan,
            max_workers,
            effective_workers: 0,
        })
    }

    pub fn actual_plan(&self, schema_bytes: usize) -> Result<WorkspacePlan, String> {
        let mut plan = self.plan;
        plan.schema_bytes = schema_bytes;
        plan.sample_bytes = self.total.sample_capacity_bytes()?;
        plan.partition_bytes = self.partitions.capacity() * size_of::<Accumulator>();
        plan.summary_bytes = self.total.summary.as_ref().map_or(0, FailureCounts::bytes);
        plan.scheduler_bytes = self.executor.threads.capacity() * size_of::<JoinHandle<()>>();
        for local in &self.partitions {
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

    pub fn add_batch(
        &mut self,
        schema: &CompiledSchema,
        batch: &RecordBatch,
    ) -> Result<(), String> {
        let final_rows = self.total.preflight_batch(schema, batch)?;
        let rows = batch.num_rows();
        if rows == 0 {
            return Ok(());
        }
        let active = if self.max_workers == 1 {
            1
        } else {
            (estimated_work(schema, batch) / MIN_PARTITION_BYTES)
                .clamp(1, self.max_workers)
                .min(rows)
        };
        if active == 1 {
            self.total.scan_batch(schema, batch, 0..rows)?;
        } else {
            let remaining = self.total.sample_limit - self.total.samples.len();
            let row_base = self.total.rows_examined;
            let width = rows / active;
            let remainder = rows % active;
            let pool = self.executor.start(active)?;
            let partitions = &mut self.partitions[..active];
            pool.install(|| {
                partitions
                    .par_iter_mut()
                    .enumerate()
                    .try_for_each(|(index, local)| {
                        // Division and the distributed remainder bound both offsets by rows.
                        let start = index * width + index.min(remainder);
                        let len = width + usize::from(index < remainder);
                        local.reset(row_base, remaining);
                        local.scan_batch(schema, batch, start..start + len)
                    })
            })?;
            for local in partitions {
                self.total.merge(local)?;
            }
        }
        self.total.rows_examined = final_rows;
        self.effective_workers = self.effective_workers.max(active);
        Ok(())
    }

    pub fn finish(self, plan: WorkspacePlan) -> ValidationReport {
        // Join before presenting any result, including on the single-batch path.
        drop(self.executor);
        ValidationReport {
            rows_examined: self.total.rows_examined,
            error_count: self.total.error_count,
            samples: self.total.samples,
            summary: self.total.summary,
            backends: self.total.backends,
            effective_workers: self.effective_workers,
            plan,
        }
    }
}

// Estimate touched input, with a cost weight for combined scalar rules. Null
// payloads, mathematically vacuous fields and all-valid bitmaps cost no scan.
fn estimated_work(schema: &CompiledSchema, batch: &RecordBatch) -> usize {
    let rows = batch.num_rows();
    schema
        .fields
        .iter()
        .zip(&schema.arrow_rules)
        .zip(batch.columns())
        .fold(0usize, |total, ((field, rule), array)| {
            let nulls = array.null_count();
            let value_work = if rule.validates_values() {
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
            total
                .saturating_add(value_work)
                .saturating_add(validity_work)
        })
}
