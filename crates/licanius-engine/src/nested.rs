//! Bounded logical nested schemas and diagnostic coordinates.
use std::{
    collections::{HashMap, HashSet},
    mem::size_of,
    sync::Arc,
};

use crate::{BoundedText, EngineError, ErrorCode};

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Hash)]
pub enum Segment {
    #[default]
    Empty,
    Field(u32),
    Index(usize),
    Extra,
}

pub const MAX_SCHEMA_DEPTH: usize = 16;
pub const MAX_DESCRIPTOR_DEPTH: usize = MAX_SCHEMA_DEPTH * 2 + 1;

pub const PATH_BYTES: usize = 256;

#[derive(Clone)]
pub struct CapturedName {
    text: BoundedText<PATH_BYTES>,
    truncated: bool,
}

impl CapturedName {
    pub fn new(text: &str) -> Self {
        Self {
            text: BoundedText::new(text),
            truncated: text.len() > PATH_BYTES,
        }
    }

    pub fn display(&self) -> &str {
        self.text.as_str()
    }

    pub fn truncated(&self) -> bool {
        self.truncated
    }
}

#[derive(Clone)]
pub struct NestedIssue {
    pub row: u64,
    pub field_index: Option<u32>,
    pub code: ErrorCode,
    pub path: [Segment; MAX_SCHEMA_DEPTH],
    pub path_len: u8,
    pub extra_name: Option<CapturedName>,
    pub component: Option<crate::exact_layout::Component>,
    pub rule: Option<u8>,
}

#[derive(Clone)]
pub struct Extension {
    pub name: String,
    pub parameters: String,
    /// Number of outer encoding layers before the extension marker.
    pub placement: usize,
    pub uniform: Vec<Option<i32>>,
    pub equal: Option<bool>,
}

#[derive(Clone)]
pub enum Node {
    Struct {
        union: Option<UnionLayout>,
        fields: Vec<Field>,
        lookup: HashMap<String, usize>,
        max_key_chars: usize,
    },
    List {
        layout: ListLayout,
        minimum: Option<usize>,
        maximum: Option<usize>,
        item: Arc<Node>,
    },
    Scalar {
        index: usize,
    },
    Nullable {
        extension: Option<Box<Extension>>,
        storage: Box<[crate::schema::Storage]>,
        nullable: bool,
        inner: Arc<Node>,
    },
}

#[derive(Clone)]
pub struct Field {
    pub name_id: u32,
    pub node: Arc<Node>,
}

#[derive(Clone, Copy, Default, PartialEq, Eq, Debug)]
pub enum ListLayout {
    #[default]
    List,
    Large,
    Fixed(i32),
    View,
    LargeView,
    Map {
        sorted: bool,
        unique: bool,
    },
}

#[derive(Clone, Debug)]
pub struct UnionLayout {
    pub dense: bool,
    pub ids: Vec<i8>,
}

impl Node {
    pub fn has_collections(&self) -> bool {
        match self {
            Node::Nullable {
                inner,
                storage,
                extension,
                ..
            } => extension.is_some() || !storage.is_empty() || inner.has_collections(),
            Node::Struct { union, fields, .. } => {
                union.is_some() || fields.iter().any(|f| f.node.has_collections())
            }
            Node::List { layout, item, .. } => {
                *layout != ListLayout::List || item.has_collections()
            }
            Node::Scalar { .. } => false,
        }
    }
}

pub struct LogicalSchema {
    root: Arc<Node>,
    names: Vec<String>,
    max_active_slots: usize,
    max_container_depth: usize,
    root_fields: usize,
    flat_host: bool,
}

impl LogicalSchema {
    pub fn new(root: Arc<Node>, names: Vec<String>) -> Result<Self, EngineError> {
        let Node::Struct { fields, .. } = root.as_ref() else {
            return Err(EngineError::InvalidOption(
                "nested schema root must be a struct",
            ));
        };
        let root_fields = fields.len();
        let (max_container_depth, max_active_slots, _) =
            definition_bounds(&root, &mut HashMap::new(), 1)?;
        Ok(Self {
            root,
            names,
            max_active_slots,
            max_container_depth,
            root_fields,
            flat_host: false,
        })
    }

    pub fn new_flat_host(root: Arc<Node>, names: Vec<String>) -> Result<Self, EngineError> {
        let mut schema = Self::new(root, names)?;
        schema.flat_host = true;
        Ok(schema)
    }

    pub fn max_container_depth(&self) -> usize {
        self.max_container_depth
    }

    pub fn is_flat_host(&self) -> bool {
        self.flat_host
    }

    /// Estimate owned heap bytes for the synthetic flat host tree.
    #[doc(hidden)]
    pub fn flat_host_heap_bytes(&self) -> usize {
        self.heap_bytes()
    }

    /// Estimate retained heap bytes, counting each shared node once.
    #[doc(hidden)]
    pub fn heap_bytes(&self) -> usize {
        fn node_bytes(node: &Node, seen: &mut HashSet<*const Node>) -> usize {
            if !seen.insert(std::ptr::from_ref(node)) {
                return 0;
            }
            let children = match node {
                Node::Struct {
                    fields,
                    lookup,
                    union,
                    ..
                } => {
                    union.as_ref().map_or(0, |u| u.ids.capacity())
                        + fields.capacity() * size_of::<Field>()
                        + crate::workspace::map_bytes(lookup)
                        + lookup.keys().map(String::capacity).sum::<usize>()
                        + fields
                            .iter()
                            .map(|field| node_bytes(&field.node, seen))
                            .sum::<usize>()
                }
                Node::List { item, .. } => node_bytes(item, seen),
                Node::Nullable {
                    inner,
                    storage,
                    extension,
                    ..
                } => {
                    extension.as_ref().map_or(0, |e| {
                        size_of::<Extension>()
                            + e.name.capacity()
                            + e.parameters.capacity()
                            + e.uniform.capacity() * size_of::<Option<i32>>()
                    }) + size_of_val(storage.as_ref())
                        + node_bytes(inner, seen)
                }
                Node::Scalar { .. } => 0,
            };
            // Each Arc allocation includes two reference counts.
            size_of::<Node>() + 2 * size_of::<usize>() + children
        }

        node_bytes(&self.root, &mut HashSet::new())
            + self.names.capacity() * size_of::<String>()
            + self.names.iter().map(String::capacity).sum::<usize>()
    }

    pub fn root_shared(&self) -> &Arc<Node> {
        &self.root
    }

    pub fn root(&self) -> &Node {
        &self.root
    }
    pub fn names(&self) -> &[String] {
        &self.names
    }
    pub fn name(&self, id: u32) -> &str {
        &self.names[id as usize]
    }
    pub fn root_field_count(&self) -> usize {
        self.root_fields
    }
    pub fn max_active_slots(&self) -> usize {
        self.max_active_slots
    }
    pub fn root_field_name(&self, index: usize) -> Option<&str> {
        let Node::Struct { fields, .. } = self.root() else {
            return None;
        };
        self.names
            .get(fields.get(index)?.name_id as usize)
            .map(String::as_str)
    }
    pub fn root_field_index(&self, name: &str) -> Option<usize> {
        match self.root() {
            Node::Struct { lookup, .. } => lookup.get(name).copied(),
            _ => None,
        }
    }
}

pub fn check_depth(depth: usize) -> Result<(), EngineError> {
    if depth > MAX_SCHEMA_DEPTH {
        return Err(EngineError::InvalidOption(
            "nested schema exceeds the 16-level depth limit",
        ));
    }
    Ok(())
}

fn definition_bounds(
    node: &Arc<Node>,
    memo: &mut HashMap<usize, (usize, usize, usize)>,
    descriptor_depth: usize,
) -> Result<(usize, usize, usize), EngineError> {
    if descriptor_depth > MAX_DESCRIPTOR_DEPTH {
        return Err(EngineError::InvalidOption(
            "nested descriptor exceeds the physical depth limit",
        ));
    }
    // Shared definitions may occur below different numbers of storage layers.
    let address = Arc::as_ptr(node).addr();
    if let Some(&bounds) = memo.get(&address) {
        return Ok(bounds);
    }
    let child_depth = descriptor_depth + 1;
    let bounds = match node.as_ref() {
        Node::Struct { fields, .. } => {
            let (mut depth, mut slots, mut physical) = (0, 0, 0);
            for field in fields {
                let (child_level, child_slots, child_physical) =
                    definition_bounds(&field.node, memo, child_depth)?;
                physical = physical.max(child_physical);
                depth = depth.max(child_level);
                slots = slots.max(child_slots);
            }
            (
                depth + 1,
                fields
                    .len()
                    .checked_add(slots)
                    .ok_or(EngineError::InvalidOption(
                        "nested active field slot count overflow",
                    ))?,
                physical + 1,
            )
        }
        Node::List { item, .. } => {
            let (depth, slots, physical) = definition_bounds(item, memo, child_depth)?;
            (depth + 1, slots, physical + 1)
        }
        Node::Nullable { inner, storage, .. } => {
            let (depth, slots, physical) =
                definition_bounds(inner, memo, child_depth + storage.len())?;
            (depth, slots, physical + 1 + storage.len())
        }
        Node::Scalar { .. } => (0, 0, 1),
    };
    check_depth(bounds.0)?;
    if descriptor_depth == 1 && bounds.2 > MAX_DESCRIPTOR_DEPTH {
        return Err(EngineError::InvalidOption(
            "nested descriptor exceeds the physical depth limit",
        ));
    }
    memo.insert(address, bounds);
    Ok(bounds)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn heap_bytes_counts_a_shared_nested_definition_once() {
        let child = Arc::new(Node::List {
            layout: Default::default(),
            minimum: None,
            maximum: None,
            item: Arc::new(Node::Nullable {
                extension: None,
                storage: Default::default(),
                nullable: false,
                inner: Arc::new(Node::Scalar { index: 0 }),
            }),
        });
        let schema = |second: Arc<Node>| {
            LogicalSchema::new(
                Arc::new(Node::Struct {
                    union: None,
                    fields: vec![
                        Field {
                            name_id: 0,
                            node: Arc::clone(&child),
                        },
                        Field {
                            name_id: 1,
                            node: second,
                        },
                    ],
                    lookup: [("left".to_owned(), 0), ("right".to_owned(), 1)].into(),
                    max_key_chars: 5,
                }),
                vec!["left".to_owned(), "right".to_owned()],
            )
            .unwrap()
        };
        let shared = schema(Arc::clone(&child));
        let separate = schema(Arc::new(child.as_ref().clone()));
        assert_eq!(
            separate.heap_bytes() - shared.heap_bytes(),
            size_of::<Node>() + 2 * size_of::<usize>()
        );
    }
}
