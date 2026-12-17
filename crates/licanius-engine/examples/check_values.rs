use licanius_engine::numeric::{Bound, BoundValue, FieldRules, check_signed};
use licanius_engine::workspace::{BudgetExceeded, check_budget};
use licanius_engine::{BoundedText, ErrorCode, checked_count_add, prefix_has_room};

fn main() {
    let lower = Bound {
        value: BoundValue::Signed(1),
        inclusive: true,
    };
    let rules = FieldRules::default();
    assert_eq!(check_signed(3, Some(lower), None, rules), None);
    let issue = check_signed(0, Some(lower), None, rules);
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
