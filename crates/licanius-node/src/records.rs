//! Consume a private scalar batch or one general row descriptor. No
//! borrowed JS storage or local handle survives the callback's scope.
use licanius_core::{
    BoundValue, CompiledField, ErrorCode, PrimitiveType, ScalarValue, nested::Node,
};
use napi::{
    Env, JsString, ValueType,
    bindgen_prelude::{
        Array, BigInt, Float64ArraySlice, FnArgs, FromNapiValue, Function, Uint8ArraySlice, Unknown,
    },
};

use crate::{
    contract::Contract,
    error::fail,
    report::Report,
    row::{self, Location, RowOptions, Scan},
};

// Upper bound on the payload and descriptor staging admitted by the JS
// producer. V8's own heap and transient property enumeration are separate.
const RECORD_WORKSPACE: usize = 4 * 1024 * 1024;

// Allow 64 KiB for packed cells and 64 KiB for the bounded key list
// (including UTF-16 expansion and native references) alongside fallback.
const BATCH_WORKSPACE: usize = 128 * 1024;

fn batchable(contract: &Contract) -> bool {
    let bindings = &contract.bindings.fields;
    bindings.len() <= 256
        && bindings
            .iter()
            .map(|field| field.primary.len())
            .sum::<usize>()
            <= 16 * 1024
        && contract.nested.is_none()
        && contract.schema.compiled_fields().all(|field| {
            let ty = field.spec().primitive;
            !ty.is_variable() && !matches!(ty, PrimitiveType::Int64 | PrimitiveType::UInt64)
        })
}

pub fn batch_keys(contract: &Contract) -> Option<Vec<&str>> {
    batchable(contract).then(|| {
        contract
            .bindings
            .fields
            .iter()
            .map(|field| field.primary.as_str())
            .collect()
    })
}

// Only expose resolved scalar constraints. The JS compiler never receives
// contract source or expressions, and falls back for every other rule.
#[napi_derive::napi(object, object_from_js = false)]
pub struct TrustedField {
    pub kind: String,
    pub nullable: bool,
    pub lower: Option<f64>,
    pub upper: Option<f64>,
    pub open_lower: bool,
    pub open_upper: bool,
}

pub fn trusted_fields(contract: &Contract) -> Option<Vec<TrustedField>> {
    use PrimitiveType::*;
    if !batchable(contract) || contract.bindings.fields.len() > 16 {
        return None;
    }
    contract
        .schema
        .compiled_fields()
        .map(|field| {
            let spec = field.spec();
            if field.scalar_rules().is_some() || spec.rules != Default::default() {
                return None;
            }
            let (kind, min, max) = match spec.primitive {
                Int8 => ("int", Some(i8::MIN as f64), Some(i8::MAX as f64)),
                Int16 => ("int", Some(i16::MIN as f64), Some(i16::MAX as f64)),
                Int32 => ("int", Some(i32::MIN as f64), Some(i32::MAX as f64)),
                UInt8 => ("int", Some(0.), Some(u8::MAX as f64)),
                UInt16 => ("int", Some(0.), Some(u16::MAX as f64)),
                UInt32 => ("int", Some(0.), Some(u32::MAX as f64)),
                Float32 => ("f32", None, None),
                Float64 => ("f64", None, None),
                Bool => ("bool", None, None),
                _ => return None,
            };
            // Integer declarations above are at most 32 bits. The contract
            // compiler has already checked explicit bounds against that width.
            let number = |bound: licanius_core::Bound| match bound.value {
                BoundValue::Integer(n) => n as f64,
                BoundValue::Signed(n) => n as f64,
                BoundValue::Float(n) => n,
                BoundValue::Boolean(_) => unreachable!("boolean bounds rejected at load"),
            };
            Some(TrustedField {
                kind: kind.to_owned(),
                nullable: spec.nullable,
                lower: spec.lower.map(number).or(min),
                upper: spec.upper.map(number).or(max),
                open_lower: spec.lower.is_some_and(|b| !b.inclusive),
                open_upper: spec.upper.is_some_and(|b| !b.inclusive),
            })
        })
        .collect()
}

pub fn validate<'env>(
    contract: &Contract,
    options: &RowOptions,
    env: Env,
    length: u32,
    trusted: bool,
    snapshot: Function<'env, FnArgs<(u32, bool)>, Unknown<'env>>,
) -> napi::Result<Report> {
    row::check_count(length as usize, options.max_rows)?;
    let batch = batchable(contract);
    let workspace = RECORD_WORKSPACE + if batch { BATCH_WORKSPACE } else { 0 };
    let mut scan = Scan::new(contract, options, workspace)?;
    while scan.row < u64::from(length) {
        let index = scan.row as u32;
        env.run_in_scope(|| {
            let count_only = scan.count_only();
            let input = snapshot.call((index, count_only).into())?;
            let container = descriptor(input)?;
            if let Some((6, run)) = container {
                let rows = get::<u32>(&run, 1)?;
                let failures = crate::size(get(&run, 2)?)? as u64;
                if !trusted
                    || !batch
                    || rows == 0
                    || rows > length - index
                    || (failures != 0 && !count_only)
                    || failures > u64::from(rows) * contract.bindings.fields.len() as u64
                {
                    return Err(fail("invalid_records", "invalid trusted record run").into());
                }
                scan.advance_run(rows, failures)?;
                return Ok(());
            }
            if let Some((5, packed)) = container {
                let cells: Float64ArraySlice<'_> = get(&packed, 1)?;
                let width = contract.bindings.fields.len() * 2;
                if !batch
                    || cells.is_empty()
                    || cells.len() > 8192
                    || !cells.len().is_multiple_of(width)
                    || cells.len() / width > (length - index) as usize
                {
                    return Err(fail("invalid_records", "invalid scalar batch").into());
                }
                for row in cells.chunks_exact(width) {
                    packed_row(&mut scan, row)?;
                    scan.row += 1;
                }
                return Ok(());
            }
            if let Some((1, members)) = container {
                walk(
                    &mut scan,
                    &contract.host.tree,
                    input,
                    Some((1, members)),
                    Location::default(),
                    0,
                )?;
            } else {
                scan.record(Location::default(), ErrorCode::InvalidRow)?;
            }
            scan.row += 1;
            Ok(())
        })?;
    }
    Ok(scan.finish()?)
}

// The JS producer emits (kind, value) pairs in primary binding order.
// Fixed-width scalar schemas have one leaf per root in declaration order.
fn packed_row(scan: &mut Scan<'_>, row: &[f64]) -> napi::Result<()> {
    let Node::Struct { fields, .. } = scan.contract.host.tree.as_ref() else {
        return Err(fail("invalid_records", "expected object schema").into());
    };
    for (index, pair) in row.chunks_exact(2).enumerate() {
        let field = scan.contract.schema.field(index).expect("compiled field");
        let code = match pair[0] {
            0.0 => number(field, pair[1]),
            1.0 => field.check_scalar(ScalarValue::Boolean(pair[1] != 0.0)),
            2.0 => (!field.spec().nullable).then_some(ErrorCode::NullNotAllowed),
            _ => return Err(fail("invalid_records", "unknown scalar tag").into()),
        };
        if let Some(code) = code {
            scan.record(
                Location::default().field(fields[index].name_id, index),
                code,
            )?;
        }
    }
    Ok(())
}

// A checked cast confines the napi conversion to the known representation.
// All Object values here are the arrays constructed by our private snapshot,
// and BigInts have been checked for a single word before native conversion.
#[allow(unsafe_code)]
fn read<'env, T: FromNapiValue>(value: Unknown<'env>, expected: ValueType) -> napi::Result<T> {
    if value.get_type()? != expected {
        return Err(fail("invalid_records", "invalid record descriptor").into());
    }
    // SAFETY: callers select the N-API representation corresponding to
    // expected. Object casts target the private Array descriptors only.
    unsafe { value.cast() }
}

fn descriptor(value: Unknown<'_>) -> napi::Result<Option<(u32, Array<'_>)>> {
    if value.get_type()? != ValueType::Object {
        return Ok(None);
    }
    let container: Array<'_> = read(value, ValueType::Object)?;
    let tag = get::<u32>(&container, 0)?;
    Ok(Some((tag, container)))
}

fn get<T: FromNapiValue>(array: &Array<'_>, index: u32) -> napi::Result<T> {
    array
        .get(index)?
        .ok_or_else(|| fail("invalid_records", "incomplete record descriptor").into())
}

fn walk<'env>(
    scan: &mut Scan<'_>,
    node: &Node,
    value: Unknown<'env>,
    container: Option<(u32, Array<'env>)>,
    location: Location,
    base: usize,
) -> napi::Result<()> {
    if let Node::Nullable { nullable, inner } = node {
        if value.get_type()? == ValueType::Null {
            if !nullable {
                scan.record(location, ErrorCode::NullNotAllowed)?;
            }
            return Ok(());
        }
        return walk(scan, inner, value, container, location, base);
    }
    match (node, container) {
        (Node::Struct { fields, .. }, Some((1, members))) => {
            let bindings = scan.bindings(node, location.depth == 0);
            scan.begin(base, fields.len());
            for position in (1..members.len()).step_by(2) {
                let key: String = get(&members, position)?;
                if let Some((index, child)) = scan.member(fields, bindings, base, location, &key)? {
                    let value = get(&members, position + 1)?;
                    walk(
                        scan,
                        &fields[index].node,
                        value,
                        descriptor(value)?,
                        child,
                        base + fields.len(),
                    )?;
                }
            }
            scan.missing(fields, base, location)?;
        }
        (
            Node::List {
                item,
                minimum,
                maximum,
            },
            Some((0, items)),
        ) => {
            scan.list_length(location, (items.len() - 1) as usize, *minimum, *maximum)?;
            for index in 1..items.len() {
                let value = get(&items, index)?;
                walk(
                    scan,
                    item,
                    value,
                    descriptor(value)?,
                    location.item(index as usize - 1),
                    base,
                )?;
            }
        }
        (Node::Scalar { index }, _) => {
            if let Some(code) = scalar(scan, *index, value, container)? {
                scan.record(location, code)?;
            }
        }
        _ => scan.record(location, ErrorCode::TypeMismatch)?,
    }
    Ok(())
}

fn scalar<'env>(
    scan: &mut Scan<'_>,
    index: usize,
    value: Unknown<'env>,
    container: Option<(u32, Array<'env>)>,
) -> napi::Result<Option<ErrorCode>> {
    use ErrorCode::*;
    use PrimitiveType::*;
    let field = scan.contract.schema.field(index).expect("compiled field");
    let ty = field.spec().primitive;
    let value_type = value.get_type()?;
    let parsed = match (ty, value_type) {
        (Utf8, ValueType::String) => {
            let text: JsString<'_> = read(value, ValueType::String)?;
            return Ok(scan.text(index, text.into_utf8()?.as_str()?)?);
        }
        (Utf8, ValueType::Object) if container.is_some_and(|(tag, _)| tag == 2) => {
            return Ok(Some(InvalidUnicode));
        }
        (Binary, ValueType::Object) => {
            let Some((4, bytes)) = container else {
                return Ok(Some(TypeMismatch));
            };
            let bytes: Uint8ArraySlice<'_> = get(&bytes, 1)?;
            return Ok(field
                .scalar_rules()
                .and_then(|rules| rules.check_binary(&bytes)));
        }
        (Bool, ValueType::Boolean) => ScalarValue::Boolean(read(value, value_type)?),
        (_, ValueType::Number) => return Ok(number(field, read(value, value_type)?)),
        (Int64 | UInt64, ValueType::BigInt) => {
            let big: BigInt = read(value, value_type)?;
            if ty == Int64 {
                let (n, exact) = big.get_i64();
                if !exact {
                    return Ok(Some(OutOfRange));
                }
                ScalarValue::Signed(n)
            } else {
                let (_, n, exact) = big.get_u64();
                if !exact {
                    return Ok(Some(OutOfRange));
                }
                ScalarValue::Unsigned(n)
            }
        }
        (Int64 | UInt64, ValueType::Object) if container.is_some_and(|(tag, _)| tag == 3) => {
            return Ok(Some(OutOfRange));
        }
        _ => return Ok(Some(TypeMismatch)),
    };
    Ok(field.check_scalar(parsed))
}

fn number(field: CompiledField<'_>, n: f64) -> Option<ErrorCode> {
    use ErrorCode::*;
    use PrimitiveType::*;
    let ty = field.spec().primitive;
    let value = match ty {
        Float32 | Float64 => ScalarValue::Float(n),
        Int8 | Int16 | Int32 | UInt8 | UInt16 | UInt32 => {
            if !n.is_finite() {
                return Some(NonFinite);
            }
            if n.fract() != 0.0 {
                return Some(TypeMismatch);
            }
            if !(i32::MIN as f64..=u32::MAX as f64).contains(&n) {
                return Some(OutOfRange);
            }
            if matches!(ty, Int8 | Int16 | Int32) {
                ScalarValue::Signed(n as i64)
            } else if n < 0.0 {
                return Some(OutOfRange);
            } else {
                ScalarValue::Unsigned(n as u64)
            }
        }
        _ => return Some(TypeMismatch),
    };
    field.check_scalar(value)
}
