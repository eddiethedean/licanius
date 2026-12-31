//! Shared checked counter and prefix-capacity operations.

use std::fmt;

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

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum ErrorCode {
    NullNotAllowed = 1,
    NonFinite = 2,
    LowerBound = 3,
    UpperBound = 4,
    NotEqual = 5,
    ForbiddenValue = 6,
    NotMultipleOf = 7,
    TypeMismatch = 8,
    OutOfRange = 9,
    InvalidToken = 10,
    PrecisionLoss = 11,
    MissingField = 12,
    InvalidRow = 13,
    ExtraField = 14,
    InvalidKey = 15,
    InvalidUnicode = 16,
    MinLength = 17,
    MaxLength = 18,
    MinByteLength = 19,
    MaxByteLength = 20,
    Blank = 21,
    PrefixMismatch = 22,
    SuffixMismatch = 23,
    SubstringMissing = 24,
    NotInSet = 25,
    PatternInputTooLong = 26,
    PatternMismatch = 27,
    InvalidEmail = 28,
    InvalidUrl = 29,
    InvalidUuid = 30,
    PredicateFailed = 31,
    PredicateNull = 32,
    DatasetNull = 33,
    GroupCountBounds = 34,
    GroupKeyOrder = 35,
    GroupSumBounds = 36,
    NotMonotonic = 37,
    SequenceStep = 38,
    ForbiddenName = 39,
    DuplicateField = 40,
    DuplicateKey = 41,
    InvalidJson = 42,
    InvalidTensorShape = 43,
}

impl ErrorCode {
    pub const COUNT: usize = Self::InvalidTensorShape as usize;

    /// Resolve a stored internal diagnostic discriminant.
    pub fn from_tag(tag: u8) -> Option<Self> {
        const CODES: [Option<ErrorCode>; ErrorCode::COUNT + 1] = {
            let mut by_tag = [None; ErrorCode::COUNT + 1];
            let mut i = 0;
            while i < ORDERED_CODES.len() {
                let code = ORDERED_CODES[i];
                by_tag[code as usize] = Some(code);
                i += 1;
            }
            by_tag
        };
        CODES.get(usize::from(tag)).copied().flatten()
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::NullNotAllowed => "null_not_allowed",
            Self::NonFinite => "non_finite",
            Self::LowerBound => "lower_bound",
            Self::UpperBound => "upper_bound",
            Self::NotEqual => "not_equal",
            Self::DuplicateField => "duplicate_field",
            Self::InvalidJson => "invalid_json",
            Self::InvalidTensorShape => "invalid_tensor_shape",
            Self::DuplicateKey => "duplicate_key",
            Self::ForbiddenName => "forbidden_name",
            Self::ForbiddenValue => "forbidden_value",
            Self::NotMultipleOf => "not_multiple_of",
            Self::TypeMismatch => "type_mismatch",
            Self::OutOfRange => "out_of_range",
            Self::InvalidToken => "invalid_token",
            Self::PrecisionLoss => "precision_loss",
            Self::MissingField => "missing_field",
            Self::InvalidRow => "invalid_row",
            Self::ExtraField => "extra_field",
            Self::InvalidKey => "invalid_key",
            Self::InvalidUnicode => "invalid_unicode",
            Self::MinLength => "min_length",
            Self::MaxLength => "max_length",
            Self::MinByteLength => "min_byte_length",
            Self::MaxByteLength => "max_byte_length",
            Self::Blank => "blank",
            Self::PrefixMismatch => "prefix_mismatch",
            Self::SuffixMismatch => "suffix_mismatch",
            Self::SubstringMissing => "substring_missing",
            Self::NotInSet => "not_in_set",
            Self::PatternInputTooLong => "pattern_input_too_long",
            Self::PatternMismatch => "pattern_mismatch",
            Self::InvalidEmail => "invalid_email",
            Self::InvalidUrl => "invalid_url",
            Self::InvalidUuid => "invalid_uuid",
            Self::PredicateFailed => "predicate_failed",
            Self::PredicateNull => "predicate_null",
            Self::DatasetNull => "dataset_null",
            Self::GroupCountBounds => "group_count_bounds",
            Self::GroupKeyOrder => "group_key_order",
            Self::GroupSumBounds => "group_sum_bounds",
            Self::NotMonotonic => "not_monotonic",
            Self::SequenceStep => "sequence_step",
        }
    }
}

// Presentation order is independent of the discriminants used for indexing.
pub const ORDERED_CODES: [ErrorCode; ErrorCode::COUNT] = [
    ErrorCode::Blank,
    ErrorCode::DatasetNull,
    ErrorCode::DuplicateField,
    ErrorCode::DuplicateKey,
    ErrorCode::ExtraField,
    ErrorCode::ForbiddenName,
    ErrorCode::ForbiddenValue,
    ErrorCode::GroupCountBounds,
    ErrorCode::GroupKeyOrder,
    ErrorCode::GroupSumBounds,
    ErrorCode::InvalidEmail,
    ErrorCode::InvalidJson,
    ErrorCode::InvalidKey,
    ErrorCode::InvalidRow,
    ErrorCode::InvalidTensorShape,
    ErrorCode::InvalidToken,
    ErrorCode::InvalidUnicode,
    ErrorCode::InvalidUrl,
    ErrorCode::InvalidUuid,
    ErrorCode::LowerBound,
    ErrorCode::MaxByteLength,
    ErrorCode::MaxLength,
    ErrorCode::MinByteLength,
    ErrorCode::MinLength,
    ErrorCode::MissingField,
    ErrorCode::NonFinite,
    ErrorCode::NotEqual,
    ErrorCode::NotInSet,
    ErrorCode::NotMonotonic,
    ErrorCode::NotMultipleOf,
    ErrorCode::NullNotAllowed,
    ErrorCode::OutOfRange,
    ErrorCode::PatternInputTooLong,
    ErrorCode::PatternMismatch,
    ErrorCode::PrecisionLoss,
    ErrorCode::PredicateFailed,
    ErrorCode::PredicateNull,
    ErrorCode::PrefixMismatch,
    ErrorCode::SequenceStep,
    ErrorCode::SubstringMissing,
    ErrorCode::SuffixMismatch,
    ErrorCode::TypeMismatch,
    ErrorCode::UpperBound,
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BoundedText<const N: usize> {
    bytes: [u8; N],
    len: u16,
}

impl<const N: usize> BoundedText<N> {
    /// Copies UTF-8 into an inline buffer. The capacity must fit in a `u16`.
    ///
    /// ```compile_fail
    /// use licanius_engine::BoundedText;
    /// let _ = BoundedText::<65_536>::new("too much capacity");
    /// ```
    pub fn new(value: &str) -> Self {
        const { assert!(N <= u16::MAX as usize, "bounded text capacity exceeds u16") };
        let truncated = value.len() > N;
        let limit = if truncated { N.saturating_sub(3) } else { N };
        let mut end = value.len().min(limit);
        while !value.is_char_boundary(end) {
            end -= 1;
        }
        let mut bytes = [0; N];
        bytes[..end].copy_from_slice(&value.as_bytes()[..end]);
        if truncated && N >= 3 {
            bytes[end..end + 3].copy_from_slice("…".as_bytes());
            end += 3;
        }
        Self {
            bytes,
            len: end as u16,
        }
    }

    /// Renders a display value into the same bounded inline UTF-8 buffer.
    pub fn from_display(value: impl fmt::Display) -> Self {
        use fmt::Write;
        let mut out = Self::new("");
        let _ = write!(out, "{value}");
        out
    }

    pub fn as_str(&self) -> &str {
        std::str::from_utf8(&self.bytes[..self.len as usize])
            .expect("bounded text copies valid UTF-8")
    }
}

impl<const N: usize> fmt::Write for BoundedText<N> {
    fn write_str(&mut self, value: &str) -> fmt::Result {
        let prefix = usize::from(self.len);
        if value.len() <= N - prefix {
            self.bytes[prefix..prefix + value.len()].copy_from_slice(value.as_bytes());
            self.len += value.len() as u16;
            return Ok(());
        }
        const MARKER: &str = "…";
        let limit = N.saturating_sub(MARKER.len());
        let mut end = prefix.min(limit);
        while !self.as_str().is_char_boundary(end) {
            end -= 1;
        }
        let mut take = if end == prefix {
            (limit - end).min(value.len())
        } else {
            0
        };
        while !value.is_char_boundary(take) {
            take -= 1;
        }
        self.bytes[end..end + take].copy_from_slice(&value.as_bytes()[..take]);
        end += take;
        if N >= MARKER.len() {
            self.bytes[end..end + MARKER.len()].copy_from_slice(MARKER.as_bytes());
            end += MARKER.len();
        }
        self.len = end as u16;
        Err(fmt::Error)
    }
}

pub fn bounded_text(value: &str, max_bytes: usize) -> String {
    if value.len() <= max_bytes {
        return value.to_owned();
    }
    const MARKER: &str = "…";
    let usable = max_bytes.saturating_sub(MARKER.len());
    let mut end = usable.min(value.len());
    while !value.is_char_boundary(end) {
        end -= 1;
    }
    let mut out = String::with_capacity(end + MARKER.len());
    out.push_str(&value[..end]);
    if max_bytes >= MARKER.len() {
        out.push_str(MARKER);
    }
    out
}
