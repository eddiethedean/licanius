use crate::{CoreError, ErrorCode, PatternScratch, PrimitiveType, ScalarValue};
use licanius_engine::scalar_rules::ScalarRules as SharedRules;

pub use licanius_engine::scalar_rules::{
    LengthLimits, Member, RULE_LITERAL_BYTES, RULE_SCHEMA_BYTES, ScalarRuleDeclaration,
};

/// Prepared scalar rules kept with the Arrow-facing schema.
#[derive(Debug, Clone, PartialEq)]
#[repr(transparent)]
pub struct ScalarRules(SharedRules);

impl ScalarRules {
    pub fn is_only_minimum_one_char(&self) -> bool {
        self.0.is_only_minimum_one_char()
    }

    pub(crate) fn compile(
        declaration: ScalarRuleDeclaration,
        primitive: PrimitiveType,
    ) -> Result<Self, String> {
        SharedRules::compile(declaration, primitive.into()).map(Self)
    }

    pub(crate) fn retained_bytes(&self) -> usize {
        self.0.retained_bytes()
    }

    pub fn pattern_states(&self) -> usize {
        self.0.pattern_states()
    }

    pub(crate) fn accelerate_pattern(&mut self, retained: &mut usize) {
        self.0.accelerate_pattern(retained);
    }

    pub fn staging_bytes(&self) -> usize {
        self.0.staging_bytes()
    }

    pub fn check_scalar(&self, value: ScalarValue) -> Option<ErrorCode> {
        self.0.check_scalar(value)
    }

    pub(crate) fn check_scalar_membership(&self, value: ScalarValue) -> Option<ErrorCode> {
        self.0.check_scalar_membership(value)
    }

    pub fn check_binary(&self, value: &[u8]) -> Option<ErrorCode> {
        self.0.check_binary(value)
    }

    pub fn check_text_prefix(
        &self,
        value: impl Iterator<Item = char> + Clone,
        count: usize,
        bytes: u64,
    ) -> Option<ErrorCode> {
        self.0.check_text_prefix(value, count, bytes)
    }

    pub fn check_text_size(&self, bytes: u64) -> Option<ErrorCode> {
        self.0.check_text_size(bytes)
    }

    pub fn check_text_tail(
        &self,
        value: &str,
        scratch: &mut PatternScratch,
    ) -> Result<Option<ErrorCode>, CoreError> {
        self.0
            .check_text_tail(value, &mut scratch.0)
            .map_err(CoreError::from_engine)
    }

    pub(crate) fn check_text(
        &self,
        value: &str,
        scratch: &mut PatternScratch,
    ) -> Result<Option<ErrorCode>, CoreError> {
        self.0
            .check_text(value, &mut scratch.0)
            .map_err(CoreError::from_engine)
    }
}
