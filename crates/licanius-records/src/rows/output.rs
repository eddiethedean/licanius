//! Materialize changed rows after validation and share unchanged input objects.
use crate::row_engine as licanius_core;
use licanius_core::{ScalarValue, text_conversion::HostConverted};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyList, PySlice, PyString};

use crate::NativeProducerError;
use crate::errors::internal_error;

pub(super) fn changed_dictionary<'py>(
    dictionary: &Bound<'py, PyDict>,
    field_keys: &[Py<PyString>],
    conversions: &[Option<HostConverted>],
    changed_count: usize,
    all_keys_identical: bool,
    schema_order: bool,
) -> PyResult<Bound<'py, PyDict>> {
    let py = dictionary.py();
    if all_keys_identical && changed_count == field_keys.len() {
        let changed = PyDict::new(py);
        for (key, conversion) in field_keys.iter().zip(conversions) {
            // Every slot is present and changed, and original key identity was verified.
            let value = conversion
                .ok_or_else(|| internal_error("changed row is missing a converted field"))?;
            changed.set_item(key.bind(py), box_scalar(py, value)?)?;
        }
        Ok(changed)
    } else if !schema_order {
        // The output builder can keep a bounded flat result without another
        // field walk. Establish declaration order even for unchanged values.
        let changed = PyDict::new(py);
        for (key, conversion) in field_keys.iter().zip(conversions) {
            let key = key.bind(py);
            let item = match conversion {
                Some(value) => box_scalar(py, *value)?,
                None => dictionary
                    .get_item(key)?
                    .ok_or_else(|| internal_error("validated field disappeared"))?,
            };
            changed.set_item(key, item)?;
        }
        Ok(changed)
    } else if changed_count > field_keys.len() / 2 {
        // Dense changes: create the final dictionary once after complete
        // validation, retaining the original key objects and order.
        let changed = PyDict::new(py);
        for ((key, value), conversion) in dictionary.iter().zip(conversions) {
            if let Some(value) = conversion {
                changed.set_item(&key, box_scalar(py, *value)?)?;
            } else {
                changed.set_item(&key, &value)?;
            }
        }
        Ok(changed)
    } else {
        let copied = dictionary.copy()?;
        for (index, value) in conversions.iter().enumerate() {
            if let Some(value) = value {
                copied.set_item(field_keys[index].bind(py), box_scalar(py, *value)?)?;
            }
        }
        Ok(copied)
    }
}

pub(super) fn box_scalar(py: Python<'_>, value: HostConverted) -> PyResult<Bound<'_, PyAny>> {
    let value = match value {
        HostConverted::Rich(value) => return crate::rich_text::box_rich(py, value),
        HostConverted::Scalar(value) => value,
    };
    match value {
        ScalarValue::Unsigned(value) => value
            .into_pyobject(py)
            .map(Bound::into_any)
            .map_err(Into::into),
        ScalarValue::Signed(value) => value
            .into_pyobject(py)
            .map(Bound::into_any)
            .map_err(Into::into),
        ScalarValue::Float(value) => value
            .into_pyobject(py)
            .map(Bound::into_any)
            .map_err(Into::into),
        ScalarValue::Boolean(value) => Ok(PyBool::new(py, value).to_owned().into_any()),
    }
}

pub(super) struct NormalizedRows<'a, 'py> {
    source: &'a Bound<'py, PyList>,
    output: Option<Bound<'py, PyList>>,
}

impl<'a, 'py> NormalizedRows<'a, 'py> {
    pub(super) fn new(source: &'a Bound<'py, PyList>) -> Self {
        Self {
            source,
            output: None,
        }
    }

    pub(super) fn staging(&self) -> Option<&Bound<'py, PyList>> {
        self.output.as_ref()
    }

    pub(super) fn push(
        &mut self,
        row: &Bound<'py, PyAny>,
        changed: Option<Bound<'py, PyDict>>,
        row_number: usize,
    ) -> PyResult<()> {
        if let Some(changed) = changed {
            if self.output.is_none() {
                // A single fallible built-in slice shares unchanged row references.
                let prefix = self.source.as_any().get_item(PySlice::new(
                    self.source.py(),
                    0,
                    row_number as isize,
                    1,
                ))?;
                self.output =
                    Some(prefix.cast_into::<PyList>().map_err(|_| {
                        NativeProducerError::new_err("list slice returned a non-list")
                    })?);
            }
            self.output
                .as_ref()
                .ok_or_else(|| internal_error("normalized list was not staged"))?
                .append(changed)?;
        } else if let Some(output) = &self.output {
            output.append(row)?;
        }
        Ok(())
    }

    pub(super) fn finish(self) -> Py<PyList> {
        self.output.unwrap_or_else(|| self.source.clone()).unbind()
    }
}
