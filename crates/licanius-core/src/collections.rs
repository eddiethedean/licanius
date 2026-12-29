//! Physical collection checks run once per batch, independently of reachability.
use crate::CoreError;
use crate::nested_arrow::ScanError;
use arrow_array::{
    Array, ArrayRef, BinaryArray, LargeBinaryArray, MapArray, StructArray, UnionArray,
};
use arrow_schema::DataType;

use arrow_array::cast::AsArray;

/// Return the physical value and exclusive logical end of the covering run.
pub(crate) fn run(a: &dyn Array, i: usize) -> Option<(&dyn Array, usize, usize)> {
    macro_rules! lookup {
        ($t:ident) => {{
            let r = a.as_run_opt::<arrow_array::types::$t>()?;
            let ends = r.run_ends();
            let k = r.get_physical_index(i);
            Some((
                r.values().as_ref(),
                k,
                (ends.values()[k] as usize - ends.offset()).min(a.len()),
            ))
        }};
    }
    let DataType::RunEndEncoded(end, _) = a.data_type() else {
        return None;
    };
    match end.data_type() {
        DataType::Int16 => lookup!(Int16Type),
        DataType::Int32 => lookup!(Int32Type),
        DataType::Int64 => lookup!(Int64Type),
        _ => None,
    }
}

fn encoded_values(a: &dyn Array) -> Option<&dyn Array> {
    if let Some(d) = a.as_any_dictionary_opt() {
        return Some(d.values().as_ref());
    }
    macro_rules! child {
        ($t:ident) => {
            if let Some(r) = a.as_run_opt::<arrow_array::types::$t>() {
                return Some(r.values().as_ref());
            }
        };
    }
    child!(Int16Type);
    child!(Int32Type);
    child!(Int64Type);
    None
}

/// Resolve a checked logical coordinate without decoding an array. Stop at a
/// null key before inspecting its payload, even if its values are encoded.
pub(crate) fn resolve(mut a: &dyn Array, mut i: usize) -> Result<(&dyn Array, usize), ScanError> {
    loop {
        if i >= a.len() {
            return Err(ScanError::Storage("invalid encoded reference"));
        }
        match a.data_type() {
            DataType::Dictionary(..) => {
                if a.is_null(i) {
                    break;
                }
                let d = a.as_any_dictionary();
                macro_rules! key {
                    ($($t:ident),*) => { $(if let Some(k)=d.keys().as_any().downcast_ref::<arrow_array::$t>() {
                        usize::try_from(k.value(i)).ok()
                    } else)* {None} }
                }
                i = key!(
                    Int8Array,
                    Int16Array,
                    Int32Array,
                    Int64Array,
                    UInt8Array,
                    UInt16Array,
                    UInt32Array,
                    UInt64Array
                )
                .ok_or(ScanError::Storage("invalid dictionary index"))?;
                a = d.values().as_ref();
            }
            DataType::RunEndEncoded(..) => {
                (a, i, _) = run(a, i).ok_or(ScanError::Storage("invalid run"))?;
            }
            _ => break,
        }
    }
    Ok((a, i))
}

pub(crate) fn children(array: &dyn Array, mut visit: impl FnMut(&dyn Array)) -> bool {
    let any = array.as_any();
    if let Some(child) = encoded_values(array) {
        visit(child)
    } else if let Some(s) = any.downcast_ref::<StructArray>() {
        for c in s.columns() {
            visit(c.as_ref())
        }
    } else if let Some(m) = any.downcast_ref::<MapArray>() {
        visit(m.entries())
    } else if let Some(u) = any.downcast_ref::<UnionArray>() {
        for (id, _) in u.fields().iter() {
            visit(u.child(id).as_ref())
        }
    } else {
        macro_rules! list {
            ($($t:ident),*) => {
                $(
                    if let Some(a) = any.downcast_ref::<arrow_array::$t>() {
                        visit(a.values().as_ref());
                        return true
                    }
                )*
            }
        }
        list!(
            ListArray,
            LargeListArray,
            FixedSizeListArray,
            ListViewArray,
            LargeListViewArray
        );
        return false;
    }
    true
}

pub fn key_null(mut a: &dyn Array, mut i: usize) -> bool {
    loop {
        let Ok(pair) = resolve(a, i) else {
            return true;
        };
        (a, i) = pair;
        let Some(u) = a.as_any().downcast_ref::<UnionArray>() else {
            break;
        };
        a = u.child(u.type_id(i)).as_ref();
        i = u.value_offset(i);
    }
    a.data_type() == &DataType::Null || a.is_null(i)
}

pub(crate) fn check(array: &dyn Array) -> Result<(), ScanError> {
    if let Some(map) = array.as_any().downcast_ref::<MapArray>() {
        let key = map.keys().as_ref();
        if map.entries().null_count() != 0
            || key.null_count() != 0
            || (matches!(
                key.data_type(),
                DataType::Null
                    | DataType::Union(..)
                    | DataType::Dictionary(..)
                    | DataType::RunEndEncoded(..)
            ) && (0..key.len()).any(|i| key_null(key, i)))
        {
            return Err(ScanError::Storage("null Arrow map entry or key"));
        }
    }
    if let Some(u) = array.as_any().downcast_ref::<UnionArray>()
        && let Some(offsets) = u.offsets()
    {
        let mut prev = [-1; 128];
        for (&id, &offset) in u.type_ids().iter().zip(offsets.iter()) {
            let slot = prev
                .get_mut(id as usize)
                .ok_or(ScanError::Storage("invalid union ID"))?;
            if offset <= *slot {
                return Err(ScanError::Storage(
                    "dense union offsets must increase per child",
                ));
            }
            *slot = offset;
        }
    }
    let mut result = Ok(());
    children(array, |a| {
        if result.is_ok() {
            result = check(a)
        }
    });
    result
}

pub(crate) fn list_range(
    array: &dyn Array,
    i: usize,
) -> Result<(&ArrayRef, usize, usize), ScanError> {
    let any = array.as_any();
    macro_rules! offsets {
        ($($t:ident),*) => {
            $(
                if let Some(a) = any.downcast_ref::<arrow_array::$t>() {
                    let o = a.value_offsets();
                    return Ok((a.values(), o[i] as usize, o[i + 1] as usize))
                }
            )*
        }
    }
    offsets!(ListArray, LargeListArray);
    if let Some(a) = any.downcast_ref::<arrow_array::FixedSizeListArray>() {
        let w = a.value_length() as usize;
        return Ok((a.values(), i * w, (i + 1) * w));
    }
    macro_rules! views {
        ($($t:ident),*) => {
            $(
                if let Some(a) = any.downcast_ref::<arrow_array::$t>() {
                    let start = a.value_offsets()[i] as usize;
                    let end = start.checked_add(a.value_sizes()[i] as usize)
                        .ok_or(ScanError::Storage("invalid list view range"))?;
                    return Ok((a.values(), start, end))
                }
            )*
        }
    }
    views!(ListViewArray, LargeListViewArray);
    Err(ScanError::Storage("nested Arrow list layout mismatch"))
}

// Map offsets are signed i32. The high bit of each index can hold the
// duplicate flag during the second, in-place sort back to occurrence order.
pub(crate) const DUP: u32 = 1 << 31;
pub(crate) fn duplicates(
    keys: &dyn Array,
    start: usize,
    len: usize,
) -> Result<Vec<u32>, ScanError> {
    let mut indices = Vec::new();
    indices
        .try_reserve_exact(len)
        .map_err(|_| ScanError::Core(CoreError::Reservation("map key indices")))?;
    indices.extend(0..len as u32);
    fn mark<'a, T: Ord + 'a>(v: &mut [u32], key: impl Fn(usize) -> T) {
        v.sort_unstable_by_key(|&i| (key(i as usize), i));
        for i in (1..v.len()).rev() {
            if key(v[i] as usize) == key(v[i - 1] as usize) {
                v[i] |= DUP
            }
        }
        v.sort_unstable_by_key(|i| i & !DUP);
    }
    // The physical pass already checked every key and excluded logical nulls.
    let logical = |i| resolve(keys, start + i).expect("checked map key").1;
    let any = resolve(keys, start)?.0.as_any();
    macro_rules! integers {
        ($($t:ident),*) => {
            $(
                if let Some(a) = any.downcast_ref::<arrow_array::$t>() {
                    mark(&mut indices, |i| a.value(logical(i)));
                    return Ok(indices)
                }
            )*
        }
    }
    integers!(
        Int8Array,
        Int16Array,
        Int32Array,
        Int64Array,
        UInt8Array,
        UInt16Array,
        UInt32Array,
        UInt64Array
    );
    if let Some(a) = any.downcast_ref::<arrow_array::StringArray>() {
        mark(&mut indices, |i| a.value(logical(i)))
    } else if let Some(a) = any.downcast_ref::<arrow_array::LargeStringArray>() {
        mark(&mut indices, |i| a.value(logical(i)))
    } else if let Some(a) = any.downcast_ref::<BinaryArray>() {
        mark(&mut indices, |i| a.value(logical(i)))
    } else if let Some(a) = any.downcast_ref::<LargeBinaryArray>() {
        mark(&mut indices, |i| a.value(logical(i)))
    } else {
        return Err(ScanError::Storage("unsupported map uniqueness domain"));
    }
    Ok(indices)
}
