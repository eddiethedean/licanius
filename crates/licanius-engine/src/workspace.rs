//! Budget checks shared by format-specific workspace planners.

/// A computed workspace reservation exceeds the caller's budget.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct BudgetExceeded {
    pub required_bytes: usize,
    pub budget_bytes: usize,
}

/// Check the computed reservation before allocating or acquiring input.
#[inline]
pub fn check_budget(required_bytes: usize, budget_bytes: usize) -> Result<(), BudgetExceeded> {
    if required_bytes > budget_bytes {
        Err(BudgetExceeded {
            required_bytes,
            budget_bytes,
        })
    } else {
        Ok(())
    }
}

// Include spare buckets and control bytes in the compiled metadata estimate.
#[doc(hidden)]
pub fn map_bytes<K, V, S>(map: &std::collections::HashMap<K, V, S>) -> usize {
    let capacity = map.capacity();
    if capacity == 0 {
        0
    } else {
        capacity * 2 * (std::mem::size_of::<(K, V)>() + 1) + 16
    }
}

#[cfg(test)]
mod tests {
    use super::{BudgetExceeded, check_budget};

    #[test]
    fn reservation_boundary() {
        assert_eq!(check_budget(0, 0), Ok(()));
        assert_eq!(check_budget(usize::MAX, usize::MAX), Ok(()));
        assert_eq!(
            check_budget(10, 9),
            Err(BudgetExceeded {
                required_bytes: 10,
                budget_bytes: 9
            }),
        );
    }
}
