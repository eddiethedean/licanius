//! Read exact Python producer protocols without losing descriptor failures.
use pyo3::exceptions::{PyAttributeError, PyTypeError};
use pyo3::ffi;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyAny, PyIterator, PyString, PyTuple, PyType};

use crate::errors::NativeUnsupportedInputError;

pub fn protocol_namespace<'py>(
    class: &Bound<'py, PyType>,
    name: &Bound<'py, PyString>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    // Bind the built-in getters once. Read the current MRO and namespaces
    // on each lookup so producer mutations are observed without binding
    // their protocol descriptors.
    static TYPE_GETTERS: PyOnceLock<(Py<PyAny>, Py<PyAny>)> = PyOnceLock::new();
    let py = class.py();
    let (get_mro, get_namespace) = TYPE_GETTERS.get_or_try_init(py, || -> PyResult<_> {
        let namespace = py.get_type::<PyType>().getattr("__dict__")?;
        Ok((
            namespace.get_item("__mro__")?.getattr("__get__")?.unbind(),
            namespace.get_item("__dict__")?.getattr("__get__")?.unbind(),
        ))
    })?;
    let mro = get_mro.bind(py).call1((class,))?.cast_into::<PyTuple>()?;
    for base in mro.iter() {
        let namespace = get_namespace.bind(py).call1((base,))?;
        if namespace.contains(name)? {
            return Ok(Some(namespace));
        }
    }
    Ok(None)
}

#[allow(unsafe_code)]
pub fn row_iterator<'py>(source: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyIterator>> {
    let unsupported = || NativeUnsupportedInputError::new_err("rows must be iterable");
    let iter_name = intern!(source.py(), "__iter__");
    if let Some(namespace) = protocol_namespace(&source.get_type(), iter_name)? {
        let method = namespace.get_item(iter_name)?;
        if method.is_none() {
            return Err(unsupported());
        }
        // CPython's iterator slot can replace a descriptor binding failure
        // with a generic TypeError. Bind the actual special method just once.
        let py = source.py();
        let descriptor_type = method.get_type();
        // SAFETY: this is a live PyType and a stable ABI slot identifier.
        let slot =
            unsafe { ffi::PyType_GetSlot(descriptor_type.as_type_ptr(), ffi::Py_tp_descr_get) };
        let bound = if slot.is_null() {
            method
        } else {
            // SAFETY: Py_tp_descr_get has the descrgetfunc signature. The
            // descriptor, instance and type stay alive and Python is attached.
            // The slot returns a new reference or NULL with the original error.
            let get: ffi::descrgetfunc = unsafe { std::mem::transmute(slot) };
            let owner = source.get_type();
            unsafe {
                Bound::from_owned_ptr_or_err(
                    py,
                    get(method.as_ptr(), source.as_ptr(), owner.as_ptr()),
                )?
            }
        };
        return bound
            .call0()?
            .cast_into::<PyIterator>()
            .map_err(|_| PyTypeError::new_err("__iter__ returned a non-iterator"));
    }
    match source.try_iter() {
        Err(error) if error.is_instance_of::<PyTypeError>(source.py()) => {
            let getitem_name = intern!(source.py(), "__getitem__");
            if let Some(namespace) = protocol_namespace(&source.get_type(), getitem_name)?
                && !namespace.get_item(getitem_name)?.is_none()
            {
                return Err(error);
            }
            Err(unsupported())
        }
        result => result,
    }
}

/// Only a genuinely absent protocol may select another input path. A
/// declared property/descriptor raising AttributeError is still a failure.
pub fn optional_protocol<'py>(
    source: &Bound<'py, PyAny>,
    name: &Bound<'py, PyString>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    // The getter can add or remove a declaration while it runs.
    let was_declared = protocol_is_declared(source, name)?;
    match source.getattr(name) {
        Ok(method) => Ok(Some(method)),
        Err(error)
            if !was_declared
                && error.is_instance_of::<PyAttributeError>(source.py())
                && !protocol_is_declared(source, name)? =>
        {
            Ok(None)
        }
        Err(error) => Err(error),
    }
}

fn protocol_is_declared(source: &Bound<'_, PyAny>, name: &Bound<'_, PyString>) -> PyResult<bool> {
    if protocol_namespace(&source.get_type(), name)?.is_some() {
        return Ok(true);
    }
    // Ordinary attribute lookup on a class also searches that class's MRO.
    match source.cast::<PyType>() {
        Ok(class) => Ok(protocol_namespace(class, name)?.is_some()),
        Err(_) => Ok(false),
    }
}
