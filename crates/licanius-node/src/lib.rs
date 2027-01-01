//! Synchronous Node-API boundary. Input byte views remain borrowed only
//! during a native read. Records use bounded, private snapshots.
#![deny(unsafe_code)]

mod binding;
mod buffers;
mod contract;
mod csv;
pub use csv::{CsvGuess, sniff_csv};
mod declaration;
mod error;
mod extensions;
mod ipc;
mod json;
mod json_data;
mod output;
mod records;
mod report;
mod row;
mod trusted;

use licanius_core::{
    ArrowExecution, CoreError, WorkspacePlan, dataset, exact::SCHEMA_PREFLIGHT_BYTES, nested_arrow,
};
use napi::{
    Env,
    bindgen_prelude::{ArrayBuffer, FnArgs, Function, Unknown},
};
use napi_derive::napi;
use std::{
    panic::{AssertUnwindSafe, catch_unwind},
    sync::Arc,
};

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
    pub workers: f64,
    pub text_layouts: Option<Vec<u32>>,
    pub mapped_sources: Option<bool>,
    pub output_limit: Option<f64>,
    pub alias_output: Option<bool>,
    pub metadata_only: Option<bool>,
    pub max_errors: f64,
    pub memory_budget_bytes: f64,
    pub max_ipc_bytes: f64,
    pub max_batches: f64,
    pub max_logical_visits: Option<f64>,
    pub summarize: bool,
}

#[derive(Clone, Copy)]
pub(crate) struct Options {
    workers: usize,
    max_errors: usize,
    memory_budget: usize,
    max_ipc_bytes: usize,
    max_batches: usize,
    max_logical_visits: Option<usize>,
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
        let workers = size(options.workers)?;
        if !(1..=64).contains(&workers) {
            return Err(fail("invalid_options", "workers must be between 1 and 64"));
        }
        let max_errors = size(options.max_errors)?;
        if max_errors >= u32::MAX as usize {
            return Err(fail(
                "invalid_options",
                "maxErrors exceeds the native report limit",
            ));
        }
        Ok(Self {
            workers,
            max_errors,
            memory_budget: size(options.memory_budget_bytes)?,
            max_ipc_bytes: size(options.max_ipc_bytes)?,
            max_batches: size(options.max_batches)?,
            max_logical_visits: options.max_logical_visits.map(size).transpose()?,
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
pub struct NativeContract(Arc<Contract>);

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
    Ok(NativeContract(Arc::new(contract::load(
        view(&buffer, offset, length)?,
        &limits,
    )?)))
}

#[napi]
impl NativeContract {
    #[napi]
    pub fn metadata_issue(&self, index: Option<u32>, code: String) -> napi::Result<report::Issue> {
        if index.is_some_and(|i| i as usize >= self.0.bindings.fields.len()) {
            return Err(input("invalid metadata field index").into());
        }
        Ok(report::Issue::new(&self.0, None, index, &code, "schema"))
    }

    #[napi]
    pub fn export_contract(&self) -> napi::bindgen_prelude::Buffer {
        self.0.artifact.clone().into()
    }

    #[napi]
    pub fn estimate_rows(&self, options: RowValidationOptions, json: bool) -> napi::Result<f64> {
        let options = RowOptions::try_from(options)?;
        let workspace = if json {
            let (strings, keys, frames) =
                licanius_engine::json_reader::ReaderWorkspace::planned_bytes()
                    .ok_or_else(|| error::Failure::from(CoreError::WorkspaceOverflow))?;
            strings + keys + frames
        } else {
            records::workspace(&self.0)
        };
        Ok(row::Scan::estimate(&self.0, &options, workspace)?.0 as f64)
    }

    #[napi]
    pub fn exact_value(&self, index: u32, token: String) -> napi::Result<Vec<String>> {
        use licanius_core::text_conversion::{RichValue, parse_rich};
        let rules = self
            .0
            .schema
            .exact_rules(index as usize)
            .ok_or_else(|| fail("execution", "missing exact field"))?;
        let value = match parse_rich(&token, rules, true)
            .map_err(|_| fail("execution", "invalid checked token"))?
        {
            RichValue::Date(v) => v.to_string(),
            RichValue::Timestamp { ticks, .. } => ticks.to_string(),
            RichValue::Decimal { coefficient, .. } => coefficient.to_string(),
        };
        Ok(vec![rules.format().to_owned(), value])
    }

    #[napi(getter)]
    pub fn model_name(&self) -> &str {
        &self.0.model_name
    }

    #[napi]
    pub fn direct_table(&self) -> bool {
        self.0.direct_table
    }

    #[napi]
    pub fn preflight(
        &self,
        options: ValidationOptions,
        table: bool,
        buffers: Option<bool>,
    ) -> napi::Result<Option<Report>> {
        let layouts = selection(&self.0, &options)?;
        let normalize = options.output_limit.is_some();
        let mapped = options.mapped_sources.unwrap_or(false);
        let options = Options::try_from(options)?;
        if mapped
            && !normalize
            && let Some(reason) = &self.0.text_unsupported
        {
            return Ok(Some(Report::unsupported(reason)));
        }
        if let Some(reason) = blocked(&self.0, &layouts, normalize) {
            return Ok(Some(reason));
        }
        if table
            && let Some(i) = layouts
                .iter()
                .position(|v| *v == Some(PrimitiveType::Utf8View))
        {
            return Ok(Some(Report::unsupported(&contract::Unsupported {
                feature: "arrow_js_layout",
                path: vec![self.0.bindings.fields[i].name.clone()],
            })));
        }
        let unsupported = self.0.unsupported.as_ref().or_else(|| {
            if buffers == Some(true) {
                None
            } else if table {
                self.0
                    .ambiguous
                    .as_ref()
                    .or(self.0.table_unsupported.as_ref())
            } else {
                self.0.ipc_only.as_ref().or(self.0.ambiguous.as_ref())
            }
        });
        if let Some(reason) = unsupported {
            return Ok(Some(Report::unsupported(reason)));
        }
        reservation(&self.0, options, &layouts)?;
        Ok(None)
    }

    #[napi]
    pub fn preflight_rows(
        &self,
        options: RowValidationOptions,
        json: bool,
    ) -> napi::Result<Option<Report>> {
        let summarize = options.summarize;
        RowOptions::try_from(options)?;
        if let Some(reason) = &self.0.host.embedded {
            if json {
                return Ok(Some(Report::unsupported(reason)));
            }
            if summarize {
                return Ok(Some(Report::unsupported(&contract::Unsupported {
                    feature: "embedded_summary",
                    path: vec![],
                })));
            }
        }
        Ok(row::unsupported(&self.0, json).map(Report::unsupported))
    }

    #[napi]
    pub fn embedded(&self) -> bool {
        self.0.host.embedded.is_some()
    }

    #[napi]
    pub fn record_keys(&self) -> Option<Vec<&str>> {
        records::batch_keys(&self.0)
    }

    #[napi]
    pub fn trusted_plan(&self) -> Option<&str> {
        self.0.host.trusted.as_deref()
    }

    #[napi]
    pub fn validate_records<'env>(
        &self,
        env: Env,
        options: RowValidationOptions,
        length: Option<u32>,
        trusted: bool,
        snapshot: Function<'env, FnArgs<(u32, bool, bool)>, Unknown<'env>>,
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
    pub fn validate_buffers(
        &self,
        options: ValidationOptions,
        descriptor: String,
        views: Vec<napi::bindgen_prelude::Uint8Array>,
    ) -> napi::Result<Report> {
        let metadata = options.metadata_only.unwrap_or(false);
        let layouts = selection(&self.0, &options)?;
        let options = Options::try_from(options)?;
        let (_, base) = reservation(&self.0, options, &layouts)?;
        catch_unwind(AssertUnwindSafe(|| {
            let source = buffers::Direct::new(descriptor, views, options, base)?;
            let bytes = source.bytes;
            let mut report = validate(&self.0, options, &[], &layouts, metadata, Some(source))?;
            report.borrowed_buffer_bytes = Some(bytes as f64);
            report.copied_buffer_bytes = Some(if report.stage.as_deref() == Some("data") {
                bytes as f64
            } else {
                0.0
            });
            Ok::<_, error::Failure>(report)
        }))
        .unwrap_or_else(|_| Err(input("invalid buffer descriptor")))
        .map_err(|mut error| {
            // Schema and storage checks are shared with the IPC decoder.
            if error.code == "invalid_ipc" {
                error.code = "invalid_buffers";
            }
            napi::Error::from(error)
        })
    }

    #[napi]
    pub fn validate_ipc(
        &self,
        options: ValidationOptions,
        offset: f64,
        length: f64,
        buffer: ArrayBuffer<'_>,
    ) -> napi::Result<Report> {
        let layouts = selection(&self.0, &options)?;
        let ceiling = options.output_limit.map(size).transpose()?;
        let alias = options.alias_output.unwrap_or(false);
        let metadata = options.metadata_only.unwrap_or(false);
        let options = Options::try_from(options)?;
        if let Some(reason) = blocked(&self.0, &layouts, ceiling.is_some()) {
            return Ok(reason);
        }
        if let Some(reason) = self
            .0
            .unsupported
            .as_ref()
            .or(self.0.ipc_only.as_ref())
            .or(self.0.ambiguous.as_ref())
        {
            return Ok(Report::unsupported(reason));
        }
        // The N-API ArrayBuffer conversion rejects SharedArrayBuffer. All
        // JS values are converted before the synchronous read, with the
        // buffer argument last. The borrow cannot outlive this call.
        let bytes = view(&buffer, offset, length)?;
        catch_unwind(AssertUnwindSafe(|| {
            let mut report = validate(&self.0, options, bytes, &layouts, metadata, None)?;
            if let Some(limit) = ceiling.filter(|_| {
                !metadata
                    && report
                        .error_count
                        .as_ref()
                        .is_some_and(|n| n.get_u64().1 == 0)
            }) {
                report.copied_ipc_bytes += bytes.len() as f64;
                report.output =
                    Some(output::encode(&self.0, options, bytes, &layouts, limit, alias)?.into());
            }
            Ok::<_, error::Failure>(report)
        }))
        .map_err(|_| input("IPC decoder rejected the stream"))?
        .map_err(Into::into)
    }
}

use licanius_core::PrimitiveType;
type Layouts = [Option<PrimitiveType>];

fn selection(
    contract: &Contract,
    options: &ValidationOptions,
) -> Result<Vec<Option<PrimitiveType>>> {
    let Some(values) = &options.text_layouts else {
        return Ok(Vec::new());
    };
    if values.len() != contract.bindings.fields.len() || values.iter().all(|&n| n == 0) {
        return Err(fail("invalid_options", "invalid text selection"));
    }
    values
        .iter()
        .map(|n| match n {
            0 => Ok(None),
            1 => Ok(Some(PrimitiveType::Utf8)),
            2 => Ok(Some(PrimitiveType::LargeUtf8)),
            3 => Ok(Some(PrimitiveType::Utf8View)),
            _ => Err(fail("invalid_options", "invalid text layout")),
        })
        .collect()
}
fn blocked(contract: &Contract, layouts: &Layouts, normalize: bool) -> Option<Report> {
    if normalize && let Some(reason) = &contract.output_unsupported {
        return Some(Report::unsupported(reason));
    }
    if layouts.is_empty() {
        return None;
    }
    let reject = |feature, path| Report::unsupported(&contract::Unsupported { feature, path });
    if contract.nested.is_some() || contract.schema.dataset().is_some() {
        return Some(reject("arrow_text_plan", Vec::new()));
    }
    layouts.iter().enumerate().find_map(|(i, kind)| {
        licanius_core::text_output::column_blocker(&contract.schema, i, kind.is_some())
            .map(|feature| reject(feature, vec![contract.bindings.fields[i].name.clone()]))
    })
}

fn reservation(contract: &Contract, options: Options, layouts: &Layouts) -> Result<(usize, usize)> {
    let schema = &contract.schema;
    let roots = contract.bindings.fields.len();
    let scan = match &contract.nested {
        Some(tree) => {
            nested_arrow::estimate_workspace(
                schema,
                roots,
                SCHEMA_PREFLIGHT_BYTES + tree.extension_scratch,
                options.max_errors,
                options.summarize,
            )?
            .required_bytes
        }
        None => {
            WorkspacePlan::for_arrow_schema(
                schema,
                options.max_errors,
                options.workers,
                options.summarize,
            )?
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
    let staging = layouts
        .iter()
        .enumerate()
        .try_fold(0usize, |bytes, (i, _)| {
            let zone = schema
                .exact_rules(i)
                .and_then(|r| r.layout().zone)
                .map_or(0, str::len);
            bytes
                .checked_add(
                    1024 + size_of::<Option<PrimitiveType>>()
                        + 4 * (schema.fields()[i].name.len() + zone),
                )
                .ok_or(CoreError::WorkspaceOverflow)
        })?;
    let total = scan
        .checked_add(staging)
        .ok_or(CoreError::WorkspaceOverflow)?
        .checked_add(dataset)
        .and_then(|n| n.checked_add(render))
        .ok_or(CoreError::WorkspaceOverflow)?;
    reserve(total, options.memory_budget)?;
    Ok((scan, total))
}

// Keep the small nested workspace on the stack without another heap reservation.
#[allow(clippy::large_enum_variant)]
enum Execution<'a> {
    Flat(Box<ArrowExecution<'a>>),
    Nested(nested_arrow::Workspace),
}

fn validate(
    contract: &Contract,
    options: Options,
    input: &[u8],
    layouts: &Layouts,
    metadata: bool,
    direct: Option<buffers::Direct>,
) -> Result<Report> {
    let (scan, mut total) = reservation(contract, options, layouts)?;
    let mut execution = if let Some(tree) = &contract.nested {
        Execution::Nested(nested_arrow::Workspace::new(
            &contract.schema,
            contract.bindings.fields.len(),
            options.max_errors,
            options.summarize,
            options.memory_budget,
            options.max_errors,
            SCHEMA_PREFLIGHT_BYTES + tree.extension_scratch,
        )?)
    } else {
        let (execution, _) = ArrowExecution::try_new(
            &contract.schema,
            options.max_errors,
            options.workers,
            options.summarize,
            scan,
        )?;
        total = total
            .checked_add(execution.plan().required_bytes.saturating_sub(scan))
            .ok_or(CoreError::WorkspaceOverflow)?;
        Execution::Flat(Box::new(execution))
    };
    reserve(total, options.memory_budget)?;
    let mut stream = match direct {
        Some(source) => Stream::direct(source, options, total),
        None => Stream::open(input, options, total)?,
    };
    let source = stream.source_schema();
    let mut binding = Binding::new(contract, source.fields());
    binding.map_text(layouts);
    let comparison = binding.compare(options, total, stream.metadata_bytes)?;
    stream.peak_managed_bytes = stream.peak_managed_bytes.max(
        total
            .checked_add(stream.metadata_bytes)
            .and_then(|n| n.checked_add(comparison.managed_bytes))
            .ok_or(CoreError::WorkspaceOverflow)?,
    );
    if metadata || comparison.issue_count != 0 {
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
    if let Execution::Nested(workspace) = &mut execution {
        workspace.set_visit_limit(
            contract.nested.as_ref().unwrap().root(),
            options.max_logical_visits,
        );
    }
    while let Some(mut raw) = stream.next_batch(total, binding.projection())? {
        let batch = binding.project(&raw)?;
        raw.views.bind(&batch)?;
        if let (Some(dataset), Some(plan)) = (&mut dataset, dataset_plan) {
            dataset.scan(plan, &contract.schema, &batch, &mut || true)?;
        }
        match &mut execution {
            Execution::Flat(execution) if !layouts.is_empty() => {
                execution.add_text_batch(&batch, &raw.views, layouts)?
            }
            Execution::Flat(execution) => execution.add_imported_views(&batch, &raw.views)?,
            Execution::Nested(workspace) => {
                let external = stream
                    .batch_managed_bytes
                    .checked_sub(scan)
                    .ok_or(CoreError::WorkspaceOverflow)?;
                workspace.begin_batch(0, external)?;
                nested_arrow::scan_batch(
                    &batch,
                    &raw.views,
                    &contract.schema,
                    contract.nested.as_ref().unwrap().root(),
                    workspace,
                    &mut || true,
                )?;
                stream.peak_managed_bytes = stream.peak_managed_bytes.max(workspace.peak_total());
            }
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
            output.effective_workers = report.effective_workers as u32;
            output.simd_backends = report
                .simd_backends()
                .iter()
                .map(|s| s.to_string())
                .collect();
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
