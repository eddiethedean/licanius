use crate::{
    Accumulator, CompiledSchema, FIELD_VIEW_BYTES, FailureCounts, PrimitiveType,
    REPORT_FIXED_BYTES, SAMPLE_BYTES, SchemaIssue, SchemaPlan, ValidationReport,
    reserve_schema_issues,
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

/// A validation run bound to one compiled schema and one workspace reservation.
pub struct ArrowExecution<'schema> {
    schema: &'schema CompiledSchema,
    total: Accumulator,
    partitions: Vec<Accumulator>,
    executor: Executor,
    plan: WorkspacePlan,
    max_workers: u8,
    failed: bool,
    effective_workers: usize,
}

impl<'schema> ArrowExecution<'schema> {
    /// Returns the run and its reserved source-schema diagnostic buffer.
    pub fn try_new(
        schema: &'schema CompiledSchema,
        cap: usize,
        workers: usize,
        summarize: bool,
    ) -> Result<(Self, Vec<SchemaIssue>), String> {
        let fields = schema.fields.len();
        let plan = WorkspacePlan::new(fields, cap, workers, summarize)?;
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
        if summarize {
            total.summary = Some(FailureCounts::try_new(fields, false)?);
        }
        for _ in 0..locals {
            let mut local = Accumulator::try_new(cap)?;
            if summarize {
                local.summary = Some(FailureCounts::try_new(fields, false)?);
            }
            partitions.push(local);
        }
        let schema_issues = reserve_schema_issues(cap)?;
        let mut execution = Self {
            schema,
            total,
            partitions,
            executor,
            plan,
            max_workers: u8::try_from(max_workers).expect("checked worker limit fits in u8"),
            failed: false,
            effective_workers: 0,
        };
        execution.plan =
            execution.actual_plan(SchemaPlan::for_cap(schema_issues.capacity())?.required_bytes)?;
        Ok((execution, schema_issues))
    }

    pub fn plan(&self) -> WorkspacePlan {
        self.plan
    }

    fn actual_plan(&self, schema_bytes: usize) -> Result<WorkspacePlan, String> {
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

    /// Scans a compatible batch. An error ends the run.
    pub fn add_batch(&mut self, batch: &RecordBatch) -> Result<(), String> {
        self.check_active()?;
        self.failed = true;
        self.scan_batch(batch)?;
        self.failed = false;
        Ok(())
    }

    fn check_active(&self) -> Result<(), String> {
        if self.failed {
            return Err("Arrow validation has already failed".into());
        }
        Ok(())
    }

    fn scan_batch(&mut self, batch: &RecordBatch) -> Result<(), String> {
        let schema = self.schema;
        let final_rows = self.total.preflight_batch(schema, batch)?;
        let rows = batch.num_rows();
        if rows == 0 {
            return Ok(());
        }
        let active = if self.max_workers == 1 {
            1
        } else {
            (estimated_work(schema, batch) / MIN_PARTITION_BYTES)
                .clamp(1, usize::from(self.max_workers))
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

    pub fn finish(self) -> Result<ValidationReport, String> {
        self.check_active()?;
        // Join before presenting any result, including on the single-batch path.
        drop(self.executor);
        Ok(ValidationReport {
            rows_examined: self.total.rows_examined,
            error_count: self.total.error_count,
            samples: self.total.samples,
            summary: self.total.summary,
            backends: self.total.backends,
            effective_workers: self.effective_workers,
            plan: self.plan,
        })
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{Bound, BoundValue, ErrorCode, ErrorSample, FieldRules, FieldSpec};
    use arrow_array::{ArrayRef, UInt8Array, UInt64Array};
    use arrow_schema::{DataType, Field, Schema};
    use std::sync::Arc;

    fn two_field_schema() -> CompiledSchema {
        CompiledSchema::new(
            ["a", "b"]
                .into_iter()
                .map(|name| FieldSpec {
                    name: name.into(),
                    primitive: PrimitiveType::UInt64,
                    nullable: false,
                    lower: Some(Bound {
                        value: BoundValue::Integer(1),
                        inclusive: true,
                    }),
                    upper: None,
                    rules: FieldRules::default(),
                })
                .collect(),
        )
        .unwrap()
    }

    #[test]
    fn mismatched_batch_schema_ends_run_before_scan() {
        let schema = two_field_schema();
        let invalid: ArrayRef = Arc::new(UInt64Array::from(vec![0]));
        let valid_batch =
            RecordBatch::try_new(schema.arrow_schema(), vec![invalid.clone(); 2]).unwrap();
        let first = Field::new("a", DataType::UInt64, true);
        let second = Field::new("b", DataType::UInt64, true);
        let extension = second
            .clone()
            .with_metadata(std::collections::HashMap::from([(
                "ARROW:extension:name".to_owned(),
                "custom".to_owned(),
            )]));
        let names = Schema::new(vec![
            first.clone(),
            Field::new("extra", DataType::UInt64, true),
        ]);
        let reordered = Schema::new(vec![second.clone(), first.clone()]);
        let types = Schema::new(vec![first.clone(), Field::new("b", DataType::UInt8, true)]);
        let extensions = Schema::new(vec![first.clone(), extension]);
        let bad_types = RecordBatch::try_new(
            Arc::new(types),
            vec![invalid.clone(), Arc::new(UInt8Array::from(vec![0]))],
        )
        .unwrap();

        for (batch, problem) in [
            (
                RecordBatch::new_empty(Arc::new(Schema::new(vec![first.clone()]))),
                "record batch column count mismatch",
            ),
            (
                RecordBatch::try_new(Arc::new(names), vec![invalid.clone(); 2]).unwrap(),
                "record batch field name or order mismatch",
            ),
            (
                RecordBatch::new_empty(Arc::new(reordered)),
                "record batch field name or order mismatch",
            ),
            (bad_types, "record batch physical type mismatch"),
            (
                RecordBatch::new_empty(Arc::new(extensions)),
                "record batch physical type mismatch",
            ),
        ] {
            let (mut execution, _) = ArrowExecution::try_new(&schema, 10, 1, true).unwrap();
            execution.add_batch(&valid_batch).unwrap();
            assert_eq!(execution.add_batch(&batch), Err(problem.into()));
            assert_eq!(execution.total.rows_examined, 1);
            assert_eq!(execution.total.error_count, 2);
            assert_eq!(execution.total.samples.len(), 2);
            let failed = "Arrow validation has already failed";
            assert_eq!(execution.add_batch(&valid_batch), Err(failed.into()));
            assert!(matches!(execution.finish(), Err(error) if error == failed));
        }
    }

    #[test]
    fn report_uses_reserved_workspace() {
        let schema = two_field_schema();
        let estimate = WorkspacePlan::new(2, 3, 4, true).unwrap();
        let (mut execution, issues) = ArrowExecution::try_new(&schema, 3, 4, true).unwrap();
        let array: ArrayRef = Arc::new(UInt64Array::from(vec![0, 0]));
        let nullable_schema = Schema::new(vec![
            Field::new("a", DataType::UInt64, true),
            Field::new("b", DataType::UInt64, true),
        ]);
        let batch = RecordBatch::try_new(Arc::new(nullable_schema), vec![array; 2]).unwrap();
        execution.add_batch(&batch).unwrap();
        let plan = execution.plan();
        let report = execution.finish().unwrap();
        assert_eq!(report.error_count, 4);
        assert_eq!(report.samples.len(), 3);
        assert_eq!(report.plan, plan);
        assert_eq!(
            report.plan.sample_bytes,
            report.samples.capacity() * crate::SAMPLE_BYTES
        );
        assert_eq!(
            report.plan.schema_bytes,
            SchemaPlan::for_cap(issues.capacity())
                .unwrap()
                .required_bytes
        );
        assert_eq!(report.plan.required_bytes, estimate.required_bytes);
    }

    #[test]
    fn partitioned_stream_matches_scalar_oracle_and_grows_pool() {
        const ROWS: usize = 1_050_013;
        const CAP: usize = 100;
        let schema = CompiledSchema::new(
            (0..4)
                .map(|index| FieldSpec {
                    name: format!("value_{index}"),
                    primitive: PrimitiveType::UInt64,
                    nullable: false,
                    lower: Some(Bound {
                        value: BoundValue::Integer(1),
                        inclusive: true,
                    }),
                    upper: Some(Bound {
                        value: BoundValue::Integer(20),
                        inclusive: true,
                    }),
                    rules: FieldRules::default(),
                })
                .collect(),
        )
        .unwrap();
        let first_len = ROWS / 4;
        let values = UInt64Array::from_iter_values((0..ROWS).map(|row| {
            if row == 7 || (row >= first_len && row.is_multiple_of(137)) {
                0
            } else if row >= first_len && row.is_multiple_of(173) {
                100
            } else {
                10
            }
        }));
        let mut prefix = Vec::new();
        let mut lower = 0;
        let mut upper = 0;
        for (row, &value) in values.values()[..first_len]
            .iter()
            .chain(values.values().iter())
            .enumerate()
        {
            let code = if value < 1 {
                lower += 1;
                ErrorCode::LowerBound
            } else if value > 20 {
                upper += 1;
                ErrorCode::UpperBound
            } else {
                continue;
            };
            for field_index in 0..4 {
                if prefix.len() < CAP {
                    prefix.push(ErrorSample {
                        row: row as u64,
                        field_index,
                        code,
                        reserved: [0; 3],
                    });
                }
            }
        }
        let array: ArrayRef = Arc::new(values);
        let batch = RecordBatch::try_new(schema.arrow_schema(), vec![array; 4]).unwrap();
        let first = batch.slice(0, first_len);

        for workers in [1, 2, 4, 8] {
            let (mut execution, _) = ArrowExecution::try_new(&schema, CAP, workers, true).unwrap();
            // Exercise actual worker threads even when CI restricts CPU availability.
            execution.max_workers = u8::try_from(workers).unwrap();
            execution.add_batch(&first).unwrap();
            assert_eq!(execution.effective_workers, workers.min(2));
            execution.add_batch(&batch).unwrap();
            assert_eq!(
                execution
                    .executor
                    .pool
                    .as_ref()
                    .map(|pool| pool.current_num_threads()),
                (workers > 1).then_some(workers)
            );
            let report = execution.finish().unwrap();
            assert_eq!(report.effective_workers, workers);
            assert_eq!(report.rows_examined, (first_len + ROWS) as u64);
            assert_eq!(report.error_count, 4 * (lower + upper));
            assert_eq!(report.samples, prefix);
            let groups: Vec<_> = report.summary.unwrap().entries().collect();
            let expected: Vec<_> = (0..4)
                .flat_map(|index| {
                    [
                        (Some(index), ErrorCode::LowerBound, lower),
                        (Some(index), ErrorCode::UpperBound, upper),
                    ]
                })
                .collect();
            assert_eq!(groups, expected);
        }
    }
}
