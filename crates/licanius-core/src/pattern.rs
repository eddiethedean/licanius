use crate::CoreError;
use licanius_engine::scalar_rules::PatternScratch as SharedScratch;

/// Reusable workspace for the compiled regex rules.
#[derive(Debug, Default)]
#[repr(transparent)]
pub struct PatternScratch(pub(crate) SharedScratch);

impl PatternScratch {
    pub fn required_bytes(states: usize) -> Option<usize> {
        SharedScratch::required_bytes(states)
    }

    pub fn try_new(states: usize) -> Result<Self, CoreError> {
        SharedScratch::try_new(states)
            .map(Self)
            .map_err(CoreError::from_engine)
    }

    pub fn bytes(&self) -> usize {
        self.0.bytes()
    }
}
