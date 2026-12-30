"""Encoded Arrow validation and large-prefix parity through the installed wheel."""

import licanius as lc
from collections import Counter
import itertools
import math
import os
import random
from typing import Annotated

import pytest

from licanius import (
    Bool,
    Alias,
    CountOverflowError,
    Eq,
    FailureCount,
    Float32,
    Float64,
    Gt,
    Le,
    Int8,
    Int16,
    Int32,
    Int64,
    MemoryBudgetError,
    Nullable,
    Range,
    SchemaError,
    SchemaMismatchError,
    UInt8,
    UInt16,
    UInt32,
    UInt64,
)
from licanius.arrow import Dictionary, RunEndEncoded, Model as ValidationModel

pa = pytest.importorskip("pyarrow")
REQUIRE_PARALLEL = os.environ.get("LICANIUS_TEST_REQUIRE_PARALLEL") == "1"

INTEGERS = (
    (Int8, pa.int8()), (Int16, pa.int16()), (Int32, pa.int32()), (Int64, pa.int64()),
    (UInt8, pa.uint8()), (UInt16, pa.uint16()), (UInt32, pa.uint32()), (UInt64, pa.uint64()),
)
SCALARS = (*INTEGERS, (Float32, pa.float32()), (Float64, pa.float64()), (Bool, pa.bool_()))


class ArrayOnly:
    def __init__(self, batch):
        self.batch = batch

    def __arrow_c_array__(self, requested_schema=None):
        assert requested_schema is None
        return self.batch.__arrow_c_array__()


def model(annotation):
    return type("EncodedModel", (ValidationModel,), {"__annotations__": {"value": annotation}})


def dictionary(keys, values, key_type=pa.int16(), value_type=pa.uint8(), *, ordered=False):
    return pa.DictionaryArray.from_arrays(
        pa.array(keys, type=key_type), pa.array(values, type=value_type), ordered=ordered,
    )


def runs(ends, values, end_type=pa.int32(), value_type=pa.uint8()):
    return pa.RunEndEncodedArray.from_arrays(pa.array(ends, type=end_type), pa.array(values, type=value_type))


def batch(values, name="value", *, arrow_nullable=True):
    return pa.RecordBatch.from_arrays([values], schema=pa.schema([pa.field(name, values.type, arrow_nullable)]))


@pytest.mark.parametrize("key_type,physical", INTEGERS)
@pytest.mark.parametrize("cap", [0, 1, 100, 5000])
def test_dense_dictionary_tail_counts_and_order(key_type, physical, cap):
    schema = model(Annotated[UInt8, Dictionary(key_type), Range(1, 3)]).compile()
    keys = [0, 1, 2] * 3001
    values = dictionary(keys, [2, None, 3], physical).slice(2, 8999)
    rows = [i for i, key in enumerate(keys[2:9001]) if key == 1]
    report = lc.arrow.read(batch(values)).validate(
        schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
    )
    assert report.error_count == len(rows)
    assert report.truncated == (len(rows) > cap)
    assert [e.row for e in report.errors] == rows[:cap]
    assert report.failure_summary == (FailureCount(0, "value", "null_not_allowed", len(rows)),)


def test_dictionary_tail_can_displace_later_rows_from_an_earlier_column():
    class TwoColumns(ValidationModel):
        first: Annotated[UInt8, Gt(0)]
        second: Annotated[UInt8, Dictionary(Int16), Gt(0)]

    source = pa.record_batch({
        "first": pa.array([1] * 700 + [0] * 4300, pa.uint8()),
        "second": dictionary([0, 1] * 2500, [0, 1]),
    })
    report = lc.arrow.read(source).validate(TwoColumns, options=lc.ValidationOptions(max_errors=200))
    assert report.error_count == 6800
    assert [(e.row, e.field) for e in report.errors] == [(2 * i, "second") for i in range(200)]


@pytest.mark.parametrize("value_type,arrow_type", SCALARS)
def test_all_scalar_values_in_both_encodings(value_type, arrow_type):
    first, second = (True, False) if value_type is Bool else (1, 3)
    cases = (
        (Dictionary(Int16), dictionary([0, 1, 0, None], [first, second], value_type=arrow_type)),
        (RunEndEncoded(Int32), runs([1, 2, 3, 4], [first, second, first, None], value_type=arrow_type)),
    )
    for marker, array in cases:
        schema = model(Annotated[value_type, marker, Eq(first), Nullable()]).compile()
        data = batch(array)
        assert lc.arrow.read(None).check_schema(schema, data.schema).valid
        report = lc.arrow.read(ArrayOnly(data)).validate(schema, options=lc.ValidationOptions(summarize=True))
        assert report.error_count == 1
        assert tuple((e.row, e.field_index, e.field, e.code) for e in report.errors) == (
            (1, 0, "value", "not_equal"),
        )
        assert report.failure_summary == (FailureCount(0, "value", "not_equal", 1),)


@pytest.mark.parametrize("key,key_type", INTEGERS)
def test_dictionary_widths_and_ordered_metadata(key, key_type):
    schema = model(Annotated[UInt8, Dictionary(key), Range(1, 3)]).compile()
    for ordered in (False, True):
        data = batch(dictionary([1, 0, None, 0], [1, 4, 5], key_type, ordered=ordered))
        assert lc.arrow.read(None).check_schema(schema, data.schema).valid
        report = lc.arrow.read(data).validate(schema)
        assert [(error.row, error.code) for error in report.errors] == [
            (0, "upper_bound"), (2, "null_not_allowed"),
        ]


@pytest.mark.parametrize("end,end_type", INTEGERS[1:4])
def test_run_end_widths_slices_and_empty_arrays(end, end_type):
    schema = model(Annotated[UInt8, RunEndEncoded(end), Range(2, 6)]).compile()
    source = runs([2, 5, 9, 12], [1, 3, 7, None], end_type)
    report = lc.arrow.read(batch(source.slice(1, 10))).validate(
        schema, options=lc.ValidationOptions(max_errors=6, summarize=True)
    )
    assert report.rows_examined == 10
    assert [(issue.row, issue.code) for issue in report.errors] == [
        (0, "lower_bound"), (4, "upper_bound"), (5, "upper_bound"),
        (6, "upper_bound"), (7, "upper_bound"), (8, "null_not_allowed"),
    ]
    assert report.error_count == 7 and report.truncated
    for empty in (source.slice(12, 0), runs([], [], end_type)):
        assert lc.arrow.read(batch(empty)).validate(schema).rows_examined == 0


def test_dictionary_value_offsets_unused_values_and_empty_dictionary():
    schema = model(Annotated[UInt8, Dictionary(Int16), Range(1, 4)]).compile()
    values = pa.array([99, 0, 2, None, 89], type=pa.uint8()).slice(1, 4)
    keys = pa.array([0, 1, 1, 2, 0], type=pa.int16()).slice(1, 4)
    array = pa.DictionaryArray.from_arrays(keys, values)
    report = lc.arrow.read(batch(array)).validate(schema, options=lc.ValidationOptions(summarize=True))
    assert [(issue.row, issue.code) for issue in report.errors] == [
        (2, "null_not_allowed"), (3, "lower_bound"),
    ]
    assert lc.arrow.read(batch(dictionary([], []))).validate(schema).valid
    report = lc.arrow.read(batch(dictionary([None, None], []))).validate(schema)
    assert report.error_count == 2


@pytest.mark.parametrize("mostly_null", (False, True))
@pytest.mark.parametrize("cap", (0, 1, 100, 1025))
def test_dictionary_live_spans_preserve_sliced_prefix_and_summary(mostly_null, cap):
    schema = model(Annotated[UInt8, Dictionary(Int16), Range(1, 3)]).compile()
    values = [0, 2, None, 8]
    keys = [None if (i % 257 != 0) == mostly_null else i % 4 for i in range(2200)]
    # Both ends of the logical view are unaligned to validity-byte boundaries.
    start, length = 3, 2189
    array = dictionary(keys, values).slice(start, length)
    expected = []
    for row, key in enumerate(keys[start:start + length]):
        value = None if key is None else values[key]
        if value != 2:
            code = {None: "null_not_allowed", 0: "lower_bound", 8: "upper_bound"}[value]
            expected.append((row, 0, "value", code))
    counts = Counter(item[3] for item in expected)
    report = lc.arrow.read(ArrayOnly(batch(array))).validate(
        schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
    )
    assert report.error_count == len(expected)
    assert tuple((e.row, e.field_index, e.field, e.code) for e in report.errors) == tuple(expected[:cap])
    assert report.failure_summary == tuple(
        FailureCount(0, "value", code, count) for code, count in sorted(counts.items())
    )


@pytest.mark.parametrize("protocol", ("array", "stream"))
@pytest.mark.parametrize("value_null", (False, True))
@pytest.mark.parametrize("combined_rule", (False, True))
def test_large_float_dictionary_preserves_range_codes(protocol, value_null, combined_rule):
    rules = [Gt(0), Le(1)]
    if combined_rule:
        rules.append(Eq(0.5))
    schema = model(Annotated[Float64, Dictionary(Int16), *rules]).compile()

    choices = (
        -math.inf, -1.0, -0.0, 0.0, math.nextafter(0, math.inf), 0.5, 1.0,
        math.nextafter(1, math.inf), math.inf, math.nan,
    )
    values = [choices[i % len(choices)] for i in range(179)]
    if value_null:
        values[-1] = None
    keys = [None if i % 257 == 0 else i % len(values) for i in range(2210)]
    start, length = 3, 2200
    dictionary_values = pa.array([0.125, 0.25, *values], type=pa.float64()).slice(2)
    encoded = pa.DictionaryArray.from_arrays(pa.array(keys, type=pa.int16()), dictionary_values)
    data = batch(encoded.slice(start, length))
    expected = []
    for row, key in enumerate(keys[start:start + length]):
        value = None if key is None else values[key]
        if value is None:
            code = "null_not_allowed"
        elif not math.isfinite(value):
            code = "non_finite"
        elif value <= 0:
            code = "lower_bound"
        elif value > 1:
            code = "upper_bound"
        elif combined_rule and value != 0.5:
            code = "not_equal"
        else:
            continue
        expected.append((row, 0, "value", code))
    counts = Counter(item[3] for item in expected)
    summary = tuple(FailureCount(0, "value", code, count) for code, count in sorted(counts.items()))

    for cap in (0, 1, 100, 1025):
        source = ArrayOnly(data) if protocol == "array" else pa.RecordBatchReader.from_batches(data.schema, [data])
        report = lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(max_errors=cap, summarize=True))
        assert report.rows_examined == length
        assert report.error_count == len(expected)
        assert tuple((e.row, e.field_index, e.field, e.code) for e in report.errors) == tuple(expected[:cap])
        assert report.failure_summary == summary
        assert report.truncated == (len(expected) > cap)


def test_sliced_struct_root_applies_parent_offset_to_encoded_children():
    class Root(ValidationModel):
        age: Annotated[UInt8, Dictionary(Int16), Range(1, 6)]
        score: Annotated[UInt8, RunEndEncoded(Int32), Range(1, 6)]

    data = pa.StructArray.from_arrays([
        dictionary([1, 0, 1, 0, 1], [5, 0]),
        runs([2, 4, 5], [0, 2, 9]),
    ], names=["age", "score"])
    report = lc.arrow.read(ArrayOnly(data.slice(1, 4))).validate(Root.compile())
    assert report.rows_examined == 4
    assert [(issue.row, issue.field_index, issue.code) for issue in report.errors] == [
        (0, 1, "lower_bound"), (1, 0, "lower_bound"),
        (3, 0, "lower_bound"), (3, 1, "upper_bound"),
    ]

class DictionarySubclass(Dictionary):
    pass


class ClaimsStorageEquality(type):
    def __eq__(self, other):
        return other is Dictionary


class UnsupportedMarker(metaclass=ClaimsStorageEquality):
    pass


@pytest.mark.parametrize("annotation", [
    Dictionary, RunEndEncoded,
    Annotated[UInt8, Dictionary(int)],
    Annotated[UInt8, Dictionary(Float32)],
    Annotated[UInt8, Dictionary(Dictionary(Int16))],
    Annotated[UInt8, RunEndEncoded(Int8)],
    Annotated[UInt8, RunEndEncoded(UInt32)],
    Annotated[UInt8, DictionarySubclass(Int16)],
    Annotated[UInt8, UnsupportedMarker()],
    Annotated[UInt8, Dictionary(Int16), Dictionary(Int16)],
    Annotated[UInt8, RunEndEncoded(Int16), Dictionary(Int16)],
])
def test_invalid_storage_declarations(annotation):
    with pytest.raises(SchemaError):
        model(annotation).compile()


def test_format_matches_width_value_and_encoding_without_fallback():
    schema = model(Annotated[UInt8, Dictionary(Int16)]).compile()
    examples = [
        (pa.array([1], type=pa.uint8()), "UInt8"),
        (dictionary([0], [1], pa.int32()), "Dictionary<Int32, UInt8>"),
        (dictionary([0], [1], value_type=pa.uint16()), "Dictionary<Int16, UInt16>"),
        (runs([1], [1]), "RunEndEncoded<Int32, UInt8>"),
    ]
    for array, actual in examples:
        data = batch(array)
        preflight = lc.arrow.read(None).check_schema(schema, data.schema)
        assert preflight.errors[0].expected_type == "Dictionary<Int16, UInt8>"
        assert preflight.errors[0].actual_type == actual
        with pytest.raises(SchemaMismatchError) as error:
            lc.arrow.read(data).validate(schema).raise_for_errors()
        assert (error.value.report.stage, error.value.report.error_count, error.value.report.errors) == (
            "metadata",
            preflight.error_count,
            preflight.errors,
        )
    assert not lc.arrow.read(None).check_schema(model(UInt8).compile(), batch(dictionary([0], [1])).schema).valid
    assert (
        not lc.arrow.read(None)
        .check_schema(model(Annotated[UInt8, RunEndEncoded(Int64)]).compile(), batch(runs([1], [1])).schema)
        .valid
    )
    stacked = pa.DictionaryArray.from_arrays(pa.array([0], type=pa.int16()), runs([1], [1]))
    assert not lc.arrow.read(None).check_schema(schema, batch(stacked).schema).valid


@pytest.mark.parametrize("layout,expected", (("nested", "List"), ("timestamp", "Timestamp")))
def test_readable_unsupported_columns_preserve_schema_diagnostics(layout, expected):
    if layout == "nested":
        data_type = pa.uint8()
        for _ in range(12):
            data_type = pa.list_(data_type)
    else:
        data_type = pa.timestamp("ns", tz="Z" * 2048)
    data = batch(pa.array([], type=data_type))
    schema = model(UInt8).compile()
    report = lc.arrow.read(None).check_schema(schema, data.schema)
    assert report.error_count == 1
    assert report.errors[0].code == "physical_type"
    assert report.errors[0].actual_type == expected
    for source in (ArrayOnly(data), as_stream(data)):
        with pytest.raises(SchemaMismatchError) as error:
            lc.arrow.read(source).validate(schema).raise_for_errors()
        assert (error.value.report.stage, error.value.report.error_count, error.value.report.errors) == (
            "metadata",
            report.error_count,
            report.errors,
        )


def test_encoded_arrow_storage_preserves_scalar_aliases():
    class Row(ValidationModel):
        value: Annotated[int, Range(2, 5), Dictionary(UInt64), Alias("Value")]
        score: Annotated[float, Nullable(), RunEndEncoded(Int32)]

    schema = Row.compile()
    data = pa.record_batch(
        [dictionary([0], [3], pa.uint64(), pa.int64()), runs([1], [None], value_type=pa.float64())],
        names=["Value", "score"],
    )
    assert lc.arrow.read(data).validate(schema).valid


@pytest.mark.parametrize("layout", ("flat", "null_key", "null_value", "null_run"))
@pytest.mark.parametrize("arrow_nullable", (False, True))
@pytest.mark.parametrize("declared_nullable", (False, True))
def test_arrow_nullability_flags_cannot_override_logical_nulls(layout, arrow_nullable, declared_nullable):
    if layout == "flat":
        marker, array = (), pa.array([1, None, None], type=pa.uint8())
    elif layout == "null_key":
        marker, array = (Dictionary(Int16),), dictionary([0, None, None], [1])
    elif layout == "null_value":
        marker, array = (Dictionary(Int16),), dictionary([0, 1, 1], [1, None])
    else:
        marker, array = (RunEndEncoded(Int32),), runs([1, 3], [1, None])
    metadata = (*marker, Nullable()) if declared_nullable else marker
    schema = model(Annotated[UInt8, *metadata] if metadata else UInt8).compile()
    data = batch(array, arrow_nullable=arrow_nullable)
    assert lc.arrow.read(None).check_schema(schema, data.schema).valid
    for source in (ArrayOnly(data), as_stream(data)):
        report = lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(max_errors=0, summarize=True))
        assert report.error_count == (0 if declared_nullable else 2)
        assert tuple((e.row, e.field_index, e.field, e.code) for e in report.errors) == ()
        assert report.failure_summary == (
            () if declared_nullable else (FailureCount(0, "value", "null_not_allowed", 2),)
        )
    report = lc.arrow.read(as_stream(data)).validate(schema, options=lc.ValidationOptions(max_errors=4, summarize=True))
    assert [issue.row for issue in report.errors] == ([] if declared_nullable else [1, 2])


def as_stream(data):
    return pa.RecordBatchReader.from_batches(data.schema, [data])


class Mixed(ValidationModel):
    number: Annotated[UInt64, Range(1, 4)]
    age: Annotated[UInt8, Range(2, 8), Dictionary(Int16)]
    score: Annotated[Float64, Range(-2.0, 4.0), RunEndEncoded(Int32), Nullable()]


def mixed_seeded_fixture():
    rng = random.Random(41237)
    all_values = []
    batches = []
    for delta, length in enumerate((77, 3051, 9, 4167)):
        ages = [4, 0, 9, None, 6] if delta % 2 else [None, 3, 9, 0, 4]
        keys = [rng.choice([None, *range(len(ages))]) for _ in range(length)]
        ids = [rng.choice([None, 0, 1, 2, 7]) for _ in range(length)]
        scores = [rng.choice([None, -4.0, 6.0, 0.0, float("inf"), float("nan")])
                  for _ in range((length + 6) // 7)]
        ends = [min(length, i * 7) for i in range(1, len(scores) + 1)]
        data = pa.record_batch(
            [pa.array(ids, type=pa.uint64()), dictionary(keys, ages),
             runs(ends, scores, value_type=pa.float64())],
            names=["number", "age", "score"],
        )
        start, stop = 1 + delta, length - 1
        batches.append(data.slice(start, stop - start))
        all_values.extend((ids[i], ages[keys[i]] if keys[i] is not None else None, scores[i // 7])
                          for i in range(start, stop))
    batches.insert(1, batches[0].slice(0, 0))
    return batches, all_values


@pytest.fixture(scope="module")
def mixed_oracle():
    batches, values = mixed_seeded_fixture()
    errors = []
    names = ("number", "age", "score")
    for row, record in enumerate(values):
        for field, value in enumerate(record):
            lo, hi = ((1, 4), (2, 8), (-2, 4))[field]
            if value is None and field == 2:
                continue
            if value is None:
                code = "null_not_allowed"
            elif not math.isfinite(value):
                code = "non_finite"
            elif value < lo:
                code = "lower_bound"
            elif value > hi:
                code = "upper_bound"
            else:
                continue
            errors.append((row, field, names[field], code))
    counts = Counter((item[1], item[3]) for item in errors)
    groups = tuple(FailureCount(i, names[i], code, count) for (i, code), count in sorted(counts.items()))
    return batches, len(values), errors, groups


@pytest.mark.parametrize("workers", (1, 2, 4, 8))
@pytest.mark.parametrize("cap", (0, 1, 100, 4096, 50_000))
def test_mixed_chunked_oracle_counts_and_prefix(mixed_oracle, workers, cap):
    batches, rows, errors, groups = mixed_oracle
    schema = Mixed.compile()
    source = pa.RecordBatchReader.from_batches(batches[0].schema, batches)
    report = lc.arrow.read(source, workers=workers).validate(
        schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
    )
    assert report.rows_examined == rows
    assert report.error_count == len(errors)
    assert tuple((e.row, e.field_index, e.field, e.code) for e in report.errors) == tuple(errors[:cap])
    assert report.truncated == (len(errors) > cap)
    assert report.failure_summary == groups


def test_repeated_arrow_issues_keep_bounded_source_names():
    source_name = "列" * 120

    class Model(ValidationModel):
        value: Annotated[UInt8, Alias(source_name), Range(1, 4)]

    data = batch(pa.array([0, 0, 0], type=pa.uint8()), name=source_name)
    report = lc.arrow.read(data).validate(Model.compile(), options=lc.ValidationOptions(summarize=True))
    display = "value"  # 0.13 names fields by their Python name
    assert tuple((e.row, e.field_index, e.field, e.code) for e in report.errors) == tuple(
        (i, 0, display, "lower_bound") for i in range(3)
    )
    assert report.failure_summary == (FailureCount(0, display, "lower_bound", 3),)


@pytest.mark.parametrize("failure_start", (0, 4096))
def test_dense_flat_prefix_and_window_fallback(failure_start):
    class Flat(ValidationModel):
        number: Annotated[UInt64, Range(1, 4)]
        age: Annotated[UInt8, Range(1, 4)]
        score: Annotated[Float64, Range(1.0, 4.0)]

    rows, cap = 10_000, 1025
    good = [2] * failure_start
    failed = rows - failure_start
    data = pa.record_batch([
        pa.array(good + [0] * failed, type=pa.uint64()),
        pa.array(good + [8] * failed, type=pa.uint8()),
        pa.array(good + [None] * failed, type=pa.float64()),
    ], names=["number", "age", "score"])
    report = lc.arrow.read(data).validate(Flat.compile(), options=lc.ValidationOptions(max_errors=cap, summarize=True))
    fields = (("number", "lower_bound"), ("age", "upper_bound"), ("score", "null_not_allowed"))
    assert report.error_count == 3 * failed and report.truncated
    assert tuple((e.row, e.field_index, e.field, e.code) for e in report.errors) == tuple(
        (failure_start + position // 3, position % 3, *fields[position % 3])
        for position in range(cap)
    )
    assert report.failure_summary == tuple(
        FailureCount(index, name, code, failed) for index, (name, code) in enumerate(fields)
    )


@pytest.mark.parametrize("workers", (1, 4, 8))
def test_large_cap_exact_budget_and_million_row_prefix(workers):
    schema = Mixed.compile()
    rows, cap = 1_000_000, 100_000
    encoded = pa.record_batch([
        pa.repeat(pa.scalar(0, type=pa.uint64()), rows),
        pa.DictionaryArray.from_arrays(pa.repeat(pa.scalar(0, type=pa.int16()), rows), pa.array([0], type=pa.uint8())),
        runs([rows], [8.0], value_type=pa.float64()),
    ], names=["number", "age", "score"])
    estimate = lc.arrow.read(None, workers=workers).estimate_workspace(
        schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
    )
    report = lc.arrow.read(encoded, workers=workers).validate(
        schema,
        options=lc.ValidationOptions(
            max_errors=cap, summarize=True, max_workspace_bytes=estimate.required_bytes
        ),
    )
    assert report.error_count == 3 * rows and report.truncated
    assert report.failure_summary == (
        FailureCount(0, "number", "lower_bound", rows), FailureCount(1, "age", "lower_bound", rows),
        FailureCount(2, "score", "upper_bound", rows),
    )
    names = ("number", "age", "score")
    assert len(report.errors) == cap
    for position, issue in enumerate(report.errors):
        row, field = divmod(position, 3)
        assert (issue.row, issue.field_index, issue.field, issue.code) == (
            row,
            field,
            names[field],
            "upper_bound" if field == 2 else "lower_bound",
        )
    assert (
        report.workspace.managed_bytes
        == estimate.required_bytes
        == sum(dict(report.workspace.categories).values())
    )
    capacity = dict(report.workspace.categories)
    assert capacity["sample_records"] == cap * 16
    assert capacity["report_fill"] > 0 and capacity["dictionary_cache"] > 0
    if workers > 1 and REQUIRE_PARALLEL:
        assert report.execution.effective_workers > 1

    short = encoded.slice(0, 100)
    cap = 1_000_000
    estimate = lc.arrow.read(None, workers=workers).estimate_workspace(
        schema, options=lc.ValidationOptions(max_errors=cap)
    )
    assert estimate.required_bytes < 64 * 1024**2

    class Unavailable:
        @property
        def __arrow_c_array__(self):
            pytest.fail("the producer must remain untouched after budget failure")

    with pytest.raises(MemoryBudgetError) as error:
        lc.arrow.read(Unavailable(), workers=workers).validate(
            schema,
            options=lc.ValidationOptions(max_errors=cap, max_workspace_bytes=estimate.required_bytes - 1),
        )
    assert error.value.required_bytes == estimate.required_bytes
    report = lc.arrow.read(short, workers=workers).validate(
        schema, options=lc.ValidationOptions(max_errors=cap, max_workspace_bytes=estimate.required_bytes)
    )
    assert len(report.errors) == report.error_count == 300 and not report.truncated
    assert report.workspace.managed_bytes == estimate.required_bytes


@pytest.mark.parametrize("workers", (1, 4))
def test_large_cap_skips_clean_fields_per_partition_and_batch(workers):
    class Sparse(ValidationModel):
        first: Annotated[UInt64, Range(1, 4)]
        middle: Annotated[UInt64, Range(1, 4)]
        last: Annotated[UInt64, Range(1, 4)]

    n = 400_000
    good = pa.repeat(pa.scalar(2, type=pa.uint64()), n)
    early = pa.concat_arrays([pa.array([0], type=pa.uint64()), good.slice(1)])
    late = pa.concat_arrays([good.slice(1), pa.array([7], type=pa.uint64())])
    names = ("first", "middle", "last")
    first = pa.record_batch([early, good, late], names=names)
    second = pa.record_batch([good, early, good], names=names)
    cases = ((0, 0, "first", "lower_bound"),
             (n - 1, 2, "last", "upper_bound"),
             (n, 1, "middle", "lower_bound"))
    for cap in (1024, 1025, 4096):
        data = pa.RecordBatchReader.from_batches(first.schema, [first, second])
        report = lc.arrow.read(data, workers=workers).validate(
            Sparse.compile(), options=lc.ValidationOptions(max_errors=cap)
        )
        assert report.error_count == len(cases)
        assert tuple((e.row, e.field_index, e.field, e.code) for e in report.errors) == cases
        assert not report.truncated
        if workers > 1 and REQUIRE_PARALLEL:
            assert report.execution.effective_workers > 1


@pytest.mark.parametrize("summarize", (False, True))
def test_large_prefix_skips_flat_tiles_and_keeps_ordered_primary_codes(summarize):
    class Sparse(ValidationModel):
        number: Annotated[UInt64, Range(1, 4)]
        flag: Annotated[Bool, Eq(True)]
        score: Annotated[Float64, Range(-2.0, 2.0)]

    rows = 170_000
    numbers = [2] * rows
    flags = [True] * rows
    scores = [1.0] * rows
    numbers[75_000] = 0
    flags[75_000] = None
    flags[150_000] = False
    scores[75_000] = float("nan")
    scores[75_001] = 3.0
    numbers[-1] = 7
    data = pa.record_batch(
        [pa.array(numbers, type=pa.uint64()), pa.array(flags), pa.array(scores)],
        names=["number", "flag", "score"],
    )
    report = lc.arrow.read(data).validate(
        Sparse.compile(), options=lc.ValidationOptions(max_errors=1025, summarize=summarize)
    )
    assert tuple((e.row, e.field_index, e.field, e.code) for e in report.errors) == (
        (75_000, 0, "number", "lower_bound"),
        (75_000, 1, "flag", "null_not_allowed"),
        (75_000, 2, "score", "non_finite"),
        (75_001, 2, "score", "upper_bound"),
        (150_000, 1, "flag", "not_equal"),
        (rows - 1, 0, "number", "upper_bound"),
    )
    assert report.error_count == 6
    assert not report.truncated
    if summarize:
        assert {group.code for group in report.failure_summary} == {
            "lower_bound", "upper_bound", "null_not_allowed", "not_equal", "non_finite",
        }
        assert sum(group.count for group in report.failure_summary) == 6


def test_large_cap_structural_report_keeps_exact_count_and_detail():
    schema = model(Annotated[UInt8, Dictionary(Int16)]).compile()
    cap = 1_000_000
    wrong = batch(dictionary([0], [1], pa.int32()))
    estimate = lc.arrow.read(None).estimate_workspace(schema, options=lc.ValidationOptions(max_errors=cap))
    with pytest.raises(MemoryBudgetError) as error:
        lc.arrow.read(wrong).validate(
            schema, options=lc.ValidationOptions(max_errors=cap, max_workspace_bytes=estimate.required_bytes)
        )
    with pytest.raises(SchemaMismatchError) as mismatch:
        lc.arrow.read(wrong).validate(
            schema, options=lc.ValidationOptions(max_errors=cap, max_workspace_bytes=error.value.required_bytes)
        ).raise_for_errors()
    assert mismatch.value.report.error_count == len(mismatch.value.report.errors) == 1
    assert not mismatch.value.report.truncated


def test_run_counts_check_exact_overflow_without_expansion():
    class Huge(ValidationModel):
        a: Annotated[UInt8, RunEndEncoded(Int64), Eq(1)]
        b: Annotated[UInt8, RunEndEncoded(Int64), Eq(1)]
        c: Annotated[UInt8, RunEndEncoded(Int64), Eq(1)]

    rows = (1 << 63) - 1
    constant = runs([rows], [1], pa.int64())
    bad = runs([rows], [0], pa.int64())
    data = pa.record_batch([bad, constant, constant], names=["a", "b", "c"])
    report = lc.arrow.read(data).validate(Huge.compile(), options=lc.ValidationOptions(max_errors=2, summarize=True))
    assert report.rows_examined == report.error_count == rows
    assert report.failure_summary == (FailureCount(0, "a", "not_equal", rows),)
    data = pa.record_batch([bad, bad, bad], names=["a", "b", "c"])
    with pytest.raises(CountOverflowError, match="error count overflow"):
        lc.arrow.read(data, workers=8).validate(Huge.compile(), options=lc.ValidationOptions(max_errors=0))
    data = pa.record_batch([constant] * 3, names=["a", "b", "c"])
    stream = pa.RecordBatchReader.from_batches(data.schema, itertools.repeat(data, 3))
    with pytest.raises(CountOverflowError, match="row count overflow"):
        lc.arrow.read(stream).validate(Huge.compile(), options=lc.ValidationOptions(max_errors=0))
