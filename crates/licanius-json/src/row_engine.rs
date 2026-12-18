//! Bind the document reader to the independent host schema.
pub use licanius_engine::numeric::ScalarValue;
pub use licanius_engine::{
    BoundedText, EngineError as CoreError, ErrorCode, PatternScratch, ScalarType as PrimitiveType,
    checked_count_add, prefix_has_room, scalar_conversion, text_conversion,
};
pub use licanius_pyo3::declarations::Storage as ArrowStorage;
pub use licanius_pyo3::host::{HostField as CompiledField, HostSchema as CompiledSchema};

pub mod nested {
    pub use licanius_engine::nested::*;
    pub type NestedSchema = LogicalSchema;
}

pub mod exact {
    pub fn arithmetic_bytes(schema: &super::CompiledSchema) -> usize {
        schema.arithmetic_bytes()
    }
}

pub mod predicate {
    pub use licanius_engine::predicate::*;

    pub fn stack_bytes(schema: &super::CompiledSchema) -> usize {
        if schema.predicates().is_some() {
            8192
        } else {
            0
        }
    }
}

pub fn scalar_operand<T>(field: CompiledField<'_>, value: ScalarValue) -> predicate::Operand<T> {
    predicate::Operand::scalar(field.check_scalar(value), value)
}

#[cfg(test)]
pub(crate) use crate::binding::predicate_tests::{count_json_operand, count_json_text};
#[cfg(test)]
pub use licanius_engine::{numeric::FieldRules, schema::FieldSpec};

#[cfg(test)]
pub fn test_schema(fields: Vec<FieldSpec>) -> Result<CompiledSchema, String> {
    let scalar = licanius_engine::schema::ScalarSchema::compile(fields, Vec::new())?;
    Ok(CompiledSchema::new(
        scalar,
        Vec::new(),
        Vec::new(),
        None,
        None,
    ))
}

#[cfg(test)]
pub fn test_nested(
    root: std::sync::Arc<nested::Node>,
    names: Vec<String>,
    _schema: &CompiledSchema,
) -> Result<nested::NestedSchema, CoreError> {
    nested::NestedSchema::new(root, names)
}
