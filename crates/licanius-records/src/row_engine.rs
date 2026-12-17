//! Bind the shared record traversal to the independent host schema.
pub use licanius_engine::numeric::ScalarValue;
pub use licanius_engine::{
    BoundedText, DecimalCoefficient, EngineError as CoreError, ErrorCode, FailureCounts,
    PatternScratch, PreparedRule, ScalarType as PrimitiveType, checked_count_add, prefix_has_room,
    scalar_conversion, text_conversion,
};
pub use licanius_pyo3::host::{HostField as CompiledField, HostSchema as CompiledSchema};

pub mod nested {
    pub use licanius_engine::nested::*;
    pub type NestedSchema = LogicalSchema;
}

pub mod exact {
    pub use licanius_engine::exact_layout::{
        Component, ExactKind, Finding, IntervalKind, TimeUnit,
    };
    pub use licanius_engine::exact_rules::{ARITHMETIC_BYTES, DecimalRowCheck, ExactRules};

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

pub fn decimal_coefficient_from_small(value: i128) -> DecimalCoefficient {
    DecimalCoefficient::new(value)
}

pub fn prepared_rules(schema: &CompiledSchema) -> impl Iterator<Item = PreparedRule> + '_ {
    schema.prepared_rules()
}

pub fn scalar_operand<T>(field: CompiledField<'_>, value: ScalarValue) -> predicate::Operand<T> {
    predicate::Operand::scalar(field.check_scalar(value), value)
}

#[cfg(test)]
pub fn count_python_key() {}

#[cfg(test)]
pub fn count_python_operand() {}

pub fn legacy_interval_type(
    _py: pyo3::Python<'_>,
    _index: usize,
) -> pyo3::PyResult<pyo3::Py<pyo3::PyAny>> {
    Err(crate::errors::NativeSchemaError::new_err(
        "record interval validation requires the interface's declared host types",
    ))
}
