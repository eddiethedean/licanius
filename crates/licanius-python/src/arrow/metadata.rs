use arrow_array::ffi::FFI_ArrowSchema;
use arrow_schema::extension::EXTENSION_TYPE_NAME_KEY;
use arrow_schema::{DataType, Field, Schema};
use licanius_core::{CoreError, SourceField, SourceLayout, SourceType, check_record_root};
use std::ffi::{CStr, c_char};
use std::mem::size_of;
use std::ptr;
use std::slice;

pub(super) struct RecordSchema<'a>(SchemaView<'a>);

impl<'a> RecordSchema<'a> {
    pub(super) fn new(schema: &'a FFI_ArrowSchema) -> Result<Self, CoreError> {
        check_record_root(has_extension_marker(schema)?)?;
        let root = SchemaView::new(schema)?;
        if root.format != "+s" || root.dictionary()?.is_some() {
            return Err(malformed("Unable to interpret C data struct as a Schema"));
        }
        Ok(Self(root))
    }

    pub(super) fn len(&self) -> usize {
        self.0.children.len()
    }

    pub(super) fn field(&self, index: usize) -> Result<SourceField<'a>, CoreError> {
        decode_field(self.0.child(index)?, true)
    }

    /// Convert a recursively preflighted C schema to Arrow's logical schema.
    /// Extension markers are preserved on their field so the nested matcher
    /// can reject them without interpreting unrelated metadata.
    pub(super) fn to_arrow_schema(&self) -> Result<Schema, CoreError> {
        let mut fields = Vec::new();
        fields
            .try_reserve_exact(self.len())
            .map_err(|_| CoreError::Reservation("could not reserve nested Arrow schema fields"))?;
        for index in 0..self.len() {
            fields.push(decode_arrow_field(self.0.child(index)?)?);
        }
        Ok(Schema::new(fields))
    }
}

fn decode_arrow_field(schema: &FFI_ArrowSchema) -> Result<arrow_schema::FieldRef, CoreError> {
    let view = SchemaView::new(schema)?;
    let data_type = decode_arrow_type(schema, &view)?;
    let name = schema_text(view.raw, view.raw.name)?.unwrap_or("");
    let mut field = Field::new(name, data_type, true);
    if has_extension_marker(schema)? {
        let mut metadata = field.metadata().clone();
        metadata.insert(EXTENSION_TYPE_NAME_KEY.to_owned(), "present".to_owned());
        field = field.with_metadata(metadata);
    }
    Ok(std::sync::Arc::new(field))
}

fn decode_arrow_type(
    schema: &FFI_ArrowSchema,
    view: &SchemaView<'_>,
) -> Result<DataType, CoreError> {
    view.validate_children()?;
    // Validate every nested pointer and metadata string before Arrow's
    // convenience conversion traverses it.
    for index in 0..view.children.len() {
        let _ = decode_arrow_field(view.child(index)?)?;
    }
    if let Some(dictionary) = view.dictionary()? {
        let _ = decode_arrow_field(dictionary)?;
    }
    DataType::try_from(schema).map_err(|_| malformed("unsupported or malformed nested Arrow type"))
}

// repr(C) prefix from the pinned Arrow ABI. The public child accessor
// assumes valid shape, and metadata() interprets values as UTF-8.
#[repr(C)]
struct ArrowSchemaPrefix {
    format: *const c_char,
    name: *const c_char,
    metadata: *const c_char,
    flags: i64,
    n_children: i64,
    children: *const *const FFI_ArrowSchema,
    dictionary: *const FFI_ArrowSchema,
}

fn raw_schema(schema: &FFI_ArrowSchema) -> &ArrowSchemaPrefix {
    // SAFETY: this prefix matches the pinned C ABI and borrows a live schema.
    unsafe { &*ptr::from_ref(schema).cast::<ArrowSchemaPrefix>() }
}

struct SchemaView<'a> {
    raw: &'a ArrowSchemaPrefix,
    format: &'a str,
    children: &'a [*const FFI_ArrowSchema],
}

impl<'a> SchemaView<'a> {
    fn new(schema: &'a FFI_ArrowSchema) -> Result<Self, CoreError> {
        let raw = raw_schema(schema);
        let format =
            schema_text(raw, raw.format)?.ok_or_else(|| malformed("missing Arrow format"))?;
        let count = usize::try_from(raw.n_children)
            .ok()
            .filter(|&len| {
                len <= u32::MAX as usize
                    && len <= isize::MAX as usize / size_of::<*const FFI_ArrowSchema>()
            })
            .ok_or_else(|| malformed("invalid Arrow schema child count"))?;
        let children = if count == 0 {
            &[]
        } else {
            if raw.children.is_null() || !raw.children.is_aligned() {
                return Err(malformed("invalid Arrow schema child array"));
            }
            // SAFETY: the live export supplies count readable C pointer slots.
            // Alignment and the representable byte span were checked above.
            unsafe { slice::from_raw_parts(raw.children, count) }
        };
        Ok(Self {
            raw,
            format,
            children,
        })
    }

    fn child(&self, index: usize) -> Result<&'a FFI_ArrowSchema, CoreError> {
        let child = *self
            .children
            .get(index)
            .ok_or_else(|| malformed("missing Arrow schema child"))?;
        if child.is_null() || !child.is_aligned() {
            return Err(malformed("invalid Arrow schema child"));
        }
        // SAFETY: non-null aligned child pointers in the C export refer to
        // schemas kept alive by its owner. The caller guarantees readable memory.
        Ok(unsafe { &*child })
    }

    fn dictionary(&self) -> Result<Option<&'a FFI_ArrowSchema>, CoreError> {
        let dictionary = self.raw.dictionary;
        if !dictionary.is_aligned() {
            return Err(malformed("unaligned Arrow dictionary schema"));
        }
        // SAFETY: a dictionary schema is optional and owned by this C export.
        Ok(unsafe { dictionary.as_ref() })
    }

    fn validate_children(&self) -> Result<(), CoreError> {
        let count = self.children.len();
        let expected = match self.format {
            "+r" => 2,
            "+l" | "+L" | "+vl" | "+vL" | "+m" => 1,
            format if format.starts_with("+w:") => 1,
            "+s" => count,
            format if format.starts_with("+ud:") || format.starts_with("+us:") => count,
            _ => 0,
        };
        if count != expected {
            return Err(malformed("wrong Arrow schema child count"));
        }
        Ok(())
    }
}

fn schema_text(_owner: &ArrowSchemaPrefix, text: *const c_char) -> Result<Option<&str>, CoreError> {
    if text.is_null() {
        return Ok(None);
    }
    // SAFETY: callers pass the format or name of a live C Data schema; the
    // exporter owns its readable NUL-terminated string for that lifetime.
    unsafe { CStr::from_ptr(text) }
        .to_str()
        .map(Some)
        .map_err(|_| malformed("invalid UTF-8 in Arrow schema"))
}

fn malformed(message: &'static str) -> CoreError {
    CoreError::BatchSchema(message)
}

fn decode_field(
    schema: &FFI_ArrowSchema,
    allow_encoding: bool,
) -> Result<SourceField<'_>, CoreError> {
    let view = SchemaView::new(schema)?;
    let (layout, child_extension) = decode_type(schema, &view, allow_encoding)?;
    Ok(SourceField {
        name: schema_text(view.raw, view.raw.name)?.unwrap_or(""),
        layout,
        extension: child_extension || has_extension_marker(schema)?,
    })
}

fn decode_type(
    schema: &FFI_ArrowSchema,
    view: &SchemaView<'_>,
    allow_encoding: bool,
) -> Result<(SourceLayout, bool), CoreError> {
    view.validate_children()?;
    let dictionary = view.dictionary()?;
    if view.format == "+r" {
        if dictionary.is_some() {
            return Err(malformed("unsupported stacked Arrow encoding"));
        }
        let ends = view.child(0)?;
        let values = view.child(1)?;
        if !allow_encoding {
            return Ok((
                SourceLayout::Flat(SourceType::Unsupported("RunEndEncoded")),
                false,
            ));
        }
        let ends = decode_field(ends, false)?;
        let values = decode_field(values, false)?;
        return Ok((
            SourceLayout::RunEndEncoded {
                ends: ends.layout.as_child_type(),
                values: values.layout.as_child_type(),
                standard_names: ends.name == "run_ends" && values.name == "values",
            },
            ends.extension || values.extension,
        ));
    }
    if let Some(dictionary) = dictionary {
        let key = match view.format {
            "c" => DataType::Int8,
            "C" => DataType::UInt8,
            "s" => DataType::Int16,
            "S" => DataType::UInt16,
            "i" => DataType::Int32,
            "I" => DataType::UInt32,
            "l" => DataType::Int64,
            "L" => DataType::UInt64,
            _ => return Err(malformed("Arrow dictionary key type must be an integer")),
        };
        if !allow_encoding {
            return Ok((
                SourceLayout::Flat(SourceType::Unsupported("Dictionary")),
                false,
            ));
        }
        let value = decode_field(dictionary, false)?;
        return Ok((
            SourceLayout::Dictionary((&key).into(), value.layout.as_child_type()),
            value.extension,
        ));
    }

    Ok((
        SourceLayout::Flat(decode_unencoded_type(schema, view)?),
        false,
    ))
}

// Preserve the diagnostic name of each unsupported outer layout without
// copying child names or decoding nested and variable-width buffers.
fn decode_unencoded_type(
    schema: &FFI_ArrowSchema,
    view: &SchemaView<'_>,
) -> Result<SourceType, CoreError> {
    let name = match view.format {
        "+s" => "Struct",
        "+l" => "List",
        "+L" => "LargeList",
        "+m" => "Map",
        "+vl" | "+vL" => "unsupported",
        format if let Some(size) = format.strip_prefix("+w:") => {
            size.parse::<i32>()
                .map_err(|_| malformed("invalid Arrow fixed-size list width"))?;
            "FixedSizeList"
        }
        format if format.starts_with("+ud:") || format.starts_with("+us:") => "unsupported",
        format if format.starts_with("ts") => match format.as_bytes().get(..4) {
            Some(b"tss:" | b"tsm:" | b"tsu:" | b"tsn:") => "Timestamp",
            _ => return Err(malformed("invalid Arrow timestamp format")),
        },
        format if format.len() <= 1024 => {
            let data_type = DataType::try_from(schema)
                .map_err(|_| malformed("unsupported or malformed Arrow field format"))?;
            return Ok((&data_type).into());
        }
        _ => return Err(malformed("unsupported Arrow format length")),
    };
    Ok(SourceType::Unsupported(name))
}

fn has_extension_marker(schema: &FFI_ArrowSchema) -> Result<bool, CoreError> {
    let metadata = raw_schema(schema).metadata.cast::<u8>();
    if metadata.is_null() {
        return Ok(false);
    }

    // A live C Data schema guarantees a readable metadata buffer encoded as
    // a native-endian entry count and length-prefixed key/value byte strings.
    // The ABI supplies no separate buffer size. Check signed lengths and
    // offsets, and borrow only the bytes needed to compare a candidate key.
    let read_length = |offset: &mut usize| {
        let start = take_metadata_bytes(offset, size_of::<i32>())?;
        // SAFETY: the producing schema owns these four length bytes. The
        // length prefix need not be aligned after a key or value.
        let length = unsafe { metadata.add(start).cast::<i32>().read_unaligned() };
        usize::try_from(length).map_err(|_| malformed("Negative Arrow metadata length"))
    };

    let marker = EXTENSION_TYPE_NAME_KEY.as_bytes();
    let mut offset = 0;
    let entry_count = read_length(&mut offset)?;
    for _ in 0..entry_count {
        let key_length = read_length(&mut offset)?;
        let key_start = take_metadata_bytes(&mut offset, key_length)?;
        let value_length = read_length(&mut offset)?;
        take_metadata_bytes(&mut offset, value_length)?;
        if key_length == marker.len() {
            // SAFETY: these key bytes are part of the producer-owned metadata
            // buffer and are read only while the schema is live.
            let key = unsafe { slice::from_raw_parts(metadata.add(key_start), key_length) };
            if key == marker {
                return Ok(true);
            }
        }
    }
    Ok(false)
}

fn take_metadata_bytes(offset: &mut usize, size: usize) -> Result<usize, CoreError> {
    let start = *offset;
    *offset = start
        .checked_add(size)
        .filter(|&end| end <= isize::MAX as usize)
        .ok_or_else(|| malformed("Arrow metadata length overflow"))?;
    Ok(start)
}
