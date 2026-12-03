use arrow_array::ffi::FFI_ArrowSchema;
use arrow_schema::extension::EXTENSION_TYPE_NAME_KEY;
use arrow_schema::{ArrowError, DataType, Field, Schema, TimeUnit, UnionFields, UnionMode};
use pyo3::{PyErr, PyResult};
use std::ffi::{CStr, c_char};
use std::mem::size_of;
use std::ptr;
use std::slice;

use crate::NativeUnsupportedInputError;

pub(super) fn import_record_schema(
    schema: &FFI_ArrowSchema,
    map_error: fn(ArrowError) -> PyErr,
) -> PyResult<Schema> {
    if has_extension_marker(schema).map_err(map_error)? {
        return Err(NativeUnsupportedInputError::new_err(
            "Arrow record root may not be an extension type",
        ));
    }
    let root = SchemaView::new(schema).map_err(map_error)?;
    if root.format != "+s" || root.dictionary().map_err(map_error)?.is_some() {
        return Err(map_error(ArrowError::CDataInterface(
            "Unable to interpret C data struct as a Schema".into(),
        )));
    }

    let fields = (0..root.children.len())
        .map(|index| {
            root.child(index)
                .and_then(|child| decode_field(child, true))
                .map_err(map_error)
        })
        .collect::<PyResult<Vec<_>>>()?;
    Ok(Schema::new(fields))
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
    fn new(schema: &'a FFI_ArrowSchema) -> Result<Self, ArrowError> {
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

    fn child(&self, index: usize) -> Result<&'a FFI_ArrowSchema, ArrowError> {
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

    fn dictionary(&self) -> Result<Option<&'a FFI_ArrowSchema>, ArrowError> {
        let dictionary = self.raw.dictionary;
        if !dictionary.is_aligned() {
            return Err(malformed("unaligned Arrow dictionary schema"));
        }
        // SAFETY: a dictionary schema is optional and owned by this C export.
        Ok(unsafe { dictionary.as_ref() })
    }

    fn validate_children(&self) -> Result<(), ArrowError> {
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

fn schema_text(
    _owner: &ArrowSchemaPrefix,
    text: *const c_char,
) -> Result<Option<&str>, ArrowError> {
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

fn malformed(message: &'static str) -> ArrowError {
    ArrowError::CDataInterface(message.into())
}

fn decode_field(schema: &FFI_ArrowSchema, allow_encoding: bool) -> Result<Field, ArrowError> {
    let view = SchemaView::new(schema)?;
    let (data_type, child_extension) = decode_type(schema, &view, allow_encoding)?;
    let field = Field::new(
        schema_text(view.raw, view.raw.name)?.unwrap_or(""),
        data_type,
        schema.nullable(),
    )
    .with_dict_is_ordered(schema.dictionary_ordered());
    if child_extension || has_extension_marker(schema)? {
        Ok(field.with_metadata([(EXTENSION_TYPE_NAME_KEY, "")]))
    } else {
        Ok(field)
    }
}

fn decode_type(
    schema: &FFI_ArrowSchema,
    view: &SchemaView<'_>,
    allow_encoding: bool,
) -> Result<(DataType, bool), ArrowError> {
    view.validate_children()?;
    let dictionary = view.dictionary()?;
    if view.format == "+r" {
        if dictionary.is_some() {
            return Err(malformed("unsupported stacked Arrow encoding"));
        }
        let ends = view.child(0)?;
        let values = view.child(1)?;
        if !allow_encoding {
            let ends = Field::new("run_ends", DataType::Null, false);
            let values = Field::new("values", DataType::Null, true);
            return Ok((DataType::RunEndEncoded(ends.into(), values.into()), false));
        }
        let ends = decode_field(ends, false)?;
        let values = decode_field(values, false)?;
        return Ok((DataType::RunEndEncoded(ends.into(), values.into()), false));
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
                DataType::Dictionary(key.into(), DataType::Null.into()),
                false,
            ));
        }
        let value = decode_field(dictionary, false)?;
        let extension = value.metadata().contains_key(EXTENSION_TYPE_NAME_KEY);
        return Ok((
            DataType::Dictionary(key.into(), value.data_type().clone().into()),
            extension,
        ));
    }

    Ok((decode_unencoded_type(schema, view)?, false))
}

// Keep the reported outer type of unsupported columns. Placeholder child
// types and an omitted timezone are enough for diagnostics, and these types
// cannot match a compilable schema or reach the array importer.
fn decode_unencoded_type(
    schema: &FFI_ArrowSchema,
    view: &SchemaView<'_>,
) -> Result<DataType, ArrowError> {
    let placeholder = || Field::new("", DataType::Null, true).into();
    Ok(match view.format {
        "+s" => DataType::Struct(Default::default()),
        "+l" => DataType::List(placeholder()),
        "+L" => DataType::LargeList(placeholder()),
        "+vl" => DataType::ListView(placeholder()),
        "+vL" => DataType::LargeListView(placeholder()),
        "+m" => DataType::Map(placeholder(), false),
        format if let Some(size) = format.strip_prefix("+w:") => {
            let size = size
                .parse()
                .map_err(|_| malformed("invalid Arrow fixed-size list width"))?;
            DataType::FixedSizeList(placeholder(), size)
        }
        format if format.starts_with("+ud:") => {
            DataType::Union(UnionFields::empty(), UnionMode::Dense)
        }
        format if format.starts_with("+us:") => {
            DataType::Union(UnionFields::empty(), UnionMode::Sparse)
        }
        format if format.starts_with("ts") => {
            let unit = match format.as_bytes().get(..4) {
                Some(b"tss:") => TimeUnit::Second,
                Some(b"tsm:") => TimeUnit::Millisecond,
                Some(b"tsu:") => TimeUnit::Microsecond,
                Some(b"tsn:") => TimeUnit::Nanosecond,
                _ => return Err(malformed("invalid Arrow timestamp format")),
            };
            DataType::Timestamp(unit, None)
        }
        format if format.len() <= 1024 => DataType::try_from(schema)?,
        _ => return Err(malformed("unsupported Arrow format length")),
    })
}

fn has_extension_marker(schema: &FFI_ArrowSchema) -> Result<bool, ArrowError> {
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
        usize::try_from(length)
            .map_err(|_| ArrowError::CDataInterface("Negative Arrow metadata length".into()))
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

fn take_metadata_bytes(offset: &mut usize, size: usize) -> Result<usize, ArrowError> {
    let start = *offset;
    *offset = start
        .checked_add(size)
        .filter(|&end| end <= isize::MAX as usize)
        .ok_or_else(|| ArrowError::CDataInterface("Arrow metadata length overflow".into()))?;
    Ok(start)
}
