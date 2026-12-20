use arrow_array::ffi::{FFI_ArrowArray, FFI_ArrowSchema};
use arrow_array::ffi_stream::FFI_ArrowArrayStream;
use pyo3::exceptions::PyTypeError;
use pyo3::prelude::*;
use pyo3::types::{PyCapsule, PyTuple};

use crate::NativeUnsupportedInputError;

pub(super) fn take_schema_capsule(
    py: Python<'_>,
    capsule: &Bound<'_, PyAny>,
) -> PyResult<FFI_ArrowSchema> {
    let pointer = capsule_pointer(capsule, b"arrow_schema\0", py)?;
    // SAFETY: the validated Arrow schema capsule owns a live initialized
    // FFI_ArrowSchema; Arrow's `from_raw` moves it out and clears its release
    // callback in the capsule so that exactly one owner releases it.
    let schema = unsafe { FFI_ArrowSchema::from_raw(pointer.cast()) };
    ensure_live_schema(&schema).map_err(NativeUnsupportedInputError::new_err)?;
    Ok(schema)
}

pub(super) fn inspect_schema_capsule<T>(
    capsule: &Bound<'_, PyAny>,
    inspect: impl FnOnce(&FFI_ArrowSchema) -> PyResult<T>,
) -> PyResult<T> {
    let pointer =
        capsule_pointer(capsule, b"arrow_schema\0", capsule.py())?.cast::<FFI_ArrowSchema>();
    if !pointer.is_aligned() {
        return Err(NativeUnsupportedInputError::new_err(
            "unaligned Arrow schema",
        ));
    }
    // SAFETY: an Arrow schema capsule supplies a live initialized schema.
    // This synchronous check borrows it and does not call back into Python.
    let schema = unsafe { &*pointer };
    ensure_live_schema(schema).map_err(NativeUnsupportedInputError::new_err)?;
    inspect(schema)
}

pub(super) fn inspect_array_capsule(
    capsule: &Bound<'_, PyAny>,
    inspect: impl FnOnce(&FFI_ArrowArray) -> PyResult<()>,
) -> PyResult<()> {
    let pointer =
        capsule_pointer(capsule, b"arrow_array\0", capsule.py())?.cast::<FFI_ArrowArray>();
    if !pointer.is_aligned() {
        return Err(NativeUnsupportedInputError::new_err(
            "unaligned Arrow array",
        ));
    }
    // SAFETY: the live array capsule owns the initialized array for the
    // duration of this synchronous check. No Python callback runs here.
    let array = unsafe { &*pointer };
    ensure_live_array(array).map_err(NativeUnsupportedInputError::new_err)?;
    inspect(array)
}

fn ensure_live_schema(schema: &FFI_ArrowSchema) -> Result<(), &'static str> {
    if schema.release().is_none() {
        return Err("Arrow schema capsule does not own a live schema");
    }
    Ok(())
}

fn ensure_live_array(array: &FFI_ArrowArray) -> Result<(), &'static str> {
    if array.is_released() {
        return Err("Arrow array capsule does not own a live array");
    }
    Ok(())
}

pub(super) fn take_array_capsule(
    py: Python<'_>,
    array_capsule: &Bound<'_, PyAny>,
) -> PyResult<FFI_ArrowArray> {
    let array_pointer = capsule_pointer(array_capsule, b"arrow_array\0", py)?;
    // SAFETY: the validated Arrow array capsule owns a live initialized
    // FFI_ArrowArray under the Arrow C Data contract. `from_raw` transfers its
    // release callback to this Rust value and clears the capsule's callback.
    let ffi_array = unsafe { FFI_ArrowArray::from_raw(array_pointer.cast()) };
    ensure_live_array(&ffi_array).map_err(NativeUnsupportedInputError::new_err)?;
    Ok(ffi_array)
}

pub(super) fn unpack_capsule_pair<'py>(
    result: &Bound<'py, PyAny>,
) -> PyResult<(Bound<'py, PyAny>, Bound<'py, PyAny>)> {
    let tuple = result
        .cast::<PyTuple>()
        .map_err(|_| PyTypeError::new_err("__arrow_c_array__ must return a pair of PyCapsules"))?;
    if tuple.len() != 2 {
        return Err(PyTypeError::new_err(
            "__arrow_c_array__ must return a pair of PyCapsules",
        ));
    }
    Ok((tuple.get_item(0)?, tuple.get_item(1)?))
}

pub(super) fn take_stream_capsule(
    py: Python<'_>,
    capsule: &Bound<'_, PyAny>,
) -> PyResult<FFI_ArrowArrayStream> {
    let pointer = capsule_pointer(capsule, b"arrow_array_stream\0", py)?;
    // SAFETY: the Arrow C Stream capsule contract supplies a live, initialized
    // FFI_ArrowArrayStream. Moving it clears the capsule's release callback.
    Ok(unsafe { FFI_ArrowArrayStream::from_raw(pointer.cast()) })
}

fn capsule_pointer(
    capsule: &Bound<'_, PyAny>,
    expected_name: &[u8],
    py: Python<'_>,
) -> PyResult<*mut std::ffi::c_void> {
    if !capsule.is_instance_of::<PyCapsule>() {
        return Err(NativeUnsupportedInputError::new_err(
            "Arrow protocol did not return a PyCapsule",
        ));
    }
    // SAFETY: PyCapsule_GetPointer is called only for an actual PyCapsule, and
    // `expected_name` is one of this adapter's static NUL-terminated protocol
    // names. A non-null pointer is still trusted only as an Arrow protocol
    // object; arbitrary or malformed native addresses cannot be validated.
    let pointer =
        unsafe { pyo3::ffi::PyCapsule_GetPointer(capsule.as_ptr(), expected_name.as_ptr().cast()) };
    if pointer.is_null() {
        let error = PyErr::fetch(py);
        return Err(NativeUnsupportedInputError::new_err(format!(
            "invalid Arrow capsule: {error}"
        )));
    }
    Ok(pointer)
}

#[cfg(test)]
mod ffi_tests {
    use super::{ensure_live_array, ensure_live_schema};
    use arrow_array::ffi::{FFI_ArrowArray, FFI_ArrowSchema, from_ffi, to_ffi};
    use arrow_array::{Array, UInt64Array};

    #[test]
    fn empty_ffi_owners_are_rejected_before_import() {
        assert!(ensure_live_schema(&FFI_ArrowSchema::empty()).is_err());
        assert!(ensure_live_array(&FFI_ArrowArray::empty()).is_err());
    }

    #[test]
    fn c_data_import_keeps_value_and_validity_buffers_zero_copy() {
        let source = UInt64Array::from(vec![Some(1), None, Some(3)]);
        let value_address = source.values().as_ptr();
        let validity_address = source.nulls().unwrap().buffer().as_ptr();
        let (ffi_array, ffi_schema) = to_ffi(&source.to_data()).unwrap();

        // Safety: both FFI structs come directly from Arrow Rust's exporter above,
        // and `from_ffi` consumes the array's release callback exactly once.
        let imported_data = unsafe { from_ffi(ffi_array, &ffi_schema) }.unwrap();
        let imported = UInt64Array::from(imported_data);

        assert_eq!(source.value(0), imported.value(0));
        assert_eq!(value_address, imported.values().as_ptr());
        assert_eq!(
            validity_address,
            imported.nulls().unwrap().buffer().as_ptr()
        );
    }
}
