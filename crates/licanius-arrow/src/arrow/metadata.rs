use arrow_array::ffi::FFI_ArrowSchema;
use arrow_schema::extension::EXTENSION_TYPE_NAME_KEY;
use arrow_schema::{DataType, Field};
use licanius_core::exact::{ExactLayout, FORMAT_METADATA};
use licanius_core::{
    BoundedText, CoreError, PrimitiveType, SourceField, SourceLayout, SourceType, check_record_root,
};
use pyo3::types::{PyList, PyString, PyTuple};
use pyo3::{exceptions::PyMemoryError, prelude::*};
use std::ffi::{CStr, c_char};
use std::fmt::{self, Write};
use std::mem::size_of;
use std::ptr;
use std::slice;

pub(super) fn preflight_schema(schema: &FFI_ArrowSchema) -> Result<bool, CoreError> {
    SchemaView::new(schema)?.preflight(&mut [0; NESTED_SCHEMA_DEPTH], 0, false)
}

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

    pub(super) fn column_names<'py>(
        &self,
        spellings: &Bound<'py, PyTuple>,
        budget: usize,
    ) -> PyResult<(usize, Bound<'py, PyList>)> {
        let py = spellings.py();
        // Borrow the full spellings. A sorted index lets even very long
        // names share their original storage until exact duplicates are known.
        let required = self
            .len()
            .checked_mul(size_of::<(usize, &str, bool)>())
            .ok_or_else(|| super::map_core_error(py, CoreError::WorkspaceOverflow, budget))?;
        if required > budget {
            return Err(super::memory_budget_error(py, required, budget));
        }
        let mut index = Vec::new();
        index
            .try_reserve_exact(self.len())
            .map_err(|_| PyMemoryError::new_err("could not reserve Arrow name bindings"))?;
        for position in 0..self.len() {
            let name = self
                .nested_field(position)
                .and_then(|field| field.name())
                .map_err(|error| super::map_core_error(py, error, budget))?;
            index.push((position, name, false));
        }
        index.sort_unstable_by(|a, b| a.1.cmp(b.1).then(a.0.cmp(&b.0)));
        let mut previous = None;
        for (_, name, repeated) in &mut index {
            *repeated = previous == Some(*name);
            previous = Some(*name);
        }
        index.sort_unstable_by_key(|entry| entry.0);
        let columns = PyList::empty(py);
        for (_, name, repeated) in index {
            let match_index = find_spelling(spellings, name)?;
            columns.append((
                match_index,
                repeated,
                BoundedText::<256>::new(name).as_str(),
            ))?;
        }
        Ok((required, columns))
    }
}

fn find_spelling(spellings: &Bound<'_, PyTuple>, name: &str) -> PyResult<Option<usize>> {
    let mut start = 0;
    let mut end = spellings.len();
    while start < end {
        let mid = start + (end - start) / 2;
        let spelling = spellings.get_item(mid)?;
        match spelling.cast::<PyString>()?.to_str()?.cmp(name) {
            std::cmp::Ordering::Less => start = mid + 1,
            std::cmp::Ordering::Greater => end = mid,
            std::cmp::Ordering::Equal => return Ok(Some(mid)),
        }
    }
    Ok(None)
}

pub(super) use licanius_core::exact::SCHEMA_DEPTH as NESTED_SCHEMA_DEPTH;

// repr(C) prefix from the pinned Arrow ABI. The public child accessor
// assumes valid shape, and metadata() interprets values as UTF-8.
#[repr(C)]
#[derive(Clone, Copy)]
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

    pub(super) fn format(&self) -> &str {
        self.format
    }

    pub(super) fn child_count(&self) -> usize {
        self.children.len()
    }

    pub(super) fn nested_child(&self, index: usize) -> Result<Self, CoreError> {
        Self::new(self.child(index)?)
    }

    pub(super) fn dictionary(&self) -> Result<Option<&'a FFI_ArrowSchema>, CoreError> {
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

    pub(super) fn nested_matches(
        &self,
        budget: &licanius_core::extensions::MetadataBudget,
        expected: &Field,
    ) -> Result<bool, CoreError> {
        let schema = self.schema;
        let (name, payload) = extension_metadata(schema)?;
        // Continue checking corresponding children after a readable mismatch.
        // Parsing and schema-wide limits apply to every selected sibling.
        let mut matched = budget.matches(expected, name, payload)?;
        if let Some(dict) = self.dictionary()? {
            let DataType::Dictionary(key, value) = expected.data_type() else {
                return Ok(false);
            };
            let expected_key = match key.as_ref() {
                DataType::Int8 => "c",
                DataType::UInt8 => "C",
                DataType::Int16 => "s",
                DataType::UInt16 => "S",
                DataType::Int32 => "i",
                DataType::UInt32 => "I",
                DataType::Int64 => "l",
                DataType::UInt64 => "L",
                _ => return Ok(false),
            };
            matched &= self.format == expected_key;
            matched &= Self::new(dict)?.nested_matches(
                budget,
                &licanius_core::extensions::dictionary_value(expected, value),
            )?;
            return Ok(matched);
        }
        if let DataType::RunEndEncoded(end, value) = expected.data_type() {
            if self.format != "+r" {
                return Ok(false);
            }
            let e = Self::new(self.child(0)?)?;
            let v = Self::new(self.child(1)?)?;
            matched &= e.name()? == "run_ends" && v.name()? == "values";
            matched &= e.nested_matches(budget, end)?;
            matched &= v.nested_matches(budget, value)?;
            return Ok(matched);
        }
        if matches!(expected.data_type(), DataType::Dictionary(..)) {
            return Ok(false);
        }
        if let Some(format) = expected.metadata().get(FORMAT_METADATA) {
            return Ok(matched
                && ExactLayout::parse(format).map_err(malformed)?
                    == ExactLayout::parse(self.format).map_err(malformed)?);
        }
        let timestamp = licanius_core::extensions::timestamp(expected);
        let expected = expected.data_type();
        match expected {
            DataType::Struct(fields) if self.format == "+s" => {
                matched &= fields.len() == self.children.len();
                for (index, field) in fields.iter().take(self.children.len()).enumerate() {
                    let child = Self::new(self.child(index)?)?;
                    matched &= !timestamp || child.raw.flags & 2 == 0;
                    matched &= child.name()? == field.name();
                    matched &= child.nested_matches(budget, field)?;
                }
                Ok(matched)
            }
            DataType::List(item)
            | DataType::LargeList(item)
            | DataType::ListView(item)
            | DataType::LargeListView(item)
            | DataType::FixedSizeList(item, _) => {
                let same_kind = match expected {
                    DataType::List(_) => self.format == "+l",
                    DataType::LargeList(_) => self.format == "+L",
                    DataType::ListView(_) => self.format == "+vl",
                    DataType::LargeListView(_) => self.format == "+vL",
                    DataType::FixedSizeList(_, width) => {
                        let Some(actual) = self.format.strip_prefix("+w:") else {
                            return Ok(false);
                        };
                        matched &= actual.parse::<i32>().ok() == Some(*width);
                        true
                    }
                    _ => false,
                };
                if !same_kind {
                    return Ok(false);
                }
                matched &= Self::new(self.child(0)?)?.nested_matches(budget, item)?;
                Ok(matched)
            }
            DataType::Map(entries, sorted) if self.format == "+m" => {
                let entry = Self::new(self.child(0)?)?;
                let DataType::Struct(fields) = entries.data_type() else {
                    return Ok(false);
                };
                matched &= (self.raw.flags & 4 != 0) == *sorted && entry.raw.flags & 2 == 0;
                if entry.format != "+s" || entry.children.len() != 2 {
                    return Ok(false);
                }
                let key = Self::new(entry.child(0)?)?;
                matched &= key.raw.flags & 2 == 0;
                matched &= key.nested_matches(budget, &fields[0])?;
                matched &= Self::new(entry.child(1)?)?.nested_matches(budget, &fields[1])?;
                Ok(matched)
            }
            DataType::Union(fields, mode) => {
                let (actual_mode, ids) = if let Some(ids) = self.format.strip_prefix("+ud:") {
                    (arrow_schema::UnionMode::Dense, ids)
                } else if let Some(ids) = self.format.strip_prefix("+us:") {
                    (arrow_schema::UnionMode::Sparse, ids)
                } else {
                    return Ok(false);
                };
                matched &= actual_mode == *mode;
                matched &= self.children.len() == fields.len();
                for (index, ((id, field), raw)) in fields
                    .iter()
                    .zip(ids.split(','))
                    .take(self.children.len())
                    .enumerate()
                {
                    let child = Self::new(self.child(index)?)?;
                    matched &= raw.parse::<i8>().ok() == Some(id);
                    matched &= child.name()? == field.name();
                    matched &= child.nested_matches(budget, field)?;
                }
                Ok(matched)
            }
            _ => Ok(matched
                && !self.format.starts_with('+')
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
                SourceType::Scalar(PrimitiveType::FixedSizeBinary(width)) => {
                    write!(out, "FixedSizeBinary({width})")?;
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
            "+s" | "+l" | "+L" | "+vl" | "+vL" | "+r" => {}
            "+m" => {
                let entry = Self::new(self.child(0)?)?;
                if entry.format != "+s"
                    || entry.raw.flags & 2 != 0
                    || entry.children.len() != 2
                    || Self::new(entry.child(0)?)?.raw.flags & 2 != 0
                {
                    return Err(malformed("invalid Arrow map entries or key"));
                }
            }
            format if format.starts_with("+ud:") || format.starts_with("+us:") => {
                let ids = &format[4..];
                let mut used = [false; 256];
                let mut count = 0;
                for id in ids.split(',').filter(|_| !ids.is_empty()) {
                    let id = id
                        .parse::<i8>()
                        .map_err(|_| malformed("invalid Arrow union type id"))?;
                    if id < 0 || std::mem::replace(&mut used[id as u8 as usize], true) {
                        return Err(malformed("duplicate Arrow union type id"));
                    }
                    count += 1;
                }
                if count == 0 || count != self.children.len() {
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
            DataType::Map(..) => out.write_str("Map"),
            DataType::Union(_, mode) => write!(out, "{mode:?}Union"),
            DataType::LargeList(_) => out.write_str("LargeList"),
            DataType::ListView(_) => out.write_str("ListView"),
            DataType::LargeListView(_) => out.write_str("LargeListView"),
            DataType::FixedSizeList(_, w) => write!(out, "FixedSizeList({w})"),
            DataType::FixedSizeBinary(width) => write!(out, "FixedSizeBinary({width})"),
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
                SourceType::Scalar(PrimitiveType::FixedSizeBinary(width)) if width < 0 => {
                    Err(malformed("negative fixed binary width"))
                }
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
    Ok(extension_metadata(schema)?.0.is_some())
}

type ExtensionMetadata<'a> = (Option<&'a [u8]>, Option<&'a [u8]>);
fn extension_metadata(schema: &FFI_ArrowSchema) -> Result<ExtensionMetadata<'_>, CoreError> {
    let metadata = raw_schema(schema).metadata.cast::<u8>();
    if metadata.is_null() {
        return Ok((None, None));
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
    let (mut name, mut payload) = (None, None);
    let entry_count = read_length(&mut offset)?;
    for _ in 0..entry_count {
        let key_length = read_length(&mut offset)?;
        let key_start = take_metadata_bytes(&mut offset, key_length)?;
        let value_length = read_length(&mut offset)?;
        let value_start = take_metadata_bytes(&mut offset, value_length)?;
        if metadata.addr().checked_add(offset).is_none() {
            return Err(malformed("Arrow metadata address overflow"));
        }
        if key_length == marker.len() || key_length == licanius_core::extensions::PAYLOAD.len() {
            // SAFETY: these key bytes are part of the producer-owned metadata
            // buffer and are read only while the schema is live.
            let key = unsafe { slice::from_raw_parts(metadata.add(key_start), key_length) };
            let dest = if key == marker {
                &mut name
            } else if key == licanius_core::extensions::PAYLOAD.as_bytes() {
                &mut payload
            } else {
                continue;
            };
            // SAFETY: this range was checked above and borrows the live schema's
            // length-prefixed buffer for at most the schema lifetime.
            let bytes = unsafe { slice::from_raw_parts(metadata.add(value_start), value_length) };
            if dest.replace(bytes).is_some() {
                return Err(malformed("duplicate reserved Arrow metadata key"));
            }
        }
    }
    Ok((name, payload))
}

fn take_metadata_bytes(offset: &mut usize, size: usize) -> Result<usize, CoreError> {
    let start = *offset;
    *offset = start
        .checked_add(size)
        .filter(|&end| end <= isize::MAX as usize)
        .ok_or_else(|| malformed("Arrow metadata length overflow"))?;
    Ok(start)
}

// The owned root and renamed children use the C Data ABI. Unchanged
// children are borrowed from the original schema, which the root retains.
#[repr(C)]
struct SchemaExport {
    header: ArrowSchemaPrefix,
    release: Option<unsafe extern "C" fn(*mut FFI_ArrowSchema)>,
    private: *mut SchemaExportOwner,
}

pub(super) type SharedSchema = std::sync::Arc<std::sync::Mutex<FFI_ArrowSchema>>;
struct SchemaExportOwner {
    _source: SharedSchema,
    _selection: Option<super::project::Projection>,
    _renamed: Vec<SchemaExport>,
    children: Vec<*const FFI_ArrowSchema>,
}

unsafe extern "C" fn release_schema_view(schema: *mut FFI_ArrowSchema) {
    // SAFETY: the callback is installed only on our initialized C views.
    let view = unsafe { &mut *schema.cast::<SchemaExport>() };
    view.release = None;
    if !view.private.is_null() {
        // SAFETY: the root owns this Box exactly once. Child views borrow it.
        drop(unsafe { Box::from_raw(view.private) });
    }
}

pub(super) fn export_projection(
    schema: &SharedSchema,
    selection: Option<&super::project::Projection>,
) -> PyResult<FFI_ArrowSchema> {
    let schema_guard = schema.lock().expect("Arrow schema view lock");
    let mut header = *raw_schema(&schema_guard);
    let mut owner = Box::new(SchemaExportOwner {
        _source: schema.clone(),
        _selection: selection.cloned(),
        _renamed: Vec::new(),
        children: Vec::new(),
    });
    if let Some(selection) = selection {
        let allocation_error = |_| PyMemoryError::new_err("could not allocate Arrow schema export");
        let renamed_count = selection.iter().filter(|(_, name)| name.is_some()).count();
        owner
            ._renamed
            .try_reserve_exact(renamed_count)
            .map_err(allocation_error)?;
        owner
            .children
            .try_reserve_exact(selection.len())
            .map_err(allocation_error)?;
        for (index, renamed) in selection.iter() {
            // SAFETY: SourceSchema preflight checked the live schema and project
            // checked that every index is within the original child table.
            let child = unsafe { *header.children.add(*index) };
            if let Some(name) = renamed {
                // SAFETY: the preflight also checked this child address.
                let mut view = unsafe { *raw_schema(&*child) };
                view.name = name.as_ptr();
                owner._renamed.push(SchemaExport {
                    header: view,
                    release: Some(release_schema_view),
                    private: ptr::null_mut(),
                });
                owner
                    .children
                    .push(ptr::from_ref(owner._renamed.last().expect("renamed field")).cast());
            } else {
                owner.children.push(child);
            }
        }
        header.children = owner.children.as_ptr();
        header.n_children = selection.len() as i64;
    }
    let mut view = SchemaExport {
        header,
        release: Some(release_schema_view),
        private: Box::into_raw(owner),
    };
    const {
        assert!(size_of::<SchemaExport>() == size_of::<FFI_ArrowSchema>());
    }
    // SAFETY: the repr(C) layout is ArrowSchema. The root owns all view
    // metadata and keeps the original producer schema alive until release.
    Ok(unsafe { FFI_ArrowSchema::from_raw(ptr::from_mut(&mut view).cast()) })
}
