use crate::{
    errors::{NativeInvalidOptionError, NativeUnsupportedInputError, invalid_option},
    rows,
};
use licanius_engine::{exact_layout::ExactKind, nested::LogicalSchema};
use licanius_pyo3::{
    boundary::validate_count,
    checker::prepare_host_schema,
    declarations::{NativeFieldDeclaration, NativePredicate, NativeStorageDeclaration},
    host::{HostSchema, first_leaf_blocker},
};
use pyo3::{
    exceptions::PyValueError,
    prelude::*,
    types::{PyDict, PyList, PyString, PyTuple},
};

#[pyclass(module = "licanius_records._records_native", frozen)]
pub struct RecordPlan {
    schema: HostSchema,
    keys: Vec<Py<PyString>>,
    row_schema: rows::PreparedSchema,
    flat_predicate_tree: Option<LogicalSchema>,
    prebound_columns: bool,
}

impl RecordPlan {
    pub fn host_schema(&self) -> &HostSchema {
        &self.schema
    }
}

#[derive(Clone, Copy)]
struct RowRequest {
    max_errors: usize,
    memory_budget: usize,
    max_rows: Option<usize>,
    coerce: bool,
    summarize: bool,
}

#[pymethods]
impl RecordPlan {
    #[classattr]
    const SUPPORTS_REPEAT_OUTPUT: bool = true;

    #[classattr]
    const SUPPORTS_STRICT_OUTPUT: bool = true;

    #[new]
    #[pyo3(signature = (fields, storage=None, scalar_rules=None, nested_tree=None, exact_rules=None, predicates=None, interval_types=None, rejected_names=None, prebound_columns=false))]
    #[allow(clippy::too_many_arguments)]
    fn new(
        py: Python<'_>,
        fields: Vec<NativeFieldDeclaration>,
        storage: Option<Vec<NativeStorageDeclaration>>,
        scalar_rules: Option<&Bound<'_, PyList>>,
        nested_tree: Option<&Bound<'_, PyAny>>,
        exact_rules: Option<&Bound<'_, PyList>>,
        predicates: Option<Vec<NativePredicate<'_>>>,
        interval_types: Option<&Bound<'_, PyTuple>>,
        rejected_names: Option<Vec<(String, usize)>>,
        prebound_columns: bool,
    ) -> PyResult<Self> {
        let (mut schema, keys) = prepare_host_schema(
            py,
            fields,
            storage,
            scalar_rules,
            nested_tree,
            exact_rules,
            predicates,
            None,
        )?;
        if let Some(names) = rejected_names {
            schema
                .set_rejected_names(names)
                .map_err(PyValueError::new_err)?;
        }
        let row_schema = rows::PreparedSchema::new(py, &schema, &keys, interval_types)?;
        let flat_predicate_tree = schema
            .flat_predicate_tree()
            .map_err(|error| PyValueError::new_err(error.to_string()))?;
        Ok(Self {
            schema,
            keys,
            row_schema,
            flat_predicate_tree,
            prebound_columns,
        })
    }

    #[getter]
    fn prepared_scalar_bytes(&self) -> usize {
        self.schema.prepared_scalar_bytes()
    }

    #[getter]
    fn prepared_predicate_bytes(&self) -> usize {
        self.schema
            .predicates()
            .map_or(0, licanius_engine::predicate::Plan::retained_bytes)
            + self
                .flat_predicate_tree
                .as_ref()
                .map_or(0, LogicalSchema::flat_host_heap_bytes)
    }

    #[getter]
    fn retained_rule_bytes(&self) -> usize {
        self.schema.retained_scalar_rule_bytes() + self.prepared_predicate_bytes()
    }

    fn capability(&self) -> Option<(&'static str, Vec<String>)> {
        first_leaf_blocker(&self.schema, self.schema.nested(), |index| {
            let layout = self.schema.exact_rules(index)?.layout();
            (matches!(layout.kind, ExactKind::Timestamp(_))
                && !matches!(layout.zone, None | Some("UTC")))
            .then_some("record_timestamp_timezone")
        })
    }

    #[pyo3(signature = (rows, max_errors=100, memory_budget=67_108_864, max_rows=None, coerce=false, summarize=false))]
    fn validate_rows(
        &self,
        rows: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
        coerce: bool,
        summarize: bool,
    ) -> PyResult<Py<PyTuple>> {
        self.validate(
            rows::RowInput::Many { rows, max_rows },
            RowRequest {
                max_errors,
                memory_budget,
                max_rows,
                coerce,
                summarize,
            },
        )
    }

    #[pyo3(signature = (row, *, max_errors=100, memory_budget=67_108_864, coerce=false, summarize=false))]
    fn validate_row(
        &self,
        row: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        coerce: bool,
        summarize: bool,
    ) -> PyResult<Py<PyTuple>> {
        self.validate(
            rows::RowInput::Single(row),
            RowRequest {
                max_errors,
                memory_budget,
                max_rows: None,
                coerce,
                summarize,
            },
        )
    }

    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (rows, *, max_errors=100, memory_budget=67_108_864, max_rows=None, summarize=false, repeat_limit=None, strict=false))]
    fn coerce_rows(
        &self,
        rows: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
        summarize: bool,
        repeat_limit: Option<u64>,
        strict: bool,
    ) -> PyResult<(Py<PyTuple>, Option<Py<PyAny>>)> {
        let request = RowRequest {
            max_errors,
            memory_budget,
            max_rows,
            coerce: !strict,
            summarize,
        };
        validate_count(max_errors)?;
        self.row_schema.require_supported_rows()?;
        let source = rows.cast_exact::<PyList>().map_err(|_| {
            NativeUnsupportedInputError::new_err(
                "coerce_rows requires an exact list of dictionaries",
            )
        })?;
        let config = self.config(request);
        match self.tree() {
            Some(_) if strict => Err(NativeUnsupportedInputError::new_err(
                "strict output requires a flat record plan",
            )),
            Some(tree) => rows::nested::NestedRows(tree)
                .normalize(source, request.max_rows, config)
                .map(|(report, output)| (report, output.map(Py::into_any))),
            None => rows::normalize(
                source,
                request.max_rows,
                config,
                request.coerce,
                repeat_limit,
            ),
        }
    }

    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (rows, *, emit, max_errors=100, memory_budget=67_108_864, max_rows=None, coerce=false, summarize=false))]
    fn normalize_stream(
        &self,
        rows: &Bound<'_, PyAny>,
        emit: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
        coerce: bool,
        summarize: bool,
    ) -> PyResult<Py<PyTuple>> {
        validate_count(max_errors)?;
        self.row_schema.require_supported_rows()?;
        let config = self.config(RowRequest {
            max_errors,
            memory_budget,
            max_rows,
            coerce,
            summarize,
        });
        let input = rows::RowInput::Many { rows, max_rows };
        match self.tree() {
            Some(tree) => {
                rows::nested::NestedRows(tree).normalize_stream(input, config, coerce, emit)
            }
            None => rows::normalize_stream(input, config, coerce, emit),
        }
    }

    fn estimate_workspace(
        &self,
        py: Python<'_>,
        mode: &str,
        max_errors: usize,
        summarize: bool,
    ) -> PyResult<Py<PyDict>> {
        validate_count(max_errors)?;
        self.row_schema.require_supported_rows()?;
        let mode = match mode {
            "rows" | "rows_coerce" => rows::RowWorkspaceMode::Report,
            "rows_output" => rows::RowWorkspaceMode::Normalize,
            _ => {
                return Err(NativeInvalidOptionError::new_err(
                    "unknown records workspace mode",
                ));
            }
        };
        let data = PyDict::new(py);
        if let Some(tree) = self.tree() {
            let plan = rows::nested::NestedRows(tree).estimate_workspace(
                &self.schema,
                max_errors,
                summarize,
                self.prebound_columns,
            )?;
            data.set_item("required_bytes", plan.required_bytes)?;
            data.set_item("report_bytes", plan.report_bytes)?;
            data.set_item("field_view_bytes", plan.field_slot_bytes)?;
            data.set_item("sample_bytes", plan.sample_bytes)?;
            data.set_item("extra_sample_bytes", plan.extra_sample_bytes)?;
            data.set_item("summary_bytes", plan.summary_bytes)?;
            data.set_item("text_scratch_bytes", plan.text_scratch_bytes)?;
            data.set_item("exact_arithmetic_bytes", plan.exact_arithmetic_bytes)?;
            data.set_item("predicate_bytes", plan.predicate_bytes)?;
            data.set_item("estimate", "exact_for_reserved_nested_vectors")?;
        } else {
            let plan = rows::RowWorkspaceLayout::new(
                &self.schema,
                max_errors,
                mode,
                summarize,
                self.prebound_columns,
            )
            .map_err(invalid_option)?;
            data.set_item("required_bytes", plan.required_bytes)?;
            data.set_item("report_bytes", plan.report_bytes)?;
            data.set_item("field_view_bytes", plan.field_slot_bytes)?;
            data.set_item("sample_bytes", plan.sample_bytes)?;
            data.set_item("extra_sample_bytes", plan.extra_sample_bytes)?;
            data.set_item("summary_bytes", plan.summary_bytes)?;
            data.set_item("text_scratch_bytes", plan.text_scratch_bytes)?;
            data.set_item("exact_arithmetic_bytes", plan.exact_arithmetic_bytes)?;
            data.set_item("conversion_bytes", plan.conversion_bytes)?;
            data.set_item("estimate", "exact_for_reserved_rust_vectors")?;
        }
        data.set_item("effective_workers_upper_bound", 1)?;
        data.set_item("schema_bytes", 0)?;
        Ok(data.unbind())
    }
}

impl RecordPlan {
    fn tree(&self) -> Option<&LogicalSchema> {
        self.schema.nested().or(self.flat_predicate_tree.as_ref())
    }

    fn config(&self, request: RowRequest) -> rows::RowValidationConfig<'_> {
        let mut config = self.row_schema.validation_config(
            &self.schema,
            &self.keys,
            request.max_errors,
            request.memory_budget,
            request.summarize,
        );
        config.prebound_columns = self.prebound_columns;
        config
    }

    fn validate(
        &self,
        input: rows::RowInput<'_, '_>,
        request: RowRequest,
    ) -> PyResult<Py<PyTuple>> {
        validate_count(request.max_errors)?;
        self.row_schema.require_supported_rows()?;
        let config = self.config(request);
        match self.tree() {
            Some(tree) => rows::nested::NestedRows(tree).validate(input, config, request.coerce),
            None => rows::validate(input, config, request.coerce),
        }
    }
}

#[cfg(test)]
pub(crate) mod predicate_tests;
