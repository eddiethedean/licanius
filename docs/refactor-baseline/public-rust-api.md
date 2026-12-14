---
tags:
  - Archive
search:
  boost: 0.4
---

# Public Rust core paths

The core crate exposes these stable crate-root paths. `crates/licanius-core/tests/public_api.rs`
imports every item so a refactor that removes or renames a path fails the Rust test suite.

```text
licanius_core::ArrowExecution
licanius_core::ArrowStorage
licanius_core::Bound
licanius_core::BoundValue
licanius_core::BoundedText
licanius_core::CompiledField
licanius_core::CompiledSchema
licanius_core::CoreError
licanius_core::ErrorCode
licanius_core::ErrorSample
licanius_core::FailureCounts
licanius_core::FIELD_VIEW_BYTES
licanius_core::FieldRules
licanius_core::FieldSpec
licanius_core::LengthLimits
licanius_core::Member
licanius_core::PARALLEL_SAMPLE_CAP
licanius_core::PatternScratch
licanius_core::PreparedRule
licanius_core::PrimitiveType
licanius_core::REPORT_FIXED_BYTES
licanius_core::RULE_LITERAL_BYTES
licanius_core::RULE_SCHEMA_BYTES
licanius_core::SAMPLE_BYTES
licanius_core::SCHEMA_ISSUE_BYTES
licanius_core::ScalarRuleDeclaration
licanius_core::ScalarRules
licanius_core::ScalarValue
licanius_core::SchemaBudget
licanius_core::SchemaComparisonError
licanius_core::SchemaIssue
licanius_core::SchemaIssueCode
licanius_core::SchemaPlan
licanius_core::SchemaReport
licanius_core::SourceField
licanius_core::SourceLayout
licanius_core::SourceType
licanius_core::StringFormat
licanius_core::ValidationReport
licanius_core::WorkspacePlan
licanius_core::bounded_text
licanius_core::check_record_root
licanius_core::compare_schema
licanius_core::compare_schema_fields
licanius_core::float_is_multiple
licanius_core::reserve_schema_issues
```

The PyO3 crate builds the `licanius._native` extension; it does not expose a separate
public Rust library API. The Python public import and pickle paths are pinned in
`tests/test_refactor_compatibility.py` and `tests/test_exception_serialization.py`.
