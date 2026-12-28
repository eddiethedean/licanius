mod policy;
mod reduction;
pub(crate) mod text;

use crate::CoreError;
use crate::byte_views::{ScanBatch, ViewBuffers};
use crate::dictionary_cache::DictionaryCache;
use crate::report::Accumulator;
use crate::report_prefix::PrefixFill;
use crate::workspace::validation_schema_cap;
use crate::{
    CompiledSchema, FailureCounts, PARALLEL_SAMPLE_CAP, SchemaIssue, SchemaPlan, ValidationReport,
    WorkspacePlan, reserve_schema_issues,
};
use arrow_array::RecordBatch;
use policy::{Executor, active_partitions, partition};
use std::thread;

#[derive(Clone, Copy)]
pub(crate) enum BatchLayout {
    Native,
    Imported,
}

/// A single Arrow validation run with a fixed schema and workspace reservation.
pub struct ArrowExecution<'schema> {
    schema: &'schema CompiledSchema,
    total: Accumulator,
    predicate_samples: Vec<crate::ErrorSample>,
    predicate_operands: crate::predicate::arrow::Operands,
    partitions: Vec<Accumulator>,
    fill: PrefixFill,
    executor: Executor,
    plan: WorkspacePlan,
    max_workers: u8,
    failed: bool,
    effective_workers: u8,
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
        let schema_bytes = SchemaPlan::for_cap(issues.capacity())?
            .required_bytes
            .checked_add(crate::exact::SCHEMA_PREFLIGHT_BYTES)
            .ok_or(CoreError::WorkspaceOverflow)?;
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
            total.summary = Some(FailureCounts::try_new(
                fields,
                schema.predicates().is_some(),
            )?);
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
        let mut predicate_samples = Vec::new();
        if schema.predicates().is_some() {
            predicate_samples
                .try_reserve_exact(cap)
                .map_err(|_| CoreError::Reservation("could not reserve predicate samples"))?;
        }
        Ok(Self {
            schema,
            predicate_samples,
            predicate_operands: crate::predicate::arrow::Operands::try_new(schema)?,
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

    // The importer reserves these handles after dropping the schema sample.
    // A stream retains only the peak of the two phases and of all batches.
    fn account_view_buffers(&mut self, views: &ViewBuffers) -> Result<(), CoreError> {
        let peak = self.plan.schema_bytes.max(views.metadata_bytes()?);
        self.plan.required_bytes = self
            .plan
            .required_bytes
            .checked_add(peak - self.plan.schema_bytes)
            .ok_or(CoreError::WorkspaceOverflow)?;
        self.plan.schema_bytes = peak;
        Ok(())
    }

    pub fn plan(&self) -> WorkspacePlan {
        self.plan
    }

    /// Scans a matching batch. An error ends the run.
    pub fn add_batch(&mut self, batch: &RecordBatch) -> Result<(), CoreError> {
        self.add_batch_with_layout(
            ScanBatch {
                batch,
                views: &ViewBuffers::default(),
            },
            BatchLayout::Native,
        )
    }

    /// Scan a C Data batch after its external schema and buffers have been checked.
    /// Text uses borrowed binary buffers and exact scalars use fixed-width byte views.
    ///
    /// ```compile_fail,E0599
    /// fn scan(run: &mut licanius_core::ArrowExecution<'_>, batch: &arrow_array::RecordBatch) {
    ///     run.add_batch_with_binary_text(batch).unwrap();
    /// }
    /// ```
    #[doc(hidden)]
    pub fn add_imported_batch(&mut self, batch: &RecordBatch) -> Result<(), CoreError> {
        self.add_imported_views(batch, &ViewBuffers::default())
    }

    #[doc(hidden)]
    pub fn add_imported_views(
        &mut self,
        batch: &RecordBatch,
        views: &ViewBuffers,
    ) -> Result<(), CoreError> {
        self.account_view_buffers(views)?;
        self.add_batch_with_layout(ScanBatch { batch, views }, BatchLayout::Imported)
    }

    fn add_batch_with_layout(
        &mut self,
        batch: ScanBatch<'_>,
        layout: BatchLayout,
    ) -> Result<(), CoreError> {
        self.check_active()?;
        self.failed = true;
        self.scan_batch(batch, layout)?;
        self.failed = false;
        Ok(())
    }

    fn check_active(&self) -> Result<(), CoreError> {
        if self.failed {
            return Err(CoreError::Execution("Arrow validation has already failed"));
        }
        Ok(())
    }

    fn scan_batch(&mut self, batch: ScanBatch<'_>, layout: BatchLayout) -> Result<(), CoreError> {
        let schema = self.schema;
        let final_rows = self.total.preflight_batch(schema, batch.batch, layout)?;
        let rows = batch.num_rows();
        if rows == 0 {
            return Ok(());
        }
        let active = active_partitions(
            schema,
            batch.batch,
            usize::from(self.max_workers),
            self.total.summary.is_some(),
        )?;
        let cap = self.total.sample_limit;
        let quota_fill = cap > PARALLEL_SAMPLE_CAP;
        let remaining = cap - self.total.samples.len();
        let row_base = self.total.rows_examined;
        let tracking = quota_fill && remaining != 0;
        let reduction =
            reduction::ReportReduction::new(schema, batch, rows, quota_fill, tracking, remaining);
        if tracking {
            self.fill.clear_partitions();
        }
        if active == 1 {
            reduction.scan_serial(&mut self.fill, &mut self.total)?;
        } else {
            let partitions = &mut self.partitions[..active];
            let fill = &self.fill;
            self.executor
                .for_each_partition(active, partitions, |index, local| {
                    local.reset(row_base, if quota_fill { 0 } else { remaining });
                    local.scan_batch(
                        schema,
                        batch,
                        partition(rows, active, index),
                        tracking.then(|| fill.partition_failures(index)),
                    )
                })?;
            reduction.merge_partitions(active, partitions, &mut self.fill, &mut self.total)?;
        }
        self.scan_predicates(batch.batch, batch.views, &[], row_base)?;
        self.total.rows_examined = final_rows;
        self.effective_workers = self
            .effective_workers
            .max(u8::try_from(active).map_err(|_| CoreError::Execution("invalid worker count"))?);
        Ok(())
    }

    /// Scan a batch imported through the checked text source layout.
    #[doc(hidden)]
    pub fn add_text_batch(
        &mut self,
        batch: &RecordBatch,
        views: &ViewBuffers,
        mapped: &[Option<crate::PrimitiveType>],
    ) -> Result<(), CoreError> {
        self.check_active()?;
        self.failed = true;
        self.account_view_buffers(views)?;
        let rows = batch.num_rows();
        let base = self.total.rows_examined;
        let final_rows = base
            .checked_add(rows as u64)
            .ok_or(CoreError::CountOverflow("row count overflow"))?;
        if mapped.len() != self.schema.fields().len() || mapped.len() != batch.num_columns() {
            return Err(CoreError::BatchSchema("text source column count mismatch"));
        }
        if rows != 0 {
            let cap = self.total.sample_limit;
            let remaining = cap - self.total.samples.len();
            // Large reports use the total reserved prefix directly. Smaller
            // reports can reduce the bounded prefixes of contiguous workers.
            let active = if cap > PARALLEL_SAMPLE_CAP {
                1
            } else {
                policy::text_partitions(
                    self.schema,
                    batch,
                    mapped,
                    usize::from(self.max_workers),
                    self.total.summary.is_some(),
                )?
            };
            if active == 1 {
                text::scan(
                    self.schema,
                    ScanBatch { batch, views },
                    mapped,
                    0..rows,
                    &mut self.total,
                )?;
            } else {
                let partitions = &mut self.partitions[..active];
                let schema = self.schema;
                self.executor
                    .for_each_partition(active, partitions, |index, local| {
                        local.reset(base, remaining);
                        text::scan(
                            schema,
                            ScanBatch { batch, views },
                            mapped,
                            partition(rows, active, index),
                            local,
                        )
                    })?;
                for local in partitions {
                    self.total.merge(local)?;
                }
            }
            self.effective_workers = self.effective_workers.max(active as u8);
        }
        self.scan_predicates(batch, views, mapped, base)?;
        self.total.rows_examined = final_rows;
        self.failed = false;
        Ok(())
    }

    fn scan_predicates(
        &mut self,
        batch: &RecordBatch,
        views: &ViewBuffers,
        mapped: &[Option<crate::PrimitiveType>],
        row_base: u64,
    ) -> Result<(), CoreError> {
        let Some(plan) = self.schema.predicates() else {
            return Ok(());
        };
        let scope = plan.row();
        for index in 0..batch.num_rows() {
            let row = crate::predicate::arrow::Row {
                columns: batch.columns(),
                views,
                schema: self.schema,
                index,
                mapped,
            };
            self.predicate_operands.reset(scope);
            scope.evaluate(
                |op, a, b| row.compare(&mut self.predicate_operands, scope, op, a, b),
                |id, code| {
                    self.total.add_errors(1)?;
                    if let Some(summary) = &mut self.total.summary {
                        summary.add(None, code, 1)?;
                    }
                    if self.predicate_samples.len() < self.total.sample_limit {
                        self.predicate_samples.push(crate::ErrorSample {
                            row: row_base + index as u64,
                            field_index: u32::MAX,
                            code,
                            reserved: [0, id + 1, 0],
                        });
                    }
                    Ok(())
                },
            )?;
        }
        Ok(())
    }

    #[doc(hidden)]
    pub fn has_findings(&self) -> bool {
        self.total.error_count != 0
    }

    #[doc(hidden)]
    pub fn account_text_workspace(&mut self, bytes: usize, budget: usize) -> Result<(), CoreError> {
        self.plan.field_view_bytes = self
            .plan
            .field_view_bytes
            .checked_add(bytes)
            .ok_or(CoreError::WorkspaceOverflow)?;
        self.plan.required_bytes = self
            .plan
            .required_bytes
            .checked_add(bytes)
            .ok_or(CoreError::WorkspaceOverflow)?;
        self.plan.check_budget(budget)?;
        Ok(())
    }

    pub fn finish(mut self) -> Result<ValidationReport, CoreError> {
        self.check_active()?;
        merge_predicate_samples(
            &mut self.total.samples,
            &self.predicate_samples,
            self.total.sample_limit,
        );
        // Join before presenting any result, including on the single-batch path.
        drop(self.executor);
        Ok(ValidationReport {
            rows_examined: self.total.rows_examined,
            error_count: self.total.error_count,
            samples: self.total.samples,
            summary: self.total.summary,
            backends: self.total.backends,
            effective_workers: usize::from(self.effective_workers),
            plan: self.plan,
        })
    }
}

/// Merge the two ordered prefixes in the existing cell sample reservation.
fn merge_predicate_samples(
    cells: &mut Vec<crate::ErrorSample>,
    rules: &[crate::ErrorSample],
    cap: usize,
) {
    if rules.is_empty() {
        return;
    }
    let mut cell = 0;
    let mut rule = 0;
    for _ in 0..cap {
        match (cells.get(cell), rules.get(rule)) {
            (Some(a), Some(b)) if a.row < b.row => cell += 1,
            (_, Some(_)) => rule += 1,
            (Some(_), None) => cell += 1,
            (None, None) => break,
        }
    }
    cells.resize(cell + rule, rules[0]);
    for destination in (0..cell + rule).rev() {
        if cell != 0 && (rule == 0 || cells[cell - 1].row >= rules[rule - 1].row) {
            cell -= 1;
            cells[destination] = cells[cell];
        } else {
            rule -= 1;
            cells[destination] = rules[rule];
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{Bound, BoundValue, ErrorCode, ErrorSample, FieldRules, FieldSpec, PrimitiveType};
    use arrow_array::{ArrayRef, UInt8Array, UInt64Array};
    use arrow_schema::{DataType, Field, Schema};
    use std::sync::{Arc, mpsc};
    use std::time::Duration;

    #[test]
    fn predicate_counts_fail_closed_on_overflow() {
        let mut schema = two_field_schema();
        let plan = crate::predicate::Plan::compile(
            &schema,
            None,
            vec![(
                "strictly_less",
                Vec::new(),
                false,
                vec![(2, 0, vec!["a"], vec!["b"])],
            )],
        )
        .unwrap();
        schema.set_predicates(plan);
        let (mut execution, _) = ArrowExecution::try_new(&schema, 1, 1, true, usize::MAX).unwrap();
        let batch = RecordBatch::try_new(
            schema.arrow_import_schema(),
            vec![
                Arc::new(UInt64Array::from(vec![2])),
                Arc::new(UInt64Array::from(vec![1])),
            ],
        )
        .unwrap();
        execution.total.error_count = u64::MAX;
        assert!(matches!(
            execution.add_batch(&batch),
            Err(CoreError::CountOverflow(_))
        ));
        assert!(execution.finish().is_err());
    }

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
    fn imported_ticks_use_the_same_work_policy_as_the_scan() {
        use crate::exact::ExactRules;
        use arrow_array::FixedSizeBinaryArray;

        let primitive = CompiledSchema::new(vec![FieldSpec {
            name: "time".into(),
            primitive: PrimitiveType::Int32,
            nullable: false,
            lower: None,
            upper: None,
            rules: FieldRules::default(),
        }])
        .unwrap();
        assert_eq!(primitive.arrow_schema(), primitive.arrow_import_schema());

        let rows = 1_100_000;
        for lower in [None, Some("0".to_owned())] {
            let unrestricted = lower.is_none();
            let rules = ExactRules::new(
                "tsn:UTC".to_owned(),
                Some((lower, None, None, None, None, Vec::new())),
                None,
            )
            .unwrap();
            let schema = primitive
                .clone()
                .with_exact_rules(vec![Some(Box::new(rules))])
                .unwrap();
            let values = FixedSizeBinaryArray::try_from_iter(std::iter::repeat_n(
                (-1i64).to_ne_bytes(),
                rows,
            ))
            .unwrap();
            let batch =
                RecordBatch::try_new(schema.arrow_import_schema(), vec![Arc::new(values)]).unwrap();
            let (mut native, _) = ArrowExecution::try_new(&schema, 0, 1, false, 1 << 20).unwrap();
            assert!(matches!(
                native.add_batch(&batch),
                Err(CoreError::BatchSchema(_))
            ));

            for summarize in [false, true] {
                let (mut execution, _) =
                    ArrowExecution::try_new(&schema, 1, 8, summarize, 1 << 20).unwrap();
                // Exercise the partition policy even on runners with a single CPU.
                execution.max_workers = 8;
                execution.add_imported_batch(&batch).unwrap();
                let report = execution.finish().unwrap();
                assert_eq!(report.rows_examined, rows as u64);
                assert_eq!(
                    report.effective_workers,
                    if unrestricted && !summarize { 1 } else { 2 }
                );
                if unrestricted {
                    assert_eq!(report.error_count, 0);
                    assert!(report.samples.is_empty());
                } else {
                    assert_eq!(report.error_count, rows as u64);
                    assert_eq!(report.samples[0].code, ErrorCode::LowerBound);
                }
            }
        }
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
        let plan = WorkspacePlan::for_arrow_schema(&schema, cap, 1, false).unwrap();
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
        let estimate = WorkspacePlan::for_arrow_schema(&schema, 3, 4, true).unwrap();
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
                + crate::exact::SCHEMA_PREFLIGHT_BYTES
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
            assert_eq!(usize::from(execution.effective_workers), workers.min(2));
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
