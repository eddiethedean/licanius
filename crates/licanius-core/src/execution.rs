use crate::CoreError;
use crate::report::Accumulator;
use crate::{CompiledSchema, FailureCounts, PrimitiveType, ValidationReport, WorkspacePlan};
use arrow_array::RecordBatch;
use rayon::prelude::*;
use std::thread::{self, JoinHandle};

const MIN_PARTITION_BYTES: usize = 4 * 1024 * 1024;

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

pub struct ArrowExecution {
    total: Accumulator,
    partitions: Vec<Accumulator>,
    executor: Executor,
    plan: WorkspacePlan,
    max_workers: usize,
    effective_workers: usize,
}

impl ArrowExecution {
    pub fn try_new(fields: usize, cap: usize, plan: WorkspacePlan) -> Result<Self, CoreError> {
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
            .map_err(|_| CoreError::Reservation("could not reserve Arrow partitions"))?;
        executor
            .threads
            .try_reserve_exact(locals)
            .map_err(|_| CoreError::Reservation("could not reserve Arrow worker handles"))?;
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

    pub fn actual_plan(&self, schema_bytes: usize) -> Result<WorkspacePlan, CoreError> {
        self.plan.with_reservations(
            &self.total,
            &self.partitions,
            self.partitions.capacity(),
            self.executor.threads.capacity(),
            schema_bytes,
        )
    }

    pub fn add_batch(
        &mut self,
        schema: &CompiledSchema,
        batch: &RecordBatch,
    ) -> Result<(), CoreError> {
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
        .fields()
        .iter()
        .zip(schema.prepared_rules())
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
    use arrow_array::{ArrayRef, UInt64Array};
    use std::sync::{Arc, mpsc};
    use std::time::Duration;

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
            let plan = WorkspacePlan::new(4, CAP, workers, true).unwrap();
            let mut execution = ArrowExecution::try_new(4, CAP, plan).unwrap();
            let available = thread::available_parallelism().map_or(1, |count| count.get());
            assert_eq!(execution.max_workers, workers.min(available));
            // Exercise actual worker threads even when CI restricts CPU availability.
            execution.max_workers = workers;
            execution.add_batch(&schema, &first).unwrap();
            assert_eq!(execution.effective_workers, workers.min(2));
            execution.add_batch(&schema, &batch).unwrap();
            assert_eq!(
                execution
                    .executor
                    .pool
                    .as_ref()
                    .map(|pool| pool.current_num_threads()),
                (workers > 1).then_some(workers)
            );
            let report = execution.finish(plan);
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
