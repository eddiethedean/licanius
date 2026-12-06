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
    #[pyo3(signature = (fields, storage=None, scalar_rules=None))]
    fn new(
        py: Python<'_>,
        fields: Vec<NativeFieldDeclaration>,
        storage: Option<Vec<NativeStorageDeclaration>>,
        scalar_rules: Option<&Bound<'_, PyList>>,
    ) -> PyResult<Self> {
        Self::from_declarations(py, fields, storage, scalar_rules)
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
                let estimate = json::estimate_workspace(&self.schema, max_errors, output)?;
                let required = estimate.total().ok_or_else(|| {
                    NativeMemoryBudgetError::new_err("managed JSON workspace size overflow")
                })?;
                Python::attach(|py| {
                    let output_data = PyDict::new(py);
                    output_data.set_item("required_bytes", required)?;
                    output_data.set_item("report_bytes", estimate.report)?;
                    output_data.set_item("field_view_bytes", estimate.field_view)?;
                    output_data.set_item("sample_bytes", estimate.sample)?;
                    output_data.set_item("extra_sample_bytes", estimate.extra_samples)?;
                    output_data.set_item("conversion_bytes", estimate.conversion)?;
                    output_data.set_item("schema_bytes", 0)?;
                    output_data.set_item("summary_bytes", 0)?;
                    output_data.set_item("text_scratch_bytes", estimate.text_scratch)?;
                    output_data.set_item("json_string_scratch_bytes", estimate.json_string)?;
                    output_data.set_item("json_duplicate_key_bytes", estimate.json_keys)?;
                    output_data.set_item("json_parser_state_bytes", estimate.json_state)?;
                    output_data.set_item("effective_workers_upper_bound", 1)?;
                    output_data.set_item("estimate", "exact_for_reserved_json_vectors")?;
                    output_data.set_item("mode", mode)?;
                    Ok(output_data.into())
                })
            }
            request => {
                enum Estimate {
                    Arrow(WorkspacePlan),
                    Rows(RowWorkspaceLayout),
                }
                let estimate = match request {
                    WorkspaceRequest::Arrow { workers, summarize } => Estimate::Arrow(
                        WorkspacePlan::with_deferred_schema_issues(
                            &self.schema,
                            max_errors,
                            workers,
                            summarize,
                        )
                        .map_err(invalid_option)?,
                    ),
                    WorkspaceRequest::Rows { output, summarize } => {
                        let row_mode = if output {
                            RowWorkspaceMode::Normalize
                        } else {
                            RowWorkspaceMode::Report
                        };
                        Estimate::Rows(
                            RowWorkspaceLayout::new(&self.schema, max_errors, row_mode, summarize)
                                .map_err(invalid_option)?,
                        )
                    }
                    WorkspaceRequest::Json { .. } => unreachable!("handled above"),
                };
                Python::attach(|py| {
                    let output = PyDict::new(py);
                    match estimate {
                        Estimate::Arrow(plan) => {
                            output.set_item("required_bytes", plan.required_bytes)?;
                            output.set_item("report_bytes", plan.report_bytes)?;
                            output.set_item("field_view_bytes", plan.field_view_bytes)?;
                            output.set_item("report_fill_bytes", plan.report_fill_bytes)?;
                            output.set_item("sample_bytes", plan.sample_bytes)?;
                            output.set_item("extra_sample_bytes", 0)?;
                            output.set_item("conversion_bytes", 0)?;
                            output.set_item("schema_bytes", plan.schema_bytes)?;
                            output
                                .set_item("dictionary_cache_bytes", plan.dictionary_cache_bytes)?;
                            output.set_item("text_scratch_bytes", plan.pattern_bytes)?;
                            output.set_item("summary_bytes", plan.summary_bytes)?;
                            output.set_item("partition_bytes", plan.partition_bytes)?;
                            output.set_item("scheduler_bytes", plan.scheduler_bytes)?;
                            output.set_item(
                                "effective_workers_upper_bound",
                                plan.effective_workers_upper_bound,
                            )?;
                            output.set_item(
                                "estimate",
                                if plan.effective_workers_upper_bound > 1 {
                                    "conservative_for_requested_workers"
                                } else {
                                    "exact_for_matching_declared_schemas"
                                },
                            )?;
                        }
                        Estimate::Rows(layout) => {
                            output.set_item("required_bytes", layout.required_bytes)?;
                            output.set_item("report_bytes", layout.report_bytes)?;
                            output.set_item("field_view_bytes", layout.field_slot_bytes)?;
                            output.set_item("sample_bytes", layout.sample_bytes)?;
                            output.set_item("extra_sample_bytes", layout.extra_sample_bytes)?;
                            output.set_item("conversion_bytes", layout.conversion_bytes)?;
                            output.set_item("schema_bytes", 0)?;
                            output.set_item("summary_bytes", layout.summary_bytes)?;
                            output.set_item("text_scratch_bytes", layout.text_scratch_bytes)?;
                            output.set_item("effective_workers_upper_bound", 1)?;
                            output.set_item("estimate", "exact_for_reserved_rust_vectors")?;
                        }
                    }
                    output.set_item("mode", mode)?;
                    Ok(output.into())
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
