//! Shared checked counter and prefix-capacity operations.

/// Add diagnostic counts without allowing wraparound to change report validity.
#[inline]
pub fn checked_count_add(current: u64, increment: u64) -> Option<u64> {
    current.checked_add(increment)
}

/// Whether a route's already ordered diagnostic prefix can retain another item.
///
/// This describes only the common bounded-prefix operation. Routes keep their
/// own sample representation, ordering strategy, and any pending-item policy.
#[inline]
pub fn prefix_has_room(retained: usize, cap: usize) -> bool {
    retained < cap
}

#[cfg(test)]
mod tests {
    use super::{checked_count_add, prefix_has_room};

    #[test]
    fn checked_counts_and_prefix_capacity_cover_boundaries() {
        assert_eq!(checked_count_add(0, 0), Some(0));
        assert_eq!(checked_count_add(u64::MAX - 1, 1), Some(u64::MAX));
        assert_eq!(checked_count_add(u64::MAX, 1), None);

        assert!(!prefix_has_room(0, 0));
        assert!(prefix_has_room(0, 1));
        assert!(!prefix_has_room(1, 1));
        assert!(prefix_has_room(99, 100));
        assert!(!prefix_has_room(100, 100));
    }
}
