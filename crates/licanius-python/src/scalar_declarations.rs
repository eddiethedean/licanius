//! Lower checked Python declarations to the core's owned scalar rule inputs.
use licanius_core::{
    LengthLimits, Member, PrimitiveType, RULE_LITERAL_BYTES, ScalarRuleDeclaration, ScalarValue,
    StringFormat,
};
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyBytes, PyDict, PyFloat, PyInt, PyString, PyTuple};

fn invalid_member() -> PyErr {
    PyValueError::new_err("OneOf requires exact values of the declared scalar type")
}

fn literal(value: &Bound<'_, PyAny>) -> PyResult<String> {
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
    let mut owned = String::new();
    owned
        .try_reserve_exact(value.len())
        .map_err(|_| PyMemoryError::new_err("could not reserve rule literal"))?;
    owned.push_str(value);
    Ok(owned)
}

fn member(value: &Bound<'_, PyAny>, ty: PrimitiveType) -> PyResult<Member> {
    use PrimitiveType::*;
    if ty.is_text() {
        return literal(value).map(Member::Text);
    }
    if matches!(ty, Binary | LargeBinary) {
        let bytes = value
            .cast_exact::<PyBytes>()
            .map_err(|_| invalid_member())?
            .as_bytes();
        if bytes.len() > RULE_LITERAL_BYTES {
            return Err(PyValueError::new_err("oversized binary member"));
        }
        let mut owned = Vec::new();
        owned
            .try_reserve_exact(bytes.len())
            .map_err(|_| PyMemoryError::new_err("could not reserve binary member"))?;
        owned.extend_from_slice(bytes);
        return Ok(Member::Binary(owned));
    }

    let scalar = match ty {
        Bool if value.is_exact_instance_of::<PyBool>() => ScalarValue::Boolean(value.extract()?),
        Float32 | Float64 if value.is_exact_instance_of::<PyFloat>() => {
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

pub(crate) fn parse(
    inputs: &Bound<'_, PyDict>,
    ty: PrimitiveType,
) -> PyResult<ScalarRuleDeclaration> {
    let number = |key| -> PyResult<Option<u64>> {
        inputs
            .get_item(key)?
            .map(|value| value.extract())
            .transpose()
    };
    let text = |key| -> PyResult<Option<String>> {
        inputs.get_item(key)?.as_ref().map(literal).transpose()
    };
    let pattern = if let Some(value) = inputs.get_item("pattern")? {
        let args = value.cast_exact::<PyTuple>()?;
        Some((literal(&args.get_item(0)?)?, args.get_item(1)?.extract()?))
    } else {
        None
    };
    let membership = if let Some(values) = inputs.get_item("membership")? {
        let values = values.cast_exact::<PyTuple>()?;
        if values.is_empty() || values.len() > 4096 {
            return Err(invalid_member());
        }
        let mut members = Vec::new();
        members
            .try_reserve_exact(values.len())
            .map_err(|_| PyMemoryError::new_err("could not reserve allowed values"))?;
        let mut payload = 0;
        for value in values.iter() {
            let member = member(&value, ty)?;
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
        prefix: text("prefix")?,
        suffix: text("suffix")?,
        substring: text("substring")?,
        membership,
        pattern,
        format,
    })
}
