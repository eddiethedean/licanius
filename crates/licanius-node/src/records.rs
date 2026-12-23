//! Read one checked, private JS descriptor per row. No borrowed JS storage
//! or local handle survives the row's handle scope.
use licanius_core::{ErrorCode, PrimitiveType, ScalarValue, nested::Node};
use napi::{
    Env, JsString, ValueType,
    bindgen_prelude::{Array, BigInt, FromNapiValue, Function, Uint8ArraySlice, Unknown},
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

pub fn validate<'env>(
    contract: &Contract,
    options: &RowOptions,
    env: Env,
    length: u32,
    snapshot: Function<'env, u32, Unknown<'env>>,
) -> napi::Result<Report> {
    row::check_count(length as usize, options.max_rows)?;
    let mut scan = Scan::new(contract, options, RECORD_WORKSPACE)?;
    for index in 0..length {
        env.run_in_scope(|| {
            let input = snapshot.call(index)?;
            let container = descriptor(input)?;
            if let Some((1, members)) = container {
                walk(
                    &mut scan,
                    &contract.host.tree,
                    input,
                    Some((1, members)),
                    Location::default(),
                    0,
                )
            } else {
                Ok(scan.record(Location::default(), ErrorCode::InvalidRow)?)
            }
        })?;
        scan.row += 1;
    }
    Ok(scan.finish()?)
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
        (Float32 | Float64, ValueType::Number) => ScalarValue::Float(read(value, value_type)?),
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
        (Int8 | Int16 | Int32 | UInt8 | UInt16 | UInt32, ValueType::Number) => {
            let n: f64 = read(value, value_type)?;
            if !n.is_finite() {
                return Ok(Some(NonFinite));
            }
            if n.fract() != 0.0 {
                return Ok(Some(TypeMismatch));
            }
            if !(i32::MIN as f64..=u32::MAX as f64).contains(&n) {
                return Ok(Some(OutOfRange));
            }
            if matches!(ty, Int8 | Int16 | Int32) {
                ScalarValue::Signed(n as i64)
            } else if n < 0.0 {
                return Ok(Some(OutOfRange));
            } else {
                ScalarValue::Unsigned(n as u64)
            }
        }
        _ => return Ok(Some(TypeMismatch)),
    };
    Ok(field.check_scalar(parsed))
}
