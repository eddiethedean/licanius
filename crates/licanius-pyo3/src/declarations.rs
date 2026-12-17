//! Decode Python declarations into owned engine types.
use licanius_engine::{
    ScalarType,
    numeric::{Bound as NumericBound, BoundValue, FieldRules},
    scalar_rules::ScalarRuleDeclaration,
    schema::FieldSpec,
};
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyList, PyString};

use crate::scalar_declarations::{self, InputBudget};

type PredicateNames<'py> = Vec<Bound<'py, PyString>>;
type PredicateInstruction<'py> = (u8, usize, PredicateNames<'py>, PredicateNames<'py>);
pub type NativePredicate<'py> = (
    Bound<'py, PyString>,
    PredicateNames<'py>,
    bool,
    Vec<PredicateInstruction<'py>>,
);

pub type DatasetBound = Option<(bool, Vec<u8>)>;
pub type NativeDatasetRule<'py> = (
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
pub type NativeStorageDeclaration = Option<(String, String)>;
pub type NativeFieldDeclaration = (
    Py<PyString>,
    String,
    bool,
    BoundDeclaration,
    BoundDeclaration,
    Vec<NativeRuleDeclaration>,
);

pub fn decode_fields(
    py: Python<'_>,
    fields: Vec<NativeFieldDeclaration>,
) -> PyResult<(Vec<FieldSpec>, Vec<Py<PyString>>)> {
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
        let primitive = ScalarType::parse(&primitive_name).map_err(PyValueError::new_err)?;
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
    Ok((compiled, field_keys))
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum Storage {
    #[default]
    Flat,
    Dictionary(ScalarType),
    RunEnd(ScalarType),
}

pub fn decode_storage(storage: Option<Vec<NativeStorageDeclaration>>) -> PyResult<Vec<Storage>> {
    storage
        .unwrap_or_default()
        .into_iter()
        .map(|entry| {
            let Some((kind, width)) = entry else {
                return Ok(Storage::Flat);
            };
            let width = ScalarType::parse(&width).map_err(PyValueError::new_err)?;
            match kind.as_str() {
                "dictionary" => Ok(Storage::Dictionary(width)),
                "run_end" => Ok(Storage::RunEnd(width)),
                _ => Err(PyValueError::new_err("unknown Arrow storage marker")),
            }
        })
        .collect()
}

pub fn decode_scalar_rules(
    scalar_rules: Option<&Bound<'_, PyList>>,
    fields: &[FieldSpec],
    budget: &mut InputBudget,
) -> PyResult<Vec<Option<ScalarRuleDeclaration>>> {
    let mut rules = Vec::new();
    if let Some(scalar_rules) = scalar_rules {
        if scalar_rules.len() != fields.len() {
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
        for (rule, field) in scalar_rules.iter().zip(fields) {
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
    Ok(rules)
}

fn parse_bound(
    bound: Option<(String, bool)>,
    primitive: ScalarType,
) -> PyResult<Option<NumericBound>> {
    let Some((value, inclusive)) = bound else {
        return Ok(None);
    };
    let parsed = match primitive {
        ScalarType::UInt8 | ScalarType::UInt16 | ScalarType::UInt32 | ScalarType::UInt64 => {
            BoundValue::Integer(
                value
                    .parse::<u64>()
                    .map_err(|_| PyValueError::new_err("integer bound is outside UInt64 domain"))?,
            )
        }
        ScalarType::Int8 | ScalarType::Int16 | ScalarType::Int32 | ScalarType::Int64 => {
            BoundValue::Signed(value.parse::<i64>().map_err(|_| {
                PyValueError::new_err("signed integer bound is outside Int64 domain")
            })?)
        }
        ScalarType::Float32 | ScalarType::Float64 => BoundValue::Float(
            value
                .parse::<f64>()
                .map_err(|_| PyValueError::new_err("invalid Float64 bound"))?,
        ),
        ScalarType::Bool => {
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

fn parse_rule_value(value: &str, primitive: ScalarType) -> PyResult<BoundValue> {
    match primitive {
        ScalarType::UInt8 | ScalarType::UInt16 | ScalarType::UInt32 | ScalarType::UInt64 => value
            .parse::<u64>()
            .map(BoundValue::Integer)
            .map_err(|_| PyValueError::new_err("invalid unsigned numeric constraint")),
        ScalarType::Int8 | ScalarType::Int16 | ScalarType::Int32 | ScalarType::Int64 => value
            .parse::<i64>()
            .map(BoundValue::Signed)
            .map_err(|_| PyValueError::new_err("invalid signed numeric constraint")),
        ScalarType::Float32 | ScalarType::Float64 => value
            .parse::<f64>()
            .map(BoundValue::Float)
            .map_err(|_| PyValueError::new_err("invalid floating numeric constraint")),
        ScalarType::Bool => match value {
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

/// Borrow predicate operands during binding without copying long field names.
pub fn decode_predicates<'a>(
    declarations: &'a [NativePredicate<'_>],
    max_name: usize,
) -> PyResult<Vec<licanius_engine::predicate::Declaration<'a>>> {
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
    declarations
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
        .collect()
}

pub fn decode_dataset_rules<'a>(
    rules: &'a [NativeDatasetRule<'_>],
    max_name: usize,
) -> PyResult<Vec<licanius_engine::dataset::Declaration<'a>>> {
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
    rules
        .iter()
        .map(|rule| {
            let (kind, id, field, keys, fail_null, strict, step, lower, upper) = rule;
            Ok(licanius_engine::dataset::Declaration {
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
        .collect()
}
