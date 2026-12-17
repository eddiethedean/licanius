//! Conversion entry points for the Arrow-facing types.
use arrow_buffer::i256;
use licanius_engine::text_conversion as shared;

use crate::exact::ExactRules;
use crate::{CompiledField, ErrorCode, scalar_conversion::parse_text_value};

pub use shared::{
    HostConverted, HostDecimal, HostValue, calendar_date, calendar_days, supports_rich,
};
pub type RichValue<D = i256> = shared::RichValue<D>;
pub type Converted<D = i256> = shared::Converted<D>;

pub fn convert_text(
    text: &str,
    field: CompiledField<'_>,
    exact: Option<&ExactRules>,
    host: bool,
) -> Result<Converted, ErrorCode> {
    if let Some(exact) = exact {
        return parse_rich(text, exact, host).map(Converted::Rich);
    }
    let value = parse_text_value(text, field.spec().primitive)?;
    field
        .check_scalar(value)
        .map_or(Ok(Converted::Scalar(value)), Err)
}

pub fn parse_rich(text: &str, rules: &ExactRules, host: bool) -> Result<RichValue, ErrorCode> {
    shared::parse_rich(text, &rules.0, host).map(|value| {
        value.map_decimal(|coefficient| i256::from_le_bytes(coefficient.to_le_bytes()))
    })
}

pub fn parse_host(text: &str, rules: &ExactRules) -> Result<HostValue, ErrorCode> {
    shared::parse_host(text, &rules.0)
}

pub fn parse_predicate(text: &str, rules: &ExactRules, host: bool) -> Result<RichValue, ErrorCode> {
    shared::parse_predicate(text, &rules.0, host).map(|value| {
        value.map_decimal(|coefficient| i256::from_le_bytes(coefficient.to_le_bytes()))
    })
}
