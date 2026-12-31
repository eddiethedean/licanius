//! Closed v1 extension declarations, separate from incoming Arrow metadata.
use crate::{
    declaration::{Object, array, keys, narrow, object, tag, text},
    error::{Result, schema},
};
use licanius_engine::nested::Extension;
use serde_json::Value;
use std::collections::HashSet;

fn size(v: &Value) -> Result<i32> {
    if tag(object(v)?)? != "i64" {
        return Err(schema("expected a tagged i64"));
    }
    let n = narrow::<i32>(v)?;
    if n < 0 {
        return Err(schema("negative tensor dimension"));
    }
    Ok(n)
}
fn children<'a>(ty: &'a Value, names: [&str; 2]) -> Result<[&'a Value; 2]> {
    keys(object(ty)?, &["kind", "extra", "fields", "excluded"], &[])?;
    let fields = array(&ty["fields"])?;
    if ty["kind"] != "struct"
        || ty["extra"] != "forbid"
        || !array(&ty["excluded"])?.is_empty()
        || fields.len() != 2
    {
        return Err(schema("invalid extension storage struct"));
    }
    for (f, name) in fields.iter().zip(names) {
        let rules = array(&f["rules"])?;
        if f["name"] != name
            || f["nullable"] != false
            || !f["alias"].is_null()
            || f.get("format").is_some()
            || (!rules.is_empty()
                && (name != "offset_minutes"
                    || rules.len() != 1
                    || !matches!(rules[0]["kind"].as_str(), Some("dictionary" | "run_end"))))
        {
            return Err(schema("invalid extension storage field"));
        }
    }
    Ok([&fields[0]["type"], &fields[1]["type"]])
}

pub fn canonicalize(entry: &mut Value) -> Result<()> {
    keys(
        object(entry)?,
        &["kind", "name", "parameters", "storage"],
        &[],
    )?;
    keys(object(&entry["storage"])?, &["type", "rules"], &[])?;
    let name = text(&entry["name"])?;
    let ty = &entry["storage"]["type"];
    let kind = tag(object(ty)?)?;
    let rules = array(&entry["storage"]["rules"])?;
    if kind == "extension"
        || !rules.is_empty()
            && (name != "arrow.opaque"
                || rules.len() != 1
                || !matches!(
                    rules[0]["kind"].as_str(),
                    Some("dictionary" | "run_end" | "encoding_chain")
                ))
    {
        return Err(schema("invalid extension storage encoding"));
    }
    let params = object(&entry["parameters"])?;
    match name {
        "arrow.json" if matches!(kind, "utf8" | "largeutf8" | "utf8view") => {
            keys(params, &[], &[])?
        }
        "arrow.bool8" if kind == "int8" => keys(params, &[], &[])?,
        "arrow.uuid" if kind == "fixedsizebinary" && size(&ty["byte_width"])? == 16 => {
            keys(params, &[], &[])?
        }
        "arrow.opaque" => {
            keys(params, &["vendor_name", "type_name"], &[])?;
            text(&params["vendor_name"])?;
            text(&params["type_name"])?;
        }
        "arrow.timestamp_with_offset" => {
            keys(params, &[], &[])?;
            let [ts, offset] = children(ty, ["timestamp", "offset_minutes"])?;
            if ts["kind"] != "timestamp" || ts["timezone"] != "UTC" || offset["kind"] != "int16" {
                return Err(schema("invalid timestamp with offset storage"));
            }
        }
        "arrow.fixed_shape_tensor" | "arrow.variable_shape_tensor" => {
            let rank = if name == "arrow.fixed_shape_tensor" {
                keys(params, &["shape"], &["dim_names", "permutation"])?;
                let dims = array(&params["shape"])?
                    .iter()
                    .map(size)
                    .collect::<Result<Vec<_>>>()?;
                let width = if dims.contains(&0) {
                    Some(0)
                } else {
                    dims.iter().copied().try_fold(1i32, i32::checked_mul)
                };
                if kind != "fixedsizelist" || width != Some(size(&ty["list_size"])?) {
                    return Err(schema("invalid tensor width"));
                }
                dims.len()
            } else {
                keys(params, &[], &["dim_names", "permutation", "uniform_shape"])?;
                let [data, shape] = children(ty, ["data", "shape"])?;
                if data["kind"] != "list"
                    || shape["kind"] != "fixedsizelist"
                    || shape["item"]["type"]["kind"] != "int32"
                    || shape["item"]["nullable"] != false
                    || !array(&shape["item"]["rules"])?.is_empty()
                {
                    return Err(schema("invalid tensor storage"));
                }
                size(&shape["list_size"])? as usize
            };
            if rank == 0 {
                return Err(schema("empty tensor rank"));
            }
            let mut identity = true;
            let mut varying = true;
            for (key, values) in params {
                let values = array(values)?;
                if values.len() != rank {
                    return Err(schema("inconsistent tensor rank"));
                }
                let mut seen = HashSet::new();
                for (i, value) in values.iter().enumerate() {
                    match key.as_str() {
                        "dim_names" => {
                            text(value)?;
                        }
                        "permutation" => {
                            let axis = size(value)? as usize;
                            if axis >= rank || !seen.insert(axis) {
                                return Err(schema("invalid tensor permutation"));
                            }
                            identity &= axis == i;
                        }
                        "uniform_shape" if !value.is_null() => {
                            size(value)?;
                            varying = false;
                        }
                        _ => {}
                    }
                }
            }
            let params = entry["parameters"].as_object_mut().unwrap();
            if identity {
                params.remove("permutation");
            }
            if varying {
                params.remove("uniform_shape");
            }
        }
        _ => return Err(schema("unknown Arrow extension or incompatible storage")),
    }
    Ok(())
}

pub fn descriptor(entry: &Object, rules: &[Value], placement: usize) -> Result<Box<Extension>> {
    let name = text(&entry["name"])?.to_owned();
    let equal = match rules {
        [] => None,
        [r] if name == "arrow.bool8" && r["kind"] == "eq" => {
            keys(object(r)?, &["kind", "value"], &[])?;
            Some(
                r["value"]
                    .as_bool()
                    .ok_or_else(|| schema("Bool8 equality requires a boolean"))?,
            )
        }
        _ => return Err(schema("invalid extension rule")),
    };
    let mut parameters = entry["parameters"].clone();
    let mut uniform = Vec::new();
    for (key, value) in parameters
        .as_object_mut()
        .ok_or_else(|| schema("invalid extension parameters"))?
    {
        if matches!(key.as_str(), "shape" | "uniform_shape" | "permutation") {
            for dim in value
                .as_array_mut()
                .ok_or_else(|| schema("invalid dimensions"))?
            {
                let n = if dim.is_null() {
                    None
                } else {
                    Some(size(dim)?)
                };
                if key == "uniform_shape" {
                    uniform.push(n);
                }
                *dim = Value::from(n);
            }
        }
    }
    Ok(Box::new(Extension {
        name,
        parameters: parameters.to_string(),
        placement,
        uniform,
        equal,
    }))
}
