use licanius_core::{
    CompiledSchema,
    nested::{NestedSchema, Node},
};
use licanius_pyo3::estimate::workspace_estimate_to_dict;
use pyo3::{
    prelude::*,
    types::{PyCapsule, PyDict, PyList, PyTuple},
};

use std::collections::HashSet;

use crate::{
    arrow::project::{RawSource, SourceSchema},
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
    #[pyo3(signature = (fields, storage=None, scalar_rules=None, nested_tree=None, exact_rules=None, predicates=None, dataset_rules=None, rejected_names=None))]
    fn new(
        py: Python<'_>,
        fields: Vec<NativeFieldDeclaration>,
        storage: Option<Vec<NativeStorageDeclaration>>,
        scalar_rules: Option<&Bound<'_, PyList>>,
        nested_tree: Option<&Bound<'_, PyAny>>,
        exact_rules: Option<&Bound<'_, PyList>>,
        predicates: Option<Vec<NativePredicate<'_>>>,
        dataset_rules: Option<Vec<NativeDatasetRule<'_>>>,
        rejected_names: Option<Vec<(String, usize)>>,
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
            rejected_names,
        )?;
        Ok(Self {
            schema,
            nested,
            python_keys,
            arrow: ArrowSchemaState::default(),
        })
    }

    #[pyo3(signature = (source, max_errors=100, memory_budget=67_108_864, max_batches=None, workers=1, summarize=false, *, after_batch=None, max_logical_visits=None))]
    #[allow(clippy::too_many_arguments)]
    fn validate_many(
        &self,
        source: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        max_batches: Option<usize>,
        workers: usize,
        summarize: bool,
        after_batch: Option<Py<PyAny>>,
        max_logical_visits: Option<usize>,
    ) -> PyResult<Py<PyTuple>> {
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
                    summarize,
                },
                max_batches,
                workers,
                summarize,
                after_batch,
                max_logical_visits,
            },
        )
    }

    #[pyo3(signature = (metadata, *, max_errors=100, memory_budget=67_108_864, summarize=false, text_sources=None))]
    fn check_schema(
        &self,
        metadata: &Bound<'_, PyAny>,
        max_errors: usize,
        memory_budget: usize,
        summarize: bool,
        text_sources: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Py<PyTuple>> {
        let selection = text_sources
            .map(|sources| {
                arrow::text::Selection::new(&self.schema, self.nested.is_some(), sources)
            })
            .transpose()?;
        arrow::check_schema(
            &self.schema,
            self.nested.as_ref(),
            metadata,
            selection.as_ref(),
            SchemaRequest {
                max_errors,
                memory_budget,
                summarize,
            },
        )
    }

    fn next_checked_array<'py>(
        &self,
        py: Python<'py>,
        mut source: PyRefMut<'py, RawSource>,
        projected: &SourceSchema,
        probe: bool,
    ) -> PyResult<(bool, Option<Bound<'py, PyCapsule>>)> {
        let layout = self.arrow.import_schema(&self.schema, self.nested.as_ref());
        source.next_checked_array(py, projected, layout, probe)
    }

    #[getter]
    fn retained_rule_bytes(&self) -> usize {
        self.schema.prepared_scalar_bytes()
            + self
                .schema
                .predicates()
                .map_or(0, licanius_core::predicate::Plan::retained_bytes)
            + self
                .schema
                .dataset()
                .map_or(0, licanius_core::dataset::Plan::retained_bytes)
    }

    fn field_name_blocker(&self) -> Option<Vec<usize>> {
        if let Some(tree) = &self.nested {
            // Common valid schemas need no traversal state. The search follows
            // declaration order and visits shared definitions only once.
            if !tree.names().iter().any(|name| name.contains('\0')) {
                return None;
            }
            let mut path = Vec::new();
            find_unrepresentable_name(tree, tree.root(), &mut HashSet::new(), &mut path)
                .then_some(path)
        } else {
            self.schema
                .fields()
                .iter()
                .position(|field| field.name.contains('\0'))
                .map(|index| vec![index])
        }
    }

    fn text_capability(
        &self,
        text_sources: &Bound<'_, PyDict>,
    ) -> PyResult<Option<(&'static str, Vec<usize>)>> {
        if self.nested.is_some() {
            return Ok(Some(("nested_arrow_text", Vec::new())));
        }
        for (index, field) in self.schema.fields().iter().enumerate() {
            let blocker = if field.name.contains('\0') {
                Some("arrow_field_name")
            } else {
                arrow::text::column_blocker(
                    &self.schema,
                    index,
                    text_sources.contains(field.name.as_str())?,
                )
            };
            if let Some(feature) = blocker {
                return Ok(Some((feature, vec![index])));
            }
        }
        Ok(None)
    }

    #[pyo3(signature = (source, *, text_sources, max_errors=100, memory_budget=67_108_864, max_batches=None, workers=1, summarize=false, max_output_bytes=None, output_schema_bytes=None, defer_output_limit=false))]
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
        output_schema_bytes: Option<usize>,
        defer_output_limit: bool,
    ) -> PyResult<(Py<PyTuple>, Option<Py<PyAny>>)> {
        self.require_no_dataset_rules()?;
        let selection =
            arrow::text::Selection::new(&self.schema, self.nested.is_some(), text_sources)?;
        arrow::text::run(
            &self.schema,
            selection,
            self.python_keys.report_names(),
            source,
            ArrowRequest {
                metadata: SchemaRequest {
                    max_errors,
                    memory_budget,
                    summarize,
                },
                max_batches,
                workers,
                summarize,
                after_batch: None,
                max_logical_visits: None,
            },
            match (max_output_bytes, output_schema_bytes) {
                (Some(limit), Some(bytes)) => Some((limit, bytes)),
                (None, None) => None,
                _ => {
                    return Err(pyo3::exceptions::PyValueError::new_err(
                        "Arrow normalization requires both table and schema byte limits",
                    ));
                }
            },
            defer_output_limit,
        )
    }

    fn estimate_metadata(
        &self,
        py: Python<'_>,
        max_errors: usize,
        text_sources: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Py<PyDict>> {
        let selection = match text_sources {
            Some(sources) => {
                self.require_no_dataset_rules()?;
                Some(arrow::text::Selection::new(
                    &self.schema,
                    self.nested.is_some(),
                    sources,
                )?)
            }
            None => None,
        };
        arrow::estimate::metadata_fields(py, self.nested.is_some(), max_errors, selection.as_ref())
    }

    fn estimate_arrow_text(
        &self,
        text_sources: &Bound<'_, PyAny>,
        mode: &str,
        max_errors: usize,
        workers: usize,
        summarize: bool,
    ) -> PyResult<Py<PyDict>> {
        self.require_no_dataset_rules()?;
        crate::validate_count(max_errors)?;
        let selection =
            arrow::text::Selection::new(&self.schema, self.nested.is_some(), text_sources)?;
        let fields =
            arrow::estimate::text_fields(&self.schema, &selection, max_errors, workers, summarize)?;
        workspace_estimate_to_dict(text_sources.py(), mode, fields)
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

impl ArrowPlan {
    fn require_no_dataset_rules(&self) -> PyResult<()> {
        if self.schema.dataset().is_some() {
            return Err(crate::NativeUnsupportedInputError::new_err(
                "dataset rules require strict Arrow validation",
            ));
        }
        Ok(())
    }
}

// Arrow C Data and C Stream carry field names as NUL-terminated strings.
fn find_unrepresentable_name(
    tree: &NestedSchema,
    node: &Node,
    seen: &mut HashSet<*const Node>,
    path: &mut Vec<usize>,
) -> bool {
    if !seen.insert(std::ptr::from_ref(node)) {
        return false;
    }
    match node {
        Node::Struct { fields, .. } => {
            for (index, field) in fields.iter().enumerate() {
                let name = tree.name(field.name_id);
                path.push(index);
                if name.contains('\0') || find_unrepresentable_name(tree, &field.node, seen, path) {
                    return true;
                }
                path.pop();
            }
            false
        }
        Node::Nullable { inner, .. } => find_unrepresentable_name(tree, inner, seen, path),
        Node::List { item, .. } => find_unrepresentable_name(tree, item, seen, path),
        Node::Scalar { .. } => false,
    }
}
