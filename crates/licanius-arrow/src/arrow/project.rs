//! Owned C Data views used when a Python route must project an opaque source.
use std::ffi::CString;
use std::sync::{Arc, Mutex};

use arrow_array::ffi::{FFI_ArrowArray, FFI_ArrowSchema};
use pyo3::prelude::*;
use pyo3::types::PyCapsule;

use super::{array, capsule, metadata, stream::RecordStream};
use crate::NativeUnsupportedInputError;

pub(super) type Projection = Arc<[(usize, Option<CString>)]>;

#[pyclass(frozen)]
pub(crate) struct SourceSchema {
    schema: Arc<Mutex<FFI_ArrowSchema>>,
    fields: usize,
    selection: Option<Projection>,
}

impl SourceSchema {
    fn new(py: Python<'_>, schema: FFI_ArrowSchema) -> PyResult<Self> {
        let record = metadata::RecordSchema::new(&schema)
            .map_err(|error| super::map_core_error(py, error, 0))?;
        record
            .preflight_nested()
            .map_err(|error| super::map_core_error(py, error, 0))?;
        Ok(Self {
            fields: record.len(),
            schema: Arc::new(Mutex::new(schema)),
            selection: None,
        })
    }
}

#[pymethods]
impl SourceSchema {
    fn project(&self, indices: Vec<usize>, names: Vec<Option<String>>) -> PyResult<Self> {
        if indices.len() != names.len()
            || indices.iter().any(|&index| index >= self.fields)
            || indices.windows(2).any(|pair| pair[0] >= pair[1])
        {
            return Err(NativeUnsupportedInputError::new_err(
                "invalid Arrow column selection",
            ));
        }
        let selection = indices
            .into_iter()
            .zip(names)
            .map(|(index, name)| {
                let name = name.map(CString::new).transpose().map_err(|_| {
                    NativeUnsupportedInputError::new_err("Arrow field names cannot contain NUL")
                })?;
                Ok((index, name))
            })
            .collect::<PyResult<Vec<_>>>()?;
        Ok(Self {
            schema: self.schema.clone(),
            fields: self.fields,
            selection: Some(selection.into()),
        })
    }

    fn __arrow_c_schema__<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyCapsule>> {
        let schema = metadata::export_projection(&self.schema, self.selection.as_ref())?;
        PyCapsule::new_with_value(py, schema, c"arrow_schema")
    }
}

enum Source {
    Array(Option<FFI_ArrowArray>),
    Stream(RecordStream),
}

#[pyclass]
pub(crate) struct RawSource {
    source: Mutex<Option<Source>>,
    schema: Py<SourceSchema>,
}

#[pymethods]
impl RawSource {
    #[getter]
    fn schema(&self, py: Python<'_>) -> Py<SourceSchema> {
        self.schema.clone_ref(py)
    }

    fn next_array<'py>(
        &mut self,
        py: Python<'py>,
        projected: &SourceSchema,
        probe: bool,
    ) -> PyResult<(bool, Option<Bound<'py, PyCapsule>>)> {
        let Some(source) = self.source.get_mut().expect("Arrow source state").as_mut() else {
            return Ok((false, None));
        };
        let array = match source {
            Source::Array(array) => array.take(),
            Source::Stream(stream) => stream.next_array()?,
        };
        let Some(array) = array else {
            return Ok((false, None));
        };
        if probe {
            return Ok((true, None));
        }
        let array =
            array::export_projection(array, projected.fields, projected.selection.as_deref())
                .map_err(NativeUnsupportedInputError::new_err)?;
        Ok((
            true,
            Some(PyCapsule::new_with_value(py, array, c"arrow_array")?),
        ))
    }

    fn close(&mut self) {
        *self.source.get_mut().expect("Arrow source state") = None;
    }
}

#[pyfunction]
pub(crate) fn own_schema(capsule: &Bound<'_, PyAny>) -> PyResult<SourceSchema> {
    let py = capsule.py();
    SourceSchema::new(py, capsule::take_schema_capsule(py, capsule)?)
}

#[pyfunction]
pub(crate) fn open_raw_stream(capsule: &Bound<'_, PyAny>) -> PyResult<RawSource> {
    let py = capsule.py();
    let mut stream = RecordStream::try_new(capsule::take_stream_capsule(py, capsule)?)?;
    let schema = SourceSchema::new(py, stream.read_schema()?)?;
    Ok(RawSource {
        source: Mutex::new(Some(Source::Stream(stream))),
        schema: Py::new(py, schema)?,
    })
}

#[pyfunction]
pub(crate) fn open_raw_array(pair: &Bound<'_, PyAny>) -> PyResult<RawSource> {
    let py = pair.py();
    let (schema, array) = capsule::unpack_capsule_pair(pair)?;
    let schema = own_schema(&schema)?;
    let array = capsule::take_array_capsule(py, &array)?;
    Ok(RawSource {
        source: Mutex::new(Some(Source::Array(Some(array)))),
        schema: Py::new(py, schema)?,
    })
}
