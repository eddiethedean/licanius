//! Preflight for the supported C Data layouts.
use arrow_array::ffi::{FFI_ArrowArray, from_ffi_and_data_type};
use arrow_array::{RecordBatch, StructArray};
use arrow_buffer::{
    ArrowNativeType, Buffer, bit_chunk_iterator::UnalignedBitChunk, bit_iterator::BitSliceIterator,
};
use arrow_data::ArrayData;
use arrow_schema::{DataType, Field, Schema};
use licanius_core::SchemaBudget;
use licanius_core::byte_views::{ImportedBatch, ViewBuffers, present_bytes_with};
use licanius_core::exact::{ExactLayout, FORMAT_METADATA};
use pyo3::{PyResult, Python};
use std::collections::HashMap;
use std::mem::{MaybeUninit, align_of, size_of};
use std::sync::Arc;
use std::{ptr, ptr::NonNull, slice};

use super::ensure_nonnull_record_root;
use crate::NativeUnsupportedInputError;

pub(crate) struct ImportSchema {
    logical: Arc<Schema>,
    storage: Arc<Schema>,
}

impl ImportSchema {
    pub(super) fn new(logical: Arc<Schema>) -> Self {
        // Arrow's string arrays assume UTF-8, including bytes hidden behind
        // nulls. Import text as borrowed binary at every nesting level and
        // inspect UTF-8 only for reachable, present values.
        let mut fields_by_identity = HashMap::new();
        let storage_fields = logical
            .fields()
            .iter()
            .map(|field| storage_field(field, &mut fields_by_identity))
            .collect::<Vec<_>>();
        let storage = if storage_fields
            .iter()
            .zip(logical.fields())
            .all(|(left, right)| Arc::ptr_eq(left, right))
        {
            Arc::clone(&logical)
        } else {
            Arc::new(Schema::new(storage_fields))
        };
        Self { logical, storage }
    }
}

fn storage_field(
    field: &arrow_schema::FieldRef,
    memo: &mut HashMap<usize, arrow_schema::FieldRef>,
) -> arrow_schema::FieldRef {
    let identity = Arc::as_ptr(field).addr();
    if let Some(field) = memo.get(&identity) {
        return Arc::clone(field);
    }
    let replacement = match field.data_type() {
        DataType::Dictionary(k, v) => {
            let child = Arc::new(Field::new("", v.as_ref().clone(), true));
            let storage = storage_field(&child, &mut HashMap::new());
            Some(DataType::Dictionary(
                k.clone(),
                Box::new(storage.data_type().clone()),
            ))
        }
        DataType::RunEndEncoded(e, v) => {
            Some(DataType::RunEndEncoded(e.clone(), storage_field(v, memo)))
        }
        DataType::Utf8View | DataType::BinaryView => Some(DataType::FixedSizeBinary(16)),
        DataType::Utf8 => Some(DataType::Binary),
        DataType::LargeUtf8 => Some(DataType::LargeBinary),
        DataType::Struct(fields) => {
            let storage: Vec<_> = fields
                .iter()
                .map(|child| storage_field(child, memo))
                .collect();
            (!storage.iter().zip(fields).all(|(a, b)| Arc::ptr_eq(a, b)))
                .then(|| DataType::Struct(storage.into()))
        }
        DataType::LargeList(c) => Some(DataType::LargeList(storage_field(c, memo))),
        DataType::ListView(c) => Some(DataType::ListView(storage_field(c, memo))),
        DataType::LargeListView(c) => Some(DataType::LargeListView(storage_field(c, memo))),
        DataType::FixedSizeList(c, w) => Some(DataType::FixedSizeList(storage_field(c, memo), *w)),
        DataType::Map(c, s) => Some(DataType::Map(storage_field(c, memo), *s)),
        DataType::Union(fields, mode) => Some(DataType::Union(
            fields
                .iter()
                .map(|(id, c)| (id, storage_field(c, memo)))
                .collect(),
            *mode,
        )),
        DataType::List(child) => {
            let storage = storage_field(child, memo);
            (!Arc::ptr_eq(&storage, child)).then_some(DataType::List(storage))
        }
        _ => None,
    };
    let storage = replacement.map_or_else(
        || Arc::clone(field),
        |data_type| Arc::new(field.as_ref().clone().with_data_type(data_type)),
    );
    memo.insert(identity, Arc::clone(&storage));
    storage
}

#[cfg(test)]
fn import_batch(array: FFI_ArrowArray, schema: &ImportSchema) -> PyResult<ImportedBatch> {
    import_with(
        array,
        schema,
        SchemaBudget {
            other_bytes: 0,
            limit: usize::MAX,
        },
        collect_record_views,
    )
}

pub(super) fn import_budgeted(
    py: Python<'_>,
    array: FFI_ArrowArray,
    schema: &ImportSchema,
    budget: SchemaBudget,
) -> PyResult<ImportedBatch> {
    // Nested view values are checked during collection. The C owner is only
    // borrowed while detached, so its release callback still runs attached.
    import_with(array, schema, budget, |owner, logical, views| {
        py.detach(|| collect_record_views(owner, logical, views))
    })
}

fn import_with(
    array: FFI_ArrowArray,
    schema: &ImportSchema,
    budget: SchemaBudget,
    collect: impl FnOnce(&Arc<FFI_ArrowArray>, &Schema, &mut ViewBuffers) -> Check<()>,
) -> PyResult<ImportedBatch> {
    let mut views = ViewBuffers::default();
    let (manual, metadata) = check_record(&array, schema)?;
    // Schema comparison has released its sample before the batch import.
    // Charge the input-dependent handles against that space and any headroom.
    let required = budget
        .other_bytes
        .checked_add(metadata)
        .ok_or_else(|| NativeUnsupportedInputError::new_err("view metadata size overflow"))?;
    if required > budget.limit {
        return Err(Python::attach(|py| {
            crate::errors::memory_budget_error(py, required, budget.limit)
        }));
    }
    let data_type = DataType::Struct(schema.storage.fields().clone());
    let data = if manual {
        let owner = Arc::new(array);
        collect(&owner, &schema.logical, &mut views)
            .map_err(NativeUnsupportedInputError::new_err)?;
        let root = ArrayView::new(&owner).map_err(NativeUnsupportedInputError::new_err)?;
        import_checked_buffers(&root, &data_type, &owner)
            .map_err(NativeUnsupportedInputError::new_err)?
    } else {
        // SAFETY: preflight checked the layouts, spans and encoded invariants.
        // The importer retains the C owner and realigns flat buffers as needed.
        unsafe { from_ffi_and_data_type(array, data_type) }.map_err(|_| {
            NativeUnsupportedInputError::new_err("could not import Arrow record buffers")
        })?
    };
    let root = StructArray::from(data);
    ensure_nonnull_record_root(&root)?;
    // The root validity and column structure are checked. This conversion
    // preserves the actual column validity and leaves nullability to Licanius.
    let batch = RecordBatch::from(root);
    views
        .bind(&batch)
        .map_err(|_| NativeUnsupportedInputError::new_err("invalid view layout"))?;
    Ok(ImportedBatch { batch, views })
}

// Prefix of the pinned repr(C) FFI_ArrowArray. Its public accessors assume
// nonnegative lengths and counts and present child and buffer pointer tables.
#[repr(C)]
#[derive(Clone, Copy)]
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

#[derive(Clone, Copy)]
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
        {
            return Err("Arrow array does not match the declared buffer or child structure");
        }
        Ok(())
    }

    // The C Data layout has no buffers for Null. Polars exports one null
    // validity pointer, which carries no storage and is accepted as well.
    fn null_shape(&self) -> Check<()> {
        if self.raw.n_buffers == 1 && self.buffer(0)?.is_null() {
            return self.shape(1, 0, false);
        }
        self.shape(0, 0, false)
    }

    fn child(&self, index: usize) -> Check<Self> {
        self.check_slot(self.raw.children, self.raw.n_children, index)?;
        if !self.raw.children.is_aligned() {
            return Err("misaligned Arrow child pointer table");
        }
        // SAFETY: the checked index selects a slot in the live producer's aligned table.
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

    fn check_slot<T>(&self, table: *const T, count: i64, index: usize) -> Check<()> {
        let count = usize::try_from(count).map_err(|_| "invalid Arrow pointer table size")?;
        if table.is_null()
            || index >= count
            || count > isize::MAX as usize / size_of::<T>()
            || table.addr().checked_add(count * size_of::<T>()).is_none()
        {
            return Err("invalid Arrow pointer table or index");
        }
        Ok(())
    }

    fn buffer(&self, index: usize) -> Check<*const u8> {
        self.check_slot(self.raw.buffers, self.raw.n_buffers, index)?;
        // SAFETY: the checked index selects a slot in the live producer's table.
        // Arrow's importer also permits unaligned buffer pointer tables.
        Ok(unsafe { self.raw.buffers.add(index).read_unaligned() })
    }

    fn validity(&self) -> Check<Option<Validity<'a>>> {
        let bitmap = self.buffer(0)?;
        if bitmap.is_null() {
            if self.raw.null_count > 0 {
                return Err("missing Arrow validity buffer");
            }
            return Ok(None);
        }
        let len = self.end.div_ceil(8);
        if (bitmap as usize).checked_add(len).is_none() {
            return Err("Arrow validity address span overflow");
        }
        // SAFETY: C Data guarantees a readable bitmap through the checked
        // logical span. A producer's allocation extent is outside the ABI.
        let bytes = unsafe { slice::from_raw_parts(bitmap, len) };
        Ok(Some(Validity {
            bytes,
            offset: self.offset,
        }))
    }

    fn values_buffer(&self, data_type: &DataType) -> Check<()> {
        if *data_type == DataType::Boolean {
            self.checked_value_pointer(self.end.div_ceil(8), 1)?;
        } else {
            let width = data_type
                .primitive_width()
                .ok_or("unsupported Arrow value buffer type")?;
            self.checked_value_pointer(self.fixed_width_bytes(width)?, 1)?;
        }
        Ok(())
    }

    fn primitive(&self, ty: &DataType) -> Check<Option<Validity<'a>>> {
        self.shape(2, 0, false)?;
        self.values_buffer(ty)?;
        self.validity()
    }

    fn check_value_alignment(&self, ty: &DataType) -> Check<()> {
        if let Some(width) = ty.primitive_width() {
            self.checked_value_pointer(
                self.fixed_width_bytes(width)?,
                width.min(align_of::<u64>()),
            )?;
        }
        Ok(())
    }

    fn fixed_width_bytes(&self, width: usize) -> Check<usize> {
        // The pinned Arrow importer computes the span in bits before dividing by eight.
        self.end
            .checked_mul(width)
            .filter(|bytes| bytes.checked_mul(8).is_some())
            .ok_or("Arrow value buffer span overflow")
    }

    fn checked_value_pointer(&self, bytes: usize, alignment: usize) -> Check<*const u8> {
        let buffer = self.buffer(1)?;
        if bytes != 0 && buffer.is_null() {
            return Err("missing Arrow value buffer");
        }
        if bytes > isize::MAX as usize || buffer.addr().checked_add(bytes).is_none() {
            return Err("Arrow value buffer address span overflow");
        }
        if bytes != 0 && !(buffer as usize).is_multiple_of(alignment) {
            return Err("misaligned Arrow value buffer");
        }
        Ok(buffer)
    }

    fn check_known_nulls(&self, nulls: usize) -> Check<()> {
        if self.raw.null_count >= 0 && self.raw.null_count as usize != nulls {
            return Err("Arrow validity disagrees with the declared null count");
        }
        Ok(())
    }

    fn fixed_values<T: ArrowNativeType>(&self) -> Check<&'a [MaybeUninit<T>]> {
        let buffer =
            self.checked_value_pointer(self.fixed_width_bytes(size_of::<T>())?, align_of::<T>())?;
        if self.len == 0 {
            return Ok(&[]);
        }
        // SAFETY: the live C Data owner supplies this readable span. The arithmetic,
        // pointer and alignment were checked. Null positions may be uninitialized.
        Ok(unsafe {
            slice::from_raw_parts(buffer.cast::<MaybeUninit<T>>().add(self.offset), self.len)
        })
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

pub(super) fn check_record(
    array: &FFI_ArrowArray,
    schema: &ImportSchema,
) -> PyResult<(bool, usize)> {
    check_record_layout(array, &schema.logical).map_err(NativeUnsupportedInputError::new_err)
}

fn check_record_layout(array: &FFI_ArrowArray, schema: &Schema) -> Check<(bool, usize)> {
    let mut metadata = 0;
    let root = ArrayView::new(array)?;
    root.shape(1, schema.fields().len(), false)?;
    check_record_nulls(&root)?;
    let mut manual = false;
    for (index, field) in schema.fields().iter().enumerate() {
        let column = root.child(index)?;
        if column.len < root.end {
            return Err("Arrow child does not cover the record span");
        }
        manual |= check_array(&column, field, &mut metadata, false)?;
    }
    Ok((manual, metadata))
}

fn check_record_nulls(root: &ArrayView<'_>) -> Check<()> {
    if root.raw.null_count > 0
        || root
            .validity()?
            .is_some_and(|bits| bits.null_count(root.len) != 0)
    {
        return Err("Arrow record root may not contain null rows");
    }
    Ok(())
}

fn check_encoded_value(child: &ArrayView<'_>, field: &Field, metadata: &mut usize) -> Check<bool> {
    let ty = field.data_type();
    if ty.is_primitive() || matches!(ty, DataType::Boolean) {
        child.check_value_alignment(ty)?;
    }
    check_array(child, field, metadata, true)
}

fn check_array(
    array: &ArrayView<'_>,
    field: &Field,
    metadata: &mut usize,
    encoded: bool,
) -> Check<bool> {
    if let DataType::Dictionary(key, value) = field.data_type() {
        let child = check_dictionary_keys(array, key)?;
        return check_encoded_value(
            &child,
            &field.clone().with_data_type(value.as_ref().clone()),
            metadata,
        );
    }
    if let Some(format) = field.metadata().get(FORMAT_METADATA) {
        let layout = ExactLayout::parse(format)?.ok_or("missing compiled exact layout")?;
        array.shape(2, 0, false)?;
        array.checked_value_pointer(
            array.fixed_width_bytes(layout.kind.stride())?,
            layout.kind.alignment(),
        )?;
        let validity = array.validity()?;
        array.check_known_nulls(validity.map_or(0, |bits| bits.null_count(array.len)))?;
        return Ok(false);
    }
    let kind = field.data_type();
    match kind {
        DataType::Struct(fields) => {
            array.shape(1, fields.len(), false)?;
            let validity = array.validity()?;
            array.check_known_nulls(validity.map_or(0, |bits| bits.null_count(array.len)))?;
            let mut manual = false;
            for (index, field) in fields.iter().enumerate() {
                let child = array.child(index)?;
                if child.len < array.end {
                    return Err("Arrow struct child does not cover its parent span");
                }
                manual |= check_array(&child, field, metadata, encoded)?;
            }
            Ok(manual)
        }
        DataType::LargeList(field)
        | DataType::Map(field, _)
        | DataType::ListView(field)
        | DataType::LargeListView(field)
        | DataType::FixedSizeList(field, _) => {
            let values = match kind {
                DataType::LargeList(_) => check_list::<i64>(array)?.0,
                DataType::Map(..) => check_list::<i32>(array)?.0,
                DataType::ListView(_) => check_list_view::<i32>(array)?,
                DataType::LargeListView(_) => check_list_view::<i64>(array)?,
                DataType::FixedSizeList(_, w) => {
                    array.shape(1, 1, false)?;
                    let validity = array.validity()?;
                    array
                        .check_known_nulls(validity.map_or(0, |bits| bits.null_count(array.len)))?;
                    let values = array.child(0)?;
                    if array
                        .end
                        .checked_mul(*w as usize)
                        .is_none_or(|n| n > values.len)
                    {
                        return Err("fixed list child too short");
                    }
                    values
                }
                _ => unreachable!(),
            };
            check_array(&values, field, metadata, encoded)?;
            Ok(true)
        }
        DataType::Union(fields, mode) => {
            let dense = *mode == arrow_schema::UnionMode::Dense;
            array.shape(if dense { 2 } else { 1 }, fields.len(), false)?;
            array.check_known_nulls(0)?;
            let mut limits = [0; 256];
            for (i, (id, child)) in fields.iter().enumerate() {
                let values = array.child(i)?;
                if !dense && values.len < array.end {
                    return Err("sparse union child too short");
                }
                limits[id as usize] = values.len;
                check_array(&values, child, metadata, encoded)?;
            }
            check_union_slots(array, dense, limits)?;
            Ok(true)
        }
        DataType::List(field) => {
            let (values, missing_offsets) = check_list::<i32>(array)?;
            Ok(check_array(&values, field, metadata, encoded)? || missing_offsets)
        }
        DataType::RunEndEncoded(ends, values) => {
            let child = check_run_children(*array, ends.data_type())?;
            check_encoded_value(&child, values, metadata)
        }
        DataType::Null => {
            array.null_shape()?;
            array.check_known_nulls(array.len)?;
            Ok(true)
        }
        DataType::FixedSizeBinary(_) => {
            array.shape(2, 0, false)?;
            array.checked_value_pointer(primitive_bytes(array, field.data_type())?, 1)?;
            array.check_known_nulls(
                array
                    .validity()?
                    .map_or(0, |bits| bits.null_count(array.len)),
            )?;
            Ok(true)
        }
        DataType::BinaryView | DataType::Utf8View => {
            let sizes = check_view_layout(array)?;
            if encoded {
                check_view_slots(array, sizes, field.data_type() == &DataType::Utf8View)?;
            }
            // Includes each Buffer, its allocation owner and the field entry.
            *metadata = ViewBuffers::charge(sizes.len())
                .and_then(|n| n.checked_add(*metadata))
                .ok_or("view metadata overflow")?;
            Ok(true)
        }
        DataType::Utf8 | DataType::Binary => {
            check_variable::<i32>(array, encoded && field.data_type() == &DataType::Utf8)
        }
        DataType::LargeUtf8 | DataType::LargeBinary => {
            check_variable::<i64>(array, encoded && field.data_type() == &DataType::LargeUtf8)
        }
        ty => {
            let validity = array.primitive(ty)?;
            array.check_known_nulls(validity.map_or(0, |bits| bits.null_count(array.len)))?;
            Ok(false)
        }
    }
}

fn checked_offsets<'a, T: ArrowNativeType>(column: &ArrayView<'a>) -> Check<Option<&'a [T]>> {
    if column.end == 0 && column.buffer(1)?.is_null() {
        return Ok(None);
    }
    checked_index_buffer(column, 1, 1).map(Some)
}

fn checked_index_buffer<'a, T: ArrowNativeType>(
    column: &ArrayView<'a>,
    index: usize,
    trailing: usize,
) -> Check<&'a [T]> {
    let offset_ptr = column.buffer(index)?.cast::<T>();
    let offset_bytes = column
        .end
        .checked_add(trailing)
        .and_then(|len| len.checked_mul(size_of::<T>()))
        .filter(|&bytes| bytes <= isize::MAX as usize)
        .ok_or("Arrow offsets buffer span overflow")?;
    if offset_ptr.is_null()
        || !offset_ptr.is_aligned()
        || offset_ptr.addr().checked_add(offset_bytes).is_none()
    {
        return Err("missing, misaligned or overflowing Arrow offsets buffer");
    }
    // SAFETY: the live producer supplies initialized offsets over the checked
    // logical window and any terminal entry, with the required alignment.
    Ok(unsafe { slice::from_raw_parts(offset_ptr.add(column.offset), column.len + trailing) })
}

fn check_list<'a, T>(array: &ArrayView<'a>) -> Check<(ArrayView<'a>, bool)>
where
    T: ArrowNativeType,
    usize: TryFrom<T>,
{
    array.shape(2, 1, false)?;
    let validity = array.validity()?;
    array.check_known_nulls(validity.map_or(0, |bits| bits.null_count(array.len)))?;
    let values = array.child(0)?;
    let offsets = checked_offsets::<T>(array)?;
    let mut previous = 0;
    if let Some(offsets) = offsets {
        for &raw in offsets {
            let next = usize::try_from(raw).map_err(|_| "negative Arrow list offset")?;
            if next < previous {
                return Err("Arrow list offsets are decreasing");
            }
            previous = next;
        }
    }
    if previous > values.len {
        return Err("Arrow list offset exceeds the child array length");
    }
    Ok((values, offsets.is_none()))
}

fn check_list_view<'a, T>(array: &ArrayView<'a>) -> Check<ArrayView<'a>>
where
    T: ArrowNativeType,
    usize: TryFrom<T>,
{
    array.shape(3, 1, false)?;
    let validity = array.validity()?;
    array.check_known_nulls(validity.map_or(0, |bits| bits.null_count(array.len)))?;
    let values = array.child(0)?;
    if array.len != 0 {
        let offsets = checked_index_buffer::<T>(array, 1, 0)?;
        let sizes = checked_index_buffer::<T>(array, 2, 0)?;
        for (&offset, &size) in offsets.iter().zip(sizes) {
            let offset = usize::try_from(offset).map_err(|_| "negative Arrow list view offset")?;
            let size = usize::try_from(size).map_err(|_| "negative Arrow list view size")?;
            if offset > values.len || size > values.len - offset {
                return Err("Arrow list view range exceeds the child array length");
            }
        }
    }
    Ok(values)
}

fn check_variable<T>(column: &ArrayView<'_>, text: bool) -> Check<bool>
where
    T: ArrowNativeType,
    usize: TryFrom<T>,
{
    column.shape(3, 0, false)?;
    let validity = column.validity()?;
    column.check_known_nulls(validity.map_or(0, |bits| bits.null_count(column.len)))?;
    let Some(offsets) = checked_offsets::<T>(column)? else {
        // Arrow C++ permits an empty, zero-offset array to omit its offsets.
        return Ok(true);
    };
    let offset = |raw| usize::try_from(raw).map_err(|_| "invalid Arrow byte offset");
    // The importer derives the buffer extent from the supplied child's final
    // offset, even when the record root selects only a part of that child.
    let terminal = offset(offsets[column.len])?;
    let data = column.buffer(2)?;
    if column.end == 0 {
        // No payload is referenced, even when the only offset is nonzero.
        return Ok(terminal != 0);
    }
    if terminal > isize::MAX as usize
        || (terminal != 0 && data.is_null())
        || (data as usize).checked_add(terminal).is_none()
    {
        return Err("invalid Arrow data buffer span");
    }

    // The importer constructs the full binary child before slicing the record
    // view. All of that child's offsets must satisfy its invariants.
    let mut previous = 0;
    for &raw in offsets {
        let next = offset(raw)?;
        if next < previous || next > terminal {
            return Err("Arrow offsets are decreasing or exceed the data span");
        }
        previous = next;
    }
    if text {
        for (row, pair) in offsets.windows(2).enumerate() {
            if validity.is_some_and(|bits| !bits.is_valid(row)) {
                continue;
            }
            let start = offset(pair[0])?;
            let end = offset(pair[1])?;
            if end > start {
                // SAFETY: the offsets above bound this present slot within
                // the checked non-null data span owned by the C producer.
                let bytes =
                    unsafe { slice::from_raw_parts(data.cast::<u8>().add(start), end - start) };
                std::str::from_utf8(bytes).map_err(|_| "invalid encoded Arrow UTF-8")?;
            }
        }
    }
    Ok(false)
}

fn view_sizes<'a>(array: &ArrayView<'a>) -> Check<&'a [i64]> {
    let count = usize::try_from(array.raw.n_buffers)
        .ok()
        .and_then(|n| n.checked_sub(3))
        .ok_or("invalid Arrow view buffer count")?;
    let sizes = array.buffer(count + 2)?.cast::<i64>();
    if count == 0 {
        return Ok(&[]);
    }
    if sizes.is_null()
        || !sizes.is_aligned()
        || count > isize::MAX as usize / 8
        || sizes.addr().checked_add(count * 8).is_none()
    {
        return Err("invalid Arrow view sizes buffer");
    }
    // SAFETY: the C Data producer guarantees the trailing vector contains
    // one initialized i64 per data buffer. Its pointer and span were checked.
    Ok(unsafe { slice::from_raw_parts(sizes, count) })
}

fn check_view_layout<'a>(array: &ArrayView<'a>) -> Check<&'a [i64]> {
    array.shape(array.raw.n_buffers, 0, false)?;
    array.checked_value_pointer(array.fixed_width_bytes(16)?, 1)?;
    array.check_known_nulls(
        array
            .validity()?
            .map_or(0, |bits| bits.null_count(array.len)),
    )?;
    let sizes = view_sizes(array)?;
    for (index, &size) in sizes.iter().enumerate() {
        let len = usize::try_from(size).map_err(|_| "negative Arrow view buffer size")?;
        let ptr = array.buffer(index + 2)?;
        if len > isize::MAX as usize
            || (len != 0 && ptr.is_null())
            || ptr.addr().checked_add(len).is_none()
        {
            return Err("invalid Arrow view data buffer");
        }
    }
    Ok(sizes)
}

// Check discarded views in place. Resolving one range at a time keeps the
// projection scan independent of the producer's number of backing buffers.
fn check_view_slots(array: &ArrayView<'_>, sizes: &[i64], text: bool) -> Check<()> {
    let slots = array.buffer(1)?;
    let validity = array.validity()?;
    for row in 0..array.len {
        if validity.is_some_and(|bits| !bits.is_valid(row)) {
            continue;
        }
        // SAFETY: check_view_layout checked the full 16-byte stride and span.
        // Only a present descriptor is required to be initialized.
        let slot = unsafe { slice::from_raw_parts(slots.add((array.offset + row) * 16), 16) };
        let bytes = present_bytes_with(slot, |index, range| {
            if range.end > *sizes.get(index)? as usize {
                return None;
            }
            let data = array.buffer(index + 2).ok()?;
            // SAFETY: check_view_layout verified the data pointer and its
            // declared size. The nonempty range is within that live C buffer.
            Some(unsafe { slice::from_raw_parts(data.add(range.start), range.len()) })
        })
        .map_err(|_| "invalid Arrow byte view")?;
        if text {
            std::str::from_utf8(bytes).map_err(|_| "invalid UTF-8 in Arrow view")?;
        }
    }
    Ok(())
}

// The physical tree has already been checked, including union tags, offsets
// and child coverage. Only the active arm determines whether a key is null.
fn check_discarded_key(
    array: ArrayView<'_>,
    field: super::metadata::SchemaView<'_>,
    row: usize,
) -> Check<()> {
    const INVALID: &str = "invalid ignored Arrow map key";
    if row >= array.len {
        return Err(INVALID);
    }
    if let Some(dictionary) = field.dictionary().map_err(|_| INVALID)? {
        if array.validity()?.is_some_and(|bits| !bits.is_valid(row)) {
            return Err(INVALID);
        }
        macro_rules! index {
            ($t:ty) => {{
                let key = array.fixed_values::<$t>()?[row];
                // SAFETY: check_dictionary_keys verified the span and range,
                // and the validity check above excludes unspecified null keys.
                usize::try_from(unsafe { key.assume_init() }).map_err(|_| INVALID)?
            }};
        }
        let slot = match field.format() {
            "c" => index!(i8),
            "C" => index!(u8),
            "s" => index!(i16),
            "S" => index!(u16),
            "i" => index!(i32),
            "I" => index!(u32),
            "l" => index!(i64),
            "L" => index!(u64),
            _ => return Err(INVALID),
        };
        return check_discarded_key(
            array.borrow_child(array.raw.dictionary)?,
            super::metadata::SchemaView::new(dictionary).map_err(|_| INVALID)?,
            slot,
        );
    }
    match field.format() {
        "n" => Err(INVALID),
        format if format.starts_with("+us:") || format.starts_with("+ud:") => {
            let id = checked_index_buffer::<i8>(&array, 0, 0)?[row];
            let index = format[4..]
                .split(',')
                .position(|item| item.parse::<i8>() == Ok(id))
                .ok_or(INVALID)?;
            let slot = if format.starts_with("+ud:") {
                checked_index_buffer::<i32>(&array, 1, 0)?[row] as usize
            } else {
                array.offset + row
            };
            check_discarded_key(
                array.child(index)?,
                field.nested_child(index).map_err(|_| INVALID)?,
                slot,
            )
        }
        "+r" => {
            let ends = array.child(0)?;
            let logical = array.offset + row;
            // check_run_children has established sorted, non-null ends.
            macro_rules! covering_run {
                ($t:ty) => {
                    checked_index_buffer::<$t>(&ends, 1, 0)?
                        .partition_point(|&end| end as usize <= logical)
                };
            }
            let slot = match field.nested_child(0).map_err(|_| INVALID)?.format() {
                "s" => covering_run!(i16),
                "i" => covering_run!(i32),
                "l" => covering_run!(i64),
                _ => return Err(INVALID),
            };
            check_discarded_key(
                array.child(1)?,
                field.nested_child(1).map_err(|_| INVALID)?,
                slot,
            )
        }
        _ if array.validity()?.is_some_and(|bits| !bits.is_valid(row)) => Err(INVALID),
        _ => Ok(()),
    }
}

// The original schema has already passed the depth and cycle checks in
// SourceSchema::new. Follow its physical tree before dropping any columns.
fn check_discarded(array: &ArrayView<'_>, field: super::metadata::SchemaView<'_>) -> Check<()> {
    const INVALID: &str = "invalid ignored Arrow field";
    match field.format() {
        "u" | "z" => return check_variable::<i32>(array, field.format() == "u").map(drop),
        "U" | "Z" => return check_variable::<i64>(array, field.format() == "U").map(drop),
        "vu" | "vz" => {
            return check_view_slots(array, check_view_layout(array)?, field.format() == "vu");
        }
        "+s" => {
            array.shape(1, field.child_count(), false)?;
            let validity = array.validity()?;
            array.check_known_nulls(validity.map_or(0, |bits| bits.null_count(array.len)))?;
        }
        "+l" | "+m" | "+L" => {
            let (values, _) = if field.format() == "+L" {
                check_list::<i64>(array)?
            } else {
                check_list::<i32>(array)?
            };
            let child = field.nested_child(0).map_err(|_| INVALID)?;
            check_discarded(&values, child)?;
            if field.format() == "+m" {
                if values
                    .validity()?
                    .is_some_and(|bits| bits.null_count(values.len) != 0)
                {
                    return Err("null ignored Arrow map entry");
                }
                let keys = values.child(0)?;
                let key = child.nested_child(0).map_err(|_| INVALID)?;
                for row in values.offset..values.end {
                    check_discarded_key(keys, key, row)?;
                }
            }
            return Ok(());
        }
        "+vl" | "+vL" => {
            let values = if field.format() == "+vL" {
                check_list_view::<i64>(array)?
            } else {
                check_list_view::<i32>(array)?
            };
            return check_discarded(&values, field.nested_child(0).map_err(|_| INVALID)?);
        }
        format if let Some(width) = format.strip_prefix("+w:") => {
            let width = width
                .parse::<i32>()
                .ok()
                .and_then(|width| usize::try_from(width).ok())
                .ok_or("invalid Arrow fixed-size list width")?;
            array.shape(1, 1, false)?;
            let validity = array.validity()?;
            array.check_known_nulls(validity.map_or(0, |bits| bits.null_count(array.len)))?;
            let values = array.child(0)?;
            // A sliced parent can still reference the original, unsliced child.
            let required = array
                .end
                .checked_mul(width)
                .ok_or("Arrow fixed-size list child span overflow")?;
            if values.len < required {
                return Err("Arrow fixed-size list child does not cover its parent span");
            }
            return check_discarded(&values, field.nested_child(0).map_err(|_| INVALID)?);
        }
        "+r" => {
            let ends = field.nested_child(0).map_err(|_| INVALID)?;
            let end_type = match ends.format() {
                "s" => DataType::Int16,
                "i" => DataType::Int32,
                "l" => DataType::Int64,
                _ => return Err("Arrow run ends require a supported signed integer width"),
            };
            if ends.dictionary().map_err(|_| INVALID)?.is_some() {
                return Err("Arrow run ends cannot be dictionary-encoded");
            }
            let values = check_run_children(*array, &end_type)?;
            return check_discarded(&values, field.nested_child(1).map_err(|_| INVALID)?);
        }
        format if format.starts_with("+us:") || format.starts_with("+ud:") => {
            check_union(array, &field)?;
        }
        "n" => {
            array.null_shape()?;
            return array.check_known_nulls(array.len);
        }
        format if format == "e" || format.starts_with("w:") => {
            let width = match format.strip_prefix("w:") {
                Some(width) => width
                    .parse::<i32>()
                    .ok()
                    .and_then(|n| usize::try_from(n).ok())
                    .ok_or("invalid Arrow fixed binary width")?,
                None => 2,
            };
            array.shape(2, 0, false)?;
            array.checked_value_pointer(array.fixed_width_bytes(width)?, 1)?;
            let validity = array.validity()?;
            return array.check_known_nulls(validity.map_or(0, |bits| bits.null_count(array.len)));
        }
        _ => {}
    }
    if let Some(dictionary) = field.dictionary().map_err(|_| INVALID)? {
        let key = match field.format() {
            "c" => DataType::Int8,
            "C" => DataType::UInt8,
            "s" => DataType::Int16,
            "S" => DataType::UInt16,
            "i" => DataType::Int32,
            "I" => DataType::UInt32,
            "l" => DataType::Int64,
            "L" => DataType::UInt64,
            _ => return Err("Arrow dictionary key type must be an integer"),
        };
        return check_discarded(
            &check_dictionary_keys(array, &key)?,
            super::metadata::SchemaView::new(dictionary).map_err(|_| INVALID)?,
        );
    }
    for index in 0..field.child_count() {
        let child = array.child(index)?;
        if field.format() == "+s" && child.len < array.end {
            return Err("Arrow struct child does not cover its parent span");
        }
        check_discarded(&child, field.nested_child(index).map_err(|_| INVALID)?)?;
    }
    Ok(())
}

// Type ids select a child by its position in the format string. A sparse child
// shares the parent's slots, and each dense offset selects one child slot.
fn check_union(array: &ArrayView<'_>, field: &super::metadata::SchemaView<'_>) -> Check<()> {
    let dense = field.format().starts_with("+ud:");
    array.shape(if dense { 2 } else { 1 }, field.child_count(), false)?;
    array.check_known_nulls(0)?;
    // An undeclared id has no selectable slots.
    let mut limits = [0usize; 256];
    let ids = field.format()[4..].split(',').take(field.child_count());
    for (index, id) in ids.enumerate() {
        let id = id
            .parse::<i8>()
            .map_err(|_| "invalid Arrow union type id")?;
        let child = array.child(index)?;
        if !dense && child.len < array.end {
            return Err("Arrow sparse union child does not cover its parent span");
        }
        limits[usize::from(id as u8)] = if dense { child.len } else { array.end };
    }
    check_union_slots(array, dense, limits)
}

fn check_union_slots(array: &ArrayView<'_>, dense: bool, limits: [usize; 256]) -> Check<()> {
    if array.len == 0 {
        return Ok(());
    }
    let ids = checked_index_buffer::<i8>(array, 0, 0)?;
    if !dense {
        if ids.iter().any(|&id| limits[usize::from(id as u8)] == 0) {
            return Err("undeclared Arrow union type id");
        }
        return Ok(());
    }
    let offsets = checked_index_buffer::<i32>(array, 1, 0)?;
    for (&id, &offset) in ids.iter().zip(offsets) {
        let limit = limits[usize::from(id as u8)];
        if !usize::try_from(offset).is_ok_and(|offset| offset < limit) {
            return Err("Arrow dense union offset or type id is outside its children");
        }
    }
    Ok(())
}

pub(super) fn check_ignored_views(
    array: &FFI_ArrowArray,
    record: &super::metadata::RecordSchema<'_>,
    selection: impl Iterator<Item = usize>,
) -> Check<()> {
    let root = ArrayView::new(array)?;
    root.shape(1, record.len(), false)?;
    let mut selected = selection.peekable();
    for index in 0..record.len() {
        if selected.next_if_eq(&index).is_some() {
            continue;
        }
        let column = root.child(index)?;
        if column.len < root.end {
            return Err("Arrow child does not cover the record span");
        }
        check_discarded(
            &column,
            record
                .nested_field(index)
                .map_err(|_| "invalid Arrow field")?,
        )?;
    }
    Ok(())
}

fn collect_record_views(
    owner: &Arc<FFI_ArrowArray>,
    schema: &Schema,
    views: &mut ViewBuffers,
) -> Check<()> {
    let root = ArrayView::new(owner)?;
    let mut leaf = 0;
    for (index, field) in schema.fields().iter().enumerate() {
        let column = root.child(index)?;
        let kind = field.data_type();
        // The scan resolves and checks every row of a top-level column. Check
        // here any values it may not reach: nested ones or a longer child.
        let check_slots = kind.is_nested() || column.len != root.len;
        collect_views(&column, kind, owner, check_slots, &mut leaf, views)?;
    }
    Ok(())
}

fn collect_views(
    array: &ArrayView<'_>,
    kind: &DataType,
    owner: &Arc<FFI_ArrowArray>,
    check_slots: bool,
    leaf: &mut usize,
    views: &mut ViewBuffers,
) -> Check<()> {
    match kind {
        DataType::Dictionary(_, v) => {
            return collect_views(
                &array.borrow_child(array.raw.dictionary)?,
                v,
                owner,
                true,
                leaf,
                views,
            );
        }
        DataType::RunEndEncoded(_, v) => {
            return collect_views(&array.child(1)?, v.data_type(), owner, true, leaf, views);
        }
        DataType::Struct(fields) => {
            for (i, field) in fields.iter().enumerate() {
                collect_views(
                    &array.child(i)?,
                    field.data_type(),
                    owner,
                    check_slots,
                    leaf,
                    views,
                )?;
            }
            return Ok(());
        }
        DataType::Union(fields, _) => {
            for (i, (_, field)) in fields.iter().enumerate() {
                collect_views(
                    &array.child(i)?,
                    field.data_type(),
                    owner,
                    check_slots,
                    leaf,
                    views,
                )?;
            }
            return Ok(());
        }
        DataType::List(field)
        | DataType::LargeList(field)
        | DataType::Map(field, _)
        | DataType::ListView(field)
        | DataType::LargeListView(field)
        | DataType::FixedSizeList(field, _) => {
            return collect_views(
                &array.child(0)?,
                field.data_type(),
                owner,
                check_slots,
                leaf,
                views,
            );
        }
        DataType::BinaryView | DataType::Utf8View => {
            let sizes = view_sizes(array)?;
            let mut buffers = Vec::new();
            buffers
                .try_reserve_exact(sizes.len())
                .map_err(|_| "could not reserve view buffers")?;
            for (i, &size) in sizes.iter().enumerate() {
                buffers.push(borrow_buffer(array, i + 2, size as usize, owner)?);
            }
            if check_slots {
                check_view_slots(array, sizes, *kind == DataType::Utf8View)?;
            }
            views
                .push(*leaf, buffers)
                .map_err(|_| "could not reserve view table")?;
        }
        _ => (),
    }
    *leaf += 1;
    Ok(())
}

// Import opaque view slots and provide missing empty offsets locally. All
// other buffers retain the original C owner and are imported at their
// original addresses, subject to the usual primitive alignment handling.
fn import_checked_buffers(
    view: &ArrayView<'_>,
    ty: &DataType,
    owner: &Arc<FFI_ArrowArray>,
) -> Check<ArrayData> {
    let mut builder = ArrayData::builder(ty.clone())
        .len(view.len)
        .offset(view.offset)
        .align_buffers(true);
    if !matches!(ty, DataType::Union(..)) && view.raw.n_buffers != 0 && !view.buffer(0)?.is_null() {
        builder =
            builder.null_bit_buffer(Some(borrow_buffer(view, 0, view.end.div_ceil(8), owner)?));
    }
    if *ty == DataType::Null {
        return Ok(ArrayData::new_null(ty, view.len));
    }
    if let Ok(count) = view.raw.null_count.try_into() {
        builder = builder.null_count(count);
    }
    match ty {
        DataType::Struct(fields) => {
            for (index, field) in fields.iter().enumerate() {
                let child = import_checked_buffers(&view.child(index)?, field.data_type(), owner)?;
                builder = builder.add_child_data(child);
            }
        }
        DataType::Union(fields, mode) => {
            builder = builder.add_buffer(borrow_buffer(view, 0, view.end, owner)?);
            if *mode == arrow_schema::UnionMode::Dense {
                builder =
                    builder.add_buffer(borrow_buffer(view, 1, view.fixed_width_bytes(4)?, owner)?);
            }
            for (i, (_, field)) in fields.iter().enumerate() {
                let child = import_checked_buffers(&view.child(i)?, field.data_type(), owner)?;
                builder = builder.add_child_data(child);
            }
        }
        DataType::FixedSizeList(field, _) => {
            builder = builder.add_child_data(import_checked_buffers(
                &view.child(0)?,
                field.data_type(),
                owner,
            )?);
        }
        DataType::ListView(field) | DataType::LargeListView(field) => {
            let bytes = view.fixed_width_bytes(if matches!(ty, DataType::ListView(_)) {
                4
            } else {
                8
            })?;
            for i in [1, 2] {
                builder = builder.add_buffer(borrow_buffer(view, i, bytes, owner)?)
            }
            builder = builder.add_child_data(import_checked_buffers(
                &view.child(0)?,
                field.data_type(),
                owner,
            )?);
        }
        DataType::List(field) | DataType::LargeList(field) | DataType::Map(field, _) => {
            let width = if matches!(ty, DataType::LargeList(_)) {
                8
            } else {
                4
            };
            let offsets = if view.buffer(1)?.is_null() {
                Buffer::from_slice_ref([0i64])
            } else {
                borrow_buffer(view, 1, (view.end + 1) * width, owner)?
            };
            let child = import_checked_buffers(&view.child(0)?, field.data_type(), owner)?;
            builder = builder.add_buffer(offsets).add_child_data(child);
        }
        DataType::Binary | DataType::LargeBinary => {
            let (offsets, bytes) = if *ty == DataType::Binary {
                import_variable_buffers::<i32>(view, owner)?
            } else {
                import_variable_buffers::<i64>(view, owner)?
            };
            builder = builder.add_buffer(offsets).add_buffer(bytes);
        }
        DataType::Dictionary(key, value) => {
            let keys = borrow_buffer(view, 1, primitive_bytes(view, key)?, owner)?;
            let values = view.borrow_child(view.raw.dictionary)?;
            builder = builder
                .add_buffer(keys)
                .add_child_data(import_checked_buffers(&values, value, owner)?);
        }
        DataType::RunEndEncoded(ends, values) => {
            builder = builder
                .add_child_data(import_checked_buffers(
                    &view.child(0)?,
                    ends.data_type(),
                    owner,
                )?)
                .add_child_data(import_checked_buffers(
                    &view.child(1)?,
                    values.data_type(),
                    owner,
                )?);
        }
        _ => {
            builder =
                builder.add_buffer(borrow_buffer(view, 1, primitive_bytes(view, ty)?, owner)?);
        }
    }
    // SAFETY: preflight checked all of these exact producer spans, counts
    // and child layouts. Any substituted offsets describe an empty array.
    unsafe { builder.skip_validation(true) }
        .build()
        .map_err(|_| "could not import Arrow record buffers")
}

fn primitive_bytes(view: &ArrayView<'_>, ty: &DataType) -> Check<usize> {
    if *ty == DataType::Boolean {
        return Ok(view.end.div_ceil(8));
    }
    if let DataType::FixedSizeBinary(width) = ty {
        return view.fixed_width_bytes(usize::try_from(*width).map_err(|_| "negative byte width")?);
    }
    view.fixed_width_bytes(
        ty.primitive_width()
            .ok_or("unsupported Arrow value buffer type")?,
    )
}

fn import_variable_buffers<T: ArrowNativeType>(
    view: &ArrayView<'_>,
    owner: &Arc<FFI_ArrowArray>,
) -> Check<(Buffer, Buffer)>
where
    usize: TryFrom<T>,
{
    let terminal = checked_offsets::<T>(view)?
        .map(|offsets| usize::try_from(offsets[view.len]))
        .transpose()
        .map_err(|_| "invalid Arrow byte offset")?;
    if view.end == 0 && terminal != Some(0) {
        return Ok((Buffer::from_slice_ref([T::default()]), Buffer::default()));
    }
    let offsets = borrow_buffer(view, 1, (view.end + 1) * size_of::<T>(), owner)?;
    let bytes = borrow_buffer(view, 2, terminal.unwrap_or_default(), owner)?;
    Ok((offsets, bytes))
}

fn borrow_buffer(
    view: &ArrayView<'_>,
    index: usize,
    len: usize,
    owner: &Arc<FFI_ArrowArray>,
) -> Check<Buffer> {
    if len == 0 {
        return Ok(Buffer::default());
    }
    let buffer = NonNull::new(view.buffer(index)?.cast_mut()).ok_or("missing Arrow buffer")?;
    if len > isize::MAX as usize || buffer.as_ptr().addr().checked_add(len).is_none() {
        return Err("Arrow buffer address span overflow");
    }
    // SAFETY: the preceding layout preflight established this logical span
    // and the retained C root owns its readable buffers and descendants.
    Ok(unsafe { Buffer::from_custom_allocation(buffer, len, Arc::clone(owner) as _) })
}

fn check_dictionary_keys<'a>(array: &ArrayView<'a>, key: &DataType) -> Check<ArrayView<'a>> {
    array.shape(2, 0, true)?;
    let values = array.borrow_child(array.raw.dictionary)?;
    let nulls = match key {
        DataType::UInt8 => check_keys::<u8>(array, values.len),
        DataType::UInt16 => check_keys::<u16>(array, values.len),
        DataType::UInt32 => check_keys::<u32>(array, values.len),
        DataType::UInt64 => check_keys::<u64>(array, values.len),
        DataType::Int8 => check_keys::<i8>(array, values.len),
        DataType::Int16 => check_keys::<i16>(array, values.len),
        DataType::Int32 => check_keys::<i32>(array, values.len),
        DataType::Int64 => check_keys::<i64>(array, values.len),
        _ => return Err("Arrow dictionary key type must be an integer"),
    }?;
    array.check_known_nulls(nulls)?;
    Ok(values)
}

fn check_keys<T: ArrowNativeType>(array: &ArrayView<'_>, dictionary_len: usize) -> Check<usize>
where
    usize: TryFrom<T>,
{
    // Check the key span before borrowing the bitmap, which uses the same offset and length.
    let keys = array.fixed_values::<T>()?;
    let validity = array.validity()?;
    if keys.is_empty() {
        return Ok(0);
    }
    let in_range = |key| usize::try_from(key).is_ok_and(|key| key < dictionary_len);
    let invalid = "Arrow dictionary key outside the dictionary";
    let check_live = |start: usize, end: usize| {
        let live = &keys[start..end];
        // SAFETY: this is either the bitmap-free span or a span of live keys.
        let keys = unsafe { live.assume_init_ref() };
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
        for (row, key) in keys.iter().enumerate() {
            // SAFETY: the checked key span is aligned, and the bitmap selects a live key.
            if bits.is_valid(row) && !in_range(unsafe { key.assume_init() }) {
                return Err(invalid);
            }
        }
    }
    Ok(nulls)
}

fn check_run_children<'a>(array: ArrayView<'a>, end_type: &DataType) -> Check<ArrayView<'a>> {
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
    if ends.raw.null_count > 0 || end_validity.is_some_and(|bits| bits.null_count(ends.len) != 0) {
        return Err("Arrow run ends cannot contain nulls");
    }
    let last = match end_type {
        DataType::Int16 => check_ends::<i16>(&ends),
        DataType::Int32 => check_ends::<i32>(&ends),
        DataType::Int64 => check_ends::<i64>(&ends),
        _ => return Err("Arrow run ends require a supported signed integer width"),
    }?;
    if last < array.end {
        return Err("Arrow run ends do not cover the logical span");
    }
    Ok(values)
}

fn check_ends<T: ArrowNativeType>(ends: &ArrayView<'_>) -> Check<usize>
where
    usize: TryFrom<T>,
{
    let values = ends.fixed_values::<T>()?;
    // SAFETY: the run-end bitmap and count were checked to be null-free.
    let values = unsafe { values.assume_init_ref() };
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

// A projected root retains the original array, including its child arrays
// and buffer pointer tables. C Data consumers release the root as a unit.
#[repr(C)]
struct ArrayExport {
    header: ArrayHeader,
    release: Option<unsafe extern "C" fn(*mut FFI_ArrowArray)>,
    private: *mut ArrayExportOwner,
}

struct ArrayExportOwner {
    _source: FFI_ArrowArray,
    children: Vec<*const FFI_ArrowArray>,
}

unsafe extern "C" fn release_array_view(array: *mut FFI_ArrowArray) {
    // SAFETY: this callback belongs only to ArrayExport roots and their Box.
    let view = unsafe { &mut *array.cast::<ArrayExport>() };
    view.release = None;
    drop(unsafe { Box::from_raw(view.private) });
}

pub(super) fn export_projection(
    array: FFI_ArrowArray,
    width: usize,
    selection: Option<&[(usize, Option<std::ffi::CString>)]>,
) -> Check<FFI_ArrowArray> {
    let root = ArrayView::new(&array)?;
    root.shape(1, width, false)?;
    check_record_nulls(&root)?;
    let Some(selection) = selection else {
        return Ok(array);
    };
    let mut header = *root.raw;
    let mut children = Vec::with_capacity(selection.len());
    for &(index, _) in selection {
        root.child(index)?;
        // SAFETY: child() checked the live, aligned pointer table and index.
        children.push(unsafe { *root.raw.children.add(index) });
    }
    let owner = Box::new(ArrayExportOwner {
        _source: array,
        children,
    });
    header.children = owner.children.as_ptr();
    header.n_children = selection.len() as i64;
    let mut view = ArrayExport {
        header,
        release: Some(release_array_view),
        private: Box::into_raw(owner),
    };
    const {
        assert!(size_of::<ArrayExport>() == size_of::<FFI_ArrowArray>());
    }
    // SAFETY: the repr(C) layout is ArrowArray. The release callback owns
    // the original input and the view's child pointers.
    Ok(unsafe { FFI_ArrowArray::from_raw(ptr::from_mut(&mut view).cast()) })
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
    fn exact_fixed_width_import_borrows_sliced_values_and_validity() {
        use arrow_array::FixedSizeBinaryArray;
        use licanius_core::exact::ExactRules;

        // Arrow Rust cannot represent this scale. Build the storage that
        // arrives after external metadata comparison and check both buffers.
        let leaf = Arc::new(
            FixedSizeBinaryArray::try_from_sparse_iter_with_size(
                [Some([1u8; 32]), None, Some([2; 32]), Some([3; 32])].into_iter(),
                32,
            )
            .unwrap(),
        );
        let rule = ExactRules::new(
            "d:76,2147483647,256".to_string(),
            Some((None, None, None, None, None, Vec::new())),
            None,
        )
        .unwrap();
        let schema = Arc::new(Schema::new(vec![rule.import_field("amount", true)]));
        let original = RecordBatch::try_new(Arc::clone(&schema), vec![leaf])
            .unwrap()
            .slice(1, 2);
        let (ffi, _) = to_ffi(&StructArray::from(original).to_data()).unwrap();
        let value_address = ffi.child(0).buffer(1).addr();
        let validity = validity_address(ffi.child(0));
        let offset = ffi.child(0).offset();
        let imported = import_batch(ffi, &ImportSchema::new(schema)).unwrap();
        let scalar = imported
            .column(0)
            .as_any()
            .downcast_ref::<FixedSizeBinaryArray>()
            .unwrap();
        assert_eq!(scalar.values().as_ptr().addr(), value_address + offset * 32);
        assert_same_validity(validity, scalar);
        assert!(scalar.is_null(0));
        assert_eq!(scalar.value(1), [2; 32]);
    }

    #[test]
    fn variable_capsule_import_preserves_exported_offsets_values_and_validity() {
        use arrow_array::{BinaryArray, LargeBinaryArray, LargeStringArray, StringArray};

        let text = [Some("ignored"), None, Some("é"), Some("💡"), Some("")];
        let binary = [
            Some(&b"unused"[..]),
            None,
            Some(&b"\xff"[..]),
            Some(&b"\0"[..]),
            Some(&b""[..]),
        ];
        let original = RecordBatch::try_from_iter([
            ("text", Arc::new(StringArray::from(text.to_vec())) as _),
            (
                "large_text",
                Arc::new(LargeStringArray::from(text.to_vec())) as _,
            ),
            ("binary", Arc::new(BinaryArray::from(binary.to_vec())) as _),
            (
                "large_binary",
                Arc::new(LargeBinaryArray::from(binary.to_vec())) as _,
            ),
        ])
        .unwrap()
        .slice(1, 4);

        let (ffi_array, _schema) = to_ffi(&StructArray::from(original.clone()).to_data()).unwrap();
        let exported: Vec<_> = (0..4)
            .map(|index| {
                let column = ffi_array.child(index);
                (
                    column.buffer(1) as usize,
                    column.buffer(2) as usize,
                    column.offset(),
                    validity_address(column),
                )
            })
            .collect();
        let imported = import_batch(ffi_array, &ImportSchema::new(original.schema())).unwrap();
        for (index, (offsets, bytes, offset, validity)) in exported.into_iter().enumerate() {
            let column = imported.column(index);
            let data = column.to_data();
            let width = if index % 2 == 0 {
                size_of::<i32>()
            } else {
                size_of::<i64>()
            };
            assert_eq!(
                data.buffers()[0].as_ptr() as usize,
                offsets + offset * width
            );
            assert_eq!(data.buffers()[1].as_ptr() as usize, bytes);
            assert_same_validity(validity, column.as_ref());
            assert_eq!(column.len(), original.num_rows());
            let original_data = original.column(index).to_data();
            assert_eq!(data.buffers()[0], original_data.buffers()[0]);
            assert_eq!(data.buffers()[1], original_data.buffers()[1]);
            if index < 2 {
                assert!(matches!(
                    column.data_type(),
                    DataType::Binary | DataType::LargeBinary
                ));
            } else {
                assert_eq!(column.as_ref(), original.column(index).as_ref());
            }
        }
    }

    #[test]
    fn nested_capsule_import_borrows_struct_validity_list_offsets_and_child_values()
    -> Result<(), Box<dyn std::error::Error>> {
        use arrow_array::{ListArray, StringArray};
        use arrow_buffer::{NullBuffer, OffsetBuffer};
        use arrow_schema::{Field, Fields};

        let text = Arc::new(StringArray::from(vec![
            Some("a"),
            None,
            Some("é"),
            Some("z"),
        ]));
        let items = ListArray::try_new(
            Arc::new(Field::new("item", DataType::Utf8, true)),
            OffsetBuffer::new(vec![0i32, 1, 3, 4].into()),
            text,
            None,
        )?;
        let fields: Fields = vec![Field::new("items", items.data_type().clone(), false)].into();
        let structure = StructArray::try_new(
            fields,
            vec![Arc::new(items)],
            Some(NullBuffer::from(vec![true, false, true])),
        )?;
        let batch = RecordBatch::try_from_iter([("child", Arc::new(structure) as _)])?.slice(1, 2);
        let (ffi, _) = to_ffi(&StructArray::from(batch.clone()).to_data())?;
        let record = ffi.child(0);
        let validity = validity_address(record);
        let list = record.child(0);
        let offsets = list
            .buffer(1)
            .wrapping_add((list.offset() + record.offset()) * size_of::<i32>());
        let text = list.child(0);
        let value_offsets = text
            .buffer(1)
            .wrapping_add(text.offset() * size_of::<i32>());
        let values = text.buffer(2);
        let imported = import_batch(ffi, &ImportSchema::new(batch.schema()))?;
        let record = imported.column(0).as_struct();
        assert_same_validity(validity, record);
        let list = record.column(0).as_list::<i32>();
        assert_eq!(list.offsets().as_ptr().cast::<u8>(), offsets);
        let text = list.values().as_binary::<i32>();
        assert_eq!(text.offsets().as_ptr().cast::<u8>(), value_offsets);
        assert_eq!(text.values().as_ptr(), values);
        assert_eq!(text.value(2), "é".as_bytes());
        Ok(())
    }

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
        let result = import_batch(ffi_array, &ImportSchema::new(original.schema())).unwrap();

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
