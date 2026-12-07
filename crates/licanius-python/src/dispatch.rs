//! Public native methods dispatch once to the source-specific adapter.
use licanius_core::WorkspacePlan;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyList};

use crate::errors::{
    NativeInvalidOptionError, NativeMemoryBudgetError, NativeUnsupportedInputError, invalid_option,
};
use crate::native_schema::{NativeFieldDeclaration, NativeSchema, NativeStorageDeclaration};
use crate::rows::{self, RowInput, RowValidationConfig, RowWorkspaceLayout, RowWorkspaceMode};
use crate::{arrow, json, validate_count};

struct EstimateFields<'a> {
    required_bytes: usize,
    report_bytes: usize,
    field_view_bytes: usize,
    sample_bytes: usize,
    extra_sample_bytes: usize,
    conversion_bytes: usize,
    schema_bytes: usize,
    summary_bytes: usize,
    text_scratch_bytes: usize,
    effective_workers_upper_bound: usize,
    estimate: &'static str,
    route_fields: &'a [(&'static str, usize)],
}

/// Assemble the stable flat native estimate dictionary at the Python boundary.
/// Each route supplies its own categories and capability-specific fields.
fn workspace_estimate_to_dict(
    py: Python<'_>,
    mode: &str,
    fields: EstimateFields<'_>,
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
    output.set_item(
        "effective_workers_upper_bound",
        fields.effective_workers_upper_bound,
    )?;
    output.set_item("estimate", fields.estimate)?;
    for &(name, value) in fields.route_fields {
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
    #[pyo3(signature = (fields, storage=None, scalar_rules=None, nested_tree=None))]
    fn new(
        py: Python<'_>,
        fields: Vec<NativeFieldDeclaration>,
        storage: Option<Vec<NativeStorageDeclaration>>,
        scalar_rules: Option<&Bound<'_, PyList>>,
        nested_tree: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Self> {
        Self::from_declarations(py, fields, storage, scalar_rules, nested_tree)
    }

    #[getter]
    fn prepared_scalar_bytes(&self) -> usize {
        self.schema.prepared_scalar_bytes()
    }

    #[pyo3(signature = (max_errors=100, mode="arrow", workers=1, summarize=false))]
    fn estimate_workspace(
        &self,
        max_errors: usize,
        mode: &str,
        workers: usize,
        summarize: bool,
    ) -> PyResult<Py<PyDict>> {
        validate_count(max_errors)?;
        let request = WorkspaceRequest::parse(mode, workers, summarize)?;
        match request {
            WorkspaceRequest::Json { output } => {
                let estimate = json::estimate_workspace(
                    &self.schema,
                    self.nested.as_ref(),
                    max_errors,
                    output,
                )?;
                let required = estimate.total().ok_or_else(|| {
                    NativeMemoryBudgetError::new_err("managed JSON workspace size overflow")
                })?;
                Python::attach(|py| {
                    workspace_estimate_to_dict(
                        py,
                        mode,
                        EstimateFields {
                            required_bytes: required,
                            report_bytes: estimate.report,
                            field_view_bytes: estimate.field_view,
                            sample_bytes: estimate.sample,
                            extra_sample_bytes: estimate.extra_samples,
                            conversion_bytes: estimate.conversion,
                            schema_bytes: 0,
                            summary_bytes: 0,
                            text_scratch_bytes: estimate.text_scratch,
                            effective_workers_upper_bound: 1,
                            estimate: "exact_for_reserved_json_vectors",
                            route_fields: &[
                                ("json_string_scratch_bytes", estimate.json_string),
                                ("json_duplicate_key_bytes", estimate.json_keys),
                                ("json_parser_state_bytes", estimate.json_state),
                                ("nested_path_bytes", estimate.nested_path_bytes),
                                ("json_member_span_bytes", estimate.member_span_bytes),
                            ],
                        },
                    )
                })
            }
            request => {
                enum Estimate {
                    Arrow(WorkspacePlan),
                    Rows(RowWorkspaceLayout),
                    Nested((usize, usize, usize, usize, usize, usize, usize)),
                    NestedArrow(arrow::NestedWorkspaceEstimate),
                }
                let estimate = match request {
                    WorkspaceRequest::Arrow { workers, summarize } => {
                        if let Some(nested) = &self.nested {
                            Estimate::NestedArrow(arrow::estimate_nested_workspace(
                                &self.schema,
                                nested,
                                max_errors,
                                summarize,
                            )?)
                        } else {
                            Estimate::Arrow(
                                WorkspacePlan::with_deferred_schema_issues(
                                    &self.schema,
                                    max_errors,
                                    workers,
                                    summarize,
                                )
                                .map_err(invalid_option)?,
                            )
                        }
                    }
                    WorkspaceRequest::Rows { output, summarize } => {
                        if let Some(nested) = &self.nested {
                            Estimate::Nested(nested.estimate_workspace(
                                &self.schema,
                                max_errors,
                                summarize,
                            )?)
                        } else {
                            let row_mode = if output {
                                RowWorkspaceMode::Normalize
                            } else {
                                RowWorkspaceMode::Report
                            };
                            Estimate::Rows(
                                RowWorkspaceLayout::new(
                                    &self.schema,
                                    max_errors,
                                    row_mode,
                                    summarize,
                                )
                                .map_err(invalid_option)?,
                            )
                        }
                    }
                    WorkspaceRequest::Json { .. } => unreachable!("handled above"),
                };
                Python::attach(|py| match estimate {
                    Estimate::Arrow(plan) => workspace_estimate_to_dict(
                        py,
                        mode,
                        EstimateFields {
                            required_bytes: plan.required_bytes,
                            report_bytes: plan.report_bytes,
                            field_view_bytes: plan.field_view_bytes,
                            sample_bytes: plan.sample_bytes,
                            extra_sample_bytes: 0,
                            conversion_bytes: 0,
                            schema_bytes: plan.schema_bytes,
                            summary_bytes: plan.summary_bytes,
                            text_scratch_bytes: plan.pattern_bytes,
                            effective_workers_upper_bound: plan.effective_workers_upper_bound,
                            estimate: if plan.effective_workers_upper_bound > 1 {
                                "conservative_for_requested_workers"
                            } else {
                                "exact_for_matching_declared_schemas"
                            },
                            route_fields: &[
                                ("report_fill_bytes", plan.report_fill_bytes),
                                ("dictionary_cache_bytes", plan.dictionary_cache_bytes),
                                ("partition_bytes", plan.partition_bytes),
                                ("scheduler_bytes", plan.scheduler_bytes),
                            ],
                        },
                    ),
                    Estimate::Rows(layout) => workspace_estimate_to_dict(
                        py,
                        mode,
                        EstimateFields {
                            required_bytes: layout.required_bytes,
                            report_bytes: layout.report_bytes,
                            field_view_bytes: layout.field_slot_bytes,
                            sample_bytes: layout.sample_bytes,
                            extra_sample_bytes: layout.extra_sample_bytes,
                            conversion_bytes: layout.conversion_bytes,
                            schema_bytes: 0,
                            summary_bytes: layout.summary_bytes,
                            text_scratch_bytes: layout.text_scratch_bytes,
                            effective_workers_upper_bound: 1,
                            estimate: "exact_for_reserved_rust_vectors",
                            route_fields: &[],
                        },
                    ),
                    Estimate::NestedArrow(estimate) => workspace_estimate_to_dict(
                        py,
                        mode,
                        EstimateFields {
                            required_bytes: estimate.required_bytes,
                            report_bytes: estimate.report_bytes,
                            field_view_bytes: 0,
                            sample_bytes: estimate.sample_bytes,
                            extra_sample_bytes: 0,
                            conversion_bytes: 0,
                            schema_bytes: estimate.schema_bytes,
                            summary_bytes: estimate.summary_bytes,
                            text_scratch_bytes: estimate.text_bytes,
                            effective_workers_upper_bound: 1,
                            estimate: "exact_for_nested_serial_traversal",
                            route_fields: &[("nested_path_bytes", estimate.path_bytes)],
                        },
                    ),
                    Estimate::Nested((
                        required,
                        report,
                        field_view,
                        samples,
                        extras,
                        summary,
                        text,
                    )) => workspace_estimate_to_dict(
                        py,
                        mode,
                        EstimateFields {
                            required_bytes: required,
                            report_bytes: report,
                            field_view_bytes: field_view,
                            sample_bytes: samples,
                            extra_sample_bytes: extras,
                            conversion_bytes: 0,
                            schema_bytes: 0,
                            summary_bytes: summary,
                            text_scratch_bytes: text,
                            effective_workers_upper_bound: 1,
                            estimate: "exact_for_reserved_nested_vectors",
                            route_fields: &[],
                        },
                    ),
                })
            }
        }
    }

    #[pyo3(signature = (source, *, max_errors=100, memory_budget=64 * 1024 * 1024, max_batches=None, workers=1, summarize=false))]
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
            self.nested.as_ref(),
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

    #[pyo3(signature = (rows, *, max_errors=100, memory_budget=64 * 1024 * 1024, max_rows=None, coerce=false, summarize=false))]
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
        if let Some(nested) = &self.nested {
            return nested
                .validate_rows(
                    rows,
                    &self.schema,
                    self.row_config(request),
                    request.max_rows,
                    request.coerce,
                    false,
                )
                .map(|(report, _)| report);
        }
        rows::validate(
            RowInput::Many {
                rows,
                max_rows: request.max_rows,
            },
            self.row_config(request),
            request.coerce,
        )
    }

    #[pyo3(signature = (row, *, max_errors=100, memory_budget=64 * 1024 * 1024, coerce=false, summarize=false))]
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
        if let Some(nested) = &self.nested {
            return nested
                .validate_single(
                    row,
                    &self.schema,
                    self.row_config(request),
                    request.coerce,
                    false,
                )
                .map(|(report, _)| report);
        }
        rows::validate(
            RowInput::Single(row),
            self.row_config(request),
            request.coerce,
        )
    }

    #[pyo3(signature = (rows, *, max_errors=100, memory_budget=64 * 1024 * 1024, max_rows=None, summarize=false))]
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
        let rows = rows.cast_exact::<PyList>().map_err(|_| {
            NativeUnsupportedInputError::new_err(
                "coerce_rows requires an exact list of dictionaries",
            )
        })?;
        if let Some(nested) = &self.nested {
            return nested.validate_rows(
                rows.as_any(),
                &self.schema,
                self.row_config(request),
                request.max_rows,
                true,
                true,
            );
        }
        rows::normalize(rows, request.max_rows, self.row_config(request))
    }

    #[pyo3(signature = (source, *, max_errors=100, memory_budget=64 * 1024 * 1024, max_rows=None, coerce=false))]
    fn validate_json(
        &self,
        source: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
        coerce: bool,
    ) -> PyResult<Py<PyDict>> {
        validate_count(max_errors)?;
        json::validate(
            &self.schema,
            self.nested.as_ref(),
            self.python_keys.field_keys(),
            source,
            json::JsonOptions {
                max_errors,
                memory_budget,
                max_rows,
                coerce,
                output: false,
            },
        )
        .map(|(report, _)| report)
    }

    #[pyo3(signature = (source, *, max_errors=100, memory_budget=64 * 1024 * 1024, max_rows=None))]
    fn coerce_json(
        &self,
        source: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
    ) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
        validate_count(max_errors)?;
        json::validate(
            &self.schema,
            self.nested.as_ref(),
            self.python_keys.field_keys(),
            source,
            json::JsonOptions {
                max_errors,
                memory_budget,
                max_rows,
                coerce: true,
                output: true,
            },
        )
    }

    #[pyo3(signature = (metadata, *, max_errors=100, memory_budget=64 * 1024 * 1024))]
    fn check_schema(
        &self,
        metadata: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
    ) -> PyResult<Py<PyDict>> {
        arrow::check_schema(
            &self.schema,
            self.nested.as_ref(),
            metadata,
            arrow::SchemaRequest {
                max_errors,
                memory_budget,
            },
        )
    }
}

impl NativeSchema {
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
