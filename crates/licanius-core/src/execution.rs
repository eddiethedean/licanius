use crate::CoreError;
use crate::encoded::{self, DictionaryCache, PrefixFill, ReportPartition};
use crate::report::Accumulator;
use crate::workspace::validation_schema_cap;
use crate::{
    ArrowStorage, CompiledSchema, FailureCounts, PARALLEL_SAMPLE_CAP, PrimitiveType, SchemaIssue,
    SchemaPlan, ValidationReport, WorkspacePlan, reserve_schema_issues,
};
use arrow_array::{Array, GenericBinaryArray, OffsetSizeTrait, RecordBatch};
use arrow_schema::DataType;
use rayon::prelude::*;
use std::mem::size_of;
use std::ops::Range;
use std::thread::{self, JoinHandle};

const MIN_PARTITION_BYTES: usize = 4 * 1024 * 1024;
const UTF8_ROW_WORK: usize = 8;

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

    fn start(&mut self, workers: usize) -> Result<&rayon::ThreadPool, CoreError> {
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
}

/// A single Arrow validation run with a fixed schema and workspace reservation.
pub struct ArrowExecution<'schema> {
    schema: &'schema CompiledSchema,
    total: Accumulator,
    partitions: Vec<Accumulator>,
    fill: PrefixFill,
    executor: Executor,
    plan: WorkspacePlan,
    max_workers: u8,
    failed: bool,
    effective_workers: usize,
}

impl<'schema> ArrowExecution<'schema> {
    /// Reserves the execution workspace and the buffer for source schema diagnostics.
    pub fn try_new(
        schema: &'schema CompiledSchema,
        max_errors: usize,
        workers: usize,
        summarize: bool,
        budget: usize,
    ) -> Result<(Self, Vec<SchemaIssue>), CoreError> {
        let plan = WorkspacePlan::for_arrow_schema(schema, max_errors, workers, summarize)?;
        Self::reserve_call(schema, max_errors, summarize, budget, plan, max_errors)
    }

    /// Opts into a count-only structural reservation for large cell caps.
    /// If more details are needed, budget their reservation after comparison.
    pub fn try_new_with_deferred_schema_issues(
        schema: &'schema CompiledSchema,
        max_errors: usize,
        workers: usize,
        summarize: bool,
        budget: usize,
    ) -> Result<(Self, Vec<SchemaIssue>), CoreError> {
        let plan =
            WorkspacePlan::with_deferred_schema_issues(schema, max_errors, workers, summarize)?;
        Self::reserve_call(
            schema,
            max_errors,
            summarize,
            budget,
            plan,
            validation_schema_cap(max_errors),
        )
    }

    fn reserve_call(
        schema: &'schema CompiledSchema,
        max_errors: usize,
        summarize: bool,
        budget: usize,
        plan: WorkspacePlan,
        schema_cap: usize,
    ) -> Result<(Self, Vec<SchemaIssue>), CoreError> {
        let plan = plan.check_budget(budget)?;
        let reserve = || {
            let execution = Self::reserve(schema, max_errors, summarize, plan)?;
            let issues = reserve_schema_issues(schema_cap)?;
            Ok((execution, issues))
        };
        let (mut execution, issues) = reserve().map_err(|error| match error {
            CoreError::Reservation(_) => CoreError::MemoryBudget {
                required_bytes: plan.required_bytes,
                budget_bytes: budget,
            },
            error => error,
        })?;
        let schema_bytes = SchemaPlan::for_cap(issues.capacity())?.required_bytes;
        execution.plan = plan
            .with_reservations(
                &execution.total,
                &execution.partitions,
                execution.partitions.capacity(),
                execution.executor.threads.capacity(),
                schema_bytes,
                execution.fill.bytes(),
            )?
            .check_budget(budget)?;
        Ok((execution, issues))
    }

    fn reserve(
        schema: &'schema CompiledSchema,
        cap: usize,
        summarize: bool,
        plan: WorkspacePlan,
    ) -> Result<Self, CoreError> {
        let fields = schema.fields().len();
        let mut total = Accumulator::try_new(cap)?;
        total.pattern_scratch = crate::PatternScratch::try_new(schema.max_pattern_states())?;
        let quota_fill = cap > PARALLEL_SAMPLE_CAP;
        let fill = if quota_fill {
            PrefixFill::try_new(fields)?
        } else {
            PrefixFill::default()
        };
        if schema.has_dictionary() {
            total.dictionary_cache = DictionaryCache::try_new()?;
        }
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
            .map_err(|_| CoreError::Reservation("could not reserve Arrow partitions"))?;
        executor
            .threads
            .try_reserve_exact(locals)
            .map_err(|_| CoreError::Reservation("could not reserve Arrow worker handles"))?;
        if summarize {
            total.summary = Some(FailureCounts::try_new(fields, false)?);
        }
        for _ in 0..locals {
            let mut local = Accumulator::try_new(if quota_fill { 0 } else { cap })?;
            local.pattern_scratch = crate::PatternScratch::try_new(schema.max_pattern_states())?;
            if schema.has_dictionary() {
                local.dictionary_cache = DictionaryCache::try_new()?;
            }
            if summarize {
                local.summary = Some(FailureCounts::try_new(fields, false)?);
            }
            partitions.push(local);
        }
        Ok(Self {
            schema,
            total,
            partitions,
            fill,
            executor,
            plan,
            max_workers: u8::try_from(max_workers).expect("checked worker limit fits in u8"),
            failed: false,
            effective_workers: 0,
        })
    }

    pub fn plan(&self) -> WorkspacePlan {
        self.plan
    }

    /// Scans a matching batch. An error ends the run.
    pub fn add_batch(&mut self, batch: &RecordBatch) -> Result<(), CoreError> {
        self.add_batch_with_layout(batch, false)
    }

    /// Scan imported Arrow UTF-8 columns held in their equivalent binary layout.
    /// Every present string is checked for UTF-8, including fields with no rules.
    #[doc(hidden)]
    pub fn add_batch_with_binary_text(&mut self, batch: &RecordBatch) -> Result<(), CoreError> {
        self.add_batch_with_layout(batch, true)
    }

    fn add_batch_with_layout(
        &mut self,
        batch: &RecordBatch,
        binary_text: bool,
    ) -> Result<(), CoreError> {
        self.check_active()?;
        self.failed = true;
        self.scan_batch(batch, binary_text)?;
        self.failed = false;
        Ok(())
    }

    fn check_active(&self) -> Result<(), CoreError> {
        if self.failed {
            return Err(CoreError::Execution("Arrow validation has already failed"));
        }
        Ok(())
    }

    fn scan_batch(&mut self, batch: &RecordBatch, binary_text: bool) -> Result<(), CoreError> {
        let schema = self.schema;
        let final_rows = self.total.preflight_batch(schema, batch, binary_text)?;
        let rows = batch.num_rows();
        if rows == 0 {
            return Ok(());
        }
        let active = if self.max_workers == 1 {
            1
        } else {
            (estimated_work(schema, batch)? / MIN_PARTITION_BYTES)
                .clamp(1, usize::from(self.max_workers))
                .min(rows)
        };
        let cap = self.total.sample_limit;
        let quota_fill = cap > PARALLEL_SAMPLE_CAP;
        let remaining = cap - self.total.samples.len();
        let row_base = self.total.rows_examined;
        let tracking = quota_fill && remaining != 0;
        if tracking {
            self.fill.clear_partitions();
        }
        if active == 1 {
            if quota_fill {
                let previous = self.total.error_count;
                self.total.sample_limit = 0;
                self.total.scan_batch(
                    schema,
                    batch,
                    0..rows,
                    tracking.then(|| self.fill.partition_failures(0)),
                )?;
                self.total.sample_limit = cap;
                let failures = self.total.error_count - previous;
                let quota = available_details(remaining, failures);
                let backends = self.fill.append(
                    schema,
                    batch,
                    ReportPartition {
                        rows: 0..rows,
                        index: 0,
                        failures,
                    },
                    &mut self.total,
                    quota,
                )?;
                self.total.backends |= backends;
            } else {
                self.total.scan_batch(schema, batch, 0..rows, None)?;
            }
        } else {
            let pool = self.executor.start(active)?;
            let partitions = &mut self.partitions[..active];
            let fill = &self.fill;
            pool.install(|| {
                partitions
                    .par_iter_mut()
                    .enumerate()
                    .try_for_each(|(index, local)| {
                        local.reset(row_base, if quota_fill { 0 } else { remaining });
                        local.scan_batch(
                            schema,
                            batch,
                            partition(rows, active, index),
                            tracking.then(|| fill.partition_failures(index)),
                        )
                    })
            })?;
            for local in partitions.iter() {
                self.total.merge(local)?;
            }
            if tracking {
                let mut unfilled = remaining;
                for (index, local) in partitions.iter().enumerate() {
                    let quota = available_details(unfilled, local.error_count);
                    let backends = self.fill.append(
                        schema,
                        batch,
                        ReportPartition {
                            rows: partition(rows, active, index),
                            index,
                            failures: local.error_count,
                        },
                        &mut self.total,
                        quota,
                    )?;
                    self.total.backends |= backends;
                    unfilled -= quota;
                    if unfilled == 0 {
                        break;
                    }
                }
            }
        }
        self.total.rows_examined = final_rows;
        self.effective_workers = self.effective_workers.max(active);
        Ok(())
    }

    pub fn finish(self) -> Result<ValidationReport, CoreError> {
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

fn partition(rows: usize, active: usize, index: usize) -> Range<usize> {
    let width = rows / active;
    let remainder = rows % active;
    // Division and the distributed remainder bound both offsets by rows.
    let start = index * width + index.min(remainder);
    let len = width + usize::from(index < remainder);
    start..start + len
}

fn available_details(remaining: usize, count: u64) -> usize {
    remaining.min(usize::try_from(count).unwrap_or(usize::MAX))
}

// Estimate touched input, with a cost weight for combined scalar rules.
// Skip vacuous fields, all-null payloads and all-valid bitmaps.
fn estimated_work(schema: &CompiledSchema, batch: &RecordBatch) -> Result<usize, CoreError> {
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
                return Ok(total.saturating_add(encoded::estimated_work(
                    array.as_ref(),
                    field,
                    storage,
                )?));
            }
            let nulls = array.null_count();
            let value_work = if field.primitive.is_variable() {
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
    use super::*;
    use crate::{Bound, BoundValue, ErrorCode, ErrorSample, FieldRules, FieldSpec};
    use arrow_array::{ArrayRef, UInt8Array, UInt64Array};
    use arrow_schema::{DataType, Field, Schema};
    use std::sync::{Arc, mpsc};
    use std::time::Duration;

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
            let (mut execution, _) =
                ArrowExecution::try_new(&schema, 10, 1, true, usize::MAX).unwrap();
            execution.add_batch(&valid_batch).unwrap();
            assert_eq!(
                execution.add_batch(&batch),
                Err(CoreError::BatchSchema(problem))
            );
            assert_eq!(execution.total.rows_examined, 1);
            assert_eq!(execution.total.error_count, 2);
            assert_eq!(execution.total.samples.len(), 2);
            let failed = CoreError::Execution("Arrow validation has already failed");
            assert_eq!(execution.add_batch(&valid_batch), Err(failed));
            assert!(matches!(execution.finish(), Err(error) if error == failed));
        }
    }

    #[test]
    fn default_execution_reserves_large_schema_issue_cap() {
        let schema = two_field_schema();
        let cap = PARALLEL_SAMPLE_CAP + 1;
        let plan = WorkspacePlan::new(2, cap, 1, false).unwrap();
        let (execution, issues) =
            ArrowExecution::try_new(&schema, cap, 1, false, plan.required_bytes).unwrap();
        assert_eq!(execution.plan(), plan);
        assert!(issues.capacity() >= cap);
        let report = crate::compare_schema(
            &schema,
            &schema.arrow_schema(),
            cap,
            issues,
            crate::SchemaBudget {
                other_bytes: plan.required_bytes - plan.schema_bytes,
                limit: plan.required_bytes,
            },
        )
        .unwrap();
        assert_eq!(report.issue_count, 0);
        let deferred = WorkspacePlan::with_deferred_schema_issues(&schema, cap, 1, false).unwrap();
        let (execution, issues) = ArrowExecution::try_new_with_deferred_schema_issues(
            &schema,
            cap,
            1,
            false,
            deferred.required_bytes,
        )
        .unwrap();
        assert!(issues.is_empty());
        assert_eq!(issues.capacity(), 0);
        assert_eq!(execution.plan(), deferred);
        assert_eq!(
            plan.required_bytes - deferred.required_bytes,
            cap * crate::SCHEMA_ISSUE_BYTES
        );
    }

    #[test]
    fn report_uses_reserved_workspace_and_budget_is_enforced() {
        let schema = two_field_schema();
        let estimate = WorkspacePlan::new(2, 3, 4, true).unwrap();
        let limit = estimate.required_bytes - 1;
        assert!(matches!(
            ArrowExecution::try_new(&schema, 3, 4, true, limit),
            Err(CoreError::MemoryBudget { required_bytes, budget_bytes })
                if required_bytes == estimate.required_bytes && budget_bytes == limit
        ));
        let (mut execution, issues) =
            ArrowExecution::try_new(&schema, 3, 4, true, estimate.required_bytes).unwrap();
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
    fn executor_shutdown_joins_workers_before_returning() {
        let (allow_exit, wait_for_exit) = mpsc::channel();
        let (worker_exited, exited) = mpsc::channel();
        let worker = thread::spawn(move || {
            wait_for_exit.recv().unwrap();
            let _ = worker_exited.send(());
        });
        let executor = Executor {
            pool: None,
            threads: vec![worker],
        };
        let (about_to_stop, stopping) = mpsc::sync_channel(0);
        let (shutdown_result, finished) = mpsc::channel();
        let shutdown = thread::spawn(move || {
            about_to_stop.send(()).unwrap();
            drop(executor);
            shutdown_result.send(exited.try_recv().is_ok()).unwrap();
        });

        stopping.recv_timeout(Duration::from_secs(5)).unwrap();
        let before_worker_exit = finished.recv_timeout(Duration::from_millis(250));
        allow_exit.send(()).unwrap();
        shutdown.join().unwrap();
        assert_eq!(before_worker_exit, Err(mpsc::RecvTimeoutError::Timeout));
        assert_eq!(finished.try_recv(), Ok(true));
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
            let (mut execution, _) =
                ArrowExecution::try_new(&schema, CAP, workers, true, usize::MAX).unwrap();
            let available = thread::available_parallelism().map_or(1, |count| count.get());
            assert_eq!(usize::from(execution.max_workers), workers.min(available));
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
