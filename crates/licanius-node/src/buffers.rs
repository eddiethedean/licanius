//! Checked import of independent CPU array descriptors. JavaScript owns the
//! views for the synchronous call. Copy into aligned, Rust-owned buffers one
//! batch at a time, after charging every occurrence (including dictionaries).
use crate::{
    Options,
    error::{Result, input, limit, reserve},
};
use arrow_array::{RecordBatch, RecordBatchOptions, make_array};
use arrow_buffer::{BooleanBuffer, Buffer, NullBuffer};
use arrow_data::{ArrayData, BufferSpec, layout};
use arrow_schema::{DataType as D, Field, Schema, UnionFields, UnionMode};
use licanius_core::{
    byte_views::ImportedBatch,
    exact::{ExactLayout, FORMAT_METADATA},
    extensions::{LEVEL, NAME, PAYLOAD, wrap_dictionary},
};
use napi::bindgen_prelude::Uint8Array;
use serde_json::Value;
use std::sync::Arc;

// An Arrow Field stores text. Retain malformed UTF-8 separately so projection
// can ignore the payload without conflating it with an absent or empty key.
pub const INVALID_NAME: &str = "licanius:invalid_name";
pub const INVALID_PAYLOAD: &str = "licanius:invalid_payload";

pub struct Direct {
    batches: std::vec::IntoIter<Value>,
    views: Vec<Uint8Array>,
    pub schema: Arc<Schema>,
    pub scratch: usize,
    pub bytes: usize,
}

fn list(val: &Value) -> Result<&[Value]> {
    val.as_array()
        .map(Vec::as_slice)
        .ok_or_else(|| input("expected buffer descriptor array"))
}
fn index(val: &Value) -> Result<usize> {
    val.as_u64()
        .filter(|&x| x <= i32::MAX as u64)
        .map(|x| x as usize)
        .ok_or_else(|| input("invalid buffer descriptor index"))
}
fn string(val: &Value) -> Result<&str> {
    val.as_str()
        .ok_or_else(|| input("invalid buffer descriptor text"))
}

fn decode_field(v: &Value, depth: usize) -> Result<Field> {
    if depth > 32 {
        return Err(input("excessive schema depth"));
    }
    let format = string(&v["format"])?;
    let name = string(&v["name"])?;
    let nullable = v["nullable"]
        .as_bool()
        .ok_or_else(|| input("invalid nullability flag"))?;
    let children = list(&v["children"])?
        .iter()
        .map(|x| decode_field(x, depth + 1).map(Arc::new))
        .collect::<Result<Vec<_>>>()?;
    let mut exact = None;
    let ty = match (format, &children[..]) {
        ("+s", _) => D::Struct(children.into()),
        ("+l", [c]) => D::List(c.clone()),
        ("+L", [c]) => D::LargeList(c.clone()),
        ("+vl", [c]) => D::ListView(c.clone()),
        ("+vL", [c]) => D::LargeListView(c.clone()),
        ("+r", [ends, values])
            if !ends.is_nullable()
                && matches!(ends.data_type(), D::Int16 | D::Int32 | D::Int64) =>
        {
            D::RunEndEncoded(ends.clone(), values.clone())
        }
        ("+m", [entries])
            if !entries.is_nullable()
                && matches!(entries.data_type(),D::Struct(fields) if fields.len()==2 && !fields[0].is_nullable()) =>
        {
            D::Map(entries.clone(), v["keysSorted"] == true)
        }
        (s, [c]) if s.starts_with("+w:") => D::FixedSizeList(c.clone(), width(&s[3..])?),
        (s, _) if s.starts_with("+ud:") || s.starts_with("+us:") => {
            let ids = s[4..]
                .split(',')
                .map(|id| {
                    id.parse::<i8>()
                        .ok()
                        .filter(|&n| n >= 0)
                        .ok_or_else(|| input("invalid union ID"))
                })
                .collect::<Result<Vec<_>>>()?;
            if ids.len() != children.len() {
                return Err(input("invalid union children"));
            }
            D::Union(
                UnionFields::try_new(ids, children).map_err(|_| input("invalid union fields"))?,
                if s.starts_with("+ud") {
                    UnionMode::Dense
                } else {
                    UnionMode::Sparse
                },
            )
        }
        (_, []) => match format {
            "n" => D::Null,
            "b" => D::Boolean,
            "c" => D::Int8,
            "C" => D::UInt8,
            "s" => D::Int16,
            "S" => D::UInt16,
            "i" => D::Int32,
            "I" => D::UInt32,
            "l" => D::Int64,
            "L" => D::UInt64,
            "e" => D::Float16,
            "f" => D::Float32,
            "g" => D::Float64,
            "u" => D::Utf8,
            "U" => D::LargeUtf8,
            "vu" => D::Utf8View,
            "z" => D::Binary,
            "Z" => D::LargeBinary,
            "vz" => D::BinaryView,
            s if s.starts_with("w:") => D::FixedSizeBinary(width(&s[2..])?),
            s => {
                let layout = ExactLayout::parse(s)
                    .map_err(input)?
                    .ok_or_else(|| input("unsupported Arrow buffer format"))?;
                exact = Some(s);
                D::FixedSizeBinary(layout.kind.stride() as i32)
            }
        },
        _ => return Err(input("invalid Arrow buffer storage")),
    };
    let mut field = Field::new(name, ty, nullable);
    if !v["dictionary"].is_null() {
        if !field.data_type().is_integer() {
            return Err(input("invalid dictionary key"));
        }
        let mut child = decode_field(&v["dictionary"], depth + 1)?;
        wrap_dictionary(&mut child);
        let ty = D::Dictionary(
            Box::new(field.data_type().clone()),
            Box::new(child.data_type().clone()),
        );
        field = child
            .with_name(name)
            .with_nullable(nullable)
            .with_data_type(ty);
    }
    if let Some(s) = exact {
        field.metadata_mut().insert(FORMAT_METADATA, s);
    }
    for pair in list(&v["metadata"])? {
        let key = string(&pair[0])?;
        if !matches!(key, NAME | PAYLOAD)
            || field.metadata().contains_key(key)
            || field.metadata().contains_key(LEVEL)
        {
            return Err(input("duplicate or misplaced reserved Arrow metadata"));
        }
        if pair[1].is_null() {
            field.metadata_mut().insert(
                if key == NAME {
                    INVALID_NAME
                } else {
                    INVALID_PAYLOAD
                },
                "",
            );
            field.metadata_mut().insert(key, "");
        } else {
            field.metadata_mut().insert(key, string(&pair[1])?);
        }
    }
    Ok(field)
}
fn width(s: &str) -> Result<i32> {
    s.parse::<i32>()
        .ok()
        .filter(|&n| n >= 0)
        .ok_or_else(|| input("invalid fixed width"))
}

impl Direct {
    pub fn new(
        descriptor: String,
        views: Vec<Uint8Array>,
        options: Options,
        base: usize,
    ) -> Result<Self> {
        let bytes = views.iter().try_fold(0usize, |n, v| {
            n.checked_add(v.len())
                .ok_or_else(|| input("buffer byte count overflow"))
        })?;
        if bytes > options.max_ipc_bytes {
            return Err(limit("maxIpcBytes", options.max_ipc_bytes));
        }
        // Covers the transient UTF-8 descriptor, parsed nodes and Arrow headers.
        let overhead = descriptor
            .len()
            .checked_mul(24)
            .and_then(|n| n.checked_add(views.len().checked_mul(256)?))
            .ok_or_else(|| input("buffer workspace overflow"))?;
        reserve(
            base.checked_add(overhead)
                .ok_or_else(|| input("buffer workspace overflow"))?,
            options.memory_budget,
        )?;
        let mut doc: Value =
            serde_json::from_str(&descriptor).map_err(|_| input("invalid buffer descriptors"))?;
        let fields = list(&doc["fields"])?
            .iter()
            .map(|v| decode_field(v, 1))
            .collect::<Result<Vec<_>>>()?;
        let batches = std::mem::take(
            doc["batches"]
                .as_array_mut()
                .ok_or_else(|| input("missing batches"))?,
        );
        if batches.len() > options.max_batches {
            return Err(limit("maxBatches", options.max_batches));
        }
        Ok(Self {
            schema: Arc::new(Schema::new(fields)),
            scratch: overhead,
            bytes,
            batches: batches.into_iter(),
            views,
        })
    }

    pub fn next(
        &mut self,
        projection: Option<&[usize]>,
        base: usize,
        budget: usize,
    ) -> Result<Option<(ImportedBatch, usize)>> {
        let Some(batch) = self.batches.next() else {
            return Ok(None);
        };
        let rows = index(&batch["length"])?;
        let columns = list(&batch["columns"])?;
        if columns.len() != self.schema.fields().len() {
            return Err(input("invalid column count"));
        }
        let mut used = base
            .checked_add(self.scratch)
            .ok_or_else(|| input("workspace overflow"))?;
        let mut copy = |id: &Value| -> Result<Buffer> {
            let view = self
                .views
                .get(index(id)?)
                .ok_or_else(|| input("missing buffer"))?;
            used = used
                .checked_add(view.len())
                .ok_or_else(|| input("buffer size overflow"))?;
            reserve(used, budget)?;
            Ok(Buffer::from_slice_ref(view.as_ref()))
        };
        let mut out = Vec::new();
        let mut fields = Vec::new();
        for (i, (v, f)) in columns.iter().zip(self.schema.fields()).enumerate() {
            let f = crate::ipc::decoder_field(f, false);
            let data = array(v, f.data_type(), &mut copy)?;
            if data.len() != rows {
                return Err(input("buffer column length mismatch"));
            }
            data.validate_full()
                .map_err(|_| input("invalid Arrow buffer contents"))?;
            let values = make_array(data);
            licanius_core::nested_arrow::check_physical(values.as_ref())?;
            if projection.is_none_or(|p| p.binary_search(&i).is_ok()) {
                fields.push(f);
                out.push(values);
            }
        }
        let batch = RecordBatch::try_new_with_options(
            Arc::new(Schema::new(fields)),
            out,
            &RecordBatchOptions::new().with_row_count(Some(rows)),
        )
        .map_err(|_| input("invalid Arrow buffer batch"))?;
        Ok(Some((
            ImportedBatch {
                batch,
                views: Default::default(),
            },
            used,
        )))
    }
}

// Arrow validates text and view descriptors even for null slots. Clear only
// the unspecified spans in our aligned copy. The original views may be shared.
fn clear_masked(ty: &D, buffers: &mut [Buffer], offset: usize, nulls: &NullBuffer) -> Result<()> {
    let (target, offsets) = match (ty, buffers) {
        (D::Utf8 | D::LargeUtf8, [offsets, values]) => (values, Some(offsets)),
        (D::Utf8View | D::BinaryView, [slots, ..]) => (slots, None),
        _ => return Ok(()),
    };
    let mut data = std::mem::take(target)
        .into_mutable()
        .map_err(|_| input("expected owned buffer"))?;
    let position = |i: usize| -> Result<usize> {
        let i = offset + i;
        match offsets.as_deref() {
            Some(b) if matches!(ty, D::Utf8) => b.typed_data::<i32>().get(i).map(|&n| n as usize),
            Some(b) => b.typed_data::<i64>().get(i).map(|&n| n as usize),
            None => i.checked_mul(16),
        }
        .ok_or_else(|| input("short Arrow offset buffer"))
    };
    // Keep clearing work linear even before Arrow validates every offset.
    let mut previous_end = 0;
    for i in 0..nulls.len() {
        if nulls.is_null(i) {
            let start = position(i)?;
            if start < previous_end {
                return Err(input("non-monotonic Arrow offsets"));
            }
            previous_end = position(i + 1)?;
            data.as_slice_mut()
                .get_mut(start..previous_end)
                .ok_or_else(|| input("invalid masked Arrow span"))?
                .fill(0);
        }
    }
    *target = data.into();
    Ok(())
}

fn array(v: &Value, ty: &D, copy: &mut impl FnMut(&Value) -> Result<Buffer>) -> Result<ArrayData> {
    let len = index(&v["length"])?;
    let offset = index(&v["offset"])?;
    let raw = list(&v["children"])?;
    let expected: Vec<&D> = match ty {
        D::Struct(fields) => fields.iter().map(|f| f.data_type()).collect(),
        D::Union(fields, _) => fields.iter().map(|(_, f)| f.data_type()).collect(),
        D::List(c)
        | D::LargeList(c)
        | D::FixedSizeList(c, _)
        | D::ListView(c)
        | D::LargeListView(c)
        | D::Map(c, _) => vec![c.data_type()],
        D::RunEndEncoded(e, c) => vec![e.data_type(), c.data_type()],
        _ => vec![],
    };
    if raw.len() != expected.len() {
        return Err(input("invalid child count"));
    }
    let mut children = raw
        .iter()
        .zip(expected)
        .map(|(v, t)| array(v, t, copy))
        .collect::<Result<Vec<_>>>()?;
    if let D::Dictionary(_, values) = ty {
        children.push(array(&v["dictionary"], values, copy)?);
    } else if !v["dictionary"].is_null() {
        return Err(input("unexpected dictionary values"));
    }
    let nulls = if v["validity"].is_null() {
        None
    } else {
        if matches!(ty, D::RunEndEncoded(..) | D::Union(..) | D::Null) {
            return Err(input("unexpected validity bitmap"));
        }
        let bits = copy(&v["validity"])?;
        let bit = index(&v["validityOffset"])?;
        if (bit + len).div_ceil(8) > bits.len() {
            return Err(input("short validity bitmap"));
        }
        Some(NullBuffer::new(BooleanBuffer::new(bits, bit, len)))
    };
    let mut buffers = list(&v["buffers"])?
        .iter()
        .map(copy)
        .collect::<Result<Vec<_>>>()?;
    // Arrow's typed_data requires complete elements, even for trailing
    // bytes outside the logical slice. FixedSizeBinary is byte-addressed.
    if !matches!(ty, D::FixedSizeBinary(_)) {
        for (spec, buffer) in layout(ty).buffers.iter().zip(&buffers) {
            if let BufferSpec::FixedWidth { byte_width, .. } = spec
                && !buffer.len().is_multiple_of(*byte_width)
            {
                return Err(input("partial Arrow buffer element"));
            }
        }
    }
    if let Some(mask) = nulls.as_ref().filter(|n| n.null_count() != 0) {
        clear_masked(ty, &mut buffers, offset, mask)?;
    }
    let data = ArrayData::builder(ty.clone())
        .len(len)
        .offset(offset)
        .buffers(buffers)
        .child_data(children)
        .nulls(nulls)
        .build()
        .map_err(|_| input("invalid Arrow array descriptor"))?;
    if let D::Union(fields, mode) = ty {
        for i in 0..len {
            let id = data.buffers()[0][offset + i] as i8;
            let (idx, _) = fields
                .iter()
                .enumerate()
                .find(|(_, (k, _))| *k == id)
                .ok_or_else(|| input("unknown union id"))?;
            let slot = if *mode == UnionMode::Dense {
                data.buffers()[1].typed_data::<i32>()[offset + i] as usize
            } else {
                offset + i
            };
            if slot >= data.child_data()[idx].len() {
                return Err(input("invalid union reference"));
            }
        }
    }
    Ok(data)
}
