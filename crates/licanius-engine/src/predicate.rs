//! Scalar comparison and predicate truth values shared by source adapters.

use std::cmp::Ordering;

use crate::{ErrorCode, numeric::ScalarValue};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Truth {
    Unavailable,
    Unknown,
    False,
    True,
}

impl Truth {
    pub fn compare(order: Ordering, operator: u8) -> Self {
        let result = match operator {
            0 => order.is_eq(),
            1 => order.is_ne(),
            2 => order.is_lt(),
            3 => order.is_le(),
            4 => order.is_gt(),
            5 => order.is_ge(),
            _ => unreachable!("compiled predicate operator"),
        };
        if result { Self::True } else { Self::False }
    }
}

pub fn compare_scalar(left: ScalarValue, right: ScalarValue) -> Option<Ordering> {
    match (left, right) {
        (ScalarValue::Signed(a), ScalarValue::Signed(b)) => Some(a.cmp(&b)),
        (ScalarValue::Unsigned(a), ScalarValue::Unsigned(b)) => Some(a.cmp(&b)),
        (ScalarValue::Float(a), ScalarValue::Float(b)) if a.is_finite() && b.is_finite() => {
            a.partial_cmp(&b)
        }
        (ScalarValue::Boolean(a), ScalarValue::Boolean(b)) => Some(a.cmp(&b)),
        _ => None,
    }
}

pub fn representation_failure(code: ErrorCode) -> bool {
    matches!(
        code,
        ErrorCode::TypeMismatch
            | ErrorCode::OutOfRange
            | ErrorCode::NonFinite
            | ErrorCode::PrecisionLoss
            | ErrorCode::InvalidToken
            | ErrorCode::InvalidUnicode
    )
}
