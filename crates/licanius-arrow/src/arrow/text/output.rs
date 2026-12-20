//! Stage only owned converted output and references to strict input columns.
use std::sync::Arc;

use arrow_array::ffi::{FFI_ArrowArray, FFI_ArrowSchema};
use arrow_array::{Array, ArrayRef, BooleanArray, FixedSizeBinaryArray, RecordBatch};
use arrow_buffer::{BooleanBuffer, MutableBuffer, NullBuffer};
use arrow_schema::{Field, ffi::Flags};
use licanius_core::text_conversion::{Converted, RichValue};
use licanius_core::{CompiledSchema, CoreError, PrimitiveType, ScalarValue};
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

    pub(super) fn charge_converted(
        &mut self,
        py: Python<'_>,
        schema: &CompiledSchema,
        mapping: &[Option<PrimitiveType>],
        rows: usize,
    ) -> PyResult<()> {
        let bitmap = rows.div_ceil(8);
        for (index, _) in mapping
            .iter()
            .enumerate()
            .filter(|(_, layout)| layout.is_some())
        {
            let payload = match width(schema, index) {
                0 => Some(bitmap),
                stride => rows.checked_mul(stride),
            };
            let Some(bytes) = payload.and_then(|bytes| {
                bytes.checked_add(if schema.fields()[index].nullable {
                    bitmap
                } else {
                    0
                })
            }) else {
                return Err(invalid_option(CoreError::WorkspaceOverflow));
            };
            self.charged = self
                .charged
                .checked_add(bytes)
                .ok_or_else(|| invalid_option(CoreError::WorkspaceOverflow))?;
        }
        if self.charged > self.limit {
            Err(InputLimit::OutputBytes.exceeded(py, self.limit))
        } else {
            Ok(())
        }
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

    pub(super) fn discard(&mut self) -> PyResult<()> {
        if !self.batches.is_empty() {
            self.batches = PyList::empty(self.arrow.py());
        }
        Ok(())
    }

    pub(super) fn push(
        &mut self,
        py: Python<'py>,
        schema: &CompiledSchema,
        mapping: &[Option<PrimitiveType>],
        input: &RecordBatch,
    ) -> PyResult<()> {
        let arrays = PyList::empty(py);
        let array_type = self.arrow.getattr("Array")?;
        for (index, source) in mapping.iter().enumerate() {
            let input = input.column(index);
            let column = if source.is_some() {
                py.detach(|| convert_column(schema, index, input))?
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

fn width(schema: &CompiledSchema, index: usize) -> usize {
    use PrimitiveType::*;
    if let Some(exact) = schema.exact_rules(index) {
        return exact.layout().kind.stride();
    }
    match schema.fields()[index].primitive {
        Bool => 0,
        Int8 | UInt8 => 1,
        Int16 | UInt16 => 2,
        Int32 | UInt32 | Float32 => 4,
        Int64 | UInt64 | Float64 => 8,
        _ => unreachable!("validated text output type"),
    }
}

fn zeros(len: usize) -> PyResult<MutableBuffer> {
    let mut buffer = MutableBuffer::new(0);
    buffer
        .try_resize(len, 0)
        .map_err(|_| PyMemoryError::new_err("could not allocate Arrow output buffer"))?;
    Ok(buffer)
}

fn convert_column(schema: &CompiledSchema, index: usize, input: &ArrayRef) -> PyResult<ArrayRef> {
    let rows = input.len();
    let stride = width(schema, index);
    let bitmap = rows.div_ceil(8);
    let payload = if stride == 0 { bitmap } else { rows * stride };
    // The output charge checked the multiplication before staging.
    let mut values = zeros(payload)?;
    let mut validity = (input.null_count() != 0)
        .then(|| zeros(bitmap))
        .transpose()?;
    for row in 0..rows {
        let value = licanius_core::converted_value(schema, index, input.as_ref(), row)
            .map_err(|_| internal_error("Arrow text changed during materialization"))?
            .map_err(|_| internal_error("validated token changed during materialization"))?;
        let Some(value) = value else {
            continue;
        };
        if let Some(bits) = &mut validity {
            set_bit(bits, row);
        }
        if stride == 0 {
            if let Converted::Scalar(ScalarValue::Boolean(true)) = value {
                set_bit(&mut values, row);
            }
        } else {
            write_value(&mut values[row * stride..(row + 1) * stride], value);
        }
    }
    let nulls = validity.map(|bits| NullBuffer::new(BooleanBuffer::new(bits.into(), 0, rows)));
    if stride == 0 {
        Ok(Arc::new(BooleanArray::new(
            BooleanBuffer::new(values.into(), 0, rows),
            nulls,
        )))
    } else {
        FixedSizeBinaryArray::try_new(stride as i32, values.into(), nulls)
            .map(|array| Arc::new(array) as ArrayRef)
            .map_err(|_| internal_error("could not assemble converted Arrow values"))
    }
}

fn set_bit(buffer: &mut MutableBuffer, row: usize) {
    buffer[row / 8] |= 1 << (row % 8);
}

fn write_value(out: &mut [u8], value: Converted) {
    // Numeric storage uses native byte order. Arrow decimals use the
    // same byte layout as the strict fixed-width exact import path.
    match value {
        Converted::Scalar(ScalarValue::Signed(value)) => write_integer(out, i128::from(value)),
        Converted::Scalar(ScalarValue::Unsigned(value)) => write_integer(out, i128::from(value)),
        Converted::Scalar(ScalarValue::Float(value)) if out.len() == 4 => {
            out.copy_from_slice(&(value as f32).to_ne_bytes());
        }
        Converted::Scalar(ScalarValue::Float(value)) => out.copy_from_slice(&value.to_ne_bytes()),
        Converted::Rich(RichValue::Date(days)) => out.copy_from_slice(&days.to_ne_bytes()),
        Converted::Rich(RichValue::Timestamp { ticks, .. }) => {
            out.copy_from_slice(&ticks.to_ne_bytes())
        }
        Converted::Rich(RichValue::Decimal { coefficient, .. }) if out.len() == 32 => {
            if cfg!(target_endian = "little") {
                out.copy_from_slice(&coefficient.to_le_bytes());
            } else {
                out.copy_from_slice(&coefficient.to_be_bytes());
            }
        }
        Converted::Rich(RichValue::Decimal { coefficient, .. }) => {
            write_integer(
                out,
                coefficient
                    .to_i128()
                    .expect("coefficient fits declared width"),
            );
        }
        Converted::Scalar(ScalarValue::Boolean(_)) => unreachable!("boolean output is bit packed"),
    }
}

fn write_integer(out: &mut [u8], value: i128) {
    let bytes = value.to_ne_bytes();
    if cfg!(target_endian = "little") {
        out.copy_from_slice(&bytes[..out.len()]);
    } else {
        out.copy_from_slice(&bytes[bytes.len() - out.len()..]);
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
