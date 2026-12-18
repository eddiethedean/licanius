"""Dependency-free Phase 0.2 row conformance tests."""

from _legacy import legacy
from typing import Annotated

import pytest

from licanius import (
    Bool, Eq, Float32, Float64, Int8, Int16, Int32, Int64, Le, LimitExceededError,
    MultipleOf, Ne, SchemaError, UInt8, UInt16, UInt32, UInt64, ValidationModel,
)


@pytest.mark.parametrize(
    "valid_rows, invalid_rows, max_errors, retained_errors",
    [(0, 0, 100, 0), (1, 2, 0, 0), (0, 1000, 1000, 1000)],
    ids=["empty", "zero-cap", "large-sample"],
)
def test_validation_report_str_summarizes_retained_errors(
    valid_rows, invalid_rows, max_errors, retained_errors,
):
    class Reading(ValidationModel):
        value: int

    rows = [{"value": 1}] * valid_rows + [{}] * invalid_rows
    report = legacy(Reading.compile()).validate_rows(rows, max_errors=max_errors, summarize=True)

    assert len(report.errors) == retained_errors
    assert str(report) == (
        f"ValidationReport(rows_examined={valid_rows + invalid_rows}, "
        f"error_count={invalid_rows}, retained_errors={retained_errors}, "
        f"truncated={invalid_rows > retained_errors}, managed_bytes={report.managed_bytes})"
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

    report = legacy(Ordered.compile()).validate_row({"value": 6})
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
        estimate = legacy(schema).estimate_workspace(max_errors=2, mode=mode)
        assert sum(size for _, size in estimate.categories) == estimate.required_bytes
        with pytest.raises(MemoryBudgetError) as error:
            legacy(schema).validate_rows(
                source,
                max_errors=2,
                memory_budget=estimate.required_bytes - 1,
                coerce=mode == "rows_coerce",
            )
        assert error.value.required_bytes == estimate.required_bytes
        assert not source.called

    strict_estimate = legacy(schema).estimate_workspace(max_errors=2, mode="rows")
    report = legacy(schema).validate_rows(
        iter([valid]), max_errors=2, memory_budget=strict_estimate.required_bytes
    )
    assert report.valid and report.managed_bytes == strict_estimate.required_bytes

    output_estimate = legacy(schema).estimate_workspace(max_errors=2, mode="rows_output")
    with pytest.raises(MemoryBudgetError) as error:
        legacy(schema).coerce_rows(
            [valid], max_errors=2, memory_budget=output_estimate.required_bytes - 1
        )
    assert error.value.required_bytes == output_estimate.required_bytes
    report, output = legacy(schema).coerce_rows(
        [valid], max_errors=2, memory_budget=output_estimate.required_bytes
    )
    assert report.valid and output is not None
    assert report.managed_bytes == output_estimate.required_bytes


def test_mode_aware_estimates_validate_mode_and_ignore_row_count():
    from licanius import InvalidOptionError

    class Row(ValidationModel):
        value: UInt64

    schema = Row.compile()
    rows = legacy(schema).estimate_workspace(max_errors=1, mode="rows")
    output = legacy(schema).estimate_workspace(max_errors=1, mode="rows_output")
    assert rows.required_bytes < output.required_bytes
    assert legacy(schema).estimate_workspace(max_errors=1, mode="rows").required_bytes == rows.required_bytes
    with pytest.raises(InvalidOptionError):
        legacy(schema).estimate_workspace(mode="unknown")
    with pytest.raises(InvalidOptionError):
        legacy(schema).estimate_workspace(mode=type("Mode", (str,), {})("rows"))


def test_row_shape_errors_have_schema_then_insertion_order_and_exact_key_policy():
    class Row(ValidationModel):
        first: int
        second: int | None

    schema = Row.compile()
    report = legacy(schema).validate_row({"extra-b": 0, "extra-a": 0})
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
    report = legacy(schema).validate_row(malformed)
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
            legacy(Row.compile()).validate_rows(source)
    source = MappingSource(value=1)
    with pytest.raises(UnsupportedInputError):
        legacy(Row.compile()).validate_rows(source)
    assert not source.iterated

    report = legacy(Row.compile()).validate_row([{"value": 1}])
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
        legacy(Row.compile()).validate_rows(source, max_rows=1)
    assert source.pulls == 2

    source = Counting(fail_on_probe=True)
    with pytest.raises(ProducerError) as error:
        legacy(Row.compile()).validate_rows(source, max_rows=1)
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
        report, output = legacy(schema).coerce_rows([{"count": token, "ratio": text}])
        assert report.valid and output is not None
        assert output[0]["count"] == 1
        assert math.copysign(1.0, output[0]["ratio"]) == expected_sign

    too_long = legacy(schema).validate_rows([{"count": "0" * 128 + "1", "ratio": "0"}], coerce=True)
    assert [issue.code for issue in too_long.errors] == ["invalid_token"]
    unicode_digit = legacy(schema).validate_rows([{"count": "١", "ratio": "0"}], coerce=True)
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
        report, output = legacy(schema).coerce_rows(rows)
        assert output is None
    else:
        report = legacy(schema).validate_rows(rows, coerce=True)

    assert [issue.code for issue in report.errors] == ["invalid_token"]
    assert sys.getsizeof(token) == original_size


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
    assert legacy(schema).validate_row(ordered).valid
    assert legacy(schema).validate_row(reordered).valid
    invalid = {**reordered, "extra": 1}
    report = legacy(schema).validate_row(invalid, max_errors=2)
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
    assert legacy(schema).validate_row(row).valid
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
    assert legacy(schema).validate_rows([lower, upper]).valid

    invalid = {
        "u8": 1 << 8, "u16": 1 << 16, "u32": 1 << 32, "u64": 1 << 64,
        "i8": 1 << 7, "i16": 1 << 15, "i32": 1 << 31, "i64": 1 << 63,
        "f32": f32_max * 2.0, "f64": math.inf, "flag": 1,
    }
    report = legacy(schema).validate_row(invalid)
    assert [(issue.field, issue.code) for issue in report.errors] == [
        ("u8", "out_of_range"), ("u16", "out_of_range"),
        ("u32", "out_of_range"), ("u64", "out_of_range"),
        ("i8", "out_of_range"), ("i16", "out_of_range"),
        ("i32", "out_of_range"), ("i64", "out_of_range"),
        ("f32", "out_of_range"), ("f64", "non_finite"),
        ("flag", "type_mismatch"),
    ]




def test_one_row_matches_single_element_batch_for_all_modes_and_caps():
    from licanius import Alias as Column, Ge
    class Row(ValidationModel):
        n: Annotated[UInt8, Column("external"), Ge(1)]
        flag: Bool | None

    schema = Row.compile()
    for row in ({"external": 2, "flag": None}, {"flag": True},
                {"external": True, "flag": "0", "extra": 1}, [], {"external": "2", "flag": "true"}):
        for coerce in (False, True):
            for cap in (0, 1, 100):
                a = legacy(schema).validate_row(row, coerce=coerce, max_errors=cap)
                b = legacy(schema).validate_rows([row], coerce=coerce, max_errors=cap)
                assert a == b


def test_cache_does_not_keep_model_class_or_source_records_alive():
    import gc
    import weakref

    from licanius_api._schema_cache import _SCHEMA_CACHE

    model = type("Dynamic", (ValidationModel,), {"__annotations__": {"n": int}})
    ref = weakref.ref(model)
    compiled = model.compile()
    cache_key = next(key for key in _SCHEMA_CACHE if key() is model)
    del model
    gc.collect()
    assert ref() is None
    assert cache_key not in _SCHEMA_CACHE
    assert legacy(compiled).validate_row({"n": 1}).valid

    class BadValue:
        pass

    value = BadValue()
    value_ref = weakref.ref(value)
    record = {"n": value}
    report = legacy(compiled).validate_row(record)
    del record, value
    gc.collect()
    assert value_ref() is None
    assert report.errors[0].code == "type_mismatch"


def test_row_limit_zero_exact_endless_and_producer_exceptions():
    class Row(ValidationModel):
        n: int

    schema = Row.compile()
    assert legacy(schema).validate_rows(iter(()), max_rows=0).rows_examined == 0
    assert legacy(schema).validate_rows(iter([{"n": 1}]), max_rows=1).valid
    pulls = []

    def endless():
        while True:
            pulls.append(len(pulls))
            yield {"n": 1}

    for limit in (0, 1, 3):
        pulls.clear()
        source = endless()
        with pytest.raises(LimitExceededError):
            legacy(schema).validate_rows(source, max_rows=limit)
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
            report = legacy(schema).validate_row({"v": v}, coerce=True)
            assert (report.errors[0].code if report.errors else None) == code, (target, v, report)
            source = [{"v": v}]
            output_report, output = legacy(schema).coerce_rows(source)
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
    assert legacy(compiled).validate_row({"v": 5}).valid
    assert not legacy(compiled).validate_row({"v": 4}).valid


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
        report = legacy(Unsigned.compile()).validate_row({"value": value}, coerce=True)
        assert report.errors[0].code == code

    class Float(ValidationModel):
        value: Float32

    for value in ("1e-46", "-1e-46", "1e-50", "-1e-50"):
        report, output = legacy(Float.compile()).coerce_rows([{"value": value}])
        assert not report.valid and output is None
        assert report.errors[0].code == "precision_loss"
    for value, sign in (("1e-9999", 1.0), ("-1e-9999", -1.0), ("-0", -1.0)):
        report, output = legacy(Float.compile()).coerce_rows([{"value": value}])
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
        legacy(Row.compile()).validate_rows(Failing())
    assert isinstance(error.value.__cause__, TypeError)
    with pytest.raises(UnsupportedInputError):
        legacy(Row.compile()).validate_rows(object())
    with pytest.raises(KeyboardInterrupt):
        legacy(Row.compile()).validate_rows(Interrupted())


def test_compilation_cache_is_serialized_and_snapshot_is_immutable(monkeypatch):
    import concurrent.futures
    import threading

    from licanius_api import _annotations

    class Row(ValidationModel):
        value: UInt8

    original = _annotations.get_type_hints
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def delayed(*args, **kwargs):
        calls.append(1)
        entered.set()
        assert release.wait(timeout=5)
        return original(*args, **kwargs)

    monkeypatch.setattr(_annotations, "get_type_hints", delayed)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(Row.compile)
        assert entered.wait(timeout=5)
        second = executor.submit(Row.compile)
        release.set()
        a, b = first.result(timeout=5), second.result(timeout=5)
    assert a is b and calls == [1]
    with pytest.raises(AttributeError):
        del a.fields
    with pytest.raises(AttributeError):
        a.__init__(a._description, ("different",), "Different")
    assert Row.compile().fields == ("value",)
    Row.clear_schema_cache()
    assert Row.compile() is not a
    assert legacy(a).validate_row({"value": 1}).valid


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
    assert legacy(loose_schema).validate_row({"id": 1}).valid
    assert legacy(strict_schema).validate_row({"id": 1}).errors[0].code == "lower_bound"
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
    from licanius import Alias as Column

    class Row(ValidationModel):
        value: Annotated[UInt8, Column("温度")]

    schema = Row.compile()
    actual = "".join(["温", "度"])
    assert legacy(schema).validate_row({actual: 1}).valid
    extra = "雪" * 300
    estimate = legacy(schema).estimate_workspace(max_errors=1, mode="rows")
    report = legacy(schema).validate_row({actual: 1, extra: 2}, max_errors=1,
                                 memory_budget=estimate.required_bytes)
    assert report.error_count == 1 and report.managed_bytes == estimate.required_bytes
    assert report.errors[0].code == "extra_field"
    assert report.errors[0].field.endswith("…")
    assert len(report.errors[0].field.encode("utf-8")) <= 256


@pytest.mark.parametrize("cap", [0, 1, 100, 1100])
@pytest.mark.parametrize("coerce", [False, True])
def test_grouped_row_counts_cover_uncapped_primary_issues_and_output(cap, coerce):
    from licanius import Alias as Column, FailureCount, Ge, UInt8, ValidationModel

    class SummaryModel(ValidationModel):
        level: Annotated[UInt8, Column("long_" + "🧪" * 85), Ge(10)]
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
    report = legacy(model).validate_rows(iter(rows), max_errors=cap, summarize=True, coerce=coerce)
    rendered = "long_" + "🧪" * 62 + "…"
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
    off = legacy(model).validate_rows(rows, max_errors=cap, coerce=coerce)
    assert (report.error_count, report.errors) == (off.error_count, off.errors)
    assert off.failure_summary is None
    assert report.requested_workers == report.effective_workers == 1
    assert report.simd_backends == ()
    assert report.managed_bytes - off.managed_bytes == dict(report.capacities)["failure_summary"]
    if coerce:
        normalized_report, output = legacy(model).coerce_rows(rows, max_errors=cap, summarize=True)
        assert output is None
        assert normalized_report.failure_summary == expected
        valid_source = [{name: 12, "live": True}]
        valid_report, output = legacy(model).coerce_rows(valid_source, summarize=True)
        assert valid_report.failure_summary == () and output == valid_source and output is not valid_source
    assert legacy(model).validate_row({}, summarize=True).failure_summary == (
        FailureCount(0, rendered, "missing_field", 1), FailureCount(1, "live", "missing_field", 1),
    )
    empty = legacy(model).validate_rows([], summarize=True)
    assert empty.effective_workers == 0 and empty.failure_summary == ()


def test_summary_options_and_budget_fail_before_iteration():
    from licanius import InvalidOptionError, MemoryBudgetError, ValidationModel

    class Record(ValidationModel):
        value: int

    class Untouched:
        def __iter__(self):
            pytest.fail("iterated before option or workspace validation")

    schema = Record.compile()
    plan = legacy(schema).estimate_workspace(mode="rows", summarize=True)
    with pytest.raises(InvalidOptionError):
        legacy(schema).estimate_workspace(mode="rows", workers=2)
    with pytest.raises(InvalidOptionError):
        legacy(schema).validate_rows(Untouched(), summarize=1)
    with pytest.raises(MemoryBudgetError) as caught:
        legacy(schema).validate_rows(Untouched(), summarize=True, memory_budget=plan.required_bytes - 1)
    assert caught.value.required_bytes == plan.required_bytes
    report = legacy(schema).validate_rows([{}], summarize=True, memory_budget=plan.required_bytes)
    assert report.managed_bytes == plan.required_bytes == sum(dict(report.capacities).values())


def test_legacy_validation_report_construction_and_execution_metadata_equality():
    from dataclasses import replace
    from licanius import ValidationReport, WorkspaceEstimate

    report = ValidationReport(0, 0, (), True, False, 0, ())
    assert report.effective_workers is None and report.failure_summary is None
    assert report == replace(report, requested_workers=4, effective_workers=0)
    estimate = WorkspaceEstimate(0, (), "exact")
    assert estimate.requested_workers == estimate.effective_workers_upper_bound == 1


def test_published_report_and_estimate_pickles_restore_with_execution_defaults():
    import base64
    from dataclasses import asdict
    import pickle

    # Protocol 4 pickle from the published 0.2.0 macOS ARM64 wheel for
    # validate_rows([{"id": -1}]) and estimate_workspace() on id: UInt64.
    stored = base64.b64decode(
        "gASVWQEAAAAAAACMCGxpY2FuaXVzlIwQVmFsaWRhdGlvblJlcG9ydJSTlCmBlF2UKEsBSwFoAIwP"
        "VmFsaWRhdGlvbklzc3VllJOUKYGUXZQoSwBLAIwCaWSUjAxvdXRfb2ZfcmFuZ2WUZWKFlImJTWl+"
        "KIwGcmVwb3J0lEughpSMD3Jvd19maWVsZF9zbG90c5RLAYaUjA5zYW1wbGVfcmVjb3Jkc5RNgAyG"
        "lIwRZXh0cmFfa2V5X3NhbXBsZXOUTUhxhpSMFHNjaGVtYV9jb21wYXRpYmlsaXR5lEsAhpR0lGVi"
        "aACMEVdvcmtzcGFjZUVzdGltYXRllJOUKYGUXZQoTWDbKGgMTQgBhpSMFXByaW1pdGl2ZV9maWVs"
        "ZF92aWV3c5RLIIaUaBBNQAaGlGgUTfjThpR0lIwjZXhhY3RfZm9yX21hdGNoaW5nX2RlY2xhcmVk"
        "X3NjaGVtYXOUZWKGlC4="
    )
    report, estimate = pickle.loads(stored)
    assert report.error_count == 1 and report.errors[0].code == "out_of_range"
    assert report.managed_bytes == 32_361 and estimate.required_bytes == 56_160
    assert report.requested_workers == estimate.requested_workers == 1
    assert report.effective_workers is None and report.failure_summary is None
    assert report.simd_backends == estimate.worker_assumptions == ()
    assert estimate.effective_workers_upper_bound == 1

    class Record(ValidationModel):
        id: UInt64

    schema = Record.compile()
    current = (
        legacy(schema).validate_rows([{"id": -1}], summarize=True),
        legacy(schema).estimate_workspace(mode="arrow", workers=4, summarize=True),
    )
    for original in (report, estimate, *current):
        restored = pickle.loads(pickle.dumps(original))
        assert repr(restored) == repr(original)
        assert hash(restored) == hash(original)
        assert asdict(restored) == asdict(original)
