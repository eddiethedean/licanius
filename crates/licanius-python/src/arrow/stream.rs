use arrow_array::ffi::{FFI_ArrowArray, FFI_ArrowSchema, from_ffi_and_data_type};
use arrow_array::ffi_stream::FFI_ArrowArrayStream;
use arrow_array::{Array, RecordBatch, RecordBatchOptions, StructArray};
use arrow_schema::{DataType, Schema};
use pyo3::{PyErr, PyResult};
use std::ffi::CStr;
use std::sync::Arc;

use super::{ensure_nonnull_record_root, metadata::import_record_schema};
use crate::NativeProducerError;

/// Keep the record root intact until its validity has been checked.
pub(super) struct RecordStream {
    stream: FFI_ArrowArrayStream,
    schema: Arc<Schema>,
}

impl RecordStream {
    pub(super) fn try_new(mut stream: FFI_ArrowArrayStream) -> PyResult<Self> {
        if stream.release().is_none() {
            return Err(NativeProducerError::new_err(
                "input stream is already released",
            ));
        }
        let get_schema = stream.get_schema().ok_or_else(|| {
            NativeProducerError::new_err("input stream does not provide get_schema")
        })?;
        let mut schema = FFI_ArrowSchema::empty();
        // SAFETY: the live stream owns this callback and the C Stream contract
        // permits writing the producer's schema into the empty output slot.
        let status = unsafe { get_schema(&mut stream, &mut schema) };
        if status != 0 {
            return Err(producer_error(&mut stream, "get schema", status));
        }
        if schema.release().is_none() {
            return Err(NativeProducerError::new_err(
                "input stream did not supply a live schema",
            ));
        }
        let schema = import_record_schema(&schema, |error| {
            NativeProducerError::new_err(error.to_string())
        })?;
        Ok(Self {
            stream,
            schema: Arc::new(schema),
        })
    }

    pub(super) fn schema(&self) -> Arc<Schema> {
        self.schema.clone()
    }

    fn next_array(&mut self) -> PyResult<Option<FFI_ArrowArray>> {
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

    pub(super) fn probe_batch(&mut self) -> PyResult<bool> {
        Ok(self.next_array()?.is_some())
    }

    pub(super) fn next_batch(&mut self) -> PyResult<Option<RecordBatch>> {
        let Some(array) = self.next_array()? else {
            return Ok(None);
        };
        let data_type = DataType::Struct(self.schema.fields().clone());
        // SAFETY: `array` was returned by this stream's get_next callback and
        // its physical layout matches the schema obtained from the same stream.
        let data = unsafe { from_ffi_and_data_type(array, data_type) }
            .map_err(|error| NativeProducerError::new_err(error.to_string()))?;
        let root = StructArray::from(data);
        ensure_nonnull_record_root(&root)?;
        let rows = root.len();
        let (_, columns, _) = root.into_parts();
        RecordBatch::try_new_with_options(
            self.schema(),
            columns,
            &RecordBatchOptions::new().with_row_count(Some(rows)),
        )
        .map(Some)
        .map_err(|error| NativeProducerError::new_err(error.to_string()))
    }
}

fn producer_error(stream: &mut FFI_ArrowArrayStream, operation: &str, status: i32) -> PyErr {
    let mut message = format!("Cannot {operation} from input stream. Error code: {status}");
    if let Some(get_last_error) = stream.get_last_error() {
        // SAFETY: this is the live stream that returned the failing status.
        let detail = unsafe { get_last_error(stream) };
        if !detail.is_null() {
            // SAFETY: the producer owns this NUL-terminated message until the
            // next stream operation. Copy it before any further callback.
            let detail = unsafe { CStr::from_ptr(detail) }.to_string_lossy();
            message.push_str(". Producer error: ");
            message.push_str(&detail);
        }
    }
    NativeProducerError::new_err(message)
}
