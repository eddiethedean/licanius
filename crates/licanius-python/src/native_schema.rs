//! Prepare the transitional combined native schema.
use licanius_core::CompiledSchema;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyList};

pub(super) use crate::arrow_schema::{
    NativeDatasetRule, NativeFieldDeclaration, NativePredicate, NativeStorageDeclaration,
};
use crate::{
    arrow,
    arrow_schema::{self, PythonFieldKeys},
    nested_schema::NestedDeclaration,
    rows,
};

#[pyclass(module = "licanius._native", frozen)]
pub(crate) struct NativeSchema {
    pub(super) schema: CompiledSchema,
    pub(super) nested: Option<NestedDeclaration>,
    pub(super) flat_predicate_host: Option<NestedDeclaration>,
    pub(super) arrow: arrow::ArrowSchemaState,
    pub(super) python_keys: PythonFieldKeys,
    pub(super) row_schema: rows::PreparedSchema,
}

impl NativeSchema {
    pub(super) fn host_tree(&self) -> Option<&NestedDeclaration> {
        self.nested.as_ref().or(self.flat_predicate_host.as_ref())
    }

    #[allow(clippy::too_many_arguments)]
    pub(super) fn from_declarations(
        py: Python<'_>,
        fields: Vec<NativeFieldDeclaration>,
        storage: Option<Vec<NativeStorageDeclaration>>,
        scalar_rules: Option<&Bound<'_, pyo3::types::PyList>>,
        nested_tree: Option<&Bound<'_, PyAny>>,
        exact_rules: Option<&Bound<'_, PyList>>,
        predicates: Option<Vec<NativePredicate<'_>>>,
        dataset_rules: Option<Vec<NativeDatasetRule<'_>>>,
    ) -> PyResult<Self> {
        let (schema, nested, python_keys) = arrow_schema::prepare(
            py,
            fields,
            storage,
            scalar_rules,
            nested_tree,
            exact_rules,
            predicates,
            dataset_rules,
        )?;
        let nested = nested
            .map(|tree| NestedDeclaration::prepare(py, tree, &schema))
            .transpose()?;
        let flat_predicate_host = if nested.is_none() && schema.predicates().is_some() {
            Some(NestedDeclaration::flat(
                py,
                &schema,
                &python_keys.field_keys,
            )?)
        } else {
            None
        };
        let row_schema = rows::PreparedSchema::new(py, &schema, &python_keys.field_keys, None)?;
        Ok(Self {
            schema,
            nested,
            flat_predicate_host,
            arrow: arrow::ArrowSchemaState::default(),
            python_keys,
            row_schema,
        })
    }
}
