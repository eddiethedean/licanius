// This compile-only import list pins the crate-root Rust paths used by downstreams.
#[allow(unused_imports)]
use licanius_core::{
    ArrowExecution, ArrowStorage, Bound, BoundValue, BoundedText, CompiledField, CompiledSchema,
    CoreError, ErrorCode, ErrorSample, FIELD_VIEW_BYTES, FailureCounts, FieldRules, FieldSpec,
    LengthLimits, Member, PARALLEL_SAMPLE_CAP, PatternScratch, PreparedRule, PrimitiveType,
    REPORT_FIXED_BYTES, RULE_LITERAL_BYTES, RULE_SCHEMA_BYTES, SAMPLE_BYTES, SCHEMA_ISSUE_BYTES,
    ScalarRuleDeclaration, ScalarRules, ScalarValue, SchemaBudget, SchemaComparisonError,
    SchemaIssue, SchemaIssueCode, SchemaPlan, SchemaReport, SourceField, SourceLayout, SourceType,
    StringFormat, ValidationReport, WorkspacePlan, bounded_text, check_record_root, compare_schema,
    compare_schema_fields, float_is_multiple, reserve_schema_issues,
};

#[test]
fn public_core_paths_remain_importable() {
    assert!(licanius_core::float_is_multiple(6.0, 3.0));
    assert_eq!(licanius_core::bounded_text("api", 8), "api");
    assert!(licanius_core::check_record_root(false).is_ok());
}

#[test]
fn nested_arrow_import_schema_reuses_the_compiled_layout() {
    use licanius_core::nested::{Field, NestedSchema, Node};
    use std::sync::Arc;

    let compiled = CompiledSchema::new(vec![FieldSpec {
        name: "value".into(),
        primitive: PrimitiveType::Int64,
        nullable: false,
        lower: None,
        upper: None,
        rules: FieldRules::default(),
    }])
    .unwrap();
    let root = |index| {
        Arc::new(Node::Struct {
            union: None,
            fields: vec![Field {
                name_id: 0,
                node: Arc::new(Node::Scalar { index }),
            }],
            lookup: [("value".into(), 0)].into(),
            max_key_chars: 5,
        })
    };
    let nested = NestedSchema::new(root(0), vec!["value".into()], &compiled).unwrap();
    let imported = nested.arrow_import_schema();
    assert_eq!(imported, compiled.arrow_schema());
    assert!(Arc::ptr_eq(&imported, &nested.arrow_import_schema()));
    assert!(matches!(
        NestedSchema::new(root(1), vec!["value".into()], &compiled),
        Err(CoreError::InvalidOption(
            "nested scalar references an unknown compiled field"
        ))
    ));
}
