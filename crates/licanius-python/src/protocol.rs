use pyo3::exceptions::PyAttributeError;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyString, PyType};

use licanius_pyo3::protocol::protocol_namespace;
pub use licanius_pyo3::protocol::row_iterator;

/// Only a genuinely absent protocol may select another input path. A
/// declared property/descriptor raising AttributeError is still a failure.
pub(super) fn optional_protocol<'py>(
    source: &Bound<'py, PyAny>,
    name: &Bound<'py, PyString>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    // The getter can add or remove a declaration while it runs.
    let was_declared = arrow_protocol_is_declared(source, name)?;
    match source.getattr(name) {
        Ok(method) => Ok(Some(method)),
        Err(error)
            if !was_declared
                && error.is_instance_of::<PyAttributeError>(source.py())
                && !arrow_protocol_is_declared(source, name)? =>
        {
            Ok(None)
        }
        Err(error) => Err(error),
    }
}

fn arrow_protocol_is_declared(
    source: &Bound<'_, PyAny>,
    name: &Bound<'_, PyString>,
) -> PyResult<bool> {
    if protocol_namespace(&source.get_type(), name)?.is_some() {
        return Ok(true);
    }
    // Ordinary attribute lookup on a class also searches that class's MRO.
    match source.cast::<PyType>() {
        Ok(class) => Ok(protocol_namespace(class, name)?.is_some()),
        Err(_) => Ok(false),
    }
}
