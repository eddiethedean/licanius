//! Stage only owned converted output and references to strict input columns.
use std::sync::Arc;

use arrow_array::RecordBatch;
use arrow_array::ffi::{FFI_ArrowArray, FFI_ArrowSchema};
use arrow_schema::{Field, ffi::Flags};
use licanius_core::text_output::{convert_column, width};
use licanius_core::{CompiledSchema, CoreError, PrimitiveType};
use pyo3::exceptions::PyMemoryError;
use pyo3::prelude::*;
use pyo3::types::{PyCapsule, PyList, PyModule};

use crate::errors::{InputLimit, internal_error, invalid_option};

pub(super) fn construction_error(py: Python<'_>, error: PyErr) -> PyErr {
    // Python call frames can reference staged columns and batches. Retaining
    // their traceback or cause would retain foreign buffers on a failed call.
    if error.is_instance_of::<PyMemoryError>(py) {
        PyMemoryError::new_err("could not allocate typed Arrow output")
    } else {
        internal_error("could not construct typed Arrow output")
    }
}

pub(super) struct Table<'py> {
    arrow: Bound<'py, PyModule>,
    batches: Bound<'py, PyList>,
    limit: usize,
    charged: usize,
}

pub(crate) fn import_pyarrow(py: Python<'_>) -> PyResult<Bound<'_, PyModule>> {
    use pyo3::exceptions::{PyImportError, PyModuleNotFoundError};

    py.import("pyarrow").map_err(|error| {
        if error.is_instance_of::<PyModuleNotFoundError>(py)
            && error
                .value(py)
                .getattr("name")
                .and_then(|name| name.extract::<String>())
                .is_ok_and(|name| name == "pyarrow")
        {
            let missing = PyImportError::new_err(
                "typed Arrow output requires PyArrow; install licanius[arrow]",
            );
            missing.set_cause(py, Some(error));
            missing
        } else {
            error
        }
    })
}

impl<'py> Table<'py> {
    pub(super) fn new(py: Python<'py>, limit: usize, charged: usize) -> PyResult<Self> {
        if charged > limit {
            return Err(InputLimit::OutputBytes.exceeded(py, limit));
        }
        Ok(Self {
            arrow: import_pyarrow(py)?,
            batches: PyList::empty(py),
            limit,
            charged,
        })
    }

    /// The text route accepts flat arrays only. Shared columns keep the
    /// spans exposed by the C Data import, including the slice prefix.
    pub(super) fn charge_batch(
        &mut self,
        py: Python<'_>,
        schema: &CompiledSchema,
        mapping: &[Option<PrimitiveType>],
        batch: &RecordBatch,
    ) -> PyResult<()> {
        fn add(left: usize, right: usize) -> PyResult<usize> {
            left.checked_add(right)
                .ok_or_else(|| invalid_option(CoreError::WorkspaceOverflow))
        }

        let rows = batch.num_rows();
        let bitmap = rows.div_ceil(8);
        let mut charged = add(self.charged, 64)?;
        for (index, layout) in mapping.iter().enumerate() {
            charged = add(charged, 64)?;
            let column = batch.column(index);
            if layout.is_some() {
                let payload = match width(schema, index) {
                    0 => bitmap,
                    stride => rows
                        .checked_mul(stride)
                        .ok_or_else(|| invalid_option(CoreError::WorkspaceOverflow))?,
                };
                charged = add(charged, payload)?;
                if column.null_count() != 0 {
                    charged = add(charged, bitmap)?;
                }
            } else {
                let data = column.to_data();
                for buffer in data.buffers() {
                    charged = add(charged, buffer.len())?;
                }
                if let Some(nulls) = data.nulls() {
                    charged = add(charged, nulls.buffer().len())?;
                }
            }
        }
        if charged > self.limit {
            return Err(InputLimit::OutputBytes.exceeded(py, self.limit));
        }
        self.charged = charged;
        Ok(())
    }

    pub(super) fn push(
        &mut self,
        py: Python<'py>,
        schema: &CompiledSchema,
        mapping: &[Option<PrimitiveType>],
        input: &licanius_core::byte_views::ImportedBatch,
    ) -> PyResult<()> {
        let arrays = PyList::empty(py);
        let array_type = self.arrow.getattr("Array")?;
        for (index, source) in mapping.iter().enumerate() {
            let buffers = input.views.get(input.column(index).as_ref());
            let input = input.column(index);
            let column = if source.is_some() {
                py.detach(|| convert_column(schema, index, input, buffers))
                    .map_err(|err| match err {
                        CoreError::Reservation(_) => {
                            PyMemoryError::new_err("could not allocate Arrow output buffer")
                        }
                        _ => internal_error("could not materialize validated Arrow column"),
                    })?
            } else {
                Arc::clone(input)
            };
            // Export columns individually so a converted view never keeps an
            // unrelated input owner alive through a parent C Data struct.
            // The imported binary/fixed-width layout is byte-compatible with
            // the logical schema supplied to PyArrow here.
            let array = PyCapsule::new_with_value(
                py,
                FFI_ArrowArray::new(&column.to_data()),
                c"arrow_array",
            )?;
            let dtype =
                PyCapsule::new_with_value(py, output_field(schema, index)?, c"arrow_schema")?;
            arrays.append(array_type.call_method1("_import_from_c_capsule", (dtype, array))?)?;
        }
        let kwargs = pyo3::types::PyDict::new(py);
        kwargs.set_item("schema", self.schema(py, schema)?)?;
        let batch = self.arrow.getattr("RecordBatch")?.call_method(
            "from_arrays",
            (arrays,),
            Some(&kwargs),
        )?;
        self.batches.append(batch)
    }

    fn schema(&self, py: Python<'py>, schema: &CompiledSchema) -> PyResult<Bound<'py, PyAny>> {
        let capsule = PyCapsule::new_with_value(py, output_schema(schema)?, c"arrow_schema")?;
        self.arrow
            .getattr("Schema")?
            .call_method1("_import_from_c_capsule", (capsule,))
    }

    pub(super) fn finish(self, py: Python<'py>, schema: &CompiledSchema) -> PyResult<Py<PyAny>> {
        let schema = self.schema(py, schema)?;
        self.arrow
            .getattr("Table")?
            .call_method1("from_batches", (self.batches, schema))
            .map(Bound::unbind)
    }
}

fn output_field(schema: &CompiledSchema, index: usize) -> PyResult<FFI_ArrowSchema> {
    let field = &schema.fields()[index];
    let ffi = if let Some(exact) = schema.exact_rules(index) {
        // The C format retains the original decimal scale as i32.
        // Going through arrow_schema::DataType would narrow it to i8.
        let storage = exact.import_field(&field.name, field.nullable);
        let format = &storage.metadata()[licanius_core::exact::FORMAT_METADATA];
        FFI_ArrowSchema::try_new(format, vec![], None)
            .and_then(|ffi| ffi.with_name(&field.name))
            .and_then(|ffi| {
                ffi.with_flags(if field.nullable {
                    Flags::NULLABLE
                } else {
                    Flags::empty()
                })
            })
    } else {
        FFI_ArrowSchema::try_from(&Field::new(
            &field.name,
            field.primitive.arrow_type(),
            field.nullable,
        ))
    };
    ffi.map_err(|_| internal_error("could not export typed Arrow field schema"))
}

fn output_schema(schema: &CompiledSchema) -> PyResult<FFI_ArrowSchema> {
    let mut fields = Vec::new();
    fields
        .try_reserve_exact(schema.fields().len())
        .map_err(|_| PyMemoryError::new_err("could not allocate Arrow output fields"))?;
    for index in 0..schema.fields().len() {
        fields.push(output_field(schema, index)?);
    }
    FFI_ArrowSchema::try_new("+s", fields, None)
        .map_err(|_| internal_error("could not export typed Arrow record schema"))
}
