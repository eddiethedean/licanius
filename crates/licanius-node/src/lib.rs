//! Synchronous Node-API boundary. Input byte views remain borrowed only
//! during a native read. Records use bounded, private snapshots.
#![deny(unsafe_code)]

mod binding;
mod contract;
mod declaration;
mod error;
mod ipc;
mod json;
mod json_data;
mod records;
mod report;
mod row;

use licanius_core::{
    ArrowExecution, CoreError, WorkspacePlan, dataset, exact::SCHEMA_PREFLIGHT_BYTES, nested_arrow,
};
use napi::{
    Env,
    bindgen_prelude::{ArrayBuffer, FnArgs, Function, Unknown},
};
use napi_derive::napi;
use std::panic::{AssertUnwindSafe, catch_unwind};

use binding::Binding;
use contract::Contract;
use error::{Result, fail, input, reserve};
use ipc::Stream;
use report::{Issue, Report};
use row::{RowOptions, RowValidationOptions};

#[napi(object, object_to_js = false)]
pub struct LoadOptions {
    pub max_artifact_bytes: f64,
    pub max_depth: f64,
    pub max_fields: f64,
    pub max_metadata_bytes: f64,
    pub max_workspace_bytes: f64,
}

pub(crate) struct ContractLimits {
    artifact: usize,
    depth: usize,
    fields: usize,
    metadata: usize,
    workspace: usize,
}

#[napi(object, object_to_js = false)]
pub struct ValidationOptions {
    pub max_errors: f64,
    pub memory_budget_bytes: f64,
    pub max_ipc_bytes: f64,
    pub max_batches: f64,
    pub summarize: bool,
}

#[derive(Clone, Copy)]
pub(crate) struct Options {
    max_errors: usize,
    memory_budget: usize,
    max_ipc_bytes: usize,
    max_batches: usize,
    summarize: bool,
}

fn size(value: f64) -> Result<usize> {
    if !(0.0..=9_007_199_254_740_991.0).contains(&value)
        || value.fract() != 0.0
        || value > usize::MAX as f64
    {
        return Err(fail(
            "invalid_options",
            "options require nonnegative safe integers in the native size domain",
        ));
    }
    Ok(value as usize)
}

impl TryFrom<ValidationOptions> for Options {
    type Error = error::Failure;
    fn try_from(options: ValidationOptions) -> Result<Self> {
        let max_errors = size(options.max_errors)?;
        if max_errors >= u32::MAX as usize {
            return Err(fail(
                "invalid_options",
                "maxErrors exceeds the native report limit",
            ));
        }
        Ok(Self {
            max_errors,
            memory_budget: size(options.memory_budget_bytes)?,
            max_ipc_bytes: size(options.max_ipc_bytes)?,
            max_batches: size(options.max_batches)?,
            summarize: options.summarize,
        })
    }
}

fn view(buffer: &[u8], offset: f64, length: f64) -> Result<&[u8]> {
    let offset = size(offset)?;
    let length = size(length)?;
    buffer
        .get(offset..)
        .and_then(|bytes| bytes.get(..length))
        .ok_or_else(|| input("invalid input byte view"))
}

#[napi]
pub struct NativeContract(Contract);

#[napi]
pub fn load_native(
    options: LoadOptions,
    offset: f64,
    length: f64,
    buffer: ArrayBuffer<'_>,
) -> napi::Result<NativeContract> {
    let limits = ContractLimits {
        artifact: size(options.max_artifact_bytes)?,
        depth: size(options.max_depth)?,
        fields: size(options.max_fields)?,
        metadata: size(options.max_metadata_bytes)?,
        workspace: size(options.max_workspace_bytes)?,
    };
    Ok(NativeContract(contract::load(
        view(&buffer, offset, length)?,
        &limits,
    )?))
}

#[napi]
impl NativeContract {
    #[napi(getter)]
    pub fn model_name(&self) -> &str {
        &self.0.model_name
    }

    #[napi]
    pub fn preflight(
        &self,
        options: ValidationOptions,
        table: bool,
    ) -> napi::Result<Option<Report>> {
        let options = Options::try_from(options)?;
        let unsupported = self
            .0
            .unsupported
            .as_ref()
            .or_else(|| table.then_some(self.0.table_unsupported.as_ref()).flatten());
        if let Some(reason) = unsupported {
            return Ok(Some(Report::unsupported(reason)));
        }
        reservation(&self.0, options)?;
        Ok(None)
    }

    #[napi]
    pub fn preflight_rows(
        &self,
        options: RowValidationOptions,
        json: bool,
    ) -> napi::Result<Option<Report>> {
        RowOptions::try_from(options)?;
        Ok(row::unsupported(&self.0, json).map(Report::unsupported))
    }

    #[napi]
    pub fn record_keys(&self) -> Option<Vec<&str>> {
        records::batch_keys(&self.0)
    }

    #[napi]
    pub fn trusted_fields(&self) -> Option<Vec<records::TrustedField>> {
        records::trusted_fields(&self.0)
    }

    #[napi]
    pub fn validate_records<'env>(
        &self,
        env: Env,
        options: RowValidationOptions,
        length: u32,
        trusted: bool,
        snapshot: Function<'env, FnArgs<(u32, bool)>, Unknown<'env>>,
    ) -> napi::Result<Report> {
        let options = RowOptions::try_from(options)?;
        if let Some(reason) = row::unsupported(&self.0, false) {
            return Ok(Report::unsupported(reason));
        }
        records::validate(&self.0, &options, env, length, trusted, snapshot)
    }

    #[napi]
    pub fn validate_json(
        &self,
        options: RowValidationOptions,
        max_json_bytes: f64,
        offset: f64,
        length: f64,
        buffer: ArrayBuffer<'_>,
    ) -> napi::Result<Report> {
        let options = RowOptions::try_from(options)?;
        if let Some(reason) = row::unsupported(&self.0, true) {
            return Ok(Report::unsupported(reason));
        }
        let limit = size(max_json_bytes)?;
        let input = view(&buffer, offset, length)?;
        if input.len() > limit {
            return Err(error::limit("maxJsonBytes", limit).into());
        }
        json_data::validate(&self.0, &options, input).map_err(Into::into)
    }

    #[napi]
    pub fn validate_ipc(
        &self,
        options: ValidationOptions,
        offset: f64,
        length: f64,
        buffer: ArrayBuffer<'_>,
    ) -> napi::Result<Report> {
        let options = Options::try_from(options)?;
        if let Some(reason) = &self.0.unsupported {
            return Ok(Report::unsupported(reason));
        }
        // The N-API ArrayBuffer conversion rejects SharedArrayBuffer. All
        // JS values are converted before the synchronous read, with the
        // buffer argument last. The borrow cannot outlive this call.
        let bytes = view(&buffer, offset, length)?;
        catch_unwind(AssertUnwindSafe(|| validate(&self.0, options, bytes)))
            .map_err(|_| input("IPC decoder rejected the stream"))?
            .map_err(Into::into)
    }
}

fn reservation(contract: &Contract, options: Options) -> Result<(usize, usize)> {
    let schema = &contract.schema;
    let roots = contract.bindings.fields.len();
    let scan = match &contract.nested {
        Some(_) => {
            nested_arrow::estimate_workspace(
                schema,
                roots,
                SCHEMA_PREFLIGHT_BYTES,
                options.max_errors,
                options.summarize,
            )?
            .required_bytes
        }
        None => {
            WorkspacePlan::for_arrow_schema(schema, options.max_errors, 1, options.summarize)?
                .required_bytes
        }
    };
    let dataset = schema
        .dataset()
        .map(|plan| plan.capacity(roots, options.max_errors, options.summarize))
        .transpose()?
        .map_or(0, |capacity| capacity.total);
    // Bounded native-to-JS issue staging, including path and display text.
    // JS objects and backing strings become caller-owned report allocations.
    let render = options
        .max_errors
        .checked_mul(1536)
        .ok_or(CoreError::WorkspaceOverflow)?;
    let total = scan
        .checked_add(dataset)
        .and_then(|n| n.checked_add(render))
        .ok_or(CoreError::WorkspaceOverflow)?;
    reserve(total, options.memory_budget)?;
    Ok((scan, total))
}

enum Execution<'a> {
    Flat(Box<ArrowExecution<'a>>),
    Nested(nested_arrow::Workspace),
}

fn validate(contract: &Contract, options: Options, input: &[u8]) -> Result<Report> {
    let (scan, mut total) = reservation(contract, options)?;
    let mut execution = if contract.nested.is_some() {
        Execution::Nested(nested_arrow::Workspace::new(
            &contract.schema,
            contract.bindings.fields.len(),
            options.max_errors,
            options.summarize,
            scan,
            options.max_errors,
            SCHEMA_PREFLIGHT_BYTES,
        )?)
    } else {
        let (execution, _) = ArrowExecution::try_new(
            &contract.schema,
            options.max_errors,
            1,
            options.summarize,
            scan,
        )?;
        total = total
            .checked_add(execution.plan().required_bytes.saturating_sub(scan))
            .ok_or(CoreError::WorkspaceOverflow)?;
        Execution::Flat(Box::new(execution))
    };
    reserve(total, options.memory_budget)?;
    let mut stream = Stream::open(input, options, total)?;
    let source = stream.source_schema();
    let binding = Binding::new(contract, source.fields());
    let comparison = binding.compare(options, total, stream.metadata_bytes)?;
    stream.peak_managed_bytes = stream.peak_managed_bytes.max(
        total
            .checked_add(stream.metadata_bytes)
            .and_then(|n| n.checked_add(comparison.managed_bytes))
            .ok_or(CoreError::WorkspaceOverflow)?,
    );
    if comparison.issue_count != 0 {
        stream.finish_metadata()?;
        let mut report =
            Report::metadata(contract, comparison, options, stream.peak_managed_bytes)?;
        report.copied_ipc_bytes = input.len() as f64;
        return Ok(report);
    }
    drop(comparison);
    let dataset_plan = contract.schema.dataset();
    let mut dataset = dataset_plan
        .map(|plan| {
            dataset::Workspace::new(
                plan,
                contract.bindings.fields.len(),
                options.max_errors,
                options.summarize,
            )
        })
        .transpose()?;
    while let Some(batch) = stream.next_batch(total, binding.projection())? {
        let batch = binding.project(&batch)?;
        if let (Some(dataset), Some(plan)) = (&mut dataset, dataset_plan) {
            dataset.scan(plan, &contract.schema, &batch, &mut || true)?;
        }
        match &mut execution {
            Execution::Flat(execution) => execution.add_imported_batch(&batch)?,
            Execution::Nested(workspace) => nested_arrow::scan_batch(
                &batch,
                &contract.schema,
                contract.nested.as_ref().unwrap().root(),
                workspace,
                &mut || true,
            )?,
        }
    }
    if let (Some(dataset), Some(plan)) = (&mut dataset, dataset_plan) {
        dataset.finish(plan)?;
    }
    let extra_count = dataset.as_ref().map_or(0, |data| data.error_count);
    let count = |ordinary: u64| {
        ordinary
            .checked_add(extra_count)
            .ok_or(CoreError::CountOverflow("combined count overflow"))
    };
    let managed = stream.peak_managed_bytes;
    let mut result = match execution {
        Execution::Flat(execution) => {
            let report = execution.finish()?;
            let mut output = Report::data(
                report.rows_examined,
                count(report.error_count)?,
                options.summarize,
                managed,
            );
            if let Some(summary) = report.summary.as_ref() {
                output.failure_summary = Some(report::summary(
                    contract,
                    summary
                        .entries()
                        .chain(
                            dataset
                                .as_ref()
                                .and_then(|data| data.counts.as_ref())
                                .into_iter()
                                .flat_map(|summary| summary.entries()),
                        )
                        .map(|(field, code, count)| (field, code.as_str(), count)),
                )?);
            }
            for sample in report.samples {
                let rule = sample.rule();
                let mut issue = Issue::new(
                    contract,
                    Some(sample.row),
                    rule.is_none().then_some(sample.field_index),
                    sample.code.as_str(),
                    if rule.is_some() { "row" } else { "field" },
                );
                issue.component = sample.component().map(|value| value.as_str().to_owned());
                issue.rule_id =
                    rule.map(|id| contract.schema.predicates().unwrap().id(id).to_owned());
                output.errors.push(issue);
            }
            output
        }
        Execution::Nested(workspace) => {
            let mut output = Report::data(
                workspace.rows_examined,
                count(workspace.error_count)?,
                options.summarize,
                managed,
            );
            if let Some(summary) = workspace.counts.as_ref() {
                output.failure_summary = Some(report::summary(
                    contract,
                    summary
                        .entries()
                        .chain(
                            dataset
                                .as_ref()
                                .and_then(|data| data.counts.as_ref())
                                .into_iter()
                                .flat_map(|summary| summary.entries()),
                        )
                        .map(|(field, code, count)| (field, code.as_str(), count)),
                )?);
            }
            let tree = contract.nested.as_ref().unwrap();
            for sample in workspace.issues {
                let scope = match (sample.field_index, sample.rule) {
                    (None, _) => "row",
                    (Some(_), None) => "field",
                    (Some(_), Some(_)) => "item",
                };
                let mut issue = Issue::new(
                    contract,
                    Some(sample.row),
                    sample.field_index,
                    sample.code.as_str(),
                    scope,
                );
                issue.nested(tree, sample.path());
                issue.component = sample.component.map(|value| value.as_str().to_owned());
                issue.rule_id = sample
                    .rule
                    .map(|id| contract.schema.predicates().unwrap().id(id).to_owned());
                output.errors.push(issue);
            }
            output
        }
    };
    if let Some(dataset) = &dataset {
        result.errors = report::merge_dataset(contract, result.errors, dataset, options.max_errors);
    }
    result.copied_ipc_bytes = input.len() as f64;
    result.alignment_copy_upper_bound_bytes = stream.alignment_copy_bytes as f64;
    result.decoder_peak_upper_bound_bytes = stream.peak_decoder_bytes as f64;
    Ok(result)
}
