use crate::EngineError;
use crate::ErrorCode;
use std::mem::size_of;

use crate::diagnostics::ORDERED_CODES as CODES;

// Keep existing wire discriminants stable without allocating dataset slots.
const ORDINARY_CODES: usize = ErrorCode::PredicateNull as usize + 3;

fn slot(code: ErrorCode) -> usize {
    match code {
        ErrorCode::DuplicateKey => ORDINARY_CODES - 3,
        ErrorCode::InvalidJson => ORDINARY_CODES - 2,
        ErrorCode::InvalidTensorShape => ORDINARY_CODES - 1,
        _ if code as usize <= ErrorCode::PredicateNull as usize => code as usize - 1,
        _ => ORDINARY_CODES,
    }
}
type Group = [u64; ORDINARY_CODES];

#[derive(Debug)]
pub struct FailureCounts {
    groups: Vec<Group>,
    field_count: usize,
}

impl FailureCounts {
    pub fn required_bytes(fields: usize, include_non_field: bool) -> Result<usize, EngineError> {
        fields
            .checked_add(usize::from(include_non_field))
            .and_then(|n| n.checked_mul(size_of::<Group>()))
            .ok_or(EngineError::WorkspaceOverflow)
    }

    pub fn try_new(fields: usize, include_non_field: bool) -> Result<Self, EngineError> {
        let slots = Self::required_bytes(fields, include_non_field)? / size_of::<Group>();
        let mut groups = Vec::new();
        groups
            .try_reserve_exact(slots)
            .map_err(|_| EngineError::Reservation("could not reserve failure summary counters"))?;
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
    ) -> Result<(), EngineError> {
        let index = match field {
            Some(index) if index < self.field_count => index,
            Some(_) => {
                return Err(EngineError::InvalidOption(
                    "summary field index out of range",
                ));
            }
            None if self.field_count < self.groups.len() => self.field_count,
            None => {
                return Err(EngineError::InvalidOption(
                    "non-field summary group is disabled",
                ));
            }
        };
        let slot = self.groups[index]
            .get_mut(slot(code))
            .ok_or(EngineError::InvalidOption("invalid ordinary summary code"))?;
        *slot = slot
            .checked_add(count)
            .ok_or(EngineError::CountOverflow("failure summary count overflow"))?;
        Ok(())
    }

    /// Merge counts from the same group layout. Errors leave this summary unchanged.
    pub fn merge(&mut self, other: &Self) -> Result<(), EngineError> {
        if self.field_count != other.field_count || self.groups.len() != other.groups.len() {
            return Err(EngineError::InvalidOption(
                "incompatible failure summary layouts",
            ));
        }
        for (target, source) in self.groups.iter().zip(&other.groups) {
            if target
                .iter()
                .zip(source)
                .any(|(&a, &b)| a.checked_add(b).is_none())
            {
                return Err(EngineError::CountOverflow("failure summary count overflow"));
            }
        }
        for (target, source) in self.groups.iter_mut().zip(&other.groups) {
            for (target, source) in target.iter_mut().zip(source) {
                *target += source;
            }
        }
        Ok(())
    }

    pub fn clear(&mut self) {
        self.groups.fill([0; ORDINARY_CODES]);
    }

    pub fn entries(&self) -> impl Iterator<Item = (Option<usize>, ErrorCode, u64)> + '_ {
        self.groups
            .iter()
            .enumerate()
            .flat_map(move |(field, group)| {
                CODES.into_iter().filter_map(move |code| {
                    let count = *group.get(slot(code))?;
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
    fn merge_rejects_different_field_and_non_field_layouts() {
        let mut target = FailureCounts::try_new(1, true).unwrap();
        let mut source = FailureCounts::try_new(2, false).unwrap();
        source.add(Some(1), ErrorCode::LowerBound, 3).unwrap();
        assert!(target.merge(&source).is_err());
        assert!(target.entries().next().is_none());
        let mut shorter = FailureCounts::try_new(1, false).unwrap();
        assert!(shorter.merge(&source).is_err());
        assert!(shorter.entries().next().is_none());
        assert!(target.merge(&shorter).is_err());
    }

    #[test]
    fn merge_is_atomic_when_a_later_group_overflows() {
        let code = ErrorCode::LowerBound;
        let mut target = FailureCounts::try_new(2, false).unwrap();
        let mut source = FailureCounts::try_new(2, false).unwrap();
        target.add(Some(1), code, u64::MAX).unwrap();
        source.add(Some(0), code, 1).unwrap();
        source.add(Some(1), code, 1).unwrap();
        assert!(target.merge(&source).is_err());
        assert_eq!(
            target.entries().collect::<Vec<_>>(),
            [(Some(1), code, u64::MAX)]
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
