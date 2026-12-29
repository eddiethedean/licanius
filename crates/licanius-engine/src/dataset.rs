//! Shared declaration binding for ordered dataset rules.
use std::{cmp::Ordering, mem::size_of};

use crate::{
    EngineError, ScalarType,
    exact_layout::ExactKind,
    nested::{LogicalSchema, Node},
    predicate::valid_id,
};

#[derive(Clone, Copy)]
pub struct OperandSpec {
    pub primitive: ScalarType,
    pub exact: Option<ExactKind>,
    pub encoded: bool,
}

/// Signed two's-complement arithmetic, wide enough for u64::MAX Decimal256 rows.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Wide(pub [u64; 5]);

impl Wide {
    pub fn from_bytes(bytes: [u8; 40]) -> Self {
        Self(std::array::from_fn(|i| {
            u64::from_le_bytes(bytes[i * 8..(i + 1) * 8].try_into().expect("limb width"))
        }))
    }

    pub fn from_i128(n: i128) -> Self {
        let mut bytes = [if n < 0 { 255 } else { 0 }; 40];
        bytes[..16].copy_from_slice(&n.to_le_bytes());
        Self::from_bytes(bytes)
    }

    fn negative(self) -> bool {
        self.0[4] >> 63 != 0
    }

    pub fn negate(self) -> Self {
        let mut carry = true;
        Self(self.0.map(|word| {
            let (word, next) = (!word).overflowing_add(u64::from(carry));
            carry = next;
            word
        }))
    }

    pub fn compare(self, other: Self) -> Ordering {
        other
            .negative()
            .cmp(&self.negative())
            .then_with(|| self.0.iter().rev().cmp(other.0.iter().rev()))
    }

    pub fn try_add(self, other: Self) -> Result<Self, EngineError> {
        let mut carry = false;
        let result = Self(std::array::from_fn(|i| {
            let total = u128::from(self.0[i]) + u128::from(other.0[i]) + u128::from(carry);
            carry = total >> 64 != 0;
            total as u64
        }));
        if self.negative() == other.negative() && result.negative() != self.negative() {
            return Err(EngineError::CountOverflow("dataset sum overflow"));
        }
        Ok(result)
    }

    // The caller supplies a nonnegative single-cell magnitude (at most 253 bits).
    pub fn scale(self, count: u64) -> Self {
        let mut carry = 0;
        Self(self.0.map(|word| {
            let product = u128::from(word) * u128::from(count) + carry;
            carry = product >> 64;
            product as u64
        }))
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum Domain {
    Integer(i128, i128),
    Float,
    Ticks,
    Decimal(u8),
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Field {
    pub column: usize,
    pub leaf: usize,
    pub nullable: bool,
    domain: Domain,
}

impl Field {
    fn bind(
        nested: Option<&LogicalSchema>,
        flat_field: &impl Fn(&str) -> Option<(usize, bool)>,
        operand: &impl Fn(usize) -> Option<OperandSpec>,
        name: &str,
    ) -> Result<Self, &'static str> {
        let (column, leaf, nullable) = if let Some(tree) = nested {
            let column = tree.root_field_index(name).ok_or("unknown dataset field")?;
            let Node::Struct { fields, .. } = tree.root() else {
                return Err("invalid dataset record root");
            };
            let (node, nullable) = match fields[column].node.as_ref() {
                Node::Nullable { storage, .. } if !storage.is_empty() => {
                    return Err("dataset operands require unencoded fields");
                }
                Node::Nullable {
                    inner, nullable, ..
                } => (inner.as_ref(), *nullable),
                node => (node, false),
            };
            let Node::Scalar { index } = node else {
                return Err("dataset operands require top-level scalar fields");
            };
            (column, *index, nullable)
        } else {
            let (column, nullable) = flat_field(name).ok_or("unknown dataset field")?;
            (column, column, nullable)
        };
        let spec = operand(leaf).ok_or("unknown dataset field")?;
        if spec.encoded {
            return Err("dataset operands require unencoded fields");
        }
        let domain = if let Some(kind) = spec.exact {
            match kind {
                ExactKind::Decimal { precision, .. } => Domain::Decimal(precision),
                ExactKind::Interval(_) => return Err("intervals are unsupported dataset operands"),
                _ => Domain::Ticks,
            }
        } else {
            use ScalarType::*;
            macro_rules! integer {
                ($ty:ty) => {
                    Domain::Integer(<$ty>::MIN as i128, <$ty>::MAX as i128)
                };
            }
            match spec.primitive {
                UInt8 => integer!(u8),
                UInt16 => integer!(u16),
                UInt32 => integer!(u32),
                UInt64 => integer!(u64),
                Int8 => integer!(i8),
                Int16 => integer!(i16),
                Int32 => integer!(i32),
                Int64 => integer!(i64),
                Float16 | Float32 | Float64 => Domain::Float,
                _ => return Err("unsupported dataset operand type"),
            }
        };
        Ok(Self {
            column,
            leaf,
            nullable,
            domain,
        })
    }
}

pub type Literal = (bool, [u8; 40]);

#[derive(Clone, Debug, PartialEq)]
pub struct Bounds {
    lower: Option<Wide>,
    upper: Option<Wide>,
}

impl Bounds {
    fn compile(
        lower: Option<Literal>,
        upper: Option<Literal>,
        domain: Option<Domain>,
    ) -> Result<Self, &'static str> {
        let (decimal, low, high) = match domain {
            None => (
                false,
                Wide::default(),
                Wide::from_i128(i128::from(u64::MAX)),
            ),
            Some(Domain::Integer(lo, hi)) => (
                false,
                Wide::from_i128(-lo).scale(u64::MAX).negate(),
                Wide::from_i128(hi).scale(u64::MAX),
            ),
            Some(Domain::Decimal(precision)) => {
                let magnitude = Wide::from_i128(1);
                let ten_pow = (0..precision).fold(magnitude, |value, _| value.scale(10));
                let max = ten_pow
                    .try_add(Wide::from_i128(-1))
                    .expect("decimal precision")
                    .scale(u64::MAX);
                (true, max.negate(), max)
            }
            _ => return Err("group sums require an integer or decimal operand"),
        };
        let convert = |(tag, bytes)| {
            let value = Wide::from_bytes(bytes);
            if tag != decimal || value.compare(low).is_lt() || value.compare(high).is_gt() {
                Err("dataset bound is outside the exact total domain")
            } else {
                Ok(value)
            }
        };
        let lower = lower.map(convert).transpose()?;
        let upper = upper.map(convert).transpose()?;
        if (lower.is_none() && upper.is_none())
            || lower
                .zip(upper)
                .is_some_and(|(lo, hi)| lo.compare(hi).is_gt())
        {
            return Err("dataset bounds require a nonempty inclusive range");
        }
        Ok(Self { lower, upper })
    }

    pub fn fails(&self, value: Wide) -> bool {
        self.lower.is_some_and(|lo| value.compare(lo).is_lt())
            || self.upper.is_some_and(|hi| value.compare(hi).is_gt())
    }
}

#[derive(Clone, Debug, PartialEq)]
pub enum Operation {
    Monotonic(bool),
    Step(i128),
    Count(Bounds),
    Sum(Bounds),
}

#[derive(Clone, Debug, PartialEq)]
pub struct Rule {
    id: String,
    pub field: Option<usize>,
    pub group: Option<usize>,
    pub fail_null: bool,
    pub operation: Operation,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Plan {
    fields: Vec<Field>,
    groups: Vec<Vec<usize>>,
    rules: Vec<Rule>,
}

pub struct Declaration<'a> {
    pub kind: &'a str,
    pub id: &'a str,
    pub field: Option<&'a str>,
    pub keys: Vec<&'a str>,
    pub fail_null: bool,
    pub strict: bool,
    pub step: i128,
    pub lower: Option<Literal>,
    pub upper: Option<Literal>,
}

impl Plan {
    pub fn fields(&self) -> &[Field] {
        &self.fields
    }
    pub fn groups(&self) -> &[Vec<usize>] {
        &self.groups
    }
    pub fn rules(&self) -> &[Rule] {
        &self.rules
    }
    pub fn compile(
        nested: Option<&LogicalSchema>,
        flat_field: impl Fn(&str) -> Option<(usize, bool)>,
        operand: impl Fn(usize) -> Option<OperandSpec>,
        predicate_id_exists: impl Fn(&str) -> bool,
        declarations: Vec<Declaration<'_>>,
    ) -> Result<Self, &'static str> {
        if declarations.len() > 128 {
            return Err("too many dataset rules");
        }
        let mut plan = Self::default();
        for declaration in declarations {
            let id = declaration.id;
            if !valid_id(id)
                || plan.rules.iter().any(|rule| rule.id == id)
                || predicate_id_exists(id)
            {
                return Err("invalid or duplicate dataset rule ID");
            }
            let mut bind = |name| {
                let field = Field::bind(nested, &flat_field, &operand, name)?;
                Ok::<_, &'static str>(
                    plan.fields
                        .iter()
                        .position(|item| item.column == field.column)
                        .unwrap_or_else(|| {
                            plan.fields.push(field);
                            plan.fields.len() - 1
                        }),
                )
            };
            let field = declaration.field.map(&mut bind).transpose()?;
            let keys = declaration
                .keys
                .into_iter()
                .map(bind)
                .collect::<Result<Vec<_>, _>>()?;
            let domain = field.map(|index| plan.fields[index].domain);
            let group = if matches!(declaration.kind, "GroupSum" | "GroupCount") {
                if !(1..=8).contains(&keys.len())
                    || keys.iter().enumerate().any(|(i, key)| {
                        let field = plan.fields[*key];
                        field.nullable
                            || matches!(field.domain, Domain::Float)
                            || keys[..i].contains(key)
                    })
                {
                    return Err("dataset keys require distinct nonnullable ordered fields");
                }
                Some(
                    plan.groups
                        .iter()
                        .position(|group| *group == keys)
                        .unwrap_or_else(|| {
                            plan.groups.push(keys);
                            plan.groups.len() - 1
                        }),
                )
            } else {
                None
            };
            let operation = match (declaration.kind, domain) {
                ("Monotonic", Some(_)) => Operation::Monotonic(declaration.strict),
                ("SequenceStep", Some(Domain::Integer(lo, hi)))
                    if (lo - hi..=hi - lo).contains(&declaration.step) =>
                {
                    Operation::Step(declaration.step)
                }
                ("GroupCount", None) => {
                    Operation::Count(Bounds::compile(declaration.lower, declaration.upper, None)?)
                }
                ("GroupSum", Some(domain)) => Operation::Sum(Bounds::compile(
                    declaration.lower,
                    declaration.upper,
                    Some(domain),
                )?),
                _ => return Err("invalid dataset declaration or operand domain"),
            };
            plan.rules.push(Rule {
                id: id.into(),
                field,
                group,
                fail_null: declaration.fail_null,
                operation,
            });
        }
        Ok(plan)
    }

    pub fn retained_bytes(&self) -> usize {
        size_of::<Self>()
            + self.fields.capacity() * size_of::<Field>()
            + self.groups.capacity() * size_of::<Vec<usize>>()
            + self
                .groups
                .iter()
                .map(|keys| keys.capacity() * size_of::<usize>())
                .sum::<usize>()
            + self.rules.capacity() * size_of::<Rule>()
            + self
                .rules
                .iter()
                .map(|rule| rule.id.capacity())
                .sum::<usize>()
    }

    pub fn id(&self, ordinal: usize) -> &str {
        &self.rules[ordinal].id
    }
}
