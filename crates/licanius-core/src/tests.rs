use crate::report::Accumulator;
use crate::*;
use arrow_array::{ArrayRef, Float64Array, RecordBatch, UInt8Array, UInt64Array};
use arrow_schema::extension::EXTENSION_TYPE_NAME_KEY;
use arrow_schema::{DataType, Field, Schema};
use std::mem::size_of;
use std::sync::Arc;

#[test]
fn root_extension_is_rejected_by_schema_comparison_and_batch_validation() {
    let expected =
        CompiledSchema::new(vec![field("x", PrimitiveType::UInt64, false, None, None)]).unwrap();
    let actual = expected
        .arrow_schema()
        .as_ref()
        .clone()
        .with_metadata([(EXTENSION_TYPE_NAME_KEY.to_owned(), "custom.root".to_owned())]);
    let (mut execution, issues) = ArrowExecution::try_new(&expected, 0, 1, false, 4096).unwrap();
    let invalid = check_record_root(true).unwrap_err();
    assert!(
        matches!(compare_schema(&expected, &actual, 0, issues, SchemaBudget {
        other_bytes: 0, limit: 4096,
    }), Err(SchemaComparisonError::Core(error)) if error == invalid)
    );
    let batch = RecordBatch::new_empty(Arc::new(actual));
    assert_eq!(execution.add_batch(&batch), Err(invalid));
    assert!(execution.finish().is_err());
}

fn field(
    name: &str,
    primitive: PrimitiveType,
    nullable: bool,
    lower: Option<Bound>,
    upper: Option<Bound>,
) -> FieldSpec {
    FieldSpec {
        name: name.into(),
        primitive,
        nullable,
        lower,
        upper,
        rules: FieldRules::default(),
    }
}

#[test]
fn workspace_formula_and_sample_layout_are_fixed() {
    assert_eq!(SAMPLE_BYTES, 16);
    let schema =
        CompiledSchema::new(vec![field("a", PrimitiveType::UInt8, false, None, None)]).unwrap();
    let plan = WorkspacePlan::for_schema(&schema, 100).unwrap();
    assert_eq!(
        plan.required_bytes,
        size_of::<ArrowExecution>()
            + 100 * SAMPLE_BYTES
            + SchemaPlan::for_cap(100).unwrap().required_bytes
    );
}

#[test]
fn scalar_types_map_to_exact_arrow_types() {
    let expected = [
        (PrimitiveType::UInt8, DataType::UInt8),
        (PrimitiveType::UInt16, DataType::UInt16),
        (PrimitiveType::UInt32, DataType::UInt32),
        (PrimitiveType::UInt64, DataType::UInt64),
        (PrimitiveType::Int8, DataType::Int8),
        (PrimitiveType::Int16, DataType::Int16),
        (PrimitiveType::Int32, DataType::Int32),
        (PrimitiveType::Int64, DataType::Int64),
        (PrimitiveType::Null, DataType::Null),
        (PrimitiveType::Float16, DataType::Float16),
        (
            PrimitiveType::FixedSizeBinary(2),
            DataType::FixedSizeBinary(2),
        ),
        (PrimitiveType::BinaryView, DataType::BinaryView),
        (PrimitiveType::Utf8View, DataType::Utf8View),
        (PrimitiveType::Float32, DataType::Float32),
        (PrimitiveType::Float64, DataType::Float64),
        (PrimitiveType::Bool, DataType::Boolean),
        (PrimitiveType::Utf8, DataType::Utf8),
        (PrimitiveType::LargeUtf8, DataType::LargeUtf8),
        (PrimitiveType::Binary, DataType::Binary),
        (PrimitiveType::LargeBinary, DataType::LargeBinary),
    ];
    for (primitive, arrow) in expected {
        assert_eq!(
            PrimitiveType::parse(match primitive {
                PrimitiveType::UInt8 => "UInt8",
                PrimitiveType::UInt16 => "UInt16",
                PrimitiveType::UInt32 => "UInt32",
                PrimitiveType::UInt64 => "UInt64",
                PrimitiveType::Int8 => "Int8",
                PrimitiveType::Int16 => "Int16",
                PrimitiveType::Int32 => "Int32",
                PrimitiveType::Int64 => "Int64",
                PrimitiveType::Null => "Null",
                PrimitiveType::Float16 => "Float16",
                PrimitiveType::FixedSizeBinary(_) => "FixedSizeBinary:2",
                PrimitiveType::BinaryView => "BinaryView",
                PrimitiveType::Utf8View => "Utf8View",
                PrimitiveType::Float32 => "Float32",
                PrimitiveType::Float64 => "Float64",
                PrimitiveType::Bool => "Bool",
                PrimitiveType::Utf8 => "Utf8",
                PrimitiveType::LargeUtf8 => "LargeUtf8",
                PrimitiveType::Binary => "Binary",
                PrimitiveType::LargeBinary => "LargeBinary",
            })
            .unwrap(),
            primitive
        );
        assert_eq!(primitive.arrow_type(), arrow);
    }
}

#[test]
fn exclusive_float_endpoints_reject_empty_representable_interval() {
    let lo = 1.0f64;
    let hi = lo.next_up();
    let result = CompiledSchema::new(vec![field(
        "x",
        PrimitiveType::Float64,
        false,
        Some(Bound {
            value: BoundValue::Float(lo),
            inclusive: false,
        }),
        Some(Bound {
            value: BoundValue::Float(hi),
            inclusive: false,
        }),
    )]);
    assert!(result.is_err());
}

#[test]
fn integer_operands_on_float_fields_apply_to_scalar_and_arrow_scans() {
    let mut spec = field(
        "x",
        PrimitiveType::Float64,
        false,
        Some(Bound {
            value: BoundValue::Signed(-4),
            inclusive: true,
        }),
        None,
    );
    spec.rules.multiple_of = Some(BoundValue::Integer(2));
    let schema = CompiledSchema::new(vec![spec]).unwrap();
    let values = [-6.0, -4.0, 3.0, 4.0];
    let expected = [
        Some(ErrorCode::LowerBound),
        None,
        Some(ErrorCode::NotMultipleOf),
        None,
    ];
    for (value, code) in values.into_iter().zip(expected) {
        assert_eq!(
            schema
                .field(0)
                .unwrap()
                .check_scalar(ScalarValue::Float(value)),
            code
        );
    }

    let batch = RecordBatch::try_new(
        schema.arrow_schema(),
        vec![Arc::new(Float64Array::from(values.to_vec()))],
    )
    .unwrap();
    let (mut execution, _) = ArrowExecution::try_new(&schema, 4, 1, false, usize::MAX).unwrap();
    execution.add_batch(&batch).unwrap();
    let report = execution.finish().unwrap();
    assert_eq!(report.error_count, 2);
    assert_eq!(
        report
            .samples
            .iter()
            .map(|sample| (sample.row, sample.code))
            .collect::<Vec<_>>(),
        [(0, ErrorCode::LowerBound), (2, ErrorCode::NotMultipleOf)],
    );
}

#[test]
fn float32_conflict_checks_compare_normalized_operands() {
    let inclusive = |value| {
        Some(Bound {
            value,
            inclusive: true,
        })
    };
    let mut spec = field(
        "x",
        PrimitiveType::Float32,
        false,
        inclusive(BoundValue::Signed(4)),
        inclusive(BoundValue::Float(4.0)),
    );
    spec.rules.equal = Some(BoundValue::Integer(4));
    spec.rules.multiple_of = Some(BoundValue::Signed(2));
    assert!(CompiledSchema::new(vec![spec.clone()]).is_ok());

    spec.rules.not_equal = Some(BoundValue::Float(4.0));
    let error = CompiledSchema::new(vec![spec]).unwrap_err();
    assert!(error.contains("Eq and Ne conflict"));
}

#[test]
fn independent_scalar_scan_preserves_row_major_primary_errors_and_counts() {
    let schema = CompiledSchema::new(vec![
        field(
            "a",
            PrimitiveType::UInt8,
            false,
            Some(Bound {
                value: BoundValue::Integer(1),
                inclusive: true,
            }),
            None,
        ),
        field(
            "b",
            PrimitiveType::Float64,
            true,
            Some(Bound {
                value: BoundValue::Float(0.0),
                inclusive: false,
            }),
            None,
        ),
    ])
    .unwrap();
    let arrow_schema = Arc::new(Schema::new(vec![
        Field::new("a", DataType::UInt8, false),
        Field::new("b", DataType::Float64, true),
    ]));
    let batch = RecordBatch::try_new(
        arrow_schema,
        vec![
            Arc::new(UInt8Array::from(vec![0, 2, 3])) as ArrayRef,
            Arc::new(Float64Array::from(vec![
                Some(f64::NAN),
                Some(-0.0),
                Some(1.0),
            ])) as ArrayRef,
        ],
    )
    .unwrap();
    let plan = WorkspacePlan::for_schema(&schema, 3).unwrap();
    let mut acc = Accumulator::try_new(3).unwrap();
    acc.add_batch(&schema, &batch).unwrap();
    let report = acc.finish(plan).unwrap();
    assert_eq!(report.rows_examined, 3);
    assert_eq!(report.error_count, 3);
    assert_eq!(
        report
            .samples
            .iter()
            .map(|e| (e.row, e.field_index, e.code))
            .collect::<Vec<_>>(),
        vec![
            (0, 0, ErrorCode::LowerBound),
            (0, 1, ErrorCode::NonFinite),
            (1, 1, ErrorCode::LowerBound),
        ]
    );
}

#[test]
fn bounded_samples_keep_earliest_row_major_errors_after_column_scan() {
    let schema = CompiledSchema::new(vec![
        field(
            "a",
            PrimitiveType::UInt8,
            false,
            Some(Bound {
                value: BoundValue::Integer(1),
                inclusive: true,
            }),
            None,
        ),
        field(
            "b",
            PrimitiveType::UInt8,
            false,
            Some(Bound {
                value: BoundValue::Integer(1),
                inclusive: true,
            }),
            None,
        ),
    ])
    .unwrap();
    let arrow_schema = Arc::new(Schema::new(vec![
        Field::new("a", DataType::UInt8, false),
        Field::new("b", DataType::UInt8, false),
    ]));
    // Column-major scanning encounters (row 2, field 0) before
    // (row 0, field 1); the bounded prefix must still be row-major.
    let batch = RecordBatch::try_new(
        arrow_schema,
        vec![
            Arc::new(UInt8Array::from(vec![1, 1, 0])) as ArrayRef,
            Arc::new(UInt8Array::from(vec![0, 1, 1])) as ArrayRef,
        ],
    )
    .unwrap();
    let plan = WorkspacePlan::for_schema(&schema, 1).unwrap();
    let mut acc = Accumulator::try_new(1).unwrap();
    acc.add_batch(&schema, &batch).unwrap();
    let report = acc.finish(plan).unwrap();
    assert_eq!(report.error_count, 2);
    assert_eq!(
        report
            .samples
            .iter()
            .map(|e| (e.row, e.field_index, e.code))
            .collect::<Vec<_>>(),
        vec![(0, 1, ErrorCode::LowerBound)]
    );
}

#[test]
fn exact_dyadic_float_multiple_handles_subnormals_and_signed_zero() {
    assert!(float_is_multiple(0.5, 0.25));
    assert!(!float_is_multiple(0.3, 0.1));
    assert!(float_is_multiple(-0.0, f64::from_bits(1)));
    assert!(float_is_multiple(f64::from_bits(1), f64::from_bits(1)));
    assert!(!float_is_multiple(f64::from_bits(1), f64::from_bits(2)));
}

#[test]
fn float_multiple_rejects_zero_divisors_and_nonfinite_inputs() {
    for divisor in [0.0, -0.0, f64::INFINITY, f64::NEG_INFINITY, f64::NAN] {
        assert!(!float_is_multiple(4.0, divisor));
        assert!(!float_is_multiple(0.0, divisor));
    }
    for value in [f64::INFINITY, f64::NEG_INFINITY, f64::NAN] {
        assert!(!float_is_multiple(value, 2.0));
    }
}

#[test]
fn bounded_text_handles_maximum_capacity_and_utf8_boundary() {
    let exact = "雪".repeat(21_845);
    assert_eq!(BoundedText::<65_535>::new(&exact).as_str(), exact);
    let truncated = BoundedText::<7>::new("雪雪雪");
    assert_eq!(truncated.as_str(), "雪…");
}

#[test]
fn integer_upper_bounds_do_not_overflow_at_max() {
    let schema = CompiledSchema::new(vec![field(
        "x",
        PrimitiveType::UInt64,
        false,
        Some(Bound {
            value: BoundValue::Integer(u64::MAX),
            inclusive: false,
        }),
        None,
    )]);
    assert!(schema.is_err());
    let schema = CompiledSchema::new(vec![field(
        "x",
        PrimitiveType::UInt64,
        false,
        None,
        Some(Bound {
            value: BoundValue::Integer(u64::MAX),
            inclusive: false,
        }),
    )])
    .unwrap();
    assert_eq!(
        schema.fields()[0].upper.unwrap().value,
        BoundValue::Integer(u64::MAX)
    );
}

#[test]
fn empty_batch_does_not_increment_rows() {
    let schema =
        CompiledSchema::new(vec![field("x", PrimitiveType::UInt64, false, None, None)]).unwrap();
    let arrow_schema = Arc::new(Schema::new(vec![Field::new("x", DataType::UInt64, false)]));
    let batch = RecordBatch::try_new(
        arrow_schema,
        vec![Arc::new(UInt64Array::from(Vec::<u64>::new())) as ArrayRef],
    )
    .unwrap();
    let mut acc = Accumulator::try_new(0).unwrap();
    acc.add_batch(&schema, &batch).unwrap();
    assert_eq!(
        acc.finish(WorkspacePlan::for_schema(&schema, 0).unwrap())
            .unwrap()
            .rows_examined,
        0
    );
}

#[test]
fn synthetic_row_and_error_counters_fail_closed_on_overflow() {
    let schema =
        CompiledSchema::new(vec![field("x", PrimitiveType::UInt64, false, None, None)]).unwrap();
    let arrow_schema = Arc::new(Schema::new(vec![Field::new("x", DataType::UInt64, false)]));
    let batch = RecordBatch::try_new(
        arrow_schema,
        vec![Arc::new(UInt64Array::from(vec![1])) as ArrayRef],
    )
    .unwrap();

    let mut rows = Accumulator::try_new(0).unwrap();
    rows.rows_examined = u64::MAX;
    assert_eq!(
        rows.add_batch(&schema, &batch).unwrap_err(),
        CoreError::CountOverflow("row count overflow")
    );

    let mut errors = Accumulator::try_new(0).unwrap();
    errors.error_count = u64::MAX;
    assert_eq!(
        errors.record(0, 0, ErrorCode::LowerBound).unwrap_err(),
        CoreError::CountOverflow("error count overflow")
    );
}

#[test]
fn fixed_bounded_schema_text_is_utf8_safe_and_marked() {
    let text = "列".repeat(120);
    let bounded = BoundedText::<256>::new(&text);
    assert!(bounded.as_str().ends_with('…'));
    assert!(bounded.as_str().len() <= 256);
    assert!(bounded.as_str().is_char_boundary(bounded.as_str().len()));
}

#[test]
fn rejected_spellings_are_counted_exactly_at_every_cap() {
    let mut expected = CompiledSchema::new(vec![
        field("X", PrimitiveType::UInt64, false, None, None),
        field("Y", PrimitiveType::UInt64, false, None, None),
    ])
    .unwrap();
    expected
        .set_rejected_names(vec![("x".into(), 0), ("y".into(), 1)], 2)
        .unwrap();
    assert!(
        expected
            .clone()
            .set_rejected_names(vec![("z".into(), 2)], 2)
            .is_err()
    );
    // `x` replaces the missing `X`; `y` is rejected while `Y` is present.
    let actual = Schema::new(vec![
        Field::new("y", DataType::UInt64, false),
        Field::new("x", DataType::UInt64, false),
        Field::new("Y", DataType::UInt64, false),
        Field::new("x", DataType::UInt64, false),
    ]);
    let budget = SchemaBudget {
        other_bytes: 0,
        limit: 1 << 20,
    };
    let mut full = Vec::new();
    for cap in 0..=4 {
        let report = compare_schema(
            &expected,
            &actual,
            cap,
            reserve_schema_issues(cap).unwrap(),
            budget,
        )
        .unwrap();
        assert_eq!(report.issue_count, 3, "cap {cap}");
        let found: Vec<_> = report
            .issues
            .iter()
            .map(|issue| {
                (
                    issue.code,
                    issue.name.as_str().to_owned(),
                    issue.declaration_index,
                    issue.source_index,
                )
            })
            .collect();
        assert_eq!(found.len(), cap.min(3));
        if cap >= 3 {
            full = found;
        }
    }
    assert_eq!(
        full,
        vec![
            (
                SchemaIssueCode::ForbiddenName,
                "y".to_owned(),
                Some(1),
                Some(0)
            ),
            (
                SchemaIssueCode::ForbiddenName,
                "x".to_owned(),
                Some(0),
                Some(1)
            ),
            (
                SchemaIssueCode::ForbiddenName,
                "x".to_owned(),
                Some(0),
                Some(3)
            ),
        ]
    );
}

#[test]
fn native_arrow_views_validate_sliced_inline_and_referenced_values() {
    use arrow_array::{BinaryViewArray, StringViewArray};
    let rules = || {
        Some(ScalarRuleDeclaration {
            length: LengthLimits {
                min: None,
                max: Some(12),
            },
            ..Default::default()
        })
    };
    let schema = CompiledSchema::with_scalar_rules(
        vec![
            field("text", PrimitiveType::Utf8View, true, None, None),
            field("bytes", PrimitiveType::BinaryView, false, None, None),
        ],
        vec![],
        vec![rules(), rules()],
    )
    .unwrap();
    let text = StringViewArray::from(vec![
        Some("skip"),
        Some("ééééééé"),
        None,
        Some("1234567890123"),
    ]);
    let bytes = BinaryViewArray::from(vec![
        Some(&b"skip"[..]),
        Some(&b"\xff123456789012"[..]),
        None,
        Some(&b"123456789012"[..]),
    ]);
    let batch = RecordBatch::try_from_iter([
        ("text", Arc::new(text) as ArrayRef),
        ("bytes", Arc::new(bytes) as ArrayRef),
    ])
    .unwrap()
    .slice(1, 3);
    let (mut run, _) = ArrowExecution::try_new(&schema, 4, 1, true, 1024 * 1024).unwrap();
    run.add_batch(&batch).unwrap();
    let report = run.finish().unwrap();
    assert_eq!((report.rows_examined, report.error_count), (3, 3));
    assert_eq!(
        report
            .samples
            .iter()
            .map(|s| (s.row, s.field_index, s.code))
            .collect::<Vec<_>>(),
        vec![
            (0, 1, ErrorCode::MaxLength),
            (1, 1, ErrorCode::NullNotAllowed),
            (2, 0, ErrorCode::MaxLength),
        ]
    );
}

#[test]
fn fixed_binary_rejects_negative_width_without_rules() {
    let compile = |width| {
        CompiledSchema::new(vec![field(
            "x",
            PrimitiveType::FixedSizeBinary(width),
            false,
            None,
            None,
        )])
    };
    assert!(compile(-1).is_err());
    assert!(compile(0).is_ok());
}
