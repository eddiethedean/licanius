//! Read one bounded uncompressed Arrow IPC stream. Arrow's checked decoder
//! owns the array construction. This layer checks IPC framing and preserves
//! exact physical metadata before choosing each decoder layout.
use std::{collections::HashMap, sync::Arc};

use arrow_array::{ArrayRef, RecordBatch};
use arrow_buffer::Buffer;
use arrow_ipc::{self as ipc, MessageHeader, MetadataVersion, Type, reader};
use arrow_schema::{DataType, Field, Schema, extension::EXTENSION_TYPE_NAME_KEY};
use flatbuffers::VerifierOptions;
use licanius_core::exact::{ExactLayout, FORMAT_METADATA};

use crate::{
    Options,
    error::{Result, fail, input, limit, reserve},
};

const CONTINUATION: &[u8] = &[0xff; 4];
const MAX_SCHEMA_FIELDS: usize = 4096;
const MAX_SCHEMA_DEPTH: usize = 32;

pub struct Stream {
    snapshot: Buffer,
    offset: usize,
    fields: Arc<Schema>,
    decode_schema: Arc<Schema>,
    dictionary_fields: HashMap<i64, Field>,
    dictionaries: HashMap<i64, ArrayRef>,
    dictionary_bytes: HashMap<i64, usize>,
    options: Options,
    batches: usize,
    pub metadata_bytes: usize,
    pub peak_decoder_bytes: usize,
    pub alignment_copy_bytes: usize,
    pub peak_managed_bytes: usize,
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
        // Account for the schema and decoder field trees, name tables, and
        // message metadata before materializing either schema.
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
        let decode_schema = Schema::new(fields.iter().map(decoder_field).collect::<Vec<_>>());
        Ok(Self {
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
        })
    }

    pub fn source_schema(&self) -> Arc<Schema> {
        Arc::clone(&self.fields)
    }

    pub fn next_batch(&mut self, scan_reservation: usize) -> Result<Option<RecordBatch>> {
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
            let mut node_count = 0;
            let mut buffer_count = 0;
            if let Some(dictionary) = dictionary {
                let field = self
                    .dictionary_fields
                    .get(&dictionary.id())
                    .ok_or_else(|| input("undeclared IPC dictionary"))?;
                count_layout(field.data_type(), &mut node_count, &mut buffer_count);
            } else {
                for field in self.decode_schema.fields() {
                    count_layout(field.data_type(), &mut node_count, &mut buffer_count);
                }
            }
            let body_layout = check_batch(batch, &frame.body, node_count, buffer_count)?;
            let temp = checked_sum(frame.metadata_bytes, node_count * 512 + buffer_count * 64)?;
            let required = checked_sum(checked_sum(scan_reservation, self.metadata_bytes)?, temp)?;
            reserve(required, self.options.memory_budget)?;
            self.peak_managed_bytes = self.peak_managed_bytes.max(required);
            let retained = self
                .dictionary_bytes
                .values()
                .try_fold(0usize, |sum, &bytes| checked_sum(sum, bytes))?;
            let mut peak = checked_sum(retained, checked_sum(temp, body_layout)?)?;
            if let Some(dictionary) = dictionary {
                // Delta concatenation can coexist with both inputs. Bound the
                // complete dictionary and the overlap before invoking Arrow.
                let old = self
                    .dictionary_bytes
                    .get(&dictionary.id())
                    .copied()
                    .unwrap_or(0);
                let next = if dictionary.isDelta() {
                    checked_sum(old, frame.body.len())?
                } else {
                    frame.body.len()
                };
                let dictionaries = checked_sum(retained - old, next)?;
                if dictionaries > self.options.max_ipc_bytes {
                    return Err(limit("maxIpcBytes", self.options.max_ipc_bytes));
                }
                peak = checked_sum(peak, next)?;
                reader::read_dictionary(
                    &frame.body,
                    dictionary,
                    &self.decode_schema,
                    &mut self.dictionaries,
                    &MetadataVersion::V5,
                )
                .map_err(|_| input("invalid IPC dictionary data"))?;
                self.dictionary_bytes.insert(dictionary.id(), next);
            } else {
                let decoded = reader::read_record_batch(
                    &frame.body,
                    batch,
                    Arc::clone(&self.decode_schema),
                    &self.dictionaries,
                    None,
                    &MetadataVersion::V5,
                )
                .map_err(|_| input("invalid IPC record batch data"))?;
                self.peak_decoder_bytes = self.peak_decoder_bytes.max(peak);
                self.alignment_copy_bytes = checked_sum(self.alignment_copy_bytes, body_layout)?;
                self.batches += 1;
                return Ok(Some(decoded));
            }
            self.peak_decoder_bytes = self.peak_decoder_bytes.max(peak);
            self.alignment_copy_bytes = checked_sum(self.alignment_copy_bytes, body_layout)?;
        }
    }

    /// A readable mismatch does not need to decode values. Still require a
    /// single well-framed stream and enforce transport and batch bounds.
    pub fn finish_metadata(&self) -> Result<()> {
        let mut offset = self.offset;
        let mut batches = 0;
        while let Some(frame) = next_frame(&self.snapshot, &mut offset)? {
            if let Some(batch) = frame.message.header_as_record_batch() {
                check_transport(batch)?;
                batches += 1;
                if batches > self.options.max_batches {
                    return Err(limit("maxBatches", self.options.max_batches));
                }
            } else if let Some(dict) = frame.message.header_as_dictionary_batch() {
                check_transport(
                    dict.data()
                        .ok_or_else(|| input("missing dictionary batch metadata"))?,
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

fn decode_field(raw: ipc::Field<'_>, dictionary_fields: &mut HashMap<i64, Field>) -> Result<Field> {
    let kind = raw.type_type();
    let child_count = raw.children().map_or(0, |children| children.len());
    let mut metadata = HashMap::new();
    if let Some(entries) = raw.custom_metadata() {
        for entry in entries {
            if entry.key() == Some(EXTENSION_TYPE_NAME_KEY) {
                metadata.insert(EXTENSION_TYPE_NAME_KEY.to_owned(), String::new());
            }
        }
    }
    let exact = exact_format(raw)?;
    if !matches!(kind, Type::List | Type::Struct_ | Type::RunEndEncoded) && child_count != 0 {
        return Err(input("unexpected child fields for an IPC scalar"));
    }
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
                ipc::Precision::SINGLE => DataType::Float32,
                ipc::Precision::DOUBLE => DataType::Float64,
                _ => {
                    return Err(fail(
                        "unsupported_ipc_layout",
                        "unsupported IPC float width",
                    ));
                }
            },
            Type::Bool => DataType::Boolean,
            Type::Binary => DataType::Binary,
            Type::LargeBinary => DataType::LargeBinary,
            Type::Utf8 => DataType::Utf8,
            Type::LargeUtf8 => DataType::LargeUtf8,
            Type::Struct_ | Type::List | Type::RunEndEncoded => {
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
    let name = raw.name().unwrap_or_default();
    if name.contains('\0') {
        return Err(input("invalid IPC field name"));
    }
    let field = if let Some(dictionary) = raw.dictionary() {
        if !matches!(
            data_type,
            DataType::Int8
                | DataType::Int16
                | DataType::Int32
                | DataType::Int64
                | DataType::UInt8
                | DataType::UInt16
                | DataType::UInt32
                | DataType::UInt64
                | DataType::Float32
                | DataType::Float64
                | DataType::Boolean
        ) {
            return Err(fail(
                "unsupported_ipc_layout",
                "unsupported IPC dictionary value type",
            ));
        }
        let value = Field::new("", data_type.clone(), true);
        if let Some(previous) = dictionary_fields.insert(dictionary.id(), value)
            && previous.data_type() != &data_type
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

fn decoder_field(field: &Field) -> Field {
    let data_type = match field.data_type() {
        DataType::List(item) => DataType::List(Arc::new(decoder_field(item))),
        DataType::Struct(children) => DataType::Struct(
            children
                .iter()
                .map(|child| decoder_field(child))
                .collect::<Vec<_>>()
                .into(),
        ),
        _ => field.data_type().clone(),
    };
    // Keep the source declaration for matching. Physical nulls must reach the
    // validator even if the producer declared a non-nullable field.
    field.clone().with_data_type(data_type).with_nullable(true)
}

fn count_layout(kind: &DataType, nodes: &mut usize, buffers: &mut usize) {
    *nodes += 1;
    *buffers += match kind {
        DataType::Utf8 | DataType::LargeUtf8 | DataType::Binary | DataType::LargeBinary => 3,
        DataType::Struct(children) => {
            for child in children {
                count_layout(child.data_type(), nodes, buffers);
            }
            1
        }
        DataType::List(child) => {
            count_layout(child.data_type(), nodes, buffers);
            2
        }
        DataType::RunEndEncoded(ends, values) => {
            count_layout(ends.data_type(), nodes, buffers);
            count_layout(values.data_type(), nodes, buffers);
            0
        }
        _ => 2,
    };
}

fn check_transport(batch: ipc::RecordBatch<'_>) -> Result<()> {
    if batch.compression().is_some() {
        return Err(fail(
            "unsupported_ipc_transport",
            "compressed IPC is outside the supported stream format",
        ));
    }
    if batch
        .variadicBufferCounts()
        .is_some_and(|values| !values.is_empty())
    {
        return Err(fail(
            "unsupported_ipc_layout",
            "variadic IPC buffers are unsupported",
        ));
    }
    Ok(())
}

fn check_batch(
    batch: ipc::RecordBatch<'_>,
    body: &Buffer,
    nodes: usize,
    buffers: usize,
) -> Result<usize> {
    check_transport(batch)?;
    let fields = batch
        .nodes()
        .ok_or_else(|| input("missing IPC field nodes"))?;
    let ranges = batch
        .buffers()
        .ok_or_else(|| input("missing IPC buffer ranges"))?;
    if batch.length() < 0 || fields.len() != nodes || ranges.len() != buffers {
        return Err(input("IPC record descriptors do not match the schema"));
    }
    for field in fields {
        if field.length() < 0
            || field.null_count() < 0
            || field.null_count() > field.length()
            || field.length() as u64 > i64::MAX as u64 / 64
        {
            return Err(input("invalid IPC field node length or null count"));
        }
    }
    let mut end = 0;
    let mut maybe_unaligned = 0;
    for range in ranges {
        let offset =
            usize::try_from(range.offset()).map_err(|_| input("negative IPC buffer offset"))?;
        let length =
            usize::try_from(range.length()).map_err(|_| input("negative IPC buffer length"))?;
        if offset < end || offset > body.len() || length > body.len() - offset {
            return Err(input("overlapping or out-of-bounds IPC buffer range"));
        }
        end = offset + length;
        // All decoded scalar types are at most 8-byte aligned. The exact
        // layouts use byte views. This is an upper bound on actual copies.
        if !(body.as_ptr() as usize + offset).is_multiple_of(8) {
            maybe_unaligned = checked_sum(maybe_unaligned, length)?;
        }
    }
    Ok(maybe_unaligned)
}
