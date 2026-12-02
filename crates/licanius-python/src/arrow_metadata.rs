use arrow_array::ffi::FFI_ArrowSchema;
use arrow_schema::extension::EXTENSION_TYPE_NAME_KEY;
use arrow_schema::{ArrowError, DataType, Field, Schema};
use pyo3::{PyErr, PyResult};
use std::ffi::c_char;
use std::mem::size_of;
use std::ptr;
use std::slice;

use super::NativeUnsupportedInputError;

pub(super) fn import_record_schema(
    schema: &FFI_ArrowSchema,
    map_error: fn(ArrowError) -> PyErr,
) -> PyResult<Schema> {
    if has_extension_marker(schema).map_err(map_error)? {
        return Err(NativeUnsupportedInputError::new_err(
            "Arrow record root may not be an extension type",
        ));
    }
    if schema.format() != "+s" || schema.dictionary().is_some() {
        return Err(map_error(ArrowError::CDataInterface(
            "Unable to interpret C data struct as a Schema".into(),
        )));
    }

    let fields = schema
        .children()
        .map(|child| {
            let data_type = DataType::try_from(child).map_err(map_error)?;
            let field = Field::new(child.name().unwrap_or(""), data_type, child.nullable())
                .with_dict_is_ordered(child.dictionary_ordered());
            // The compatibility check only needs the presence of the marker.
            let field = if has_extension_marker(child).map_err(map_error)? {
                field.with_metadata([(EXTENSION_TYPE_NAME_KEY, "")])
            } else {
                field
            };
            Ok(field)
        })
        .collect::<PyResult<Vec<_>>>()?;
    Ok(Schema::new(fields))
}

// FFI_ArrowSchema is repr(C) with these first three fields as specified by
// the Arrow C Data interface. Its public metadata() accessor decodes values
// as UTF-8, so read the binary metadata pointer through the C ABI prefix.
#[repr(C)]
struct ArrowSchemaPrefix {
    format: *const c_char,
    name: *const c_char,
    metadata: *const c_char,
}

fn has_extension_marker(schema: &FFI_ArrowSchema) -> Result<bool, ArrowError> {
    let prefix = ptr::from_ref(schema).cast::<ArrowSchemaPrefix>();
    // SAFETY: the prefix matches the layout and types of the pinned Arrow C
    // ABI, and the input schema is live throughout this read.
    let metadata = unsafe { (*prefix).metadata }.cast::<u8>();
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
