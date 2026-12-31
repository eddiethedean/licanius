//! Shared bounded logical descriptors for nested validation.
use std::collections::HashMap;
use std::sync::Arc;

use arrow_schema::{DataType as ArrowDataType, Field as ArrowField, Schema as ArrowSchema};

use crate::{CompiledSchema, CoreError};
use licanius_engine::nested::LogicalSchema;

pub use licanius_engine::nested::{
    CapturedName, Field, ListLayout, MAX_DESCRIPTOR_DEPTH, MAX_SCHEMA_DEPTH, NestedIssue, Node,
    PATH_BYTES, Segment, UnionLayout,
};

pub struct NestedSchema {
    logical: LogicalSchema,
    pub extension_scratch: usize,
    arrow_import_schema: Option<Arc<ArrowSchema>>,
}

impl NestedSchema {
    pub fn new(
        root: Arc<Node>,
        names: Vec<String>,
        compiled: &CompiledSchema,
    ) -> Result<Self, CoreError> {
        let logical = LogicalSchema::new(root, names).map_err(CoreError::from_engine)?;
        Self::from_logical(logical, compiled)
    }

    pub fn from_logical(
        logical: LogicalSchema,
        compiled: &CompiledSchema,
    ) -> Result<Self, CoreError> {
        let mut arrow = ArrowDefinitions {
            names: logical.names(),
            compiled,
            types: HashMap::new(),
            extension_scratch: 0,
        };
        let ArrowDataType::Struct(fields) = arrow.data_type(logical.root_shared())? else {
            return Err(CoreError::InvalidOption(
                "nested Arrow schema root must be a struct",
            ));
        };
        Ok(Self {
            extension_scratch: arrow.extension_scratch,
            logical,
            arrow_import_schema: Some(Arc::new(ArrowSchema::new(fields))),
        })
    }

    pub fn new_flat_host(root: Arc<Node>, names: Vec<String>) -> Result<Self, CoreError> {
        Ok(Self {
            logical: LogicalSchema::new(root, names).map_err(CoreError::from_engine)?,
            extension_scratch: 0,
            arrow_import_schema: None,
        })
    }

    pub fn is_flat_host(&self) -> bool {
        self.arrow_import_schema.is_none()
    }

    #[doc(hidden)]
    pub fn flat_host_heap_bytes(&self) -> usize {
        assert!(self.is_flat_host());
        self.logical.flat_host_heap_bytes()
    }

    pub fn logical(&self) -> &LogicalSchema {
        &self.logical
    }

    pub fn root(&self) -> &Node {
        self.logical.root()
    }

    pub fn names(&self) -> &[String] {
        self.logical.names()
    }

    pub fn name(&self, id: u32) -> &str {
        self.logical.name(id)
    }

    pub fn root_field_count(&self) -> usize {
        self.logical.root_field_count()
    }

    pub fn max_active_slots(&self) -> usize {
        self.logical.max_active_slots()
    }

    pub fn root_field_name(&self, index: usize) -> Option<&str> {
        self.logical.root_field_name(index)
    }

    pub fn root_field_index(&self, name: &str) -> Option<usize> {
        self.logical.root_field_index(name)
    }

    /// Returns the shared layout used for Arrow C Data imports.
    ///
    /// ```compile_fail,E0599
    /// fn layout(schema: &licanius_core::nested::NestedSchema) {
    ///     schema.arrow_schema();
    /// }
    /// ```
    pub fn arrow_import_schema(&self) -> Arc<ArrowSchema> {
        Arc::clone(
            self.arrow_import_schema
                .as_ref()
                .expect("real nested Arrow schema"),
        )
    }
}

pub fn check_depth(depth: usize) -> Result<(), CoreError> {
    licanius_engine::nested::check_depth(depth).map_err(CoreError::from_engine)
}

struct ArrowDefinitions<'a> {
    names: &'a [String],
    compiled: &'a CompiledSchema,
    types: HashMap<usize, ArrowDataType>,
    extension_scratch: usize,
}

impl ArrowDefinitions<'_> {
    fn field(&mut self, name: &str, node: &Arc<Node>) -> Result<Arc<ArrowField>, CoreError> {
        use crate::PrimitiveType;
        use licanius_engine::schema::Storage;
        let (inner, nullable, layers, extension) = match node.as_ref() {
            Node::Nullable {
                nullable,
                inner,
                storage,
                extension,
            } => (inner, *nullable, storage.as_ref(), extension.as_deref()),
            _ => (node, false, &[][..], None),
        };
        let mut field = if let Node::Scalar { index } = inner.as_ref() {
            self.compiled.field(*index).ok_or(CoreError::InvalidOption(
                "nested scalar references an unknown compiled field",
            ))?;
            self.compiled.arrow_import_field(*index, name, nullable)
        } else {
            ArrowField::new(name, self.data_type(inner)?, nullable)
        };
        for i in (0..=layers.len()).rev() {
            if let Some(ext) = extension.filter(|e| e.placement == i) {
                if matches!(
                    ext.name.as_str(),
                    "arrow.json"
                        | "arrow.opaque"
                        | "arrow.fixed_shape_tensor"
                        | "arrow.variable_shape_tensor"
                ) {
                    self.extension_scratch = crate::extensions::METADATA_BYTES;
                }
                crate::extensions::mark(&mut field, ext);
            }
            if i == 0 {
                break;
            }
            let layer = &layers[i - 1];
            layer
                .validate(licanius_engine::ScalarType::Int32)
                .map_err(CoreError::InvalidOption)?;
            field = match *layer {
                Storage::Dictionary(key) => {
                    let ty = ArrowDataType::Dictionary(
                        Box::new(PrimitiveType::from(key).arrow_type()),
                        Box::new(field.data_type().clone()),
                    );
                    crate::extensions::wrap_dictionary(&mut field);
                    field.with_data_type(ty)
                }
                Storage::RunEnd(width) => ArrowField::new(
                    name,
                    ArrowDataType::RunEndEncoded(
                        ArrowField::new("run_ends", PrimitiveType::from(width).arrow_type(), false)
                            .into(),
                        field.with_name("values").with_nullable(true).into(),
                    ),
                    nullable,
                ),
                Storage::Flat => return Err(CoreError::InvalidOption("invalid encoding layer")),
            };
        }
        Ok(Arc::new(field))
    }

    fn data_type(&mut self, node: &Arc<Node>) -> Result<ArrowDataType, CoreError> {
        let address = Arc::as_ptr(node).addr();
        if let Some(data_type) = self.types.get(&address) {
            return Ok(data_type.clone());
        }
        let data_type = match node.as_ref() {
            Node::Nullable { inner, .. } => self.data_type(inner)?,
            Node::Struct {
                fields,
                union: Some(u),
                ..
            } => {
                let children = fields
                    .iter()
                    .map(|f| self.field(&self.names[f.name_id as usize], &f.node))
                    .collect::<Result<Vec<_>, _>>()?;
                let children = arrow_schema::UnionFields::try_new(u.ids.iter().copied(), children)
                    .map_err(|_| CoreError::InvalidOption("invalid union IDs"))?;
                ArrowDataType::Union(
                    children,
                    if u.dense {
                        arrow_schema::UnionMode::Dense
                    } else {
                        arrow_schema::UnionMode::Sparse
                    },
                )
            }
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
            Node::List { layout, item, .. } => {
                let child = self.field(
                    if matches!(layout, ListLayout::Map { .. }) {
                        "entries"
                    } else {
                        "item"
                    },
                    item,
                )?;
                match *layout {
                    ListLayout::List => ArrowDataType::List(child),
                    ListLayout::Large => ArrowDataType::LargeList(child),
                    ListLayout::Fixed(w) => ArrowDataType::FixedSizeList(child, w),
                    ListLayout::View => ArrowDataType::ListView(child),
                    ListLayout::LargeView => ArrowDataType::LargeListView(child),
                    ListLayout::Map { sorted, .. } => ArrowDataType::Map(child, sorted),
                }
            }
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
