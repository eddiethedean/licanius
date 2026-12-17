use crate::CoreError;
use crate::ErrorCode;
use std::mem::size_of;

// Presentation order is independent of the discriminants used for indexing.
pub(crate) const CODES: [ErrorCode; ErrorCode::COUNT] = [
    ErrorCode::Blank,
    ErrorCode::DatasetNull,
    ErrorCode::ExtraField,
    ErrorCode::ForbiddenValue,
    ErrorCode::GroupCountBounds,
    ErrorCode::GroupKeyOrder,
    ErrorCode::GroupSumBounds,
    ErrorCode::InvalidEmail,
    ErrorCode::InvalidKey,
    ErrorCode::InvalidRow,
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

const ORDINARY_CODES: usize = ErrorCode::PredicateNull as usize;
type Group = [u64; ORDINARY_CODES];

#[derive(Debug)]
pub struct FailureCounts {
    groups: Vec<Group>,
    field_count: usize,
}

impl FailureCounts {
    pub fn required_bytes(fields: usize, include_non_field: bool) -> Result<usize, CoreError> {
        fields
            .checked_add(usize::from(include_non_field))
            .and_then(|n| n.checked_mul(size_of::<Group>()))
            .ok_or(CoreError::WorkspaceOverflow)
    }

    pub fn try_new(fields: usize, include_non_field: bool) -> Result<Self, CoreError> {
        let slots = Self::required_bytes(fields, include_non_field)? / size_of::<Group>();
        let mut groups = Vec::new();
        groups
            .try_reserve_exact(slots)
            .map_err(|_| CoreError::Reservation("could not reserve failure summary counters"))?;
        groups.resize(slots, [0; ORDINARY_CODES]);
        Ok(Self {
            groups,
            field_count: fields,
        })
    }

    pub fn bytes(&self) -> usize {
        self.groups.capacity() * size_of::<Group>()
    }

    #[inline]
    pub fn add(
        &mut self,
        field: Option<usize>,
        code: ErrorCode,
        count: u64,
    ) -> Result<(), CoreError> {
        let index = match field {
            Some(index) if index < self.field_count => index,
            Some(_) => return Err(CoreError::InvalidOption("summary field index out of range")),
            None if self.field_count < self.groups.len() => self.field_count,
            None => {
                return Err(CoreError::InvalidOption(
                    "non-field summary group is disabled",
                ));
            }
        };
        let slot = self.groups[index]
            .get_mut(code as usize - 1)
            .ok_or(CoreError::InvalidOption("invalid ordinary summary code"))?;
        *slot = slot
            .checked_add(count)
            .ok_or(CoreError::CountOverflow("failure summary count overflow"))?;
        Ok(())
    }

    pub(crate) fn merge(&mut self, other: &Self) -> Result<(), CoreError> {
        for (target, source) in self.groups.iter_mut().zip(&other.groups) {
            for (target, source) in target.iter_mut().zip(source) {
                *target = target
                    .checked_add(*source)
                    .ok_or(CoreError::CountOverflow("failure summary count overflow"))?;
            }
        }
        Ok(())
    }

    pub(crate) fn clear(&mut self) {
        self.groups.fill([0; ORDINARY_CODES]);
    }

    pub fn entries(&self) -> impl Iterator<Item = (Option<usize>, ErrorCode, u64)> + '_ {
        self.groups
            .iter()
            .enumerate()
            .flat_map(move |(field, group)| {
                CODES.into_iter().filter_map(move |code| {
                    let count = *group.get(code as usize - 1)?;
                    (count != 0).then_some((
                        (field < self.field_count).then_some(field),
                        code,
                        count,
                    ))
                })
            })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn out_of_range_fields_never_count_as_non_field_failures() {
        let code = ErrorCode::LowerBound;
        let mut fields_only = FailureCounts::try_new(1, false).unwrap();
        assert!(fields_only.add(None, code, 1).is_err());
        assert!(fields_only.add(Some(1), code, 1).is_err());
        assert_eq!(fields_only.entries().next(), None);

        let mut with_non_field = FailureCounts::try_new(1, true).unwrap();
        assert!(with_non_field.add(Some(1), code, 1).is_err());
        assert!(with_non_field.add(Some(usize::MAX), code, 1).is_err());
        with_non_field.add(Some(0), code, 2).unwrap();
        with_non_field.add(None, code, 3).unwrap();
        assert_eq!(
            with_non_field.entries().collect::<Vec<_>>(),
            [(Some(0), code, 2), (None, code, 3)]
        );
    }

    #[test]
    fn summary_increase_and_merge_fail_on_overflow() {
        let mut total = FailureCounts::try_new(1, true).unwrap();
        total.add(Some(0), ErrorCode::LowerBound, u64::MAX).unwrap();
        assert!(total.add(Some(0), ErrorCode::LowerBound, 1).is_err());
        let mut next = FailureCounts::try_new(1, true).unwrap();
        next.add(Some(0), ErrorCode::LowerBound, 1).unwrap();
        assert!(total.merge(&next).is_err());
        assert_eq!(
            total.entries().collect::<Vec<_>>(),
            [(Some(0), ErrorCode::LowerBound, u64::MAX)],
        );
    }
}
