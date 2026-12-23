"""Dependency-free Phase 0.2 row conformance tests."""

import licanius as lc
from typing import Annotated

import pytest

from licanius import (
    Bool, Eq, Float32, Float64, Int8, Int16, Int32, Int64, Le, LimitExceededError,
    MultipleOf, Ne, SchemaError, UInt8, UInt16, UInt32, UInt64, ValidationModel,
)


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

    report = lc.records.read_one({'value': 6}).validate(Ordered.compile())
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
    for coerce in (False, True):
        estimate = lc.records.read([]).estimate_workspace(
            schema, coerce=coerce, options=lc.ValidationOptions(max_errors=2)
        )
        assert sum(size for _, size in estimate.categories) == estimate.required_bytes
        with pytest.raises(MemoryBudgetError) as error:
            lc.records.read(source).validate(
                schema,
                coerce=coerce,
                options=lc.ValidationOptions(max_errors=2, max_workspace_bytes=estimate.required_bytes - 1),
            )
        assert error.value.required_bytes == estimate.required_bytes
        assert not source.called

    strict_estimate = lc.records.read([]).estimate_workspace(schema, options=lc.ValidationOptions(max_errors=2))
    report = lc.records.read(iter([valid])).validate(
        schema, options=lc.ValidationOptions(max_errors=2, max_workspace_bytes=strict_estimate.required_bytes)
    )
    assert report.valid and report.workspace.managed_bytes == strict_estimate.required_bytes

    output_estimate = lc.records.read([]).estimate_workspace(
        schema, operation="normalize", coerce=True, options=lc.ValidationOptions(max_errors=2)
    )
    with pytest.raises(MemoryBudgetError) as error:
        lc.records.read([valid]).normalize(
            schema,
            coerce=True,
            names="alias",
            options=lc.ValidationOptions(max_errors=2, max_workspace_bytes=output_estimate.required_bytes - 1),
        )
    assert error.value.required_bytes == output_estimate.required_bytes
    report, output = lc.records.read([valid]).normalize(
        schema,
        coerce=True,
        names="alias",
        options=lc.ValidationOptions(max_errors=2, max_workspace_bytes=output_estimate.required_bytes),
    )
    assert report.valid and output is not None
    assert report.workspace.managed_bytes == output_estimate.required_bytes


@pytest.mark.parametrize("second_type, value", [(int, 2), (str, "ok")])
def test_row_shape_errors_have_schema_then_insertion_order_and_exact_key_policy(second_type, value):
    class Row(ValidationModel):
        first: int
        second: second_type | None

    schema = Row.compile()
    report = lc.records.read_one({"extra-b": 0, "extra-a": 0}).validate(schema)
    assert [
        (issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in report.errors
    ] == [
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
    malformed = {key: 1, "second": value}
    StringKey.calls = 0
    report = lc.records.read_one(malformed).validate(schema)
    assert [
        (issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in report.errors
    ] == [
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
            lc.records.read(source).validate(Row.compile())
    source = MappingSource(value=1)
    with pytest.raises(UnsupportedInputError):
        lc.records.read(source).validate(Row.compile())
    assert not source.iterated

    report = lc.records.read_one([{'value': 1}]).validate(Row.compile())
    assert not report.valid and report.rows_examined == 1
    assert [
        (issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in report.errors
    ] == [(None, "invalid_row")]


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
        lc.records.read(source, max_rows=1).validate(Row.compile())
    assert source.pulls == 2

    source = Counting(fail_on_probe=True)
    with pytest.raises(ProducerError) as error:
        lc.records.read(source, max_rows=1).validate(Row.compile())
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
        report, output = lc.records.read([{'count': token, 'ratio': text}]).normalize(schema, coerce=True, names='alias')
        assert report.valid and output is not None
        assert output[0]["count"] == 1
        assert math.copysign(1.0, output[0]["ratio"]) == expected_sign

    too_long = lc.records.read([{'count': '0' * 128 + '1', 'ratio': '0'}]).validate(schema, coerce=True)
    assert [issue.code for issue in too_long.errors] == ["invalid_token"]
    unicode_digit = lc.records.read([{'count': '١', 'ratio': '0'}]).validate(schema, coerce=True)
    assert [issue.code for issue in unicode_digit.errors] == ["invalid_token"]


@pytest.mark.parametrize("normalize", [False, True])
def test_oversized_numeric_text_is_rejected_before_utf8_encoding(normalize):
    import sys

    class Row(ValidationModel):
        value: UInt64

    schema = Row.compile()
    token = chr(0xE9) * 4096
    original_size = sys.getsizeof(token)
    rows = [{"value": token}]
    if normalize:
        report, output = lc.records.read(rows).normalize(schema, coerce=True, names='alias')
        assert output is None
    else:
        report = lc.records.read(rows).validate(schema, coerce=True)

    assert [issue.code for issue in report.errors] == ["invalid_token"]
    assert sys.getsizeof(token) == original_size


@pytest.mark.parametrize("cap", [0, 1, 8])
def test_sparse_numeric_rows_replay_all_findings_in_field_order(cap):
    class Measurement(ValidationModel):
        count: Annotated[int, Le(10)]
        value: Annotated[float, Le(10.0)]

    valid = {"count": -1, "value": -1.0}
    rows = [valid] * 1030
    rows[17] = {"count": 1 << 63, "value": float("inf")}
    rows[1023] = {"count": True, "value": 11.0}
    rows[1024] = {"count": 11, "value": 1}
    expected = [
        (17, "count", "out_of_range"), (17, "value", "non_finite"),
        (1023, "count", "type_mismatch"), (1023, "value", "upper_bound"),
        (1024, "count", "upper_bound"), (1024, "value", "type_mismatch"),
    ]
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    report = lc.records.read(rows).validate(Measurement.compile(), options=options)
    assert report.rows_examined == len(rows)
    assert report.error_count == len(expected)
    assert report.truncated == (cap < len(expected))
    assert [(e.row, e.field, e.code) for e in report.errors] == expected[:cap]
    assert {(e.field, e.code, e.count) for e in report.failure_summary} == {
        (name, code, 1) for _, name, code in expected
    }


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
    assert lc.records.read_one(ordered).validate(schema).valid
    assert lc.records.read_one(reordered).validate(schema).valid
    invalid = {**reordered, "extra": 1}
    report = lc.records.read_one(invalid).validate(schema, options=lc.ValidationOptions(max_errors=2))
    assert report.error_count == 1
    assert [
        (issue.row, issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in report.errors
    ] == [(0, "extra", "extra_field")]


def test_schemas_with_more_than_sixteen_fields_validate_shuffled_rows():
    declarations = {f"field_{index}": UInt8 for index in range(17)}
    Wide = type(
        "Wide",
        (ValidationModel,),
        {"__module__": __name__, "__annotations__": declarations},
    )
    schema = Wide.compile()
    row = {name: index for index, name in enumerate(reversed(schema.fields))}
    assert lc.records.read_one(row).validate(schema).valid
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
    assert lc.records.read([lower, upper]).validate(schema).valid

    invalid = {
        "u8": 1 << 8, "u16": 1 << 16, "u32": 1 << 32, "u64": 1 << 64,
        "i8": 1 << 7, "i16": 1 << 15, "i32": 1 << 31, "i64": 1 << 63,
        "f32": f32_max * 2.0, "f64": math.inf, "flag": 1,
    }
    report = lc.records.read_one(invalid).validate(schema)
    assert [
        (issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in report.errors
    ] == [
        ("u8", "out_of_range"),
        ("u16", "out_of_range"),
        ("u32", "out_of_range"),
        ("u64", "out_of_range"),
        ("i8", "out_of_range"),
        ("i16", "out_of_range"),
        ("i32", "out_of_range"),
        ("i64", "out_of_range"),
        ("f32", "out_of_range"),
        ("f64", "non_finite"),
        ("flag", "type_mismatch"),
    ]


def test_one_row_matches_single_element_batch_for_all_modes_and_caps():
    from licanius import Alias, Ge
    class Row(ValidationModel):
        n: Annotated[UInt8, Alias("external"), Ge(1)]
        flag: Bool | None

    schema = Row.compile()
    for row in ({"external": 2, "flag": None}, {"flag": True},
                {"external": True, "flag": "0", "extra": 1}, [], {"external": "2", "flag": "true"}):
        for coerce in (False, True):
            for cap in (0, 1, 100):
                a = lc.records.read_one(row).validate(schema, coerce=coerce, options=lc.ValidationOptions(max_errors=cap))
                b = lc.records.read([row]).validate(schema, coerce=coerce, options=lc.ValidationOptions(max_errors=cap))
                assert a == b


def test_cache_does_not_keep_model_class_or_source_records_alive():
    import gc
    import weakref

    model = type("Dynamic", (ValidationModel,), {"__annotations__": {"n": int}})
    ref = weakref.ref(model)
    compiled = model.compile()
    assert model.compile() is compiled
    del model
    gc.collect()
    assert ref() is None
    assert lc.records.read_one({'n': 1}).validate(compiled).valid

    class BadValue:
        pass

    value = BadValue()
    value_ref = weakref.ref(value)
    record = {"n": value}
    report = lc.records.read_one(record).validate(compiled)
    del record, value
    gc.collect()
    assert value_ref() is None
    assert report.errors[0].code == "type_mismatch"


def test_row_limit_zero_exact_endless_and_producer_exceptions():
    class Row(ValidationModel):
        n: int

    schema = Row.compile()
    assert lc.records.read(iter(()), max_rows=0).validate(schema).rows_examined == 0
    assert lc.records.read(iter([{'n': 1}]), max_rows=1).validate(schema).valid
    pulls = []

    def endless():
        while True:
            pulls.append(len(pulls))
            yield {"n": 1}

    for limit in (0, 1, 3):
        pulls.clear()
        source = endless()
        with pytest.raises(LimitExceededError):
            lc.records.read(source, max_rows=limit).validate(schema)
        assert len(pulls) == limit + 1
        assert next(source) == {"n": 1}  # caller still owns the iterator
        source.close()


def test_coercion_source_target_matrix_matches_independent_python_oracle():
    import math
    import re
    import struct

    integer_text = re.compile(r"[+-]?[0-9]+", re.ASCII)
    float_text = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", re.ASCII)
    specs = [(t, bits, signed) for t, bits, signed in (
        (UInt8, 8, False), (UInt16, 16, False), (UInt32, 32, False), (UInt64, 64, False),
        (Int8, 8, True), (Int16, 16, True), (Int32, 32, True), (Int64, 64, True))]
    float32max = float.fromhex("0x1.fffffep+127")
    values = [
        None, False, True, -1, 0, 1, 2, 127, 128, 255, 256, 65535, 65536,
        -(1 << 63) - 1, -(1 << 63), (1 << 63) - 1, 1 << 63,
        (1 << 64) - 1, 1 << 64, (1 << 24) + 1, (1 << 53) + 1,
        -0.0, 0.0, 1.0, -1.0, 0.5, -0.5, 127.5, 255.5, 300.5, 0.1, float32max, float32max * 2,
        math.inf, -math.inf, math.nan, float.fromhex("0x0.0000000000001p-1022"),
        "0", "1", "-0", "+1", "001", "  -1  ", "0.5", ".5", "1.", "1e3", "1e9999",
        "-1e-9999", "1e-46", "-1e-46", "1e-50", "true", "FALSE", "TrUe", "+0", "null", "nan", "inf", "1_0", "0x1",
        "", " ", "1 2", "\u0661", "1\u00a0", "0" * 126 + "1", "0" * 127 + "1",
        "0" * 128 + "1", b"1", [], object(),
    ]

    def oracle(value, target, bits, signed):
        if value is None:
            return None, None
        original = type(value)
        integer = bits is not None
        if original is str:
            if len(value) > 128 or not value.isascii():
                return "invalid_token", None
            token = value.strip(" \t\n\r\v\f")
            if target is Bool:
                lower = token.lower()
                if lower in ("true", "1"):
                    return None, True
                if lower in ("false", "0"):
                    return None, False
                return "invalid_token", None
            if not (integer_text if integer else float_text).fullmatch(token):
                return "invalid_token", None
            value = int(token) if integer else float(token)
        elif original not in (int, float, bool):
            return "type_mismatch", None

        if target is Bool:
            if original is bool:
                return None, value
            if original is int:
                return (None, bool(value)) if value in (0, 1) else ("out_of_range", None)
            return "type_mismatch", None
        if original is bool:
            return "type_mismatch", None
        if type(value) is float and not math.isfinite(value):
            return "non_finite", None
        if integer:
            low = -(1 << (bits - 1)) if signed else 0
            high = (1 << (bits - int(signed))) - 1
            if value < low or value > high:
                return "out_of_range", None
            if type(value) is float and not value.is_integer():
                return "precision_loss", None
            return None, int(value)
        if type(value) is int and not -(1 << 63) <= value <= (1 << 64) - 1:
            return "out_of_range", None
        if target is Float32 and abs(value) > float32max:
            return "out_of_range", None
        widened = float(value)
        result = struct.unpack("=f", struct.pack("=f", widened))[0] if target is Float32 else widened
        if result != value:
            return "precision_loss", None
        return None, result

    for target, bits, signed in specs + [(Float32, None, True), (Float64, None, True), (Bool, None, False)]:
        model = type("Convert", (ValidationModel,), {"__annotations__": {"v": target | None}})
        schema = model.compile()
        for v in values:
            code, expected = oracle(v, target, bits, signed)
            report = lc.records.read_one({'v': v}).validate(schema, coerce=True)
            assert (report.errors[0].code if report.errors else None) == code, (target, v, report)
            source = [{"v": v}]
            output_report, output = lc.records.read(source).normalize(schema, coerce=True, names='alias')
            assert output_report.error_count == report.error_count
            if code:
                assert output is None
            else:
                actual = output[0]["v"]
                assert type(actual) is type(expected)
                if type(expected) is float:
                    assert struct.pack("=d", actual) == struct.pack("=d", expected)
                else:
                    assert actual == expected
                assert source[0]["v"] is v


@pytest.mark.parametrize("target,bits,signed", [
    (UInt8, 8, False), (UInt16, 16, False), (UInt32, 32, False), (UInt64, 64, False),
    (Int8, 8, True), (Int16, 16, True), (Int32, 32, True), (Int64, 64, True),
])
def test_all_integer_bounds_reject_empty_effective_domains(target, bits, signed):
    from licanius import Ge, Gt, Lt

    minimum = -(1 << (bits - 1)) if signed else 0
    maximum = (1 << (bits - int(signed))) - 1
    for rules in ((Gt(maximum),), (Lt(minimum),), (Gt(4), Lt(5)),
                  (Gt(4), Lt(6), Ne(5)), (Gt(4), Lt(6), MultipleOf(2)),
                  (Ge(maximum), Ne(maximum)), (Le(minimum), Ne(minimum))):
        model = type("Impossible", (ValidationModel,), {"__annotations__": {"v": Annotated[target, *rules]}})
        with pytest.raises(SchemaError):
            model.compile()

    model = type("Singleton", (ValidationModel,), {"__annotations__": {"v": Annotated[target, Gt(4), Lt(6), Eq(5)]}})
    compiled = model.compile()
    assert lc.records.read_one({'v': 5}).validate(compiled).valid
    assert not lc.records.read_one({'v': 4}).validate(compiled).valid


@pytest.mark.parametrize("rules", [
    (Le(0),), (Le(True),), (MultipleOf(True),),
])
def test_boolean_numeric_rules_fail_with_schema_error(rules):
    model = type("BadBool", (ValidationModel,), {"__annotations__": {"v": Annotated[Bool, *rules]}})
    with pytest.raises(SchemaError):
        model.compile()


def test_each_float32_endpoint_is_validated_before_intersection():
    from licanius import Ge, Range

    for rules in ((Ge(0.1), Ge(0.5)), (Ge(0.5), Ge(0.1)),
                  (Le(0.3), Le(0.25)), (Range(-1e100, 1.0), Ge(0.0))):
        model = type("BadFloat", (ValidationModel,), {"__annotations__": {"v": Annotated[Float32, *rules]}})
        with pytest.raises(SchemaError):
            model.compile()


@pytest.mark.parametrize("target,lo,hi", [(Float32, 0.5, float.fromhex('0x1.000004p-1')),
                                          (Float64, 0.5, float.fromhex('0x1.0000000000002p-1'))])
def test_float_singleton_selected_by_exclusive_bounds(target, lo, hi):
    from licanius import Gt, Lt

    only = float.fromhex('0x1.000002p-1') if target is Float32 else float.fromhex('0x1.0000000000001p-1')
    model = type("BadFloat", (ValidationModel,), {"__annotations__": {"v": Annotated[target, Gt(lo), Lt(hi), Ne(only)]}})
    with pytest.raises(SchemaError):
        model.compile()


def test_coercion_range_before_precision_and_exact_float32_underflow():
    import math

    class Unsigned(ValidationModel):
        value: UInt8

    for value, code in ((-0.5, "out_of_range"), (255.5, "out_of_range"),
                        (300.5, "out_of_range"), (0.5, "precision_loss")):
        report = lc.records.read_one({'value': value}).validate(Unsigned.compile(), coerce=True)
        assert report.errors[0].code == code

    class Float(ValidationModel):
        value: Float32

    for value in ("1e-46", "-1e-46", "1e-50", "-1e-50"):
        report, output = lc.records.read([{'value': value}]).normalize(Float.compile(), coerce=True, names='alias')
        assert not report.valid and output is None
        assert report.errors[0].code == "precision_loss"
    for value, sign in (("1e-9999", 1.0), ("-1e-9999", -1.0), ("-0", -1.0)):
        report, output = lc.records.read([{'value': value}]).normalize(Float.compile(), coerce=True, names='alias')
        assert report.valid and output is not None
        assert output[0]["value"] == 0.0 and math.copysign(1.0, output[0]["value"]) == sign


def test_iterator_initialization_distinguishes_unsupported_and_producer_failure():
    from licanius import ProducerError, UnsupportedInputError

    class Row(ValidationModel):
        value: UInt8

    class Failing:
        def __iter__(self):
            raise TypeError("iterator initialization failed")

    class Interrupted:
        def __iter__(self):
            raise KeyboardInterrupt()

    with pytest.raises(ProducerError) as error:
        lc.records.read(Failing()).validate(Row.compile())
    assert isinstance(error.value.__cause__, TypeError)
    with pytest.raises(UnsupportedInputError):
        lc.records.read(object()).validate(Row.compile())
    with pytest.raises(KeyboardInterrupt):
        lc.records.read(Interrupted()).validate(Row.compile())


@pytest.mark.parametrize("strict_first", [False, True])
def test_schema_cache_distinguishes_equal_models_and_clears_by_identity(strict_first):
    from licanius import Ge

    class ByName(type):
        def __eq__(cls, other):
            return isinstance(other, ByName) and cls.__name__ == other.__name__

        def __hash__(cls):
            return hash(cls.__name__)

    loose = ByName("Event", (ValidationModel,), {"__annotations__": {"id": UInt64}})
    strict = ByName("Event", (ValidationModel,), {"__annotations__": {"id": Annotated[UInt64, Ge(10)]}})
    assert loose is not strict and loose == strict
    for model in (strict, loose) if strict_first else (loose, strict):
        model.compile()

    loose_schema = loose.compile()
    strict_schema = strict.compile()
    assert loose_schema is not strict_schema
    assert lc.records.read_one({'id': 1}).validate(loose_schema).valid
    assert lc.records.read_one({'id': 1}).validate(strict_schema).errors[0].code == "lower_bound"
    strict.clear_schema_cache()
    assert loose.compile() is loose_schema
    assert strict.compile() is not strict_schema


def test_schema_cache_does_not_hash_the_model():
    class Unhashable(type):
        __hash__ = None

    class Event(ValidationModel, metaclass=Unhashable):
        id: UInt64

    assert Event.compile() is Event.compile()


def test_unknown_unicode_key_keeps_bounded_report_and_exact_matching():
    from licanius import Alias

    class Row(ValidationModel):
        value: Annotated[UInt8, Alias("温度")]

    schema = Row.compile()
    actual = "".join(["温", "度"])
    assert lc.records.read_one({actual: 1}).validate(schema).valid
    extra = "雪" * 300
    estimate = lc.records.read([]).estimate_workspace(schema, options=lc.ValidationOptions(max_errors=1))
    report = lc.records.read_one({actual: 1, extra: 2}).validate(
        schema, options=lc.ValidationOptions(max_errors=1, max_workspace_bytes=estimate.required_bytes)
    )
    assert report.error_count == 1 and report.workspace.managed_bytes == estimate.required_bytes
    assert report.errors[0].code == "extra_field"
    assert report.errors[0].source_name.endswith("…")
    assert len(report.errors[0].source_name.encode("utf-8")) <= 256


@pytest.mark.parametrize("cap", [0, 1, 100, 1100])
@pytest.mark.parametrize("coerce", [False, True])
def test_grouped_row_counts_cover_uncapped_primary_issues_and_output(cap, coerce):
    from licanius import Alias, FailureCount, Ge, UInt8, ValidationModel

    class SummaryModel(ValidationModel):
        level: Annotated[UInt8, Alias("long_" + "🧪" * 85), Ge(10)]
        live: bool

    name = "long_" + "🧪" * 85
    rows = [
        {name: "12", "live": "true"},
        {name: "0", "live": None, "extra": 1, 9: True},
        {"live": False, "other": 1},
        object(),
        {name: 300, "live": True},
    ]
    model = SummaryModel.compile()
    report = lc.records.read(iter(rows)).validate(
        model, coerce=coerce, options=lc.ValidationOptions(max_errors=cap, summarize=True)
    )
    rendered = "level"  # Summaries name fields by their Python name in 0.13.
    expected = (
        ((FailureCount(0, rendered, "lower_bound", 1),) if coerce else ())
        + (FailureCount(0, rendered, "missing_field", 1), FailureCount(0, rendered, "out_of_range", 1))
        + (() if coerce else (FailureCount(0, rendered, "type_mismatch", 2),))
        + (FailureCount(1, "live", "null_not_allowed", 1),)
        + (() if coerce else (FailureCount(1, "live", "type_mismatch", 1),))
        + (FailureCount(None, None, "extra_field", 2), FailureCount(None, None, "invalid_key", 1),
           FailureCount(None, None, "invalid_row", 1))
    )
    assert report.failure_summary == expected
    assert report.error_count == sum(group.count for group in expected)
    off = lc.records.read(rows).validate(model, coerce=coerce, options=lc.ValidationOptions(max_errors=cap))
    assert (report.error_count, report.errors) == (off.error_count, off.errors)
    assert off.failure_summary is None
    assert report.execution.requested_workers == report.execution.effective_workers == 1
    assert report.execution.simd_backends == ()
    assert (
        report.workspace.managed_bytes - off.workspace.managed_bytes
        == dict(report.workspace.categories)["failure_summary"]
    )
    if coerce:
        normalized_report, output = lc.records.read(rows).normalize(
            model, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap, summarize=True)
        )
        assert output is None
        assert normalized_report.failure_summary == expected
        valid_source = [{name: 12, "live": True}]
        valid_report, output = lc.records.read(valid_source).normalize(
            model, coerce=True, names="alias", options=lc.ValidationOptions(summarize=True)
        )
        assert valid_report.failure_summary == () and output == valid_source and output is not valid_source
    assert lc.records.read_one({}).validate(model, options=lc.ValidationOptions(summarize=True)).failure_summary == (
        FailureCount(0, rendered, "missing_field", 1), FailureCount(1, "live", "missing_field", 1),
    )
    empty = lc.records.read([]).validate(model, options=lc.ValidationOptions(summarize=True))
    assert empty.execution.effective_workers == 0 and empty.failure_summary == ()


def test_summary_options_and_budget_fail_before_iteration():
    from licanius import InvalidOptionError, MemoryBudgetError, ValidationModel

    class Record(ValidationModel):
        value: int

    class Untouched:
        def __iter__(self):
            pytest.fail("iterated before option or workspace validation")

    schema = Record.compile()
    plan = lc.records.read([]).estimate_workspace(schema, options=lc.ValidationOptions(summarize=True))
    with pytest.raises(InvalidOptionError):
        lc.records.read(Untouched()).validate(schema, options=lc.ValidationOptions(summarize=1))
    with pytest.raises(MemoryBudgetError) as caught:
        lc.records.read(Untouched()).validate(
            schema, options=lc.ValidationOptions(summarize=True, max_workspace_bytes=plan.required_bytes - 1)
        )
    assert caught.value.required_bytes == plan.required_bytes
    report = lc.records.read([{}]).validate(
        schema, options=lc.ValidationOptions(summarize=True, max_workspace_bytes=plan.required_bytes)
    )
    assert (
        report.workspace.managed_bytes == plan.required_bytes == sum(dict(report.workspace.categories).values())
    )
