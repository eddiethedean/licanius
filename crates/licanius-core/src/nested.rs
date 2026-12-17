//! Shared bounded logical descriptors for nested validation.
use std::collections::HashMap;
use std::mem::size_of;
use std::sync::Arc;

use arrow_schema::{DataType as ArrowDataType, Field as ArrowField, Schema as ArrowSchema};

use crate::{BoundedText, CompiledSchema, CoreError, ErrorCode};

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
    pub component: Option<crate::exact::Component>,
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

pub struct NestedSchema {
    root: Arc<Node>,
    names: Vec<String>,
    max_active_slots: usize,
    root_fields: usize,
    arrow_import_schema: Option<Arc<ArrowSchema>>,
}

impl NestedSchema {
    pub fn new(
        root: Arc<Node>,
        names: Vec<String>,
        compiled: &CompiledSchema,
    ) -> Result<Self, CoreError> {
        let mut schema = Self::logical(root, names)?;
        let mut arrow = ArrowDefinitions {
            names: &schema.names,
            compiled,
            types: HashMap::new(),
        };
        let ArrowDataType::Struct(fields) = arrow.data_type(&schema.root)? else {
            return Err(CoreError::InvalidOption(
                "nested Arrow schema root must be a struct",
            ));
        };
        schema.arrow_import_schema = Some(Arc::new(ArrowSchema::new(fields)));
        Ok(schema)
    }

    pub fn new_flat_host(root: Arc<Node>, names: Vec<String>) -> Result<Self, CoreError> {
        Self::logical(root, names)
    }

    fn logical(root: Arc<Node>, names: Vec<String>) -> Result<Self, CoreError> {
        let Node::Struct { fields, .. } = root.as_ref() else {
            return Err(CoreError::InvalidOption(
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
            arrow_import_schema: None,
        })
    }

    pub fn is_flat_host(&self) -> bool {
        self.arrow_import_schema.is_none()
    }

    /// Estimate owned heap bytes for the synthetic flat host tree.
    #[doc(hidden)]
    pub fn flat_host_heap_bytes(&self) -> usize {
        assert!(self.is_flat_host());
        let Node::Struct { fields, lookup, .. } = self.root() else {
            unreachable!("flat host root is a record");
        };
        let node_bytes = size_of::<Node>() + 2 * size_of::<usize>();
        node_bytes
            + fields.capacity() * size_of::<Field>()
            + fields.len() * 2 * node_bytes
            + crate::predicate::map_bytes(lookup)
            + lookup.keys().map(String::capacity).sum::<usize>()
            + self.names.capacity() * size_of::<String>()
            + self.names.iter().map(String::capacity).sum::<usize>()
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
    /// Compatibility accessor for the nested Arrow schema.
    pub fn arrow_schema(&self) -> Arc<ArrowSchema> {
        self.arrow_import_schema()
    }
    pub fn arrow_import_schema(&self) -> Arc<ArrowSchema> {
        Arc::clone(
            self.arrow_import_schema
                .as_ref()
                .expect("real nested Arrow schema"),
        )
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

pub fn check_depth(depth: usize) -> Result<(), CoreError> {
    if depth > MAX_SCHEMA_DEPTH {
        return Err(CoreError::InvalidOption(
            "nested schema exceeds the 16-level depth limit",
        ));
    }
    Ok(())
}

fn definition_bounds(
    node: &Arc<Node>,
    memo: &mut HashMap<usize, (usize, usize)>,
    descriptor_depth: usize,
) -> Result<(usize, usize), CoreError> {
    if descriptor_depth > MAX_DESCRIPTOR_DEPTH {
        return Err(CoreError::InvalidOption(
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
                    .ok_or(CoreError::InvalidOption(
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

struct ArrowDefinitions<'a> {
    names: &'a [String],
    compiled: &'a CompiledSchema,
    types: HashMap<usize, ArrowDataType>,
}

impl ArrowDefinitions<'_> {
    fn field(&mut self, name: &str, node: &Arc<Node>) -> Result<Arc<ArrowField>, CoreError> {
        let (inner, nullable) = match node.as_ref() {
            Node::Nullable { nullable, inner } => (inner, *nullable),
            _ => (node, false),
        };
        if let Node::Scalar { index } = inner.as_ref() {
            if self.compiled.field(*index).is_none() {
                return Err(CoreError::InvalidOption(
                    "nested scalar references an unknown compiled field",
                ));
            }
            return Ok(Arc::new(
                self.compiled.arrow_import_field(*index, name, nullable),
            ));
        }
        Ok(Arc::new(ArrowField::new(
            name,
            self.data_type(inner)?,
            nullable,
        )))
    }

    fn data_type(&mut self, node: &Arc<Node>) -> Result<ArrowDataType, CoreError> {
        let address = Arc::as_ptr(node).addr();
        if let Some(data_type) = self.types.get(&address) {
            return Ok(data_type.clone());
        }
        let data_type = match node.as_ref() {
            Node::Nullable { inner, .. } => self.data_type(inner)?,
            Node::Struct { fields, .. } => ArrowDataType::Struct(
                fields
                    .iter()
                    .map(|field| {
                        self.names
                            .get(field.name_id as usize)
                            .ok_or(CoreError::InvalidOption("unknown nested field name"))
                            .and_then(|name| self.field(name, &field.node))
                    })
                    .collect::<Result<Vec<_>, _>>()?
                    .into(),
            ),
            Node::List { item, .. } => ArrowDataType::List(self.field("item", item)?),
            Node::Scalar { index, .. } => self
                .compiled
                .field(*index)
                .ok_or(CoreError::InvalidOption(
                    "nested scalar references an unknown compiled field",
                ))?
                .spec()
                .primitive
                .arrow_type(),
        };
        self.types.insert(address, data_type.clone());
        Ok(data_type)
    }
}
