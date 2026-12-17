//! Python-independent strict primitive validation engine.
//!
//! This crate owns only bounded diagnostic and traversal metadata. Arrow values
//! and bitmaps remain borrowed through Arrow Rust's imported array buffers.
#![deny(unsafe_code)]

mod arrow_kernels;
mod arrow_layout;
#[doc(hidden)]
pub mod dataset;
mod diagnostics;
mod dictionary_cache;
mod encoded;
mod error;
#[doc(hidden)]
pub mod exact;
mod execution;
mod formats;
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
mod workspace;

#[doc(hidden)]
pub use diagnostics::{checked_count_add, prefix_has_room};
pub use error::CoreError;
pub use execution::ArrowExecution;
#[doc(hidden)]
pub use execution::text::{check_text_buffers, converted_value};
pub use formats::StringFormat;
pub use numeric::{PreparedRule, ScalarValue, float_is_multiple};
pub use pattern::PatternScratch;
pub use report::{
    BoundedText, ErrorCode, ErrorSample, SAMPLE_BYTES, ValidationReport, bounded_text,
};
pub use scalar_rules::{
    LengthLimits, Member, RULE_LITERAL_BYTES, RULE_SCHEMA_BYTES, ScalarRuleDeclaration, ScalarRules,
};
pub use schema::{
    ArrowStorage, Bound, BoundValue, CompiledField, CompiledSchema, FieldRules, FieldSpec,
    PrimitiveType,
};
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
