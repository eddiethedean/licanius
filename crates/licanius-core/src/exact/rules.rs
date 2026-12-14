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
        if let Some(value) = forbidden
            && prepared.len() == physical.len()
            && prepared.iter().all(|(index, component, rule)| {
                let (minimum, maximum) = if *component == Component::Nanoseconds {
                    (i64::MIN, i64::MAX)
                } else {
                    (i64::from(i32::MIN), i64::from(i32::MAX))
                };
                let excluded = value[*index];
                rule.equal == Some(excluded)
                    || (rule.lower.unwrap_or(minimum) == excluded
                        && rule.upper.unwrap_or(maximum) == excluded)
            })
        {
            return Err(
                "whole-interval Ne excludes the only tuple allowed by component constraints",
            );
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
enum Predicate {
    Ticks(Ordered<i64>),
    SmallDecimal { limit: i64, rules: Ordered<i64> },
    Decimal128 { limit: i128, rules: Ordered<i128> },
    Decimal256 { limit: i256, rules: Ordered<i256> },
    Interval(IntervalRules),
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
            ) => Predicate::Decimal256 {
                limit: i256::from_i128(10)
                    .checked_pow(u32::from(precision))
                    .ok_or("invalid decimal precision")?,
                rules: Ordered::parse(rule)?,
            },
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
            Predicate::Decimal256 { limit, rules } => decimal(coefficient, *limit, rules),
            _ => unreachable!("compiled decimal rules"),
        }
    }

    #[inline]
    fn check_bytes(&self, bytes: &[u8]) -> Option<Finding> {
        fn int32(bytes: &[u8]) -> i64 {
            i32::from_ne_bytes(bytes.try_into().expect("checked fixed-width slot")).into()
        }
        fn int64(bytes: &[u8]) -> i64 {
            i64::from_ne_bytes(bytes.try_into().expect("checked fixed-width slot"))
        }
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
            Predicate::Decimal256 { limit, rules } => {
                let bytes = bytes.try_into().expect("checked decimal256 slot");
                #[cfg(target_endian = "little")]
                let value = i256::from_le_bytes(bytes);
                #[cfg(target_endian = "big")]
                let value = i256::from_be_bytes(bytes);
                decimal(value, *limit, rules)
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

    #[inline]
    pub(crate) fn check(&self, row: usize) -> Option<Finding> {
        if self.values.is_null(row) {
            return (!self.nullable).then_some(ErrorCode::NullNotAllowed.into());
        }
        self.rule.check_bytes(self.values.value(row))
    }
}
