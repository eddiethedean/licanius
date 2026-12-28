//! Lower checked Python declarations to the core's owned scalar rule inputs.
use licanius_engine::{
    ScalarType, StringFormat,
    numeric::ScalarValue,
    scalar_rules::{
        LengthLimits, Member, RULE_LITERAL_BYTES, RULE_SCHEMA_BYTES, ScalarRuleDeclaration,
    },
};
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyBoolMethods, PyBytes, PyDict, PyFloat, PyInt, PyString, PyTuple};
use std::mem::size_of;

pub struct InputBudget(usize);

impl Default for InputBudget {
    fn default() -> Self {
        Self::new()
    }
}

impl InputBudget {
    pub fn new() -> Self {
        Self(RULE_SCHEMA_BYTES)
    }

    pub fn charge(&mut self, bytes: Option<usize>) -> PyResult<()> {
        self.0 = bytes
            .and_then(|bytes| self.0.checked_sub(bytes))
            .ok_or_else(|| {
                PyValueError::new_err("scalar rule declarations exceed the schema size limit")
            })?;
        Ok(())
    }
}

fn invalid_member() -> PyErr {
    PyValueError::new_err("OneOf requires exact values of the declared scalar type")
}

pub(super) fn literal(value: &Bound<'_, PyAny>, budget: &mut InputBudget) -> PyResult<String> {
    let value = value
        .cast_exact::<PyString>()
        .map_err(|_| invalid_member())?;
    if value.as_any().len()? > RULE_LITERAL_BYTES {
        return Err(PyValueError::new_err("oversized rule literal"));
    }
    let value = value
        .to_str()
        .map_err(|_| PyValueError::new_err("invalid Unicode in rule literal"))?;
    if value.len() > RULE_LITERAL_BYTES {
        return Err(PyValueError::new_err("oversized rule literal"));
    }
    budget.charge(Some(value.len()))?;
    let mut owned = String::new();
    owned
        .try_reserve_exact(value.len())
        .map_err(|_| PyMemoryError::new_err("could not reserve rule literal"))?;
    budget.charge(Some(owned.capacity() - value.len()))?;
    owned.push_str(value);
    Ok(owned)
}

fn member(value: &Bound<'_, PyAny>, ty: ScalarType, budget: &mut InputBudget) -> PyResult<Member> {
    use ScalarType::*;
    if ty.is_text() {
        return literal(value, budget).map(Member::Text);
    }
    if matches!(ty, Binary | LargeBinary | BinaryView | FixedSizeBinary(_)) {
        let bytes = value
            .cast_exact::<PyBytes>()
            .map_err(|_| invalid_member())?
            .as_bytes();
        if bytes.len() > RULE_LITERAL_BYTES {
            return Err(PyValueError::new_err("oversized binary member"));
        }
        budget.charge(Some(bytes.len()))?;
        let mut owned = Vec::new();
        owned
            .try_reserve_exact(bytes.len())
            .map_err(|_| PyMemoryError::new_err("could not reserve binary member"))?;
        budget.charge(Some(owned.capacity() - bytes.len()))?;
        owned.extend_from_slice(bytes);
        return Ok(Member::Binary(owned));
    }

    let scalar = match ty {
        Bool if value.is_exact_instance_of::<PyBool>() => ScalarValue::Boolean(value.extract()?),
        Float16 | Float32 | Float64 if value.is_exact_instance_of::<PyFloat>() => {
            ScalarValue::Float(value.extract()?)
        }
        UInt8 | UInt16 | UInt32 | UInt64 if value.is_exact_instance_of::<PyInt>() => {
            ScalarValue::Unsigned(value.extract().map_err(|_| invalid_member())?)
        }
        Int8 | Int16 | Int32 | Int64 if value.is_exact_instance_of::<PyInt>() => {
            ScalarValue::Signed(value.extract().map_err(|_| invalid_member())?)
        }
        _ => return Err(invalid_member()),
    };
    Ok(Member::Scalar(scalar))
}

pub fn parse(
    inputs: &Bound<'_, PyDict>,
    ty: ScalarType,
    budget: &mut InputBudget,
) -> PyResult<ScalarRuleDeclaration> {
    let number = |key| -> PyResult<Option<u64>> {
        inputs
            .get_item(key)?
            .map(|value| value.extract())
            .transpose()
    };
    let text = |key, budget: &mut InputBudget| -> PyResult<Option<String>> {
        inputs
            .get_item(key)?
            .as_ref()
            .map(|value| literal(value, budget))
            .transpose()
    };
    let pattern = if let Some(value) = inputs.get_item("pattern")? {
        let args = value.cast_exact::<PyTuple>()?;
        if args.len() != 2 {
            return Err(PyValueError::new_err(
                "Pattern requires an expression and match mode",
            ));
        }
        let full = args.get_item(1)?.cast_exact::<PyBool>()?.is_true();
        Some((literal(&args.get_item(0)?, budget)?, full))
    } else {
        None
    };
    let membership = if let Some(values) = inputs.get_item("membership")? {
        let values = values.cast_exact::<PyTuple>()?;
        if values.is_empty() || values.len() > 4096 {
            return Err(invalid_member());
        }
        budget.charge(values.len().checked_mul(size_of::<Member>()))?;
        let mut members = Vec::new();
        members
            .try_reserve_exact(values.len())
            .map_err(|_| PyMemoryError::new_err("could not reserve allowed values"))?;
        budget.charge((members.capacity() - values.len()).checked_mul(size_of::<Member>()))?;
        let mut payload = 0;
        for value in values.iter() {
            let member = member(&value, ty, budget)?;
            payload += member.payload();
            if payload > 256 * 1024 {
                return Err(PyValueError::new_err("OneOf exceeds its payload limit"));
            }
            members.push(member);
        }
        Some(members)
    } else {
        None
    };
    let format = if let Some(value) = inputs.get_item("format")? {
        Some(match value.extract::<&str>()? {
            "email" => StringFormat::Email,
            "url" => StringFormat::Url,
            "uuid" => StringFormat::Uuid,
            _ => return Err(PyValueError::new_err("unsupported string format")),
        })
    } else {
        None
    };
    Ok(ScalarRuleDeclaration {
        length: LengthLimits {
            min: number("min_length")?,
            max: number("max_length")?,
        },
        byte_length: LengthLimits {
            min: number("min_byte_length")?,
            max: number("max_byte_length")?,
        },
        not_blank: inputs.get_item("not_blank")?.is_some(),
        prefix: text("prefix", budget)?,
        suffix: text("suffix", budget)?,
        substring: text("substring", budget)?,
        membership,
        pattern,
        format,
    })
}
