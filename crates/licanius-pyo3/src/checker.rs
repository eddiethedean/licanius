//! Format-independent schema checking shared by the combined build and adapters.
use licanius_engine::{
    ScalarType, dataset, exact_rules::ExactRules, numeric::FieldRules, predicate,
    scalar_rules::RULE_SCHEMA_BYTES, schema::ScalarSchema,
};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyList, PyString};

use crate::host::HostSchema;

use crate::{
    declarations::{
        NativeDatasetRule, NativeFieldDeclaration, NativePredicate, NativeStorageDeclaration,
        Storage, decode_dataset_rules, decode_fields, decode_predicates, decode_scalar_rules,
        decode_storage,
    },
    exact_declarations,
    nested::decode_tree,
    scalar_declarations::InputBudget,
};

fn validate_storage(storage: Storage, primitive: ScalarType) -> Result<(), &'static str> {
    use ScalarType::*;
    if primitive.is_variable() && storage != Storage::Flat {
        return Err("variable-width value types require flat Arrow storage");
    }
    match storage {
        Storage::Flat
        | Storage::Dictionary(Int8 | Int16 | Int32 | Int64 | UInt8 | UInt16 | UInt32 | UInt64)
        | Storage::RunEnd(Int16 | Int32 | Int64) => Ok(()),
        Storage::Dictionary(_) => Err("dictionary keys require an integer type"),
        Storage::RunEnd(_) => Err("run ends require Int16, Int32 or Int64"),
    }
}

/// Check declarations using owned logical rules while the temporary Python data is attached.
#[pyfunction]
#[pyo3(signature = (fields, storage=None, scalar_rules=None, nested_tree=None, exact_rules=None, predicates=None, dataset_rules=None))]
#[allow(clippy::too_many_arguments)]
pub fn check_schema_description(
    py: Python<'_>,
    fields: Vec<NativeFieldDeclaration>,
    storage: Option<Vec<NativeStorageDeclaration>>,
    scalar_rules: Option<&Bound<'_, PyList>>,
    nested_tree: Option<&Bound<'_, PyAny>>,
    exact_rules: Option<&Bound<'_, PyList>>,
    predicates: Option<Vec<NativePredicate<'_>>>,
    dataset_rules: Option<Vec<NativeDatasetRule<'_>>>,
) -> PyResult<()> {
    prepare_host_schema(
        py,
        fields,
        storage,
        scalar_rules,
        nested_tree,
        exact_rules,
        predicates,
        dataset_rules,
    )
    .map(drop)
}

/// Decode checked rules without constructing any source layout or export state.
#[allow(clippy::too_many_arguments)]
pub fn prepare_host_schema(
    py: Python<'_>,
    fields: Vec<NativeFieldDeclaration>,
    storage: Option<Vec<NativeStorageDeclaration>>,
    scalar_rules: Option<&Bound<'_, PyList>>,
    nested_tree: Option<&Bound<'_, PyAny>>,
    exact_rules: Option<&Bound<'_, PyList>>,
    predicates: Option<Vec<NativePredicate<'_>>>,
    dataset_rules: Option<Vec<NativeDatasetRule<'_>>>,
) -> PyResult<(HostSchema, Vec<Py<PyString>>)> {
    let (fields, keys) = decode_fields(py, fields)?;
    let storage = decode_storage(storage)?;
    if !storage.is_empty() && storage.len() != fields.len() {
        return Err(PyValueError::new_err(
            "Arrow storage count must match declared field count",
        ));
    }
    for (field, layout) in fields.iter().zip(&storage) {
        validate_storage(*layout, field.primitive).map_err(PyValueError::new_err)?;
    }
    let mut budget = InputBudget::new();
    let rules = decode_scalar_rules(scalar_rules, &fields, &mut budget)?;
    let schema = ScalarSchema::compile(fields, rules).map_err(PyValueError::new_err)?;
    let exact = exact_rules
        .map(|rules| {
            exact_declarations::compile::<ExactRules>(rules, schema.fields().len(), &mut budget)
        })
        .transpose()?
        .unwrap_or_default();
    let encoded = |index| storage.get(index).copied().unwrap_or_default() != Storage::Flat;
    let exact_rule = |index: usize| exact.get(index).and_then(Option::as_deref);
    if !exact.is_empty() {
        let overflow = || PyValueError::new_err("prepared rules exceed the schema size limit");
        let mut retained = exact
            .capacity()
            .checked_mul(size_of::<Option<Box<ExactRules>>>())
            .and_then(|bytes| bytes.checked_add(schema.prepared_scalar_bytes()))
            .ok_or_else(overflow)?;
        for (index, rule) in exact.iter().enumerate() {
            let Some(rule) = rule else { continue };
            let field = &schema.fields()[index];
            if field.primitive != ScalarType::Int32
                || field.lower.is_some()
                || field.upper.is_some()
                || field.rules != FieldRules::default()
                || schema.scalar_rules(index).is_some()
                || encoded(index)
            {
                return Err(PyValueError::new_err(
                    "exact scalar requires an unencoded, reserved field slot",
                ));
            }
            retained = retained
                .checked_add(size_of::<ExactRules>() + rule.retained_bytes())
                .filter(|&bytes| bytes <= RULE_SCHEMA_BYTES)
                .ok_or_else(overflow)?;
        }
    }
    let nested = nested_tree
        .map(|tree| decode_tree(tree, schema.fields().len()))
        .transpose()?;
    let max_name = nested
        .as_ref()
        .map_or_else(
            || schema.fields().iter().map(|field| field.name.len()).max(),
            |tree| tree.names().iter().map(String::len).max(),
        )
        .unwrap_or(0);
    let flat_field = |name: &str| {
        let index = schema.field_index(name)?;
        Some((index, schema.fields()[index].nullable))
    };
    let predicate = predicates
        .as_deref()
        .filter(|items| !items.is_empty())
        .map(|items| {
            predicate::Plan::compile(
                nested.as_ref(),
                flat_field,
                |left, right, op| {
                    let operand = |index: usize| predicate::OperandType {
                        primitive: schema.fields()[index].primitive,
                        exact: exact_rule(index).map(ExactRules::layout),
                        encoded: encoded(index),
                    };
                    predicate::check_operand_types(operand(left), operand(right), op)
                },
                decode_predicates(items, max_name)?,
            )
            .map_err(PyValueError::new_err)
        })
        .transpose()?;
    if let Some(items) = dataset_rules.as_deref().filter(|items| !items.is_empty()) {
        dataset::Plan::compile(
            nested.as_ref(),
            flat_field,
            |index| {
                Some(dataset::OperandSpec {
                    primitive: schema.fields().get(index)?.primitive,
                    exact: exact_rule(index).map(|rule| rule.layout().kind),
                    encoded: encoded(index),
                })
            },
            |id| predicate.as_ref().is_some_and(|plan| plan.contains_id(id)),
            decode_dataset_rules(items, max_name)?,
        )
        .map_err(PyValueError::new_err)?;
    }
    Ok((
        HostSchema::new(schema, storage, exact, nested, predicate),
        keys,
    ))
}
