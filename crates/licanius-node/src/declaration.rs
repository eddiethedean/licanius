//! Lower artifact literals and rule declarations to the shared Rust compiler.
use licanius_core::{
    ArrowStorage, Bound, BoundValue, FieldSpec, LengthLimits, Member, PrimitiveType,
    ScalarRuleDeclaration, ScalarValue, StringFormat,
    exact::{ExactKind, ExactLayout, ExactRules, IntervalDeclaration, OrderedDeclaration},
};
use licanius_engine::DecimalCoefficient as I256;
use serde_json::{Map, Value};
use std::cmp::Ordering;

use crate::{
    error::{Result, schema},
    json::Budget,
};

pub type Object = Map<String, Value>;

pub fn object(value: &Value) -> Result<&Object> {
    value
        .as_object()
        .ok_or_else(|| schema("expected a contract object"))
}

pub fn keys(entry: &Object, required: &[&str], optional: &[&str]) -> Result<()> {
    if required.iter().any(|name| !entry.contains_key(*name))
        || entry
            .keys()
            .any(|name| !required.contains(&name.as_str()) && !optional.contains(&name.as_str()))
    {
        return Err(schema("unexpected or missing contract member"));
    }
    Ok(())
}

pub fn tag(entry: &Object) -> Result<&str> {
    entry
        .get("kind")
        .and_then(Value::as_str)
        .ok_or_else(|| schema("missing declaration tag"))
}

pub fn text(value: &Value) -> Result<&str> {
    value
        .as_str()
        .ok_or_else(|| schema("expected contract text"))
}

pub fn flag(value: &Value) -> Result<bool> {
    value
        .as_bool()
        .ok_or_else(|| schema("expected a contract boolean"))
}

pub fn array(value: &Value) -> Result<&[Value]> {
    value
        .as_array()
        .map(Vec::as_slice)
        .ok_or_else(|| schema("expected a contract array"))
}

pub fn integer(value: &Value) -> Result<&str> {
    let entry = object(value)?;
    keys(entry, &["kind", "value"], &[])?;
    let digits = text(&entry["value"])?;
    let magnitude = digits.strip_prefix('-').unwrap_or(digits);
    if digits.len() > 98
        || magnitude.is_empty()
        || !magnitude.bytes().all(|byte| byte.is_ascii_digit())
        || (magnitude.starts_with('0') && digits != "0")
    {
        return Err(schema("invalid canonical contract integer"));
    }
    let valid = match tag(entry)? {
        "i64" => digits.parse::<i64>().is_ok(),
        "u64" => digits.parse::<u64>().is_ok(),
        "integer" => wide_integer(digits).is_ok(),
        _ => false,
    };
    if !valid {
        return Err(schema("contract integer is outside its declared domain"));
    }
    Ok(digits)
}

pub fn narrow<T: std::str::FromStr>(value: &Value) -> Result<T> {
    integer(value)?
        .parse()
        .map_err(|_| schema("integer is outside the required domain"))
}

pub fn wide_integer(digits: &str) -> Result<[u8; 40]> {
    let negative = digits.starts_with('-');
    let mut bytes = [0u8; 40];
    for digit in digits.trim_start_matches('-').bytes() {
        let mut carry = u16::from(digit - b'0');
        for byte in &mut bytes {
            carry += u16::from(*byte) * 10;
            *byte = carry as u8;
            carry >>= 8;
        }
        if carry != 0 {
            return Err(schema("integer exceeds the 320-bit domain"));
        }
    }
    if bytes[39] >= 128 && (!negative || bytes[39] != 128 || bytes[..39].iter().any(|b| *b != 0)) {
        return Err(schema("integer exceeds the signed 320-bit domain"));
    }
    if negative {
        let mut carry = 1;
        for byte in &mut bytes {
            carry += u16::from(!*byte);
            *byte = carry as u8;
            carry >>= 8;
        }
    }
    Ok(bytes)
}

pub fn primitive(name: &str) -> Result<PrimitiveType> {
    use PrimitiveType::*;
    Ok(match name {
        "int8" => Int8,
        "int16" => Int16,
        "int32" => Int32,
        "int64" => Int64,
        "uint8" => UInt8,
        "uint16" => UInt16,
        "uint32" => UInt32,
        "uint64" => UInt64,
        "float16" => Float16,
        "null" => Null,
        "binaryview" => BinaryView,
        "utf8view" => Utf8View,
        "float32" => Float32,
        "float64" => Float64,
        "bool" => Bool,
        "utf8" => Utf8,
        "largeutf8" => LargeUtf8,
        "binary" => Binary,
        "largebinary" => LargeBinary,
        _ => return Err(schema("unknown portable scalar type")),
    })
}

pub fn exact_format(entry: &Object) -> Result<Option<String>> {
    let kind = tag(entry)?;
    let format = match kind {
        "date32" | "date64" => {
            keys(entry, &["kind"], &["annotation"])?;
            if let Some(annotation) = entry.get("annotation")
                && (annotation.as_str() != Some("date") || kind != "date32")
            {
                return Err(schema("incompatible annotation label"));
            }
            if kind == "date32" { "tdD" } else { "tdm" }.to_owned()
        }
        "yearmonthinterval" | "daytimeinterval" | "monthdaynanointerval" => {
            keys(entry, &["kind"], &[])?;
            match kind {
                "yearmonthinterval" => "tiM",
                "daytimeinterval" => "tiD",
                _ => "tin",
            }
            .to_owned()
        }
        "decimal32" | "decimal64" | "decimal128" | "decimal256" => {
            keys(entry, &["kind", "precision", "scale"], &[])?;
            let precision: u8 = narrow(&entry["precision"])?;
            let scale: i32 = narrow(&entry["scale"])?;
            format!("d:{precision},{scale},{}", &kind[7..])
        }
        "time32" | "time64" | "timestamp" | "duration" => {
            let all = ["kind", "unit", "timezone"];
            keys(entry, &all[..if kind == "timestamp" { 3 } else { 2 }], &[])?;
            let unit = match text(&entry["unit"])? {
                "s" => 's',
                "ms" => 'm',
                "us" => 'u',
                "ns" => 'n',
                _ => return Err(schema("invalid temporal unit")),
            };
            match kind {
                "time32" if matches!(unit, 's' | 'm') => format!("tt{unit}"),
                "time64" if matches!(unit, 'u' | 'n') => format!("tt{unit}"),
                "duration" => format!("tD{unit}"),
                "timestamp" => {
                    let zone = if entry["timezone"].is_null() {
                        ""
                    } else {
                        let name = text(&entry["timezone"])?;
                        if name.is_empty() || name.contains('\0') {
                            return Err(schema("invalid timezone label"));
                        }
                        name
                    };
                    format!("ts{unit}:{zone}")
                }
                _ => return Err(schema("invalid time unit for the physical width")),
            }
        }
        _ => return Ok(None),
    };
    Ok(Some(format))
}

fn hex_digits(value: &str) -> bool {
    value
        .bytes()
        .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
}

fn number(value: &Value, ty: PrimitiveType) -> Result<BoundValue> {
    use PrimitiveType::*;
    if ty == Bool {
        return flag(value).map(BoundValue::Boolean);
    }
    if matches!(ty, Float16 | Float32 | Float64) {
        let entry = object(value)?;
        keys(entry, &["kind", "value"], &[])?;
        let bits = text(&entry["value"])?;
        if ty == Float16 && tag(entry)? != "f16" {
            return Err(schema("expected f16 literal"));
        }
        let result = match tag(entry)? {
            "f16" if ty == Float16 && bits.len() == 4 && hex_digits(bits) => {
                half::f16::from_bits(u16::from_str_radix(bits, 16).unwrap()).to_f64()
            }
            "f32" if bits.len() == 8 && hex_digits(bits) => {
                f64::from(f32::from_bits(u32::from_str_radix(bits, 16).unwrap()))
            }
            "f64" if bits.len() == 16 && hex_digits(bits) => {
                f64::from_bits(u64::from_str_radix(bits, 16).unwrap())
            }
            "i64" | "u64" | "integer" => {
                let digits = integer(value)?;
                let converted = digits
                    .parse::<f64>()
                    .map_err(|_| schema("invalid float operand"))?;
                if format!("{converted:.0}") != digits {
                    return Err(schema(
                        "integer operand is not losslessly representable as a float",
                    ));
                }
                converted
            }
            _ => return Err(schema("invalid float literal width or digits")),
        };
        if !result.is_finite() || (ty == Float32 && f64::from(result as f32) != result) {
            return Err(schema("float literal is outside the declared domain"));
        }
        return Ok(BoundValue::Float(result));
    }
    Ok(match ty {
        Int8 => BoundValue::Signed(i64::from(narrow::<i8>(value)?)),
        Int16 => BoundValue::Signed(i64::from(narrow::<i16>(value)?)),
        Int32 => BoundValue::Signed(i64::from(narrow::<i32>(value)?)),
        Int64 => BoundValue::Signed(narrow(value)?),
        UInt8 => BoundValue::Integer(u64::from(narrow::<u8>(value)?)),
        UInt16 => BoundValue::Integer(u64::from(narrow::<u16>(value)?)),
        UInt32 => BoundValue::Integer(u64::from(narrow::<u32>(value)?)),
        UInt64 => BoundValue::Integer(narrow(value)?),
        _ => return Err(schema("numeric rule requires a numeric field")),
    })
}

fn scalar_member(value: &Value, ty: PrimitiveType, budget: &mut Budget<'_>) -> Result<Member> {
    if ty.is_text() {
        return Ok(Member::Text(text(value)?.to_owned()));
    }
    if ty.is_variable() {
        let entry = object(value)?;
        keys(entry, &["kind", "value"], &[])?;
        let bytes = text(&entry["value"])?;
        if tag(entry)? != "binary" || !bytes.len().is_multiple_of(2) || !hex_digits(bytes) {
            return Err(schema("invalid binary literal"));
        }
        budget.charge(bytes.len() / 2)?;
        let payload = (0..bytes.len())
            .step_by(2)
            .map(|index| u8::from_str_radix(&bytes[index..index + 2], 16).unwrap())
            .collect();
        return Ok(Member::Binary(payload));
    }
    Ok(Member::Scalar(match number(value, ty)? {
        BoundValue::Integer(n) => ScalarValue::Unsigned(n),
        BoundValue::Signed(n) => ScalarValue::Signed(n),
        BoundValue::Float(n) => ScalarValue::Float(n),
        BoundValue::Boolean(n) => ScalarValue::Boolean(n),
    }))
}

fn compare(a: BoundValue, b: BoundValue) -> Ordering {
    match (a, b) {
        (BoundValue::Signed(a), BoundValue::Signed(b)) => a.cmp(&b),
        (BoundValue::Integer(a), BoundValue::Integer(b)) => a.cmp(&b),
        (BoundValue::Float(a), BoundValue::Float(b)) => a.partial_cmp(&b).expect("finite operands"),
        (BoundValue::Boolean(a), BoundValue::Boolean(b)) => a.cmp(&b),
        _ => unreachable!("one physical domain per field"),
    }
}

fn update_bound(slot: &mut Option<Bound>, value: BoundValue, inclusive: bool, tighter: Ordering) {
    if slot.is_none_or(|old| {
        let order = compare(value, old.value);
        order == tighter || (order.is_eq() && !inclusive)
    }) {
        *slot = Some(Bound { value, inclusive });
    }
}

fn remember<T: PartialEq>(slot: &mut Option<T>, value: T) -> Result<()> {
    if slot.as_ref().is_some_and(|old| *old != value) {
        return Err(schema("conflicting contract rules"));
    }
    *slot = Some(value);
    Ok(())
}

fn length_rule(limits: &mut LengthLimits, kind: &str, value: &Value) -> Result<()> {
    let value: u64 = narrow(value)?;
    if value > i64::MAX as u64 {
        return Err(schema("length exceeds its domain"));
    }
    if kind.starts_with("min") || kind.starts_with("exact") {
        limits.min = Some(limits.min.map_or(value, |old| old.max(value)));
    }
    if kind.starts_with("max") || kind.starts_with("exact") {
        limits.max = Some(limits.max.map_or(value, |old| old.min(value)));
    }
    if limits.min.unwrap_or(0) > limits.max.unwrap_or(u64::MAX) {
        return Err(schema("length bounds admit no value"));
    }
    Ok(())
}

pub fn list_rules(rules: &[Value]) -> Result<LengthLimits> {
    let mut lengths = LengthLimits::default();
    for rule in rules {
        let entry = object(rule)?;
        keys(entry, &["kind", "value"], &[])?;
        let kind = tag(entry)?;
        if !matches!(kind, "min_length" | "max_length" | "exact_length") {
            return Err(schema("unsupported list rule"));
        }
        length_rule(&mut lengths, kind, &entry["value"])?;
    }
    Ok(lengths)
}

pub fn scalar_rules(
    spec: &mut FieldSpec,
    rules: &[Value],
    budget: &mut Budget<'_>,
) -> Result<(ArrowStorage, Option<ScalarRuleDeclaration>)> {
    let ty = spec.primitive;
    let mut storage = None;
    let mut other = ScalarRuleDeclaration::default();
    for rule in rules {
        let entry = object(rule)?;
        let kind = tag(entry)?;
        match kind {
            "dictionary" | "run_end" => {
                let member = if kind == "dictionary" {
                    "index_type"
                } else {
                    "run_end_type"
                };
                keys(entry, &["kind", member], &[])?;
                let value = object(&entry[member])?;
                keys(value, &["kind", "name"], &[])?;
                if tag(value)? != "physical_type" {
                    return Err(schema("invalid storage width"));
                }
                let width = primitive(text(&value["name"])?)?;
                let mode = if kind == "dictionary" {
                    ArrowStorage::Dictionary(width)
                } else {
                    ArrowStorage::RunEndEncoded(width)
                };
                if storage.replace(mode).is_some() {
                    return Err(schema("multiple storage markers on one field"));
                }
            }
            "gt" | "ge" | "min" | "lt" | "le" | "max" | "range" => {
                if ty == PrimitiveType::Bool {
                    return Err(schema("boolean bounds are unsupported"));
                }
                if kind == "range" {
                    keys(entry, &["kind", "lower", "upper"], &[])?;
                    update_bound(
                        &mut spec.lower,
                        number(&entry["lower"], ty)?,
                        true,
                        Ordering::Greater,
                    );
                    update_bound(
                        &mut spec.upper,
                        number(&entry["upper"], ty)?,
                        true,
                        Ordering::Less,
                    );
                } else {
                    keys(entry, &["kind", "value"], &[])?;
                    let (slot, order) = if matches!(kind, "gt" | "ge" | "min") {
                        (&mut spec.lower, Ordering::Greater)
                    } else {
                        (&mut spec.upper, Ordering::Less)
                    };
                    update_bound(
                        slot,
                        number(&entry["value"], ty)?,
                        !matches!(kind, "gt" | "lt"),
                        order,
                    );
                }
            }
            "eq" | "ne" | "multiple_of" => {
                keys(entry, &["kind", "value"], &[])?;
                let slot = match kind {
                    "eq" => &mut spec.rules.equal,
                    "ne" => &mut spec.rules.not_equal,
                    _ => &mut spec.rules.multiple_of,
                };
                remember(slot, number(&entry["value"], ty)?)?;
            }
            "min_length" | "max_length" | "exact_length" | "min_byte_length"
            | "max_byte_length" | "exact_byte_length" => {
                keys(entry, &["kind", "value"], &[])?;
                let limits = if kind.contains("byte") {
                    &mut other.byte_length
                } else {
                    &mut other.length
                };
                length_rule(limits, kind, &entry["value"])?;
            }
            "starts_with" | "ends_with" | "contains" => {
                keys(entry, &["kind", "value"], &[])?;
                let slot = match kind {
                    "starts_with" => &mut other.prefix,
                    "ends_with" => &mut other.suffix,
                    _ => &mut other.substring,
                };
                remember(slot, text(&entry["value"])?.to_owned())?;
            }
            "pattern" => {
                keys(entry, &["kind", "expr", "mode"], &[])?;
                let full = match text(&entry["mode"])? {
                    "search" => false,
                    "full" => true,
                    _ => return Err(schema("invalid pattern mode")),
                };
                budget.pattern()?;
                remember(&mut other.pattern, (text(&entry["expr"])?.to_owned(), full))?;
            }
            "one_of" => {
                keys(entry, &["kind", "values"], &[])?;
                let values = array(&entry["values"])?;
                if !(1..=4096).contains(&values.len()) {
                    return Err(schema("invalid membership length"));
                }
                let members = values
                    .iter()
                    .map(|value| scalar_member(value, ty, budget))
                    .collect::<Result<_>>()?;
                remember(&mut other.membership, members)?;
            }
            "not_blank" => {
                keys(entry, &["kind"], &[])?;
                other.not_blank = true;
            }
            "email" | "url" | "uuid" => {
                keys(entry, &["kind"], &[])?;
                let format = match kind {
                    "email" => StringFormat::Email,
                    "url" => StringFormat::Url,
                    _ => StringFormat::Uuid,
                };
                remember(&mut other.format, format)?;
            }
            _ => return Err(schema("unknown portable field rule")),
        }
    }
    let other = (other != ScalarRuleDeclaration::default()).then_some(other);
    Ok((storage.unwrap_or(ArrowStorage::Flat), other))
}

pub fn exact_rules(format: String, rules: &[Value]) -> Result<ExactRules> {
    let layout = ExactLayout::parse(&format)
        .map_err(schema)?
        .ok_or_else(|| schema("invalid exact Arrow layout"))?;
    let mut ordered = None;
    let mut intervals = None;
    match layout.kind {
        ExactKind::Interval(kind) => intervals = Some(interval_rules(kind, rules)?),
        kind => {
            let (wrapper, domain) = match kind {
                ExactKind::Decimal { precision, .. } => {
                    let limit = I256::new(10).pow(u32::from(precision)) - I256::ONE;
                    (
                        "coefficient",
                        Domain {
                            minimum: -limit,
                            maximum: limit,
                            step: 1,
                            divisible: true,
                        },
                    )
                }
                ExactKind::Date32 => ("ticks", Domain::signed32(false)),
                ExactKind::Date64 => {
                    const DAY: i64 = 86_400_000;
                    (
                        "ticks",
                        Domain {
                            minimum: I256::from((i64::MIN / DAY) * DAY),
                            maximum: I256::from((i64::MAX / DAY) * DAY),
                            step: DAY,
                            divisible: false,
                        },
                    )
                }
                ExactKind::Time32(unit) | ExactKind::Time64(unit) => (
                    "ticks",
                    Domain {
                        minimum: I256::ZERO,
                        maximum: I256::from(86_400 * unit.ticks_per_second() - 1),
                        step: 1,
                        divisible: false,
                    },
                ),
                ExactKind::Duration(_) => ("ticks", Domain::signed64(true)),
                _ => ("ticks", Domain::signed64(false)),
            };
            ordered = Some(ordered_rules(
                rules.iter(),
                |value| narrow(wrapped(value, wrapper)?),
                domain,
            )?);
        }
    }
    ExactRules::new(format, ordered, intervals).map_err(schema)
}

#[derive(Clone, Copy)]
struct Domain {
    minimum: I256,
    maximum: I256,
    step: i64,
    divisible: bool,
}

impl Domain {
    fn signed32(divisible: bool) -> Self {
        Self {
            minimum: I256::from(i32::MIN),
            maximum: I256::from(i32::MAX),
            step: 1,
            divisible,
        }
    }

    fn signed64(divisible: bool) -> Self {
        Self {
            minimum: I256::from(i64::MIN),
            maximum: I256::from(i64::MAX),
            step: 1,
            divisible,
        }
    }

    fn check(self, value: I256) -> Result<I256> {
        if value < self.minimum
            || value > self.maximum
            || value % I256::from(self.step) != I256::ZERO
        {
            return Err(schema("exact operand is outside its physical domain"));
        }
        Ok(value)
    }
}

pub fn wrapped<'a>(value: &'a Value, kind: &str) -> Result<&'a Value> {
    let entry = object(value)?;
    keys(entry, &["kind", "value"], &[])?;
    if tag(entry)? != kind {
        return Err(schema("invalid exact operand kind"));
    }
    Ok(&entry["value"])
}

fn ordered_rules<'a>(
    rules: impl Iterator<Item = &'a Value>,
    operand: impl Fn(&Value) -> Result<I256>,
    domain: Domain,
) -> Result<OrderedDeclaration> {
    let raw = operand;
    let operand = |value: &Value| domain.check(raw(value)?);
    let mut lower = domain.minimum;
    let mut upper = domain.maximum;
    let (mut equal, mut forbidden, mut divisor, mut members) = (None, None, None, None);
    for rule in rules {
        let entry = object(rule)?;
        let kind = tag(entry)?;
        if kind == "range" {
            keys(entry, &["kind", "lower", "upper"], &[])?;
            let low = operand(&entry["lower"])?;
            let high = operand(&entry["upper"])?;
            lower = lower.max(low);
            upper = upper.min(high);
        } else if kind == "one_of" {
            keys(entry, &["kind", "values"], &[])?;
            remember(&mut members, membership(array(&entry["values"])?, operand)?)?;
        } else {
            keys(entry, &["kind", "value"], &[])?;
            let value = operand(&entry["value"])?;
            match kind {
                "ge" | "gt" | "min" => {
                    let edge = value
                        .checked_add(I256::from(if kind == "gt" { domain.step } else { 0 }))
                        .ok_or_else(|| schema("exact lower bound exceeds storage"))?;
                    lower = lower.max(edge);
                }
                "le" | "lt" | "max" => {
                    let edge = value
                        .checked_sub(I256::from(if kind == "lt" { domain.step } else { 0 }))
                        .ok_or_else(|| schema("exact upper bound exceeds storage"))?;
                    upper = upper.min(edge);
                }
                "eq" => remember(&mut equal, value)?,
                "ne" => remember(&mut forbidden, value)?,
                "multiple_of" if domain.divisible && value > I256::ZERO => {
                    remember(&mut divisor, value)?
                }
                _ => return Err(schema("unsupported rule for an exact scalar")),
            }
        }
    }
    if lower > upper || equal.is_some_and(|value| value < lower || value > upper) {
        return Err(schema("exact bounds admit no value"));
    }
    let singleton = if lower == upper { Some(lower) } else { equal };
    if singleton.is_some_and(|value| {
        forbidden == Some(value)
            || divisor.is_some_and(|divisor| value % divisor != I256::ZERO)
            || members
                .as_ref()
                .is_some_and(|members| members.binary_search(&value).is_err())
    }) {
        return Err(schema("exact constraints admit no value"));
    }
    let stringify = |value: I256| value.to_string();
    Ok((
        (lower != domain.minimum).then(|| stringify(lower)),
        (upper != domain.maximum).then(|| stringify(upper)),
        equal.map(stringify),
        forbidden.map(stringify),
        divisor.map(stringify),
        members
            .unwrap_or_default()
            .into_iter()
            .map(stringify)
            .collect(),
    ))
}

fn membership<T: Ord>(values: &[Value], operand: impl Fn(&Value) -> Result<T>) -> Result<Vec<T>> {
    if !(1..=4096).contains(&values.len()) {
        return Err(schema("invalid exact membership size"));
    }
    let mut members = values.iter().map(operand).collect::<Result<Vec<_>>>()?;
    members.sort_unstable();
    if members.windows(2).any(|pair| pair[0] == pair[1]) {
        return Err(schema("duplicate exact membership value"));
    }
    Ok(members)
}

fn interval_rules(
    kind: licanius_core::exact::IntervalKind,
    rules: &[Value],
) -> Result<IntervalDeclaration> {
    use licanius_core::exact::IntervalKind::*;
    let (literal, components): (&str, &[&str]) = match kind {
        YearMonth => ("year_month_interval", &["months"]),
        DayTime => ("day_time_interval", &["days", "milliseconds"]),
        MonthDayNano => (
            "month_day_nano_interval",
            &["months", "days", "nanoseconds"],
        ),
    };
    let read_operand = |value: &Value| -> Result<Vec<i64>> {
        let entry = object(value)?;
        if tag(entry)? != literal || entry.len() != components.len() + 1 {
            return Err(schema("invalid interval literal"));
        }
        components
            .iter()
            .map(|name| {
                entry
                    .get(*name)
                    .ok_or_else(|| schema("missing interval component"))
                    .and_then(|value| {
                        if *name == "nanoseconds" {
                            narrow(value)
                        } else {
                            narrow::<i32>(value).map(i64::from)
                        }
                    })
            })
            .collect()
    };
    let mut component_rules = vec![Vec::new(); components.len()];
    let (mut equal, mut forbidden, mut members) = (None, None, None);
    for rule in rules {
        let entry = object(rule)?;
        match tag(entry)? {
            "eq" | "ne" => {
                keys(entry, &["kind", "value"], &[])?;
                let slot = if tag(entry)? == "eq" {
                    &mut equal
                } else {
                    &mut forbidden
                };
                remember(slot, read_operand(&entry["value"])?)?;
            }
            "one_of" => {
                keys(entry, &["kind", "values"], &[])?;
                remember(
                    &mut members,
                    membership(array(&entry["values"])?, read_operand)?,
                )?;
            }
            "component" => {
                keys(entry, &["kind", "name", "rule"], &[])?;
                let name = text(&entry["name"])?;
                let index = components
                    .iter()
                    .position(|component| *component == name)
                    .ok_or_else(|| schema("unknown interval component"))?;
                component_rules[index].push(&entry["rule"]);
            }
            _ => return Err(schema("unsupported interval rule")),
        }
    }
    let checks = components
        .iter()
        .zip(component_rules)
        .filter(|(_, rules)| !rules.is_empty())
        .map(|(name, rules)| {
            let domain = if *name == "nanoseconds" {
                Domain::signed64(true)
            } else {
                Domain::signed32(true)
            };
            let checks = ordered_rules(rules.into_iter(), narrow::<I256>, domain)?;
            Ok(((*name).to_owned(), checks))
        })
        .collect::<Result<_>>()?;
    Ok((equal, forbidden, members.unwrap_or_default(), checks))
}
