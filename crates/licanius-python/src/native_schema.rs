//! Compile the native schema and prepare source-specific schema views.
use licanius_core::exact::{ExactRules, IntervalDeclaration, OrderedDeclaration};
use licanius_core::{
    ArrowStorage, Bound as NumericBound, BoundValue, CompiledSchema, FieldRules, FieldSpec,
    PrimitiveType, ScalarRuleDeclaration,
};
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyString};

use crate::{arrow, nested_schema::NestedDeclaration, rows, scalar_declarations};

pub(super) type ExactDeclaration = (
    String,
    Option<OrderedDeclaration>,
    Option<IntervalDeclaration>,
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
    pub(super) fn from_declarations(
        py: Python<'_>,
        fields: Vec<NativeFieldDeclaration>,
        storage: Option<Vec<NativeStorageDeclaration>>,
        scalar_rules: Option<&Bound<'_, pyo3::types::PyList>>,
        nested_tree: Option<&Bound<'_, PyAny>>,
        exact_rules: Option<Vec<Option<ExactDeclaration>>>,
    ) -> PyResult<Self> {
        let (mut schema, field_keys) = compile_declarations(py, fields, storage, scalar_rules)?;
        if let Some(exact_rules) = exact_rules {
            let mut prepared = Vec::new();
            prepared
                .try_reserve_exact(exact_rules.len())
                .map_err(|_| PyMemoryError::new_err("could not reserve exact scalar rules"))?;
            for rule in exact_rules {
                prepared.push(
                    rule.map(|(format, ordered, interval)| {
                        ExactRules::new(format, ordered, interval).map(Box::new)
                    })
                    .transpose()
                    .map_err(PyValueError::new_err)?,
                );
            }
            schema = schema
                .with_exact_rules(prepared)
                .map_err(PyValueError::new_err)?;
        }
        let nested = nested_tree
            .map(|tree| NestedDeclaration::from_python(tree, &schema))
            .transpose()?;
        let row_schema = rows::PreparedSchema::new(py, &schema, &field_keys)?;
        let python_keys = PythonFieldKeys::new(py, &schema, field_keys)?;
        Ok(Self {
            schema,
            nested,
            arrow: arrow::ArrowSchemaState::default(),
            python_keys,
            row_schema,
        })
    }
}

fn compile_declarations(
    py: Python<'_>,
    fields: Vec<NativeFieldDeclaration>,
    storage: Option<Vec<NativeStorageDeclaration>>,
    scalar_rules: Option<&Bound<'_, pyo3::types::PyList>>,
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
        let mut budget = scalar_declarations::InputBudget::new();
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
                    &mut budget,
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
