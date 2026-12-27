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

use crate::{
    errors::{NativeInvalidOptionError, NativeMemoryBudgetError},
    json::{self, JsonOptions},
    nested_schema::NestedDeclaration,
};

#[pyclass(module = "licanius_json._json_native", frozen)]
pub struct JsonPlan {
    schema: HostSchema,
    keys: Vec<Py<PyString>>,
    nested: Option<NestedDeclaration>,
    has_nested_schema: bool,
}

#[pymethods]
impl JsonPlan {
    #[new]
    #[pyo3(signature = (fields, storage=None, scalar_rules=None, nested_tree=None, exact_rules=None, predicates=None, rejected_names=None, bindings=None))]
    #[allow(clippy::too_many_arguments)]
    fn new(
        py: Python<'_>,
        fields: Vec<NativeFieldDeclaration>,
        storage: Option<Vec<NativeStorageDeclaration>>,
        scalar_rules: Option<&Bound<'_, PyList>>,
        nested_tree: Option<&Bound<'_, PyAny>>,
        exact_rules: Option<&Bound<'_, PyList>>,
        predicates: Option<Vec<NativePredicate<'_>>>,
        rejected_names: Option<Vec<(String, usize)>>,
        bindings: Option<Vec<json::Binding>>,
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
        let has_nested_schema = schema.nested().is_some();
        let bindings = bindings.unwrap_or_default();
        let flat = if !has_nested_schema && !bindings.is_empty() {
            schema.flat_tree().map(Some)
        } else {
            schema.flat_predicate_tree()
        }
        .map_err(|error| PyValueError::new_err(error.to_string()))?;
        let mut nested = schema
            .take_nested()
            .or(flat)
            .map(|tree| NestedDeclaration::new(py, tree, &schema))
            .transpose()?;
        if let Some(tree) = &mut nested
            && !bindings.is_empty()
        {
            tree.json
                .bind(&tree.logical, bindings)
                .map_err(PyValueError::new_err)?;
        }
        Ok(Self {
            schema,
            keys,
            nested,
            has_nested_schema,
        })
    }

    #[getter]
    fn retained_rule_bytes(&self) -> usize {
        self.schema.retained_scalar_rule_bytes()
            + self
                .schema
                .predicates()
                .map_or(0, licanius_engine::predicate::Plan::retained_bytes)
            + self.prepared_nested_json_bytes()
            + self
                .nested
                .as_ref()
                .map_or(0, |tree| tree.logical.heap_bytes())
    }

    fn capability(&self) -> Option<(&'static str, Vec<String>)> {
        use licanius_pyo3::declarations::Storage;
        let tree = self.nested.as_ref().map(|tree| &tree.logical);
        first_leaf_blocker(&self.schema, tree, |index| {
            (self.schema.arrow_storage(index) != Storage::Flat).then_some("encoded_json_field")
        })
    }

    #[getter]
    fn prepared_nested_json_bytes(&self) -> usize {
        self.nested
            .as_ref()
            .map_or(0, |tree| tree.json.heap_bytes())
    }

    #[pyo3(signature = (source, max_errors=100, memory_budget=67_108_864, max_rows=None, coerce=false, summarize=false))]
    fn validate_json(
        &self,
        source: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
        coerce: bool,
        summarize: bool,
    ) -> PyResult<Py<PyTuple>> {
        validate_count(max_errors)?;
        json::validate(
            &self.schema,
            self.nested.as_ref(),
            &self.keys,
            source,
            JsonOptions {
                max_errors,
                memory_budget,
                max_rows,
                coerce,
                summarize,
                output: false,
                large_string_cache: false,
                max_output_bytes: None,
            },
        )
        .map(|(report, _)| report)
    }

    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (source, *, max_errors=100, memory_budget=67_108_864, max_rows=None, large_string_cache=false, max_output_bytes=None, coerce=true, summarize=false))]
    fn coerce_json(
        &self,
        source: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_rows: Option<usize>,
        large_string_cache: bool,
        max_output_bytes: Option<usize>,
        coerce: bool,
        summarize: bool,
    ) -> PyResult<(Py<PyTuple>, Option<Py<PyList>>)> {
        validate_count(max_errors)?;
        if large_string_cache && !self.has_nested_schema {
            return Err(json::large_string_cache_unavailable());
        }
        json::validate(
            &self.schema,
            self.nested.as_ref(),
            &self.keys,
            source,
            JsonOptions {
                max_errors,
                memory_budget,
                max_rows,
                coerce,
                summarize,
                output: true,
                large_string_cache,
                max_output_bytes,
            },
        )
    }

    fn estimate_workspace(
        &self,
        py: Python<'_>,
        mode: &str,
        max_errors: usize,
        large_string_cache: bool,
        summarize: bool,
    ) -> PyResult<Py<PyDict>> {
        validate_count(max_errors)?;
        let output = match mode {
            "json" | "json_coerce" => false,
            "json_output" => true,
            _ => {
                return Err(NativeInvalidOptionError::new_err(
                    "unknown JSON workspace mode",
                ));
            }
        };
        if large_string_cache && !(output && self.has_nested_schema) {
            return Err(json::large_string_cache_unavailable());
        }
        let plan = json::estimate_workspace(
            &self.schema,
            self.nested.as_ref(),
            max_errors,
            output,
            large_string_cache,
            summarize,
        )?;
        let data = PyDict::new(py);
        data.set_item(
            "required_bytes",
            plan.total().ok_or_else(|| {
                NativeMemoryBudgetError::new_err("managed JSON workspace size overflow")
            })?,
        )?;
        data.set_item("summary_bytes", plan.summary)?;
        data.set_item("report_bytes", plan.report)?;
        data.set_item("field_view_bytes", plan.field_view)?;
        data.set_item("sample_bytes", plan.sample)?;
        data.set_item("extra_sample_bytes", plan.extra_samples)?;
        data.set_item("conversion_bytes", plan.conversion)?;
        data.set_item("schema_bytes", 0)?;
        data.set_item("text_scratch_bytes", plan.text_scratch)?;
        data.set_item("json_string_scratch_bytes", plan.json_string)?;
        data.set_item("json_duplicate_key_bytes", plan.json_keys)?;
        data.set_item("json_parser_state_bytes", plan.json_state)?;
        data.set_item("nested_path_bytes", plan.nested_path_bytes)?;
        data.set_item("json_member_span_bytes", plan.member_span_bytes)?;
        data.set_item("predicate_bytes", plan.predicate_bytes)?;
        data.set_item("estimate", "exact_for_reserved_json_vectors")?;
        data.set_item("effective_workers_upper_bound", 1)?;
        Ok(data.unbind())
    }
}

#[cfg(test)]
pub(crate) mod predicate_tests;
