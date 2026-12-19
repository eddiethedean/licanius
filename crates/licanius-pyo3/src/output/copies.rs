//! Extend a private result list with independent copies of a validated row.
//! The exact length lets CPython reserve and fill its own list slots. Only
//! the iterator type is cached. Each call owns its template and cursor.

use super::*;
use crate::errors::internal_error;
use pyo3::sync::PyOnceLock;
use std::ptr;

// The type has no Python constructor, subclasses, GC links or writable
// attributes. Its slots run under the GIL, including on error paths.
#[repr(C)]
struct Copies {
    base: ffi::PyObject,
    template: *mut ffi::PyObject,
    remaining: isize,
}

unsafe extern "C" fn length(object: *mut ffi::PyObject) -> isize {
    // SAFETY: only the Copies type installs this length slot.
    unsafe { (*object.cast::<Copies>()).remaining }
}

unsafe extern "C" fn next(object: *mut ffi::PyObject) -> *mut ffi::PyObject {
    let state = object.cast::<Copies>();
    // SAFETY: this slot receives a live Copies instance. No Rust borrow
    // spans a Python call. The caller holds the exact dictionary throughout
    // extension. Both a signal failure and a failed copy return null with
    // the Python error intact. A successful copy transfers a new reference.
    unsafe {
        if (*state).remaining == 0 {
            return ptr::null_mut();
        }
        (*state).remaining -= 1;
        if (*state).remaining & 1023 == 0 && ffi::PyErr_CheckSignals() != 0 {
            return ptr::null_mut();
        }
        ffi::PyDict_Copy((*state).template)
    }
}

fn iterator_type(py: Python<'_>) -> PyResult<&Bound<'_, PyType>> {
    static TYPE: PyOnceLock<Py<PyType>> = PyOnceLock::new();
    let ty = TYPE.get_or_try_init(py, || -> PyResult<_> {
        let mut slots = [
            ffi::PyType_Slot {
                slot: ffi::Py_tp_iter,
                pfunc: ffi::PyObject_SelfIter as ffi::getiterfunc as *mut _,
            },
            ffi::PyType_Slot {
                slot: ffi::Py_tp_iternext,
                pfunc: next as ffi::iternextfunc as *mut _,
            },
            ffi::PyType_Slot {
                slot: ffi::Py_sq_length,
                pfunc: length as ffi::lenfunc as *mut _,
            },
            ffi::PyType_Slot::default(),
        ];
        let mut spec = ffi::PyType_Spec {
            name: c"licanius_records._RowCopies".as_ptr(),
            basicsize: size_of::<Copies>() as i32,
            itemsize: 0,
            flags: (ffi::Py_TPFLAGS_DEFAULT
                | ffi::Py_TPFLAGS_IMMUTABLETYPE
                | ffi::Py_TPFLAGS_DISALLOW_INSTANTIATION) as _,
            slots: slots.as_mut_ptr(),
        };
        // SAFETY: the zero-terminated slots have the signatures required
        // by the stable ABI. The type copies them before the spec expires.
        let ty = unsafe { Bound::from_owned_ptr_or_err(py, ffi::PyType_FromSpec(&mut spec)) }?;
        Ok(ty.cast_into::<PyType>()?.unbind())
    })?;
    Ok(ty.bind(py))
}

pub(super) fn extend(
    output: &Bound<'_, PyList>,
    template: &Bound<'_, PyDict>,
    count: usize,
) -> PyResult<()> {
    let py = output.py();
    let ty = iterator_type(py)?;
    let expected = output.len() + count;
    let remaining = isize::try_from(count)
        .map_err(|_| PyMemoryError::new_err("normalized output list is too large"))?;
    // SAFETY: this exact type allocates a Copies payload with no destructor
    // obligations. The private iterator never goes to a Python producer.
    let iter =
        unsafe { Bound::from_owned_ptr_or_err(py, ffi::PyType_GenericAlloc(ty.as_type_ptr(), 0))? };
    let state = iter.as_ptr().cast::<Copies>();
    // SAFETY: the caller holds the template until the synchronous extend
    // returns. Invalidate the borrow on both success and failure.
    unsafe {
        (*state).template = template.as_ptr();
        (*state).remaining = remaining;
    }
    // SAFETY: both arguments are held for the entire call. An exact list
    // consumes the iterator synchronously and returns a new reference to
    // itself. This keeps the partially built result private on failure.
    let result = unsafe { ffi::PySequence_InPlaceConcat(output.as_ptr(), iter.as_ptr()) };
    // SAFETY: iter still owns the payload and the GIL is held. Disarm it
    // before converting a pending exception or handing the list back.
    unsafe {
        (*state).remaining = 0;
        (*state).template = ptr::null_mut();
        Bound::from_owned_ptr_or_err(py, result)?;
    }
    if output.len() != expected {
        return Err(internal_error("incomplete normalized record list"));
    }
    Ok(())
}

/// CPython releases list items back to front. If the first dictionaries
/// freed all came from the same allocation block, later calls can repeatedly
/// fault in fresh pages. Put a few evenly spaced copies at the tail. Only
/// uniform rows with identical key and value objects are interchangeable.
/// No references survive the call and correctness is allocator independent.
pub(super) fn distribute_tail(rows: &Bound<'_, PyList>) -> PyResult<()> {
    const BLOCK: usize = 12 * 1024;
    const MAX_SWAPS: usize = 8;
    let n = rows.len();
    if n <= BLOCK {
        return Ok(());
    }
    let stride = BLOCK.max(n.div_ceil(MAX_SWAPS));
    for (offset, index) in (stride / 2..n).step_by(stride).enumerate() {
        let other = n - 1 - offset;
        let saved = rows.get_item(index)?;
        rows.set_item(index, rows.get_item(other)?)?;
        rows.set_item(other, saved)?;
    }
    Ok(())
}
