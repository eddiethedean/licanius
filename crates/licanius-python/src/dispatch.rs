//! Public native methods dispatch once to the source-specific adapter.
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyList};

use crate::errors::{
    NativeInvalidOptionError, NativeMemoryBudgetError, NativeUnsupportedInputError, invalid_option,
};
use crate::native_schema::{
    NativeDatasetRule, NativeFieldDeclaration, NativePredicate, NativeSchema,
    NativeStorageDeclaration,
};
use crate::rows::{self, RowInput, RowValidationConfig, RowWorkspaceLayout, RowWorkspaceMode};
use crate::{arrow, json, validate_count};

#[cfg(test)]
pub(crate) mod predicate_tests;

#[derive(Default)]
struct EstimateFields {
    required_bytes: usize,
    report_bytes: usize,
    field_view_bytes: usize,
    sample_bytes: usize,
    extra_sample_bytes: usize,
    conversion_bytes: usize,
    schema_bytes: usize,
    summary_bytes: usize,
    text_scratch_bytes: usize,
    exact_arithmetic_bytes: usize,
    predicate_bytes: usize,
    dataset_bytes: usize,
    effective_workers_upper_bound: usize,
    estimate: &'static str,
    route_fields: [Option<(&'static str, usize)>; 5],
}

impl EstimateFields {
    fn serial() -> Self {
        Self {
            effective_workers_upper_bound: 1,
            ..Self::default()
        }
    }
}

/// Assemble the stable flat native estimate dictionary at the Python boundary.
/// Each route supplies its own categories and capability-specific fields.
fn workspace_estimate_to_dict(
    py: Python<'_>,
    mode: &str,
    fields: EstimateFields,
) -> PyResult<Py<PyDict>> {
    let output = PyDict::new(py);
    output.set_item("required_bytes", fields.required_bytes)?;
    output.set_item("report_bytes", fields.report_bytes)?;
    output.set_item("field_view_bytes", fields.field_view_bytes)?;
    output.set_item("sample_bytes", fields.sample_bytes)?;
    output.set_item("extra_sample_bytes", fields.extra_sample_bytes)?;
    output.set_item("conversion_bytes", fields.conversion_bytes)?;
    output.set_item("schema_bytes", fields.schema_bytes)?;
    output.set_item("summary_bytes", fields.summary_bytes)?;
    output.set_item("text_scratch_bytes", fields.text_scratch_bytes)?;
    if fields.exact_arithmetic_bytes != 0 {
        output.set_item("exact_arithmetic_bytes", fields.exact_arithmetic_bytes)?;
    }
    output.set_item(
        "effective_workers_upper_bound",
        fields.effective_workers_upper_bound,
    )?;
    output.set_item("estimate", fields.estimate)?;
    if fields.predicate_bytes != 0 {
        output.set_item("predicate_bytes", fields.predicate_bytes)?;
    }
    if fields.dataset_bytes != 0 {
        output.set_item("dataset_bytes", fields.dataset_bytes)?;
    }
    for (name, value) in fields.route_fields.into_iter().flatten() {
        output.set_item(name, value)?;
    }
    output.set_item("mode", mode)?;
    Ok(output.into())
}

#[derive(Clone, Copy)]
struct RowRequest {
    max_errors: usize,
    memory_budget: usize,
    max_rows: Option<usize>,
    coerce: bool,
    summarize: bool,
}

enum WorkspaceRequest {
    Arrow { workers: usize, summarize: bool },
    Rows { output: bool, summarize: bool },
    Json { output: bool },
}

impl WorkspaceRequest {
    fn parse(mode: &str, workers: usize, summarize: bool) -> PyResult<Self> {
        if mode != "arrow" && workers != 1 {
            return Err(NativeInvalidOptionError::new_err(
                "row modes require workers=1",
            ));
        }
        match mode {
            "arrow" => Ok(Self::Arrow { workers, summarize }),
            "rows" | "rows_coerce" => Ok(Self::Rows {
                output: false,
                summarize,
            }),
            "rows_output" => Ok(Self::Rows {
                output: true,
                summarize,
            }),
            "json" | "json_coerce" | "json_output" if summarize => {
                Err(NativeInvalidOptionError::new_err(
                    "summarize is unavailable for JSON workspace modes",
                ))
            }
            "json" | "json_coerce" => Ok(Self::Json { output: false }),
            "json_output" => Ok(Self::Json { output: true }),
            _ => Err(NativeInvalidOptionError::new_err(
                "mode must be arrow, rows, rows_coerce, or rows_output",
            )),
        }
    }
}

#[pymethods]
impl NativeSchema {
    #[new]
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (fields, storage=None, scalar_rules=None, nested_tree=None, exact_rules=None, predicates=None, dataset_rules=None))]
    fn new(
        py: Python<'_>,
        fields: Vec<NativeFieldDeclaration>,
        storage: Option<Vec<NativeStorageDeclaration>>,
        scalar_rules: Option<&Bound<'_, PyList>>,
        nested_tree: Option<&Bound<'_, PyAny>>,
        exact_rules: Option<&Bound<'_, PyList>>,
        predicates: Option<Vec<NativePredicate<'_>>>,
        dataset_rules: Option<Vec<NativeDatasetRule<'_>>>,
    ) -> PyResult<Self> {
        Self::from_declarations(
            py,
            fields,
            storage,
            scalar_rules,
            nested_tree,
            exact_rules,
            predicates,
            dataset_rules,
        )
    }

    #[getter]
    fn prepared_scalar_bytes(&self) -> usize {
        self.schema.prepared_scalar_bytes()
    }

    #[getter]
    fn prepared_dataset_bytes(&self) -> usize {
        self.schema
            .dataset()
            .map_or(0, licanius_core::dataset::Plan::retained_bytes)
    }

    #[getter]
    fn prepared_predicate_bytes(&self) -> usize {
        self.schema
            .predicates()
            .map_or(0, licanius_core::predicate::Plan::retained_bytes)
            + self
                .flat_predicate_host
                .as_ref()
                .map_or(0, |host| host.flat_heap_bytes())
    }

    #[pyo3(signature = (max_errors=100, mode="arrow", workers=1, summarize=false, *, large_string_cache=false))]
    fn estimate_workspace(
        &self,
        max_errors: usize,
        mode: &str,
        workers: usize,
        summarize: bool,
        large_string_cache: bool,
    ) -> PyResult<Py<PyDict>> {
        validate_count(max_errors)?;
        let nested = self.nested.as_ref().map(|nested| &nested.logical);
        if mode != "arrow" && self.schema.dataset().is_some() {
            return Err(NativeInvalidOptionError::new_err(
                "dataset rules require Arrow workspace mode",
            ));
        }
        if !(1..=64).contains(&workers) {
            return Err(NativeInvalidOptionError::new_err(
                "workers must be between 1 and 64",
            ));
        }
        let request = WorkspaceRequest::parse(mode, workers, summarize)?;
        if large_string_cache
            && !(nested.is_some() && matches!(request, WorkspaceRequest::Json { output: true }))
        {
            return Err(json::large_string_cache_unavailable());
        }
        let mut fields = match request {
            WorkspaceRequest::Json { output } => {
                self.require_json_schema(output || mode == "json_coerce")?;
                let plan = json::estimate_workspace(
                    &self.schema,
                    self.host_tree().map(|nested| &nested.logical),
                    max_errors,
                    output,
                    large_string_cache,
                )?;
                let required_bytes = plan.total().ok_or_else(|| {
                    NativeMemoryBudgetError::new_err("managed JSON workspace size overflow")
                })?;
                EstimateFields {
                    required_bytes,
                    report_bytes: plan.report,
                    field_view_bytes: plan.field_view,
                    sample_bytes: plan.sample,
                    extra_sample_bytes: plan.extra_samples,
                    conversion_bytes: plan.conversion,
                    text_scratch_bytes: plan.text_scratch,
                    estimate: "exact_for_reserved_json_vectors",
                    predicate_bytes: plan.predicate_bytes,
                    route_fields: [
                        Some(("json_string_scratch_bytes", plan.json_string)),
                        Some(("json_duplicate_key_bytes", plan.json_keys)),
                        Some(("json_parser_state_bytes", plan.json_state)),
                        Some(("nested_path_bytes", plan.nested_path_bytes)),
                        Some(("json_member_span_bytes", plan.member_span_bytes)),
                    ],
                    ..EstimateFields::serial()
                }
            }
            WorkspaceRequest::Arrow { workers, summarize } => {
                if let Some(nested) = nested {
                    let plan = arrow::estimate_nested_workspace(
                        &self.schema,
                        nested,
                        max_errors,
                        summarize,
                    )?;
                    EstimateFields {
                        required_bytes: plan.required_bytes,
                        report_bytes: plan.report_bytes,
                        sample_bytes: plan.sample_bytes,
                        schema_bytes: plan.schema_bytes,
                        summary_bytes: plan.summary_bytes,
                        text_scratch_bytes: plan.text_bytes,
                        exact_arithmetic_bytes: licanius_core::exact::arithmetic_bytes(
                            &self.schema,
                        ),
                        estimate: "exact_for_nested_serial_traversal",
                        predicate_bytes: plan.predicate_bytes,
                        route_fields: [
                            Some(("nested_path_bytes", plan.path_bytes)),
                            None,
                            None,
                            None,
                            None,
                        ],
                        ..EstimateFields::serial()
                    }
                } else {
                    let plan = licanius_core::WorkspacePlan::with_deferred_schema_issues(
                        &self.schema,
                        max_errors,
                        if self.schema.dataset().is_some() {
                            1
                        } else {
                            workers
                        },
                        summarize,
                    )
                    .map_err(invalid_option)?;
                    EstimateFields {
                        required_bytes: plan.required_bytes,
                        report_bytes: plan.report_bytes,
                        field_view_bytes: plan.field_view_bytes,
                        sample_bytes: plan.sample_bytes,
                        schema_bytes: plan.schema_bytes,
                        summary_bytes: plan.summary_bytes,
                        text_scratch_bytes: plan.pattern_bytes,
                        exact_arithmetic_bytes: plan.exact_arithmetic_bytes,
                        effective_workers_upper_bound: plan.effective_workers_upper_bound,
                        estimate: if plan.effective_workers_upper_bound > 1 {
                            "conservative_for_requested_workers"
                        } else {
                            "exact_for_matching_declared_schemas"
                        },
                        route_fields: [
                            Some(("report_fill_bytes", plan.report_fill_bytes)),
                            Some(("dictionary_cache_bytes", plan.dictionary_cache_bytes)),
                            Some(("partition_bytes", plan.partition_bytes)),
                            Some(("scheduler_bytes", plan.scheduler_bytes)),
                            Some(("predicate_bytes", plan.predicate_bytes)),
                        ],
                        ..EstimateFields::serial()
                    }
                }
            }
            WorkspaceRequest::Rows { output, summarize } => {
                self.row_schema.require_supported_rows()?;
                if let Some(nested) = self.host_tree().map(|tree| &tree.logical) {
                    let plan = rows::nested::NestedRows(nested).estimate_workspace(
                        &self.schema,
                        max_errors,
                        summarize,
                    )?;
                    EstimateFields {
                        required_bytes: plan.required_bytes,
                        report_bytes: plan.report_bytes,
                        field_view_bytes: plan.field_slot_bytes,
                        sample_bytes: plan.sample_bytes,
                        extra_sample_bytes: plan.extra_sample_bytes,
                        summary_bytes: plan.summary_bytes,
                        text_scratch_bytes: plan.text_scratch_bytes,
                        exact_arithmetic_bytes: plan.exact_arithmetic_bytes,
                        estimate: "exact_for_reserved_nested_vectors",
                        predicate_bytes: plan.predicate_bytes,
                        ..EstimateFields::serial()
                    }
                } else {
                    let mode = if output {
                        RowWorkspaceMode::Normalize
                    } else {
                        RowWorkspaceMode::Report
                    };
                    let plan = RowWorkspaceLayout::new(&self.schema, max_errors, mode, summarize)
                        .map_err(invalid_option)?;
                    EstimateFields {
                        required_bytes: plan.required_bytes,
                        report_bytes: plan.report_bytes,
                        field_view_bytes: plan.field_slot_bytes,
                        sample_bytes: plan.sample_bytes,
                        extra_sample_bytes: plan.extra_sample_bytes,
                        summary_bytes: plan.summary_bytes,
                        conversion_bytes: plan.conversion_bytes,
                        text_scratch_bytes: plan.text_scratch_bytes,
                        exact_arithmetic_bytes: plan.exact_arithmetic_bytes,
                        estimate: "exact_for_reserved_rust_vectors",
                        ..EstimateFields::serial()
                    }
                }
            }
        };
        if let Some(dataset) = self.schema.dataset() {
            let root_fields =
                nested.map_or(self.schema.fields().len(), |tree| tree.root_field_count());
            let capacity = dataset
                .capacity(root_fields, max_errors, summarize)
                .map_err(invalid_option)?;
            fields.required_bytes = fields
                .required_bytes
                .checked_add(capacity.total)
                .ok_or_else(|| invalid_option(licanius_core::CoreError::WorkspaceOverflow))?;
            fields.dataset_bytes = capacity.state;
            fields.sample_bytes += capacity.samples;
            fields.summary_bytes += capacity.summary;
        }
        Python::attach(|py| workspace_estimate_to_dict(py, mode, fields))
    }

    fn estimate_arrow_text(
        &self,
        text_sources: &Bound<'_, PyAny>,
        mode: &str,
        max_errors: usize,
        workers: usize,
        summarize: bool,
    ) -> PyResult<Py<PyDict>> {
        if self.schema.dataset().is_some() {
            return Err(NativeInvalidOptionError::new_err(
                "dataset rules require Arrow workspace mode",
            ));
        }
        validate_count(max_errors)?;
        let selection =
            arrow::text::Selection::new(&self.schema, self.nested.is_some(), text_sources)?;
        let plan = selection.plan(&self.schema, max_errors, workers, summarize)?;
        workspace_estimate_to_dict(
            text_sources.py(),
            mode,
            EstimateFields {
                required_bytes: plan.required_bytes,
                report_bytes: plan.report_bytes,
                field_view_bytes: plan.field_view_bytes,
                sample_bytes: plan.sample_bytes,
                schema_bytes: plan.schema_bytes,
                summary_bytes: plan.summary_bytes,
                text_scratch_bytes: plan.pattern_bytes,
                exact_arithmetic_bytes: plan.exact_arithmetic_bytes,
                effective_workers_upper_bound: plan.effective_workers_upper_bound,
                estimate: "exact_for_matching_declared_schemas",
                route_fields: [
                    Some(("report_fill_bytes", plan.report_fill_bytes)),
                    Some(("partition_bytes", plan.partition_bytes)),
                    Some(("scheduler_bytes", plan.scheduler_bytes)),
                    Some(("predicate_bytes", plan.predicate_bytes)),
                    None,
                ],
                ..EstimateFields::serial()
            },
        )
    }

    #[pyo3(signature = (source, text_sources, max_errors, memory_budget, max_batches, workers, summarize, max_output_bytes))]
    #[allow(clippy::too_many_arguments)]
    fn arrow_text(
        &self,
        source: &Bound<'_, PyAny>,
        text_sources: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_batches: Option<usize>,
        workers: usize,
        summarize: bool,
        max_output_bytes: Option<usize>,
    ) -> PyResult<(Py<PyDict>, Option<Py<PyAny>>)> {
        self.require_no_dataset_rules()?;
        let selection =
            arrow::text::Selection::new(&self.schema, self.nested.is_some(), text_sources)?;
        arrow::text::run(
            &self.schema,
            selection,
            self.python_keys.report_names(),
            source,
            arrow::ArrowRequest {
                metadata: arrow::SchemaRequest {
                    max_errors,
                    memory_budget,
                },
                max_batches,
                workers,
                summarize,
            },
            max_output_bytes,
        )
    }

    #[pyo3(signature = (source, *, max_errors=100, memory_budget=67_108_864, max_batches=None, workers=1, summarize=false))]
    fn validate_many(
        &self,
        source: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_batches: Option<usize>,
        workers: usize,
        summarize: bool,
    ) -> PyResult<Py<PyDict>> {
        arrow::validate_many(
            &self.schema,
            self.nested.as_ref().map(|nested| &nested.logical),
            &self.arrow,
            self.python_keys.report_names(),
            source,
            arrow::ArrowRequest {
                metadata: arrow::SchemaRequest {
                    max_errors,
                    memory_budget,
                },
                max_batches,
                workers,
                summarize,
            },
        )
    }

    #[pyo3(signature = (rows, *, max_errors=100, memory_budget=67_108_864, max_rows=None, coerce=false, summarize=false))]
    fn validate_rows(
        &self,
        rows: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
        coerce: bool,
        summarize: bool,
    ) -> PyResult<Py<PyDict>> {
        let request = RowRequest {
            max_errors,
            memory_budget,
            max_rows,
            coerce,
            summarize,
        };
        validate_count(request.max_errors)?;
        self.validate_row_input(RowInput::Many { rows, max_rows }, request)
    }

    #[pyo3(signature = (row, *, max_errors=100, memory_budget=67_108_864, coerce=false, summarize=false))]
    fn validate_row(
        &self,
        row: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        coerce: bool,
        summarize: bool,
    ) -> PyResult<Py<PyDict>> {
        let request = RowRequest {
            max_errors,
            memory_budget,
            max_rows: None,
            coerce,
            summarize,
        };
        validate_count(request.max_errors)?;
        self.validate_row_input(RowInput::Single(row), request)
    }

    #[pyo3(signature = (rows, *, max_errors=100, memory_budget=67_108_864, max_rows=None, summarize=false))]
    fn coerce_rows(
        &self,
        rows: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
        summarize: bool,
    ) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
        let request = RowRequest {
            max_errors,
            memory_budget,
            max_rows,
            coerce: true,
            summarize,
        };
        validate_count(request.max_errors)?;
        self.require_no_dataset_rules()?;
        self.row_schema.require_supported_rows()?;
        let rows = rows.cast_exact::<PyList>().map_err(|_| {
            NativeUnsupportedInputError::new_err(
                "coerce_rows requires an exact list of dictionaries",
            )
        })?;
        if let Some(nested) = self.host_tree() {
            return rows::nested::NestedRows(&nested.logical).normalize(
                rows,
                request.max_rows,
                self.row_config(request),
            );
        }
        rows::normalize(rows, request.max_rows, self.row_config(request))
    }

    #[pyo3(signature = (source, *, max_errors=100, memory_budget=67_108_864, max_rows=None, coerce=false))]
    fn validate_json(
        &self,
        source: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
        coerce: bool,
    ) -> PyResult<Py<PyDict>> {
        self.require_json_schema(coerce)?;
        validate_count(max_errors)?;
        json::validate(
            &self.schema,
            self.host_tree(),
            self.python_keys.field_keys(),
            source,
            json::JsonOptions {
                max_errors,
                memory_budget,
                max_rows,
                coerce,
                output: false,
                large_string_cache: false,
            },
        )
        .map(|(report, _)| report)
    }

    #[pyo3(signature = (source, *, max_errors=100, memory_budget=67_108_864, max_rows=None, large_string_cache=false))]
    fn coerce_json(
        &self,
        source: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
        large_string_cache: bool,
    ) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
        self.require_json_schema(true)?;
        validate_count(max_errors)?;
        if self.flat_predicate_host.is_some() && large_string_cache {
            return Err(json::large_string_cache_unavailable());
        }
        json::validate(
            &self.schema,
            self.host_tree(),
            self.python_keys.field_keys(),
            source,
            json::JsonOptions {
                max_errors,
                memory_budget,
                max_rows,
                coerce: true,
                output: true,
                large_string_cache,
            },
        )
    }

    #[pyo3(signature = (metadata, *, max_errors=100, memory_budget=67_108_864))]
    fn check_schema(
        &self,
        metadata: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
    ) -> PyResult<Py<PyDict>> {
        arrow::check_schema(
            &self.schema,
            self.nested.as_ref().map(|nested| &nested.logical),
            metadata,
            arrow::SchemaRequest {
                max_errors,
                memory_budget,
            },
        )
    }
}

impl NativeSchema {
    fn require_no_dataset_rules(&self) -> PyResult<()> {
        if self.schema.dataset().is_some() {
            return Err(NativeUnsupportedInputError::new_err(
                "dataset rules require strict Arrow validation",
            ));
        }
        Ok(())
    }

    fn require_json_schema(&self, coerce: bool) -> PyResult<()> {
        self.require_no_dataset_rules()?;
        if self.flat_predicate_host.is_some() {
            json::check_supported_schema(&self.schema)?;
        }
        if self.schema.has_exact_rules()
            && (!coerce
                || (0..self.schema.fields().len())
                    .filter_map(|index| self.schema.exact_rules(index))
                    .any(|rules| !licanius_core::text_conversion::supports_rich(rules.layout())))
        {
            return Err(crate::errors::NativeSchemaError::new_err(
                "these temporal or decimal fields require supported explicit JSON text conversion",
            ));
        }
        Ok(())
    }

    fn validate_row_input(
        &self,
        input: RowInput<'_, '_>,
        request: RowRequest,
    ) -> PyResult<Py<PyDict>> {
        self.require_no_dataset_rules()?;
        self.row_schema.require_supported_rows()?;
        let config = self.row_config(request);
        match self.host_tree() {
            Some(nested) => {
                rows::nested::NestedRows(&nested.logical).validate(input, config, request.coerce)
            }
            None => rows::validate(input, config, request.coerce),
        }
    }

    fn row_config(&self, request: RowRequest) -> RowValidationConfig<'_> {
        self.row_schema.validation_config(
            &self.schema,
            self.python_keys.field_keys(),
            request.max_errors,
            request.memory_budget,
            request.summarize,
        )
    }
}
