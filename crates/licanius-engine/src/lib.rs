//! Shared validation primitives independent of input formats and host languages.
#![deny(unsafe_code)]

mod diagnostics;
mod formats;

#[doc(hidden)]
pub use diagnostics::ORDERED_CODES;
pub use diagnostics::{BoundedText, ErrorCode, bounded_text, checked_count_add, prefix_has_room};
pub use formats::StringFormat;

pub mod numeric;
mod prepared_range;
pub use pattern::PatternScratch;
pub use prepared_range::PreparedRule;
pub mod workspace;

mod scalar_type;
pub use scalar_type::ScalarType;
pub mod json_number;
pub mod json_reader;
pub mod scalar_conversion;

pub mod exact_layout;
pub mod predicate;

mod error;
mod pattern;
pub mod scalar_rules;
mod summary;
pub use error::EngineError;
pub use summary::FailureCounts;

pub mod nested;

pub mod exact_rules;
pub use ethnum::I256 as DecimalCoefficient;

pub mod text_conversion;

pub mod schema;

pub mod csv;
pub mod dataset;
pub mod stream;
