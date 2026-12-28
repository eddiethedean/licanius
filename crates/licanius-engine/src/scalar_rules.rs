//! Immutable prepared rules for variable-width values and scalar membership.
use std::cmp::Ordering;
use std::mem::{discriminant, size_of};

use crate::StringFormat;
pub use crate::pattern::PatternScratch;
use crate::pattern::{PATTERN_INPUT_BYTES, Pattern};
use crate::{EngineError, ErrorCode, ScalarType, numeric::ScalarValue};

pub const RULE_SCHEMA_BYTES: usize = 8 * 1024 * 1024;
pub const RULE_LITERAL_BYTES: usize = 4096;
const MEMBER_LIMIT: usize = 4096;
const MEMBER_BYTES: usize = 256 * 1024;

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct LengthLimits {
    pub min: Option<u64>,
    pub max: Option<u64>,
}

impl LengthLimits {
    fn valid(self) -> bool {
        self.min.unwrap_or(0) <= self.max.unwrap_or(i64::MAX as u64)
            && self.max.is_none_or(|v| v <= i64::MAX as u64)
    }

    fn check(self, size: u64, byte_units: bool) -> Option<ErrorCode> {
        if self.min.is_some_and(|min| size < min) {
            Some(if byte_units {
                ErrorCode::MinByteLength
            } else {
                ErrorCode::MinLength
            })
        } else if self.max.is_some_and(|max| size > max) {
            Some(if byte_units {
                ErrorCode::MaxByteLength
            } else {
                ErrorCode::MaxLength
            })
        } else {
            None
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum Member {
    Scalar(ScalarValue),
    Text(String),
    Binary(Vec<u8>),
}

#[derive(Debug, Default, PartialEq)]
pub struct ScalarRuleDeclaration {
    pub length: LengthLimits,
    pub byte_length: LengthLimits,
    pub not_blank: bool,
    pub prefix: Option<String>,
    pub suffix: Option<String>,
    pub substring: Option<String>,
    pub membership: Option<Vec<Member>>,
    pub pattern: Option<(String, bool)>,
    pub format: Option<StringFormat>,
}

#[derive(Debug, Clone, PartialEq)]
struct Needle {
    chars: Vec<char>,
    fallback: Vec<usize>,
}

impl Needle {
    fn compile(value: &str, substring: bool) -> Result<Self, String> {
        let len = value.chars().count();
        let mut chars = Vec::new();
        let mut fallback = Vec::new();
        let allocation = |_| "could not reserve compiled literal".to_owned();
        chars.try_reserve_exact(len).map_err(allocation)?;
        chars.extend(value.chars());
        if substring {
            fallback.try_reserve_exact(len).map_err(allocation)?;
            fallback.resize(len, 0);
            for index in 1..len {
                let mut matched = fallback[index - 1];
                while matched != 0 && chars[index] != chars[matched] {
                    matched = fallback[matched - 1];
                }
                fallback[index] = matched + usize::from(chars[index] == chars[matched]);
            }
        }
        Ok(Self { chars, fallback })
    }

    fn bytes(&self) -> usize {
        self.chars.capacity() * size_of::<char>() + self.fallback.capacity() * size_of::<usize>()
    }

    fn contained_in(&self, value: impl Iterator<Item = char>) -> bool {
        if self.chars.is_empty() {
            return true;
        }
        let mut matched = 0;
        for ch in value {
            while matched != 0 && ch != self.chars[matched] {
                matched = self.fallback[matched - 1];
            }
            matched += usize::from(ch == self.chars[matched]);
            if matched == self.chars.len() {
                return true;
            }
        }
        false
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct ScalarRules {
    primitive: ScalarType,
    length: LengthLimits,
    byte_length: LengthLimits,
    not_blank: bool,
    prefix: Option<Needle>,
    suffix: Option<Needle>,
    substring: Option<Needle>,
    membership: Option<Vec<Member>>,
    pattern: Option<Pattern>,
    format: Option<StringFormat>,
}

impl ScalarRuleDeclaration {
    pub fn table_bytes(slots: usize) -> Option<usize> {
        slots.checked_mul(size_of::<Option<Self>>())
    }

    pub fn input_heap_bytes(&self) -> Option<usize> {
        let members = self.membership.as_ref().map_or(0, Vec::capacity);
        let mut bytes = members.checked_mul(size_of::<Member>())?;
        for literal in [
            self.prefix.as_ref(),
            self.suffix.as_ref(),
            self.substring.as_ref(),
            self.pattern.as_ref().map(|(text, _)| text),
        ]
        .into_iter()
        .flatten()
        {
            bytes = bytes.checked_add(literal.capacity())?;
        }
        for member in self.membership.iter().flatten() {
            bytes = bytes.checked_add(member.capacity())?;
        }
        Some(bytes)
    }
}

impl ScalarRules {
    /// Whether checking for nonempty text suffices once UTF-8 is validated.
    pub fn is_only_minimum_one_char(&self) -> bool {
        self.primitive.is_text()
            && self.length.min == Some(1)
            && self.length.max.is_none()
            && self.byte_length == LengthLimits::default()
            && !self.not_blank
            && self.prefix.is_none()
            && self.suffix.is_none()
            && self.substring.is_none()
            && self.membership.is_none()
            && self.pattern.is_none()
            && self.format.is_none()
    }

    pub fn compile(mut decl: ScalarRuleDeclaration, ty: ScalarType) -> Result<Self, String> {
        let lengths = decl.length != LengthLimits::default();
        let bytes = decl.byte_length != LengthLimits::default();
        let text_rules = bytes
            || decl.not_blank
            || decl.prefix.is_some()
            || decl.suffix.is_some()
            || decl.substring.is_some()
            || decl.pattern.is_some()
            || decl.format.is_some();
        if (lengths && !ty.supports_length_rules()) || (text_rules && !ty.is_text()) {
            return Err("scalar constraint is incompatible with the declared type".into());
        }
        if !decl.length.valid() || !decl.byte_length.valid() {
            return Err("invalid or contradictory length bounds".into());
        }
        if let ScalarType::FixedSizeBinary(width) = ty
            && (width < 0
                || decl.length.min.is_some_and(|min| min > width as u64)
                || decl.length.max.is_some_and(|max| max < width as u64))
        {
            return Err("length constraints conflict with fixed binary width".into());
        }
        if ty.is_text() {
            let min_chars = decl.length.min.unwrap_or(0).max(u64::from(decl.not_blank));
            let max_chars = decl.length.max.unwrap_or(u64::MAX);
            let min_bytes = decl.byte_length.min.unwrap_or(0);
            let max_bytes = decl.byte_length.max.unwrap_or(u64::MAX);
            if min_chars > max_chars
                || min_chars > max_bytes
                || min_bytes > max_chars.saturating_mul(4)
            {
                return Err("contradictory text length constraints".into());
            }
        }
        for value in [
            decl.prefix.as_ref(),
            decl.suffix.as_ref(),
            decl.substring.as_ref(),
            decl.pattern.as_ref().map(|(text, _)| text),
        ]
        .into_iter()
        .flatten()
        {
            if value.len() > RULE_LITERAL_BYTES {
                return Err("rule literal exceeds 4096 UTF-8 bytes".into());
            }
        }
        if let Some(members) = &mut decl.membership {
            if members.is_empty() || members.len() > MEMBER_LIMIT {
                return Err("OneOf requires 1 through 4096 allowed values".into());
            }
            let mut payload = 0;
            for member in members.iter() {
                if !member.valid_for(ty) || member.payload() > RULE_LITERAL_BYTES {
                    return Err(
                        "OneOf member is oversized or outside the declared scalar type".into(),
                    );
                }
                payload += member.payload();
                if payload > MEMBER_BYTES {
                    return Err("OneOf exceeds its payload limit".into());
                }
            }
            members.sort_unstable_by(Member::compare);
            if members
                .windows(2)
                .any(|pair| pair[0].compare(&pair[1]).is_eq())
            {
                return Err("OneOf contains duplicate canonical values".into());
            }
        }
        Ok(Self {
            primitive: ty,
            length: decl.length,
            byte_length: decl.byte_length,
            not_blank: decl.not_blank,
            prefix: decl
                .prefix
                .as_deref()
                .map(|s| Needle::compile(s, false))
                .transpose()?,
            suffix: decl
                .suffix
                .as_deref()
                .map(|s| Needle::compile(s, false))
                .transpose()?,
            substring: decl
                .substring
                .as_deref()
                .map(|s| Needle::compile(s, true))
                .transpose()?,
            membership: decl.membership,
            pattern: decl
                .pattern
                .map(|(s, full)| Pattern::compile(s, full))
                .transpose()?,
            format: decl.format,
        })
    }

    pub fn retained_bytes(&self) -> usize {
        let literal_bytes: usize = [&self.prefix, &self.suffix, &self.substring]
            .into_iter()
            .flatten()
            .map(Needle::bytes)
            .sum();
        let membership_bytes = self.membership.as_ref().map_or(0, |members| {
            members.capacity() * size_of::<Member>()
                + members.iter().map(Member::capacity).sum::<usize>()
        });
        literal_bytes + membership_bytes + self.pattern.as_ref().map_or(0, Pattern::retained_bytes)
    }

    pub fn pattern_states(&self) -> usize {
        self.pattern.as_ref().map_or(0, Pattern::states)
    }

    /// Use remaining schema capacity to accelerate pattern matching when possible.
    pub fn accelerate_pattern(&mut self, retained: &mut usize) {
        if let Some(pattern) = &mut self.pattern {
            let previous = pattern.retained_bytes();
            let Some(other) = retained.checked_sub(previous) else {
                return;
            };
            let Some(spare) = RULE_SCHEMA_BYTES.checked_sub(*retained) else {
                return;
            };
            pattern.accelerate(spare);
            *retained = other + pattern.retained_bytes();
        }
    }

    pub fn staging_bytes(&self) -> usize {
        if self.pattern.is_some() {
            PATTERN_INPUT_BYTES
        } else {
            self.format.map_or(0, StringFormat::max_bytes)
        }
    }

    /// Checks membership in a fixed-width scalar set, if one is declared.
    ///
    /// A different scalar kind returns `TypeMismatch`, and a nonfinite value
    /// supplied to a floating-point set returns `NonFinite`. Use
    /// the complete compiled field check for the full field contract,
    /// including width, precision, and any numeric bounds.
    pub fn check_scalar(&self, value: ScalarValue) -> Option<ErrorCode> {
        self.check_scalar_membership(value)
    }

    /// Checks membership and rejects incompatible or nonfinite operands.
    pub fn check_scalar_membership(&self, value: ScalarValue) -> Option<ErrorCode> {
        let first = self.membership.as_ref()?.first();
        if !matches!(first, Some(Member::Scalar(member)) if discriminant(member) == discriminant(&value))
        {
            return Some(ErrorCode::TypeMismatch);
        }
        if matches!(value, ScalarValue::Float(number) if !number.is_finite()) {
            return Some(ErrorCode::NonFinite);
        }
        self.check_members(|member| member.compare(&Member::Scalar(value)))
    }

    /// Checks binary length and membership. A wrong kind or fixed width returns `TypeMismatch`.
    pub fn check_binary(&self, value: &[u8]) -> Option<ErrorCode> {
        match self.primitive {
            ScalarType::Binary | ScalarType::LargeBinary | ScalarType::BinaryView => {}
            ScalarType::FixedSizeBinary(width) if value.len() == width as usize => {}
            _ => return Some(ErrorCode::TypeMismatch),
        }
        self.length.check(value.len() as u64, false).or_else(|| {
            self.check_members(|member| {
                let Member::Binary(member) = member else {
                    unreachable!("compiled binary set")
                };
                member.as_slice().cmp(value)
            })
        })
    }

    /// Checks early text rules using the caller's code points and measured lengths.
    /// Other field kinds return `TypeMismatch`.
    pub fn check_text_prefix(
        &self,
        value: impl Iterator<Item = char> + Clone,
        count: usize,
        bytes: u64,
    ) -> Option<ErrorCode> {
        if !self.primitive.is_text() {
            return Some(ErrorCode::TypeMismatch);
        }
        if let Some(code) = self
            .length
            .check(count as u64, false)
            .or_else(|| self.byte_length.check(bytes, true))
        {
            return Some(code);
        }
        if self.not_blank && value.clone().all(is_whitespace) {
            return Some(ErrorCode::Blank);
        }
        if let Some(prefix) = &self.prefix
            && !value
                .clone()
                .take(prefix.chars.len())
                .eq(prefix.chars.iter().copied())
        {
            return Some(ErrorCode::PrefixMismatch);
        }
        if let Some(suffix) = &self.suffix
            && (count < suffix.chars.len()
                || !value
                    .clone()
                    .skip(count - suffix.chars.len())
                    .eq(suffix.chars.iter().copied()))
        {
            return Some(ErrorCode::SuffixMismatch);
        }
        if self
            .substring
            .as_ref()
            .is_some_and(|needle| !needle.contained_in(value.clone()))
        {
            return Some(ErrorCode::SubstringMissing);
        }
        self.check_members(|member| {
            let Member::Text(member) = member else {
                unreachable!("compiled text set")
            };
            member.chars().cmp(value.clone())
        })
    }

    /// Returns a tail failure that can be decided before staging or regex execution.
    /// Other field kinds return `TypeMismatch`.
    pub fn check_text_size(&self, bytes: u64) -> Option<ErrorCode> {
        if !self.primitive.is_text() {
            return Some(ErrorCode::TypeMismatch);
        }
        if self.pattern.is_some() && bytes > PATTERN_INPUT_BYTES as u64 {
            return Some(ErrorCode::PatternInputTooLong);
        }
        if self.pattern.is_none() {
            return self
                .format
                .filter(|f| bytes > f.max_bytes() as u64)
                .map(format_code);
        }
        None
    }

    /// Runs the pattern and format rules after the earlier text predicates pass.
    /// Other field kinds return `Ok(Some(ErrorCode::TypeMismatch))`.
    ///
    /// Reserve scratch with `PatternScratch::try_new(self.pattern_states())` or
    /// use the maximum state count for the schema. Returns an invalid-option
    /// error if a pattern needs more scratch than the caller supplied.
    pub fn check_text_tail(
        &self,
        value: &str,
        scratch: &mut PatternScratch,
    ) -> Result<Option<ErrorCode>, EngineError> {
        if let Some(code) = self.check_text_size(value.len() as u64) {
            return Ok(Some(code));
        }
        if let Some(pattern) = &self.pattern
            && !pattern.matches(value, scratch)?
        {
            return Ok(Some(ErrorCode::PatternMismatch));
        }
        Ok(self
            .format
            .filter(|format| !format.matches(value))
            .map(format_code))
    }

    pub fn check_text(
        &self,
        value: &str,
        scratch: &mut PatternScratch,
    ) -> Result<Option<ErrorCode>, EngineError> {
        let count = if self.length == LengthLimits::default() && self.suffix.is_none() {
            0
        } else {
            value.chars().count()
        };
        if let Some(code) = self.check_text_prefix(value.chars(), count, value.len() as u64) {
            return Ok(Some(code));
        }
        self.check_text_tail(value, scratch)
    }

    fn check_members(&self, compare: impl FnMut(&Member) -> Ordering) -> Option<ErrorCode> {
        self.membership.as_ref().and_then(|members| {
            members
                .binary_search_by(compare)
                .is_err()
                .then_some(ErrorCode::NotInSet)
        })
    }
}

impl Member {
    pub fn payload(&self) -> usize {
        match self {
            Self::Scalar(_) => 0,
            Self::Text(value) => value.len(),
            Self::Binary(value) => value.len(),
        }
    }

    fn capacity(&self) -> usize {
        match self {
            Self::Scalar(_) => 0,
            Self::Text(value) => value.capacity(),
            Self::Binary(value) => value.capacity(),
        }
    }

    fn compare(&self, other: &Self) -> Ordering {
        use ScalarValue::*;
        match (self, other) {
            (Self::Scalar(Unsigned(a)), Self::Scalar(Unsigned(b))) => a.cmp(b),
            (Self::Scalar(Signed(a)), Self::Scalar(Signed(b))) => a.cmp(b),
            (Self::Scalar(Float(a)), Self::Scalar(Float(b))) => {
                a.partial_cmp(b).expect("validated finite values")
            }
            (Self::Scalar(Boolean(a)), Self::Scalar(Boolean(b))) => a.cmp(b),
            (Self::Text(a), Self::Text(b)) => a.cmp(b),
            (Self::Binary(a), Self::Binary(b)) => a.cmp(b),
            _ => unreachable!("membership type was compiled"),
        }
    }

    fn valid_for(&self, ty: ScalarType) -> bool {
        use ScalarType::*;
        use ScalarValue::*;
        match (ty, self) {
            (FixedSizeBinary(w), Self::Binary(bytes)) => bytes.len() == w as usize,
            (Float16, Self::Scalar(Float(v))) => {
                v.is_finite() && half::f16::from_f64(*v).to_f64() == *v
            }
            (Utf8 | LargeUtf8 | Utf8View, Self::Text(_))
            | (Binary | LargeBinary | BinaryView, Self::Binary(_)) => true,
            (UInt8, Self::Scalar(Unsigned(value))) => u8::try_from(*value).is_ok(),
            (UInt16, Self::Scalar(Unsigned(value))) => u16::try_from(*value).is_ok(),
            (UInt32, Self::Scalar(Unsigned(value))) => u32::try_from(*value).is_ok(),
            (Int8, Self::Scalar(Signed(value))) => i8::try_from(*value).is_ok(),
            (Int16, Self::Scalar(Signed(value))) => i16::try_from(*value).is_ok(),
            (Int32, Self::Scalar(Signed(value))) => i32::try_from(*value).is_ok(),
            (UInt64, Self::Scalar(Unsigned(_)))
            | (Int64, Self::Scalar(Signed(_)))
            | (Bool, Self::Scalar(Boolean(_))) => true,
            (Float32, Self::Scalar(Float(value))) => {
                value.is_finite() && (*value as f32) as f64 == *value
            }
            (Float64, Self::Scalar(Float(value))) => value.is_finite(),
            _ => false,
        }
    }
}

fn format_code(format: StringFormat) -> ErrorCode {
    match format {
        StringFormat::Email => ErrorCode::InvalidEmail,
        StringFormat::Url => ErrorCode::InvalidUrl,
        StringFormat::Uuid => ErrorCode::InvalidUuid,
    }
}

fn is_whitespace(ch: char) -> bool {
    matches!(ch, '\u{0009}'..='\u{000d}' | '\u{0020}' | '\u{0085}' | '\u{00a0}'
        | '\u{1680}' | '\u{2000}'..='\u{200a}' | '\u{2028}'..='\u{2029}'
        | '\u{202f}' | '\u{205f}' | '\u{3000}')
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn public_variable_width_checks_reject_other_field_kinds() {
        for membership in [None, Some(vec![Member::Text("a".into())])] {
            let text = ScalarRules::compile(
                ScalarRuleDeclaration {
                    prefix: Some("a".into()),
                    membership,
                    ..Default::default()
                },
                ScalarType::Utf8,
            )
            .unwrap();
            assert_eq!(text.check_binary(b"a"), Some(ErrorCode::TypeMismatch));
        }

        let binary = ScalarRules::compile(
            ScalarRuleDeclaration {
                membership: Some(vec![Member::Binary(b"a".to_vec())]),
                ..Default::default()
            },
            ScalarType::LargeBinary,
        )
        .unwrap();
        let mut scratch = PatternScratch::default();
        assert_eq!(binary.check_binary(b"a"), None);
        assert_eq!(
            binary.check_text_prefix("a".chars(), 1, 1),
            Some(ErrorCode::TypeMismatch)
        );
        assert_eq!(binary.check_text_size(1), Some(ErrorCode::TypeMismatch));
        assert_eq!(
            binary.check_text_tail("a", &mut scratch),
            Ok(Some(ErrorCode::TypeMismatch))
        );
    }

    #[test]
    fn public_text_checks_require_sufficient_regex_scratch() {
        let rules = ScalarRules::compile(
            ScalarRuleDeclaration {
                pattern: Some(("abc".into(), true)),
                ..Default::default()
            },
            ScalarType::Utf8,
        )
        .unwrap();
        for states in [0, rules.pattern_states() - 1] {
            let mut scratch = PatternScratch::try_new(states).unwrap();
            assert!(matches!(
                rules.check_text_tail("abc", &mut scratch),
                Err(EngineError::InvalidOption(_))
            ));
        }
        let mut scratch = PatternScratch::try_new(rules.pattern_states()).unwrap();
        assert_eq!(rules.check_text_tail("abc", &mut scratch), Ok(None));
        assert_eq!(
            rules.check_text_tail("ab", &mut scratch),
            Ok(Some(ErrorCode::PatternMismatch))
        );
    }
}
