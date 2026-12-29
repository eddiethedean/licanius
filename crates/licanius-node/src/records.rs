//! Consume a private scalar batch or one general row descriptor. No
//! borrowed JS storage or local handle survives the callback's scope.
use licanius_core::{CompiledField, ErrorCode, PrimitiveType, ScalarValue, nested::Node};
use napi::{
    Env, JsString, ValueType,
    bindgen_prelude::{
        Array, BigInt, Float64ArraySlice, FnArgs, FromNapiValue, Function, Uint8ArraySlice,
        Uint32ArraySlice, Unknown,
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
    contract.schema.predicates().is_none()
        && bindings.len() <= 256
        && bindings
            .iter()
            .map(|field| field.primary.len())
            .sum::<usize>()
            <= 16 * 1024
        && contract.nested.is_none()
        && (0..bindings.len()).all(|i| contract.schema.exact_rules(i).is_none())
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

pub fn workspace(contract: &Contract) -> usize {
    RECORD_WORKSPACE
        + if batchable(contract) {
            BATCH_WORKSPACE
        } else {
            0
        }
}

pub fn validate<'env>(
    contract: &Contract,
    options: &RowOptions,
    env: Env,
    length: Option<u32>,
    trusted: bool,
    snapshot: Function<'env, FnArgs<(u32, bool, bool)>, Unknown<'env>>,
) -> napi::Result<Report> {
    let stream = length.is_none();
    if let Some(length) = length {
        row::check_count(length as usize, options.max_rows)?;
    }
    let length = length.unwrap_or(u32::MAX);
    let mut ended = false;
    let batch = batchable(contract);
    let workspace = workspace(contract);
    let mut scan = Scan::new(contract, options, workspace)?;
    let mut used_issue_batch = false;
    while !ended && (stream || scan.row < u64::from(length)) {
        let index = scan.row as u32;
        env.run_in_scope(|| {
            let count_only = scan.count_only();
            let input = snapshot.call((index, count_only, scan.valid_so_far()).into())?;
            let container = descriptor(input)?;
            if stream {
                if matches!(container, Some((10, _))) {
                    ended = true;
                    return Ok(());
                }
                // Probe once past the ceiling without inspecting the excess row.
                row::check_count(index as usize + 1, options.max_rows.min(u32::MAX as usize))?;
            }
            if let Some((tag @ (7 | 8), run)) = container {
                let rows = get::<u32>(&run, 1)?;
                if !trusted
                    || contract.host.trusted.is_none()
                    || options.summarize
                    || count_only
                    || rows == 0
                    || rows > length - index
                {
                    return Err(fail("invalid_records", "invalid trusted diagnostic run").into());
                }
                used_issue_batch = true;
                if tag == 8 {
                    return nested_run(&mut scan, index + rows, &run);
                }
                let issues: Uint32ArraySlice<'_> = get(&run, 2)?;
                return text_run(&mut scan, index + rows, &issues);
            }
            if let Some((6, run)) = container {
                let rows = get::<u32>(&run, 1)?;
                let failures = crate::size(get(&run, 2)?)? as u64;
                if !trusted
                    || contract.host.trusted.is_none()
                    || rows == 0
                    || rows > length - index
                    || (failures != 0 && !count_only)
                    // Each admitted value can produce at most one scalar
                    // or list-length finding. Irregular shapes go through walk.
                    || failures > u64::from(rows) * 4096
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
            scan.begin_row();
            if matches!(container, Some((1, _))) {
                let tree = &contract.host.tree;
                let mut result = walk(&mut scan, tree, input, container, Location::default(), 0);
                if scan.restart_row() {
                    // The private snapshot is unchanged by the first read.
                    let container = descriptor(input)?;
                    result = walk(&mut scan, tree, input, container, Location::default(), 0);
                }
                result?;
                if contract.schema.predicates().is_some() {
                    scan.evaluate(Location::default())?;
                }
            } else {
                scan.record(Location::default(), ErrorCode::InvalidRow)?;
            }
            scan.row += 1;
            Ok(())
        })?;
    }
    Ok(scan.finish_records(used_issue_batch)?)
}

// The private text scanner emits at most 64 (absolute row, field masks)
// pairs. The 512-byte buffer fits in RECORD_WORKSPACE in place of a row
// descriptor. Bits 0..7 mark empty strings, bits 8..15 unpaired surrogates.
fn text_run(scan: &mut Scan<'_>, end: u32, issues: &[u32]) -> napi::Result<()> {
    let invalid = || fail("invalid_records", "invalid trusted text diagnostics");
    let Node::Struct { fields, .. } = scan.contract.host.tree.as_ref() else {
        return Err(invalid().into());
    };
    if scan.contract.nested.is_some()
        || !(1..=8).contains(&fields.len())
        || issues.is_empty()
        || issues.len() > 128
        || !issues.len().is_multiple_of(2)
    {
        return Err(invalid().into());
    }
    for pair in issues.chunks_exact(2) {
        let row = pair[0];
        let empty = pair[1] & 0xff;
        let malformed = pair[1] >> 8;
        let mut failed = empty | malformed;
        if u64::from(row) < scan.row
            || row >= end
            || failed == 0
            || failed >> fields.len() != 0
            || empty & malformed != 0
        {
            return Err(invalid().into());
        }
        scan.row = u64::from(row);
        while failed != 0 {
            let index = failed.trailing_zeros() as usize;
            failed &= failed - 1;
            let field = scan.contract.schema.field(index).ok_or_else(invalid)?;
            if field.spec().primitive != PrimitiveType::Utf8 {
                return Err(invalid().into());
            }
            let code = if empty & (1 << index) != 0 {
                scan.text(index, "")?.ok_or_else(invalid)?
            } else {
                ErrorCode::InvalidUnicode
            };
            scan.record(
                Location::default().field(fields[index].name_id, index),
                code,
            )?;
        }
        scan.row += 1;
    }
    scan.row = u64::from(end);
    Ok(())
}

// The projection has at most 32 nodes. Resolve a scalar ordinal using the
// same declaration traversal as the generator. A nullable subtree always
// occupies its full range, independent of any particular row's values.
fn leaf_at(node: &Node, location: Location, ordinal: &mut u32) -> Option<(usize, Location)> {
    match node {
        Node::Nullable { inner, .. } => leaf_at(inner, location, ordinal),
        Node::Struct { fields, .. } => fields
            .iter()
            .enumerate()
            .find_map(|(i, child)| leaf_at(&child.node, location.field(child.name_id, i), ordinal)),
        Node::Scalar { index } if *ordinal == 0 => Some((*index, location)),
        Node::Scalar { .. } => {
            *ordinal -= 1;
            None
        }
        Node::List { .. } => None,
    }
}

// A nested run stages at most 128 (row, leaf ordinal, scalar descriptor)
// triples in place of a general row. Recheck the values with the native
// rules so constraint precedence and diagnostic paths stay native.
fn nested_run(scan: &mut Scan<'_>, end: u32, run: &Array<'_>) -> napi::Result<()> {
    let invalid = || fail("invalid_records", "invalid trusted nested diagnostics");
    if scan.contract.nested.is_none()
        || !(5..=2 + 3 * 128).contains(&run.len())
        || !(run.len() - 2).is_multiple_of(3)
    {
        return Err(invalid().into());
    }
    let mut previous = None;
    for offset in (2..run.len()).step_by(3) {
        let row = u64::from(get::<u32>(run, offset)?);
        let mut ordinal = get::<u32>(run, offset + 1)?;
        if row < scan.row
            || row >= u64::from(end)
            || previous.is_some_and(|last| (row, ordinal) <= last)
        {
            return Err(invalid().into());
        }
        previous = Some((row, ordinal));
        let (index, location) =
            leaf_at(&scan.contract.host.tree, Location::default(), &mut ordinal)
                .ok_or_else(invalid)?;
        let value = get(run, offset + 2)?;
        let code = scalar(scan, index, value, descriptor(value)?)?.ok_or_else(invalid)?;
        scan.row = row;
        scan.record(location, code)?;
    }
    scan.row = u64::from(end);
    Ok(())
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
    if let Node::Nullable {
        nullable, inner, ..
    } = node
    {
        if value.get_type()? == ValueType::Null {
            if *nullable {
                scan.null(location);
            } else {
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
            if scan.names_first(bindings) {
                for position in (1..members.len()).step_by(2) {
                    scan.resolve_name(bindings, base, &get::<String>(&members, position)?);
                }
                scan.finish_names(base, fields.len());
            }
            for position in (1..members.len()).step_by(2) {
                let key: String = get(&members, position)?;
                if let Some((index, child)) = scan.member(fields, bindings, base, location, &key)? {
                    let value: Unknown<'_> = get(&members, position + 1)?;
                    if bindings.fields[index].embedded {
                        let decode = |scan: &mut Scan<'_>, data: &[u8]| {
                            crate::json_data::embedded(
                                scan,
                                &fields[index].node,
                                data,
                                child,
                                base + fields.len(),
                            )
                        };
                        if value.get_type()? == ValueType::String {
                            let text: JsString<'_> = read(value, ValueType::String)?;
                            decode(scan, text.into_utf8()?.as_str()?.as_bytes())?;
                            continue;
                        }
                        match descriptor(value)? {
                            Some((2, _)) => {
                                scan.malformed(child)?;
                                continue;
                            }
                            Some((4, bytes)) => {
                                let data: Uint8ArraySlice<'_> = get(&bytes, 1)?;
                                decode(scan, &data)?;
                                continue;
                            }
                            _ => {}
                        }
                    }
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
                ..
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
                if scan.contract.schema.predicates().is_some() {
                    scan.evaluate(location.item(index as usize - 1))?;
                }
            }
        }
        (Node::Scalar { index }, _) => {
            if let Some(rules) = scan.contract.schema.exact_rules(*index) {
                use licanius_core::exact::{ExactKind::*, IntervalKind::*};
                use licanius_core::predicate::ExactValue;
                let raw = match rules.layout().kind {
                    Date64 | Time32(_) | Time64(_) | Duration(_) => {
                        Some(tick(value)?.map(ExactValue::Ticks))
                    }
                    Interval(kind) => {
                        let count = match kind {
                            YearMonth => 1,
                            DayTime => 2,
                            MonthDayNano => 3,
                        };
                        let Some((0, parts)) = &container else {
                            return Ok(scan.record(location, ErrorCode::TypeMismatch)?);
                        };
                        if parts.len() != count + 1 {
                            return Ok(scan.record(location, ErrorCode::TypeMismatch)?);
                        }
                        let mut result = [0; 3];
                        for i in 0..count {
                            match tick(get(parts, i + 1)?)? {
                                Ok(v) => result[i as usize] = v,
                                Err(code) => return Ok(scan.record(location, code)?),
                            }
                        }
                        Some(Ok(ExactValue::Interval(result)))
                    }
                    _ => None,
                };
                if let Some(raw) = raw {
                    match raw {
                        Ok(value) => scan.exact(*index, location, value)?,
                        Err(code) => scan.record(location, code)?,
                    }
                    return Ok(());
                }
            }
            if let Some(code) = scalar(scan, *index, value, container)? {
                scan.record(location, code)?;
            }
        }
        _ => scan.record(location, ErrorCode::TypeMismatch)?,
    }
    Ok(())
}

fn tick(value: Unknown<'_>) -> napi::Result<Result<i64, ErrorCode>> {
    if value.get_type()? != ValueType::BigInt {
        return Ok(Err(if matches!(descriptor(value)?, Some((3, _))) {
            ErrorCode::OutOfRange
        } else {
            ErrorCode::TypeMismatch
        }));
    }
    let big: BigInt = read(value, ValueType::BigInt)?;
    let (v, exact) = big.get_i64();
    Ok(exact.then_some(v).ok_or(ErrorCode::OutOfRange))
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
    // Snapshot tag 2 preserves an unpaired surrogate without lossy UTF-8 conversion.
    if scan.coerce && !ty.is_variable() && matches!(container, Some((2, _))) {
        return Ok(Some(scan.invalid_conversion_text(index)));
    }
    if let Some(rules) = scan.contract.schema.exact_rules(index) {
        if let Some((9, descriptor)) = &container {
            let format: String = get(descriptor, 1)?;
            if format == rules.format() {
                let token: JsString<'_> = get(descriptor, 2)?;
                return Ok(scan.converted_text(index, token.into_utf8()?.as_str()?));
            }
        }
        if !scan.coerce || value_type != ValueType::String {
            return Ok(Some(TypeMismatch));
        }
    }
    let parsed = match (ty, value_type) {
        (_, ValueType::String) if scan.coerce && !ty.is_variable() => {
            let text: JsString<'_> = read(value, ValueType::String)?;
            return Ok(scan.converted_text(index, text.into_utf8()?.as_str()?));
        }
        (Utf8 | LargeUtf8, ValueType::String) => {
            let text: JsString<'_> = read(value, ValueType::String)?;
            return Ok(scan.text(index, text.into_utf8()?.as_str()?)?);
        }
        (Utf8 | LargeUtf8, ValueType::Object) if container.is_some_and(|(tag, _)| tag == 2) => {
            return Ok(Some(InvalidUnicode));
        }
        (Binary | LargeBinary, ValueType::Object) => {
            let Some((4, bytes)) = container else {
                return Ok(Some(TypeMismatch));
            };
            let bytes: Uint8ArraySlice<'_> = get(&bytes, 1)?;
            scan.capture_bytes(index, &bytes);
            return Ok(field
                .scalar_rules()
                .and_then(|rules| rules.check_binary(&bytes)));
        }
        (Bool, ValueType::Boolean) => ScalarValue::Boolean(read(value, value_type)?),
        (_, ValueType::Number) if scan.coerce && !ty.is_variable() => {
            let n: f64 = read(value, value_type)?;
            if !n.is_finite() {
                return Ok(Some(NonFinite));
            }
            match ty {
                Float32 | Float64 => ScalarValue::Float(n),
                Bool if n == 0.0 || n == 1.0 => ScalarValue::Boolean(n == 1.0),
                Bool if n.fract() != 0.0 => return Ok(Some(TypeMismatch)),
                Bool => return Ok(Some(OutOfRange)),
                _ => match licanius_engine::scalar_conversion::float_to_integer(n, ty.into()) {
                    Ok(v) => v,
                    Err(code) => return Ok(Some(code)),
                },
            }
        }
        (_, ValueType::BigInt) if scan.coerce && !ty.is_variable() => {
            let big: BigInt = read(value, value_type)?;
            let (signed, exact) = big.get_i64();
            let integer = if exact {
                signed as i128
            } else {
                let (negative, n, ok) = big.get_u64();
                if negative || !ok {
                    return Ok(Some(OutOfRange));
                }
                n as i128
            };
            match ty {
                Bool if matches!(integer, 0 | 1) => ScalarValue::Boolean(integer == 1),
                Bool => return Ok(Some(OutOfRange)),
                Float32 | Float64 => {
                    let f = integer as f64;
                    if f as i128 != integer {
                        return Ok(Some(PrecisionLoss));
                    }
                    ScalarValue::Float(f)
                }
                UInt8 | UInt16 | UInt32 | UInt64 if integer >= 0 => {
                    ScalarValue::Unsigned(integer as u64)
                }
                Int8 | Int16 | Int32 | Int64 if exact => ScalarValue::Signed(signed),
                _ => return Ok(Some(OutOfRange)),
            }
        }
        (_, ValueType::Number) => match parse_number(field, read(value, value_type)?) {
            Ok(n) => n,
            Err(code) => return Ok(Some(code)),
        },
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
        (_, ValueType::Object)
            if container.is_some_and(|(tag, _)| tag == 3)
                && (matches!(ty, Int64 | UInt64) || (scan.coerce && !ty.is_variable())) =>
        {
            return Ok(Some(OutOfRange));
        }
        _ => return Ok(Some(TypeMismatch)),
    };
    Ok(scan.scalar(index, parsed))
}

fn number(field: CompiledField<'_>, n: f64) -> Option<ErrorCode> {
    match parse_number(field, n) {
        Ok(v) => field.check_scalar(v),
        Err(code) => Some(code),
    }
}
fn parse_number(field: CompiledField<'_>, n: f64) -> Result<ScalarValue, ErrorCode> {
    use ErrorCode::*;
    use PrimitiveType::*;
    let ty = field.spec().primitive;
    let value = match ty {
        Float32 | Float64 => ScalarValue::Float(n),
        Int8 | Int16 | Int32 | UInt8 | UInt16 | UInt32 => {
            if !n.is_finite() {
                return Err(NonFinite);
            }
            if n.fract() != 0.0 {
                return Err(TypeMismatch);
            }
            if !(i32::MIN as f64..=u32::MAX as f64).contains(&n) {
                return Err(OutOfRange);
            }
            if matches!(ty, Int8 | Int16 | Int32) {
                ScalarValue::Signed(n as i64)
            } else if n < 0.0 {
                return Err(OutOfRange);
            } else {
                ScalarValue::Unsigned(n as u64)
            }
        }
        _ => return Err(TypeMismatch),
    };
    Ok(value)
}
