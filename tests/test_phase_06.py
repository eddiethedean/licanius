"""Phase 0.6 native JSON contract and boundary tests."""

import licanius as lc
import json
import math
import pickle
import random
import re
import struct
import sys
import tracemalloc
from typing import Annotated

import pytest

from licanius import (
    Bool,
    Alias,
    Contains,
    Float32,
    Float64,
    Ge,
    Int8,
    Int16,
    Int32,
    Int64,
    InvalidOptionError,
    JsonDocumentError,
    LimitExceededError,
    MemoryBudgetError,
    MinLength,
    Pattern,
    UnsupportedInputError,
    UInt8,
    UInt16,
    UInt32,
    UInt64,
)
from licanius.arrow import Dictionary, LargeUtf8, RunEndEncoded, Model as ValidationModel


class Order(ValidationModel):
    order_id: UInt64
    quantity: Annotated[UInt16, Ge(1)]
    expedited: Bool


def test_order_workflow_preserves_integer_lexemes_and_normalizes_explicitly():
    schema = Order.compile()
    payload = b'[{"order_id":9007199254740993,"quantity":"3","expedited":false}]'

    strict = lc.json.read(payload).validate(schema)
    assert [
        (issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in strict.errors
    ] == [
        ("quantity", "type_mismatch"),
    ]
    assert lc.json.read(payload).validate(schema, coerce=True).valid

    report, normalized = lc.json.read(payload, max_rows=1).normalize(schema, coerce=True, names='alias')
    assert report.valid
    assert normalized == [
        {"order_id": 9007199254740993, "quantity": 3, "expedited": False},
    ]

    late_failure = (
        b'[{"order_id":9007199254740993,"quantity":3,"expedited":false},'
        b'{"order_id":9007199254740994,"quantity":0,"expedited":true}]'
    )
    report, normalized = lc.json.read(late_failure, max_rows=2).normalize(schema, coerce=True, names='alias')
    assert report.rows_examined == 2 and report.error_count == 1
    assert normalized is None
    assert [
        (issue.row, issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in report.errors
    ] == [
        (1, "quantity", "lower_bound"),
    ]
    capped = lc.json.read(late_failure).validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert capped.rows_examined == 2 and capped.error_count == 1
    assert capped.errors == () and capped.truncated


def test_json_numeric_token_kinds_and_cross_kind_conversions():
    class Numeric(ValidationModel):
        whole: UInt16
        real: float

    schema = Numeric.compile()
    assert lc.json.read(b'[{"whole":1,"real":1e0}]').validate(schema).valid

    report = lc.json.read(b'[{"whole":1e0,"real":1}]').validate(schema)
    assert [
        (issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in report.errors
    ] == [
        ("whole", "type_mismatch"),
        ("real", "type_mismatch"),
    ]
    assert lc.json.read(b'[{"whole":1.0,"real":1}]').validate(schema).error_count == 2
    assert lc.json.read(b'[{"whole":1e0,"real":1}]').validate(schema, coerce=True).valid

    report, normalized = lc.json.read(b'[{"whole":1e0,"real":1}]').normalize(schema, coerce=True, names='alias')
    assert report.valid
    assert normalized == [{"whole": 1, "real": 1.0}]


def test_row_shape_diagnostics_are_exact_and_ordered_at_zero_cap():
    class Record(ValidationModel):
        id: UInt8
        label: str

    payload = (
        b'[null,{"label":false,"rogue":{"nested":1}},'
        b'{"id":-1,"rogue":0}]'
    )
    report = lc.json.read(payload).validate(Record.compile(), options=lc.ValidationOptions(max_errors=0))
    assert report.rows_examined == 3
    assert report.error_count == 7
    assert report.errors == ()
    assert report.truncated

    report = lc.json.read(payload).validate(Record.compile(), options=lc.ValidationOptions(max_errors=10))
    assert [
        (issue.row, issue.field_index, issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in report.errors
    ] == [
        (0, None, None, "invalid_row"),
        (1, 0, "id", "missing_field"),
        (1, 1, "label", "type_mismatch"),
        (1, None, "rogue", "extra_field"),
        (2, 0, "id", "out_of_range"),
        (2, 1, "label", "missing_field"),
        (2, None, "rogue", "extra_field"),
    ]


def test_nullability_requires_a_present_key():
    class Maybe(ValidationModel):
        value: str | None

    schema = Maybe.compile()
    report = lc.json.read(b'[{}, {"value":null}]').validate(schema)
    assert report.rows_examined == 2
    assert [(issue.row, issue.code) for issue in report.errors] == [
        (0, "missing_field"),
    ]
    report, normalized = lc.json.read(b'[{"value":null}]').normalize(schema, coerce=True, names='alias')
    assert report.valid and normalized == [{"value": None}]


def test_key_order_is_immaterial_and_output_uses_schema_order():
    class Record(ValidationModel):
        id: UInt8
        label: str

    report, normalized = lc.json.read(b'[{"label":"ready","id":7}]').normalize(
        Record.compile(), coerce=True, names="alias"
    )
    assert report.valid
    assert list(normalized[0]) == ["id", "label"]
    assert normalized == [{"id": 7, "label": "ready"}]


def test_column_aliases_are_matched_and_preserved_in_normalized_rows():
    class Aliased(ValidationModel):
        internal: Annotated[UInt8, Alias("external")]

    schema = Aliased.compile()
    report, normalized = lc.json.read(b'[{"external":3}]').normalize(schema, coerce=True, names='alias')
    assert report.valid
    assert normalized == [{"external": 3}]
    report = lc.json.read(b'[{"internal":3}]').validate(schema)
    # 0.13 reports the rejected Python name once instead of missing plus extra.
    assert [
        (issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in report.errors
    ] == [
        ("internal", "forbidden_name"),
    ]


def test_compiled_text_rules_and_bounded_extra_key_names_are_reused():
    class Text(ValidationModel):
        value: Annotated[str, MinLength(2), Contains("x")]

    schema = Text.compile()
    report = lc.json.read(b'[{"value":"a"},{"value":"ab"},{"value":"xx"}]').validate(schema)
    assert [(issue.row, issue.code) for issue in report.errors] == [
        (0, "min_length"),
        (1, "substring_missing"),
    ]

    long_name = "k" * 300
    report = lc.json.read(b'[ {"value":"xx","' + long_name.encode() + b'":0}]').validate(schema)
    rendered = report.errors[0].source_name
    assert report.error_count == 1
    assert rendered.endswith("…")
    assert len(rendered.encode()) == 256


def test_unpaired_surrogates_and_decoded_extra_names_follow_row_order():
    class Text(ValidationModel):
        value: str

    schema = Text.compile()
    payload = b'[{"extr\\u0061":0,"value":"\\ud800"},{"value":false}]'
    report = lc.json.read(payload).validate(schema)
    assert [
        (issue.row, issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in report.errors
    ] == [
        (0, "value", "invalid_unicode"),
        (0, "extra", "extra_field"),
        (1, "value", "type_mismatch"),
    ]
    capped = lc.json.read(payload).validate(schema, options=lc.ValidationOptions(max_errors=1))
    assert capped.error_count == 3 and capped.truncated
    assert [
        (issue.row, issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in capped.errors
    ] == [
        (0, "value", "invalid_unicode"),
    ]
    report, normalized = lc.json.read(b'[{"value":"\\ud83d\\ude00"}]').normalize(schema, coerce=True, names='alias')
    assert report.valid and normalized == [{"value": "😀"}]


@pytest.mark.parametrize(
    ("payload", "code", "offset"),
    [
        (b" \n{}", "invalid_framing", 2),
        (b"[]x", "trailing_input", 2),
        (b"[] \xff", "trailing_input", 3),
        (b'[{"value":"\\q"}]', "invalid_json", 12),
        (b'[{"value":"x","value":"y"}]', "duplicate_key", 14),
        (b'[{"value":"x"', "invalid_json", 13),
        (b'[ {"value":"\xff"}]', "invalid_utf8", 12),
    ],
)
def test_document_failures_have_stable_codes_and_byte_offsets(payload, code, offset):
    class Text(ValidationModel):
        value: str

    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(payload).validate(Text.compile(), options=lc.ValidationOptions(max_errors=0))
    assert (error.value.code, error.value.byte_offset) == (code, offset)
    assert code in str(error.value)


def test_unpaired_surrogate_in_any_object_key_is_a_document_error():
    class Text(ValidationModel):
        value: str

    payload = b'[{"value":"x","\\ud800":0}]'
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(payload).validate(Text.compile())
    assert error.value.code == "invalid_key_unicode"
    assert error.value.byte_offset == payload.index(b"\\ud800")


def test_duplicate_keys_are_decoded_and_checked_inside_ignored_values():
    class Text(ValidationModel):
        value: str

    schema = Text.compile()
    escaped = b'[{"value":"x","\\u0076alue":"y"}]'
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(escaped).validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert error.value.code == "duplicate_key"
    assert error.value.byte_offset == escaped.index(b'"\\u0076alue"')

    nested = b'[{"value":"x","ignored":{"key":1,"\\u006bey":2}}]'
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(nested).validate(schema)
    assert error.value.code == "duplicate_key"
    assert error.value.byte_offset == nested.index(b'"\\u006bey"')

    # Identical keys in separate objects are valid.
    report = lc.json.read(b'[{"value":"x","ignored":{"key":1}},{"value":"y","ignored":{"key":2}}]').validate(schema)
    assert report.rows_examined == 2
    assert report.error_count == 2
    assert all(issue.code == "extra_field" for issue in report.errors)


def test_document_errors_override_prior_row_findings_and_discard_output():
    class Text(ValidationModel):
        value: str

    payload = b'[{"value":false},{"value":"bad\\q"}]'
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(payload).normalize(
            Text.compile(), coerce=True, names="alias", options=lc.ValidationOptions(max_errors=1)
        )
    assert error.value.code == "invalid_json"
    restored = pickle.loads(pickle.dumps(error.value))
    assert (restored.code, restored.byte_offset) == (
        error.value.code,
        error.value.byte_offset,
    )


def test_json_requires_exact_immutable_bytes_and_exact_options():
    class Text(ValidationModel):
        value: str

    schema = Text.compile()
    for source in ("[]", bytearray(b"[]"), memoryview(b"[]")):
        with pytest.raises(UnsupportedInputError):
            lc.json.read(source).validate(schema, options=lc.ValidationOptions(max_workspace_bytes=0))
        with pytest.raises(UnsupportedInputError):
            lc.json.read(source).normalize(
                schema, coerce=True, names="alias", options=lc.ValidationOptions(max_workspace_bytes=0)
            )

    class BytesSubclass(bytes):
        pass

    with pytest.raises(UnsupportedInputError):
        lc.json.read(BytesSubclass(b'[]')).validate(schema)

    with pytest.raises(InvalidOptionError):
        lc.json.read(b'[]').validate(schema, coerce=1)
    with pytest.raises(InvalidOptionError):
        lc.json.read(b'[]', max_rows=True).validate(schema)


def test_max_rows_accepts_exact_end_and_rejects_an_additional_value():
    class Record(ValidationModel):
        id: UInt8

    schema = Record.compile()
    exact = b'[{"id":1}]'
    assert lc.json.read(exact, max_rows=1).validate(schema).valid
    assert lc.json.read(exact, max_rows=1).normalize(schema, coerce=True, names='alias')[1] == [{"id": 1}]
    assert lc.json.read(b'[]', max_rows=0).validate(schema).valid
    with pytest.raises(LimitExceededError) as error:
        lc.json.read(b'[{"id":1},{"id":2}]', max_rows=1).validate(schema)
    assert (error.value.limit_name, error.value.limit) == ("max_rows", 1)
    with pytest.raises(LimitExceededError):
        lc.json.read(b'[{"id":1},{"id":2}]', max_rows=1).normalize(schema, coerce=True, names='alias')
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(b'[{"id":1},]', max_rows=1).validate(schema)
    assert error.value.code == "invalid_json"
    with pytest.raises(LimitExceededError) as error:
        lc.json.read(b'[{"id":1},n]', max_rows=1).validate(schema)
    assert (error.value.limit_name, error.value.limit) == ("max_rows", 1)
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(b'[{"id":1}]x', max_rows=1).validate(schema)
    assert (error.value.code, error.value.byte_offset) == ("trailing_input", 10)


def test_parser_string_and_number_limits_are_inclusive():
    class Text(ValidationModel):
        value: str

    schema = Text.compile()
    max_string = 262_144
    value = b"a" * (max_string - 2)
    assert lc.json.read(b'[{"value":"' + value + b'"}]').validate(schema).valid
    multibyte = "é".encode() * ((max_string - 2) // 2)
    assert lc.json.read(b'[{"value":"' + multibyte + b'"}]').validate(schema).valid
    escaped = b"\\u0061" * 43_690 + b"aa"
    assert len(escaped) + 2 == max_string
    assert lc.json.read(b'[{"value":"' + escaped + b'"}]').validate(schema).valid
    with pytest.raises(LimitExceededError) as error:
        lc.json.read(b'[{"value":"' + value + b'a"}]').validate(schema)
    assert (error.value.limit_name, error.value.limit) == (
        "max_string_token_bytes",
        max_string,
    )

    class Number(ValidationModel):
        value: UInt64

    number_schema = Number.compile()
    max_number = 1_024
    report = lc.json.read(b'[{"value":' + b'1' + b'0' * (max_number - 1) + b'}]').validate(number_schema)
    assert report.error_count == 1 and report.errors[0].code == "out_of_range"
    with pytest.raises(LimitExceededError) as error:
        lc.json.read(b'[{"value":' + b'1' + b'0' * max_number + b'}]').validate(number_schema)
    assert error.value.limit_name == "max_number_token_bytes"


def test_parser_depth_member_and_record_limits_include_the_boundary():
    class Text(ValidationModel):
        value: str

    schema = Text.compile()

    def nested_arrays(count):
        return (
            b'[{"value":"x","ignored":'
            + b"[" * count
            + b"0"
            + b"]" * count
            + b"}]"
        )

    report = lc.json.read(nested_arrays(31)).validate(schema)
    assert report.error_count == 1 and report.errors[0].code == "extra_field"
    with pytest.raises(LimitExceededError) as error:
        lc.json.read(nested_arrays(32)).validate(schema)
    assert error.value.limit_name == "max_depth"

    members = 4_096
    at_limit = b'{"value":"x",' + b",".join(
        f'"x{index}":0'.encode() for index in range(members - 1)
    ) + b"}]"
    assert (
        lc.json.read(b"[" + at_limit).validate(schema, options=lc.ValidationOptions(max_errors=0)).error_count
        == members - 1
    )
    over_limit = b'{"value":"x",' + b",".join(
        f'"x{index}":0'.encode() for index in range(members)
    ) + b"}]"
    with pytest.raises(LimitExceededError) as error:
        lc.json.read(b'[' + over_limit).validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert error.value.limit_name == "max_record_members"

    maximum_record = 1_048_576
    prefix = b'{"value":"x","ignored":['
    suffix = b"]}"
    content_length = maximum_record - len(prefix) - len(suffix)
    pair_count = (content_length - 1) // 2
    padding = content_length - (pair_count * 2 + 1)
    exact_record = prefix + b"0," * pair_count + b"0" + b" " * padding + suffix
    assert len(exact_record) == maximum_record
    assert (
        lc.json.read(b"[" + exact_record + b"]")
        .validate(schema, options=lc.ValidationOptions(max_errors=0))
        .error_count
        == 1
    )
    over_record = exact_record[:-2] + b" " + suffix
    with pytest.raises(LimitExceededError) as error:
        lc.json.read(b'[' + over_record + b']').validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert error.value.limit_name == "max_record_bytes"


def test_workspace_estimates_match_reserved_report_and_output_capacity():
    class Record(ValidationModel):
        id: UInt64

    schema = Record.compile()
    payload = b'[{"id":1}]'
    for operation, coerce in (("validate", False), ("validate", True), ("normalize", True)):
        estimate = lc.json.read(b"[]").estimate_workspace(
            schema, operation=operation, coerce=coerce, options=lc.ValidationOptions(max_errors=3)
        )
        assert sum(size for _, size in estimate.categories) == estimate.required_bytes
        assert estimate.categories[1][0] == "json_field_state"
        assert estimate.worker_assumptions == ("Native JSON scanning is serial",)
    assert isinstance(
        lc.json.read(b"[]").estimate_workspace(schema, options=lc.ValidationOptions(summarize=True)),
        lc.UnsupportedReason,
    )

    report_estimate = lc.json.read(b'[]').estimate_workspace(schema, options=lc.ValidationOptions(max_errors=3))
    with pytest.raises(MemoryBudgetError) as error:
        lc.json.read(payload).validate(
            schema,
            options=lc.ValidationOptions(max_errors=3, max_workspace_bytes=report_estimate.required_bytes - 1),
        )
    assert error.value.required_bytes == report_estimate.required_bytes
    report = lc.json.read(payload).validate(
        schema, options=lc.ValidationOptions(max_errors=3, max_workspace_bytes=report_estimate.required_bytes)
    )
    assert report.workspace.managed_bytes == report_estimate.required_bytes

    coerce_estimate = lc.json.read(b"[]").estimate_workspace(
        schema, coerce=True, options=lc.ValidationOptions(max_errors=3)
    )
    with pytest.raises(MemoryBudgetError) as error:
        lc.json.read(payload).validate(
            schema,
            coerce=True,
            options=lc.ValidationOptions(max_errors=3, max_workspace_bytes=coerce_estimate.required_bytes - 1),
        )
    assert error.value.required_bytes == coerce_estimate.required_bytes
    report = lc.json.read(payload).validate(
        schema,
        coerce=True,
        options=lc.ValidationOptions(max_errors=3, max_workspace_bytes=coerce_estimate.required_bytes),
    )
    assert report.workspace.managed_bytes == coerce_estimate.required_bytes

    output_estimate = lc.json.read(b"[]").estimate_workspace(
        schema, operation="normalize", coerce=True, options=lc.ValidationOptions(max_errors=3)
    )
    with pytest.raises(MemoryBudgetError) as error:
        lc.json.read(payload).normalize(
            schema,
            coerce=True,
            names="alias",
            options=lc.ValidationOptions(max_errors=3, max_workspace_bytes=output_estimate.required_bytes - 1),
        )
    assert error.value.required_bytes == output_estimate.required_bytes
    report, normalized = lc.json.read(payload).normalize(
        schema,
        coerce=True,
        names="alias",
        options=lc.ValidationOptions(max_errors=3, max_workspace_bytes=output_estimate.required_bytes),
    )
    assert report.workspace.managed_bytes == output_estimate.required_bytes
    assert normalized == [{"id": 1}]
    assert output_estimate.required_bytes > report_estimate.required_bytes


@pytest.mark.parametrize(
    "descriptor", [bytes, Annotated[UInt64, Dictionary(UInt8)], Annotated[UInt64, RunEndEncoded(Int32)]],
)
def test_unsupported_descriptors_fail_before_parsing(descriptor):
    schema = type("Unsupported", (ValidationModel,), {"__annotations__": {"value": descriptor}}).compile()
    for payload in (b"[]", b'[{"value":1}]', b"not JSON"):
        for coerce in (False, True):
            reader = lc.json.read(payload)
            assert reader.check_support(schema, coerce=coerce).supported is (descriptor is bytes)
            options = lc.ValidationOptions(max_workspace_bytes=0)
            if descriptor is bytes:
                with pytest.raises(lc.MemoryBudgetError):
                    reader.validate(schema, coerce=coerce, options=options)
                with pytest.raises(lc.MemoryBudgetError):
                    reader.normalize(schema, coerce=coerce, options=options)
            else:
                assert reader.validate(schema, coerce=coerce, options=options).status == "unsupported"
                report, output = reader.normalize(schema, coerce=coerce, options=options)
                assert report.status == "unsupported" and output is None
    for operation, coerce in (("validate", False), ("validate", True), ("normalize", True)):
        estimate_type = lc.WorkspaceEstimate if descriptor is bytes else lc.UnsupportedReason
        assert isinstance(
            lc.json.read(b"[]").estimate_workspace(schema, operation=operation, coerce=coerce), estimate_type
        )


@pytest.mark.parametrize("nested", [False, True], ids=["flat", "nested"])
def test_json_number_token_boundaries_and_lossless_narrowing(nested):
    class Values(ValidationModel):
        whole: int
        amount: float
        narrow: Float32

    class Wrapper(ValidationModel):
        values: Values

    def payload(*objects):
        records = [b'{"values":' + obj + b'}' if nested else obj for obj in objects]
        return b"[" + b",".join(records) + b"]"

    schema = (Wrapper if nested else Values).compile()
    valid = b'{"whole":9223372036854775807,"amount":-0.0000,"narrow":0.125}'
    exponent = b'{"whole":123,"amount":12345678.1234e-2,"narrow":1.5}'
    data = payload(valid, exponent)
    report, output = lc.json.read(data).normalize(schema)
    assert report.valid and output == json.loads(data)
    first = output[0]["values"] if nested else output[0]
    assert math.copysign(1.0, first["amount"]) == -1.0

    invalid = b'{"whole":9223372036854775808,"amount":123,"narrow":0.1}'
    report = lc.json.read(payload(valid, invalid, exponent)).validate(schema)
    prefix = ("values",) if nested else ()
    assert [(e.row, e.path, e.code) for e in report.errors] == [
        (1, prefix + ("whole",), "out_of_range"),
        (1, prefix + ("amount",), "type_mismatch"),
        (1, prefix + ("narrow",), "precision_loss"),
    ]
    with pytest.raises(JsonDocumentError):
        lc.json.read(payload(invalid, exponent.replace(b"e-2", b"e-"))).validate(
            schema, options=lc.ValidationOptions(max_errors=0)
        )


def test_json_numeric_boundaries_and_float_bits():
    class Numbers(ValidationModel):
        unsigned: UInt64
        real: float

    schema = Numbers.compile()
    report, rows = lc.json.read(b'[{"unsigned":18446744073709551615,"real":-1e-1000}]').normalize(
        schema, coerce=True, names="alias"
    )
    assert report.valid
    assert rows[0]["unsigned"] == (1 << 64) - 1
    assert math.copysign(1.0, rows[0]["real"]) == -1.0

    class Real(ValidationModel):
        value: float

    report = lc.json.read(b'[{"value":1e9999}]').validate(Real.compile())
    assert report.errors[0].code == "non_finite"
    report = lc.json.read(b'[{"value":9007199254740993}]').validate(Real.compile(), coerce=True)
    assert report.errors[0].code == "precision_loss"


def test_deterministic_randomized_json_matches_independent_lexeme_oracle():
    class JsonInteger:
        def __init__(self, lexeme):
            self.lexeme = lexeme

    class JsonFloat:
        def __init__(self, lexeme):
            self.lexeme = lexeme

    class JsonObject:
        def __init__(self, pairs):
            self.pairs = pairs

    def encode(value):
        if isinstance(value, (JsonInteger, JsonFloat)):
            return value.lexeme
        if isinstance(value, dict):
            members = (
                json.dumps(key, ensure_ascii=True) + ":" + encode(item)
                for key, item in value.items()
            )
            return "{" + ",".join(members) + "}"
        if isinstance(value, list):
            return "[" + ",".join(encode(item) for item in value) + "]"
        return json.dumps(value, ensure_ascii=True, separators=(",", ":"))

    rng = random.Random(0x0060)
    integer_values = [
        JsonInteger("0"),
        JsonInteger("1"),
        JsonInteger("65535"),
        JsonInteger("65536"),
        JsonInteger("-1"),
        JsonInteger("9007199254740993"),
    ]
    float_values = [
        JsonFloat("0.0"),
        JsonFloat("1e0"),
        JsonFloat("-0.0"),
        JsonFloat("1.25"),
        JsonFloat("1e9999"),
        JsonFloat("-1e-9999"),
    ]
    other_values = ["3", True, False, None, {"ignored": [JsonInteger("2")]}]
    serialized_rows = []
    for row_index in range(200):
        if rng.randrange(8) == 0:
            serialized_rows.append(encode(rng.choice([None, False, ["café", 3]])))
            continue
        pairs = []
        if rng.randrange(5):
            pairs.append(("whole", rng.choice(integer_values + float_values + other_values)))
        if rng.randrange(5):
            pairs.append(("real", rng.choice(integer_values + float_values + other_values)))
        for extra_index in range(rng.randrange(3)):
            pairs.append(
                (
                    f"extra_{row_index}_{extra_index}",
                    rng.choice(other_values + integer_values[:2] + ["café 📦"]),
                )
            )
        rng.shuffle(pairs)
        def encode_key(key):
            if rng.randrange(2):
                return f'"\\u{ord(key[0]):04x}{key[1:]}"'
            return json.dumps(key)

        serialized_rows.append(
            "{" + ",".join(encode_key(key) + ":" + encode(value) for key, value in pairs) + "}"
        )

    payload = ("[" + ",".join(serialized_rows) + "]").encode("utf-8")
    oracle_rows = json.loads(
        payload,
        parse_int=JsonInteger,
        parse_float=JsonFloat,
        object_pairs_hook=JsonObject,
    )
    expected = []
    for row_index, row in enumerate(oracle_rows):
        if not isinstance(row, JsonObject):
            expected.append((row_index, None, None, "invalid_row"))
            continue
        values = dict(row.pairs)
        row_issues = []
        for field_index, field, target in (
            (0, "whole", "integer"),
            (1, "real", "float"),
        ):
            if field not in values:
                code = "missing_field"
            else:
                value = values[field]
                if value is None:
                    code = "null_not_allowed"
                elif isinstance(value, JsonInteger) and target == "integer":
                    number = int(value.lexeme)
                    code = None if 0 <= number <= 65535 else "out_of_range"
                elif isinstance(value, JsonFloat) and target == "float":
                    code = None if math.isfinite(float(value.lexeme)) else "non_finite"
                else:
                    code = "type_mismatch"
            if code is not None:
                row_issues.append((row_index, field_index, field, code))
        row_issues.extend(
            (row_index, None, key, "extra_field")
            for key, _ in row.pairs
            if key not in {"whole", "real"}
        )
        expected.extend(row_issues)

    class Numeric(ValidationModel):
        whole: UInt16
        real: float

    report = lc.json.read(payload).validate(Numeric.compile(), options=lc.ValidationOptions(max_errors=17))
    actual = [
        (issue.row, issue.field_index, issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in report.errors
    ]
    assert report.rows_examined == len(oracle_rows) == 200
    assert report.error_count == len(expected)
    assert actual == expected[:17]
    assert report.truncated == (len(expected) > 17)


@pytest.mark.parametrize("escape", [b"\\", b"\\u00", b"\\ud800\\u00"])
@pytest.mark.parametrize("bad", [b"\xff", b"\xc3 ", b"\xed\xa0\x80"])
def test_invalid_utf8_in_escapes_reports_the_first_byte(escape, bad):
    class Text(ValidationModel):
        v: str

    start = b'[{"v":"' + escape
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(start + bad + b'"}]').validate(Text.compile())
    assert (error.value.code, error.value.byte_offset) == ("invalid_utf8", len(start))


@pytest.mark.parametrize("suffix", [b"\xc3\xa9", b"\xc3 ", b"\xff", b"\x00"])
def test_multibyte_lookahead_does_not_override_token_or_record_limit(suffix):
    class Text(ValidationModel):
        v: str

    schema = Text.compile()
    token_limit = 262_144
    record_limit = 1_048_576
    field_start = b'{"v":'
    token = b'"' + b"a" * (token_limit - 1)
    for prefix, limit in (
        (field_start, "max_string_token_bytes"),
        (field_start.ljust(record_limit - token_limit, b" "), "max_record_bytes"),
    ):
        with pytest.raises(LimitExceededError) as error:
            lc.json.read(b'[' + prefix + token + suffix + b'"}]').validate(schema)
        assert error.value.limit_name == limit

    # This sequence starts inside the token and fails before the later limit byte.
    prefix = b"[" + field_start + token[:-3]
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(prefix + b'\xf0 bad"}]').validate(schema)
    assert (error.value.code, error.value.byte_offset) == ("invalid_utf8", len(prefix))


def test_record_limit_wins_at_the_object_member_limit():
    schema = Order.compile()
    prefix = b"{" + b",".join(f'"k{i}":0'.encode() for i in range(4096)) + b","
    at_record_limit = prefix.ljust(1_048_576, b" ")
    with pytest.raises(LimitExceededError) as error:
        lc.json.read(b"[" + at_record_limit + b'"overflow":0}]').validate(
            schema, options=lc.ValidationOptions(max_errors=0)
        )
    assert error.value.limit_name == "max_record_bytes"


def test_payload_ownership_on_success_and_late_exits():
    schema = Order.compile()
    good = b'{"order_id":9007199254740993,"quantity":3,"expedited":false}'
    bad = good.replace(b'"quantity":3', b'"quantity":0')
    source = b"[" + good + b"]"
    references = sys.getrefcount(source)
    report, normalized = lc.json.read(source).normalize(schema, coerce=True, names='alias')
    assert report.valid and normalized[0]["order_id"] == 9007199254740993
    assert sys.getrefcount(source) == references
    source = b"[" + good + b"," + bad + b"," + good + b"]"
    references = sys.getrefcount(source)
    report, normalized = lc.json.read(source).normalize(
        schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=0)
    )
    assert (report.rows_examined, report.error_count, normalized) == (3, 1, None)
    assert sys.getrefcount(source) == references

    malformed = b"[" + good + b"," + bad + b"," + good + b",]"
    for payload, error_type, options in (
        (malformed, JsonDocumentError, {}),
        (source, LimitExceededError, {"max_rows": 2}),
    ):
        references = sys.getrefcount(payload)
        try:
            lc.json.read(payload, **options).normalize(schema, coerce=True, names='alias')
        except error_type as error:
            # Tracebacks legitimately retain the argument while they are live.
            for exception in (error, error.__cause__):
                if exception is not None:
                    exception.__traceback__ = None
                    assert all(value is not payload for value in vars(exception).values())
            saved_error = error
        else:
            pytest.fail("expected the late failure to discard staged output")
        assert isinstance(saved_error, error_type)
        assert sys.getrefcount(payload) == references


_INTEGER_TEXT = re.compile(r"[+-]?[0-9]+")
_FLOAT_TEXT = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_FLOAT32_MAX = float.fromhex("0x1.fffffep+127")


def _numeric_oracle(token, target, domain, *, coerce):
    # Python's decoder keeps integer magnitudes arbitrary precision and produces
    # binary64 for fraction and exponent tokens. No Licanius conversion is used.
    value = json.loads(token)
    kind = type(value)
    if value is None:
        return None, None
    if kind is str:
        if not coerce:
            return "type_mismatch", None
        if len(value) > 128 or not value.isascii():
            return "invalid_token", None
        stripped = value.strip(" \t\n\r\v\f")
        if target is Bool:
            return {
                "true": (None, True), "false": (None, False),
                "1": (None, True), "0": (None, False),
            }.get(stripped.lower(), ("invalid_token", None))
        grammar = _INTEGER_TEXT if domain is not None else _FLOAT_TEXT
        if not grammar.fullmatch(stripped):
            return "invalid_token", None
        value = int(stripped) if domain is not None else float(stripped)
    elif target is Bool:
        if kind is bool:
            return None, value
        if coerce and kind is int:
            return (None, bool(value)) if value in (0, 1) else ("out_of_range", None)
        return "type_mismatch", None
    elif kind not in (int, float) or (
        not coerce and kind is not (int if domain is not None else float)
    ):
        return "type_mismatch", None

    if type(value) is float and not math.isfinite(value):
        return "non_finite", None
    if domain is not None:
        if not domain[0] <= value <= domain[1]:
            return "out_of_range", None
        if value != int(value):
            return "precision_loss", None
        return None, int(value)

    if type(value) is int:
        if not -(1 << 63) <= value < (1 << 64):
            return "out_of_range", None
        if float(value) != value:
            return "precision_loss", None
    if target is Float32:
        if abs(value) > _FLOAT32_MAX:
            return "out_of_range", None
        narrowed = struct.unpack(">f", struct.pack(">f", value))[0]
        if narrowed != value:
            return "precision_loss", None
        return None, narrowed
    return None, float(value)


@pytest.mark.parametrize(
    "target,bits,signed",
    [
        (UInt8, 8, False), (UInt16, 16, False), (UInt32, 32, False), (UInt64, 64, False),
        (Int8, 8, True), (Int16, 16, True), (Int32, 32, True), (Int64, 64, True),
        (Bool, None, False), (Float32, None, False), (Float64, None, False),
    ],
)
def test_numeric_conformance_against_independent_oracle(target, bits, signed):
    domain = None
    tokens = [
        "null", "false", "true", "-0", "0", "1", "-1", "2", "1e0", "-0.0",
        "0.1", "-0.5", "1e9999", "-1e-9999", "1e-46",
        "9007199254740993", "9007199254740993.0", "16777217",
        "18446744073709551615", "18446744073709551616", "-9223372036854775809",
        "3.4028234663852886e38", "3.402823466385289e38",
        "1.1754943508222875e-38", "1.401298464324817e-45", "4.9406564584124654e-324",
        "2.2250738585072014e-308", "1.7976931348623157e308",
        "1.7976931348623159e308", "1.00000000000000011102230246251565404236316680908203125",
        r'"\u0031"', r'"\ud800"', "[]", "{}",
    ]
    tokens.extend(json.dumps(text) for text in (
        "1", "-0", "+1", "FALSE", " trUE\t", "0", "+0", "003", "  -1  ",
        ".5", "1.", "1e3", "1e9999", "-1e-9999", "1e-46", "nan", "inf",
        "1_0", "0x1", "", " ", "1 2", "١", "1\u00a0", " " * 127 + "1", " " * 128 + "1",
    ))
    if bits is not None:
        low = -(1 << (bits - 1)) if signed else 0
        high = (1 << (bits - signed)) - 1
        domain = low, high
        for value in (low - 1, low, low + 1, high - 1, high, high + 1):
            tokens.extend((str(value), f"{value}.0", json.dumps(str(value))))
        tokens.extend((f"{low}.5", f"{high}.5"))

    schema = type("Scalar", (ValidationModel,), {"__annotations__": {"v": target | None}}).compile()
    for token in tokens:
        payload = ('[{"v":' + token + '}]').encode()
        for coerce in (False, True):
            code, value = _numeric_oracle(token, target, domain, coerce=coerce)
            report = lc.json.read(payload).validate(schema, coerce=coerce)
            expected_codes = [code] if code else []
            assert report.rows_examined == 1
            assert report.error_count == len(expected_codes)
            assert [issue.code for issue in report.errors] == expected_codes, (target, token, coerce)
        normalized_report, rows = lc.json.read(payload).normalize(schema, coerce=True, names='alias')
        assert (
            normalized_report.rows_examined, normalized_report.error_count, normalized_report.errors
        ) == (report.rows_examined, report.error_count, report.errors)
        if code:
            assert rows is None
        else:
            actual = rows[0]["v"]
            assert type(actual) is type(value)
            if type(value) is float:
                assert struct.pack(">d", actual) == struct.pack(">d", value), (target, token)
            else:
                assert actual == value


@pytest.mark.parametrize(
    ("prefix", "rows_examined"),
    [
        pytest.param(b'[null,{"quantity":1,', 2, id="earlier-row"),
        pytest.param(b'[{"quantity":0,', 1, id="earlier-field"),
        pytest.param(b'[{"quantity":1,"extra":null,', 1, id="extra-field"),
    ],
)
def test_failed_output_scan_does_not_materialize_later_string_values(prefix, rows_examined):
    class Text(ValidationModel):
        quantity: Annotated[UInt8, Ge(1)]
        value: str

    schema = Text.compile()
    payload = prefix + b'"value":"' + b"a" * 200_000 + b'"}]'
    # Trace Python allocations around this call. A boxed 200K string raises
    # the peak even if the scanner immediately drops it. Rust scratch is outside
    # tracemalloc and already checked by the workspace budget tests.
    tracemalloc.start()
    try:
        report, output = lc.json.read(payload).normalize(
            schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=0)
        )
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert (report.rows_examined, report.error_count, output) == (rows_examined, 1, None)
    assert peak < 100_000


def test_large_utf8_decoded_text_runs_compiled_pattern_rules():
    class Text(ValidationModel):
        value: Annotated[LargeUtf8, Pattern("é[0-9]+📦", mode="full")]

    schema = Text.compile()
    pattern = re.compile("é[0-9]+📦")
    for value in ("é1📦", "é123📦", "é📦", "e1📦", "é١📦"):
        for escaped in (False, True):
            payload = json.dumps([{"value": value}], ensure_ascii=escaped).encode()
            report, rows = lc.json.read(payload).normalize(schema, coerce=True, names='alias')
            if pattern.fullmatch(value):
                assert report.valid and rows == [{"value": value}]
            else:
                assert [issue.code for issue in report.errors] == ["pattern_mismatch"]
                assert rows is None


def test_learned_key_positions_preserve_decoded_duplicate_scope():
    class Aliased(ValidationModel):
        order_id: Annotated[UInt64, Alias('order"id')]
        enabled: Bool

    schema = Aliased.compile()
    rows = [
        br'{"order\"id":18446744073709551615,"enabled":true}',
        br'{"enabled":false,"order\u0022id":9007199254740993}',
    ] * 3
    report, normalized = lc.json.read(b'[' + b','.join(rows) + b']').normalize(schema, coerce=True, names='alias')
    assert report.valid
    assert normalized == [
        {'order"id': 2**64 - 1, "enabled": True},
        {'order"id': 2**53 + 1, "enabled": False},
    ] * 3
    assert all(tuple(row) == ('order"id', "enabled") for row in normalized)

    prefix = b"[" + b",".join(rows) + b',' + br'{"order\"id":1,"enabled":true,'
    duplicate = prefix + br'"order\u0022id"}]'
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(duplicate).validate(schema)
    assert (error.value.code, error.value.byte_offset) == ("duplicate_key", len(prefix))

    nested = br'[{"order\"id":1,"enabled":true,"extra":{"enabled":true,"\u0065nabled":false}}]'
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(nested).validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert (error.value.code, error.value.byte_offset) == (
        "duplicate_key", nested.index(br'"\u0065nabled"'),
    )


def test_fast_paths_keep_ordered_errors_and_match_bounded_text_rules():
    class Note(ValidationModel):
        value: UInt8
        note: Annotated[str, MinLength(2), Contains("é")]

    schema = Note.compile()
    payload = (
        '[{"note":"é🙂","value":255},{"value":256,"note":"a"},'
        '{"note":"café","value":23},{"value":1,"note":"\\u00e9"}]'
    ).encode()
    report, rows = lc.json.read(payload).normalize(
        schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=2)
    )
    assert rows is None and report.rows_examined == 4 and report.error_count == 3
    assert [(issue.row, issue.field) for issue in report.errors] == [(1, "value"), (1, "note")]


@pytest.mark.parametrize("width", [63, 64, 65])
def test_json_presence_tracks_last_field_and_resets_between_rows(width):
    values = {f"field_{index}": index for index in range(width)}
    model = type("Wide", (ValidationModel,), {"__annotations__": dict.fromkeys(values, UInt8)})
    schema = model.compile()
    last = f"field_{width - 1}"
    bad = dict(values, field_0=256)
    del bad[last]
    bad["extra"] = True
    data = json.dumps([values, bad, {}, values]).encode()
    options = lc.ValidationOptions(max_errors=4)
    strict = lc.json.read(data).validate(schema, options=options)
    report, rows = lc.json.read(data).normalize(schema, coerce=True, names="alias", options=options)
    assert (strict.error_count, strict.errors) == (report.error_count, report.errors)

    prefix = b"[" + json.dumps(values).encode()[:-1] + b","
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(prefix + br'"field_\u0030":7}]').validate(schema)
    assert (error.value.code, error.value.byte_offset) == ("duplicate_key", len(prefix))
    assert rows is None
    assert report.rows_examined == 4
    assert report.error_count == width + 3
    assert [
        (issue.row, issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in report.errors
    ] == [
        (1, "field_0", "out_of_range"),
        (1, last, "missing_field"),
        (1, "extra", "extra_field"),
        (2, "field_0", "missing_field"),
    ]
    report, rows = lc.json.read(json.dumps([dict(reversed(list(values.items())))]).encode()).normalize(
        schema, coerce=True, names="alias"
    )
    assert report.valid and rows == [values] and list(rows[0]) == list(values)


def test_json_adaptive_lookup_checks_full_keys_and_decoded_duplicates():
    class Aliases(ValidationModel):
        first: Annotated[UInt8, Alias("ab")]
        second: Annotated[UInt8, Alias("ac")]
        third: Annotated[UInt8, Alias("ad")]

    schema = Aliases.compile()
    prefix = br'[{"ab":1,"ac":2,"ad":3},{"ac":2,"ad":3,"ab":1},{"ad":3,"ab":1,"ac":2},'
    report, rows = lc.json.read(prefix + b'{"a\\u0064":3,"a\\u0063":2,"ab":1}]').normalize(
        schema, coerce=True, names="alias"
    )
    assert report.valid and rows == [{"ab": 1, "ac": 2, "ad": 3}] * 4
    report = lc.json.read(prefix + b'{"ab":1,"ac":2,"ud":3}]').validate(schema)
    assert [
        (issue.row, issue.source_name if issue.code == "extra_field" else issue.field, issue.code)
        for issue in report.errors
    ] == [
        (3, "third", "missing_field"),
        (3, "ud", "extra_field"),
    ]
    before_duplicate = prefix + br'{"ab":1,"ac":2,"ad":3,'
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(before_duplicate + b'"a\\u0064":4}]').validate(schema)
    assert (error.value.code, error.value.byte_offset) == ("duplicate_key", len(before_duplicate))
