//! Prepared scalar schema independent of physical input storage.
use std::collections::{HashMap, HashSet};

use crate::{
    BoundedText, ErrorCode, ScalarType,
    numeric::{
        Bound, BoundValue, FieldRules, ScalarValue, bound_as_float, check_bool, check_float,
        check_integer, check_signed, float_is_multiple,
    },
    scalar_rules::{RULE_SCHEMA_BYTES, ScalarRuleDeclaration, ScalarRules},
};

/// Physical storage declaration with no dependency on an Arrow implementation.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum Storage {
    #[default]
    Flat,
    Dictionary(ScalarType),
    RunEnd(ScalarType),
}

impl Storage {
    pub fn validate(self, primitive: ScalarType) -> Result<(), &'static str> {
        use ScalarType::*;
        match self {
            Self::Flat
            | Self::Dictionary(Int8 | Int16 | Int32 | Int64 | UInt8 | UInt16 | UInt32 | UInt64)
            | Self::RunEnd(Int16 | Int32 | Int64) => {}
            Self::Dictionary(_) => return Err("dictionary keys require an integer type"),
            Self::RunEnd(_) => return Err("run ends require Int16, Int32 or Int64"),
        }
        if (primitive.is_variable() || primitive.arrow_only()) && self != Self::Flat {
            return Err("variable-width value types require flat Arrow storage");
        }
        Ok(())
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct FieldSpec<P = ScalarType> {
    pub name: String,
    pub primitive: P,
    pub nullable: bool,
    pub lower: Option<Bound>,
    pub upper: Option<Bound>,
    pub rules: FieldRules,
}

/// A field and its rules after schema compilation.
pub struct CompiledField<'a, P = ScalarType, R = ScalarRules>(&'a FieldSpec<P>, Option<&'a R>);

impl<P, R> Copy for CompiledField<'_, P, R> {}

impl<P, R> Clone for CompiledField<'_, P, R> {
    fn clone(&self) -> Self {
        *self
    }
}

impl<'a, P, R> CompiledField<'a, P, R> {
    pub fn spec(self) -> &'a FieldSpec<P> {
        self.0
    }

    pub fn scalar_rules(self) -> Option<&'a R> {
        self.1
    }
}

impl<P: Copy + Into<ScalarType>, R: AsRef<ScalarRules>> CompiledField<'_, P, R> {
    /// Check the scalar representation, numeric constraints and membership.
    pub fn check_scalar(self, value: ScalarValue) -> Option<ErrorCode> {
        check_scalar_without_membership(self.0, value).or_else(|| {
            self.1
                .and_then(|rules| rules.as_ref().check_scalar_membership(value))
        })
    }
}

/// Ordered fields and compiled scalar rules shared across adapters.
#[derive(Debug, Clone, PartialEq)]
pub struct ScalarSchema<P = ScalarType, R = ScalarRules> {
    fields: Vec<FieldSpec<P>>,
    lookup: Option<HashMap<String, usize>>,
    scalar_rules: Vec<Option<R>>,
    max_pattern_states: usize,
    max_staging_bytes: usize,
    prepared_scalar_bytes: usize,
}

impl AsRef<ScalarRules> for ScalarRules {
    fn as_ref(&self) -> &ScalarRules {
        self
    }
}

impl AsMut<ScalarRules> for ScalarRules {
    fn as_mut(&mut self) -> &mut ScalarRules {
        self
    }
}

impl ScalarSchema {
    pub fn compile(
        fields: Vec<FieldSpec>,
        declarations: Vec<Option<ScalarRuleDeclaration>>,
    ) -> Result<Self, String> {
        Self::prepare(fields, declarations)
    }
}

impl<P: Copy + Into<ScalarType>, R: From<ScalarRules> + AsMut<ScalarRules>> ScalarSchema<P, R> {
    /// Validate exact rule slots and compute the retained scalar rule budget.
    #[doc(hidden)]
    pub fn exact_rule_bytes<T>(
        &self,
        rules: &Vec<Option<Box<T>>>,
        encoded: impl Fn(usize) -> bool,
        heap_bytes: impl Fn(&T) -> usize,
    ) -> Result<usize, &'static str> {
        if rules.len() != self.fields.len() {
            return Err("exact rule count must match declared field count");
        }
        let mut retained = rules
            .capacity()
            .checked_mul(size_of::<Option<Box<T>>>())
            .and_then(|bytes| self.prepared_scalar_bytes.checked_add(bytes))
            .ok_or("exact rule table size overflow")?;
        for (index, rule) in rules.iter().enumerate() {
            let Some(rule) = rule else { continue };
            let field = &self.fields[index];
            if field.primitive.into() != ScalarType::Int32
                || field.lower.is_some()
                || field.upper.is_some()
                || field.rules != FieldRules::default()
                || self.scalar_rules(index).is_some()
                || encoded(index)
            {
                return Err("exact scalar requires an unencoded, reserved field slot");
            }
            retained = retained
                .checked_add(size_of::<T>())
                .and_then(|bytes| bytes.checked_add(heap_bytes(rule)))
                .filter(|&bytes| bytes <= RULE_SCHEMA_BYTES)
                .ok_or("prepared rules exceed the schema size limit")?;
        }
        Ok(retained)
    }

    pub fn prepare(
        mut fields: Vec<FieldSpec<P>>,
        declarations: Vec<Option<ScalarRuleDeclaration>>,
    ) -> Result<Self, String> {
        check_field_count(fields.len())?;
        if !declarations.is_empty() && declarations.len() != fields.len() {
            return Err("scalar rule count must match declared field count".into());
        }
        let input_bytes =
            ScalarRuleDeclaration::table_bytes(declarations.capacity()).and_then(|table| {
                declarations
                    .iter()
                    .flatten()
                    .try_fold(table, |total, rule| {
                        total.checked_add(rule.input_heap_bytes()?)
                    })
            });
        if input_bytes.is_none_or(|bytes| bytes > RULE_SCHEMA_BYTES) {
            return Err("scalar rule declarations exceed the schema size limit".into());
        }
        let mut names = HashSet::with_capacity(fields.len());
        for field in &fields {
            if field.name.is_empty() {
                return Err("field names must not be empty".into());
            }
            if !names.insert(field.name.as_str()) {
                let name = BoundedText::<256>::new(&field.name);
                return Err(format!("duplicate field name: {}", name.as_str()));
            }
        }
        for field in &mut fields {
            let ty = field.primitive.into();
            if matches!(ty, ScalarType::FixedSizeBinary(width) if width < 0) {
                return Err("fixed binary width must be nonnegative".into());
            }
            if ty.is_variable() || ty == ScalarType::Null {
                if field.lower.is_some()
                    || field.upper.is_some()
                    || field.rules != FieldRules::default()
                {
                    return Err("variable-width fields do not support numeric rules".into());
                }
            } else {
                validate_bounds(field)?;
                validate_rules(field)?;
            }
        }
        let mut scalar_rules = Vec::new();
        let mut max_pattern_states = 0;
        let mut max_staging_bytes = 0;
        let mut prepared_scalar_bytes = 0;
        if declarations.iter().any(Option::is_some) {
            let entry_bytes = std::mem::size_of::<Option<R>>();
            fields
                .len()
                .checked_mul(entry_bytes)
                .filter(|&n| n <= RULE_SCHEMA_BYTES)
                .ok_or("prepared scalar rules exceed the schema size limit")?;
            scalar_rules
                .try_reserve_exact(fields.len())
                .map_err(|_| "could not reserve compiled scalar rules")?;
            // The vector's actual capacity is the retained field-table size.
            let mut retained = entry_bytes
                .checked_mul(scalar_rules.capacity())
                .filter(|&n| n <= RULE_SCHEMA_BYTES)
                .ok_or("prepared scalar rules exceed the schema size limit")?;
            for (declaration, field) in declarations.into_iter().zip(&fields) {
                let rule = declaration
                    .map(|rule| ScalarRules::compile(rule, field.primitive.into()))
                    .transpose()?;
                if let Some(rules) = &rule {
                    retained = retained
                        .checked_add(rules.retained_bytes())
                        .filter(|&n| n <= RULE_SCHEMA_BYTES)
                        .ok_or("prepared scalar rules exceed the schema size limit")?;
                    max_pattern_states = max_pattern_states.max(rules.pattern_states());
                    max_staging_bytes = max_staging_bytes.max(rules.staging_bytes());
                }
                scalar_rules.push(rule.map(R::from));
            }
            for rules in scalar_rules.iter_mut().flatten() {
                rules.as_mut().accelerate_pattern(&mut retained);
            }
            prepared_scalar_bytes = retained;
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
        Ok(Self {
            fields,
            lookup,
            scalar_rules,
            max_pattern_states,
            max_staging_bytes,
            prepared_scalar_bytes,
        })
    }
}

impl<P, R> ScalarSchema<P, R> {
    pub fn fields(&self) -> &[FieldSpec<P>] {
        &self.fields
    }

    pub fn field(&self, index: usize) -> Option<CompiledField<'_, P, R>> {
        self.fields
            .get(index)
            .map(|field| CompiledField(field, self.scalar_rules(index)))
    }

    pub fn compiled_fields(&self) -> impl Iterator<Item = CompiledField<'_, P, R>> {
        self.fields
            .iter()
            .enumerate()
            .map(|(index, field)| CompiledField(field, self.scalar_rules(index)))
    }

    pub fn scalar_rules(&self, index: usize) -> Option<&R> {
        self.scalar_rules.get(index).and_then(Option::as_ref)
    }

    pub fn max_pattern_states(&self) -> usize {
        self.max_pattern_states
    }

    pub fn max_staging_bytes(&self) -> usize {
        self.max_staging_bytes
    }

    pub fn prepared_scalar_bytes(&self) -> usize {
        self.prepared_scalar_bytes
    }

    pub fn field_index(&self, name: &str) -> Option<usize> {
        match &self.lookup {
            Some(index) => index.get(name).copied(),
            None => self.fields.iter().position(|field| field.name == name),
        }
    }
}

pub fn check_field_count(fields: usize) -> Result<(), String> {
    if fields == 0 {
        return Err("a ValidationModel must declare at least one supported field".into());
    }
    if fields > u32::MAX as usize {
        return Err("schema has more fields than the supported u32 index domain".into());
    }
    Ok(())
}

fn checked_operand(primitive: ScalarType, value: BoundValue) -> Option<BoundValue> {
    let representable = match (primitive, value) {
        (ScalarType::UInt8, BoundValue::Integer(v)) => u8::try_from(v).is_ok(),
        (ScalarType::UInt16, BoundValue::Integer(v)) => u16::try_from(v).is_ok(),
        (ScalarType::UInt32, BoundValue::Integer(v)) => u32::try_from(v).is_ok(),
        (ScalarType::UInt64, BoundValue::Integer(_)) => true,
        (ScalarType::Int8, BoundValue::Signed(v)) => i8::try_from(v).is_ok(),
        (ScalarType::Int16, BoundValue::Signed(v)) => i16::try_from(v).is_ok(),
        (ScalarType::Int32, BoundValue::Signed(v)) => i32::try_from(v).is_ok(),
        (ScalarType::Int64, BoundValue::Signed(_)) => true,
        (ScalarType::Float16, v) if !matches!(v, BoundValue::Boolean(_)) => {
            let v = bound_as_float(v);
            v.is_finite() && half::f16::from_f64(v).to_f64() == v
        }
        (ScalarType::Float32, BoundValue::Float(v)) => v.is_finite() && (v as f32) as f64 == v,
        (ScalarType::Float32, BoundValue::Integer(v)) => (v as f32) as u128 == v as u128,
        (ScalarType::Float32, BoundValue::Signed(v)) => (v as f32) as i128 == v as i128,
        (ScalarType::Float64, BoundValue::Float(v)) => v.is_finite(),
        (ScalarType::Float64, BoundValue::Integer(v)) => (v as f64) as u128 == v as u128,
        (ScalarType::Float64, BoundValue::Signed(v)) => (v as f64) as i128 == v as i128,
        (ScalarType::Bool, BoundValue::Boolean(_)) => true,
        _ => false,
    };
    representable.then(|| match primitive {
        ScalarType::Float16 | ScalarType::Float32 | ScalarType::Float64 => {
            BoundValue::Float(bound_as_float(value))
        }
        _ => value,
    })
}

fn validate_rules(field: &mut FieldSpec<impl Copy + Into<ScalarType>>) -> Result<(), String> {
    for value in [
        &mut field.rules.equal,
        &mut field.rules.not_equal,
        &mut field.rules.multiple_of,
    ]
    .into_iter()
    .flatten()
    {
        *value = checked_operand(field.primitive.into(), *value).ok_or_else(|| {
            format!(
                "constraint value is not representable for field '{}'",
                field.name
            )
        })?;
    }
    if field.primitive.into() == ScalarType::Bool && field.rules.multiple_of.is_some() {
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

fn validate_bounds(field: &mut FieldSpec<impl Copy + Into<ScalarType>>) -> Result<(), String> {
    for bound in [&mut field.lower, &mut field.upper].into_iter().flatten() {
        if field.primitive.into() == ScalarType::Bool {
            return Err(format!(
                "Bool field '{}' cannot have numeric bounds",
                field.name
            ));
        }
        bound.value = checked_operand(field.primitive.into(), bound.value)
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
fn effective_range(
    field: &FieldSpec<impl Copy + Into<ScalarType>>,
) -> Option<(BoundValue, BoundValue)> {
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
    match field.primitive.into() {
        ScalarType::UInt8 => integer_range!(u8, Integer),
        ScalarType::UInt16 => integer_range!(u16, Integer),
        ScalarType::UInt32 => integer_range!(u32, Integer),
        ScalarType::UInt64 => integer_range!(u64, Integer),
        ScalarType::Int8 => integer_range!(i8, Signed),
        ScalarType::Int16 => integer_range!(i16, Signed),
        ScalarType::Int32 => integer_range!(i32, Signed),
        ScalarType::Int64 => integer_range!(i64, Signed),
        ScalarType::Float16 => {
            let endpoint = |bound: Bound, lower: bool| {
                let v = bound_as_float(bound.value);
                if bound.inclusive {
                    return v;
                }
                // Finite binary16 magnitudes are ordered by their bit pattern.
                let bits = half::f16::from_f64(v).to_bits();
                let next = if v == 0.0 {
                    if lower { 1 } else { 0x8001 }
                } else if lower == (v > 0.0) {
                    bits + 1
                } else {
                    bits - 1
                };
                half::f16::from_bits(next).to_f64()
            };
            let lo = field.lower.map_or(-65504., |b| endpoint(b, true));
            let hi = field.upper.map_or(65504., |b| endpoint(b, false));
            (lo <= hi).then_some((BoundValue::Float(lo), BoundValue::Float(hi)))
        }
        ScalarType::Float32 => float_range!(f32),
        ScalarType::Float64 => float_range!(f64),
        ScalarType::Bool if field.lower.is_none() && field.upper.is_none() => {
            Some((BoundValue::Boolean(false), BoundValue::Boolean(true)))
        }
        _ => None,
    }
}

/// Fast path for a caller that has already established there is no membership rule.
#[doc(hidden)]
#[inline]
pub fn check_scalar_without_membership(
    field: &FieldSpec<impl Copy + Into<ScalarType>>,
    value: ScalarValue,
) -> Option<ErrorCode> {
    match (field.primitive.into(), value) {
        (ScalarType::UInt8, ScalarValue::Unsigned(value)) if value <= u8::MAX as u64 => {
            check_integer(value, field.lower, field.upper, field.rules)
        }
        (ScalarType::UInt16, ScalarValue::Unsigned(value)) if value <= u16::MAX as u64 => {
            check_integer(value, field.lower, field.upper, field.rules)
        }
        (ScalarType::UInt32, ScalarValue::Unsigned(value)) if value <= u32::MAX as u64 => {
            check_integer(value, field.lower, field.upper, field.rules)
        }
        (ScalarType::UInt64, ScalarValue::Unsigned(value)) => {
            check_integer(value, field.lower, field.upper, field.rules)
        }
        (ScalarType::Int8, ScalarValue::Signed(value)) if i8::try_from(value).is_ok() => {
            check_signed(value, field.lower, field.upper, field.rules)
        }
        (ScalarType::Int16, ScalarValue::Signed(value)) if i16::try_from(value).is_ok() => {
            check_signed(value, field.lower, field.upper, field.rules)
        }
        (ScalarType::Int32, ScalarValue::Signed(value)) if i32::try_from(value).is_ok() => {
            check_signed(value, field.lower, field.upper, field.rules)
        }
        (ScalarType::Int64, ScalarValue::Signed(value)) => {
            check_signed(value, field.lower, field.upper, field.rules)
        }
        (ScalarType::Float32, ScalarValue::Float(value)) => {
            if !value.is_finite() {
                Some(ErrorCode::NonFinite)
            } else if value.abs() > f32::MAX as f64 {
                Some(ErrorCode::OutOfRange)
            } else {
                let narrowed = value as f32;
                if narrowed as f64 != value
                    || (value == 0.0 && narrowed.is_sign_negative() != value.is_sign_negative())
                {
                    Some(ErrorCode::PrecisionLoss)
                } else {
                    check_float(value, field.lower, field.upper, field.rules)
                }
            }
        }
        (ScalarType::Float16, ScalarValue::Float(value)) => {
            if !value.is_finite() {
                Some(ErrorCode::NonFinite)
            } else if value.abs() > half::f16::MAX.to_f64() {
                Some(ErrorCode::OutOfRange)
            } else if half::f16::from_f64(value).to_f64().to_bits() != value.to_bits() {
                Some(ErrorCode::PrecisionLoss)
            } else {
                check_float(value, field.lower, field.upper, field.rules)
            }
        }
        (ScalarType::Float64, ScalarValue::Float(value)) => {
            check_float(value, field.lower, field.upper, field.rules)
        }
        (ScalarType::Bool, ScalarValue::Boolean(value)) => check_bool(value, field.rules),
        (ScalarType::UInt8 | ScalarType::UInt16 | ScalarType::UInt32, ScalarValue::Unsigned(_))
        | (ScalarType::Int8 | ScalarType::Int16 | ScalarType::Int32, ScalarValue::Signed(_)) => {
            Some(ErrorCode::OutOfRange)
        }
        _ => Some(ErrorCode::TypeMismatch),
    }
}
