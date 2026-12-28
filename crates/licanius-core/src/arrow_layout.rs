//! Borrowed, zero-copy views over supported Arrow physical layouts.
use arrow_array::{
    Array, BinaryArray, BooleanArray, Float32Array, Float64Array, Int8Array, Int16Array,
    Int32Array, Int64Array, LargeBinaryArray, LargeStringArray, StringArray, UInt8Array,
    UInt16Array, UInt32Array, UInt64Array,
    cast::AsArray,
    types::{Int16Type, Int32Type, Int64Type},
};
use arrow_buffer::NullBuffer;

use crate::numeric::check_scalar_without_membership;
use crate::{
    ArrowStorage, CompiledField, CoreError, ErrorCode, FieldSpec, PatternScratch, PrimitiveType,
    ScalarValue,
};

pub(crate) const INVALID_KEY: CoreError =
    CoreError::BatchSchema("Arrow dictionary key outside the dictionary");

// Each variant borrows a full typed view once per scan. No expanded values or masks.
macro_rules! scalar_views {
    ($($primitive:ident, $array:ty, $native:ty, $variant:ident, $converted:ty;)+) => {
        pub(crate) enum Values<'a> {
            $($primitive(&'a [$native]),)+
            Null,
            Half(&'a arrow_array::Float16Array),
            Fixed(&'a arrow_array::FixedSizeBinaryArray),
            // Native Arrow arrays already own and validate their backing buffers.
            Utf8View(&'a arrow_array::StringViewArray),
            BinaryView(&'a arrow_array::BinaryViewArray),
            ImportedView(&'a arrow_array::FixedSizeBinaryArray),
            Bool(&'a BooleanArray),
            Utf8(&'a StringArray),
            LargeUtf8(&'a LargeStringArray),
            Binary(&'a BinaryArray),
            LargeBinary(&'a LargeBinaryArray),

        }
        impl<'a> Values<'a> {
            pub(crate) fn new(array: &'a dyn Array, primitive: PrimitiveType) -> Result<Self, CoreError> {
                let err = || CoreError::PhysicalType(primitive);
                Ok(match primitive {
                    $(PrimitiveType::$primitive => Self::$primitive(
                        array.as_any().downcast_ref::<$array>().ok_or_else(err)?.values(),
                    ),)+
                    PrimitiveType::Null => Self::Null,
                    PrimitiveType::Float16 => Self::Half(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::FixedSizeBinary(_) => Self::Fixed(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::BinaryView | PrimitiveType::Utf8View
                        if array.data_type() == &arrow_schema::DataType::FixedSizeBinary(16) =>
                        Self::ImportedView(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::Utf8View => Self::Utf8View(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::BinaryView => Self::BinaryView(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::Bool => Self::Bool(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::Utf8 if array.data_type() == &arrow_schema::DataType::Binary =>
                        Self::Binary(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::LargeUtf8 if array.data_type() == &arrow_schema::DataType::LargeBinary =>
                        Self::LargeBinary(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::Utf8 => Self::Utf8(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::LargeUtf8 => Self::LargeUtf8(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::Binary => Self::Binary(array.as_any().downcast_ref().ok_or_else(err)?),
                    PrimitiveType::LargeBinary => Self::LargeBinary(array.as_any().downcast_ref().ok_or_else(err)?),

                })
            }

            pub(crate) fn scalar(&self, index: usize) -> ScalarValue {
                match self {
                    $(Self::$primitive(values) => ScalarValue::$variant(values[index] as $converted),)+
                    Self::Half(values) => ScalarValue::Float(values.value(index).to_f64()),
                    Self::Bool(values) => ScalarValue::Boolean(values.value(index)),
                    _ => unreachable!("fixed-width scalar view required"),
                }
            }
        }
    };
}

scalar_views! {
    UInt8, UInt8Array, u8, Unsigned, u64;
    UInt16, UInt16Array, u16, Unsigned, u64;
    UInt32, UInt32Array, u32, Unsigned, u64;
    UInt64, UInt64Array, u64, Unsigned, u64;
    Int8, Int8Array, i8, Signed, i64;
    Int16, Int16Array, i16, Signed, i64;
    Int32, Int32Array, i32, Signed, i64;
    Int64, Int64Array, i64, Signed, i64;
    Float32, Float32Array, f32, Float, f64;
    Float64, Float64Array, f64, Float, f64;
}

pub(crate) struct ScalarView<'a> {
    pub(crate) values: Values<'a>,
    pub(crate) nulls: Option<&'a NullBuffer>,
}

impl<'a> ScalarView<'a> {
    pub(crate) fn new(array: &'a dyn Array, primitive: PrimitiveType) -> Result<Self, CoreError> {
        Ok(Self {
            values: Values::new(array, primitive)?,
            nulls: array.nulls(),
        })
    }

    pub(crate) fn code(&self, field: &FieldSpec, index: usize) -> Option<ErrorCode> {
        if self.nulls.is_some_and(|nulls| nulls.is_null(index)) {
            return (!field.nullable).then_some(ErrorCode::NullNotAllowed);
        }
        check_scalar_without_membership(field, self.values.scalar(index))
    }

    pub(crate) fn extended_code(
        &self,
        field: CompiledField<'_>,
        index: usize,
        scratch: &mut PatternScratch,
        buffers: Option<&[arrow_buffer::Buffer]>,
    ) -> Result<Option<ErrorCode>, CoreError> {
        if matches!(self.values, Values::Null)
            || self.nulls.is_some_and(|nulls| nulls.is_null(index))
        {
            return Ok((!field.spec().nullable).then_some(ErrorCode::NullNotAllowed));
        }
        let rules = field.scalar_rules();
        let check_text = |text: &str, scratch: &mut PatternScratch| {
            rules.map_or(Ok(None), |rules| rules.check_text(text, scratch))
        };
        let check_bytes = |bytes: &[u8], scratch: &mut PatternScratch| {
            if field.spec().primitive.is_text() {
                let text = std::str::from_utf8(bytes).map_err(|_| {
                    CoreError::BatchSchema("invalid UTF-8 in a present Arrow string")
                })?;
                check_text(text, scratch)
            } else {
                Ok(rules.and_then(|rules| rules.check_binary(bytes)))
            }
        };
        match &self.values {
            Values::Fixed(values) => check_bytes(values.value(index), scratch),
            Values::Utf8View(values) => check_text(values.value(index), scratch),
            Values::BinaryView(values) => check_bytes(values.value(index), scratch),
            Values::ImportedView(values) => {
                check_bytes(crate::byte_views::value(values, index, buffers)?, scratch)
            }
            Values::Utf8(values) => check_text(values.value(index), scratch),
            Values::LargeUtf8(values) => check_text(values.value(index), scratch),
            Values::Binary(values) => check_bytes(values.value(index), scratch),
            Values::LargeBinary(values) => check_bytes(values.value(index), scratch),
            _ => Ok(field.check_scalar(self.values.scalar(index))),
        }
    }

    pub(crate) fn encoded_code(&self, field: CompiledField<'_>, index: usize) -> Option<ErrorCode> {
        if self.nulls.is_some_and(|nulls| nulls.is_null(index)) {
            return (!field.spec().nullable).then_some(ErrorCode::NullNotAllowed);
        }
        field.check_scalar(self.values.scalar(index))
    }
}

pub(crate) struct DictionaryView<'a> {
    pub(crate) keys: ScalarView<'a>,
    pub(crate) values: ScalarView<'a>,
    pub(crate) values_len: usize,
}

impl<'a> DictionaryView<'a> {
    pub(crate) fn new(
        array: &'a dyn Array,
        key: PrimitiveType,
        primitive: PrimitiveType,
    ) -> Result<Self, CoreError> {
        let dictionary = array
            .as_any_dictionary_opt()
            .ok_or(CoreError::PhysicalType(primitive))?;
        Ok(Self {
            keys: ScalarView::new(dictionary.keys(), key)?,
            values: ScalarView::new(dictionary.values().as_ref(), primitive)?,
            values_len: dictionary.values().len(),
        })
    }

    pub(crate) fn key(&self, row: usize) -> Result<usize, CoreError> {
        let index = match self.keys.values.scalar(row) {
            ScalarValue::Unsigned(key) => usize::try_from(key).ok(),
            ScalarValue::Signed(key) => usize::try_from(key).ok(),
            _ => None,
        };
        index
            .filter(|&key| key < self.values_len)
            .ok_or(INVALID_KEY)
    }
}

enum Ends<'a> {
    I16(&'a [i16]),
    I32(&'a [i32]),
    I64(&'a [i64]),
}

impl Ends<'_> {
    fn physical_index(&self, logical: usize) -> usize {
        match self {
            Self::I16(ends) => ends.partition_point(|&end| end as usize <= logical),
            Self::I32(ends) => ends.partition_point(|&end| end as usize <= logical),
            Self::I64(ends) => ends.partition_point(|&end| end as usize <= logical),
        }
    }

    fn end(&self, physical: usize) -> usize {
        match self {
            Self::I16(ends) => ends[physical] as usize,
            Self::I32(ends) => ends[physical] as usize,
            Self::I64(ends) => ends[physical] as usize,
        }
    }
}

pub(crate) struct Runs<'a> {
    offset: usize,
    ends: Ends<'a>,
    pub(crate) values: ScalarView<'a>,
}

impl<'a> Runs<'a> {
    pub(crate) fn new(
        array: &'a dyn Array,
        end_type: PrimitiveType,
        primitive: PrimitiveType,
    ) -> Result<Self, CoreError> {
        macro_rules! view {
            ($index:ty, $variant:ident) => {{
                let array = array
                    .as_run_opt::<$index>()
                    .ok_or(CoreError::PhysicalType(primitive))?;
                let ends = array.run_ends();
                (
                    ends.offset(),
                    Ends::$variant(ends.values()),
                    array.values().as_ref(),
                )
            }};
        }
        let (offset, ends, values) = match end_type {
            PrimitiveType::Int16 => view!(Int16Type, I16),
            PrimitiveType::Int32 => view!(Int32Type, I32),
            PrimitiveType::Int64 => view!(Int64Type, I64),
            _ => return Err(CoreError::PhysicalType(primitive)),
        };
        Ok(Self {
            offset,
            ends,
            values: ScalarView::new(values, primitive)?,
        })
    }

    pub(crate) fn physical_index(&self, row: usize) -> usize {
        self.ends.physical_index(self.offset + row)
    }

    pub(crate) fn end(&self, physical: usize, partition_end: usize) -> usize {
        self.ends
            .end(physical)
            .saturating_sub(self.offset)
            .min(partition_end)
    }
}

pub(crate) fn estimated_work(
    array: &dyn Array,
    field: &FieldSpec,
    storage: ArrowStorage,
) -> Result<usize, CoreError> {
    Ok(match storage {
        ArrowStorage::RunEndEncoded(end) => {
            let runs = Runs::new(array, end, field.primitive)?;
            let touched = runs.physical_index(array.len() - 1) + 1 - runs.physical_index(0);
            touched.saturating_mul(16)
        }
        ArrowStorage::Dictionary(key) => {
            let key_width = key
                .arrow_type()
                .primitive_width()
                .expect("integer key width");
            let value_width = field.primitive.arrow_type().primitive_width().unwrap_or(1);
            array.len().saturating_mul(key_width + value_width)
        }
        ArrowStorage::Flat => unreachable!("encoded field required"),
    })
}
