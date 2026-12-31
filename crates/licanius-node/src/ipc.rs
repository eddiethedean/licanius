//! Read one bounded uncompressed Arrow IPC stream. Arrow's checked decoder
//! owns the array construction. This layer checks IPC framing and preserves
//! exact physical metadata before choosing each decoder layout.
use std::{collections::HashMap, sync::Arc};

use arrow_array::ArrayRef;
use arrow_buffer::{Buffer, bit_chunk_iterator::UnalignedBitChunk};
use arrow_ipc::{self as ipc, MessageHeader, MetadataVersion, Type, reader};
use arrow_schema::{
    DataType, Field, Schema, UnionFields, UnionMode, extension::EXTENSION_TYPE_NAME_KEY,
};
use flatbuffers::VerifierOptions;
use licanius_core::byte_views::{ImportedBatch, ViewBuffers, present_bytes};
use licanius_core::exact::{ExactLayout, FORMAT_METADATA};

use crate::{
    Options,
    error::{Result, fail, input, limit, reserve},
};

const CONTINUATION: &[u8] = &[0xff; 4];
const MAX_SCHEMA_FIELDS: usize = 4096;
const MAX_SCHEMA_DEPTH: usize = 32;

pub struct Stream {
    direct: Option<crate::buffers::Direct>,
    snapshot: Buffer,
    offset: usize,
    fields: Arc<Schema>,
    decode_schema: Arc<Schema>,
    dictionary_fields: HashMap<i64, DictionaryField>,
    dictionaries: HashMap<i64, ArrayRef>,
    dictionary_bytes: HashMap<i64, usize>,
    options: Options,
    batches: usize,
    pub metadata_bytes: usize,
    pub peak_decoder_bytes: usize,
    pub alignment_copy_bytes: usize,
    pub peak_managed_bytes: usize,
    pub batch_managed_bytes: usize,
}

struct DictionaryField {
    field: Arc<Field>,
    // Skipped dictionaries need a length for index checks without materialization.
    len: Option<usize>,
    // Map keys must resolve through dictionaries even under projection.
    key_values: Option<ArrayRef>,
}

struct Frame<'a> {
    message: ipc::Message<'a>,
    body: Buffer,
    metadata_bytes: usize,
}

fn next_frame<'a>(bytes: &'a Buffer, offset: &mut usize) -> Result<Option<Frame<'a>>> {
    let prefix = bytes
        .get(*offset..)
        .and_then(|rest| rest.get(..8))
        .ok_or_else(|| input("truncated IPC frame header"))?;
    if &prefix[..4] != CONTINUATION {
        let code = if *offset == 0 && bytes.starts_with(b"ARROW1") {
            "unsupported_ipc_transport"
        } else {
            "invalid_ipc"
        };
        return Err(fail(code, "expected Arrow IPC stream framing"));
    }
    let metadata = usize::try_from(i32::from_le_bytes(prefix[4..].try_into().unwrap()))
        .map_err(|_| input("negative IPC metadata size"))?;
    *offset += 8;
    if metadata == 0 {
        if *offset != bytes.len() {
            return Err(input("bytes after IPC end marker"));
        }
        return Ok(None);
    }
    let header = bytes
        .get(*offset..)
        .and_then(|rest| rest.get(..metadata))
        .ok_or_else(|| input("truncated IPC metadata"))?;
    let verifier = VerifierOptions {
        max_depth: 96,
        max_tables: 65_536,
        max_apparent_size: metadata.saturating_mul(16),
        ..Default::default()
    };
    let message = ipc::root_as_message_with_opts(&verifier, header)
        .map_err(|_| input("invalid IPC message metadata"))?;
    if message.version() != MetadataVersion::V5 {
        return Err(fail(
            "unsupported_ipc_version",
            "expected Arrow IPC V5 metadata",
        ));
    }
    let body_len =
        usize::try_from(message.bodyLength()).map_err(|_| input("negative IPC body size"))?;
    *offset += metadata;
    if body_len > bytes.len() - *offset {
        return Err(input("truncated IPC message body"));
    }
    let body = bytes.slice_with_length(*offset, body_len);
    *offset += body_len;
    Ok(Some(Frame {
        message,
        body,
        metadata_bytes: metadata,
    }))
}

#[expect(deprecated, reason = "match IPC dictionary ids before projection")]
fn uses_dictionary(field: &Field, id: i64, keys_only: bool) -> bool {
    fn nested(ty: &DataType, id: i64, keys_only: bool) -> bool {
        use DataType::*;
        match ty {
            Struct(fields) => fields.iter().any(|f| uses_dictionary(f, id, keys_only)),
            Union(fields, _) => fields
                .iter()
                .any(|(_, f)| uses_dictionary(f, id, keys_only)),
            Map(entries, _) if keys_only => {
                let Struct(pair) = entries.data_type() else {
                    return false;
                };
                uses_dictionary(&pair[0], id, false) || uses_dictionary(&pair[1], id, true)
            }
            Map(f, _)
            | List(f)
            | LargeList(f)
            | ListView(f)
            | LargeListView(f)
            | FixedSizeList(f, _)
            | RunEndEncoded(_, f) => uses_dictionary(f, id, keys_only),
            Dictionary(_, v) => nested(v, id, keys_only),
            _ => false,
        }
    }
    (!keys_only && field.dict_id() == Some(id)) || nested(field.data_type(), id, keys_only)
}

impl Stream {
    pub fn open(bytes: &[u8], options: Options, scan_reservation: usize) -> Result<Self> {
        if bytes.len() > options.max_ipc_bytes {
            return Err(limit("maxIpcBytes", options.max_ipc_bytes));
        }
        // Retained transport snapshot is separate from managed scratch.
        let mut owned = Vec::new();
        owned
            .try_reserve_exact(bytes.len())
            .map_err(|_| fail("memory_budget", "could not reserve IPC snapshot"))?;
        owned.extend_from_slice(bytes);
        let snapshot = Buffer::from_vec(owned);
        let mut offset = 0;
        let frame =
            next_frame(&snapshot, &mut offset)?.ok_or_else(|| input("missing IPC schema"))?;
        let header = frame
            .message
            .header_as_schema()
            .filter(|_| frame.body.is_empty())
            .ok_or_else(|| input("expected the first IPC message to be a schema"))?;
        if header.endianness() != ipc::Endianness::Little || cfg!(target_endian = "big") {
            return Err(fail(
                "unsupported_ipc_transport",
                "expected little-endian IPC",
            ));
        }
        if header.features().is_some_and(|features| {
            features.iter().any(|feature| {
                !matches!(
                    feature,
                    ipc::Feature::UNUSED | ipc::Feature::DICTIONARY_REPLACEMENT
                )
            })
        }) {
            return Err(fail(
                "unsupported_ipc_transport",
                "unsupported IPC schema feature",
            ));
        }
        let raw_fields = header
            .fields()
            .ok_or_else(|| input("IPC schema has no field vector"))?;
        let mut count = 0;
        let mut metadata_bytes = frame.metadata_bytes;
        for field in raw_fields {
            count_fields(field, 1, &mut count, &mut metadata_bytes)?;
        }
        // Account for the schema and decoder field trees, name tables,
        // dictionary state, and message metadata before materializing either schema.
        let schema_bytes = metadata_bytes
            .checked_mul(4)
            .and_then(|bytes| bytes.checked_add(count * 512))
            .ok_or_else(|| input("IPC schema reservation overflow"))?;
        reserve(
            checked_sum(scan_reservation, schema_bytes)?,
            options.memory_budget,
        )?;
        if header.custom_metadata().is_some_and(|items| {
            items
                .iter()
                .any(|item| item.key() == Some(EXTENSION_TYPE_NAME_KEY))
        }) {
            return Err(input("IPC record root cannot be an extension"));
        }
        let mut dictionary_fields = HashMap::new();
        let fields = raw_fields
            .iter()
            .map(|raw| decode_field(raw, &mut dictionary_fields))
            .collect::<Result<Vec<_>>>()?;
        let decode_schema = Schema::new(
            fields
                .iter()
                .map(|field| decoder_field(field, true))
                .collect::<Vec<_>>(),
        );
        Ok(Self {
            direct: None,
            snapshot,
            offset,
            fields: Arc::new(Schema::new(fields)),
            decode_schema: Arc::new(decode_schema),
            dictionary_fields,
            dictionaries: HashMap::new(),
            dictionary_bytes: HashMap::new(),
            options,
            batches: 0,
            metadata_bytes: schema_bytes,
            peak_decoder_bytes: 0,
            alignment_copy_bytes: 0,
            peak_managed_bytes: scan_reservation + schema_bytes,
            batch_managed_bytes: 0,
        })
    }

    pub fn direct(source: crate::buffers::Direct, options: Options, base: usize) -> Self {
        let fields = source.schema.clone();
        Self {
            snapshot: Buffer::from_vec(Vec::<u8>::new()),
            offset: 0,
            fields: fields.clone(),
            decode_schema: fields,
            dictionary_fields: Default::default(),
            dictionaries: Default::default(),
            dictionary_bytes: Default::default(),
            options,
            batches: 0,
            metadata_bytes: source.scratch,
            peak_decoder_bytes: 0,
            alignment_copy_bytes: 0,
            peak_managed_bytes: base + source.scratch,
            batch_managed_bytes: 0,
            direct: Some(source),
        }
    }
    pub fn source_schema(&self) -> Arc<Schema> {
        Arc::clone(&self.fields)
    }

    pub fn next_batch(
        &mut self,
        scan_reservation: usize,
        projection: Option<&[usize]>,
    ) -> Result<Option<ImportedBatch>> {
        if let Some(source) = self.direct.as_mut() {
            let Some((batch, used)) =
                source.next(projection, scan_reservation, self.options.memory_budget)?
            else {
                return Ok(None);
            };
            self.peak_managed_bytes = self.peak_managed_bytes.max(used);
            self.batch_managed_bytes = used;
            return Ok(Some(batch));
        }
        loop {
            let Some(frame) = next_frame(&self.snapshot, &mut self.offset)? else {
                return Ok(None);
            };
            let dictionary = frame.message.header_as_dictionary_batch();
            let batch = if let Some(dictionary) = dictionary {
                dictionary
                    .data()
                    .ok_or_else(|| input("dictionary message has no record batch"))?
            } else {
                if frame.message.header_type() != MessageHeader::RecordBatch {
                    return Err(input("unexpected IPC message in the record stream"));
                }
                if self.batches == self.options.max_batches {
                    return Err(limit("maxBatches", self.options.max_batches));
                }
                frame
                    .message
                    .header_as_record_batch()
                    .ok_or_else(|| input("missing record batch metadata"))?
            };
            // Account for the maximum Arrow decoder allocation and charge
            // alignment copies separately from its temporary array metadata.
            let layout = if let Some(dictionary) = dictionary {
                let field = self
                    .dictionary_fields
                    .get(&dictionary.id())
                    .ok_or_else(|| input("undeclared IPC dictionary"))?;
                std::slice::from_ref(&field.field)
            } else {
                self.fields.fields().as_ref()
            };
            // Retain dependencies of selected columns and of discarded map
            // keys. Their logical nullability depends on dictionary values.
            let skip_dictionary = dictionary.is_some_and(|dictionary| {
                projection.is_some_and(|indices| {
                    !self.fields.fields().iter().enumerate().any(|(i, field)| {
                        uses_dictionary(field, dictionary.id(), indices.binary_search(&i).is_err())
                    })
                })
            });
            let has_views = batch
                .variadicBufferCounts()
                .is_some_and(|counts| !counts.is_empty());
            let mut rewrite = ViewLayout::default();
            let view_bytes = if has_views {
                // Reserve the filtered IPC descriptors, FlatBuffer builder and
                // retained variadic buffer handles before allocating either.
                let extra = frame
                    .metadata_bytes
                    .checked_mul(8)
                    .and_then(|n| n.checked_add(1024))
                    .ok_or_else(|| input("view metadata overflow"))?;
                reserve(
                    checked_sum(checked_sum(scan_reservation, self.metadata_bytes)?, extra)?,
                    self.options.memory_budget,
                )?;
                extra
            } else {
                0
            };
            let retained = self
                .dictionary_bytes
                .values()
                .try_fold(0usize, |sum, &bytes| checked_sum(sum, bytes))?;
            let base = checked_sum(scan_reservation, self.metadata_bytes)?;
            let mut decoder = DecoderBody {
                dictionary: dictionary.is_some(),
                budget: self.options.memory_budget,
                reserved: checked_sum(
                    checked_sum(base, retained)?,
                    checked_sum(frame.metadata_bytes, view_bytes)?,
                )?,
                copy: None,
            };
            let (alignment, descriptors) = check_batch(
                batch,
                &frame.body,
                layout,
                has_views.then_some(&mut rewrite),
                Some(&self.dictionary_fields),
                Some(&mut decoder),
                |index| {
                    if dictionary.is_some() {
                        skip_dictionary
                    } else {
                        projection.is_some_and(|indices| indices.binary_search(&index).is_err())
                    }
                },
            )?;
            let temp = checked_sum(frame.metadata_bytes, descriptors)?;
            let temp = checked_sum(temp, view_bytes)?;
            let temp = checked_sum(temp, decoder.copy.as_ref().map_or(0, Vec::len))?;
            let body = decoder.copy.map(Buffer::from_vec).unwrap_or(frame.body);
            let required = checked_sum(checked_sum(scan_reservation, self.metadata_bytes)?, temp)?;
            reserve(required, self.options.memory_budget)?;
            self.peak_managed_bytes = self.peak_managed_bytes.max(required);
            self.batch_managed_bytes = required;
            let mut peak = checked_sum(retained, checked_sum(temp, alignment)?)?;
            if let Some(dictionary) = dictionary {
                // check_batch has rejected a negative length.
                let added = batch.length() as usize;
                let state = self
                    .dictionary_fields
                    .get_mut(&dictionary.id())
                    .ok_or_else(|| input("undeclared IPC dictionary"))?;
                state.len = Some(if dictionary.isDelta() {
                    let base = state
                        .len
                        .ok_or_else(|| input("missing IPC dictionary base"))?;
                    checked_sum(base, added)?
                } else {
                    added
                });
                if skip_dictionary {
                    continue;
                }
                // Delta concatenation can coexist with both inputs. Bound the
                // complete dictionary and the overlap before invoking Arrow.
                let old = self
                    .dictionary_bytes
                    .get(&dictionary.id())
                    .copied()
                    .unwrap_or(0);
                let next = if dictionary.isDelta() {
                    checked_sum(old, body.len())?
                } else {
                    body.len()
                };
                let dictionaries = checked_sum(retained - old, next)?;
                if dictionaries > self.options.max_ipc_bytes {
                    return Err(limit("maxIpcBytes", self.options.max_ipc_bytes));
                }
                peak = checked_sum(peak, next)?;
                let live = checked_sum(
                    required,
                    checked_sum(checked_sum(retained, next)?, alignment)?,
                )?;
                reserve(live, self.options.memory_budget)?;
                self.peak_managed_bytes = self.peak_managed_bytes.max(live);
                reader::read_dictionary(
                    &body,
                    dictionary,
                    &self.decode_schema,
                    &mut self.dictionaries,
                    &MetadataVersion::V5,
                )
                .map_err(|_| input("invalid IPC dictionary data"))?;
                state.key_values = self.dictionaries.get(&dictionary.id()).cloned();
                self.dictionary_bytes.insert(dictionary.id(), next);
            } else {
                if retained != 0 {
                    let live = checked_sum(required, checked_sum(retained, alignment)?)?;
                    reserve(live, self.options.memory_budget)?;
                    self.peak_managed_bytes = self.peak_managed_bytes.max(live);
                    self.batch_managed_bytes = live;
                }
                let mut builder;
                let batch = if has_views {
                    builder = flatbuffers::FlatBufferBuilder::new();
                    rewrite.filtered(batch, &mut builder)?
                } else {
                    batch
                };
                let decoded = reader::read_record_batch(
                    &body,
                    batch,
                    Arc::clone(&self.decode_schema),
                    &self.dictionaries,
                    projection,
                    &MetadataVersion::V5,
                )
                .map_err(|_| input("invalid IPC record batch data"))?;
                self.peak_decoder_bytes = self.peak_decoder_bytes.max(peak);
                self.alignment_copy_bytes = checked_sum(self.alignment_copy_bytes, alignment)?;
                self.batches += 1;
                return Ok(Some(ImportedBatch {
                    batch: decoded,
                    views: rewrite.views,
                }));
            }
            self.peak_decoder_bytes = self.peak_decoder_bytes.max(peak);
            self.alignment_copy_bytes = checked_sum(self.alignment_copy_bytes, alignment)?;
        }
    }

    /// A readable mismatch does not need to decode values. Still require a
    /// single well-framed stream and enforce transport and batch bounds.
    pub fn finish_metadata(&self) -> Result<()> {
        if self.direct.is_some() {
            return Ok(());
        }
        let mut offset = self.offset;
        let mut batches = 0;
        while let Some(frame) = next_frame(&self.snapshot, &mut offset)? {
            if let Some(batch) = frame.message.header_as_record_batch() {
                check_batch(
                    batch,
                    &frame.body,
                    self.fields.fields(),
                    None,
                    None,
                    None,
                    |_| false,
                )?;
                batches += 1;
                if batches > self.options.max_batches {
                    return Err(limit("maxBatches", self.options.max_batches));
                }
            } else if let Some(dict) = frame.message.header_as_dictionary_batch() {
                let field = self
                    .dictionary_fields
                    .get(&dict.id())
                    .ok_or_else(|| input("undeclared IPC dictionary"))?;
                check_batch(
                    dict.data()
                        .ok_or_else(|| input("missing dictionary batch metadata"))?,
                    &frame.body,
                    std::slice::from_ref(&field.field),
                    None,
                    None,
                    None,
                    |_| false,
                )?;
            } else {
                return Err(input("unexpected IPC message in the record stream"));
            }
        }
        Ok(())
    }
}

fn checked_sum(a: usize, b: usize) -> Result<usize> {
    a.checked_add(b)
        .ok_or_else(|| input("IPC allocation size overflow"))
}

fn count_fields(
    field: ipc::Field<'_>,
    depth: usize,
    count: &mut usize,
    bytes: &mut usize,
) -> Result<()> {
    *count += 1;
    if depth > MAX_SCHEMA_DEPTH || *count > MAX_SCHEMA_FIELDS {
        return Err(input("IPC schema exceeds its field or depth limit"));
    }
    // FlatBuffers permits shared offsets. Charge repeated names and labels
    // for each expanded field, including references to the same bytes.
    *bytes = checked_sum(*bytes, field.name().unwrap_or_default().len())?;
    if let Some(entries) = field.custom_metadata() {
        for entry in entries {
            if matches!(
                entry.key(),
                Some(EXTENSION_TYPE_NAME_KEY | licanius_core::extensions::PAYLOAD)
            ) {
                *bytes = checked_sum(*bytes, entry.value().unwrap_or_default().len())?;
            }
        }
    }
    if let Some(zone) = field
        .type_as_timestamp()
        .and_then(|timestamp| timestamp.timezone())
    {
        *bytes = checked_sum(*bytes, zone.len())?;
    }
    if let Some(children) = field.children() {
        for child in children {
            count_fields(child, depth + 1, count, bytes)?;
        }
    }
    Ok(())
}

fn integers(raw: ipc::Int<'_>) -> Result<DataType> {
    Ok(match (raw.bitWidth(), raw.is_signed()) {
        (8, true) => DataType::Int8,
        (16, true) => DataType::Int16,
        (32, true) => DataType::Int32,
        (64, true) => DataType::Int64,
        (8, false) => DataType::UInt8,
        (16, false) => DataType::UInt16,
        (32, false) => DataType::UInt32,
        (64, false) => DataType::UInt64,
        _ => return Err(input("invalid IPC integer width")),
    })
}

fn time_unit(unit: ipc::TimeUnit) -> Result<char> {
    Ok(match unit {
        ipc::TimeUnit::SECOND => 's',
        ipc::TimeUnit::MILLISECOND => 'm',
        ipc::TimeUnit::MICROSECOND => 'u',
        ipc::TimeUnit::NANOSECOND => 'n',
        _ => return Err(input("unknown IPC temporal unit")),
    })
}

fn exact_format(raw: ipc::Field<'_>) -> Result<Option<String>> {
    let kind = raw.type_type();
    let missing = || input("missing IPC exact type parameters");
    Ok(Some(match kind {
        Type::Date => match raw.type_as_date().ok_or_else(missing)?.unit() {
            ipc::DateUnit::DAY => "tdD".to_owned(),
            ipc::DateUnit::MILLISECOND => "tdm".to_owned(),
            _ => return Err(input("unknown IPC date unit")),
        },
        Type::Time => {
            let time = raw.type_as_time().ok_or_else(missing)?;
            let unit = time_unit(time.unit())?;
            if !matches!((time.bitWidth(), unit), (32, 's' | 'm') | (64, 'u' | 'n')) {
                return Err(input("incompatible IPC time unit and width"));
            }
            format!("tt{unit}")
        }
        Type::Duration => format!(
            "tD{}",
            time_unit(raw.type_as_duration().ok_or_else(missing)?.unit())?
        ),
        Type::Timestamp => {
            let stamp = raw.type_as_timestamp().ok_or_else(missing)?;
            let zone = stamp.timezone().unwrap_or_default();
            if zone.contains('\0') {
                return Err(input("invalid IPC timezone label"));
            }
            format!("ts{}:{zone}", time_unit(stamp.unit())?)
        }
        Type::Interval => match raw.type_as_interval().ok_or_else(missing)?.unit() {
            ipc::IntervalUnit::YEAR_MONTH => "tiM".to_owned(),
            ipc::IntervalUnit::DAY_TIME => "tiD".to_owned(),
            ipc::IntervalUnit::MONTH_DAY_NANO => "tin".to_owned(),
            _ => return Err(input("unknown IPC interval type")),
        },
        Type::Decimal => {
            let decimal = raw.type_as_decimal().ok_or_else(missing)?;
            format!(
                "d:{},{},{}",
                decimal.precision(),
                decimal.scale(),
                decimal.bitWidth()
            )
        }
        _ => return Ok(None),
    }))
}

fn decode_field(
    raw: ipc::Field<'_>,
    dictionary_fields: &mut HashMap<i64, DictionaryField>,
) -> Result<Field> {
    let kind = raw.type_type();
    let child_count = raw.children().map_or(0, |children| children.len());
    let mut metadata = HashMap::new();
    if let Some(entries) = raw.custom_metadata() {
        for entry in entries {
            if let Some(key @ (EXTENSION_TYPE_NAME_KEY | licanius_core::extensions::PAYLOAD)) =
                entry.key()
                && metadata
                    .insert(key.to_owned(), entry.value().unwrap_or_default().to_owned())
                    .is_some()
            {
                return Err(input("duplicate reserved Arrow metadata key"));
            }
        }
    }
    let exact = exact_format(raw)?;
    let data_type = if let Some(format) = exact {
        let layout = ExactLayout::parse(&format)
            .map_err(|_| input("invalid IPC exact type parameters"))?
            .ok_or_else(|| input("unrecognized IPC exact type"))?;
        let width = layout.kind.stride() as i32;
        metadata.insert(FORMAT_METADATA.to_owned(), format);
        // The IPC width and parameters were checked above. The byte view
        // avoids Arrow Rust's narrower decimal scale without reinterpreting values.
        DataType::FixedSizeBinary(width)
    } else {
        match kind {
            Type::Int => integers(
                raw.type_as_int()
                    .ok_or_else(|| input("missing IPC integer metadata"))?,
            )?,
            Type::FloatingPoint => match raw
                .type_as_floating_point()
                .ok_or_else(|| input("missing IPC floating-point metadata"))?
                .precision()
            {
                ipc::Precision::HALF => DataType::Float16,
                ipc::Precision::SINGLE => DataType::Float32,
                ipc::Precision::DOUBLE => DataType::Float64,
                _ => {
                    return Err(fail(
                        "unsupported_ipc_layout",
                        "unsupported IPC float width",
                    ));
                }
            },
            // Preserve readable layouts for metadata comparison and IPC
            // projection even when no contract can validate their values.
            Type::Null => DataType::Null,
            Type::Utf8View => DataType::Utf8View,
            Type::BinaryView => DataType::BinaryView,
            Type::FixedSizeBinary => {
                let width = raw
                    .type_as_fixed_size_binary()
                    .ok_or_else(|| input("missing fixed binary metadata"))?
                    .byteWidth();
                if width < 0 {
                    return Err(input("invalid fixed binary width"));
                }
                DataType::FixedSizeBinary(width)
            }
            Type::Bool => DataType::Boolean,
            Type::Binary => DataType::Binary,
            Type::LargeBinary => DataType::LargeBinary,
            Type::Utf8 => DataType::Utf8,
            Type::LargeUtf8 => DataType::LargeUtf8,
            Type::Struct_
            | Type::List
            | Type::RunEndEncoded
            | Type::LargeList
            | Type::Map
            | Type::ListView
            | Type::LargeListView
            | Type::FixedSizeList
            | Type::Union => {
                let children = raw
                    .children()
                    .ok_or_else(|| input("missing IPC child fields"))?;
                let mut children = children
                    .iter()
                    .map(|child| decode_field(child, dictionary_fields))
                    .collect::<Result<Vec<_>>>()?;
                match kind {
                    Type::Struct_ => DataType::Struct(children.into()),
                    Type::List if children.len() == 1 => {
                        DataType::List(Arc::new(children.remove(0)))
                    }
                    Type::LargeList if children.len() == 1 => {
                        DataType::LargeList(Arc::new(children.remove(0)))
                    }
                    Type::ListView if children.len() == 1 => {
                        DataType::ListView(Arc::new(children.remove(0)))
                    }
                    Type::LargeListView if children.len() == 1 => {
                        DataType::LargeListView(Arc::new(children.remove(0)))
                    }
                    Type::FixedSizeList if children.len() == 1 => {
                        let size = raw
                            .type_as_fixed_size_list()
                            .ok_or_else(|| input("missing fixed list metadata"))?
                            .listSize();
                        if size < 0 {
                            return Err(input("invalid fixed list size"));
                        }
                        DataType::FixedSizeList(Arc::new(children.remove(0)), size)
                    }
                    Type::Map if children.len() == 1 => {
                        let sorted = raw
                            .type_as_map()
                            .ok_or_else(|| input("missing map metadata"))?
                            .keysSorted();
                        let entries = children.remove(0);
                        if entries.is_nullable()
                            || !matches!(entries.data_type(), DataType::Struct(pair)
                            if pair.len() == 2 && !pair[0].is_nullable())
                        {
                            return Err(input("invalid map entries"));
                        }
                        DataType::Map(Arc::new(entries), sorted)
                    }
                    Type::Union => {
                        let union = raw
                            .type_as_union()
                            .ok_or_else(|| input("missing union metadata"))?;
                        let mode = match union.mode() {
                            ipc::UnionMode::Dense => UnionMode::Dense,
                            ipc::UnionMode::Sparse => UnionMode::Sparse,
                            _ => return Err(input("invalid union mode")),
                        };
                        let ids = union.typeIds();
                        if children.is_empty() || ids.is_some_and(|ids| ids.len() != children.len())
                        {
                            return Err(input("invalid union id count"));
                        }
                        let ids = (0..children.len()).map(|i| {
                            i8::try_from(ids.map_or(i as i32, |ids| ids.get(i))).unwrap_or(-1)
                        });
                        let fields = UnionFields::try_new(ids, children)
                            .map_err(|_| input("invalid union ids"))?;
                        DataType::Union(fields, mode)
                    }
                    Type::RunEndEncoded if children.len() == 2 => {
                        let values = children.pop().unwrap();
                        let ends = children.pop().unwrap();
                        if ends.is_nullable()
                            || !matches!(
                                ends.data_type(),
                                DataType::Int16 | DataType::Int32 | DataType::Int64
                            )
                        {
                            return Err(input("invalid IPC run end field"));
                        }
                        DataType::RunEndEncoded(Arc::new(ends), Arc::new(values))
                    }
                    _ => return Err(input("invalid IPC child count")),
                }
            }
            _ => {
                return Err(fail(
                    "unsupported_ipc_layout",
                    "IPC field is outside the supported layouts",
                ));
            }
        }
    };
    // Classify the layout before rejecting children. Run-end encoding is
    // physically nested even when Arrow considers its logical type scalar.
    if child_count != 0 && !data_type.is_nested() && kind != Type::RunEndEncoded {
        return Err(input("unexpected child fields for an IPC scalar"));
    }
    let name = raw.name().unwrap_or_default();
    if name.contains('\0') {
        return Err(input("invalid IPC field name"));
    }
    let field = if let Some(dictionary) = raw.dictionary() {
        let value = DictionaryField {
            field: Arc::new(Field::new("", data_type.clone(), true)),
            len: None,
            key_values: None,
        };
        if let Some(previous) = dictionary_fields.insert(dictionary.id(), value)
            && previous.field.data_type() != &data_type
        {
            return Err(input("conflicting IPC dictionary declarations"));
        }
        let key = dictionary
            .indexType()
            .map(integers)
            .transpose()?
            .unwrap_or(DataType::Int32);
        #[expect(deprecated, reason = "the Arrow decoder needs the IPC dictionary ID")]
        Field::new_dict(
            name,
            DataType::Dictionary(Box::new(key), Box::new(data_type)),
            raw.nullable(),
            dictionary.id(),
            dictionary.isOrdered(),
        )
    } else {
        Field::new(name, data_type, raw.nullable())
    };
    Ok(field.with_metadata(metadata))
}

// Source nullability belongs to schema matching. Allow actual null slots
// through to the logical rules, except for map entries, keys and run ends.
pub(crate) fn decoder_field(field: &Field, rewrite_views: bool) -> Field {
    field
        .clone()
        .with_data_type(decoder_type(field.data_type(), rewrite_views))
        .with_nullable(true)
}

fn decoder_type(kind: &DataType, rewrite_views: bool) -> DataType {
    match kind {
        DataType::BinaryView | DataType::Utf8View if rewrite_views => DataType::FixedSizeBinary(16),
        DataType::List(item) => DataType::List(Arc::new(decoder_field(item, rewrite_views))),
        DataType::LargeList(item) => {
            DataType::LargeList(Arc::new(decoder_field(item, rewrite_views)))
        }
        DataType::FixedSizeList(item, size) => {
            DataType::FixedSizeList(Arc::new(decoder_field(item, rewrite_views)), *size)
        }
        DataType::ListView(item) => {
            DataType::ListView(Arc::new(decoder_field(item, rewrite_views)))
        }
        DataType::LargeListView(item) => {
            DataType::LargeListView(Arc::new(decoder_field(item, rewrite_views)))
        }
        DataType::Map(entries, sorted) => {
            // decode_field established the pair shape. Only the entries and
            // key themselves must stay non-nullable in the decoder schema.
            let DataType::Struct(pair) = entries.data_type() else {
                unreachable!("checked IPC map entries")
            };
            let key = decoder_field(&pair[0], rewrite_views).with_nullable(false);
            let value = decoder_field(&pair[1], rewrite_views);
            let entries = entries
                .as_ref()
                .clone()
                .with_data_type(DataType::Struct(vec![key, value].into()));
            DataType::Map(Arc::new(entries), *sorted)
        }
        DataType::RunEndEncoded(ends, values) => {
            DataType::RunEndEncoded(ends.clone(), Arc::new(decoder_field(values, rewrite_views)))
        }
        DataType::Union(children, mode) => DataType::Union(
            // Retain the unique IDs already checked by decode_field.
            children
                .iter()
                .map(|(id, child)| (id, Arc::new(decoder_field(child, rewrite_views))))
                .collect(),
            *mode,
        ),
        DataType::Struct(children) => DataType::Struct(
            children
                .iter()
                .map(|child| decoder_field(child, rewrite_views))
                .collect::<Vec<_>>()
                .into(),
        ),
        // Dictionary payloads are decoded from their own, unfiltered
        // messages, so preserve their native view layouts at every depth.
        DataType::Dictionary(keys, values) => {
            DataType::Dictionary(keys.clone(), Box::new(decoder_type(values, false)))
        }
        _ => kind.clone(),
    }
}

// Walk the complete wire layout, including columns the Arrow reader will
// skip. Check typed buffer lengths as well as offsets: a partial trailing
// element can otherwise reach Buffer::typed_data's alignment assertion.
// Rebuild only the small descriptor table. The decoder sees two buffers
// for each opaque slot column, and never interprets a masked descriptor.
#[derive(Default)]
struct ViewLayout {
    buffers: Vec<ipc::Buffer>,
    views: ViewBuffers,
    leaf: usize,
}
impl ViewLayout {
    fn filtered<'a>(
        &self,
        batch: ipc::RecordBatch<'_>,
        builder: &'a mut flatbuffers::FlatBufferBuilder<'_>,
    ) -> Result<ipc::RecordBatch<'a>> {
        let nodes = batch.nodes().unwrap().iter().copied().collect::<Vec<_>>();
        let nodes = builder.create_vector(&nodes);
        let buffers = builder.create_vector(&self.buffers);
        let root = ipc::RecordBatch::create(
            builder,
            &ipc::RecordBatchArgs {
                length: batch.length(),
                nodes: Some(nodes),
                buffers: Some(buffers),
                ..Default::default()
            },
        );
        builder.finish(root, None);
        flatbuffers::root::<ipc::RecordBatch<'_>>(builder.finished_data())
            .map_err(|_| input("invalid IPC view metadata"))
    }
}

// Follow only active union arms when checking physical map keys. Each
// selector borrows its parent's buffers without materializing row indices.
#[derive(Clone, Copy)]
enum MapSlot<'a> {
    Other,
    Entries,
    Key(usize, &'a dyn Fn(usize) -> Option<usize>),
}

// Arrow validates whole UTF-8 buffers and native dictionary views, even
// at null positions. Only give its decoder a private, budgeted body copy
// when a masked payload needs clearing. Keep the IPC snapshot intact.
struct DecoderBody {
    dictionary: bool,
    budget: usize,
    reserved: usize,
    copy: Option<Vec<u8>>,
}

impl DecoderBody {
    fn clear(&mut self, body: &Buffer, start: usize, len: usize) -> Result<()> {
        if body[start..start + len].iter().all(|&b| b == 0) {
            return Ok(());
        }
        if self.copy.is_none() {
            reserve(checked_sum(self.reserved, body.len())?, self.budget)?;
            let mut copy = Vec::new();
            copy.try_reserve_exact(body.len())
                .map_err(|_| fail("memory_budget", "could not reserve IPC decoder body"))?;
            copy.extend_from_slice(body);
            self.copy = Some(copy);
        }
        if let Some(copy) = &mut self.copy {
            copy[start..start + len].fill(0);
        }
        Ok(())
    }
}

struct BatchLayout<'a, 'b> {
    // Present when the scan checks values as well as buffer ranges.
    dictionary_fields: Option<&'b HashMap<i64, DictionaryField>>,
    rewrite: Option<&'b mut ViewLayout>,
    decoder: Option<&'b mut DecoderBody>,
    nodes: flatbuffers::VectorIter<'a, ipc::FieldNode>,
    buffers: flatbuffers::VectorIter<'a, ipc::Buffer>,
    variadic: flatbuffers::VectorIter<'a, i64>,
    body: &'a Buffer,
    end: usize,
    alignment_bytes: usize,
}

impl<'a> BatchLayout<'a, '_> {
    fn buffer(&mut self, minimum: usize, width: usize) -> Result<&'a [u8]> {
        let range = self
            .buffers
            .next()
            .ok_or_else(|| input("missing IPC buffer"))?;
        let offset =
            usize::try_from(range.offset()).map_err(|_| input("negative IPC buffer offset"))?;
        let length =
            usize::try_from(range.length()).map_err(|_| input("negative IPC buffer length"))?;
        if offset < self.end
            || !offset.is_multiple_of(8)
            || offset > self.body.len()
            || length > self.body.len() - offset
            || length < minimum
            || !length.is_multiple_of(width)
        {
            return Err(input("invalid IPC buffer range or alignment"));
        }
        if let Some(layout) = &mut self.rewrite {
            layout.buffers.push(*range);
        }
        self.end = offset + length;
        if !(self.body.as_ptr() as usize + offset).is_multiple_of(8) {
            self.alignment_bytes = checked_sum(self.alignment_bytes, length)?;
        }
        Ok(&self.body[offset..self.end])
    }

    fn field_node(&mut self, expected: Option<usize>) -> Result<&'a ipc::FieldNode> {
        let node = self
            .nodes
            .next()
            .ok_or_else(|| input("missing IPC field node"))?;
        let len = usize::try_from(node.length()).map_err(|_| input("negative IPC field length"))?;
        if len > i64::MAX as usize / 64
            || expected.is_some_and(|size| size != len)
            || node.null_count() < 0
            || node.null_count() > node.length()
        {
            return Err(input("invalid IPC field node length or null count"));
        }
        Ok(node)
    }

    fn check_run_ends(&mut self, kind: &DataType, logical_len: usize) -> Result<(&'a [u8], usize)> {
        let node = self.field_node(None)?;
        let len = node.length() as usize;
        let width = match kind {
            DataType::Int16 => 2,
            DataType::Int32 => 4,
            DataType::Int64 => 8,
            _ => return Err(input("invalid IPC run end field")),
        };
        let validity = self.buffer(0, 1)?;
        if node.null_count() != 0
            || (!validity.is_empty()
                && (validity.len() < len.div_ceil(8)
                    || UnalignedBitChunk::new(validity, 0, len).count_ones() != len))
        {
            return Err(input("IPC run ends cannot contain nulls"));
        }

        let bytes = self.buffer(len * width, width)?;
        let mut previous = 0;
        for raw in bytes.chunks_exact(width).take(len) {
            let end = ipc_offset(raw)?;
            if end <= previous {
                return Err(input(
                    "IPC run ends must be positive and strictly increasing",
                ));
            }
            previous = end;
        }
        if previous < logical_len {
            return Err(input("IPC run ends do not cover the logical span"));
        }
        Ok((&bytes[..len * width], width))
    }

    fn field(&mut self, field: &Field, expected: Option<usize>, skipped: bool) -> Result<usize> {
        self.field_at(field, expected, skipped, MapSlot::Other)
    }

    fn field_at(
        &mut self,
        field: &Field,
        expected: Option<usize>,
        skipped: bool,
        slot: MapSlot<'_>,
    ) -> Result<usize> {
        use DataType::*;
        let kind = field.data_type();
        let node = self.field_node(expected)?;
        let len = node.length() as usize;
        let validity = if !matches!(kind, Null | Union(_, _) | RunEndEncoded(_, _)) {
            self.buffer(
                if node.null_count() > 0 {
                    len.div_ceil(8)
                } else {
                    0
                },
                1,
            )?
        } else {
            &[][..]
        };
        if self.dictionary_fields.is_some() && matches!(kind, Union(..)) && node.null_count() != 0 {
            return Err(input("IPC union must have zero parent null count"));
        }
        // Arrow-rs can discard a supplied bitmap when null_count is zero.
        if self.dictionary_fields.is_some()
            && (!matches!(slot, MapSlot::Other)
                || matches!(
                    kind,
                    Float16
                        | FixedSizeBinary(_)
                        | ListView(_)
                        | LargeListView(_)
                        | Map(..)
                        | LargeList(_)
                        | FixedSizeList(..)
                ))
            && !validity.is_empty()
            && (validity.len() < len.div_ceil(8)
                || len - UnalignedBitChunk::new(validity, 0, len).count_ones()
                    != node.null_count() as usize)
        {
            return Err(input("invalid IPC null bitmap or count"));
        }
        if self.dictionary_fields.is_some() && node.null_count() > 0 {
            match slot {
                MapSlot::Entries => return Err(input("null IPC map entry")),
                MapSlot::Key(count, select) => {
                    for row in (0..count).filter_map(select) {
                        if row >= len
                            || matches!(kind, Null)
                            || validity
                                .get(row / 8)
                                .is_none_or(|byte| byte & (1 << (row % 8)) == 0)
                        {
                            return Err(input("null or invalid IPC map key"));
                        }
                    }
                }
                MapSlot::Other => {}
            }
        }
        let offsets = if len == 0 { 0 } else { len + 1 };
        match kind {
            Null => {
                if node.null_count() != node.length() {
                    return Err(input("invalid IPC null count"));
                }
            }
            Boolean => {
                self.buffer(len.div_ceil(8), 1)?;
            }
            Binary | Utf8 | LargeBinary | LargeUtf8 => {
                let width = if matches!(kind, LargeBinary | LargeUtf8) {
                    8
                } else {
                    4
                };
                let offsets = self.buffer(offsets * width, width)?;
                let values = self.buffer(0, 1)?;
                let text = matches!(kind, Utf8 | LargeUtf8);
                if skipped || (text && self.decoder.is_some() && !validity.is_empty()) {
                    check_offsets(offsets, width, len, values.len())?;
                    if text && let Some(decoder) = &mut self.decoder {
                        if !validity.is_empty()
                            && (validity.len() < len.div_ceil(8)
                                || len - UnalignedBitChunk::new(validity, 0, len).count_ones()
                                    != node.null_count() as usize)
                        {
                            return Err(input("invalid IPC text bitmap"));
                        }
                        for row in 0..len {
                            let null =
                                !validity.is_empty() && validity[row / 8] & (1 << (row % 8)) == 0;
                            // Check present text here for projected fields. For selected
                            // fields Arrow checks present text after we clear null spans.
                            if null != skipped {
                                let start = ipc_offset(&offsets[row * width..(row + 1) * width])?;
                                let end =
                                    ipc_offset(&offsets[(row + 1) * width..(row + 2) * width])?;
                                if null {
                                    decoder.clear(
                                        self.body,
                                        self.end - values.len() + start,
                                        end - start,
                                    )?;
                                } else {
                                    std::str::from_utf8(&values[start..end])
                                        .map_err(|_| input("invalid ignored IPC UTF-8"))?;
                                }
                            }
                        }
                    }
                }
            }
            BinaryView | Utf8View => {
                let count = self
                    .variadic
                    .next()
                    .and_then(|n| usize::try_from(n).ok())
                    .filter(|n| *n < self.buffers.len())
                    .ok_or_else(|| input("invalid IPC variadic buffer count"))?;
                let slots = self.buffer(len * 16, 1)?;
                let slot_start = self.end - slots.len();
                if self.rewrite.is_none() {
                    for _ in 0..count {
                        self.buffer(0, 1)?;
                    }
                    return Ok(len);
                }
                let mut data = Vec::with_capacity(count);
                for _ in 0..count {
                    let bytes = self.buffer(0, 1)?;
                    data.push(
                        self.body
                            .slice_with_length(self.end - bytes.len(), bytes.len()),
                    );
                }
                let layout = self
                    .rewrite
                    .as_mut()
                    .ok_or_else(|| input("missing variadic counts"))?;
                layout.buffers.truncate(layout.buffers.len() - count);
                let mut nulls = 0;
                if !validity.is_empty() && validity.len() < len.div_ceil(8) {
                    return Err(input("truncated IPC view bitmap"));
                }
                for row in 0..len {
                    if !validity.is_empty() && validity[row / 8] & (1 << (row % 8)) == 0 {
                        nulls += 1;
                        if !skipped
                            && let Some(decoder) = &mut self.decoder
                            && decoder.dictionary
                        {
                            decoder.clear(self.body, slot_start + row * 16, 16)?;
                        }
                        continue;
                    }
                    let bytes = present_bytes(&slots[row * 16..row * 16 + 16], &data)
                        .map_err(|_| input("invalid IPC byte view"))?;
                    if matches!(kind, Utf8View) {
                        std::str::from_utf8(bytes).map_err(|_| input("invalid IPC view UTF-8"))?;
                    }
                }
                if nulls != node.null_count() {
                    return Err(input("invalid IPC view null count"));
                }
                if !skipped {
                    layout.views.push(layout.leaf, data)?;
                }
            }
            FixedSizeBinary(width) => {
                self.buffer(
                    len.checked_mul(*width as usize)
                        .ok_or_else(|| input("IPC binary size overflow"))?,
                    1,
                )?;
            }
            Struct(children) => {
                for (index, child) in children.iter().enumerate() {
                    let role = if matches!(slot, MapSlot::Entries) && index == 0 {
                        MapSlot::Key(len, &Some)
                    } else {
                        MapSlot::Other
                    };
                    self.field_at(child, Some(len), skipped, role)?;
                }
            }
            List(child) | LargeList(child) | Map(child, _) => {
                let width = if matches!(kind, LargeList(_)) { 8 } else { 4 };
                let offsets = self.buffer(offsets * width, width)?;
                let role = if matches!(kind, Map(..)) {
                    MapSlot::Entries
                } else {
                    MapSlot::Other
                };
                let child_len = self.field_at(child, None, skipped, role)?;
                if self.dictionary_fields.is_some() {
                    check_offsets(offsets, width, len, child_len)?;
                }
            }
            ListView(child) | LargeListView(child) => {
                let width = if matches!(kind, LargeListView(_)) {
                    8
                } else {
                    4
                };
                let offsets = self.buffer(len * width, width)?;
                let sizes = self.buffer(len * width, width)?;
                let child_len = self.field(child, None, skipped)?;
                if self.dictionary_fields.is_some() {
                    for (offset, size) in offsets
                        .chunks_exact(width)
                        .zip(sizes.chunks_exact(width))
                        .take(len)
                    {
                        let offset = ipc_offset(offset)?;
                        let size = ipc_offset(size)?;
                        if offset > child_len || size > child_len - offset {
                            return Err(input("out-of-bounds IPC list view range"));
                        }
                    }
                }
            }
            FixedSizeList(child, size) => {
                let count = len
                    .checked_mul(*size as usize)
                    .ok_or_else(|| input("IPC list size overflow"))?;
                self.field(child, Some(count), skipped)?;
            }
            RunEndEncoded(ends, values) => {
                // Run ends are storage metadata. Only the values contribute
                // a logical leaf when binding the projected batch.
                if self.dictionary_fields.is_some() {
                    if node.null_count() != 0 {
                        return Err(input(
                            "IPC run-end parent must have zero physical null count",
                        ));
                    }
                    let (bytes, width) = self.check_run_ends(ends.data_type(), len)?;
                    let runs = bytes.len() / width;
                    if let MapSlot::Key(count, parent) = slot {
                        let select = |row| {
                            let row = parent(row)?;
                            if row >= len {
                                return None;
                            }
                            // Ends are checked, strictly increasing and cover len.
                            let (mut lo, mut hi) = (0, runs);
                            while lo < hi {
                                let mid = lo + (hi - lo) / 2;
                                let end =
                                    ipc_offset(&bytes[mid * width..(mid + 1) * width]).ok()?;
                                if end <= row {
                                    lo = mid + 1;
                                } else {
                                    hi = mid;
                                }
                            }
                            Some(lo)
                        };
                        self.field_at(values, Some(runs), skipped, MapSlot::Key(count, &select))?;
                    } else {
                        self.field(values, Some(runs), skipped)?;
                    }
                } else {
                    self.field(ends, None, true)?;
                    self.field(values, None, skipped)?;
                }
            }
            Union(children, mode) => {
                let ids = self.buffer(len, 1)?;
                let dense = *mode == UnionMode::Dense;
                let offsets = if dense {
                    self.buffer(len * 4, 4)?
                } else {
                    &[][..]
                };
                // An undeclared type id has no selectable child slots.
                let mut limits = [0; 256];
                for (id, child) in children.iter() {
                    let expected = (!dense).then_some(len);
                    limits[usize::from(id as u8)] = if let MapSlot::Key(count, parent) = slot {
                        // The bounds pass below rejects any invalid selection.
                        let select = |row| {
                            let row = parent(row)?;
                            if row >= len || ids[row] != id as u8 {
                                return None;
                            }
                            if dense {
                                ipc_offset(&offsets[row * 4..row * 4 + 4]).ok()
                            } else {
                                Some(row)
                            }
                        };
                        self.field_at(child, expected, skipped, MapSlot::Key(count, &select))?
                    } else {
                        self.field(child, expected, skipped)?
                    };
                }
                if self.dictionary_fields.is_some() {
                    for (row, &id) in ids[..len].iter().enumerate() {
                        let slot = if dense {
                            ipc_offset(&offsets[row * 4..row * 4 + 4])?
                        } else {
                            row
                        };
                        if slot >= limits[usize::from(id)] {
                            return Err(input(
                                "IPC union type id or offset is outside its children",
                            ));
                        }
                    }
                }
            }
            Dictionary(keys, _) => {
                let width = keys
                    .primitive_width()
                    .ok_or_else(|| input("invalid IPC scalar layout"))?;
                let values = self.buffer(len * width, width)?;
                if let Some(fields) = self.dictionary_fields {
                    #[expect(deprecated, reason = "IPC dictionaries are matched by id")]
                    let id = field.dict_id();
                    // A dictionary can be absent while every key is null.
                    let limit = id
                        .and_then(|id| fields.get(&id))
                        .and_then(|field| field.len)
                        .unwrap_or(0);
                    let nulls = check_keys(&values[..len * width], keys, validity, limit)?;
                    if nulls != node.null_count() as usize {
                        return Err(input("invalid IPC null bitmap or count"));
                    }
                    if let MapSlot::Key(count, select) = slot {
                        for row in (0..count).filter_map(select) {
                            let dictionary = id
                                .and_then(|id| fields.get(&id))
                                .and_then(|d| d.key_values.as_deref())
                                .ok_or_else(|| input("missing IPC map key dictionary"))?;
                            if row >= len {
                                return Err(input("invalid IPC map key index"));
                            }
                            // check_keys excluded negative and out-of-range keys.
                            let mut key = [0; 8];
                            key[..width].copy_from_slice(&values[row * width..(row + 1) * width]);
                            let index = usize::try_from(u64::from_le_bytes(key))
                                .map_err(|_| input("invalid IPC map key index"))?;
                            if licanius_core::nested_arrow::map_key_is_null(dictionary, index) {
                                return Err(input("null IPC dictionary map key"));
                            }
                        }
                    }
                }
            }
            _ => {
                let width = kind
                    .primitive_width()
                    .ok_or_else(|| input("invalid IPC scalar layout"))?;
                self.buffer(len * width, width)?;
            }
        }
        if !skipped
            && !matches!(
                kind,
                Struct(_)
                    | List(_)
                    | LargeList(_)
                    | FixedSizeList(..)
                    | Map(..)
                    | Union(..)
                    | ListView(_)
                    | LargeListView(_)
                    | RunEndEncoded(_, _)
            )
            && let Some(layout) = &mut self.rewrite
        {
            // Dictionary values live in another message, but binding walks
            // their entire decoded tree before the next record column.
            layout.leaf += leaf_count(kind);
        }
        Ok(len)
    }
}

fn leaf_count(kind: &DataType) -> usize {
    use DataType::*;
    match kind {
        Struct(fields) => fields.iter().map(|f| leaf_count(f.data_type())).sum(),
        Union(fields, _) => fields.iter().map(|(_, f)| leaf_count(f.data_type())).sum(),
        Map(f, _)
        | List(f)
        | LargeList(f)
        | ListView(f)
        | LargeListView(f)
        | FixedSizeList(f, _)
        | RunEndEncoded(_, f) => leaf_count(f.data_type()),
        Dictionary(_, values) => leaf_count(values),
        _ => 1,
    }
}

// The reader checks these offsets only when it decodes a column. Check
// projected-out offsets directly without allocating an Arrow array.
fn check_offsets(bytes: &[u8], width: usize, len: usize, limit: usize) -> Result<()> {
    let mut previous = 0;
    for offset in bytes.chunks_exact(width).take(len + 1) {
        let offset = ipc_offset(offset)?;
        if offset < previous || offset > limit {
            return Err(input("non-monotonic or out-of-bounds IPC value offsets"));
        }
        previous = offset;
    }
    Ok(())
}

// Return the null count after checking every present key.
fn check_keys(bytes: &[u8], kind: &DataType, validity: &[u8], limit: usize) -> Result<usize> {
    macro_rules! scan {
        ($ty:ty) => {{
            let (keys, _) = bytes.as_chunks::<{ size_of::<$ty>() }>();
            // Without a validity bitmap every key is live. Reduce independent
            // bounds checks together, preserving signed and width checks.
            if validity.is_empty() {
                let valid = keys.iter().fold(true, |valid, key| {
                    valid & usize::try_from(<$ty>::from_le_bytes(*key)).is_ok_and(|k| k < limit)
                });
                return if valid {
                    Ok(0)
                } else {
                    Err(input("IPC dictionary key is outside its dictionary"))
                };
            }
            if validity.len() < keys.len().div_ceil(8) {
                return Err(input("truncated IPC dictionary bitmap"));
            }
            let mut nulls = 0;
            for (row, key) in keys.iter().enumerate() {
                if validity[row / 8] & (1 << (row % 8)) == 0 {
                    nulls += 1;
                } else if !usize::try_from(<$ty>::from_le_bytes(*key)).is_ok_and(|key| key < limit)
                {
                    return Err(input("IPC dictionary key is outside its dictionary"));
                }
            }
            Ok(nulls)
        }};
    }
    match kind {
        DataType::Int8 => scan!(i8),
        DataType::Int16 => scan!(i16),
        DataType::Int32 => scan!(i32),
        DataType::Int64 => scan!(i64),
        DataType::UInt8 => scan!(u8),
        DataType::UInt16 => scan!(u16),
        DataType::UInt32 => scan!(u32),
        DataType::UInt64 => scan!(u64),
        _ => Err(input("invalid IPC dictionary key type")),
    }
}

fn ipc_offset(bytes: &[u8]) -> Result<usize> {
    let offset = match bytes.len() {
        2 => i64::from(i16::from_le_bytes(bytes.try_into().unwrap())),
        4 => i64::from(i32::from_le_bytes(bytes.try_into().unwrap())),
        _ => i64::from_le_bytes(bytes.try_into().unwrap()),
    };
    usize::try_from(offset).map_err(|_| input("negative IPC value offset"))
}

fn check_batch(
    batch: ipc::RecordBatch<'_>,
    body: &Buffer,
    layout: &[Arc<Field>],
    rewrite: Option<&mut ViewLayout>,
    dictionary_fields: Option<&HashMap<i64, DictionaryField>>,
    decoder: Option<&mut DecoderBody>,
    skipped: impl Fn(usize) -> bool,
) -> Result<(usize, usize)> {
    if batch.compression().is_some() {
        return Err(fail(
            "unsupported_ipc_transport",
            "compressed IPC is outside the supported stream format",
        ));
    }
    let rows = usize::try_from(batch.length()).map_err(|_| input("negative IPC row count"))?;
    let mut check = BatchLayout {
        dictionary_fields,
        decoder,
        rewrite,
        nodes: batch
            .nodes()
            .ok_or_else(|| input("missing IPC field nodes"))?
            .iter(),
        buffers: batch
            .buffers()
            .ok_or_else(|| input("missing IPC buffer ranges"))?
            .iter(),
        variadic: batch.variadicBufferCounts().unwrap_or_default().iter(),
        body,
        end: 0,
        alignment_bytes: 0,
    };
    // Descriptor counts are bounded by FlatBuffers' 32-bit vector lengths
    // on the supported 64-bit targets.
    let descriptors = checked_sum(check.nodes.len() * 512, check.buffers.len() * 64)?;
    if let Some(decoder) = &mut check.decoder {
        decoder.reserved = checked_sum(decoder.reserved, descriptors)?;
    }
    for (index, field) in layout.iter().enumerate() {
        check.field(field, Some(rows), skipped(index))?;
    }
    if check.nodes.len() != 0 || check.buffers.len() != 0 || check.variadic.len() != 0 {
        return Err(input("IPC record descriptors do not match the schema"));
    }
    Ok((check.alignment_bytes, descriptors))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dictionary_bounds_with_and_without_null_keys() {
        macro_rules! cases {
            ($kind:ident, $ty:ty) => {{
                let kind = DataType::$kind;
                let mut keys = Vec::new();
                for i in 0..65 {
                    keys.extend_from_slice(&((i % 2) as $ty).to_le_bytes());
                }
                assert_eq!(check_keys(&keys, &kind, &[], 2).unwrap(), 0);
                for invalid in [(2 as $ty), (-1_i64 as $ty)] {
                    let last = keys.len() - size_of::<$ty>();
                    keys[last..].copy_from_slice(&invalid.to_le_bytes());
                    assert!(check_keys(&keys, &kind, &[], 2).is_err());
                    assert!(check_keys(&keys, &kind, &[255; 9], 2).is_err());
                    let mut validity = [255; 9];
                    validity[8] = 0;
                    assert_eq!(check_keys(&keys, &kind, &validity, 2).unwrap(), 1);
                }
            }};
        }
        cases!(Int8, i8);
        cases!(Int16, i16);
        cases!(Int32, i32);
        cases!(Int64, i64);
        cases!(UInt8, u8);
        cases!(UInt16, u16);
        cases!(UInt32, u32);
        cases!(UInt64, u64);
    }
}
