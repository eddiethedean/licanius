use licanius_engine::numeric::{Bound, BoundValue, FieldRules, ScalarValue};
use licanius_engine::schema::{FieldSpec, ScalarSchema};
use licanius_engine::workspace::{BudgetExceeded, check_budget};
use licanius_engine::{BoundedText, ErrorCode, ScalarType, checked_count_add, prefix_has_room};

fn main() {
    let lower = Bound {
        value: BoundValue::Signed(1),
        inclusive: true,
    };
    let plan = ScalarSchema::compile(
        vec![FieldSpec {
            name: "quantity".into(),
            primitive: ScalarType::Int64,
            nullable: false,
            lower: Some(lower),
            upper: None,
            rules: FieldRules::default(),
        }],
        Vec::new(),
    )
    .expect("valid declaration");
    let field = plan.field(0).expect("compiled field");
    assert_eq!(field.check_scalar(ScalarValue::Signed(3)), None);
    let issue = field.check_scalar(ScalarValue::Signed(0));
    assert_eq!(issue, Some(ErrorCode::LowerBound));
    assert_eq!(checked_count_add(u64::MAX, 1), None);
    assert!(!prefix_has_room(1, 1));
    assert_eq!(BoundedText::<4>::new("ééé").as_str(), "…");
    assert_eq!(
        check_budget(8, 7),
        Err(BudgetExceeded {
            required_bytes: 8,
            budget_bytes: 7
        }),
    );
    println!("engine checks passed");
}
