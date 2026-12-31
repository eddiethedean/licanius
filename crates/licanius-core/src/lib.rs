//! Python-independent strict primitive validation engine.
//!
//! This crate owns only bounded diagnostic and traversal metadata. Arrow values
//! and bitmaps remain borrowed through Arrow Rust's imported array buffers.
#![deny(unsafe_code)]

mod arrow_kernels;
mod arrow_layout;
#[doc(hidden)]
pub mod byte_views;
mod collections;
#[doc(hidden)]
pub mod dataset;
mod dictionary_cache;
mod encoded;
mod error;
#[doc(hidden)]
pub mod exact;
mod execution;
pub mod extensions;
#[doc(hidden)]
pub mod nested;
#[doc(hidden)]
pub mod nested_arrow;
mod numeric;
mod pattern;
#[doc(hidden)]
pub mod predicate;
mod report;
mod report_prefix;
pub mod scalar_conversion;
mod scalar_rules;
mod schema;
mod schema_match;
mod simd;
mod summary;
#[doc(hidden)]
pub mod text_conversion;
#[doc(hidden)]
pub mod text_output;
mod workspace;

pub use error::CoreError;
pub use execution::ArrowExecution;
#[doc(hidden)]
pub use execution::text::converted_value;
pub use licanius_engine::numeric::{Bound, BoundValue, FieldRules, ScalarValue, float_is_multiple};
pub use licanius_engine::{BoundedText, ErrorCode, StringFormat, bounded_text};
#[doc(hidden)]
pub use licanius_engine::{checked_count_add, prefix_has_room};
pub use numeric::PreparedRule;
pub use pattern::PatternScratch;
pub use report::{ErrorSample, SAMPLE_BYTES, ValidationReport};
pub use scalar_rules::{
    LengthLimits, Member, RULE_LITERAL_BYTES, RULE_SCHEMA_BYTES, ScalarRuleDeclaration, ScalarRules,
};
pub use schema::{ArrowStorage, CompiledField, CompiledSchema, FieldSpec, PrimitiveType};
pub use schema_match::{
    SCHEMA_ISSUE_BYTES, SchemaComparisonError, SchemaFields, SchemaIssue, SchemaIssueCode,
    SchemaReport, SourceField, SourceLayout, SourceType, check_record_root, compare_field_layouts,
    compare_schema, compare_schema_fields, compare_text_schema_fields,
};
pub use summary::FailureCounts;
pub use workspace::{
    FIELD_VIEW_BYTES, PARALLEL_SAMPLE_CAP, REPORT_FIXED_BYTES, SchemaBudget, SchemaPlan,
    WorkspacePlan, reserve_schema_issues,
};

#[cfg(test)]
mod tests;
