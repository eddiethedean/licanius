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
    check: Option<Check>,
    mismatch: bool,
}

// Only used during synchronous list extension. The caller owns all three
// objects. Never keep a borrowed row or field across a copy or signal check.
#[derive(Clone, Copy)]
struct Check {
    source: *mut ffi::PyObject,
    key: *mut ffi::PyObject,
    value: *mut ffi::PyObject,
    total: isize,
    size: ffi::lenfunc,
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
        let remaining = (*state).remaining;
        if remaining & 1023 == 0 && (remaining == 0 || ffi::PyErr_CheckSignals() != 0) {
            return ptr::null_mut();
        }
        if let Some(check) = (*state).check {
            // SAFETY: the GIL protects the exact list and this borrowed
            // item. Only exact dictionaries reach the length slot and
            // PyDict_Next. Neither invokes Python or mutates the source.
            let row = ffi::PyList_GetItem(check.source, check.total - remaining);
            if row.is_null() {
                return ptr::null_mut();
            }
            let mut pos = 0;
            let mut key = ptr::null_mut();
            let mut value = ptr::null_mut();
            if ffi::PyDict_CheckExact(row) == 0
                || (check.size)(row) != 1
                || ffi::PyDict_Next(row, &mut pos, &mut key, &mut value) == 0
                || key != check.key
                || value != check.value
            {
                // A normal iterator stop discards this provisional list.
                // The records scanner handles the first unconfirmed row.
                (*state).mismatch = true;
                (*state).remaining = 0;
                return ptr::null_mut();
            }
        }
        (*state).remaining -= 1;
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
    source: Option<&Bound<'_, PyList>>,
    key: &Bound<'_, PyString>,
    value: &Bound<'_, PyAny>,
) -> PyResult<Option<usize>> {
    let py = output.py();
    let ty = iterator_type(py)?;
    let total = output.len() + count;
    let expected = isize::try_from(total)
        .map_err(|_| PyMemoryError::new_err("normalized output list is too large"))?;
    let check = if let Some(source) = source {
        // SAFETY: Py_mp_length is the stable ABI lenfunc for this live
        // built-in type. Fall back to the scanner if it isn't available.
        let slot = unsafe {
            ffi::PyType_GetSlot(py.get_type::<PyDict>().as_type_ptr(), ffi::Py_mp_length)
        };
        if slot.is_null() {
            return Ok(Some(output.len()));
        }
        Some(Check {
            source: source.as_ptr(),
            key: key.as_ptr(),
            value: value.as_ptr(),
            total: expected,
            // SAFETY: next only passes live exact dictionaries to this slot.
            size: unsafe { std::mem::transmute::<*mut std::ffi::c_void, ffi::lenfunc>(slot) },
        })
    } else {
        None
    };
    // SAFETY: this exact type allocates a Copies payload with no destructor
    // obligations. The private iterator never goes to a Python producer.
    let iter =
        unsafe { Bound::from_owned_ptr_or_err(py, ffi::PyType_GenericAlloc(ty.as_type_ptr(), 0))? };
    let state = iter.as_ptr().cast::<Copies>();
    // SAFETY: all borrowed objects stay alive until the synchronous extend
    // returns. Invalidate the borrows on both success and failure.
    unsafe {
        (*state).template = template.as_ptr();
        (*state).remaining = count as isize;
        (*state).check = check;
        (*state).mismatch = false;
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
        (*state).check = None;
        Bound::from_owned_ptr_or_err(py, result)?;
        if (*state).mismatch {
            return Ok(Some(output.len()));
        }
    }
    if output.len() != total {
        return Err(internal_error("incomplete normalized record list"));
    }
    Ok(None)
}

/// CPython releases list items back to front. If the first dictionaries
/// freed all came from the same allocation block, later calls can repeatedly
/// fault in fresh pages. Put a few evenly spaced copies at the tail. Only
/// uniform rows with identical key and value objects are interchangeable.
/// No references survive the call and correctness is allocator independent.
pub(super) fn distribute_tail(rows: &Bound<'_, PyList>, shared: bool) -> PyResult<()> {
    let n = rows.len();
    if n <= 8192 {
        return Ok(());
    }
    // Large ordinary dictionaries also own their key tables. Spread their
    // first releases more closely to account for the larger footprint.
    let stride = if !shared && n >= 16_384 {
        2048
    } else {
        8192.max(n.div_ceil(16))
    };
    for (offset, index) in (stride / 2..n).step_by(stride).enumerate() {
        let other = n - 1 - offset;
        let saved = rows.get_item(index)?;
        rows.set_item(index, rows.get_item(other)?)?;
        rows.set_item(other, saved)?;
    }
    Ok(())
}
