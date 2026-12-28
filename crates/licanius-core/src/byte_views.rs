//! The Arrow decoder requires valid descriptors even behind nulls. Instead,
//! import the descriptor window as opaque 16-byte slots and keep the backing
//! buffers in projected depth-first leaf order. Neither pass rewrites slots.
use crate::CoreError;
use arrow_array::{Array, FixedSizeBinaryArray, RecordBatch};
use arrow_buffer::Buffer;

#[derive(Debug, Default)]
pub struct ViewBuffers(Vec<(usize, Vec<Buffer>)>);

impl ViewBuffers {
    // Budget the per-field table entry and each Buffer with its retained owner.
    pub fn charge(count: usize) -> Option<usize> {
        count.checked_mul(128)?.checked_add(64)
    }

    pub fn metadata_bytes(&self) -> Result<usize, CoreError> {
        self.0.iter().try_fold(0usize, |total, (_, buffers)| {
            Self::charge(buffers.len())
                .and_then(|bytes| total.checked_add(bytes))
                .ok_or(CoreError::WorkspaceOverflow)
        })
    }

    pub fn push(&mut self, leaf: usize, buffers: Vec<Buffer>) -> Result<(), CoreError> {
        self.0
            .try_reserve_exact(1)
            .map_err(|_| CoreError::Reservation("view buffer table"))?;
        self.0.push((leaf, buffers));
        Ok(())
    }
    /// Replace each physical ordinal with the identity of its final, sliced
    /// array. Repeated nested declarations may share a compiled leaf but
    /// each occurrence has independent backing buffers. Addresses are only
    /// compared, never dereferenced or retained beyond this batch.
    pub fn bind(&mut self, batch: &RecordBatch) -> Result<(), CoreError> {
        if self.0.is_empty() {
            return Ok(());
        }
        fn visit(
            array: &dyn Array,
            entries: &mut [(usize, Vec<Buffer>)],
            next: &mut usize,
            leaf: &mut usize,
        ) {
            if let Some(record) = array.as_any().downcast_ref::<arrow_array::StructArray>() {
                for column in record.columns() {
                    visit(column.as_ref(), entries, next, leaf);
                }
            } else if let Some(list) = array.as_any().downcast_ref::<arrow_array::ListArray>() {
                visit(list.values().as_ref(), entries, next, leaf);
            } else {
                if let Some((ordinal, _)) = entries.get_mut(*next)
                    && *ordinal == *leaf
                {
                    *ordinal = std::ptr::from_ref(array).addr();
                    *next += 1;
                }
                *leaf += 1;
            }
        }
        let mut next = 0;
        let mut leaf = 0;
        for column in batch.columns() {
            visit(column.as_ref(), &mut self.0, &mut next, &mut leaf);
        }
        if next != self.0.len() {
            return Err(CoreError::BatchSchema("unbound Arrow byte view"));
        }
        self.0.sort_unstable_by_key(|(identity, _)| *identity);
        Ok(())
    }

    pub fn get(&self, array: &dyn Array) -> Option<&[Buffer]> {
        let identity = std::ptr::from_ref(array).addr();
        self.0
            .binary_search_by_key(&identity, |(index, _)| *index)
            .ok()
            .map(|i| self.0[i].1.as_slice())
    }
}

#[derive(Debug)]
pub struct ImportedBatch {
    pub batch: RecordBatch,
    pub views: ViewBuffers,
}
impl std::ops::Deref for ImportedBatch {
    type Target = RecordBatch;
    fn deref(&self) -> &RecordBatch {
        &self.batch
    }
}

#[derive(Clone, Copy)]
pub(crate) struct ScanBatch<'a> {
    pub batch: &'a RecordBatch,
    pub views: &'a ViewBuffers,
}
impl std::ops::Deref for ScanBatch<'_> {
    type Target = RecordBatch;
    fn deref(&self) -> &RecordBatch {
        self.batch
    }
}

pub fn present_bytes<'a>(slot: &'a [u8], buffers: &'a [Buffer]) -> Result<&'a [u8], CoreError> {
    present_bytes_with(slot, |index, range| buffers.get(index)?.get(range))
}

/// Resolve only the referenced span. C Data projection can inspect discarded
/// views without allocating a table of buffer handles or retaining the owner.
pub fn present_bytes_with<'a>(
    slot: &'a [u8],
    resolve: impl FnOnce(usize, std::ops::Range<usize>) -> Option<&'a [u8]>,
) -> Result<&'a [u8], CoreError> {
    let invalid = CoreError::BatchSchema("invalid Arrow byte view descriptor");
    let slot: &[u8; 16] = slot.try_into().map_err(|_| invalid)?;
    let word = |start| {
        usize::try_from(i32::from_ne_bytes(
            slot[start..start + 4].try_into().unwrap(),
        ))
        .map_err(|_| invalid)
    };
    let len = word(0)?;
    if len <= 12 {
        if slot[4 + len..].iter().any(|&b| b != 0) {
            return Err(invalid);
        }
        return Ok(&slot[4..4 + len]);
    }
    let start = word(12)?;
    let bytes = resolve(word(8)?, start..start.checked_add(len).ok_or(invalid)?)
        .filter(|bytes| bytes.len() == len)
        .ok_or(invalid)?;
    if bytes[..4] != slot[4..8] {
        return Err(invalid);
    }
    Ok(bytes)
}

pub(crate) fn value<'a>(
    slots: &'a FixedSizeBinaryArray,
    index: usize,
    buffers: Option<&'a [Buffer]>,
) -> Result<&'a [u8], CoreError> {
    if slots.is_null(index) {
        return Err(CoreError::BatchSchema("unexpected null byte view"));
    }
    present_bytes(
        slots.value(index),
        buffers.ok_or(CoreError::BatchSchema("missing Arrow view buffers"))?,
    )
}
