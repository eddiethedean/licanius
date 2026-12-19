//! Compile the native schema and prepare source-specific schema views.
use licanius_core::{ArrowStorage, CompiledSchema, FieldSpec};
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyList, PyString};

use licanius_core::nested::NestedSchema;
use licanius_pyo3::{exact_declarations, nested::decode_tree, scalar_declarations};

pub(super) use licanius_pyo3::declarations::{
    NativeDatasetRule, NativeFieldDeclaration, NativePredicate, NativeStorageDeclaration,
};
use licanius_pyo3::declarations::{
    Storage, decode_dataset_rules, decode_fields, decode_predicates, decode_scalar_rules,
    decode_storage,
};

/// Owns the exact Python string objects used by row input and report rendering.
pub(super) struct PythonFieldKeys {
    pub(super) field_keys: Vec<Py<PyString>>,
    bounded_report_names: Option<Vec<Py<PyString>>>,
}

impl PythonFieldKeys {
    fn new(
        py: Python<'_>,
        schema: &CompiledSchema,
        field_keys: Vec<Py<PyString>>,
    ) -> PyResult<Self> {
        // Most schemas can reuse their immutable Python field keys verbatim.
        // Only schemas with long names need a separate bounded display table.
        let bounded_report_names = if schema.fields().iter().any(|field| field.name.len() > 256) {
            let mut names = Vec::new();
            names
                .try_reserve_exact(field_keys.len())
                .map_err(|_| PyMemoryError::new_err("could not reserve report field names"))?;
            for (field, key) in schema.fields().iter().zip(&field_keys) {
                let name = if field.name.len() <= 256 {
                    key.clone_ref(py)
                } else {
                    let bounded = licanius_core::BoundedText::<256>::new(&field.name);
                    PyString::new(py, bounded.as_str()).unbind()
                };
                names.push(name);
            }
            Some(names)
        } else {
            None
        };
        Ok(Self {
            field_keys,
            bounded_report_names,
        })
    }

    pub(super) fn report_names(&self) -> &[Py<PyString>] {
        self.bounded_report_names
            .as_deref()
            .unwrap_or(&self.field_keys)
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn prepare(
    py: Python<'_>,
    fields: Vec<NativeFieldDeclaration>,
    storage: Option<Vec<NativeStorageDeclaration>>,
    scalar_rules: Option<&Bound<'_, pyo3::types::PyList>>,
    nested_tree: Option<&Bound<'_, PyAny>>,
    exact_rules: Option<&Bound<'_, PyList>>,
    predicates: Option<Vec<NativePredicate<'_>>>,
    dataset_rules: Option<Vec<NativeDatasetRule<'_>>>,
    rejected_names: Option<Vec<(String, usize)>>,
) -> PyResult<(CompiledSchema, Option<NestedSchema>, PythonFieldKeys)> {
    let mut budget = scalar_declarations::InputBudget::new();
    let (mut schema, field_keys) =
        compile_declarations(py, fields, storage, scalar_rules, &mut budget)?;
    if let Some(exact_rules) = exact_rules {
        let prepared =
            exact_declarations::compile(exact_rules, schema.fields().len(), &mut budget)?;
        schema = schema
            .with_exact_rules(prepared)
            .map_err(PyValueError::new_err)?;
    }
    let nested = nested_tree
        .map(|tree| {
            decode_tree(tree, schema.fields().len()).and_then(|logical| {
                NestedSchema::from_logical(logical, &schema)
                    .map_err(|error| PyValueError::new_err(error.to_string()))
            })
        })
        .transpose()?;
    if let Some(predicates) = predicates.filter(|entries| !entries.is_empty()) {
        let plan = compile_predicates(&schema, nested.as_ref(), &predicates)?;
        schema.set_predicates(plan);
    }
    if let Some(rules) = dataset_rules.filter(|rules| !rules.is_empty()) {
        use licanius_core::dataset::Plan;
        let max_name = max_name_bytes(&schema, nested.as_ref());
        let declarations = decode_dataset_rules(&rules, max_name)?;
        let plan =
            Plan::compile(&schema, nested.as_ref(), declarations).map_err(PyValueError::new_err)?;
        schema.set_dataset(plan);
    }
    if let Some(names) = rejected_names.filter(|names| !names.is_empty()) {
        // Rejected spellings name top-level declarations and must not collide
        // with an accepted top-level name.
        let declarations = nested
            .as_ref()
            .map_or(schema.fields().len(), NestedSchema::root_field_count);
        let declared = |name: &str| match &nested {
            Some(tree) => tree.root_field_index(name).is_some(),
            None => schema.field_index(name).is_some(),
        };
        if names.iter().any(|(name, _)| declared(name)) {
            return Err(PyValueError::new_err(
                "a rejected field name cannot also be declared",
            ));
        }
        let mut owned = Vec::new();
        owned
            .try_reserve_exact(names.len())
            .map_err(|_| PyMemoryError::new_err("could not reserve rejected field names"))?;
        owned.extend(
            names
                .into_iter()
                .map(|(name, index)| (name.into_boxed_str(), index)),
        );
        schema
            .set_rejected_names(owned, declarations)
            .map_err(PyValueError::new_err)?;
    }
    let python_keys = PythonFieldKeys::new(py, &schema, field_keys)?;
    Ok((schema, nested, python_keys))
}
fn max_name_bytes(schema: &CompiledSchema, nested: Option<&NestedSchema>) -> usize {
    nested
        .map_or_else(
            || schema.fields().iter().map(|field| field.name.len()).max(),
            |tree| tree.names().iter().map(String::len).max(),
        )
        .unwrap_or(0)
}

fn compile_predicates(
    schema: &CompiledSchema,
    nested: Option<&NestedSchema>,
    declarations: &[NativePredicate<'_>],
) -> PyResult<licanius_core::predicate::Plan> {
    let logical = nested;
    let max_name = max_name_bytes(schema, nested);
    let lowered = decode_predicates(declarations, max_name)?;
    licanius_core::predicate::Plan::compile(schema, logical, lowered).map_err(PyValueError::new_err)
}

fn compile_declarations(
    py: Python<'_>,
    fields: Vec<NativeFieldDeclaration>,
    storage: Option<Vec<NativeStorageDeclaration>>,
    scalar_rules: Option<&Bound<'_, PyList>>,
    budget: &mut scalar_declarations::InputBudget,
) -> PyResult<(CompiledSchema, Vec<Py<PyString>>)> {
    let (compiled, field_keys) = decode_fields(py, fields)?;
    let storage = decode_storage(storage)?
        .into_iter()
        .map(|entry| match entry {
            Storage::Flat => ArrowStorage::Flat,
            Storage::Dictionary(kind) => ArrowStorage::Dictionary(kind.into()),
            Storage::RunEnd(kind) => ArrowStorage::RunEndEncoded(kind.into()),
        })
        .collect();
    let rules = decode_scalar_rules(scalar_rules, &compiled, budget)?;
    let compiled = compiled
        .into_iter()
        .map(|field| FieldSpec {
            name: field.name,
            primitive: field.primitive.into(),
            nullable: field.nullable,
            lower: field.lower,
            upper: field.upper,
            rules: field.rules,
        })
        .collect();
    let schema = CompiledSchema::with_scalar_rules(compiled, storage, rules)
        .map_err(PyValueError::new_err)?;
    Ok((schema, field_keys))
}
