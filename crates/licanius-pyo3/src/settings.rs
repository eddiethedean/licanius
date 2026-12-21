//! Prepared checks for exact Python settings values in every adapter wheel.
use licanius_engine::{ErrorCode, ScalarType, numeric::ScalarValue, schema::ScalarSchema};
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyFloat, PyInt, PyList, PyTuple};

use crate::{
    declarations::{NativeFieldDeclaration, decode_fields, decode_scalar_rules},
    scalar_declarations::InputBudget,
    text::TextScratch,
};

#[pyclass(frozen)]
pub struct SettingsPlan(ScalarSchema);

#[pyfunction]
pub fn prepare_settings(
    py: Python<'_>,
    fields: Vec<NativeFieldDeclaration>,
    rules: &Bound<'_, PyList>,
) -> PyResult<SettingsPlan> {
    let (fields, _) = decode_fields(py, fields)?;
    if fields.iter().any(|field| {
        !matches!(
            field.primitive,
            ScalarType::Int64
                | ScalarType::Float64
                | ScalarType::Bool
                | ScalarType::Utf8
                | ScalarType::Binary
        )
    }) {
        return Err(PyValueError::new_err("invalid settings primitive"));
    }
    let rules = decode_scalar_rules(Some(rules), &fields, &mut InputBudget::new())?;
    let schema = ScalarSchema::compile(fields, rules).map_err(PyValueError::new_err)?;
    if schema.max_pattern_states() != 0 {
        return Err(PyValueError::new_err(
            "settings do not support pattern rules",
        ));
    }
    Ok(SettingsPlan(schema))
}

#[pymethods]
impl SettingsPlan {
    /// Retained field data and separate per-construction staging. Excludes
    /// allocator overhead and the optional wide-schema hash index.
    #[getter]
    fn storage_bytes(&self) -> (usize, usize) {
        let retained = size_of::<Self>()
            + size_of_val(self.0.fields())
            + self
                .0
                .fields()
                .iter()
                .map(|field| field.name.capacity())
                .sum::<usize>()
            + self.0.prepared_scalar_bytes();
        (retained, self.0.max_staging_bytes())
    }

    fn check(&self, values: &Bound<'_, PyTuple>) -> PyResult<Option<(usize, &'static str)>> {
        if values.len() != self.0.fields().len() {
            return Err(PyValueError::new_err(
                "settings value count differs from the plan",
            ));
        }
        let mut scratch = TextScratch::try_new(0, self.0.max_staging_bytes())
            .map_err(|_| PyMemoryError::new_err("could not reserve settings UTF-8 staging"))?;
        for (index, value) in values.iter_borrowed().enumerate() {
            let field = self
                .0
                .field(index)
                .expect("checked settings field position");
            let code = if value.is_none() {
                (!field.spec().nullable).then_some(ErrorCode::NullNotAllowed)
            } else if field.spec().primitive.is_variable() {
                scratch.validate(&value, field)?
            } else {
                let scalar = match field.spec().primitive {
                    ScalarType::Int64 => value.cast_exact::<PyInt>().ok().map(|value| {
                        value
                            .extract::<i64>()
                            .map(ScalarValue::Signed)
                            .map_err(|_| ErrorCode::OutOfRange)
                    }),
                    ScalarType::Float64 => value
                        .cast_exact::<PyFloat>()
                        .ok()
                        .map(|value| Ok(ScalarValue::Float(value.value()))),
                    ScalarType::Bool => value
                        .cast_exact::<PyBool>()
                        .ok()
                        .map(|value| Ok(ScalarValue::Boolean(value.is_true()))),
                    _ => unreachable!("validated settings primitive"),
                };
                match scalar {
                    Some(Ok(value)) => field.check_scalar(value),
                    Some(Err(code)) => Some(code),
                    None => Some(ErrorCode::TypeMismatch),
                }
            };
            if let Some(code) = code {
                return Ok(Some((index, code.as_str())));
            }
        }
        Ok(None)
    }
}
