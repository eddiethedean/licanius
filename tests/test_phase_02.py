"""Initial fixed-width Arrow coverage for phase 0.2."""

from typing import Annotated

import pyarrow as pa
import pytest

from licanius import (
    Bool, Eq, Float32, Float64, Int8, Int16, Int32, Int64, Le, LimitExceededError,
    MultipleOf, Ne, SchemaError, UInt8, UInt16, UInt32, UInt64, ValidationModel,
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


def test_numeric_rules_match_exact_arrow_and_row_semantics():
    class Rules(ValidationModel):
        count: Annotated[UInt8, MultipleOf(5)]
        signed: Annotated[Int64, Eq(-2)]
        fraction: Annotated[Float64, MultipleOf(0.25)]
        active: Annotated[Bool, Ne(False)]

    schema = Rules.compile()
    good = pa.table({
        "count": pa.array([10], type=pa.uint8()),
        "signed": pa.array([-2], type=pa.int64()),
        "fraction": pa.array([0.5], type=pa.float64()),
        "active": pa.array([True], type=pa.bool_()),
    })
    assert schema.validate_many(good).valid
    bad = pa.table({
        "count": pa.array([11], type=pa.uint8()),
        "signed": pa.array([-1], type=pa.int64()),
        "fraction": pa.array([0.3], type=pa.float64()),
        "active": pa.array([False], type=pa.bool_()),
    })
    report = schema.validate_many(bad, max_errors=0)
    assert report.error_count == 4
    assert report.errors == ()
    assert report.truncated
    detailed = schema.validate_many(bad)
    assert [issue.code for issue in detailed.errors] == [
        "not_multiple_of", "not_equal", "not_multiple_of", "forbidden_value"
    ]
    row_report = schema.validate_row({"count": 11, "signed": -1, "fraction": 0.3, "active": False})
    assert [issue.code for issue in row_report.errors] == [
        "not_multiple_of", "not_equal", "not_multiple_of", "forbidden_value"
    ]


def test_rule_compilation_rejects_conflicts_and_unsupported_bool_rules():
    with pytest.raises(SchemaError):
        class Conflicting(ValidationModel):
            value: Annotated[Int64, Eq(1), Ne(1)]
        Conflicting.compile()

    with pytest.raises(SchemaError):
        class BoolMultiple(ValidationModel):
            value: Annotated[Bool, MultipleOf(1)]
        BoolMultiple.compile()

    with pytest.raises(SchemaError):
        class DistinctEqualities(ValidationModel):
            value: Annotated[Int64, Eq(1), Eq(2)]
        DistinctEqualities.compile()


def test_rule_primary_error_follows_bound_precedence():
    class Ordered(ValidationModel):
        value: Annotated[Int64, Le(5), Eq(1)]

    report = Ordered.compile().validate_row({"value": 6})
    assert report.errors[0].code == "upper_bound"
