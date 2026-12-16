use std::mem::size_of;
use std::ops::Rem;
use std::str::FromStr;

use arrow_array::{Array, FixedSizeBinaryArray};
use arrow_buffer::i256;
use arrow_schema::{DataType, Field};

use super::{ExactKind, ExactLayout, FORMAT_METADATA, IntervalKind};
use crate::{CoreError, ErrorCode};

const DAY_MS: i64 = 86_400_000;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum Component {
    Months = 1,
    Days = 2,
    Milliseconds = 3,
    Nanoseconds = 4,
}

impl Component {
    pub fn from_tag(tag: u8) -> Option<Self> {
        match tag {
            1 => Some(Self::Months),
            2 => Some(Self::Days),
            3 => Some(Self::Milliseconds),
            4 => Some(Self::Nanoseconds),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Months => "months",
            Self::Days => "days",
            Self::Milliseconds => "milliseconds",
            Self::Nanoseconds => "nanoseconds",
        }
    }
}

impl IntervalKind {
    pub fn components(self) -> &'static [Component] {
        use Component::*;
        match self {
            Self::YearMonth => &[Months],
            Self::DayTime => &[Days, Milliseconds],
            Self::MonthDayNano => &[Months, Days, Nanoseconds],
        }
    }
}

#[derive(Clone, Copy)]
pub struct Finding {
    pub code: ErrorCode,
    pub component: Option<Component>,
}

impl From<ErrorCode> for Finding {
    fn from(code: ErrorCode) -> Self {
        Self {
            code,
            component: None,
        }
    }
}

pub type OrderedDeclaration = (
    Option<String>,
    Option<String>,
    Option<String>,
    Option<String>,
    Option<String>,
    Vec<String>,
);
pub type IntervalDeclaration = (
    Option<Vec<i64>>,
    Option<Vec<i64>>,
    Vec<Vec<i64>>,
    Vec<(String, OrderedDeclaration)>,
);

#[derive(Debug, Clone, PartialEq, Eq)]
struct Ordered<T> {
    lower: Option<T>,
    upper: Option<T>,
    equal: Option<T>,
    forbidden: Option<T>,
    divisor: Option<T>,
    members: Vec<T>,
}

impl<T: Copy + Default + Ord + Rem<Output = T> + FromStr> Ordered<T> {
    fn parse(declaration: OrderedDeclaration) -> Result<Self, &'static str> {
        fn integer<T: FromStr>(input: String) -> Result<T, &'static str> {
            if input.len() > 78 {
                return Err("exact rule operand exceeds storage width");
            }
            input.parse().map_err(|_| "invalid exact rule operand")
        }
        let (lower, upper, equal, forbidden, divisor, members) = declaration;
        let divisor = divisor.map(integer).transpose()?;
        if divisor.is_some_and(|step| step <= T::default()) {
            return Err("divisor must be positive");
        }
        if members.len() > 4096 {
            return Err("too many exact rule members");
        }
        let members = members
            .into_iter()
            .map(integer)
            .collect::<Result<Vec<_>, _>>()?;
        if !members.windows(2).all(|pair| pair[0] < pair[1]) {
            return Err("exact rule members must be ordered and unique");
        }
        Ok(Self {
            lower: lower.map(integer).transpose()?,
            upper: upper.map(integer).transpose()?,
            equal: equal.map(integer).transpose()?,
            forbidden: forbidden.map(integer).transpose()?,
            divisor,
            members,
        })
    }

    fn decimal_row_check(&self, five: T) -> DecimalRowCheck {
        if self.upper.is_some()
            || self.equal.is_some()
            || self.forbidden.is_some()
            || !self.members.is_empty()
        {
            return DecimalRowCheck::Coefficient;
        }
        match (self.lower, self.divisor) {
            (None, None) => DecimalRowCheck::Domain,
            (Some(lower), None) if lower == T::default() => DecimalRowCheck::Nonnegative,
            (None, Some(step)) if step == five => DecimalRowCheck::MultipleOfFive,
            _ => DecimalRowCheck::Coefficient,
        }
    }

    #[inline]
    fn check(&self, value: T) -> Option<ErrorCode> {
        if self.lower.is_some_and(|lower| value < lower) {
            Some(ErrorCode::LowerBound)
        } else if self.upper.is_some_and(|upper| value > upper) {
            Some(ErrorCode::UpperBound)
        } else if self.equal.is_some_and(|equal| value != equal) {
            Some(ErrorCode::NotEqual)
        } else if self.forbidden == Some(value) {
            Some(ErrorCode::ForbiddenValue)
        } else if self
            .divisor
            .is_some_and(|divisor| value % divisor != T::default())
        {
            Some(ErrorCode::NotMultipleOf)
        } else if !self.members.is_empty() && self.members.binary_search(&value).is_err() {
            Some(ErrorCode::NotInSet)
        } else {
            None
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct IntervalRules {
    equal: Option<[i64; 3]>,
    forbidden: Option<[i64; 3]>,
    members: Vec<[i64; 3]>,
    components: Vec<(usize, Component, Ordered<i64>)>,
}

impl IntervalRules {
    fn parse(kind: IntervalKind, declaration: IntervalDeclaration) -> Result<Self, &'static str> {
        let (equal, forbidden, members, components) = declaration;
        let physical = kind.components();
        let tuple = |values: Vec<i64>| {
            if values.len() != physical.len() {
                return Err("wrong number of interval components");
            }
            let mut tuple = [0; 3];
            tuple[..values.len()].copy_from_slice(&values);
            Ok(tuple)
        };
        if members.len() > 4096 || components.len() > physical.len() {
            return Err("too many interval rules");
        }
        let members = members
            .into_iter()
            .map(tuple)
            .collect::<Result<Vec<_>, _>>()?;
        if !members.windows(2).all(|pair| pair[0] < pair[1]) {
            return Err("interval members must be ordered and unique");
        }
        let mut prepared = Vec::new();
        for (name, rule) in components {
            let index = physical
                .iter()
                .position(|component| component.as_str() == name)
                .ok_or("invalid interval component")?;
            if prepared.iter().any(|&(previous, _, _)| previous == index) {
                return Err("duplicate prepared interval component");
            }
            prepared.push((index, physical[index], Ordered::parse(rule)?));
        }
        prepared.sort_unstable_by_key(|&(index, _, _)| index);
        let equal = equal.map(tuple).transpose()?;
        if let Some(value) = equal
            && prepared
                .iter()
                .any(|(index, _, rule)| rule.check(value[*index]).is_some())
        {
            return Err("whole-interval Eq conflicts with a component constraint");
        }
        let forbidden = forbidden.map(tuple).transpose()?;
        if (forbidden.is_some() || !members.is_empty())
            && prepared.len() == physical.len()
            && let Some(singleton) =
                prepared
                    .iter()
                    .try_fold([0; 3], |mut tuple, (index, component, rule)| {
                        tuple[*index] = rule.equal.or_else(|| {
                            let (minimum, maximum) = if *component == Component::Nanoseconds {
                                (i64::MIN, i64::MAX)
                            } else {
                                (i64::from(i32::MIN), i64::from(i32::MAX))
                            };
                            let lower = rule.lower.unwrap_or(minimum);
                            let upper = rule.upper.unwrap_or(maximum);
                            (lower == upper).then_some(lower)
                        })?;
                        Some(tuple)
                    })
        {
            if forbidden == Some(singleton) {
                return Err(
                    "whole-interval Ne excludes the only tuple allowed by component constraints",
                );
            }
            if !members.is_empty() && members.binary_search(&singleton).is_err() {
                return Err(
                    "whole-interval OneOf excludes the only tuple allowed by component constraints",
                );
            }
        }
        Ok(Self {
            equal,
            forbidden,
            members,
            components: prepared,
        })
    }

    fn check(&self, value: [i64; 3]) -> Option<Finding> {
        let code = if self.equal.is_some_and(|equal| value != equal) {
            ErrorCode::NotEqual
        } else if self.forbidden == Some(value) {
            ErrorCode::ForbiddenValue
        } else if !self.members.is_empty() && self.members.binary_search(&value).is_err() {
            ErrorCode::NotInSet
        } else {
            return self
                .components
                .iter()
                .find_map(|(index, component, rules)| {
                    rules.check(value[*index]).map(|code| Finding {
                        code,
                        component: Some(*component),
                    })
                });
        };
        Some(code.into())
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct SmallDivisor {
    step: u64,
    weights: [u32; 8],
    negative_residue: u64,
}

impl SmallDivisor {
    fn prepare(rules: &Ordered<i256>) -> Option<Self> {
        if rules.equal.is_some() || rules.forbidden.is_some() || !rules.members.is_empty() {
            return None;
        }
        let step = u64::try_from(rules.divisor?.to_i128()?).ok()?;
        if step > (1 << 29) {
            return None;
        }
        let mut residue = 1 % step;
        let weights = std::array::from_fn(|_| {
            let weight = residue;
            residue = (residue << 32) % step;
            weight as u32
        });
        Some(Self {
            step,
            weights,
            negative_residue: residue,
        })
    }

    #[inline]
    fn check(&self, value: i256) -> Option<ErrorCode> {
        // Each weight is congruent to 2^(32*i) mod step.
        // Eight products < 2^32 * 2^29 fit in u64 including their sum.
        // An unsigned reading of a negative coefficient adds 2^256.
        // Compare with its residue to test divisibility of the signed value.
        let (low, high) = value.to_parts();
        let words = [
            low as u32,
            (low >> 32) as u32,
            (low >> 64) as u32,
            (low >> 96) as u32,
            high as u32,
            (high >> 32) as u32,
            (high >> 64) as u32,
            (high >> 96) as u32,
        ];
        let sum: u64 = words
            .into_iter()
            .zip(self.weights)
            .map(|(word, weight)| u64::from(word) * u64::from(weight))
            .sum();
        let expected = if high < 0 { self.negative_residue } else { 0 };
        (sum % self.step != expected).then_some(ErrorCode::NotMultipleOf)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum Predicate {
    Decimal256Divisibility {
        limit: i256,
        divisor: SmallDivisor,
    },
    Decimal256BoundedDivisibility {
        limit: i256,
        lower: i256,
        upper: i256,
        divisor: SmallDivisor,
    },
    Ticks(Ordered<i64>),
    SmallDecimal {
        limit: i64,
        rules: Ordered<i64>,
    },
    Decimal128 {
        limit: i128,
        rules: Ordered<i128>,
    },
    Decimal256 {
        limit: i256,
        rules: Ordered<i256>,
    },
    Interval(IntervalRules),
}

impl Predicate {
    #[inline]
    fn check_decimal256(&self, value: i256) -> Option<Finding> {
        let finding = match self {
            Self::Decimal256Divisibility { limit, divisor } => {
                if value <= -*limit || value >= *limit {
                    Some(ErrorCode::OutOfRange)
                } else {
                    divisor.check(value)
                }
            }
            Self::Decimal256BoundedDivisibility {
                limit,
                lower,
                upper,
                divisor,
            } => {
                if value <= -*limit || value >= *limit {
                    Some(ErrorCode::OutOfRange)
                } else if value < *lower {
                    Some(ErrorCode::LowerBound)
                } else if value > *upper {
                    Some(ErrorCode::UpperBound)
                } else {
                    divisor.check(value)
                }
            }
            Self::Decimal256 { limit, rules } => return decimal(value, *limit, rules),
            _ => unreachable!("compiled decimal256 rules"),
        };
        finding.map(Finding::from)
    }
}

#[doc(hidden)]
#[derive(Clone, Copy)]
pub enum DecimalRowCheck {
    Domain,
    MultipleOfFive,
    Nonnegative,
    Coefficient,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ExactRules {
    format: Box<str>,
    kind: ExactKind,
    predicate: Predicate,
}

impl ExactRules {
    pub fn new(
        format: String,
        ordered: Option<OrderedDeclaration>,
        interval: Option<IntervalDeclaration>,
    ) -> Result<Self, &'static str> {
        let layout = ExactLayout::parse(&format)?.ok_or("missing exact physical format")?;
        if layout
            .zone
            .is_some_and(|zone| zone.len() > 1024 || zone.contains('\0'))
        {
            return Err("invalid declared timezone");
        }
        let predicate = match (layout.kind, ordered, interval) {
            (ExactKind::Interval(kind), None, Some(rule)) => {
                Predicate::Interval(IntervalRules::parse(kind, rule)?)
            }
            (
                ExactKind::Decimal {
                    width: 32,
                    precision,
                    ..
                },
                Some(rule),
                None,
            ) => {
                let limit = i256::from_i128(10)
                    .checked_pow(u32::from(precision))
                    .ok_or("invalid decimal precision")?;
                let rules = Ordered::parse(rule)?;
                if let Some(divisor) = SmallDivisor::prepare(&rules) {
                    match (rules.lower, rules.upper) {
                        (None, None) => Predicate::Decimal256Divisibility { limit, divisor },
                        (lower, upper) => Predicate::Decimal256BoundedDivisibility {
                            limit,
                            lower: lower.unwrap_or(i256::MIN),
                            upper: upper.unwrap_or(i256::MAX),
                            divisor,
                        },
                    }
                } else {
                    Predicate::Decimal256 { limit, rules }
                }
            }
            (
                ExactKind::Decimal {
                    width: 16,
                    precision,
                    ..
                },
                Some(rule),
                None,
            ) => Predicate::Decimal128 {
                limit: 10_i128.pow(u32::from(precision)),
                rules: Ordered::parse(rule)?,
            },
            (ExactKind::Decimal { precision, .. }, Some(rule), None) => Predicate::SmallDecimal {
                limit: 10_i64.pow(u32::from(precision)),
                rules: Ordered::parse(rule)?,
            },
            (ExactKind::Interval(_), _, _) => return Err("missing interval rule declaration"),
            (_, Some(rule), None) => Predicate::Ticks(Ordered::parse(rule)?),
            _ => return Err("missing exact rule declaration"),
        };
        Ok(Self {
            kind: layout.kind,
            format: format.into_boxed_str(),
            predicate,
        })
    }

    pub(crate) fn simple_tick_scan(&self, null_count: usize, summarize: bool) -> Option<TickScan> {
        if summarize
            || null_count != 0
            || !matches!(self.kind, ExactKind::Timestamp(_) | ExactKind::Duration(_))
        {
            return None;
        }
        let Predicate::Ticks(rules) = &self.predicate else {
            return None;
        };
        if rules.equal.is_some()
            || rules.forbidden.is_some()
            || rules.divisor.is_some()
            || !rules.members.is_empty()
        {
            return None;
        }
        let lower = rules.lower.unwrap_or(i64::MIN);
        let upper = rules.upper.unwrap_or(i64::MAX);
        Some(if lower == i64::MIN && upper == i64::MAX {
            TickScan::Skip
        } else {
            TickScan::Bounds { lower, upper }
        })
    }

    pub fn layout(&self) -> ExactLayout<'_> {
        ExactLayout {
            kind: self.kind,
            zone: self
                .format
                .strip_prefix("ts")
                .and_then(|rest| rest.get(2..))
                .filter(|s| !s.is_empty()),
        }
    }

    pub fn import_field(&self, name: &str, nullable: bool) -> Field {
        Field::new(
            name,
            DataType::FixedSizeBinary(self.kind.stride() as i32),
            nullable,
        )
        .with_metadata([(FORMAT_METADATA.to_owned(), self.format.to_string())])
    }

    pub fn matches_import(&self, field: &Field) -> bool {
        field.data_type() == &DataType::FixedSizeBinary(self.kind.stride() as i32)
            && field
                .metadata()
                .get(FORMAT_METADATA)
                .is_some_and(|format| **format == *self.format)
    }

    pub fn retained_bytes(&self) -> usize {
        // All declaration tables are bounded before constructing this immutable plan.
        let heap = match &self.predicate {
            Predicate::Decimal256Divisibility { .. }
            | Predicate::Decimal256BoundedDivisibility { .. } => 0,
            Predicate::Ticks(rule) | Predicate::SmallDecimal { rules: rule, .. } => {
                rule.members.capacity() * size_of::<i64>()
            }
            Predicate::Decimal128 { rules, .. } => rules.members.capacity() * size_of::<i128>(),
            Predicate::Decimal256 { rules, .. } => rules.members.capacity() * size_of::<i256>(),
            Predicate::Interval(rules) => {
                rules.members.capacity() * size_of::<[i64; 3]>()
                    + rules.components.capacity() * size_of::<(usize, Component, Ordered<i64>)>()
                    + rules
                        .components
                        .iter()
                        .map(|(_, _, rule)| rule.members.capacity() * size_of::<i64>())
                        .sum::<usize>()
            }
        };
        self.format.len() + heap
    }

    pub fn check_ticks(&self, ticks: i64) -> Option<Finding> {
        let Predicate::Ticks(rules) = &self.predicate else {
            unreachable!("compiled tick rules")
        };
        let domain = match self.kind {
            ExactKind::Date64 => ticks % DAY_MS == 0,
            ExactKind::Time32(unit) | ExactKind::Time64(unit) => {
                (0..86400 * unit.ticks_per_second()).contains(&ticks)
            }
            _ => true,
        };
        if !domain {
            return Some(ErrorCode::OutOfRange.into());
        }
        rules.check(ticks).map(Finding::from)
    }

    pub fn check_interval(&self, value: [i64; 3]) -> Option<Finding> {
        let Predicate::Interval(rule) = &self.predicate else {
            unreachable!("compiled interval rules")
        };
        rule.check(value)
    }

    /// Describes the coefficient work needed after validating a Python Decimal's domain.
    #[doc(hidden)]
    pub fn decimal_row_check(&self) -> DecimalRowCheck {
        match &self.predicate {
            Predicate::SmallDecimal { rules, .. } => rules.decimal_row_check(5),
            Predicate::Decimal128 { rules, .. } => rules.decimal_row_check(5),
            Predicate::Decimal256 { rules, .. } => rules.decimal_row_check(i256::from_i128(5)),
            Predicate::Decimal256Divisibility { divisor, .. } if divisor.step == 5 => {
                DecimalRowCheck::MultipleOfFive
            }
            _ => DecimalRowCheck::Coefficient,
        }
    }

    pub fn check_decimal(&self, coefficient: i256) -> Option<Finding> {
        match &self.predicate {
            Predicate::SmallDecimal { limit, rules } => coefficient
                .to_i128()
                .and_then(|value| i64::try_from(value).ok())
                .map_or(Some(ErrorCode::OutOfRange.into()), |value| {
                    decimal(value, *limit, rules)
                }),
            Predicate::Decimal128 { limit, rules } => coefficient
                .to_i128()
                .map_or(Some(ErrorCode::OutOfRange.into()), |value| {
                    decimal(value, *limit, rules)
                }),
            predicate => predicate.check_decimal256(coefficient),
        }
    }

    #[inline]
    fn check_bytes(&self, bytes: &[u8]) -> Option<Finding> {
        match &self.predicate {
            Predicate::Ticks(_) => self.check_ticks(if bytes.len() == 4 {
                int32(bytes)
            } else {
                int64(bytes)
            }),
            Predicate::SmallDecimal { limit, rules } => {
                let value = if bytes.len() == 4 {
                    int32(bytes)
                } else {
                    int64(bytes)
                };
                decimal(value, *limit, rules)
            }
            Predicate::Decimal128 { limit, rules } => {
                let value = i128::from_ne_bytes(bytes.try_into().expect("checked decimal128 slot"));
                decimal(value, *limit, rules)
            }
            predicate @ (Predicate::Decimal256Divisibility { .. }
            | Predicate::Decimal256BoundedDivisibility { .. }
            | Predicate::Decimal256 { .. }) => {
                let bytes = bytes.try_into().expect("checked decimal256 slot");
                #[cfg(target_endian = "little")]
                let value = i256::from_le_bytes(bytes);
                #[cfg(target_endian = "big")]
                let value = i256::from_be_bytes(bytes);
                predicate.check_decimal256(value)
            }
            Predicate::Interval(rules) => {
                let value = match bytes.len() {
                    4 => [int32(bytes), 0, 0],
                    8 => [int32(&bytes[..4]), int32(&bytes[4..]), 0],
                    _ => [int32(&bytes[..4]), int32(&bytes[4..8]), int64(&bytes[8..])],
                };
                rules.check(value)
            }
        }
    }
}

fn int32(bytes: &[u8]) -> i64 {
    i32::from_ne_bytes(bytes.try_into().expect("checked fixed-width slot")).into()
}
fn int64(bytes: &[u8]) -> i64 {
    i64::from_ne_bytes(bytes.try_into().expect("checked fixed-width slot"))
}

#[inline]
fn decimal<T: Copy + Default + Ord + Rem<Output = T> + FromStr + std::ops::Neg<Output = T>>(
    value: T,
    limit: T,
    rules: &Ordered<T>,
) -> Option<Finding> {
    // Negate the positive precision limit. The input may be the signed minimum.
    if value <= -limit || value >= limit {
        Some(ErrorCode::OutOfRange.into())
    } else {
        rules.check(value).map(Finding::from)
    }
}

pub(crate) enum TickScan {
    Skip,
    Bounds { lower: i64, upper: i64 },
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
            .filter(|array| array.value_length() as usize == rule.kind.stride())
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
            .check_bytes(bytes)
            .is_some_and(|finding| representation_failure(finding.code))
        {
            return Operand::Unavailable;
        }
        let value = match self.rule.kind {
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
        self.rule.check_bytes(self.values.value(row))
    }
}
