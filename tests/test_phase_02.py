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


def test_row_workspace_modes_match_reserved_capacity_and_preflight_before_iteration():
    from licanius import MemoryBudgetError

    class Row(ValidationModel):
        count: UInt8
        ratio: Float64

    schema = Row.compile()
    valid = {"count": 3, "ratio": 0.5}

    class Source:
        called = False

        def __iter__(self):
            self.called = True
            yield valid

    source = Source()
    for mode in ("rows", "rows_coerce"):
        estimate = schema.estimate_workspace(max_errors=2, mode=mode)
        assert sum(size for _, size in estimate.categories) == estimate.required_bytes
        with pytest.raises(MemoryBudgetError) as error:
            schema.validate_rows(
                source,
                max_errors=2,
                memory_budget=estimate.required_bytes - 1,
                coerce=mode == "rows_coerce",
            )
        assert error.value.required_bytes == estimate.required_bytes
        assert not source.called

    strict_estimate = schema.estimate_workspace(max_errors=2, mode="rows")
    report = schema.validate_rows(
        iter([valid]), max_errors=2, memory_budget=strict_estimate.required_bytes
    )
    assert report.valid and report.managed_bytes == strict_estimate.required_bytes

    output_estimate = schema.estimate_workspace(max_errors=2, mode="rows_output")
    with pytest.raises(MemoryBudgetError) as error:
        schema.coerce_rows(
            [valid], max_errors=2, memory_budget=output_estimate.required_bytes - 1
        )
    assert error.value.required_bytes == output_estimate.required_bytes
    report, output = schema.coerce_rows(
        [valid], max_errors=2, memory_budget=output_estimate.required_bytes
    )
    assert report.valid and output is not None
    assert report.managed_bytes == output_estimate.required_bytes


def test_mode_aware_estimates_validate_mode_and_ignore_row_count():
    from licanius import InvalidOptionError

    class Row(ValidationModel):
        value: UInt64

    schema = Row.compile()
    rows = schema.estimate_workspace(max_errors=1, mode="rows")
    output = schema.estimate_workspace(max_errors=1, mode="rows_output")
    assert rows.required_bytes < output.required_bytes
    assert schema.estimate_workspace(max_errors=1, mode="rows").required_bytes == rows.required_bytes
    with pytest.raises(InvalidOptionError):
        schema.estimate_workspace(mode="unknown")
    with pytest.raises(InvalidOptionError):
        schema.estimate_workspace(mode=type("Mode", (str,), {})("rows"))


def test_row_shape_errors_have_schema_then_insertion_order_and_exact_key_policy():
    class Row(ValidationModel):
        first: int
        second: int | None

    schema = Row.compile()
    report = schema.validate_row({"extra-b": 0, "extra-a": 0})
    assert [(issue.field, issue.code) for issue in report.errors] == [
        ("first", "missing_field"),
        ("second", "missing_field"),
        ("extra-b", "extra_field"),
        ("extra-a", "extra_field"),
    ]

    class StringKey(str):
        calls = 0

        def __hash__(self):
            type(self).calls += 1
            return super().__hash__()

        def __eq__(self, other):
            type(self).calls += 1
            return super().__eq__(other)

        def __str__(self):
            type(self).calls += 1
            raise AssertionError("must not call __str__")

        def __repr__(self):
            type(self).calls += 1
            raise AssertionError("must not call __repr__")

    key = StringKey("first")
    malformed = {key: 1, "second": 2}
    StringKey.calls = 0
    report = schema.validate_row(malformed)
    assert [(issue.field, issue.code) for issue in report.errors] == [
        ("first", "missing_field"),
        (None, "invalid_key"),
    ]
    assert StringKey.calls == 0


def test_top_level_mapping_and_text_subclasses_are_rejected_without_iteration():
    from licanius import UnsupportedInputError

    class Row(ValidationModel):
        value: int

    class MappingSource(dict):
        iterated = False

        def __iter__(self):
            self.iterated = True
            raise AssertionError("top-level mappings are not row iterables")

    class TextSource(str):
        pass

    class BytesSource(bytes):
        pass

    for source in (MappingSource(value=1), TextSource("text"), BytesSource(b"text")):
        with pytest.raises(UnsupportedInputError):
            Row.compile().validate_rows(source)
    source = MappingSource(value=1)
    with pytest.raises(UnsupportedInputError):
        Row.compile().validate_rows(source)
    assert not source.iterated

    report = Row.compile().validate_row([{"value": 1}])
    assert not report.valid and report.rows_examined == 1
    assert [(issue.field, issue.code) for issue in report.errors] == [(None, "invalid_row")]


def test_max_rows_probes_once_and_probe_exception_takes_precedence():
    from licanius import ProducerError

    class Row(ValidationModel):
        value: int

    class Counting:
        def __init__(self, fail_on_probe=False):
            self.pulls = 0
            self.fail_on_probe = fail_on_probe

        def __iter__(self):
            return self

        def __next__(self):
            self.pulls += 1
            if self.pulls == 1:
                return {"value": 1}
            if self.fail_on_probe:
                raise LookupError("probe source detail")
            if self.pulls == 2:
                return {"value": "must not be validated"}
            raise AssertionError("iterator was drained")

    source = Counting()
    with pytest.raises(LimitExceededError):
        Row.compile().validate_rows(source, max_rows=1)
    assert source.pulls == 2

    source = Counting(fail_on_probe=True)
    with pytest.raises(ProducerError) as error:
        Row.compile().validate_rows(source, max_rows=1)
    assert source.pulls == 2
    assert isinstance(error.value.__cause__, LookupError)
    assert str(error.value.__cause__) == "probe source detail"


def test_coercion_token_boundaries_and_float_underflow_bits():
    import math

    class Row(ValidationModel):
        count: UInt64
        ratio: Float64

    schema = Row.compile()
    for token, expected_sign in (("0" * 126 + "1", -1.0), ("0" * 127 + "1", 1.0)):
        text = "-1e-9999" if expected_sign < 0 else "1e-9999"
        report, output = schema.coerce_rows([{"count": token, "ratio": text}])
        assert report.valid and output is not None
        assert output[0]["count"] == 1
        assert math.copysign(1.0, output[0]["ratio"]) == expected_sign

    too_long = schema.validate_rows([{"count": "0" * 128 + "1", "ratio": "0"}], coerce=True)
    assert [issue.code for issue in too_long.errors] == ["invalid_token"]
    unicode_digit = schema.validate_rows([{"count": "١", "ratio": "0"}], coerce=True)
    assert [issue.code for issue in unicode_digit.errors] == ["invalid_token"]


def test_wide_ordered_row_fast_path_and_reordered_lookup_match():
    class Wide(ValidationModel):
        a: int
        b: int
        c: int
        d: int
        e: int
        f: int
        g: int
        h: int
        i: int

    schema = Wide.compile()
    ordered = {name: index for index, name in enumerate("abcdefghi", start=1)}
    reordered = {name: index for name, index in reversed(list(ordered.items()))}
    assert schema.validate_row(ordered).valid
    assert schema.validate_row(reordered).valid
    invalid = {**reordered, "extra": 1}
    report = schema.validate_row(invalid, max_errors=2)
    assert report.error_count == 1
    assert [(issue.row, issue.field, issue.code) for issue in report.errors] == [
        (0, "extra", "extra_field")
    ]


def test_schemas_with_more_than_sixteen_fields_validate_shuffled_rows():
    declarations = {f"field_{index}": UInt8 for index in range(17)}
    Wide = type(
        "Wide",
        (ValidationModel,),
        {"__module__": __name__, "__annotations__": declarations},
    )
    schema = Wide.compile()
    row = {name: index for index, name in enumerate(reversed(schema.fields))}
    assert schema.validate_row(row).valid
    assert schema.fields == tuple(declarations)


def test_python_rows_accept_every_fixed_width_boundary_and_reject_adjacent_values():
    import math
    import sys

    class Widths(ValidationModel):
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

    schema = Widths.compile()
    f32_max = float.fromhex("0x1.fffffep+127")
    lower = {
        "u8": 0, "u16": 0, "u32": 0, "u64": 0,
        "i8": -(1 << 7), "i16": -(1 << 15), "i32": -(1 << 31), "i64": -(1 << 63),
        "f32": -f32_max, "f64": -sys.float_info.max, "flag": False,
    }
    upper = {
        "u8": (1 << 8) - 1, "u16": (1 << 16) - 1,
        "u32": (1 << 32) - 1, "u64": (1 << 64) - 1,
        "i8": (1 << 7) - 1, "i16": (1 << 15) - 1,
        "i32": (1 << 31) - 1, "i64": (1 << 63) - 1,
        "f32": f32_max, "f64": sys.float_info.max, "flag": True,
    }
    assert schema.validate_rows([lower, upper]).valid

    invalid = {
        "u8": 1 << 8, "u16": 1 << 16, "u32": 1 << 32, "u64": 1 << 64,
        "i8": 1 << 7, "i16": 1 << 15, "i32": 1 << 31, "i64": 1 << 63,
        "f32": f32_max * 2.0, "f64": math.inf, "flag": 1,
    }
    report = schema.validate_row(invalid)
    assert [(issue.field, issue.code) for issue in report.errors] == [
        ("u8", "out_of_range"), ("u16", "out_of_range"),
        ("u32", "out_of_range"), ("u64", "out_of_range"),
        ("i8", "out_of_range"), ("i16", "out_of_range"),
        ("i32", "out_of_range"), ("i64", "out_of_range"),
        ("f32", "out_of_range"), ("f64", "non_finite"),
        ("flag", "type_mismatch"),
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
