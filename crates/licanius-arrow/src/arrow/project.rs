//! Owned C Data views used when a Python route must project an opaque source.
use std::ffi::CString;
use std::sync::{Arc, Mutex};

use arrow_array::ffi::{FFI_ArrowArray, FFI_ArrowSchema};
use pyo3::prelude::*;
use pyo3::types::PyCapsule;

use super::{
    ImportSchema, array, capsule, metadata,
    stream::{BatchInput, RecordStream},
};
use crate::NativeUnsupportedInputError;

pub(super) type Projection = Arc<[(usize, Option<CString>)]>;

#[pyclass(frozen)]
pub(crate) struct SourceSchema {
    // Closing the source empties this slot for every Python schema handle.
    // C Data views keep their own reference to the producer's schema.
    schema: Arc<Mutex<Option<metadata::SharedSchema>>>,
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
            schema: Arc::new(Mutex::new(Some(Arc::new(Mutex::new(schema))))),
            selection: None,
        })
    }

    fn export(&self) -> PyResult<FFI_ArrowSchema> {
        let slot = self.schema.lock().expect("Arrow schema state");
        let schema = slot
            .as_ref()
            .ok_or_else(|| NativeUnsupportedInputError::new_err("Arrow source schema is closed"))?;
        metadata::export_projection(schema, self.selection.as_ref())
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
        PyCapsule::new_with_value(py, self.export()?, c"arrow_schema")
    }

    fn close(&self) {
        let owner = self.schema.lock().expect("Arrow schema state").take();
        drop(owner);
    }
}

enum Source {
    Array(Option<FFI_ArrowArray>),
    Stream(RecordStream),
}

impl Source {
    fn next_array(&mut self) -> PyResult<Option<FFI_ArrowArray>> {
        match self {
            Self::Array(array) => Ok(array.take()),
            Self::Stream(stream) => stream.next_array(),
        }
    }
}

pub(super) struct ProjectedInput {
    source: Source,
    schema: Option<FFI_ArrowSchema>,
    fields: usize,
    selection: Option<Projection>,
}

impl ProjectedInput {
    pub(super) fn read_schema(&mut self) -> PyResult<FFI_ArrowSchema> {
        self.schema.take().ok_or_else(|| {
            NativeUnsupportedInputError::new_err("Arrow source schema was already read")
        })
    }

    pub(super) fn next_array(&mut self, probe: bool) -> PyResult<Option<FFI_ArrowArray>> {
        let array = self.source.next_array()?;
        if probe {
            return Ok(array);
        }
        array
            .map(|array| {
                array::export_projection(array, self.fields, self.selection.as_deref())
                    .map_err(NativeUnsupportedInputError::new_err)
            })
            .transpose()
    }
}

#[pyclass]
pub(crate) struct RawSource {
    source: Mutex<Option<Source>>,
    schema: Py<SourceSchema>,
    selection: Option<Py<SourceSchema>>,
}

impl RawSource {
    pub(super) fn scan_input(&mut self, py: Python<'_>) -> PyResult<BatchInput> {
        let selected = self.selection.as_ref().unwrap_or(&self.schema).borrow(py);
        let schema = selected.export()?;
        let source = self
            .source
            .get_mut()
            .expect("Arrow source state")
            .take()
            .ok_or_else(|| NativeUnsupportedInputError::new_err("Arrow source is closed"))?;
        Ok(BatchInput::Projected(ProjectedInput {
            source,
            schema: Some(schema),
            fields: selected.fields,
            selection: selected.selection.clone(),
        }))
    }

    pub(crate) fn next_checked_array<'py>(
        &mut self,
        py: Python<'py>,
        projected: &SourceSchema,
        layout: &ImportSchema,
        probe: bool,
    ) -> PyResult<(bool, Option<Bound<'py, PyCapsule>>)> {
        if !Arc::ptr_eq(&self.schema.borrow(py).schema, &projected.schema) {
            return Err(NativeUnsupportedInputError::new_err(
                "Arrow projection belongs to another source",
            ));
        }
        let Some(source) = self.source.get_mut().expect("Arrow source state").as_mut() else {
            return Ok((false, None));
        };
        let Some(array) = source.next_array()? else {
            return Ok((false, None));
        };
        if probe {
            return Ok((true, None));
        }
        let array =
            array::export_projection(array, projected.fields, projected.selection.as_deref())
                .map_err(NativeUnsupportedInputError::new_err)?;
        array::check_record(&array, layout)?;
        Ok((
            true,
            Some(PyCapsule::new_with_value(py, array, c"arrow_array")?),
        ))
    }
}

#[pymethods]
impl RawSource {
    #[getter]
    fn schema(&self, py: Python<'_>) -> Py<SourceSchema> {
        self.schema.clone_ref(py)
    }

    fn select(&mut self, py: Python<'_>, projected: Py<SourceSchema>) -> PyResult<()> {
        if !Arc::ptr_eq(&self.schema.borrow(py).schema, &projected.borrow(py).schema) {
            return Err(NativeUnsupportedInputError::new_err(
                "Arrow projection belongs to another source",
            ));
        }
        self.selection = Some(projected);
        Ok(())
    }

    fn close(&mut self, py: Python<'_>) {
        *self.source.get_mut().expect("Arrow source state") = None;
        self.schema.borrow(py).close();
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
        selection: None,
    })
}

#[pyfunction]
pub(crate) fn open_raw_array(pair: &Bound<'_, PyAny>) -> PyResult<RawSource> {
    let py = pair.py();
    let (schema, array) = capsule::unpack_capsule_pair(pair)?;
    let array = capsule::take_array_capsule(py, &array);
    let schema = own_schema(&schema)?;
    let array = array?;
    Ok(RawSource {
        source: Mutex::new(Some(Source::Array(Some(array)))),
        schema: Py::new(py, schema)?,
        selection: None,
    })
}
