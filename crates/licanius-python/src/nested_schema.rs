//! Decode Python declarations and retain the exact Python keys used for JSON output.
use std::collections::{HashMap, HashSet};
use std::sync::Arc;

use licanius_core::CompiledSchema;
use licanius_core::nested::{Field, MAX_DESCRIPTOR_DEPTH, NestedSchema, Node, check_depth};
use pyo3::prelude::*;
use pyo3::types::{PyString, PyTuple};

use crate::json::NestedJsonFields;

const MAX_SCHEMA_NODES: usize = 4096;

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
        let mut parser = DescriptorParser {
            schema,
            names: Vec::new(),
            nodes: 0,
            active: HashSet::new(),
            definitions: HashMap::new(),
        };
        let root = parser.parse(tree, 0, 1, false)?;
        let logical = NestedSchema::new(root, parser.names, schema).map_err(schema_error)?;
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

struct DescriptorParser<'a> {
    schema: &'a CompiledSchema,
    names: Vec<String>,
    nodes: usize,
    active: HashSet<usize>,
    definitions: HashMap<usize, Arc<Node>>,
}

impl DescriptorParser<'_> {
    fn charge(&mut self, count: usize) -> PyResult<()> {
        self.nodes = self
            .nodes
            .checked_add(count)
            .filter(|&total| total <= MAX_SCHEMA_NODES)
            .ok_or_else(|| {
                schema_error(format!(
                    "nested schema exceeds the {MAX_SCHEMA_NODES}-node limit"
                ))
            })?;
        Ok(())
    }

    fn parse(
        &mut self,
        value: &Bound<'_, PyAny>,
        depth: usize,
        descriptor_depth: usize,
        allow_nullable: bool,
    ) -> PyResult<Arc<Node>> {
        if descriptor_depth > MAX_DESCRIPTOR_DEPTH {
            return Err(schema_error(
                "nested descriptor exceeds the physical depth limit",
            ));
        }
        let tuple = value
            .cast_exact::<PyTuple>()
            .map_err(|_| schema_error("malformed nested schema node"))?;
        let tag_object = tuple
            .get_item(0)
            .map_err(|_| schema_error("missing nested schema tag"))?;
        let tag = tag_object
            .cast_exact::<PyString>()
            .map_err(|_| schema_error("invalid nested schema tag"))?
            .to_str()
            .map_err(|_| schema_error("invalid nested schema tag"))?;
        if tag == "nullable" {
            if !allow_nullable || tuple.len() != 3 {
                return Err(schema_error("invalid nested nullable wrapper"));
            }
            let nullable = tuple
                .get_item(1)?
                .extract::<bool>()
                .map_err(|_| schema_error("invalid nested nullability flag"))?;
            let inner = self.parse(&tuple.get_item(2)?, depth, descriptor_depth + 1, false)?;
            return Ok(Arc::new(Node::Nullable { nullable, inner }));
        }
        let identity = value.as_ptr().addr();
        if let Some(node) = self.definitions.get(&identity) {
            return Ok(Arc::clone(node));
        }
        if !self.active.insert(identity) {
            return Err(schema_error("recursive nested schema descriptor"));
        }
        self.charge(1)?;
        let node = self.definition(tuple, tag, depth, descriptor_depth)?;
        self.active.remove(&identity);
        let node = Arc::new(node);
        self.definitions.insert(identity, Arc::clone(&node));
        Ok(node)
    }

    fn definition(
        &mut self,
        tuple: &Bound<'_, PyTuple>,
        tag: &str,
        depth: usize,
        descriptor_depth: usize,
    ) -> PyResult<Node> {
        match tag {
            "struct" if tuple.len() == 2 => {
                let level = depth
                    .checked_add(1)
                    .ok_or_else(|| schema_error("nested schema depth overflow"))?;
                check_depth(level).map_err(schema_error)?;
                let declarations = tuple
                    .get_item(1)?
                    .cast_into_exact::<PyTuple>()
                    .map_err(|_| schema_error("malformed nested field declarations"))?;
                if declarations.is_empty() {
                    return Err(schema_error(
                        "nested structs must declare at least one field",
                    ));
                }
                self.charge(declarations.len())?;
                let mut fields = Vec::new();
                let mut lookup = HashMap::new();
                let mut max_key_chars = 0;
                fields.try_reserve_exact(declarations.len()).map_err(|_| {
                    pyo3::exceptions::PyMemoryError::new_err("could not reserve nested fields")
                })?;
                lookup.try_reserve(declarations.len()).map_err(|_| {
                    pyo3::exceptions::PyMemoryError::new_err(
                        "could not reserve nested field lookup",
                    )
                })?;
                for declaration in declarations.iter() {
                    let pair = declaration
                        .cast_exact::<PyTuple>()
                        .map_err(|_| schema_error("malformed nested field declaration"))?;
                    if pair.len() != 2 {
                        return Err(schema_error("malformed nested field declaration"));
                    }
                    let py_name_value = pair.get_item(0)?;
                    let py_name = py_name_value
                        .cast_exact::<PyString>()
                        .map_err(|_| schema_error("nested field names must be exact strings"))?;
                    let name = py_name
                        .to_str()
                        .map_err(|_| schema_error("nested field names must be valid UTF-8"))?
                        .to_owned();
                    if name.is_empty() || lookup.contains_key(&name) {
                        return Err(schema_error(
                            "nested field names must be nonempty and unique",
                        ));
                    }
                    max_key_chars = max_key_chars.max(name.chars().count());
                    let name_id = u32::try_from(self.names.len())
                        .map_err(|_| schema_error("nested field name table exceeds u32"))?;
                    self.names.try_reserve(1).map_err(|_| {
                        pyo3::exceptions::PyMemoryError::new_err(
                            "could not reserve nested field names",
                        )
                    })?;
                    self.names.push(name.clone());
                    let child =
                        self.parse(&pair.get_item(1)?, level, descriptor_depth + 1, true)?;
                    lookup.insert(name, fields.len());
                    fields.push(Field {
                        name_id,
                        node: child,
                    });
                }
                Ok(Node::Struct {
                    fields,
                    lookup,
                    max_key_chars,
                })
            }
            "list" if tuple.len() == 4 => {
                let level = depth
                    .checked_add(1)
                    .ok_or_else(|| schema_error("nested schema depth overflow"))?;
                check_depth(level).map_err(schema_error)?;
                let minimum = optional_usize(&tuple.get_item(1)?)?;
                let maximum = optional_usize(&tuple.get_item(2)?)?;
                if minimum.zip(maximum).is_some_and(|(min, max)| min > max) {
                    return Err(schema_error("list length bounds are contradictory"));
                }
                self.charge(1)?;
                let item = self.parse(&tuple.get_item(3)?, level, descriptor_depth + 1, true)?;
                Ok(Node::List {
                    minimum,
                    maximum,
                    item,
                })
            }
            "scalar" if tuple.len() == 2 => {
                let index = tuple
                    .get_item(1)?
                    .extract::<usize>()
                    .map_err(|_| schema_error("invalid nested scalar index"))?;
                self.schema.field(index).ok_or_else(|| {
                    schema_error("nested scalar references an unknown compiled field")
                })?;
                Ok(Node::Scalar { index })
            }
            _ => Err(schema_error("unknown or malformed nested schema node")),
        }
    }
}

fn optional_usize(value: &Bound<'_, PyAny>) -> PyResult<Option<usize>> {
    if value.is_none() {
        Ok(None)
    } else {
        value
            .extract::<usize>()
            .map(Some)
            .map_err(|_| schema_error("invalid list length bound"))
    }
}

fn schema_error(message: impl std::fmt::Display) -> PyErr {
    pyo3::exceptions::PyValueError::new_err(message.to_string())
}
