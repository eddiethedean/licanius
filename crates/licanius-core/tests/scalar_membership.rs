use licanius_core::{
    CompiledSchema, ErrorCode, FieldRules, FieldSpec, Member, PrimitiveType, ScalarRuleDeclaration,
    ScalarValue,
};

fn schema_with_member(primitive: PrimitiveType, member: Member) -> CompiledSchema {
    let field = FieldSpec {
        name: "ratio".into(),
        primitive,
        nullable: false,
        lower: None,
        upper: None,
        rules: FieldRules::default(),
    };
    let rules = ScalarRuleDeclaration {
        membership: Some(vec![member]),
        ..Default::default()
    };
    CompiledSchema::with_scalar_rules(vec![field], vec![], vec![Some(rules)]).unwrap()
}

#[test]
fn public_float_membership_returns_nonfinite_before_searching_the_set() {
    for primitive in [PrimitiveType::Float64, PrimitiveType::Float32] {
        let schema = schema_with_member(primitive, Member::Scalar(ScalarValue::Float(1.0)));
        let field = schema.field(0).unwrap();
        let rules = field.scalar_rules().unwrap();

        for (value, expected) in [
            (f64::NAN, Some(ErrorCode::NonFinite)),
            (f64::INFINITY, Some(ErrorCode::NonFinite)),
            (f64::NEG_INFINITY, Some(ErrorCode::NonFinite)),
            (1.0, None),
            (2.0, Some(ErrorCode::NotInSet)),
        ] {
            let value = ScalarValue::Float(value);
            assert_eq!(field.check_scalar(value), expected);
            assert_eq!(rules.check_scalar(value), expected);
        }
    }
}

#[test]
fn public_scalar_membership_rejects_a_different_member_kind() {
    for (primitive, member) in [
        (
            PrimitiveType::UInt64,
            Member::Scalar(ScalarValue::Unsigned(1)),
        ),
        (PrimitiveType::Utf8, Member::Text("1".into())),
    ] {
        let schema = schema_with_member(primitive, member);
        let field = schema.field(0).unwrap();
        let rules = field.scalar_rules().unwrap();

        for value in [ScalarValue::Float(1.0), ScalarValue::Float(f64::NAN)] {
            assert_eq!(field.check_scalar(value), Some(ErrorCode::TypeMismatch));
            assert_eq!(rules.check_scalar(value), Some(ErrorCode::TypeMismatch));
        }
    }
}
