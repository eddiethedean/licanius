"""Initial fixed-width Arrow coverage for phase 0.2."""

import pyarrow as pa
import pytest

from licanius import (
    Bool, Float32, Float64, Int8, Int16, Int32, Int64,
    LimitExceededError, UInt8, UInt16, UInt32, UInt64, ValidationModel,
)


class AllWidths(ValidationModel):
    u8: UInt8
    u16: UInt16
    u32: UInt32
    u64: UInt64
    i8: Int8
    i16: Int16
    i32: Int32
    i64: Int64
    f32: Float32
    f64: Float64
    flag: Bool


def test_each_fixed_width_uses_exact_arrow_physical_type():
    arrays = [
        pa.array([1], type=pa.uint8()), pa.array([1], type=pa.uint16()),
        pa.array([1], type=pa.uint32()), pa.array([1], type=pa.uint64()),
        pa.array([-1], type=pa.int8()), pa.array([-1], type=pa.int16()),
        pa.array([-1], type=pa.int32()), pa.array([-1], type=pa.int64()),
        pa.array([1.25], type=pa.float32()), pa.array([1.25], type=pa.float64()),
        pa.array([True], type=pa.bool_()),
    ]
    source = pa.Table.from_arrays(arrays, names=AllWidths.compile().fields)
    report = AllWidths.compile().validate_many(source)
    assert report.valid


def test_signed_bounds_preserve_int64_extrema():
    class Signed(ValidationModel):
        value: Int64

    schema = Signed.compile()
    report = schema.validate_many(pa.table({"value": pa.array([-(1 << 63), (1 << 63) - 1], type=pa.int64())}))
    assert report.valid


def test_arrow_batch_limit_probes_once_and_rejects_extra_batch():
    class Single(ValidationModel):
        value: UInt64

    schema = Single.compile()
    batch = pa.record_batch([pa.array([1], type=pa.uint64())], names=["value"])
    reader = pa.RecordBatchReader.from_batches(batch.schema, [batch])
    assert schema.validate_many(reader, max_batches=1).valid
    with pytest.raises(LimitExceededError):
        schema.validate_many(pa.table({"value": pa.array([1], type=pa.uint64())}), max_batches=0)
