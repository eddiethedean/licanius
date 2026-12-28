use licanius_engine::{
    ErrorCode, ScalarType,
    exact_layout::Component,
    exact_rules::ExactRules,
    numeric::ScalarValue,
    scalar_conversion::{JsonNumberKind, float_for_target, parse_json_number, parse_text_value},
    scalar_rules::{Member, ScalarRuleDeclaration, ScalarRules},
    schema::{FieldSpec, ScalarSchema},
};

#[test]
fn scalar_membership_rejects_incompatible_and_nonfinite_values() {
    let rules = ScalarRules::compile(
        ScalarRuleDeclaration {
            membership: Some(vec![Member::Scalar(ScalarValue::Float(1.0))]),
            ..Default::default()
        },
        ScalarType::Float64,
    )
    .unwrap();

    assert_eq!(rules.check_scalar_membership(ScalarValue::Float(1.0)), None);
    assert_eq!(
        rules.check_scalar_membership(ScalarValue::Float(2.0)),
        Some(ErrorCode::NotInSet)
    );
    assert_eq!(
        rules.check_scalar_membership(ScalarValue::Boolean(true)),
        Some(ErrorCode::TypeMismatch)
    );
    for value in [f64::NAN, f64::NEG_INFINITY, f64::INFINITY] {
        assert_eq!(
            rules.check_scalar_membership(ScalarValue::Float(value)),
            Some(ErrorCode::NonFinite)
        );
    }
}

#[test]
fn date32_checks_the_storage_width_before_the_declared_bounds() {
    let rules = ExactRules::new("tdD".into(), Some(Default::default()), None).unwrap();
    for ticks in [i64::from(i32::MIN), i64::from(i32::MAX)] {
        assert!(rules.check_ticks(ticks).is_none());
    }
    for ticks in [i64::from(i32::MIN) - 1, i64::from(i32::MAX) + 1] {
        assert_eq!(
            rules.check_ticks(ticks).unwrap().code,
            ErrorCode::OutOfRange
        );
    }
}

#[test]
fn interval_components_check_their_respective_storage_widths() {
    for (format, components) in [
        ("tiM", &[Component::Months][..]),
        ("tiD", &[Component::Days, Component::Milliseconds]),
        (
            "tin",
            &[Component::Months, Component::Days, Component::Nanoseconds],
        ),
    ] {
        let rules = ExactRules::new(format.into(), None, Some(Default::default())).unwrap();
        for (index, &component) in components.iter().enumerate() {
            let mut parts = [0; 3];
            if component == Component::Nanoseconds {
                for value in [i64::MIN, i64::MAX] {
                    parts[index] = value;
                    assert!(rules.check_interval(parts).is_none());
                }
                continue;
            }
            for value in [i64::from(i32::MIN), i64::from(i32::MAX)] {
                parts[index] = value;
                assert!(rules.check_interval(parts).is_none());
            }
            for value in [i64::from(i32::MIN) - 1, i64::from(i32::MAX) + 1] {
                parts[index] = value;
                let finding = rules.check_interval(parts).unwrap();
                assert_eq!(finding.code, ErrorCode::OutOfRange);
                assert_eq!(finding.component, Some(component));
            }
        }
    }
}

#[test]
fn interval_padding_is_checked_before_whole_value_rules() {
    let cases = [
        (
            "tiM",
            vec![5],
            [5, 0, 0],
            [6, 0, 0],
            vec![[5, 1, 0], [5, 0, -1]],
        ),
        ("tiD", vec![5, 6], [5, 6, 0], [5, 7, 0], vec![[5, 6, 1]]),
    ];
    for (format, excluded, forbidden, valid, malformed) in cases {
        let rules = ExactRules::new(
            format.into(),
            None,
            Some((None, Some(excluded), vec![], vec![])),
        )
        .unwrap();
        assert_eq!(
            rules.check_interval(forbidden).unwrap().code,
            ErrorCode::ForbiddenValue,
            "{format}"
        );
        assert!(rules.check_interval(valid).is_none(), "{format}");
        for input in malformed {
            let finding = rules
                .check_interval(input)
                .expect("invalid interval padding");
            assert_eq!(finding.code, ErrorCode::OutOfRange, "{format} {input:?}");
            assert_eq!(finding.component, None);
        }
    }
}

#[test]
fn compiled_field_checks_numeric_constraints_and_membership() {
    use licanius_engine::numeric::{Bound, BoundValue};

    let schema = ScalarSchema::compile(
        vec![FieldSpec {
            name: "qty".into(),
            primitive: ScalarType::UInt8,
            nullable: false,
            lower: Some(Bound {
                value: BoundValue::Integer(1),
                inclusive: true,
            }),
            upper: None,
            rules: Default::default(),
        }],
        vec![Some(ScalarRuleDeclaration {
            membership: Some(vec![Member::Scalar(ScalarValue::Unsigned(1))]),
            ..Default::default()
        })],
    )
    .unwrap();

    let field = schema.field(0).unwrap();
    assert_eq!(field.check_scalar(ScalarValue::Unsigned(1)), None);
    assert_eq!(
        field.check_scalar(ScalarValue::Unsigned(2)),
        Some(ErrorCode::NotInSet)
    );
    assert_eq!(
        field.check_scalar(ScalarValue::Unsigned(0)),
        Some(ErrorCode::LowerBound)
    );
    assert_eq!(
        field.check_scalar(ScalarValue::Unsigned(256)),
        Some(ErrorCode::OutOfRange)
    );
}

#[test]
fn scalar_conversion_rejects_incompatible_targets() {
    use ScalarType::*;
    for ty in [Bool, UInt8, Int64, Utf8, LargeUtf8, Binary, LargeBinary] {
        assert_eq!(float_for_target(1.0, ty), Err(ErrorCode::TypeMismatch));
    }
    for ty in [Utf8, LargeUtf8, Binary, LargeBinary] {
        assert_eq!(parse_text_value("1.5", ty), Err(ErrorCode::TypeMismatch));
        assert_eq!(
            parse_json_number("1.5", JsonNumberKind::FractionOrExponent, ty, false),
            Err(ErrorCode::TypeMismatch)
        );
        assert_eq!(
            parse_json_number("1", JsonNumberKind::Integer, ty, true),
            Err(ErrorCode::TypeMismatch)
        );
    }
    for ty in [Float32, Float64] {
        assert_eq!(float_for_target(1.5, ty), Ok(ScalarValue::Float(1.5)));
    }
}

#[test]
fn binary16_representation_precedes_numeric_rules() {
    use licanius_engine::numeric::{Bound, BoundValue};
    let plan = ScalarSchema::compile(
        vec![FieldSpec {
            name: "x".into(),
            primitive: ScalarType::Float16,
            nullable: false,
            lower: Some(Bound {
                value: BoundValue::Float(0.0),
                inclusive: true,
            }),
            upper: None,
            rules: Default::default(),
        }],
        vec![],
    )
    .unwrap();
    let check = |x| plan.field(0).unwrap().check_scalar(ScalarValue::Float(x));
    for x in [0.0, -0.0, 2f64.powi(-24), 65504.0] {
        assert_eq!(check(x), None);
    }
    assert_eq!(check(-65504.0), Some(ErrorCode::LowerBound));
    for x in [0.1, -0.1, 2f64.powi(-25), 1.0 + 2f64.powi(-11)] {
        assert_eq!(check(x), Some(ErrorCode::PrecisionLoss));
    }
    for x in [-65505.0, 65505.0, 1e100] {
        assert_eq!(check(x), Some(ErrorCode::OutOfRange));
    }
    for x in [f64::NAN, f64::INFINITY, f64::NEG_INFINITY] {
        assert_eq!(check(x), Some(ErrorCode::NonFinite));
    }
}

#[test]
fn fixed_binary_width_is_part_of_the_scalar_type() {
    let field = FieldSpec {
        name: "x".into(),
        primitive: ScalarType::FixedSizeBinary(-1),
        nullable: false,
        lower: None,
        upper: None,
        rules: Default::default(),
    };
    assert!(ScalarSchema::compile(vec![field], vec![]).is_err());

    for width in [0, 2] {
        let rules = ScalarRules::compile(
            ScalarRuleDeclaration::default(),
            ScalarType::FixedSizeBinary(width),
        )
        .unwrap();
        for value in [b"".as_slice(), b"A", b"AB", b"XYZ"] {
            assert_eq!(
                rules.check_binary(value),
                (value.len() != width as usize).then_some(ErrorCode::TypeMismatch)
            );
        }
    }
}
