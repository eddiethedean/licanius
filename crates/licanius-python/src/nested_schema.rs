//! Decode Python declarations and retain the exact Python keys used for JSON output.
use std::sync::Arc;

use licanius_core::CompiledSchema;
use licanius_core::nested::{Field, NestedSchema, Node};
use licanius_pyo3::nested::decode_tree;
use pyo3::prelude::*;
use pyo3::types::PyString;

use crate::json::NestedJsonFields;

pub(super) struct NestedDeclaration {
    pub(super) logical: NestedSchema,
    pub(super) json: NestedJsonFields,
    pub(super) python_names: Vec<Py<PyString>>,
}

impl NestedDeclaration {
    pub(super) fn flat(
        py: Python<'_>,
        schema: &CompiledSchema,
        field_keys: &[Py<PyString>],
    ) -> PyResult<Self> {
        let names: Vec<_> = schema
            .fields()
            .iter()
            .map(|field| field.name.clone())
            .collect();
        let lookup = names
            .iter()
            .cloned()
            .enumerate()
            .map(|(index, name)| (name, index))
            .collect();
        let fields = schema
            .fields()
            .iter()
            .enumerate()
            .map(|(index, field)| Field {
                name_id: index as u32,
                node: Arc::new(Node::Nullable {
                    nullable: field.nullable,
                    inner: Arc::new(Node::Scalar { index }),
                }),
            })
            .collect();
        let root = Arc::new(Node::Struct {
            fields,
            lookup,
            max_key_chars: names.iter().map(String::len).max().unwrap_or(0),
        });
        let logical = NestedSchema::new_flat_host(root, names).map_err(schema_error)?;
        let json = Self::prepare_json(&logical, schema)?;
        let mut python_names = Self::reserve_names(field_keys.len())?;
        python_names.extend(field_keys.iter().map(|name| name.clone_ref(py)));
        Ok(Self {
            logical,
            json,
            python_names,
        })
    }

    pub(super) fn flat_heap_bytes(&self) -> usize {
        self.logical.flat_host_heap_bytes()
            + self.json.heap_bytes()
            + self.python_names.capacity() * size_of::<Py<PyString>>()
    }

    pub(super) fn from_python(tree: &Bound<'_, PyAny>, schema: &CompiledSchema) -> PyResult<Self> {
        let logical = decode_tree(tree, schema.fields().len())?;
        let logical = NestedSchema::from_logical(logical, schema).map_err(schema_error)?;
        Self::prepare(tree.py(), logical, schema)
    }

    fn prepare(py: Python<'_>, logical: NestedSchema, schema: &CompiledSchema) -> PyResult<Self> {
        let json = Self::prepare_json(&logical, schema)?;
        let mut python_names = Self::reserve_names(logical.names().len())?;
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
    fn prepare_json(logical: &NestedSchema, schema: &CompiledSchema) -> PyResult<NestedJsonFields> {
        NestedJsonFields::new(logical, schema).map_err(|_| {
            pyo3::exceptions::PyMemoryError::new_err("could not reserve JSON field views")
        })
    }

    fn reserve_names(count: usize) -> PyResult<Vec<Py<PyString>>> {
        let mut names = Vec::new();
        names.try_reserve_exact(count).map_err(|_| {
            pyo3::exceptions::PyMemoryError::new_err("could not reserve nested Python field names")
        })?;
        Ok(names)
    }
}

fn schema_error(message: impl std::fmt::Display) -> PyErr {
    pyo3::exceptions::PyValueError::new_err(message.to_string())
}
