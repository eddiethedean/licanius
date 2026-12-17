//! Validation counts, ordered bounded samples, and diagnostic text.
use std::fmt;
use std::mem::size_of;

use crate::exact::{Component, Finding};

use crate::CoreError;
use crate::dictionary_cache::DictionaryCache;
use crate::{FailureCounts, PatternScratch, WorkspacePlan, checked_count_add, prefix_has_room};

pub const SAMPLE_BYTES: usize = size_of::<ErrorSample>();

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
}

impl ErrorCode {
    pub const COUNT: usize = Self::SequenceStep as usize;

    /// Resolve a stored internal diagnostic discriminant.
    pub fn from_tag(tag: u8) -> Option<Self> {
        const CODES: [Option<ErrorCode>; ErrorCode::COUNT + 1] = {
            let mut by_tag = [None; ErrorCode::COUNT + 1];
            let mut i = 0;
            while i < crate::summary::CODES.len() {
                let code = crate::summary::CODES[i];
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

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(C)]
pub struct ErrorSample {
    pub row: u64,
    pub field_index: u32,
    pub code: ErrorCode,
    pub reserved: [u8; 3],
}

impl ErrorSample {
    pub fn rule(&self) -> Option<u8> {
        self.reserved[1].checked_sub(1)
    }

    pub fn component(&self) -> Option<Component> {
        Component::from_tag(self.reserved[0])
    }
}

#[derive(Debug)]
pub(crate) struct Accumulator {
    pub(crate) samples: Vec<ErrorSample>,
    pub(crate) dictionary_cache: DictionaryCache,
    pub(crate) pattern_scratch: PatternScratch,
    pub(crate) sample_limit: usize,
    pub(crate) error_count: u64,
    pub(crate) rows_examined: u64,
    pub(crate) summary: Option<FailureCounts>,
    pub(crate) backends: u8,
}

impl Accumulator {
    pub(crate) fn try_new(max_errors: usize) -> Result<Self, CoreError> {
        let mut samples = Vec::new();
        samples.try_reserve_exact(max_errors).map_err(|_| {
            CoreError::Reservation("could not reserve the requested error sample capacity")
        })?;
        Ok(Self {
            samples,
            dictionary_cache: DictionaryCache::default(),
            pattern_scratch: PatternScratch::default(),
            sample_limit: max_errors,
            error_count: 0,
            rows_examined: 0,
            summary: None,
            backends: 0,
        })
    }

    pub(crate) fn sample_capacity_bytes(&self) -> Result<usize, CoreError> {
        self.samples
            .capacity()
            .checked_mul(size_of::<ErrorSample>())
            .ok_or(CoreError::WorkspaceOverflow)
    }

    pub(crate) fn reset(&mut self, base: u64, cap: usize) {
        self.rows_examined = base;
        self.error_count = 0;
        self.sample_limit = cap;
        self.samples.clear();
        self.backends = 0;
        if let Some(summary) = &mut self.summary {
            summary.clear();
        }
    }

    pub(crate) fn merge(&mut self, local: &Self) -> Result<(), CoreError> {
        self.add_errors(local.error_count)?;
        let retained = local
            .samples
            .len()
            .min(self.sample_limit - self.samples.len());
        self.samples.extend_from_slice(&local.samples[..retained]);
        self.backends |= local.backends;
        if let (Some(total), Some(local)) = (&mut self.summary, &local.summary) {
            total.merge(local)?;
        }
        Ok(())
    }

    #[inline]
    pub(crate) fn add_errors(&mut self, count: u64) -> Result<(), CoreError> {
        self.error_count = checked_count_add(self.error_count, count)
            .ok_or(CoreError::CountOverflow("error count overflow"))?;
        Ok(())
    }

    pub(crate) fn add_group(
        &mut self,
        field: usize,
        code: ErrorCode,
        count: u64,
    ) -> Result<(), CoreError> {
        self.add_errors(count)?;
        if let Some(summary) = &mut self.summary {
            summary.add(Some(field), code, count)?;
        }
        Ok(())
    }

    /// Once a position cannot improve the prefix, later positions in this column cannot either.
    #[inline]
    pub(crate) fn can_sample(&self, row: u64, field_index: usize) -> bool {
        self.sample_limit != 0
            && (prefix_has_room(self.samples.len(), self.sample_limit)
                || self
                    .samples
                    .last()
                    .is_some_and(|last| (row, field_index as u32) < (last.row, last.field_index)))
    }

    pub(crate) fn sample(&mut self, row: u64, field_index: usize, code: ErrorCode) {
        self.sample_finding(row, field_index, code.into());
    }

    pub(crate) fn sample_finding(&mut self, row: u64, field_index: usize, finding: Finding) {
        if !self.can_sample(row, field_index) {
            return;
        }
        let sample = ErrorSample {
            row,
            field_index: field_index as u32,
            code: finding.code,
            reserved: [
                finding.component.map_or(0, |component| component as u8),
                0,
                0,
            ],
        };
        if !prefix_has_room(self.samples.len(), self.sample_limit) {
            self.samples.pop();
        }
        let at = self.samples.partition_point(|current| {
            (current.row, current.field_index) <= (sample.row, sample.field_index)
        });
        self.samples.insert(at, sample);
    }

    #[cfg(test)]
    pub(crate) fn record(
        &mut self,
        row: u64,
        field_index: usize,
        code: ErrorCode,
    ) -> Result<(), CoreError> {
        self.add_errors(1)?;
        self.sample(row, field_index, code);
        Ok(())
    }

    #[cfg(test)]
    pub(crate) fn finish(self, plan: WorkspacePlan) -> Result<ValidationReport, CoreError> {
        Ok(ValidationReport {
            rows_examined: self.rows_examined,
            error_count: self.error_count,
            samples: self.samples,
            summary: self.summary,
            backends: self.backends,
            effective_workers: usize::from(self.rows_examined != 0),
            plan,
        })
    }
}

#[derive(Debug)]
pub struct ValidationReport {
    pub rows_examined: u64,
    pub error_count: u64,
    pub samples: Vec<ErrorSample>,
    pub summary: Option<FailureCounts>,
    pub(crate) backends: u8,
    pub effective_workers: usize,
    pub plan: WorkspacePlan,
}

impl ValidationReport {
    pub fn simd_backends(&self) -> &'static [&'static str] {
        const BACKENDS: [&[&str]; 8] = [
            &[],
            &["portable"],
            &["neon"],
            &["portable", "neon"],
            &["avx2"],
            &["portable", "avx2"],
            &["neon", "avx2"],
            &["portable", "neon", "avx2"],
        ];
        BACKENDS[self.backends as usize]
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BoundedText<const N: usize> {
    bytes: [u8; N],
    len: u16,
}

impl<const N: usize> BoundedText<N> {
    /// Copies UTF-8 into an inline buffer. The capacity must fit in a `u16`.
    ///
    /// ```compile_fail
    /// use licanius_core::BoundedText;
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

    pub(crate) fn from_display(value: impl fmt::Display) -> Self {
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
