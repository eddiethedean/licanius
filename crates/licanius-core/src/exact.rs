//! Exact fixed-width values and their borrowed Arrow storage.
mod layout;
mod rules;

pub use layout::{ExactKind, ExactLayout, FORMAT_METADATA, IntervalKind, TimeUnit};
pub use licanius_engine::exact_layout::{Component, Finding};
#[doc(hidden)]
pub use rules::DecimalRowCheck;
pub(crate) use rules::{ExactArrowView, TickScan};
pub use rules::{ExactRules, IntervalDeclaration, OrderedDeclaration};

pub use licanius_engine::exact_rules::ARITHMETIC_BYTES;
pub const SCHEMA_DEPTH: usize = 2 * crate::nested::MAX_SCHEMA_DEPTH;
pub const SCHEMA_PREFLIGHT_BYTES: usize = std::mem::size_of::<[usize; SCHEMA_DEPTH]>();

pub fn arithmetic_bytes(schema: &crate::CompiledSchema) -> usize {
    if schema.has_exact_rules() {
        ARITHMETIC_BYTES
    } else {
        0
    }
}
