use licanius_core::{CompiledSchema, nested::NestedSchema};
use licanius_pyo3::estimate::workspace_estimate_to_dict;
use pyo3::{
    prelude::*,
    types::{PyDict, PyList},
};

use crate::{
    arrow::{self, ArrowRequest, ArrowSchemaState, SchemaRequest},
    schema::{
        self, NativeDatasetRule, NativeFieldDeclaration, NativePredicate, NativeStorageDeclaration,
        PythonFieldKeys,
    },
};

#[pyclass(module = "licanius_arrow._arrow_native", frozen)]
pub struct ArrowPlan {
    schema: CompiledSchema,
    nested: Option<NestedSchema>,
    arrow: ArrowSchemaState,
    python_keys: PythonFieldKeys,
}

#[pymethods]
impl ArrowPlan {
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
        let (schema, nested, python_keys) = schema::prepare(
            py,
            fields,
            storage,
            scalar_rules,
            nested_tree,
            exact_rules,
            predicates,
            dataset_rules,
        )?;
        Ok(Self {
            schema,
            nested,
            python_keys,
            arrow: ArrowSchemaState::default(),
        })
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
            self.nested.as_ref(),
            &self.arrow,
            self.python_keys.report_names(),
            source,
            ArrowRequest {
                metadata: SchemaRequest {
                    max_errors,
                    memory_budget,
                },
                max_batches,
                workers,
                summarize,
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
            self.nested.as_ref(),
            metadata,
            SchemaRequest {
                max_errors,
                memory_budget,
            },
        )
    }

    fn estimate_workspace(
        &self,
        py: Python<'_>,
        max_errors: usize,
        workers: usize,
        summarize: bool,
    ) -> PyResult<Py<PyDict>> {
        let fields = arrow::estimate::strict_fields(
            &self.schema,
            self.nested.as_ref(),
            max_errors,
            workers,
            summarize,
        )?;
        workspace_estimate_to_dict(py, "arrow", fields)
    }
}
