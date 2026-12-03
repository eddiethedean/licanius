//! Preflight for the supported fixed-width C Data layouts.
use arrow_array::ffi::{FFI_ArrowArray, from_ffi_and_data_type};
use arrow_array::{RecordBatch, StructArray};
use arrow_buffer::{bit_chunk_iterator::UnalignedBitChunk, bit_iterator::BitSliceIterator};
use arrow_schema::{DataType, Schema};
use pyo3::PyResult;
use std::ffi::c_void;
use std::mem::{align_of, size_of};
use std::{ptr, slice};

use super::ensure_nonnull_record_root;
use crate::NativeUnsupportedInputError;

pub(super) fn import_batch(array: FFI_ArrowArray, schema: &Schema) -> PyResult<RecordBatch> {
    check_record(&array, schema).map_err(NativeUnsupportedInputError::new_err)?;
    let data_type = DataType::Struct(schema.fields().clone());
    // SAFETY: the live C Data owner supplies stable, readable buffers and
    // pointer tables. Layouts, spans and encoded invariants were checked
    // above. Arrow takes ownership exactly once and realigns flat value
    // buffers when needed before constructing typed arrays.
    let data = unsafe { from_ffi_and_data_type(array, data_type) }.map_err(|_| {
        NativeUnsupportedInputError::new_err("could not import Arrow record buffers")
    })?;
    let root = StructArray::from(data);
    ensure_nonnull_record_root(&root)?;
    // The root validity and column structure are checked. This conversion
    // preserves the actual column validity and leaves nullability to Licanius.
    Ok(RecordBatch::from(root))
}

// Prefix of the pinned repr(C) FFI_ArrowArray. Its public accessors assume
// nonnegative lengths and counts and present child and buffer pointer tables.
#[repr(C)]
struct ArrayHeader {
    length: i64,
    null_count: i64,
    offset: i64,
    n_buffers: i64,
    n_children: i64,
    buffers: *const *const u8,
    children: *const *const FFI_ArrowArray,
    dictionary: *const FFI_ArrowArray,
}

type Check<T> = Result<T, &'static str>;

struct ArrayView<'a> {
    raw: &'a ArrayHeader,
    len: usize,
    offset: usize,
    end: usize,
}

impl<'a> ArrayView<'a> {
    fn new(owner: &'a FFI_ArrowArray) -> Check<Self> {
        if owner.is_released() {
            return Err("Arrow array does not own a live export");
        }
        // SAFETY: a live C Data array uses this pinned repr(C) prefix.
        let raw = unsafe { &*ptr::from_ref(owner).cast::<ArrayHeader>() };
        let len = usize::try_from(raw.length).map_err(|_| "invalid Arrow array length")?;
        let offset = usize::try_from(raw.offset).map_err(|_| "invalid Arrow array offset")?;
        let end = offset
            .checked_add(len)
            .filter(|&end| end <= isize::MAX as usize)
            .ok_or("Arrow array span overflow")?;
        if raw.null_count < -1 || raw.null_count > raw.length {
            return Err("invalid Arrow array null count");
        }
        Ok(Self {
            raw,
            len,
            offset,
            end,
        })
    }

    fn shape(&self, buffers: i64, children: usize, dictionary: bool) -> Check<()> {
        if self.raw.n_buffers != buffers
            || self.raw.n_children != i64::try_from(children).unwrap_or(-1)
            || dictionary == self.raw.dictionary.is_null()
            || (buffers != 0 && self.raw.buffers.is_null())
            || (children != 0 && (self.raw.children.is_null() || !self.raw.children.is_aligned()))
            || children > isize::MAX as usize / size_of::<*const c_void>()
        {
            return Err("Arrow array does not match the declared buffer or child structure");
        }
        Ok(())
    }

    fn child(&self, index: usize) -> Check<Self> {
        // SAFETY: callers check the pointer table with shape() and use only
        // indices below the checked child count. The producer owns the slots.
        let child = unsafe { self.raw.children.add(index).read() };
        self.borrow_child(child)
    }

    fn borrow_child(&self, child: *const FFI_ArrowArray) -> Check<Self> {
        if child.is_null() || !child.is_aligned() {
            return Err("invalid Arrow child array");
        }
        // SAFETY: children belong to the live export and remain readable
        // while the parent is borrowed. The pointer was checked above.
        Self::new(unsafe { &*child })
    }

    fn buffer(&self, index: usize) -> *const u8 {
        // SAFETY: callers check shape() and pass a buffer index within the
        // count. The C ABI importer also accepts unaligned buffer tables.
        unsafe { self.raw.buffers.add(index).read_unaligned() }
    }

    fn validity(&self) -> Check<Option<Validity<'a>>> {
        let bitmap = self.buffer(0);
        if bitmap.is_null() {
            if self.raw.null_count > 0 {
                return Err("missing Arrow validity buffer");
            }
            return Ok(None);
        }
        // SAFETY: C Data guarantees a readable bitmap through the checked
        // logical span. A producer's allocation extent is outside the ABI.
        let bytes = unsafe { slice::from_raw_parts(bitmap, self.end.div_ceil(8)) };
        Ok(Some(Validity {
            bytes,
            offset: self.offset,
        }))
    }

    fn values_buffer(&self, data_type: &DataType) -> Check<()> {
        let buffer = self.buffer(1);
        let bytes = if *data_type == DataType::Boolean {
            self.end.div_ceil(8)
        } else {
            let width = data_type
                .primitive_width()
                .ok_or("unsupported Arrow value buffer type")?;
            self.end
                .checked_mul(width)
                .filter(|&bytes| bytes <= isize::MAX as usize)
                .ok_or("Arrow value buffer span overflow")?
        };
        if bytes != 0 && buffer.is_null() {
            return Err("missing Arrow value buffer");
        }
        Ok(())
    }

    fn primitive(&self, ty: &DataType) -> Check<Option<Validity<'a>>> {
        self.shape(2, 0, false)?;
        self.values_buffer(ty)?;
        self.validity()
    }

    fn check_value_alignment(&self, ty: &DataType) -> Check<()> {
        let alignment = ty.primitive_width().unwrap_or(1).min(align_of::<u64>());
        if self.end != 0 && !(self.buffer(1) as usize).is_multiple_of(alignment) {
            return Err("misaligned Arrow value buffer");
        }
        Ok(())
    }

    fn check_known_nulls(&self, nulls: usize) -> Check<()> {
        if self.raw.null_count >= 0 && self.raw.null_count as usize != nulls {
            return Err("Arrow validity disagrees with the declared null count");
        }
        Ok(())
    }

    fn typed_buffer<T: Copy>(&self) -> *const T {
        self.buffer(1).cast()
    }
}

#[derive(Clone, Copy)]
struct Validity<'a> {
    bytes: &'a [u8],
    offset: usize,
}

impl Validity<'_> {
    fn is_valid(self, index: usize) -> bool {
        let bit = self.offset + index;
        self.bytes[bit / 8] & (1 << (bit % 8)) != 0
    }

    fn null_count(self, len: usize) -> usize {
        len - UnalignedBitChunk::new(self.bytes, self.offset, len).count_ones()
    }
}

fn check_record(array: &FFI_ArrowArray, schema: &Schema) -> Check<()> {
    let root = ArrayView::new(array)?;
    root.shape(1, schema.fields().len(), false)?;
    if root.raw.null_count > 0
        || root
            .validity()?
            .is_some_and(|bits| bits.null_count(root.len) != 0)
    {
        return Err("Arrow record root may not contain null rows");
    }
    for (index, field) in schema.fields().iter().enumerate() {
        let column = root.child(index)?;
        if column.len < root.end {
            return Err("Arrow child does not cover the record span");
        }
        match field.data_type() {
            DataType::Dictionary(key, value) => check_dictionary(column, key, value)?,
            DataType::RunEndEncoded(ends, values) => {
                check_runs(column, ends.data_type(), values.data_type())?
            }
            ty => {
                let validity = column.primitive(ty)?;
                column.check_known_nulls(validity.map_or(0, |bits| bits.null_count(column.len)))?;
            }
        }
    }
    Ok(())
}

fn check_dictionary(array: ArrayView<'_>, key: &DataType, value: &DataType) -> Check<()> {
    array.shape(2, 0, true)?;
    array.values_buffer(key)?;
    array.check_value_alignment(key)?;
    let validity = array.validity()?;
    let values = array.borrow_child(array.raw.dictionary)?;
    let value_validity = values.primitive(value)?;
    values.check_value_alignment(value)?;
    values.check_known_nulls(value_validity.map_or(0, |bits| bits.null_count(values.len)))?;
    let nulls = match key {
        DataType::UInt8 => check_keys::<u8>(&array, validity, values.len),
        DataType::UInt16 => check_keys::<u16>(&array, validity, values.len),
        DataType::UInt32 => check_keys::<u32>(&array, validity, values.len),
        DataType::UInt64 => check_keys::<u64>(&array, validity, values.len),
        DataType::Int8 => check_keys::<i8>(&array, validity, values.len),
        DataType::Int16 => check_keys::<i16>(&array, validity, values.len),
        DataType::Int32 => check_keys::<i32>(&array, validity, values.len),
        DataType::Int64 => check_keys::<i64>(&array, validity, values.len),
        _ => return Err("Arrow dictionary key type must be an integer"),
    }?;
    array.check_known_nulls(nulls)
}

fn check_keys<T: Copy>(
    array: &ArrayView<'_>,
    validity: Option<Validity<'_>>,
    dictionary_len: usize,
) -> Check<usize>
where
    usize: TryFrom<T>,
{
    if array.len == 0 {
        return Ok(0);
    }
    let buffer = array.typed_buffer::<T>();
    let in_range = |key| usize::try_from(key).is_ok_and(|key| key < dictionary_len);
    let invalid = "Arrow dictionary key outside the dictionary";
    let check_live = |start: usize, end: usize| {
        // SAFETY: the fixed-width span and alignment were checked. Callers
        // pass either the bitmap-free span or a range of live keys only.
        let keys = unsafe { slice::from_raw_parts(buffer.add(array.offset + start), end - start) };
        // A branch-free reduction lets the compiler vectorize live spans.
        // Check at tile boundaries to keep rejection of malformed input prompt.
        for tile in keys.chunks(4096) {
            let valid = tile
                .iter()
                .copied()
                .fold(true, |ok, key| ok & in_range(key));
            if !valid {
                return Err(invalid);
            }
        }
        Ok(())
    };
    let Some(bits) = validity else {
        return check_live(0, array.len).map(|()| 0);
    };
    let nulls = bits.null_count(array.len);
    if nulls.min(array.len - nulls) <= array.len / 64 {
        for (start, end) in BitSliceIterator::new(bits.bytes, bits.offset, array.len) {
            check_live(start, end)?;
        }
    } else {
        for row in 0..array.len {
            // SAFETY: the checked key span is aligned, and the bitmap selects a live key.
            if bits.is_valid(row) && !in_range(unsafe { buffer.add(array.offset + row).read() }) {
                return Err(invalid);
            }
        }
    }
    Ok(nulls)
}

fn check_runs(array: ArrayView<'_>, end_type: &DataType, value_type: &DataType) -> Check<()> {
    array.shape(0, 2, false)?;
    if array.raw.null_count != 0 {
        return Err("Arrow run-end parent must have zero physical null count");
    }
    let ends = array.child(0)?;
    let values = array.child(1)?;
    if ends.len != values.len {
        return Err("Arrow run ends and values have different lengths");
    }
    let end_validity = ends.primitive(end_type)?;
    ends.check_value_alignment(end_type)?;
    if ends.raw.null_count > 0 || end_validity.is_some_and(|bits| bits.null_count(ends.len) != 0) {
        return Err("Arrow run ends cannot contain nulls");
    }
    let value_validity = values.primitive(value_type)?;
    values.check_value_alignment(value_type)?;
    values.check_known_nulls(value_validity.map_or(0, |bits| bits.null_count(values.len)))?;
    let last = match end_type {
        DataType::Int16 => check_ends::<i16>(&ends),
        DataType::Int32 => check_ends::<i32>(&ends),
        DataType::Int64 => check_ends::<i64>(&ends),
        _ => return Err("Arrow run ends require a supported signed integer width"),
    }?;
    if last < array.end {
        return Err("Arrow run ends do not cover the logical span");
    }
    Ok(())
}

fn check_ends<T: Copy>(ends: &ArrayView<'_>) -> Check<usize>
where
    usize: TryFrom<T>,
{
    if ends.len == 0 {
        return Ok(0);
    }
    // SAFETY: the nonempty integer span is aligned and null-free.
    let values =
        unsafe { slice::from_raw_parts(ends.typed_buffer::<T>().add(ends.offset), ends.len) };
    let mut previous = 0;
    for &value in values {
        let end = usize::try_from(value).map_err(|_| "invalid Arrow run end")?;
        if end <= previous {
            return Err("Arrow run ends must be positive and strictly increasing");
        }
        previous = end;
    }
    Ok(previous)
}

#[cfg(test)]
mod tests {
    use super::*;
    use arrow_array::cast::AsArray;
    use arrow_array::ffi::to_ffi;
    use arrow_array::types::{Int16Type, Int32Type};
    use arrow_array::{Array, DictionaryArray, Int16Array, Int32Array, RunArray, UInt8Array};
    use std::sync::Arc;

    #[test]
    fn encoded_capsule_import_borrows_keys_ends_values_and_validity() {
        let values = UInt8Array::from(vec![None, Some(5), Some(8), None]).slice(1, 3);
        let keys = Int16Array::from(vec![Some(0), None, Some(1), Some(0), Some(2)]);
        let dictionary =
            DictionaryArray::<Int16Type>::try_new(keys, Arc::new(values.clone())).unwrap();
        let runs =
            RunArray::<Int32Type>::try_new(&Int32Array::from(vec![1, 3, 5]), &values).unwrap();
        let original = RecordBatch::try_from_iter([
            ("dictionary", Arc::new(dictionary) as _),
            ("runs", Arc::new(runs) as _),
        ])
        .unwrap()
        .slice(1, 4);
        let (ffi_array, _ffi_schema) =
            to_ffi(&StructArray::from(original.clone()).to_data()).unwrap();
        // Arrow's exporter can rebase a sliced bitmap. Compare the importer
        // with the C Data buffers actually handed off by the producer.
        let keys_validity = validity_address(ffi_array.child(0));
        let dictionary_validity = validity_address(ffi_array.child(0).dictionary().unwrap());
        let runs_validity = validity_address(ffi_array.child(1).child(1));
        let result = import_batch(ffi_array, original.schema_ref()).unwrap();

        let old = original.column(0).as_dictionary::<Int16Type>();
        let new = result.column(0).as_dictionary::<Int16Type>();
        assert_eq!(old.keys().values().as_ptr(), new.keys().values().as_ptr());
        assert_same_validity(keys_validity, new.keys());
        assert_same_values(
            old.values().as_ref(),
            new.values().as_ref(),
            dictionary_validity,
        );

        let old = original.column(1).as_run::<Int32Type>();
        let new = result.column(1).as_run::<Int32Type>();
        assert_eq!(old.run_ends().offset(), new.run_ends().offset());
        assert_eq!(
            old.run_ends().values().as_ptr(),
            new.run_ends().values().as_ptr()
        );
        assert_same_values(old.values().as_ref(), new.values().as_ref(), runs_validity);
    }

    fn assert_same_values(old: &dyn Array, new: &dyn Array, validity: (*const u8, usize)) {
        assert_eq!(
            old.as_primitive::<arrow_array::types::UInt8Type>()
                .values()
                .as_ptr(),
            new.as_primitive::<arrow_array::types::UInt8Type>()
                .values()
                .as_ptr()
        );
        assert_same_validity(validity, new);
    }

    fn validity_address(array: &FFI_ArrowArray) -> (*const u8, usize) {
        (array.buffer(0), array.offset())
    }

    fn assert_same_validity((address, offset): (*const u8, usize), new: &dyn Array) {
        let new = new.nulls().unwrap();
        assert_eq!(address, new.buffer().as_ptr());
        assert_eq!(offset, new.offset());
    }
}
