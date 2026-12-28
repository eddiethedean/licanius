use arrow_array::ffi::{FFI_ArrowArray, FFI_ArrowSchema};
use arrow_array::ffi_stream::FFI_ArrowArrayStream;
use licanius_core::bounded_text;
use licanius_core::byte_views::ImportedBatch;
use pyo3::{PyErr, PyResult, Python};

use super::array::{ImportSchema, import_budgeted};
use super::project::ProjectedInput;
use crate::NativeProducerError;

/// Keep the record root intact until its validity has been checked.
pub(super) struct RecordStream {
    stream: FFI_ArrowArrayStream,
}

impl RecordStream {
    pub(super) fn try_new(stream: FFI_ArrowArrayStream) -> PyResult<Self> {
        if stream.release().is_none() {
            return Err(NativeProducerError::new_err(
                "input stream is already released",
            ));
        }
        Ok(Self { stream })
    }

    pub(super) fn read_schema(&mut self) -> PyResult<FFI_ArrowSchema> {
        let get_schema = self.stream.get_schema().ok_or_else(|| {
            NativeProducerError::new_err("input stream does not provide get_schema")
        })?;
        let mut schema = FFI_ArrowSchema::empty();
        // SAFETY: the live stream owns this callback and the C Stream contract
        // permits writing the producer's schema into the empty output slot.
        let status = unsafe { get_schema(&mut self.stream, &mut schema) };
        if status != 0 {
            return Err(producer_error(&mut self.stream, "get schema", status));
        }
        if schema.release().is_none() {
            return Err(NativeProducerError::new_err(
                "input stream did not supply a live schema",
            ));
        }
        Ok(schema)
    }

    pub(super) fn next_array(&mut self) -> PyResult<Option<FFI_ArrowArray>> {
        let get_next = self.stream.get_next().ok_or_else(|| {
            NativeProducerError::new_err("input stream does not provide get_next")
        })?;
        let mut array = FFI_ArrowArray::empty();
        // SAFETY: the callback belongs to this live stream. The C Stream
        // contract transfers ownership of each produced array to this slot.
        let status = unsafe { get_next(&mut self.stream, &mut array) };
        if status != 0 {
            return Err(producer_error(&mut self.stream, "get next batch", status));
        }
        Ok((!array.is_released()).then_some(array))
    }
}

pub(super) enum BatchInput {
    Stream(RecordStream),
    Projected(ProjectedInput),
}

impl BatchInput {
    pub(super) fn read_schema(&mut self) -> PyResult<FFI_ArrowSchema> {
        match self {
            Self::Stream(source) => source.read_schema(),
            Self::Projected(source) => source.read_schema(),
        }
    }

    pub(super) fn next_array(&mut self, py: Python<'_>) -> PyResult<Option<FFI_ArrowArray>> {
        match self {
            Self::Stream(source) => source.next_array(),
            Self::Projected(source) => source.next_array(py, false),
        }
    }

    pub(super) fn probe_batch(&mut self, py: Python<'_>) -> PyResult<bool> {
        Ok(match self {
            Self::Stream(source) => source.next_array()?,
            Self::Projected(source) => source.next_array(py, true)?,
        }
        .is_some())
    }

    pub(super) fn next_batch(
        &mut self,
        py: Python<'_>,
        schema: &ImportSchema,
        budget: licanius_core::SchemaBudget,
    ) -> PyResult<Option<ImportedBatch>> {
        let Some(array) = self.next_array(py)? else {
            return Ok(None);
        };
        import_budgeted(py, array, schema, budget).map(Some)
    }
}

fn producer_error(
    stream: &mut FFI_ArrowArrayStream,
    operation: &'static str,
    status: i32,
) -> PyErr {
    const MAX_ERROR_BYTES: usize = 1024;
    let mut message = format!("Cannot {operation} from input stream. Error code: {status}");
    if let Some(get_last_error) = stream.get_last_error() {
        // SAFETY: this is the live stream that returned the failing status.
        let detail = unsafe { get_last_error(stream) };
        if !detail.is_null() {
            message.push_str(". Producer error: ");
            let detail = detail.cast::<u8>();
            // Read one extra byte to distinguish a full message from a prefix.
            let limit = MAX_ERROR_BYTES.saturating_sub(message.len()) + 1;
            let len = (0..limit)
                // SAFETY: the producer owns this NUL-terminated message until
                // the next stream operation. Stop at the first NUL.
                .find(|&offset| unsafe { detail.add(offset).read() } == 0)
                .unwrap_or(limit);
            // SAFETY: the scan above read each of these bytes from the live
            // producer message. No stream operation occurs before the copy.
            let bytes = unsafe { std::slice::from_raw_parts(detail, len) };
            message.push_str(&String::from_utf8_lossy(bytes));
        }
    }
    NativeProducerError::new_err(bounded_text(&message, MAX_ERROR_BYTES))
}
