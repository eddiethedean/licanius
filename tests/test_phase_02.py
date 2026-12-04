"""Initial fixed-width Arrow coverage for phase 0.2."""

import math
import traceback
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


def test_seeded_eleven_type_arrow_and_row_oracle_match_counts_and_prefix():
    import random

    from licanius import Ge, Range

    class OracleModel(ValidationModel):
        u8: Annotated[UInt8, Ge(1), Le(200)]
        u16: Annotated[UInt16, Ge(1), Le(20_000)]
        u32: Annotated[UInt32, Ge(1), Le(200_000)]
        u64: Annotated[UInt64, Ge(1), Le(200_000)]
        i8: Annotated[Int8, Range(-100, 100)]
        i16: Annotated[Int16, Range(-20_000, 20_000)]
        i32: Annotated[Int32, Range(-200_000, 200_000)]
        i64: Annotated[Int64, Range(-200_000, 200_000)]
        f32: Annotated[Float32, Range(-100.0, 100.0)]
        f64: Annotated[Float64, Range(-100.0, 100.0)]
        flag: Bool

    schema = OracleModel.compile()
    types = {
        "u8": pa.uint8(), "u16": pa.uint16(), "u32": pa.uint32(),
        "u64": pa.uint64(), "i8": pa.int8(), "i16": pa.int16(),
        "i32": pa.int32(), "i64": pa.int64(), "f32": pa.float32(),
        "f64": pa.float64(), "flag": pa.bool_(),
    }
    limits = {
        "u8": (1, 200), "u16": (1, 20_000), "u32": (1, 200_000),
        "u64": (1, 200_000), "i8": (-100, 100), "i16": (-20_000, 20_000),
        "i32": (-200_000, 200_000), "i64": (-200_000, 200_000),
        "f32": (-100.0, 100.0), "f64": (-100.0, 100.0), "flag": None,
    }
    rng = random.Random(5202)
    rows = []
    expected = []
    for row_index in range(257):
        row = {}
        for name, data_type in types.items():
            if rng.randrange(19) == 0:
                value = None
                code = "null_not_allowed"
            elif name == "flag":
                value = bool(rng.randrange(2))
                code = None
            else:
                lower, upper = limits[name]
                if rng.randrange(5) == 0:
                    value = upper + 1
                    if data_type in (pa.float32(), pa.float64()):
                        value = float(value)
                    code = "upper_bound"
                else:
                    value = rng.randint(int(lower), int(upper))
                    if name in ("f32", "f64"):
                        value = float(value)
                    code = None
            row[name] = value
            if code is not None:
                expected.append((row_index, name, code))
        # Put declared keys in a deterministic non-schema order on alternating rows.
        if row_index % 2:
            row = dict(reversed(list(row.items())))
        rows.append(row)

    table = pa.table(
        {name: pa.array([row[name] for row in rows], type=data_type) for name, data_type in types.items()}
    )
    cap = 37
    expected_prefix = expected[:cap]
    row_report = schema.validate_rows(rows, max_errors=cap)
    arrow_report = schema.validate_many(table, max_errors=cap)
    assert row_report.error_count == arrow_report.error_count == len(expected)
    assert [(issue.row, issue.field, issue.code) for issue in row_report.errors] == expected_prefix
    assert [(issue.row, issue.field, issue.code) for issue in arrow_report.errors] == expected_prefix


@pytest.mark.parametrize("cap", [0, 1, 100, 10000])
@pytest.mark.parametrize("offset", [0, 1, 63])
def test_portable_range_reductions_preserve_prefix_across_tiles_and_slices(cap, offset):
    from licanius import Gt, Lt, Range

    class Kernel(ValidationModel):
        signed: Annotated[Int8, Gt(-100), Lt(100)]
        unsigned: Annotated[UInt64, Range(1, (1 << 64) - 2)]
        fraction: Annotated[Float32, Gt(-0.0), Lt(2.0)] | None
        flag: Annotated[Bool, Eq(True)]
        combined: Annotated[Int16, Gt(-10), Lt(10), MultipleOf(2)]

    n = 2251
    signed = [(-128, -100, -99, 99, 100, 127, None)[i % 7] for i in range(n)]
    unsigned = [(1, 0, (1 << 64) - 1, (1 << 64) - 2)[i % 4] for i in range(n)]
    fraction = [(0.0, -0.0, 1.0, 2.0, float('inf'), float('nan'), None)[i % 7] for i in range(n)]
    flag = [(True, False, None)[i % 3] for i in range(n)]
    combined = [(-10, -9, -8, 0, 9, 10)[i % 6] for i in range(n)]
    table = pa.table({
        'signed': pa.array(signed, type=pa.int8()),
        'unsigned': pa.array(unsigned, type=pa.uint64()),
        'fraction': pa.array(fraction, type=pa.float32()),
        'flag': pa.array(flag, type=pa.bool_()),
        'combined': pa.array(combined, type=pa.int16()),
    }).slice(offset)
    # Force a second Arrow batch around a tile boundary.
    source = pa.Table.from_batches(table.to_batches(max_chunksize=1025))
    import math
    expected = []
    for i in range(offset, n):
        a, b, c, d, e = signed[i], unsigned[i], fraction[i], flag[i], combined[i]
        codes = (
            'null_not_allowed' if a is None else 'lower_bound' if a <= -100 else 'upper_bound' if a >= 100 else None,
            'lower_bound' if b < 1 else 'upper_bound' if b > (1 << 64) - 2 else None,
            None if c is None else 'non_finite' if not math.isfinite(c) else 'lower_bound' if c <= 0 else 'upper_bound' if c >= 2 else None,
            'null_not_allowed' if d is None else 'not_equal' if not d else None,
            'lower_bound' if e <= -10 else 'upper_bound' if e >= 10 else 'not_multiple_of' if e % 2 else None,
        )
        expected.extend((i-offset, name, code) for name, code in zip(Kernel.compile().fields, codes) if code)
    schema = Kernel.compile()
    report = schema.validate_many(source, max_errors=cap)
    assert report.error_count == len(expected)
    assert [(e.row, e.field, e.code) for e in report.errors] == expected[:cap]


@pytest.mark.parametrize('density', [1, 8, 32, 57, 64])
@pytest.mark.parametrize('offset', [0, 1, 63])
@pytest.mark.parametrize('fragmented', [False, True])
def test_adaptive_validity_words_match_independent_oracle(density, offset, fragmented):
    from licanius import Range

    class Row(ValidationModel):
        number: Annotated[UInt16, Range(1, 50)] | None
        unconstrained: Int64
        flag: Annotated[Bool, Eq(True)]

    n = 263
    scale = 17 if fragmented else 1
    numbers = [None if (i * scale) % 64 < density else i % 70 for i in range(n)]
    ints = [None if ((i + 3) * scale) % 64 < density else i for i in range(n)]
    flags = [None if ((i + 17) * scale) % 64 < density else i % 2 == 0 for i in range(n)]
    table = pa.table({'number': pa.array(numbers, type=pa.uint16()),
                      'unconstrained': pa.array(ints, type=pa.int64()),
                      'flag': pa.array(flags, type=pa.bool_())}).slice(offset)
    expected = []
    for i in range(offset, n):
        row = i - offset
        if numbers[i] is not None and not 1 <= numbers[i] <= 50:
            expected.append((row, 'number', 'lower_bound' if numbers[i] < 1 else 'upper_bound'))
        if ints[i] is None:
            expected.append((row, 'unconstrained', 'null_not_allowed'))
        if flags[i] is None:
            expected.append((row, 'flag', 'null_not_allowed'))
        elif not flags[i]:
            expected.append((row, 'flag', 'not_equal'))
    for cap in (0, 1, 17, 10000):
        report = Row.compile().validate_many(table, max_errors=cap)
        assert report.error_count == len(expected)
        assert [(e.row, e.field, e.code) for e in report.errors] == expected[:cap]


@pytest.mark.parametrize("stream", [False, True], ids=["c-array", "c-stream"])
@pytest.mark.parametrize("cap", [0, 1, 100, 10_000])
def test_sparse_float_nulls_count_tail_after_prefix_is_full(stream, cap):
    from licanius import Range

    class Sparse(ValidationModel):
        required: Annotated[Float64, Range(1, 8)]
        optional: Annotated[Float64, Range(1, 8)] | None

    def float_values(index):
        if index % 32 == 1:
            return None
        if index % 53 == 0:
            return float("nan")
        return 0.0 if index % 32 == 0 else 3.0

    columns = (
        [float_values(index) for index in range(4099)],
        [float_values(index + 13) for index in range(4099)],
    )
    names = ("required", "optional")
    offset = 63
    batch = pa.record_batch(
        [pa.array(values, pa.float64()) for values in columns], names=names
    ).slice(offset)
    expected = []
    for row, pair in enumerate(zip(*(values[offset:] for values in columns))):
        for field, value in enumerate(pair):
            if value is None:
                if field == 0:
                    expected.append((row, names[field], "null_not_allowed"))
            elif not math.isfinite(value):
                expected.append((row, names[field], "non_finite"))
            elif value < 1:
                expected.append((row, names[field], "lower_bound"))

    class ArrayOnly:
        def __arrow_c_array__(self):
            return batch.__arrow_c_array__()

    if stream:
        source = pa.RecordBatchReader.from_batches(
            batch.schema, [batch.slice(0, 1057), batch.slice(1057), batch.slice(batch.num_rows)]
        )
    else:
        source = ArrayOnly()
    report = Sparse.compile().validate_many(source, max_errors=cap)
    assert report.rows_examined == batch.num_rows
    assert report.error_count == len(expected)
    assert report.truncated == (len(expected) > cap)
    assert [(e.row, e.field, e.code) for e in report.errors] == expected[:cap]


@pytest.mark.parametrize("span", [31, 1024, 1025])
@pytest.mark.parametrize("cap", [0, 100])
@pytest.mark.parametrize("tail", [3, 0], ids=["valid", "late-failure"])
def test_nullable_spans_with_few_or_no_failures(span, cap, tail):
    from licanius import Range

    class Sparse(ValidationModel):
        value: Annotated[UInt8, Range(1, 8)] | None

    values = ([None] + [3] * span) * (4096 // (span + 1) + 1)
    values[-1] = tail
    batch = pa.record_batch([pa.array(values, pa.uint8())], names=["value"])
    expected = [(len(values) - 1, "value", "lower_bound")] if tail == 0 else []

    report = Sparse.compile().validate_many(batch, max_errors=cap)
    assert report.rows_examined == len(values)
    assert report.error_count == len(expected)
    assert report.truncated == (len(expected) > cap)
    assert [(e.row, e.field, e.code) for e in report.errors] == expected[:cap]


@pytest.mark.parametrize('offset', [0, 1, 63])
@pytest.mark.parametrize('reverse', [False, True])
def test_alternating_valid_word_count_preserves_null_and_value_precedence(offset, reverse):
    from licanius import Range

    class Alternating(ValidationModel):
        required: Annotated[UInt8, Range(1, 10)]
        nullable: Annotated[Float64, Range(0.0, 1.0)] | None
        composite: Annotated[Int16, Range(-5, 5), MultipleOf(2)]

    n = 321
    valid = lambda i: bool(i % 2) != reverse
    rows = [{'required': (i % 12) if valid(i) else None,
             'nullable': (float('nan') if i % 5 == 0 else i % 3 / 2) if valid(i) else None,
             'composite': (i % 13 - 6) if valid(i) else None} for i in range(n)]
    source = pa.table({name: pa.array([row[name] for row in rows], type=dtype) for name, dtype in
                       [('required', pa.uint8()), ('nullable', pa.float64()), ('composite', pa.int16())]}).slice(offset)
    schema = Alternating.compile()
    reference = schema.validate_rows(rows[offset:], max_errors=10000)
    for cap in (0, 1, 17, 10000):
        report = schema.validate_many(source, max_errors=cap)
        assert report.error_count == reference.error_count
        assert report.errors == reference.errors[:cap]


def test_matching_schema_fast_path_keeps_extension_rejection_and_budget():
    names = [f'f{i}' for i in range(24)]
    model = type('WideArrow', (ValidationModel,), {'__annotations__': dict.fromkeys(names, UInt64)})
    schema = model.compile()
    source = pa.table({name: pa.array([1], type=pa.uint64()) for name in names})
    estimate = schema.estimate_workspace(max_errors=3)
    assert schema.validate_many(source, max_errors=3, memory_budget=estimate.required_bytes).valid
    assert schema.check_schema(source.schema).valid
    extended = source.schema.set(4, pa.field(names[4], pa.uint64(), metadata={b'ARROW:extension:name': b'test.extension'}))
    report = schema.check_schema(extended)
    assert not report.valid and report.issue_count == 1
    assert report.issues[0].code == 'physical_type'


def test_metadata_budget_and_producer_errors_are_distinct():
    from licanius import MemoryBudgetError, ProducerError, UnsupportedInputError

    class One(ValidationModel):
        value: UInt8

    schema = One.compile()
    actual = pa.schema([("value", pa.uint8())])

    class Metadata:
        calls = 0
        def __arrow_c_schema__(self):
            self.calls += 1
            return actual.__arrow_c_schema__()

    metadata = Metadata()
    expected = schema.check_schema(metadata, max_errors=2).managed_bytes
    with pytest.raises(MemoryBudgetError) as error:
        schema.check_schema(metadata, max_errors=2, memory_budget=expected - 1)
    assert metadata.calls == 1 and error.value.required_bytes == expected
    assert schema.check_schema(metadata, max_errors=2, memory_budget=expected).valid
    with pytest.raises(UnsupportedInputError):
        schema.check_schema(object())

    class FailedMetadata:
        def __arrow_c_schema__(self):
            raise RuntimeError("metadata producer failed")
    with pytest.raises(ProducerError) as error:
        schema.check_schema(FailedMetadata())
    assert isinstance(error.value.__cause__, RuntimeError)


def test_arrow_protocol_lookup_failure_does_not_fall_back():
    from licanius import ProducerError

    class One(ValidationModel):
        value: UInt8

    batch = pa.record_batch([pa.array([1], type=pa.uint8())], names=["value"])
    class Both:
        array_calls = 0
        @property
        def __arrow_c_stream__(self):
            raise RuntimeError("stream lookup failed")
        def __arrow_c_array__(self):
            self.array_calls += 1
            return batch.__arrow_c_array__()
    class MissingInsideDescriptor(Both):
        @property
        def __arrow_c_stream__(self):
            raise AttributeError("declared stream lookup failed")
    class Interrupted(Both):
        @property
        def __arrow_c_stream__(self):
            raise KeyboardInterrupt()
    source = Both()
    with pytest.raises(ProducerError) as error:
        One.compile().validate_many(source)
    assert isinstance(error.value.__cause__, RuntimeError) and source.array_calls == 0
    source = MissingInsideDescriptor()
    with pytest.raises(ProducerError) as error:
        One.compile().validate_many(source)
    assert isinstance(error.value.__cause__, AttributeError) and source.array_calls == 0
    source = Interrupted()
    with pytest.raises(KeyboardInterrupt):
        One.compile().validate_many(source)
    assert source.array_calls == 0


@pytest.mark.parametrize("truncated", [False, True])
def test_native_producer_error_text_and_cause_are_bounded(truncated):
    from licanius import ProducerError

    class One(ValidationModel):
        value: UInt8

    batch = pa.record_batch([pa.array([1], type=pa.uint8())], names=["value"])
    short_detail = "producer detail"
    tail = "end of producer detail"
    detail = short_detail + " " + "雪" * 20_000 + tail if truncated else short_detail

    def batches():
        yield batch
        raise RuntimeError(detail)

    reader = pa.RecordBatchReader.from_batches(batch.schema, batches())
    with pytest.raises(ProducerError) as error:
        One.compile().validate_many(reader)
    cause = error.value.__cause__
    assert cause is not None
    message = str(error.value)
    assert message == str(cause)
    assert len(message.encode("utf-8")) <= 1024
    assert "get next batch" in message
    assert short_detail in message
    assert message.endswith("…") == truncated
    assert tail not in "".join(traceback.format_exception(error.value))
