//! Scalar comparison and predicate truth values shared by source adapters.

use std::{cmp::Ordering, collections::HashMap, mem::size_of};

use crate::{ErrorCode, numeric::ScalarValue};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Truth {
    Unavailable,
    Unknown,
    False,
    True,
}

impl Truth {
    pub fn compare(order: Ordering, operator: u8) -> Self {
        let result = match operator {
            0 => order.is_eq(),
            1 => order.is_ne(),
            2 => order.is_lt(),
            3 => order.is_le(),
            4 => order.is_gt(),
            5 => order.is_ge(),
            _ => unreachable!("compiled predicate operator"),
        };
        if result { Self::True } else { Self::False }
    }
}

pub fn compare_scalar(left: ScalarValue, right: ScalarValue) -> Option<Ordering> {
    match (left, right) {
        (ScalarValue::Signed(a), ScalarValue::Signed(b)) => Some(a.cmp(&b)),
        (ScalarValue::Unsigned(a), ScalarValue::Unsigned(b)) => Some(a.cmp(&b)),
        (ScalarValue::Float(a), ScalarValue::Float(b)) if a.is_finite() && b.is_finite() => {
            a.partial_cmp(&b)
        }
        (ScalarValue::Boolean(a), ScalarValue::Boolean(b)) => Some(a.cmp(&b)),
        _ => None,
    }
}

pub fn representation_failure(code: ErrorCode) -> bool {
    matches!(
        code,
        ErrorCode::TypeMismatch
            | ErrorCode::OutOfRange
            | ErrorCode::NonFinite
            | ErrorCode::PrecisionLoss
            | ErrorCode::InvalidToken
            | ErrorCode::InvalidUnicode
    )
}

#[cfg(not(feature = "capture-index-test"))]
use std::hash::RandomState as CaptureHashState;
#[cfg(feature = "capture-index-test")]
pub mod capture_index_test;
#[cfg(feature = "capture-index-test")]
use capture_index_test::CaptureHashState;

use crate::nested::{LogicalSchema, MAX_SCHEMA_DEPTH, Node, Segment};
use crate::workspace::map_bytes;

pub type Instruction<'a> = (u8, usize, Vec<&'a str>, Vec<&'a str>);
pub type Declaration<'a> = (&'a str, Vec<&'a str>, bool, Vec<Instruction<'a>>);

#[derive(Clone, Debug, PartialEq)]
pub struct Plan {
    ids: Vec<String>,
    row: Scope,
    items: HashMap<Vec<Segment>, Scope>,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Scope {
    references: Vec<Reference>,
    rules: Vec<Rule>,
    captures: HashMap<Vec<Segment>, Capture, CaptureHashState>,
}

/// The compiled operand slots reached at a host field path.
#[derive(Clone, Debug, PartialEq)]
pub enum Capture {
    Leaf {
        slot: usize,
        leaf: usize,
        nullable: bool,
    },
    NullableStruct(Vec<usize>),
}

#[derive(Clone, Debug, PartialEq)]
pub struct Reference {
    pub leaf: usize,
    pub steps: Vec<Step>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Step {
    pub index: usize,
    pub name: u32,
    pub nullable: bool,
}

#[derive(Clone, Debug, PartialEq)]
struct Rule {
    id: u8,
    fail_null: bool,
    expression: Expression,
}

#[derive(Clone, Debug, PartialEq)]
enum Expression {
    Compare(u8, usize, usize),
    All(Vec<Self>),
    Any(Vec<Self>),
    Not(Box<Self>),
}

impl Plan {
    pub fn compile(
        nested: Option<&LogicalSchema>,
        flat_field: impl Fn(&str) -> Option<(usize, bool)>,
        check_types: impl Fn(usize, usize, u8) -> Result<(), &'static str>,
        declarations: Vec<Declaration<'_>>,
    ) -> Result<Self, &'static str> {
        let mut plan = Self {
            ids: Vec::new(),
            row: Scope::default(),
            items: HashMap::new(),
        };
        if declarations.len() > 128 {
            return Err("too many predicate declarations (maximum 128)");
        }
        let mut remaining = 1024usize;
        for (id, path, fail_null, instructions) in declarations {
            if !valid_id(id) || plan.ids.iter().any(|existing| existing == id) {
                return Err("invalid or duplicate predicate rule ID");
            }
            remaining = remaining
                .checked_sub(instructions.len())
                .ok_or("too many predicate expression nodes (maximum 1024)")?;
            let ordinal = plan.ids.len() as u8;
            plan.ids.push(id.to_owned());
            let root = nested.map(LogicalSchema::root);
            let (scope, record) = if path.is_empty() {
                (&mut plan.row, root)
            } else {
                let (steps, list) = resolve(nested, root, &path)?;
                let Node::List { item, layout, .. } = list else {
                    return Err("item predicate scope must be a standard list");
                };
                let (item, _) = unwrap(item);
                if matches!(layout, crate::nested::ListLayout::Map { .. })
                    || !matches!(item, Node::Struct { union: None, .. })
                {
                    return Err("item predicate scope must contain structs");
                }
                let key = steps.iter().map(|step| Segment::Field(step.name)).collect();
                (plan.items.entry(key).or_default(), Some(item))
            };
            let mut stack = Vec::new();
            for (op, arity, left, right) in instructions {
                if op < 6 {
                    let left = reference(&flat_field, nested, record, &left)?;
                    let right = reference(&flat_field, nested, record, &right)?;
                    check_types(left.leaf, right.leaf, op)?;
                    let left = scope.intern(left);
                    let right = scope.intern(right);
                    stack.push((Expression::Compare(op, left, right), 1usize));
                } else {
                    let count = match (op, arity) {
                        (6 | 7, 2..) => arity,
                        (8, 1) => 1,
                        _ => return Err("invalid compound predicate"),
                    };
                    let start = stack
                        .len()
                        .checked_sub(count)
                        .ok_or("invalid predicate expression")?;
                    let depth = stack[start..]
                        .iter()
                        .map(|(_, depth)| *depth)
                        .max()
                        .unwrap_or(0)
                        + 1;
                    if depth > 16 {
                        return Err("predicate expression depth exceeds 16");
                    }
                    let expression = {
                        let mut children = stack.drain(start..).map(|(expression, _)| expression);
                        match op {
                            6 => Expression::All(children.collect()),
                            7 => Expression::Any(children.collect()),
                            _ => Expression::Not(Box::new(children.next().expect("one operand"))),
                        }
                    };
                    stack.push((expression, depth));
                }
            }
            let [(expression, _)] = stack
                .try_into()
                .map_err(|_| "invalid predicate expression")?;
            scope.rules.push(Rule {
                id: ordinal,
                fail_null,
                expression,
            });
        }
        plan.row.index_captures();
        for scope in plan.items.values_mut() {
            scope.index_captures();
        }
        Ok(plan)
    }

    pub fn row(&self) -> &Scope {
        &self.row
    }

    pub fn item(&self, path: &[Segment]) -> Option<&Scope> {
        let (Segment::Index(_), fields) = path.split_last()? else {
            return None;
        };
        if self.items.len() == 1 {
            let (key, scope) = self.items.iter().next().expect("one compiled item scope");
            return (fields == key).then_some(scope);
        }
        self.items.get(fields)
    }

    pub fn capture(&self, path: &[Segment]) -> Option<(bool, &Capture)> {
        if let Some(index) = path
            .iter()
            .position(|step| matches!(step, Segment::Index(_)))
        {
            let scope = self.item(&path[..=index])?;
            scope
                .capture(&path[index + 1..])
                .map(|capture| (false, capture))
        } else {
            self.row.capture(path).map(|capture| (true, capture))
        }
    }

    pub fn host_operand_slots(&self) -> (usize, usize) {
        let max_item = self
            .items
            .values()
            .map(|scope| scope.references.len())
            .max()
            .unwrap_or(0);
        (self.row.references.len(), max_item)
    }

    /// Bytes owned by the compiled rule snapshot, separate from call scratch.
    pub fn retained_bytes(&self) -> usize {
        size_of::<Self>()
            + self.ids.capacity() * size_of::<String>()
            + self.ids.iter().map(String::capacity).sum::<usize>()
            + self.row.retained_bytes()
            + map_bytes(&self.items)
            + self
                .items
                .iter()
                .map(|(path, scope)| {
                    path.capacity() * size_of::<Segment>() + scope.retained_bytes()
                })
                .sum::<usize>()
    }

    pub fn contains_id(&self, id: &str) -> bool {
        self.ids.iter().any(|known| known == id)
    }

    pub fn id(&self, index: u8) -> &str {
        &self.ids[usize::from(index)]
    }
}

impl Scope {
    #[inline]
    fn capture(&self, path: &[Segment]) -> Option<&Capture> {
        if self.captures.len() <= 2 {
            // Two operands and no nullable ancestors are common for comparisons.
            // An exact bounded lookup avoids hashing each visited path.
            return self
                .captures
                .iter()
                .find_map(|(key, capture)| (key.as_slice() == path).then_some(capture));
        }
        self.captures.get(path)
    }

    fn index_captures(&mut self) {
        for (slot, reference) in self.references.iter().enumerate() {
            let mut path = Vec::with_capacity(reference.steps.len());
            for (index, step) in reference.steps.iter().enumerate() {
                path.push(Segment::Field(step.name));
                if index + 1 == reference.steps.len() {
                    self.captures.insert(
                        path,
                        Capture::Leaf {
                            slot,
                            leaf: reference.leaf,
                            nullable: step.nullable,
                        },
                    );
                    break;
                }
                if step.nullable {
                    let capture = self
                        .captures
                        .entry(path.clone())
                        .or_insert_with(|| Capture::NullableStruct(Vec::new()));
                    let Capture::NullableStruct(slots) = capture else {
                        unreachable!("compiled path cannot be both a scalar and a struct");
                    };
                    slots.push(slot);
                }
            }
        }
    }

    fn retained_bytes(&self) -> usize {
        map_bytes(&self.captures)
            + self
                .captures
                .iter()
                .map(|(path, capture)| {
                    path.capacity() * size_of::<Segment>()
                        + match capture {
                            Capture::Leaf { .. } => 0,
                            Capture::NullableStruct(slots) => slots.capacity() * size_of::<usize>(),
                        }
                })
                .sum::<usize>()
            + self.references.capacity() * size_of::<Reference>()
            + self
                .references
                .iter()
                .map(|reference| reference.steps.capacity() * size_of::<Step>())
                .sum::<usize>()
            + self.rules.capacity() * size_of::<Rule>()
            + self
                .rules
                .iter()
                .map(|rule| rule.expression.retained_bytes())
                .sum::<usize>()
    }

    fn intern(&mut self, reference: Reference) -> usize {
        self.references
            .iter()
            .position(|existing| existing == &reference)
            .unwrap_or_else(|| {
                self.references.push(reference);
                self.references.len() - 1
            })
    }

    pub fn references(&self) -> &[Reference] {
        &self.references
    }

    pub fn evaluate<E>(
        &self,
        mut compare: impl FnMut(u8, usize, usize) -> Result<Truth, E>,
        mut finding: impl FnMut(u8, ErrorCode) -> Result<(), E>,
    ) -> Result<(), E> {
        for Rule {
            id,
            fail_null,
            expression,
        } in &self.rules
        {
            let code = match expression.evaluate(&mut compare)? {
                Truth::False => ErrorCode::PredicateFailed,
                Truth::Unknown if *fail_null => ErrorCode::PredicateNull,
                _ => continue,
            };
            finding(*id, code)?;
        }
        Ok(())
    }
}

impl Expression {
    fn retained_bytes(&self) -> usize {
        match self {
            Self::Compare(..) => 0,
            Self::All(children) | Self::Any(children) => {
                children.capacity() * size_of::<Self>()
                    + children.iter().map(Self::retained_bytes).sum::<usize>()
            }
            Self::Not(child) => size_of::<Self>() + child.retained_bytes(),
        }
    }

    fn evaluate<E>(
        &self,
        compare: &mut impl FnMut(u8, usize, usize) -> Result<Truth, E>,
    ) -> Result<Truth, E> {
        Ok(match self {
            Self::Compare(op, left, right) => compare(*op, *left, *right)?,
            Self::Not(child) => match child.evaluate(compare)? {
                Truth::True => Truth::False,
                Truth::False => Truth::True,
                other => other,
            },
            Self::All(children) | Self::Any(children) => {
                let all = matches!(self, Self::All(_));
                let decisive = if all { Truth::False } else { Truth::True };
                let mut result = if all { Truth::True } else { Truth::False };
                for child in children {
                    let value = child.evaluate(compare)?;
                    if value == Truth::Unavailable {
                        return Ok(value);
                    }
                    if value == decisive || (value == Truth::Unknown && result != decisive) {
                        result = value;
                    }
                }
                result
            }
        })
    }
}

fn unwrap(node: &Node) -> (&Node, bool) {
    match node {
        Node::Nullable {
            inner, nullable, ..
        } => (inner, *nullable),
        other => (other, false),
    }
}

fn resolve<'a>(
    nested: Option<&LogicalSchema>,
    record: Option<&'a Node>,
    path: &[&str],
) -> Result<(Vec<Step>, &'a Node), &'static str> {
    if path.is_empty() || path.len() > MAX_SCHEMA_DEPTH {
        return Err("invalid predicate field path length");
    }
    let mut node = record.ok_or("predicate path crosses a non-struct field")?;
    let mut steps = Vec::with_capacity(path.len());
    for segment in path {
        let Node::Struct {
            fields,
            lookup,
            union: None,
            ..
        } = node
        else {
            return Err("predicate paths may traverse only structs");
        };
        let index = *lookup.get(*segment).ok_or("unknown predicate field path")?;
        let field = &fields[index];
        debug_assert!(nested.is_some_and(|schema| schema.name(field.name_id) == *segment));
        if let Node::Nullable { storage, inner, .. } = field.node.as_ref()
            && !storage.is_empty()
            && !matches!(inner.as_ref(), Node::List { .. })
        {
            return Err("predicate operands require unencoded fields");
        }
        let (inner, nullable) = unwrap(&field.node);
        steps.push(Step {
            index,
            name: field.name_id,
            nullable,
        });
        node = inner;
    }
    Ok((steps, node))
}

fn reference(
    flat_field: &impl Fn(&str) -> Option<(usize, bool)>,
    nested: Option<&LogicalSchema>,
    record: Option<&Node>,
    path: &[&str],
) -> Result<Reference, &'static str> {
    if record.is_none() {
        let [name] = path else {
            return Err("flat predicate operands require one field name");
        };
        let (leaf, nullable) = flat_field(name).ok_or("unknown predicate field path")?;
        let name = u32::try_from(leaf).map_err(|_| "invalid predicate field index")?;
        return Ok(Reference {
            leaf,
            steps: vec![Step {
                index: leaf,
                name,
                nullable,
            }],
        });
    }
    let (steps, node) = resolve(nested, record, path)?;
    let Node::Scalar { index: leaf } = node else {
        return Err("predicate operands must be scalar fields");
    };
    Ok(Reference { leaf: *leaf, steps })
}

pub fn valid_id(id: &str) -> bool {
    (1..=64).contains(&id.len())
        && id
            .bytes()
            .enumerate()
            .all(|(i, b)| b == b'_' || b.is_ascii_alphabetic() || (i > 0 && b.is_ascii_digit()))
}

/// Canonical type information used to bind a comparison operand.
#[derive(Clone, Copy)]
pub struct OperandType<'a> {
    pub primitive: crate::ScalarType,
    pub exact: Option<crate::exact_layout::ExactLayout<'a>>,
    pub encoded: bool,
}

pub fn check_operand_types(
    left: OperandType<'_>,
    right: OperandType<'_>,
    op: u8,
) -> Result<(), &'static str> {
    use crate::{ScalarType::*, exact_layout::ExactKind::Interval};
    if left.encoded || right.encoded {
        return Err("predicate operands must be unencoded");
    }
    if left.primitive == Null || right.primitive == Null {
        return Err("Null does not support comparisons");
    }
    let ordered = match (left.exact, right.exact) {
        (Some(left), Some(right)) if left == right => !matches!(left.kind, Interval(_)),
        (None, None) if left.primitive == right.primitive => !matches!(
            left.primitive,
            Bool | Utf8
                | LargeUtf8
                | Utf8View
                | Binary
                | LargeBinary
                | BinaryView
                | FixedSizeBinary(_)
        ),
        _ => return Err("predicate operands require matching canonical scalar types"),
    };
    if op > 1 && !ordered {
        return Err("predicate operand type only supports equality");
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compile_and_evaluate_without_source_layout() {
        let plan = Plan::compile(
            None,
            |name| match name {
                "shipped" => Some((0, false)),
                "ordered" => Some((1, false)),
                _ => None,
            },
            |left, right, op| {
                assert_eq!((left, right, op), (0, 1, 3));
                Ok(())
            },
            vec![(
                "ship_limit",
                vec![],
                false,
                vec![(3, 0, vec!["shipped"], vec!["ordered"])],
            )],
        )
        .unwrap();
        let mut findings = Vec::new();
        plan.row()
            .evaluate(
                |op, _, _| Ok::<_, ()>(Truth::compare(Ordering::Greater, op)),
                |id, code| {
                    findings.push((plan.id(id), code));
                    Ok(())
                },
            )
            .unwrap();
        assert_eq!(findings, [("ship_limit", ErrorCode::PredicateFailed)]);
    }
}

/// Only valid canonical values appear in a comparison.
#[derive(Clone, Copy)]
pub enum ExactValue {
    Ticks(i64),
    Decimal(crate::DecimalCoefficient),
    Interval([i64; 3]),
}

impl From<crate::text_conversion::RichValue> for ExactValue {
    fn from(value: crate::text_conversion::RichValue) -> Self {
        use crate::text_conversion::RichValue;
        match value {
            RichValue::Date(value) => Self::Ticks(i64::from(value)),
            RichValue::Timestamp { ticks, .. } => Self::Ticks(ticks),
            RichValue::Decimal { coefficient, .. } => Self::Decimal(coefficient),
        }
    }
}

impl ExactValue {
    pub fn compare(self, other: Self) -> Option<Ordering> {
        match (self, other) {
            (Self::Ticks(a), Self::Ticks(b)) => Some(a.cmp(&b)),
            (Self::Decimal(a), Self::Decimal(b)) => Some(a.cmp(&b)),
            (Self::Interval(a), Self::Interval(b)) => Some(a.cmp(&b)),
            _ => None,
        }
    }
}

#[derive(Clone, Copy)]
pub enum Operand<T> {
    Unavailable,
    Null,
    Scalar(ScalarValue),
    Exact(ExactValue),
    Text(T),
}

impl<T> Operand<T> {
    pub fn map_text<U>(self, map: impl FnOnce(T) -> U) -> Operand<U> {
        match self {
            Self::Unavailable => Operand::Unavailable,
            Self::Null => Operand::Null,
            Self::Scalar(value) => Operand::Scalar(value),
            Self::Exact(value) => Operand::Exact(value),
            Self::Text(value) => Operand::Text(map(value)),
        }
    }

    pub fn scalar(finding: Option<ErrorCode>, value: ScalarValue) -> Self {
        if finding.is_some_and(representation_failure) {
            Self::Unavailable
        } else {
            Self::Scalar(value)
        }
    }

    pub fn as_ref(&self) -> Operand<&T> {
        match self {
            Self::Unavailable => Operand::Unavailable,
            Self::Null => Operand::Null,
            Self::Scalar(value) => Operand::Scalar(*value),
            Self::Exact(value) => Operand::Exact(*value),
            Self::Text(value) => Operand::Text(value),
        }
    }

    pub fn compare<E>(
        self,
        other: Self,
        operator: u8,
        text: impl FnOnce(T, T) -> Result<Ordering, E>,
    ) -> Result<Truth, E> {
        let ordering = match (self, other) {
            (Self::Unavailable, _) | (_, Self::Unavailable) => return Ok(Truth::Unavailable),
            (Self::Null, _) | (_, Self::Null) => return Ok(Truth::Unknown),
            (Self::Scalar(a), Self::Scalar(b)) => compare_scalar(a, b),
            (Self::Exact(a), Self::Exact(b)) => a.compare(b),
            (Self::Text(a), Self::Text(b)) => Some(text(a, b)?),
            _ => None,
        };
        Ok(ordering.map_or(Truth::Unavailable, |order| Truth::compare(order, operator)))
    }
}
