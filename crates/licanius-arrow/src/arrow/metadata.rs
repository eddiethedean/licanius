use arrow_array::ffi::FFI_ArrowSchema;
use arrow_schema::extension::EXTENSION_TYPE_NAME_KEY;
use arrow_schema::{DataType, Field};
use licanius_core::exact::{ExactLayout, FORMAT_METADATA};
use licanius_core::{
    BoundedText, CoreError, PrimitiveType, SourceField, SourceLayout, SourceType, check_record_root,
};
use pyo3::{exceptions::PyMemoryError, prelude::*};
use std::collections::HashMap;
use std::ffi::{CStr, c_char};
use std::fmt::{self, Write};
use std::mem::size_of;
use std::ptr;
use std::slice;

pub(super) fn preflight_schema(schema: &FFI_ArrowSchema) -> Result<bool, CoreError> {
    SchemaView::new(schema)?.preflight(&mut [0; NESTED_SCHEMA_DEPTH], 0, false)
}

pub(super) type ColumnNames = Vec<(Option<usize>, bool, String)>;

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

    pub(super) fn nested_field(&self, index: usize) -> Result<SchemaView<'a>, CoreError> {
        SchemaView::new(self.0.child(index)?)
    }

    pub(super) fn preflight_nested(&self) -> Result<(), CoreError> {
        preflight_schema(self.0.schema).map(drop)
    }

    pub(super) fn column_names(&self, py: Python<'_>, spellings: &[&str]) -> PyResult<ColumnNames> {
        let allocation_error = |_| PyMemoryError::new_err("could not reserve Arrow name bindings");
        let mut known = HashMap::new();
        known
            .try_reserve(spellings.len())
            .map_err(allocation_error)?;
        known.extend(
            spellings
                .iter()
                .copied()
                .enumerate()
                .map(|(index, name)| (name, index)),
        );
        let mut seen = std::collections::HashSet::new();
        seen.try_reserve(self.len()).map_err(allocation_error)?;
        let mut columns = Vec::new();
        columns
            .try_reserve_exact(self.len())
            .map_err(allocation_error)?;
        for index in 0..self.len() {
            let name = self
                .nested_field(index)
                .and_then(|field| field.name())
                .map_err(|error| super::map_core_error(py, error, 0))?;
            let bounded = BoundedText::<256>::new(name);
            columns.push((
                known.get(name).copied(),
                !seen.insert(name),
                bounded.as_str().to_owned(),
            ));
        }
        Ok(columns)
    }
}

pub(super) use licanius_core::exact::SCHEMA_DEPTH as NESTED_SCHEMA_DEPTH;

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

#[derive(Clone, Copy)]
pub(super) struct SchemaView<'a> {
    schema: &'a FFI_ArrowSchema,
    raw: &'a ArrowSchemaPrefix,
    format: &'a str,
    children: &'a [*const FFI_ArrowSchema],
}

impl<'a> SchemaView<'a> {
    pub(super) fn new(schema: &'a FFI_ArrowSchema) -> Result<Self, CoreError> {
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
            if raw.children.is_null()
                || !raw.children.is_aligned()
                || raw
                    .children
                    .addr()
                    .checked_add(count * size_of::<*const FFI_ArrowSchema>())
                    .is_none()
            {
                return Err(malformed("invalid Arrow schema child array"));
            }
            // SAFETY: the live export supplies count readable C pointer slots.
            // Alignment and the representable byte span were checked above.
            unsafe { slice::from_raw_parts(raw.children, count) }
        };
        Ok(Self {
            schema,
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

    pub(super) fn name(&self) -> Result<&'a str, CoreError> {
        schema_text(self.raw, self.raw.name)?.ok_or_else(|| malformed("missing Arrow field name"))
    }

    pub(super) fn nested_matches(&self, expected: &Field) -> Result<bool, CoreError> {
        let schema = self.schema;
        if self.dictionary()?.is_some() || has_extension_marker(schema)? {
            return Ok(false);
        }
        if let Some(format) = expected.metadata().get(FORMAT_METADATA) {
            return Ok(ExactLayout::parse(format).map_err(malformed)?
                == ExactLayout::parse(self.format).map_err(malformed)?);
        }
        let expected = expected.data_type();
        match expected {
            DataType::Struct(fields) if self.format == "+s" => {
                if fields.len() != self.children.len() {
                    return Ok(false);
                }
                for (index, field) in fields.iter().enumerate() {
                    let child = Self::new(self.child(index)?)?;
                    if child.name()? != field.name() || !child.nested_matches(field)? {
                        return Ok(false);
                    }
                }
                Ok(true)
            }
            DataType::List(item) if self.format == "+l" => {
                Self::new(self.child(0)?)?.nested_matches(item)
            }
            _ => Ok(!self.format.starts_with('+')
                && decode_unencoded_type(schema, self)? == SourceType::from(expected)
                && matches!(SourceType::from(expected), SourceType::Scalar(_))),
        }
    }

    pub(super) fn describe(&self) -> BoundedText<128> {
        describe_type(|out| self.write_type(out))
    }

    fn write_type(&self, out: &mut TypeDescription) -> fmt::Result {
        if !self.raw.dictionary.is_null() {
            return out.write_str("Dictionary");
        }
        let name = match self.format {
            "+s" => {
                out.write_str("Struct<")?;
                for index in 0..self.children.len() {
                    if index != 0 {
                        out.write_str(", ")?;
                    }
                    let child = Self::new(self.child(index).map_err(|_| fmt::Error)?)
                        .map_err(|_| fmt::Error)?;
                    out.write_str(child.name().map_err(|_| fmt::Error)?)?;
                    out.write_str(": ")?;
                    child.write_type(out)?;
                }
                out.write_str(">")?;
                ""
            }
            "+l" => {
                out.write_str("List<")?;
                Self::new(self.child(0).map_err(|_| fmt::Error)?)
                    .map_err(|_| fmt::Error)?
                    .write_type(out)?;
                out.write_str(">")?;
                ""
            }
            "+L" => "LargeList",
            "+vl" => "ListView",
            "+vL" => "LargeListView",
            "+m" => "Map",
            "+r" => "RunEndEncoded",
            format if format.starts_with("+w:") => "FixedSizeList",
            format if format.starts_with("+ud:") || format.starts_with("+us:") => "Union",
            _ => match decode_unencoded_type(self.schema, self).map_err(|_| fmt::Error)? {
                SourceType::Exact(layout) => {
                    write!(out, "{layout}")?;
                    ""
                }
                source => source.name(),
            },
        };
        out.write_str(name)?;
        if has_extension_marker(self.schema).map_err(|_| fmt::Error)? {
            out.write_str(" (extension)")?;
        }
        Ok(())
    }

    fn preflight(
        &self,
        active: &mut [usize; NESTED_SCHEMA_DEPTH],
        depth: usize,
        require_name: bool,
    ) -> Result<bool, CoreError> {
        let address = ptr::from_ref(self.schema).addr();
        if self.schema.release().is_none() {
            return Err(malformed("Arrow schema child has no live owner"));
        }
        if depth >= active.len() || active[..depth].contains(&address) {
            return Err(malformed("cyclic or excessively deep Arrow schema"));
        }
        active[depth] = address;
        if require_name {
            self.name()?;
        } else {
            schema_text(self.raw, self.raw.name)?;
        }
        self.validate_children()?;
        let mut extension = has_extension_marker(self.schema)?;
        if let Some(dictionary) = self.dictionary()? {
            if !matches!(self.format, "c" | "C" | "s" | "S" | "i" | "I" | "l" | "L") {
                return Err(malformed("Arrow dictionary key type must be an integer"));
            }
            extension |= Self::preflight_child(dictionary, active, depth, false)?;
        }
        match self.format {
            "+s" | "+l" | "+L" | "+vl" | "+vL" | "+m" | "+r" => {}
            format if format.starts_with("+ud:") || format.starts_with("+us:") => {
                let ids = &format[4..];
                let mut used = [false; 256];
                let mut count = 0;
                for id in ids.split(',').filter(|_| !ids.is_empty()) {
                    let id = id
                        .parse::<i8>()
                        .map_err(|_| malformed("invalid Arrow union type id"))?;
                    if std::mem::replace(&mut used[id as u8 as usize], true) {
                        return Err(malformed("duplicate Arrow union type id"));
                    }
                    count += 1;
                }
                if count != self.children.len() {
                    return Err(malformed("wrong Arrow union type id count"));
                }
            }
            _ if self.raw.dictionary.is_null() => {
                decode_unencoded_type(self.schema, self)?;
            }
            _ => {}
        }
        for index in 0..self.children.len() {
            extension |=
                Self::preflight_child(self.child(index)?, active, depth, self.format == "+s")?;
        }
        Ok(extension)
    }

    fn preflight_child(
        child: &'a FFI_ArrowSchema,
        active: &mut [usize; NESTED_SCHEMA_DEPTH],
        parent_depth: usize,
        require_name: bool,
    ) -> Result<bool, CoreError> {
        let depth = parent_depth + 1;
        if depth >= active.len() || active[..depth].contains(&ptr::from_ref(child).addr()) {
            return Err(malformed("cyclic or excessively deep Arrow schema"));
        }
        Self::new(child)?.preflight(active, depth, require_name)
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

pub(super) fn describe_expected(field: &Field) -> BoundedText<128> {
    fn write_type(field: &Field, out: &mut TypeDescription) -> fmt::Result {
        if let Some(format) = field.metadata().get(FORMAT_METADATA) {
            let layout = ExactLayout::parse(format)
                .map_err(|_| fmt::Error)?
                .ok_or(fmt::Error)?;
            return write!(out, "{layout}");
        }
        match field.data_type() {
            DataType::Struct(fields) => {
                out.write_str("Struct<")?;
                for (index, field) in fields.iter().enumerate() {
                    if index != 0 {
                        out.write_str(", ")?;
                    }
                    out.write_str(field.name())?;
                    out.write_str(": ")?;
                    write_type(field, out)?;
                }
                out.write_str(">")
            }
            DataType::List(item) => {
                out.write_str("List<")?;
                write_type(item, out)?;
                out.write_str(">")
            }
            _ => out.write_str(SourceType::from(field.data_type()).name()),
        }
    }
    describe_type(|out| write_type(field, out))
}

struct TypeDescription {
    // Keep enough room for one UTF-8 character beyond the final limit,
    // so the bounded text helper can attach the truncation marker.
    bytes: [u8; 132],
    len: usize,
}

impl Write for TypeDescription {
    fn write_str(&mut self, text: &str) -> fmt::Result {
        let mut take = text.len();
        let remaining = self.bytes.len() - self.len;
        if take > remaining {
            take = remaining;
            while !text.is_char_boundary(take) {
                take -= 1;
            }
        }
        self.bytes[self.len..self.len + take].copy_from_slice(&text.as_bytes()[..take]);
        self.len += take;
        if self.len > 128 {
            Err(fmt::Error)
        } else {
            Ok(())
        }
    }
}

fn describe_type(write_type: impl FnOnce(&mut TypeDescription) -> fmt::Result) -> BoundedText<128> {
    let mut out = TypeDescription {
        bytes: [0; 132],
        len: 0,
    };
    let _ = write_type(&mut out);
    match std::str::from_utf8(&out.bytes[..out.len]) {
        Ok(text) => BoundedText::new(text),
        Err(_) => BoundedText::new("unsupported"),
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

fn decode_type<'a>(
    schema: &'a FFI_ArrowSchema,
    view: &SchemaView<'a>,
    allow_encoding: bool,
) -> Result<(SourceLayout<'a>, bool), CoreError> {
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
            "c" => PrimitiveType::Int8,
            "C" => PrimitiveType::UInt8,
            "s" => PrimitiveType::Int16,
            "S" => PrimitiveType::UInt16,
            "i" => PrimitiveType::Int32,
            "I" => PrimitiveType::UInt32,
            "l" => PrimitiveType::Int64,
            "L" => PrimitiveType::UInt64,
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
            SourceLayout::Dictionary(SourceType::Scalar(key), value.layout.as_child_type()),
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
fn decode_unencoded_type<'a>(
    schema: &FFI_ArrowSchema,
    view: &SchemaView<'a>,
) -> Result<SourceType<'a>, CoreError> {
    if let Some(layout) = ExactLayout::parse(view.format).map_err(malformed)? {
        return Ok(SourceType::Exact(layout));
    }
    let name = match view.format {
        "+s" => "Struct",
        "+l" => "List",
        "+L" => "LargeList",
        "+m" => "Map",
        "+vl" | "+vL" => "unsupported",
        format if let Some(size) = format.strip_prefix("+w:") => {
            if size
                .parse::<u32>()
                .ok()
                .filter(|&size| size <= i32::MAX as u32)
                .is_none()
            {
                return Err(malformed("invalid Arrow fixed-size list width"));
            }
            "FixedSizeList"
        }
        format if format.starts_with("+ud:") || format.starts_with("+us:") => "unsupported",
        format if format.len() <= 1024 => {
            let data_type = DataType::try_from(schema)
                .map_err(|_| malformed("unsupported or malformed Arrow field format"))?;
            return match (&data_type).into() {
                SourceType::Scalar(kind) => Ok(SourceType::Scalar(kind)),
                SourceType::Unsupported(name) => Ok(SourceType::Unsupported(name)),
                SourceType::Exact(_) => unreachable!("exact formats handled before narrowing"),
            };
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
        if metadata.addr().checked_add(*offset).is_none() {
            return Err(malformed("Arrow metadata address overflow"));
        }
        // SAFETY: the producing schema owns these four length bytes. The
        // length prefix need not be aligned after a key or value.
        let length = unsafe { metadata.add(start).cast::<i32>().read_unaligned() };
        usize::try_from(length).map_err(|_| malformed("Negative Arrow metadata length"))
    };

    let marker = EXTENSION_TYPE_NAME_KEY.as_bytes();
    let mut offset = 0;
    let mut found = false;
    let entry_count = read_length(&mut offset)?;
    for _ in 0..entry_count {
        let key_length = read_length(&mut offset)?;
        let key_start = take_metadata_bytes(&mut offset, key_length)?;
        let value_length = read_length(&mut offset)?;
        take_metadata_bytes(&mut offset, value_length)?;
        if metadata.addr().checked_add(offset).is_none() {
            return Err(malformed("Arrow metadata address overflow"));
        }
        if key_length == marker.len() {
            // SAFETY: these key bytes are part of the producer-owned metadata
            // buffer and are read only while the schema is live.
            let key = unsafe { slice::from_raw_parts(metadata.add(key_start), key_length) };
            found |= key == marker;
        }
    }
    Ok(found)
}

fn take_metadata_bytes(offset: &mut usize, size: usize) -> Result<usize, CoreError> {
    let start = *offset;
    *offset = start
        .checked_add(size)
        .filter(|&end| end <= isize::MAX as usize)
        .ok_or_else(|| malformed("Arrow metadata length overflow"))?;
    Ok(start)
}
