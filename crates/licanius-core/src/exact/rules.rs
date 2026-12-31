use arrow_array::{Array, FixedSizeBinaryArray};
use arrow_buffer::i256;
use arrow_schema::{DataType, Field};
use licanius_engine::{DecimalCoefficient, exact_rules::ExactRules as SharedRules};

use super::{ExactKind, ExactLayout, FORMAT_METADATA};
use crate::{CoreError, ErrorCode, exact::Finding};

pub(crate) use licanius_engine::exact_rules::TickScan;
pub use licanius_engine::exact_rules::{DecimalRowCheck, IntervalDeclaration, OrderedDeclaration};

/// Exact rules shared with the host adapters, with Arrow import metadata at this boundary.
#[derive(Debug, Clone, PartialEq, Eq)]
#[repr(transparent)]
pub struct ExactRules(pub(crate) SharedRules);

impl AsRef<SharedRules> for ExactRules {
    fn as_ref(&self) -> &SharedRules {
        &self.0
    }
}

impl From<SharedRules> for ExactRules {
    fn from(rules: SharedRules) -> Self {
        Self(rules)
    }
}

impl ExactRules {
    pub fn new(
        format: String,
        ordered: Option<OrderedDeclaration>,
        interval: Option<IntervalDeclaration>,
    ) -> Result<Self, &'static str> {
        SharedRules::new(format, ordered, interval).map(Self)
    }

    pub fn format(&self) -> &str {
        self.0.format()
    }

    pub fn layout(&self) -> ExactLayout<'_> {
        self.0.layout()
    }

    pub fn import_field(&self, name: &str, nullable: bool) -> Field {
        Field::new(
            name,
            DataType::FixedSizeBinary(self.layout().kind.stride() as i32),
            nullable,
        )
        .with_metadata([(FORMAT_METADATA.to_owned(), self.0.format().to_owned())])
    }

    pub fn matches_import(&self, field: &Field) -> bool {
        field.data_type() == &DataType::FixedSizeBinary(self.layout().kind.stride() as i32)
            && field
                .metadata()
                .get(FORMAT_METADATA)
                .is_some_and(|format| format == self.0.format())
    }

    pub fn retained_bytes(&self) -> usize {
        self.0.retained_bytes()
    }

    pub fn check_ticks(&self, ticks: i64) -> Option<Finding> {
        self.0.check_ticks(ticks)
    }

    pub fn check_interval(&self, value: [i64; 3]) -> Option<Finding> {
        self.0.check_interval(value)
    }

    pub fn decimal_row_check(&self) -> DecimalRowCheck {
        self.0.decimal_row_check()
    }

    pub fn check_decimal(&self, coefficient: i256) -> Option<Finding> {
        self.0
            .check_decimal(DecimalCoefficient::from_le_bytes(coefficient.to_le_bytes()))
    }

    pub(crate) fn simple_tick_scan(&self, null_count: usize, summarize: bool) -> Option<TickScan> {
        self.0.simple_tick_scan(null_count, summarize)
    }

    fn check_native_bytes(&self, bytes: &[u8]) -> Option<Finding> {
        self.0.check_native_bytes(bytes)
    }
}

fn int32(bytes: &[u8]) -> i64 {
    i32::from_ne_bytes(bytes.try_into().expect("checked fixed-width slot")).into()
}

fn int64(bytes: &[u8]) -> i64 {
    i64::from_ne_bytes(bytes.try_into().expect("checked fixed-width slot"))
}

pub(crate) struct ExactArrowView<'a> {
    values: &'a FixedSizeBinaryArray,
    rule: &'a ExactRules,
    nullable: bool,
}

impl<'a> ExactArrowView<'a> {
    pub(crate) fn new(
        values: &'a dyn Array,
        rule: &'a ExactRules,
        nullable: bool,
    ) -> Result<Self, CoreError> {
        let values = values
            .as_any()
            .downcast_ref::<FixedSizeBinaryArray>()
            .filter(|array| array.value_length() as usize == rule.layout().kind.stride())
            .ok_or(CoreError::BatchSchema(
                "invalid borrowed exact fixed-width storage",
            ))?;
        Ok(Self {
            values,
            rule,
            nullable,
        })
    }

    pub(crate) fn predicate_value(&self, row: usize) -> crate::predicate::Operand<&'static [u8]> {
        use crate::predicate::{ExactValue, Operand, representation_failure};
        if self.values.is_null(row) {
            return if self.nullable {
                Operand::Null
            } else {
                Operand::Unavailable
            };
        }
        let bytes = self.values.value(row);
        if self
            .rule
            .check_native_bytes(bytes)
            .is_some_and(|finding| representation_failure(finding.code))
        {
            return Operand::Unavailable;
        }
        let value = match self.rule.layout().kind {
            ExactKind::Decimal { .. } => ExactValue::Decimal(match bytes.len() {
                4 => i256::from_i128(i128::from(int32(bytes))),
                8 => i256::from_i128(i128::from(int64(bytes))),
                16 => i256::from_i128(i128::from_ne_bytes(
                    bytes.try_into().expect("checked width"),
                )),
                _ => i256::from_le_bytes(bytes.try_into().expect("checked width")),
            }),
            ExactKind::Interval(_) => ExactValue::Interval(match bytes.len() {
                4 => [int32(bytes), 0, 0],
                8 => [int32(&bytes[..4]), int32(&bytes[4..]), 0],
                _ => [int32(&bytes[..4]), int32(&bytes[4..8]), int64(&bytes[8..])],
            }),
            _ if bytes.len() == 4 => ExactValue::Ticks(int32(bytes)),
            _ => ExactValue::Ticks(int64(bytes)),
        };
        Operand::Exact(value)
    }

    pub(crate) fn simple_ticks(&self, summarize: bool) -> Option<TickScan> {
        self.rule
            .0
            .simple_tick_scan(self.values.null_count(), summarize)
    }

    pub(crate) fn tick_values(&self) -> &'a [[u8; 8]] {
        self.values.value_data().as_chunks::<8>().0
    }

    #[inline]
    pub(crate) fn check(&self, row: usize) -> Option<Finding> {
        if self.values.is_null(row) {
            return (!self.nullable).then_some(ErrorCode::NullNotAllowed.into());
        }
        self.rule.check_native_bytes(self.values.value(row))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn coefficient_bridge_matches_arrow_arithmetic() {
        let limit = i256::from_i128(10).checked_pow(76).unwrap();
        let step = i256::from_i128((1_i128 << 96) + 37);
        let rules = ExactRules::new(
            "d:76,0,256".to_owned(),
            Some((None, None, None, None, Some(step.to_string()), Vec::new())),
            None,
        )
        .unwrap();
        let cases = [
            i256::MIN,
            -limit,
            -limit + i256::ONE,
            -step,
            -step + i256::ONE,
            i256::ZERO,
            step - i256::ONE,
            step,
            limit - i256::ONE,
            limit,
            i256::MAX,
        ];
        for value in cases {
            let expected = if value <= -limit || value >= limit {
                Some(ErrorCode::OutOfRange)
            } else if value % step != i256::ZERO {
                Some(ErrorCode::NotMultipleOf)
            } else {
                None
            };
            assert_eq!(
                rules.check_decimal(value).map(|finding| finding.code),
                expected
            );
            let bytes = if cfg!(target_endian = "little") {
                value.to_le_bytes()
            } else {
                value.to_be_bytes()
            };
            assert_eq!(
                rules.check_native_bytes(&bytes).map(|finding| finding.code),
                expected,
            );
        }
        assert_eq!(
            rules
                .check_native_bytes(&[0; 31])
                .map(|finding| finding.code),
            Some(ErrorCode::TypeMismatch),
        );
    }
}
