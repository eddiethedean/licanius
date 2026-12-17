//! Compile the native schema and prepare source-specific schema views.
use licanius_core::{
    ArrowStorage, Bound as NumericBound, BoundValue, CompiledSchema, FieldRules, FieldSpec,
    PrimitiveType, ScalarRuleDeclaration,
};
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyList, PyString};

use crate::{
    arrow, exact_declarations, nested_schema::NestedDeclaration, rows, scalar_declarations,
};

type PredicateNames<'py> = Vec<Bound<'py, PyString>>;
type PredicateInstruction<'py> = (u8, usize, PredicateNames<'py>, PredicateNames<'py>);
pub(super) type NativePredicate<'py> = (
    Bound<'py, PyString>,
    PredicateNames<'py>,
    bool,
    Vec<PredicateInstruction<'py>>,
);

type DatasetBound = Option<(bool, Vec<u8>)>;
pub(super) type NativeDatasetRule<'py> = (
    String,
    String,
    Option<Bound<'py, PyString>>,
    Vec<Bound<'py, PyString>>,
    bool,
    bool,
    i128,
    DatasetBound,
    DatasetBound,
);

type BoundDeclaration = Option<(String, bool)>;
type NativeRuleDeclaration = (String, String);
pub(super) type NativeStorageDeclaration = Option<(String, String)>;
pub(super) type NativeFieldDeclaration = (
    Py<PyString>,
    String,
    bool,
    BoundDeclaration,
    BoundDeclaration,
    Vec<NativeRuleDeclaration>,
);

#[pyclass(module = "licanius._native", frozen)]
pub(crate) struct NativeSchema {
    pub(super) schema: CompiledSchema,
    pub(super) nested: Option<NestedDeclaration>,
    pub(super) flat_predicate_host: Option<NestedDeclaration>,
    pub(super) arrow: arrow::ArrowSchemaState,
    pub(super) python_keys: PythonFieldKeys,
    pub(super) row_schema: rows::PreparedSchema,
}

/// Owns the exact Python string objects used by row input and report rendering.
pub(super) struct PythonFieldKeys {
    field_keys: Vec<Py<PyString>>,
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

    pub(super) fn field_keys(&self) -> &[Py<PyString>] {
        &self.field_keys
    }

    pub(super) fn report_names(&self) -> &[Py<PyString>] {
        self.bounded_report_names
            .as_deref()
            .unwrap_or(&self.field_keys)
    }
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
            .map(|tree| NestedDeclaration::from_python(tree, &schema))
            .transpose()?;
        if let Some(predicates) = predicates.filter(|entries| !entries.is_empty()) {
            let plan = compile_predicates(&schema, nested.as_ref(), &predicates)?;
            schema.set_predicates(plan);
        }
        if let Some(rules) = dataset_rules.filter(|rules| !rules.is_empty()) {
            use licanius_core::dataset::{Declaration, Plan};
            // Keep Python references borrowed until binding. A repeated oversized
            // external name must not be copied into every rule and key tuple.
            let max_name = max_name_bytes(&schema, nested.as_ref());
            fn operand<'a>(name: &'a Bound<'_, PyString>, max_name: usize) -> PyResult<&'a str> {
                let name = name.cast_exact::<PyString>()?;
                if name.len()? > max_name {
                    return Err(PyValueError::new_err("unknown dataset field"));
                }
                name.to_str()
            }
            let decode = |value: &DatasetBound| {
                value
                    .as_ref()
                    .map(|(decimal, bytes)| {
                        let bytes = bytes
                            .as_slice()
                            .try_into()
                            .map_err(|_| PyValueError::new_err("invalid dataset bound width"))?;
                        Ok::<_, PyErr>((*decimal, bytes))
                    })
                    .transpose()
            };
            let declarations = rules
                .iter()
                .map(|rule| {
                    let (kind, id, field, keys, fail_null, strict, step, lower, upper) = rule;
                    Ok(Declaration {
                        kind,
                        id,
                        field: field
                            .as_ref()
                            .map(|name| operand(name, max_name))
                            .transpose()?,
                        keys: keys
                            .iter()
                            .map(|name| operand(name, max_name))
                            .collect::<PyResult<_>>()?,
                        fail_null: *fail_null,
                        strict: *strict,
                        step: *step,
                        lower: decode(lower)?,
                        upper: decode(upper)?,
                    })
                })
                .collect::<PyResult<_>>()?;
            let plan = Plan::compile(
                &schema,
                nested.as_ref().map(|tree| &tree.logical),
                declarations,
            )
            .map_err(PyValueError::new_err)?;
            schema.set_dataset(plan);
        }
        let flat_predicate_host = if nested.is_none() && schema.predicates().is_some() {
            Some(NestedDeclaration::flat(py, &schema, &field_keys)?)
        } else {
            None
        };
        let row_schema = rows::PreparedSchema::new(py, &schema, &field_keys)?;
        let python_keys = PythonFieldKeys::new(py, &schema, field_keys)?;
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

fn max_name_bytes(schema: &CompiledSchema, nested: Option<&NestedDeclaration>) -> usize {
    nested
        .map_or_else(
            || schema.fields().iter().map(|field| field.name.len()).max(),
            |tree| tree.logical.names().iter().map(String::len).max(),
        )
        .unwrap_or(0)
}

fn compile_predicates(
    schema: &CompiledSchema,
    nested: Option<&NestedDeclaration>,
    declarations: &[NativePredicate<'_>],
) -> PyResult<licanius_core::predicate::Plan> {
    let logical = nested.map(|tree| &tree.logical);
    let max_name = max_name_bytes(schema, nested);
    fn names<'a>(names: &'a [Bound<'_, PyString>], max_name: usize) -> PyResult<Vec<&'a str>> {
        names
            .iter()
            .map(|name| {
                let name = name.cast_exact::<PyString>()?;
                if name.len()? > max_name {
                    return Err(PyValueError::new_err("unknown predicate field path"));
                }
                name.to_str()
            })
            .collect()
    }
    let lowered = declarations
        .iter()
        .map(|(id, scope, fail_null, instructions)| {
            let id = id.cast_exact::<PyString>()?;
            if id.len()? > 64 {
                return Err(PyValueError::new_err("invalid predicate rule ID"));
            }
            let instructions = instructions
                .iter()
                .map(|(op, arity, left, right)| {
                    Ok((*op, *arity, names(left, max_name)?, names(right, max_name)?))
                })
                .collect::<PyResult<_>>()?;
            Ok((
                id.to_str()?,
                names(scope, max_name)?,
                *fail_null,
                instructions,
            ))
        })
        .collect::<PyResult<_>>()?;
    licanius_core::predicate::Plan::compile(schema, logical, lowered).map_err(PyValueError::new_err)
}

fn compile_declarations(
    py: Python<'_>,
    fields: Vec<NativeFieldDeclaration>,
    storage: Option<Vec<NativeStorageDeclaration>>,
    scalar_rules: Option<&Bound<'_, PyList>>,
    budget: &mut scalar_declarations::InputBudget,
) -> PyResult<(CompiledSchema, Vec<Py<PyString>>)> {
    let mut compiled = Vec::new();
    compiled
        .try_reserve_exact(fields.len())
        .map_err(|_| PyMemoryError::new_err("could not allocate compiled schema fields"))?;
    let mut field_keys = Vec::new();
    field_keys
        .try_reserve_exact(fields.len())
        .map_err(|_| PyMemoryError::new_err("could not reserve compiled field keys"))?;
    for (key, primitive_name, nullable, lower, upper, rules) in fields {
        let name = key
            .bind(py)
            .as_any()
            .cast_exact::<PyString>()
            .map_err(|_| PyValueError::new_err("field name must be an exact str"))?
            .to_str()?
            .to_owned();
        // Retain the immutable schema's own key object; do not intern any names.
        field_keys.push(key);
        let primitive = PrimitiveType::parse(&primitive_name).map_err(PyValueError::new_err)?;
        let lower = parse_bound(lower, primitive)?;
        let upper = parse_bound(upper, primitive)?;
        let mut compiled_rules = FieldRules::default();
        for (kind, value) in rules {
            let parsed = parse_rule_value(&value, primitive)?;
            let target = match kind.as_str() {
                "eq" => &mut compiled_rules.equal,
                "ne" => &mut compiled_rules.not_equal,
                "multiple_of" => &mut compiled_rules.multiple_of,
                _ => return Err(PyValueError::new_err("unknown numeric constraint")),
            };
            if target.replace(parsed).is_some() {
                return Err(PyValueError::new_err(
                    "duplicate compiled numeric constraint",
                ));
            }
        }
        compiled.push(FieldSpec {
            name,
            primitive,
            nullable,
            lower,
            upper,
            rules: compiled_rules,
        });
    }
    let storage = storage
        .unwrap_or_default()
        .into_iter()
        .map(|layout| {
            let Some((kind, width)) = layout else {
                return Ok(ArrowStorage::Flat);
            };
            let width = PrimitiveType::parse(&width).map_err(PyValueError::new_err)?;
            match kind.as_str() {
                "dictionary" => Ok(ArrowStorage::Dictionary(width)),
                "run_end" => Ok(ArrowStorage::RunEndEncoded(width)),
                _ => Err(PyValueError::new_err("unknown Arrow storage marker")),
            }
        })
        .collect::<PyResult<Vec<_>>>()?;
    let mut rules = Vec::new();
    if let Some(scalar_rules) = scalar_rules {
        if scalar_rules.len() != compiled.len() {
            return Err(PyValueError::new_err(
                "scalar rule count must match declared fields",
            ));
        }
        budget.charge(ScalarRuleDeclaration::table_bytes(scalar_rules.len()))?;
        rules
            .try_reserve_exact(scalar_rules.len())
            .map_err(|_| PyMemoryError::new_err("could not reserve scalar rule declarations"))?;
        budget.charge(ScalarRuleDeclaration::table_bytes(
            rules.capacity() - scalar_rules.len(),
        ))?;
        for (rule, field) in scalar_rules.iter().zip(&compiled) {
            let declaration = if rule.is_none() {
                None
            } else {
                Some(scalar_declarations::parse(
                    rule.cast_exact::<pyo3::types::PyDict>()?,
                    field.primitive,
                    budget,
                )?)
            };
            rules.push(declaration);
        }
    }
    let schema = CompiledSchema::with_scalar_rules(compiled, storage, rules)
        .map_err(PyValueError::new_err)?;
    Ok((schema, field_keys))
}

fn parse_bound(
    bound: Option<(String, bool)>,
    primitive: PrimitiveType,
) -> PyResult<Option<NumericBound>> {
    let Some((value, inclusive)) = bound else {
        return Ok(None);
    };
    let parsed =
        match primitive {
            PrimitiveType::UInt8
            | PrimitiveType::UInt16
            | PrimitiveType::UInt32
            | PrimitiveType::UInt64 => BoundValue::Integer(
                value
                    .parse::<u64>()
                    .map_err(|_| PyValueError::new_err("integer bound is outside UInt64 domain"))?,
            ),
            PrimitiveType::Int8
            | PrimitiveType::Int16
            | PrimitiveType::Int32
            | PrimitiveType::Int64 => BoundValue::Signed(value.parse::<i64>().map_err(|_| {
                PyValueError::new_err("signed integer bound is outside Int64 domain")
            })?),
            PrimitiveType::Float32 | PrimitiveType::Float64 => BoundValue::Float(
                value
                    .parse::<f64>()
                    .map_err(|_| PyValueError::new_err("invalid Float64 bound"))?,
            ),
            PrimitiveType::Bool => {
                return Err(PyValueError::new_err(
                    "Bool fields do not accept numeric bounds",
                ));
            }
            _ => {
                return Err(PyValueError::new_err(
                    "variable-width scalars do not accept numeric bounds",
                ));
            }
        };
    Ok(Some(NumericBound {
        value: parsed,
        inclusive,
    }))
}

fn parse_rule_value(value: &str, primitive: PrimitiveType) -> PyResult<BoundValue> {
    match primitive {
        PrimitiveType::UInt8
        | PrimitiveType::UInt16
        | PrimitiveType::UInt32
        | PrimitiveType::UInt64 => value
            .parse::<u64>()
            .map(BoundValue::Integer)
            .map_err(|_| PyValueError::new_err("invalid unsigned numeric constraint")),
        PrimitiveType::Int8
        | PrimitiveType::Int16
        | PrimitiveType::Int32
        | PrimitiveType::Int64 => value
            .parse::<i64>()
            .map(BoundValue::Signed)
            .map_err(|_| PyValueError::new_err("invalid signed numeric constraint")),
        PrimitiveType::Float32 | PrimitiveType::Float64 => value
            .parse::<f64>()
            .map(BoundValue::Float)
            .map_err(|_| PyValueError::new_err("invalid floating numeric constraint")),
        PrimitiveType::Bool => match value {
            "true" => Ok(BoundValue::Boolean(true)),
            "false" => Ok(BoundValue::Boolean(false)),
            _ => Err(PyValueError::new_err(
                "Bool Eq/Ne constraints require true or false",
            )),
        },
        _ => Err(PyValueError::new_err(
            "variable-width scalars do not accept numeric rules",
        )),
    }
}
