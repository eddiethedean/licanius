//! Schema declarations and checked preparation of fixed-width rules.
use arrow_schema::{DataType, Schema};
use std::collections::{HashMap, HashSet};
use std::sync::Arc;

use crate::ErrorCode;
use crate::numeric::{PreparedRule, ScalarValue, bound_as_float, check_scalar, float_is_multiple};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PrimitiveType {
    UInt8,
    UInt16,
    UInt32,
    UInt64,
    Int8,
    Int16,
    Int32,
    Int64,
    Float32,
    Float64,
    Bool,
}

impl PrimitiveType {
    pub fn parse(value: &str) -> Result<Self, String> {
        match value {
            "UInt8" => Ok(Self::UInt8),
            "UInt16" => Ok(Self::UInt16),
            "UInt32" => Ok(Self::UInt32),
            "UInt64" => Ok(Self::UInt64),
            "Int8" => Ok(Self::Int8),
            "Int16" => Ok(Self::Int16),
            "Int32" => Ok(Self::Int32),
            "Int64" => Ok(Self::Int64),
            "Float32" => Ok(Self::Float32),
            "Float64" => Ok(Self::Float64),
            "Bool" => Ok(Self::Bool),
            _ => Err(format!("unsupported fixed-width primitive type: {value}")),
        }
    }

    pub fn arrow_type(self) -> DataType {
        match self {
            Self::UInt8 => DataType::UInt8,
            Self::UInt16 => DataType::UInt16,
            Self::UInt32 => DataType::UInt32,
            Self::UInt64 => DataType::UInt64,
            Self::Int8 => DataType::Int8,
            Self::Int16 => DataType::Int16,
            Self::Int32 => DataType::Int32,
            Self::Int64 => DataType::Int64,
            Self::Float32 => DataType::Float32,
            Self::Float64 => DataType::Float64,
            Self::Bool => DataType::Boolean,
        }
    }
}

/// Physical Arrow storage for a field. Its constraints always use the scalar type.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub enum ArrowStorage {
    #[default]
    Flat,
    Dictionary(PrimitiveType),
    RunEndEncoded(PrimitiveType),
}

impl ArrowStorage {
    fn validate(self) -> Result<(), String> {
        use PrimitiveType::*;
        match self {
            Self::Flat
            | Self::Dictionary(Int8 | Int16 | Int32 | Int64 | UInt8 | UInt16 | UInt32 | UInt64)
            | Self::RunEndEncoded(Int16 | Int32 | Int64) => Ok(()),
            Self::Dictionary(_) => Err("dictionary keys require an integer type".into()),
            Self::RunEndEncoded(_) => Err("run ends require Int16, Int32 or Int64".into()),
        }
    }

    pub(crate) fn data_type(self, primitive: PrimitiveType) -> DataType {
        use arrow_schema::Field;
        let value = primitive.arrow_type();
        match self {
            Self::Flat => value,
            Self::Dictionary(key) => DataType::Dictionary(key.arrow_type().into(), value.into()),
            Self::RunEndEncoded(end) => DataType::RunEndEncoded(
                Field::new("run_ends", end.arrow_type(), false).into(),
                Field::new("values", value, true).into(),
            ),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum BoundValue {
    Integer(u64),
    Signed(i64),
    Float(f64),
    Boolean(bool),
}

#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct FieldRules {
    pub equal: Option<BoundValue>,
    pub not_equal: Option<BoundValue>,
    pub multiple_of: Option<BoundValue>,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Bound {
    pub value: BoundValue,
    pub inclusive: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct FieldSpec {
    pub name: String,
    pub primitive: PrimitiveType,
    pub nullable: bool,
    pub lower: Option<Bound>,
    pub upper: Option<Bound>,
    pub rules: FieldRules,
}

/// A field whose constraints have been checked by schema compilation.
#[derive(Clone, Copy)]
pub struct CompiledField<'a>(&'a FieldSpec);

impl<'a> CompiledField<'a> {
    pub fn spec(self) -> &'a FieldSpec {
        self.0
    }

    pub fn check_scalar(self, value: ScalarValue) -> Option<ErrorCode> {
        check_scalar(self.0, value)
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct CompiledSchema {
    fields: Vec<FieldSpec>,
    storage: Vec<ArrowStorage>,
    has_dictionary: bool,
    lookup: Option<HashMap<String, usize>>,
    prepared_rules: Vec<PreparedRule>,
}

impl CompiledSchema {
    pub fn new(fields: Vec<FieldSpec>) -> Result<Self, String> {
        Self::with_arrow_storage(fields, Vec::new())
    }

    /// An empty storage vector declares flat storage for every field.
    pub fn with_arrow_storage(
        mut fields: Vec<FieldSpec>,
        mut storage: Vec<ArrowStorage>,
    ) -> Result<Self, String> {
        if fields.is_empty() {
            return Err("a ValidationModel must declare at least one supported field".into());
        }
        if fields.len() > u32::MAX as usize {
            return Err("schema has more fields than the supported u32 index domain".into());
        }
        if !storage.is_empty() && storage.len() != fields.len() {
            return Err("Arrow storage count must match declared field count".into());
        }
        for layout in &storage {
            layout.validate()?;
        }
        let has_dictionary = storage
            .iter()
            .any(|s| matches!(s, ArrowStorage::Dictionary(_)));
        if storage.iter().all(|s| *s == ArrowStorage::Flat) {
            storage = Vec::new();
        }
        let mut names = HashSet::with_capacity(fields.len());
        for field in &fields {
            if field.name.is_empty() {
                return Err("field names must not be empty".into());
            }
            if !names.insert(field.name.as_str()) {
                return Err(format!("duplicate field name: {}", field.name));
            }
        }
        for field in &mut fields {
            validate_bounds(field)?;
            validate_rules(field)?;
        }
        let lookup = if fields.len() > 8 {
            let mut index = HashMap::new();
            index
                .try_reserve(fields.len())
                .map_err(|_| "could not reserve compiled field lookup".to_string())?;
            for (position, field) in fields.iter().enumerate() {
                // Schema-owned names only; hash lookups borrow source UTF-8.
                index.insert(field.name.clone(), position);
            }
            Some(index)
        } else {
            None
        };
        let mut prepared_rules = Vec::new();
        prepared_rules
            .try_reserve_exact(fields.len())
            .map_err(|_| "could not reserve compiled Arrow rules".to_string())?;
        prepared_rules.extend(fields.iter().map(PreparedRule::compile));
        Ok(Self {
            fields,
            storage,
            has_dictionary,
            lookup,
            prepared_rules,
        })
    }

    pub fn fields(&self) -> &[FieldSpec] {
        &self.fields
    }

    pub fn arrow_storage(&self, index: usize) -> ArrowStorage {
        self.storage.get(index).copied().unwrap_or_default()
    }

    pub fn has_dictionary(&self) -> bool {
        self.has_dictionary
    }

    pub fn field(&self, index: usize) -> Option<CompiledField<'_>> {
        self.fields.get(index).map(CompiledField)
    }

    pub fn compiled_fields(&self) -> impl Iterator<Item = CompiledField<'_>> {
        self.fields.iter().map(CompiledField)
    }

    pub fn prepared_rules(&self) -> &[PreparedRule] {
        &self.prepared_rules
    }

    pub fn field_index(&self, name: &str) -> Option<usize> {
        match &self.lookup {
            Some(index) => index.get(name).copied(),
            None => self.fields.iter().position(|field| field.name == name),
        }
    }

    pub fn arrow_schema(&self) -> Arc<Schema> {
        Arc::new(Schema::new(
            self.fields
                .iter()
                .enumerate()
                .map(|(index, field)| {
                    arrow_schema::Field::new(
                        &field.name,
                        self.arrow_storage(index).data_type(field.primitive),
                        field.nullable,
                    )
                })
                .collect::<Vec<_>>(),
        ))
    }
}

fn checked_operand(primitive: PrimitiveType, value: BoundValue) -> Option<BoundValue> {
    let representable = match (primitive, value) {
        (PrimitiveType::UInt8, BoundValue::Integer(v)) => u8::try_from(v).is_ok(),
        (PrimitiveType::UInt16, BoundValue::Integer(v)) => u16::try_from(v).is_ok(),
        (PrimitiveType::UInt32, BoundValue::Integer(v)) => u32::try_from(v).is_ok(),
        (PrimitiveType::UInt64, BoundValue::Integer(_)) => true,
        (PrimitiveType::Int8, BoundValue::Signed(v)) => i8::try_from(v).is_ok(),
        (PrimitiveType::Int16, BoundValue::Signed(v)) => i16::try_from(v).is_ok(),
        (PrimitiveType::Int32, BoundValue::Signed(v)) => i32::try_from(v).is_ok(),
        (PrimitiveType::Int64, BoundValue::Signed(_)) => true,
        (PrimitiveType::Float32, BoundValue::Float(v)) => v.is_finite() && (v as f32) as f64 == v,
        (PrimitiveType::Float32, BoundValue::Integer(v)) => (v as f32) as u128 == v as u128,
        (PrimitiveType::Float32, BoundValue::Signed(v)) => (v as f32) as i128 == v as i128,
        (PrimitiveType::Float64, BoundValue::Float(v)) => v.is_finite(),
        (PrimitiveType::Float64, BoundValue::Integer(v)) => (v as f64) as u128 == v as u128,
        (PrimitiveType::Float64, BoundValue::Signed(v)) => (v as f64) as i128 == v as i128,
        (PrimitiveType::Bool, BoundValue::Boolean(_)) => true,
        _ => false,
    };
    representable.then(|| match primitive {
        PrimitiveType::Float32 | PrimitiveType::Float64 => BoundValue::Float(bound_as_float(value)),
        _ => value,
    })
}

fn validate_rules(field: &mut FieldSpec) -> Result<(), String> {
    for value in [
        &mut field.rules.equal,
        &mut field.rules.not_equal,
        &mut field.rules.multiple_of,
    ]
    .into_iter()
    .flatten()
    {
        *value = checked_operand(field.primitive, *value).ok_or_else(|| {
            format!(
                "constraint value is not representable for field '{}'",
                field.name
            )
        })?;
    }
    if field.primitive == PrimitiveType::Bool && field.rules.multiple_of.is_some() {
        return Err(format!(
            "Bool field '{}' does not support MultipleOf",
            field.name
        ));
    }
    if let Some(divisor) = field.rules.multiple_of {
        let positive = match divisor {
            BoundValue::Integer(v) => v > 0,
            BoundValue::Signed(v) => v > 0,
            BoundValue::Float(v) => v.is_finite() && v > 0.0,
            BoundValue::Boolean(_) => false,
        };
        if !positive {
            return Err(format!(
                "MultipleOf for field '{}' must be strictly positive",
                field.name
            ));
        }
    }
    if let (Some(equal), Some(not_equal)) = (field.rules.equal, field.rules.not_equal)
        && equal == not_equal
    {
        return Err(format!("Eq and Ne conflict for field '{}'", field.name));
    }
    if let Some(equal) = field.rules.equal {
        if field
            .lower
            .is_some_and(|bound| !value_satisfies_bound(equal, bound, true))
            || field
                .upper
                .is_some_and(|bound| !value_satisfies_bound(equal, bound, false))
        {
            return Err(format!(
                "Eq for field '{}' conflicts with its bounds",
                field.name
            ));
        }
        if field
            .rules
            .multiple_of
            .is_some_and(|divisor| !value_is_multiple(equal, divisor))
        {
            return Err(format!(
                "Eq for field '{}' conflicts with MultipleOf",
                field.name
            ));
        }
    }
    // Singleton detection must use the effective representable interval, not
    // merely equal declared endpoints (exclusive adjacent bounds can also
    // select exactly one representable value).
    if let Some((first, last)) = effective_range(field)
        && bound_values_equal(first, last)
    {
        if field
            .rules
            .not_equal
            .is_some_and(|value| bound_values_equal(first, value))
        {
            return Err(format!(
                "bounds and Ne admit no value for field '{}'",
                field.name
            ));
        }
        if field
            .rules
            .multiple_of
            .is_some_and(|divisor| !value_is_multiple(first, divisor))
        {
            return Err(format!(
                "bounds and MultipleOf admit no value for field '{}'",
                field.name
            ));
        }
    }
    Ok(())
}

fn bound_values_equal(left: BoundValue, right: BoundValue) -> bool {
    match (left, right) {
        (BoundValue::Integer(a), BoundValue::Integer(b)) => a == b,
        (BoundValue::Signed(a), BoundValue::Signed(b)) => a == b,
        (BoundValue::Float(a), BoundValue::Float(b)) => a == b,
        (BoundValue::Boolean(a), BoundValue::Boolean(b)) => a == b,
        _ => false,
    }
}

fn value_satisfies_bound(value: BoundValue, bound: Bound, lower: bool) -> bool {
    let ordering = match (value, bound.value) {
        (BoundValue::Integer(a), BoundValue::Integer(b)) => a.cmp(&b),
        (BoundValue::Signed(a), BoundValue::Signed(b)) => a.cmp(&b),
        (BoundValue::Float(a), BoundValue::Float(b)) => {
            a.partial_cmp(&b).expect("validated finite rule values")
        }
        (BoundValue::Boolean(a), BoundValue::Boolean(b)) => a.cmp(&b),
        _ => return false,
    };
    if lower {
        ordering.is_gt() || (ordering.is_eq() && bound.inclusive)
    } else {
        ordering.is_lt() || (ordering.is_eq() && bound.inclusive)
    }
}

fn value_is_multiple(value: BoundValue, divisor: BoundValue) -> bool {
    match (value, divisor) {
        (BoundValue::Integer(value), BoundValue::Integer(divisor)) => value % divisor == 0,
        (BoundValue::Signed(value), BoundValue::Signed(divisor)) => value % divisor == 0,
        (BoundValue::Float(value), BoundValue::Float(divisor)) => float_is_multiple(value, divisor),
        _ => false,
    }
}

fn validate_bounds(field: &mut FieldSpec) -> Result<(), String> {
    for bound in [&mut field.lower, &mut field.upper].into_iter().flatten() {
        if field.primitive == PrimitiveType::Bool {
            return Err(format!(
                "Bool field '{}' cannot have numeric bounds",
                field.name
            ));
        }
        bound.value = checked_operand(field.primitive, bound.value)
            .ok_or_else(|| format!("bound is not representable for field '{}'", field.name))?;
    }

    if effective_range(field).is_none() {
        return Err(format!(
            "bounds for field '{}' admit no representable value",
            field.name
        ));
    }
    Ok(())
}

/// Return the first and last representable values, including type limits.
/// Integer endpoint adjustment uses a wider signed domain, so no native-width
/// overflow occurs even at UInt64/Int64 extrema.
fn effective_range(field: &FieldSpec) -> Option<(BoundValue, BoundValue)> {
    macro_rules! integer_range {
        ($ty:ty, $variant:ident) => {{
            let first = match field.lower {
                None => <$ty>::MIN as i128,
                Some(Bound {
                    value: BoundValue::$variant(v),
                    inclusive,
                }) => v as i128 + i128::from(!inclusive),
                _ => return None,
            };
            let last = match field.upper {
                None => <$ty>::MAX as i128,
                Some(Bound {
                    value: BoundValue::$variant(v),
                    inclusive,
                }) => v as i128 - i128::from(!inclusive),
                _ => return None,
            };
            if first > last || first < <$ty>::MIN as i128 || last > <$ty>::MAX as i128 {
                None
            } else {
                Some((
                    BoundValue::$variant(first as _),
                    BoundValue::$variant(last as _),
                ))
            }
        }};
    }
    macro_rules! float_range {
        ($ty:ty) => {{
            let first = field.lower.map_or(<$ty>::MIN, |bound| {
                let value = bound_as_float(bound.value) as $ty;
                if bound.inclusive {
                    value
                } else {
                    value.next_up()
                }
            });
            let last = field.upper.map_or(<$ty>::MAX, |bound| {
                let value = bound_as_float(bound.value) as $ty;
                if bound.inclusive {
                    value
                } else {
                    value.next_down()
                }
            });
            if first.is_finite() && last.is_finite() && first <= last {
                Some((
                    BoundValue::Float(first as f64),
                    BoundValue::Float(last as f64),
                ))
            } else {
                None
            }
        }};
    }
    match field.primitive {
        PrimitiveType::UInt8 => integer_range!(u8, Integer),
        PrimitiveType::UInt16 => integer_range!(u16, Integer),
        PrimitiveType::UInt32 => integer_range!(u32, Integer),
        PrimitiveType::UInt64 => integer_range!(u64, Integer),
        PrimitiveType::Int8 => integer_range!(i8, Signed),
        PrimitiveType::Int16 => integer_range!(i16, Signed),
        PrimitiveType::Int32 => integer_range!(i32, Signed),
        PrimitiveType::Int64 => integer_range!(i64, Signed),
        PrimitiveType::Float32 => float_range!(f32),
        PrimitiveType::Float64 => float_range!(f64),
        PrimitiveType::Bool if field.lower.is_none() && field.upper.is_none() => {
            Some((BoundValue::Boolean(false), BoundValue::Boolean(true)))
        }
        PrimitiveType::Bool => None,
    }
}
