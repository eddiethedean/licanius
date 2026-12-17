use licanius_engine::nested::LogicalSchema;
use licanius_pyo3::host::HostSchema;
use pyo3::{exceptions::PyMemoryError, prelude::*, types::PyString};

use crate::json::NestedJsonFields;

pub(super) struct NestedDeclaration {
    pub(super) logical: LogicalSchema,
    pub(super) json: NestedJsonFields,
    pub(super) python_names: Vec<Py<PyString>>,
}

impl NestedDeclaration {
    pub(super) fn new(
        py: Python<'_>,
        logical: LogicalSchema,
        schema: &HostSchema,
    ) -> PyResult<Self> {
        let json = NestedJsonFields::new(&logical, schema)
            .map_err(|_| PyMemoryError::new_err("could not reserve JSON field views"))?;
        let mut python_names = Vec::new();
        python_names
            .try_reserve_exact(logical.names().len())
            .map_err(|_| PyMemoryError::new_err("could not reserve nested Python field names"))?;
        python_names.extend(
            logical
                .names()
                .iter()
                .map(|name| PyString::new(py, name).unbind()),
        );
        Ok(Self {
            logical,
            json,
            python_names,
        })
    }
}
