use crate::{CoreError, ErrorCode};
use licanius_engine::FailureCounts as SharedCounts;

/// Exact grouped failure counts for a validation report.
#[derive(Debug)]
#[repr(transparent)]
pub struct FailureCounts(SharedCounts);

impl FailureCounts {
    pub fn required_bytes(fields: usize, include_non_field: bool) -> Result<usize, CoreError> {
        SharedCounts::required_bytes(fields, include_non_field).map_err(CoreError::from_engine)
    }

    pub fn try_new(fields: usize, include_non_field: bool) -> Result<Self, CoreError> {
        SharedCounts::try_new(fields, include_non_field)
            .map(Self)
            .map_err(CoreError::from_engine)
    }

    pub fn bytes(&self) -> usize {
        self.0.bytes()
    }

    #[inline]
    pub fn add(
        &mut self,
        field: Option<usize>,
        code: ErrorCode,
        count: u64,
    ) -> Result<(), CoreError> {
        self.0
            .add(field, code, count)
            .map_err(CoreError::from_engine)
    }

    pub(crate) fn merge(&mut self, other: &Self) -> Result<(), CoreError> {
        self.0.merge(&other.0).map_err(CoreError::from_engine)
    }

    pub(crate) fn clear(&mut self) {
        self.0.clear();
    }

    pub fn entries(&self) -> impl Iterator<Item = (Option<usize>, ErrorCode, u64)> + '_ {
        self.0.entries()
    }
}
