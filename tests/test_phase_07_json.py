from __future__ import annotations

import json

import pytest

from licanius import (
    JsonDocumentError,
    LimitExceededError,
    MemoryBudgetError,
    OneOf,
    PositiveInt,
    UInt64,
    ValidationModel,
)
from test_phase_07_rows import Order

def test_nested_json_matches_python_paths_and_normalizes_exact_values():
    schema = Order.compile()
    payload = (
        b'[{"id":9007199254740993,"shipping_address":{"street":"1 Main",'
        b'"city":"Albany","postalCode":"12207"},"billing_address":null,'
        b'"products":[{"name":"bolt","price":1.5,"quantity":1},'
        b'{"name":"nut","price":2.5,"quantity":2}],"tags":[],'
        b'"quantities":[[],[0,2]]}]'
    )
    report = schema.validate_json(payload)
    assert report.valid
    assert report.rows_examined == 1

    bad = payload.replace(b'"quantity":2', b'"quantity":0')
    report = schema.validate_json(bad, max_errors=0)
    assert report.error_count == 1
    assert report.errors == ()
    report = schema.validate_json(bad, max_errors=1)
    assert [(item.code, item.path) for item in report.errors] == [
        ("lower_bound", ("products", 1, "quantity")),
    ]
    report, normalized = schema.coerce_json(bad)
    assert not report.valid
    assert normalized is None

    report, normalized = schema.coerce_json(payload)
    assert report.valid
    assert normalized[0]["id"] == 9007199254740993
    assert normalized[0]["shipping_address"]["postalCode"] == "12207"
    assert normalized[0]["quantities"] == [[], [0, 2]]

    coercible = payload.replace(b'"quantity":2', b'"quantity":"2"')
    strict = schema.validate_json(coercible)
    assert [(issue.code, issue.path) for issue in strict.errors] == [
        ("type_mismatch", ("products", 1, "quantity")),
    ]
    converted, normalized = schema.coerce_json(coercible)
    assert converted.valid
    assert normalized[0]["products"][1]["quantity"] == 2


def test_nested_json_diagnostic_order_aliases_and_document_key_failures():
    schema = Order.compile()
    payload = (
        b'[{"id":1,"shipping_address":{"street":"1 Main","city":"Albany",'
        b'"postal_code":"12207"},"billing_address":null,"products":[],'
        b'"tags":[],"quantities":[]}]'
    )
    report = schema.validate_json(payload)
    assert [(item.code, item.path) for item in report.errors] == [
        ("missing_field", ("shipping_address", "postalCode")),
        ("extra_field", ("shipping_address", "postal_code")),
        ("min_length", ("products",)),
    ]

    for invalid in (
        b'[{"id":1,"unknown":{"\\ud800":1,"\\uD800":2}}]',
        b'[{"id":1,"shipping_address":{"street":"a","street":"b",'
        b'"city":"c","postalCode":"d"}}]',
    ):
        with pytest.raises(JsonDocumentError) as error:
            schema.validate_json(invalid)
        assert getattr(error.value, "code", None) in {
            "invalid_key_unicode",
            "duplicate_key",
        }


def test_nested_json_checks_keys_in_skipped_wrong_shape_and_unknown_subtrees():
    class Item(ValidationModel):
        label: str

    class Record(ValidationModel):
        items: list[Item]

    schema = Record.compile()
    cases = (
        (r'[{"items":[{"label":"ok","\ud800":1}]}]', "invalid_key_unicode"),
        (r'[{"items":[],"unknown":{"\ud800":1,"\uD800":2}}]', "invalid_key_unicode"),
        (r'[{"items":{"\ud800":1}}]', "invalid_key_unicode"),
        (r'[{"items":[],"unknown":{"😀":1,"\uD83D\uDE00":2}}]', "duplicate_key"),
    )
    for text, code in cases:
        payload = text.encode("utf-8")
        with pytest.raises(JsonDocumentError) as error:
            schema.validate_json(payload, max_errors=0)
        assert error.value.code == code

    long_key = "x" * 300
    payload = ('[{"items":[],"' + long_key + '":1}]').encode("utf-8")
    report = schema.validate_json(payload)
    issue = next(issue for issue in report.errors if issue.code == "extra_field")
    assert issue.path_truncated
    assert issue.render_path().endswith("…")
    assert len(issue.path[-1].encode("utf-8")) <= 256


def test_nested_json_duplicate_key_state_is_scoped_to_open_objects():
    class Item(ValidationModel):
        label: str

    class Record(ValidationModel):
        items: list[Item]

    schema = Record.compile()
    siblings = b'[{"items":[' + b",".join(
        b'{"label":"same"}' for _ in range(1000)
    ) + b"]}]"
    report = schema.validate_json(siblings)
    assert report.valid
    assert report.rows_examined == 1

    duplicate_in_child = b'[{"items":[{"label":"first","label":"second"}]}]'
    with pytest.raises(JsonDocumentError) as error:
        schema.validate_json(duplicate_in_child)
    assert error.value.code == "duplicate_key"

    duplicate_in_parent = (
        b'[{"items":[{"label":"child"}],"items":[{"label":"second"}]}]'
    )
    with pytest.raises(JsonDocumentError) as error:
        schema.validate_json(duplicate_in_parent)
    assert error.value.code == "duplicate_key"


def test_nested_json_stream_fallback_keeps_declared_diagnostic_order():
    class Child(ValidationModel):
        first: PositiveInt
        second: PositiveInt
        third: PositiveInt

    class Record(ValidationModel):
        lead: PositiveInt
        child: Child
        tail: PositiveInt

    schema = Record.compile()
    payload = (
        b'[{"lead":1,"child":{"first":1,"third":0,"extra":1},'
        b'"tail":0,"root_extra":1}]'
    )
    report = schema.validate_json(payload)
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("missing_field", ("child", "second")),
        ("lower_bound", ("child", "third")),
        ("extra_field", ("child", "extra")),
        ("lower_bound", ("tail",)),
        ("extra_field", ("root_extra",)),
    ]


class JsonItems(ValidationModel):
    items: list[UInt64]


def json_routes(schema):
    return {
        "json": schema.validate_json,
        "json_coerce": lambda payload, **options: schema.validate_json(payload, coerce=True, **options),
        "json_output": lambda payload, **options: schema.coerce_json(payload, **options)[0],
    }


@pytest.mark.parametrize("cap", (0, 1, 100))
@pytest.mark.parametrize("mode", ("json", "json_coerce", "json_output"))
def test_nested_json_workspace_categories(cap, mode):
    schema = JsonItems.compile()
    estimate = schema.estimate_workspace(mode=mode, max_errors=cap)
    required = estimate.required_bytes
    categories = dict(estimate.categories)
    assert sum(categories.values()) == required
    assert categories["json_member_spans"] > 0
    assert (categories["nested_path"] > 0) == (cap > 0)

    validate = json_routes(schema)[mode]
    report = validate(b'[{"items":[1]}]', max_errors=cap, memory_budget=required)
    assert report.valid
    assert report.managed_bytes == required == sum(bytes_ for _, bytes_ in report.capacities)
    assert dict(report.capacities) == categories
    with pytest.raises(MemoryBudgetError) as error:
        validate(b"malformed", max_errors=cap, memory_budget=required - 1)
    assert (error.value.required_bytes, error.value.budget_bytes) == (required, required - 1)


@pytest.mark.parametrize("cap", (0, 1))
@pytest.mark.parametrize("mode", ("json", "json_coerce", "json_output"))
def test_nested_json_key_failures_all_modes(cap, mode):
    class Item(ValidationModel):
        label: str

    class Record(ValidationModel):
        items: list[Item]

    validate = json_routes(Record.compile())[mode]
    cases = (
        (br'[{"items":[{"label":"ok","\ud800":1}]}]', "invalid_key_unicode", br'\ud800'),
        (br'[{"items":[],"unknown":{"\ud800":1,"\uD800":2}}]', "invalid_key_unicode", br'\ud800'),
        (br'[{"items":{"\ud800":1}}]', "invalid_key_unicode", br'\ud800'),
        ('[{"items":[],"unknown":{"😀":1,"\\uD83D\\uDE00":2}}]'.encode(), "duplicate_key", br'"\uD83D'),
    )
    for payload, code, offending in cases:
        with pytest.raises(JsonDocumentError) as error:
            validate(payload, max_errors=cap)
        assert (error.value.code, error.value.byte_offset) == (code, payload.index(offending))


@pytest.mark.parametrize("mode", ("json", "json_coerce", "json_output"))
def test_nested_json_inherited_limits(mode):
    validate = json_routes(JsonItems.compile())[mode]

    def reject(payload, name, limit, **options):
        with pytest.raises(LimitExceededError) as error:
            validate(payload, max_errors=0, **options)
        assert (error.value.limit_name, error.value.limit) == (name, limit)

    for prefix in (b'[{"items":[],"unknown":', b'[{"items":{"wrong_shape":'):
        # The second case introduces one more object around the arrays.
        depth = 31 if b"unknown" in prefix else 30
        suffix = b"}]" if b"unknown" in prefix else b"}}]"

        def nested(count):
            return prefix + b"[" * count + b"0" + b"]" * count + suffix

        assert validate(nested(depth), max_errors=0).error_count == 1
        reject(nested(depth + 1), "max_depth", 32)

    string_limit = 262_144
    accepted = b'[{"items":[],"unknown":"' + b"x" * (string_limit - 2) + b'"}]'
    assert validate(accepted, max_errors=0).error_count == 1
    reject(accepted[:-3] + b'x"}]', "max_string_token_bytes", string_limit)

    number_limit = 1024
    number = b'[{"items":[' + b"1" + b"0" * (number_limit - 1) + b']}]'
    assert validate(number, max_errors=1).errors[0].code == "out_of_range"
    reject(number[:-3] + b'0]}]', "max_number_token_bytes", number_limit)

    member_limit = 4096
    members = b",".join(f'"x{i}":0'.encode() for i in range(member_limit - 2))
    accepted = b'[{"items":[],"unknown":{' + members + b"}}]"
    assert validate(accepted, max_errors=0).error_count == 1
    reject(accepted[:-3] + b',"last":0}}]', "max_record_members", member_limit)

    size_limit = 1_048_576
    prefix, suffix = b'{"items":[],"unknown":[', b'0]}'
    content = prefix.ljust(size_limit - len(suffix), b" ") + suffix
    assert len(content) == size_limit
    assert validate(b"[" + content + b"]", max_errors=0).error_count == 1
    reject(b"[" + content[:-3] + b" " + suffix + b"]", "max_record_bytes", size_limit)

    one = b'[{"items":[]}]'
    assert validate(one, max_rows=1).rows_examined == 1
    reject(one[:-1] + b',{"items":[INVALID]}]', "max_rows", 1, max_rows=1)
    with pytest.raises(JsonDocumentError) as error:
        validate(one + b"x", max_rows=1)
    assert error.value.byte_offset == len(one)


@pytest.mark.parametrize("target,members,nonmember", [
    (int, (1, 2), -1), (UInt64, (2**53 + 1, 2**64 - 1), 0),
    (float, (1.5, 2.0), 2.5), (bool, (True,), False),
    (str, ("a", "é"), "b"),
])
def test_nested_json_scalar_membership(target, members, nonmember):
    from typing import Annotated

    leaf = Annotated[target, OneOf(*members)]
    model = type("Membership", (ValidationModel,), {
        "__annotations__": {"selected": leaf, "items": list[leaf]},
    })
    schema = model.compile()
    row = {"selected": members[0], "items": list(members)}
    payload = json.dumps([row]).encode()
    assert schema.validate_json(payload).valid
    report, normalized = schema.coerce_json(payload)
    assert report.valid and normalized == [row]

    bad = json.dumps([{"selected": nonmember, "items": [nonmember]}]).encode()
    report, output = schema.coerce_json(bad)
    assert output is None
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("not_in_set", ("selected",)), ("not_in_set", ("items", 0)),
    ]


def test_nested_json_report_releases_gil():
    from test_phase_07_oracle import assert_thread_runs_during

    schema = JsonItems.compile()
    large = b'[{"items":[' + b"1," * 300_000 + b"-1,-2]}]"
    report = assert_thread_runs_during(lambda: schema.validate_json(large))
    assert report.error_count == 2
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("out_of_range", ("items", 300_000)),
        ("out_of_range", ("items", 300_001)),
    ]
