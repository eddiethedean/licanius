//! Bounded logical nested schemas and diagnostic coordinates.
use std::{collections::HashMap, mem::size_of, sync::Arc};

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
pub enum Node {
    Struct {
        fields: Vec<Field>,
        lookup: HashMap<String, usize>,
        max_key_chars: usize,
    },
    List {
        minimum: Option<usize>,
        maximum: Option<usize>,
        item: Arc<Node>,
    },
    Scalar {
        index: usize,
    },
    Nullable {
        nullable: bool,
        inner: Arc<Node>,
    },
}

#[derive(Clone)]
pub struct Field {
    pub name_id: u32,
    pub node: Arc<Node>,
}

pub struct LogicalSchema {
    root: Arc<Node>,
    names: Vec<String>,
    max_active_slots: usize,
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
        let (_, max_active_slots) = definition_bounds(&root, &mut HashMap::new(), 1)?;
        Ok(Self {
            root,
            names,
            max_active_slots,
            root_fields,
            flat_host: false,
        })
    }

    pub fn new_flat_host(root: Arc<Node>, names: Vec<String>) -> Result<Self, EngineError> {
        let mut schema = Self::new(root, names)?;
        schema.flat_host = true;
        Ok(schema)
    }

    pub fn is_flat_host(&self) -> bool {
        self.flat_host
    }

    /// Estimate owned heap bytes for the synthetic flat host tree.
    #[doc(hidden)]
    pub fn flat_host_heap_bytes(&self) -> usize {
        let Node::Struct { fields, lookup, .. } = self.root() else {
            unreachable!("flat host root is a record");
        };
        let node_bytes = size_of::<Node>() + 2 * size_of::<usize>();
        node_bytes
            + fields.capacity() * size_of::<Field>()
            + fields.len() * 2 * node_bytes
            + crate::workspace::map_bytes(lookup)
            + lookup.keys().map(String::capacity).sum::<usize>()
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
    memo: &mut HashMap<usize, (usize, usize)>,
    descriptor_depth: usize,
) -> Result<(usize, usize), EngineError> {
    if descriptor_depth > MAX_DESCRIPTOR_DEPTH {
        return Err(EngineError::InvalidOption(
            "nested descriptor exceeds the physical depth limit",
        ));
    }
    let address = Arc::as_ptr(node).addr();
    if let Some(&bounds) = memo.get(&address) {
        return Ok(bounds);
    }
    let child_depth = descriptor_depth + 1;
    let bounds = match node.as_ref() {
        Node::Struct { fields, .. } => {
            let (mut depth, mut slots) = (0, 0);
            for field in fields {
                let (child_level, child_slots) = definition_bounds(&field.node, memo, child_depth)?;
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
            )
        }
        Node::List { item, .. } => {
            let (depth, slots) = definition_bounds(item, memo, child_depth)?;
            (depth + 1, slots)
        }
        Node::Nullable { inner, .. } => definition_bounds(inner, memo, child_depth)?,
        Node::Scalar { .. } => (0, 0),
    };
    check_depth(bounds.0)?;
    memo.insert(address, bounds);
    Ok(bounds)
}
