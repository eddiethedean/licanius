//! Decode bounded Python tuple trees without constructing a producer schema.
use licanius_engine::nested::{
    Field, ListLayout, LogicalSchema, MAX_DESCRIPTOR_DEPTH, Node, UnionLayout, check_depth,
};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyString, PyTuple};
use std::{
    collections::{HashMap, HashSet},
    sync::Arc,
};

const MAX_SCHEMA_NODES: usize = 4096;

pub fn decode_tree(tree: &Bound<'_, PyAny>, fields: usize) -> PyResult<LogicalSchema> {
    let mut parser = DescriptorParser {
        fields,
        names: Vec::new(),
        nodes: 0,
        active: HashSet::new(),
        definitions: HashMap::new(),
    };
    let root = parser.parse(tree, 0, 1, false)?;
    LogicalSchema::new(root, parser.names).map_err(schema_error)
}

struct DescriptorParser {
    fields: usize,
    names: Vec<String>,
    nodes: usize,
    active: HashSet<usize>,
    definitions: HashMap<usize, Arc<Node>>,
}

impl DescriptorParser {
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
            if !allow_nullable || !matches!(tuple.len(), 3..=5) {
                return Err(schema_error("invalid nested nullable wrapper"));
            }
            let nullable = tuple
                .get_item(1)?
                .extract::<bool>()
                .map_err(|_| schema_error("invalid nested nullability flag"))?;
            let storage = if tuple.len() >= 4 && !tuple.get_item(3)?.is_none() {
                let raw = tuple.get_item(3)?;
                let layers = raw.cast_exact::<PyTuple>()?;
                if !(1..=32).contains(&layers.len()) {
                    return Err(schema_error("invalid layer count"));
                }
                self.charge(layers.len())?;
                crate::declarations::decode_storage(Some(raw.extract()?))?
            } else {
                Vec::new()
            };
            let inner = self.parse(
                &tuple.get_item(2)?,
                depth,
                descriptor_depth + 1 + storage.len(),
                false,
            )?;
            let extension = if tuple.len() == 5 {
                let (name, parameters, placement, uniform, equal) = tuple.get_item(4)?.extract()?;
                if placement > storage.len() {
                    return Err(schema_error("invalid extension placement"));
                }
                self.charge(1)?;
                Some(Box::new(licanius_engine::nested::Extension {
                    name,
                    parameters,
                    placement,
                    uniform,
                    equal,
                }))
            } else {
                None
            };
            return Ok(Arc::new(Node::Nullable {
                extension,
                nullable,
                inner,
                storage: storage.into_boxed_slice(),
            }));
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
            "struct" if matches!(tuple.len(), 2 | 4) => {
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
                    union: if tuple.len() == 4 {
                        let ids = tuple.get_item(3)?.extract::<Vec<i8>>()?;
                        if ids.len() != fields.len()
                            || ids.iter().any(|&id| id < 0)
                            || ids.iter().collect::<HashSet<_>>().len() != ids.len()
                        {
                            return Err(schema_error("invalid union IDs"));
                        }
                        Some(UnionLayout {
                            dense: tuple.get_item(2)?.extract()?,
                            ids,
                        })
                    } else {
                        None
                    },
                    fields,
                    lookup,
                    max_key_chars,
                })
            }
            "list" if matches!(tuple.len(), 4 | 6) => {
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
                    layout: if tuple.len() == 4 {
                        ListLayout::List
                    } else {
                        let param = tuple.get_item(5)?;
                        match tuple.get_item(4)?.extract::<String>()?.as_str() {
                            "largelist" => ListLayout::Large,
                            "listview" => ListLayout::View,
                            "largelistview" => ListLayout::LargeView,
                            "fixedsizelist" => ListLayout::Fixed(
                                i32::try_from(param.extract::<u32>()?)
                                    .map_err(|_| schema_error("invalid list size"))?,
                            ),
                            "map" => {
                                let (sorted, unique) = param.extract()?;
                                ListLayout::Map { sorted, unique }
                            }
                            _ => return Err(schema_error("invalid collection layout")),
                        }
                    },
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
                if index >= self.fields {
                    return Err(schema_error(
                        "nested scalar references an unknown compiled field",
                    ));
                }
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
    PyValueError::new_err(message.to_string())
}
