"""Handwritten fixture expectations and a schema-independent recursive oracle."""

from __future__ import annotations

import licanius as lc
from copy import deepcopy
import json
import random
import sys
import threading
from time import monotonic
from typing import Annotated

import pytest

from licanius import MaxLength, PositiveInt, ValidationModel
from test_phase_07_rows import Order, OrderDict, VALID


class Item(ValidationModel):
    quantity: PositiveInt | None


class Mixed(ValidationModel):
    items: Annotated[list[Item | None], MaxLength(2)] | None
    other: Item


# The reference specification is deliberately handwritten. It uses neither the
# Licanius declaration compiler nor its descriptors, rules, or diagnostic types.
ITEM_SPEC = ("object", True, (("quantity", ("integer", True, None)),))
RECORD_SPEC = ("object", False, (
    ("items", ("list", True, ITEM_SPEC)),
    ("other", ("object", False, ITEM_SPEC[2])),
))


def reference(value, spec, path=()):
    kind, nullable, children = spec
    if value is None and path:
        if not nullable:
            yield "null_not_allowed", path
        return
    if kind == "object":
        if type(value) is not dict:
            yield ("type_mismatch" if path else "invalid_row"), path
            return
        for name, child_spec in children:
            if name in value:
                yield from reference(value[name], child_spec, path + (name,))
            else:
                yield "missing_field", path + (name,)
        known = {name for name, _ in children}
        for name in value:
            if type(name) is not str:
                yield "invalid_key", path
            elif name not in known:
                yield "extra_field", path + (name,)
    elif kind == "list":
        if type(value) is not list:
            yield "type_mismatch", path
            return
        if len(value) > 2:
            yield "max_length", path
        for index, child in enumerate(value):
            yield from reference(child, children, path + (index,))
    elif type(value) is not int:
        yield "type_mismatch", path
    elif value <= 0:
        yield "lower_bound", path


def _mixed_rows():
    rng = random.Random(80427)
    leaves = (None, "", True, 0, -1, 2, "2")

    def item():
        options = (None, 17, {}, {"quantity": rng.choice(leaves)}, {"quantity": 1, "extra": 2})
        return rng.choice(options)

    for _ in range(1200):
        options = (None, {}, False, [item() for _ in range(rng.randrange(5))])
        row = {}
        if rng.randrange(5):
            row["other"] = item()
        if rng.randrange(5):
            row["items"] = rng.choice(options)
        if rng.randrange(4) == 0:
            row["unknown"] = {"unused": True}
        yield rng.choice([row, row, row, None, []])


@pytest.mark.parametrize("reverse", (False, True))
def test_seeded_nested_reference_parity(reverse):
    rows = list(_mixed_rows())
    if reverse:
        rows = [
            dict(reversed(tuple(row.items()))) if type(row) is dict else row
            for row in rows
        ]
    payload = json.dumps(rows, ensure_ascii=False).encode()
    expected = [
        (index, code, path[:-1] if code == "extra_field" else path)
        for index, row in enumerate(rows)
        for code, path in reference(row, RECORD_SPEC)
    ]
    schema = Mixed.compile()
    for cap in (0, 1, 100, len(expected) + 1):
        for report in (
            lc.records.read(rows).validate(schema, options=lc.ValidationOptions(max_errors=cap)),
            lc.json.read(payload).validate(schema, options=lc.ValidationOptions(max_errors=cap)),
        ):
            assert (report.rows_examined, report.error_count) == (len(rows), len(expected))
            assert [(issue.row, issue.code, issue.path) for issue in report.errors] == expected[:cap]
            assert report.truncated == (len(expected) > cap)


class LengthOrder(ValidationModel):
    items: Annotated[list[PositiveInt | None], MaxLength(1)] | None


def test_nested_length_and_child_precedence():
    schema = LengthOrder.compile()
    row = {"items": [None, 0]}
    payload = b'[{"items":[null,0]}]'
    expected = [("max_length", ("items",)), ("lower_bound", ("items", 1))]
    for cap in (0, 1, 8):
        for report in (
            lc.records.read_one(row).validate(schema, options=lc.ValidationOptions(max_errors=cap)),
            lc.records.read([row]).validate(schema, options=lc.ValidationOptions(max_errors=cap)),
            lc.records.read([row]).validate(schema, coerce=True, options=lc.ValidationOptions(max_errors=cap)),
            lc.json.read(payload).validate(schema, options=lc.ValidationOptions(max_errors=cap)),
            lc.json.read(payload).validate(schema, coerce=True, options=lc.ValidationOptions(max_errors=cap)),
        ):
            assert report.error_count == 2
            assert [(issue.code, issue.path) for issue in report.errors] == expected[:cap]

        for report, output in (
            lc.records.read([row]).normalize(schema, coerce=True, options=lc.ValidationOptions(max_errors=cap)),
            lc.json.read(payload).normalize(schema, coerce=True, options=lc.ValidationOptions(max_errors=cap)),
        ):
            assert output is None and report.error_count == 2
            assert [(issue.code, issue.path) for issue in report.errors] == expected[:cap]
    assert lc.records.read_one({'items': None}).validate(schema).valid
    assert lc.json.read(b'[{"items":null}]').validate(schema).valid


class LengthTree(ValidationModel):
    items: Annotated[list[Annotated[list[PositiveInt], MaxLength(1)]], MaxLength(1)]


def test_nested_list_rules_precede_children_when_prefix_is_full():
    schema = LengthTree.compile()
    payload = b'[{"items":[[0]]},{"items":[[0,0],[0]]}]'
    expected = [
        (0, "lower_bound", ("items", 0, 0)),
        (1, "max_length", ("items",)),
        (1, "max_length", ("items", 0)),
        (1, "lower_bound", ("items", 0, 0)),
        (1, "lower_bound", ("items", 0, 1)),
        (1, "lower_bound", ("items", 1, 0)),
    ]
    for cap in (0, 1, 2, 3, 4, 100):
        normalized_report, output = lc.json.read(payload).normalize(
            schema, coerce=True, options=lc.ValidationOptions(max_errors=cap)
        )
        assert output is None
        for report in (
            normalized_report,
            lc.json.read(payload).validate(schema, options=lc.ValidationOptions(max_errors=cap)),
            lc.json.read(payload).validate(schema, coerce=True, options=lc.ValidationOptions(max_errors=cap)),
        ):
            assert report.error_count == len(expected)
            assert report.truncated == (len(expected) > cap)
            assert [(issue.row, issue.code, issue.path) for issue in report.errors] == expected[:cap]


def test_capped_json_keeps_ancestor_paths_through_object_replay():
    class Pair(ValidationModel):
        left: LengthTree
        right: PositiveInt

    schema = Pair.compile()
    payload = (
        br'[{"left":{"items":[[1]]},"right":1},'
        br'{"right":0,"left":{"\u0065xtra":1,"items":[[0,0],[0]],"other":1},"outer":1}]'
    )
    expected = [
        (1, 0, "max_length", ("left", "items")),
        (1, 0, "max_length", ("left", "items", 0)),
        (1, 0, "lower_bound", ("left", "items", 0, 0)),
        (1, 0, "lower_bound", ("left", "items", 0, 1)),
        (1, 0, "lower_bound", ("left", "items", 1, 0)),
        (1, None, "extra_field", ("left",)),
        (1, None, "extra_field", ("left",)),
        (1, 1, "lower_bound", ("right",)),
        (1, None, "extra_field", ()),
    ]
    for cap in (0, 1, 2, 3, 6, 7, 8, 9, 100):
        converted, output = lc.json.read(payload).normalize(
            schema, coerce=True, options=lc.ValidationOptions(max_errors=cap)
        )
        assert output is None
        for report in (converted, lc.json.read(payload).validate(schema, options=lc.ValidationOptions(max_errors=cap))):
            assert (report.rows_examined, report.error_count) == (2, len(expected))
            assert report.truncated is (len(expected) > cap)
            assert [e.source_name for e in report.errors if e.code == "extra_field"] == [
                name for pos, name in ((5, "extra"), (6, "other"), (8, "outer")) if pos < cap
            ]
            assert [
                (issue.row, issue.field_index, issue.code, issue.path) for issue in report.errors
            ] == expected[:cap]


class ModelWrapper(ValidationModel):
    order: Order


class DictWrapper(ValidationModel):
    order: OrderDict


def order_fixtures(case):
    first = deepcopy(VALID)
    if case in ("late-child", "capped"):
        second = deepcopy(first)
        second["id"] += 1
        second["products"][1]["quantity"] = 0
        expected = [(1, "lower_bound", ("products", 1, "quantity"))]
        if case == "capped":
            second["quantities"][1][1] = -1
            expected.append((1, "lower_bound", ("quantities", 1, 1)))
        return [first, second], expected
    if case == "coerce":
        first["products"][1]["quantity"] = "2"
        return [first], [(0, "type_mismatch", ("products", 1, "quantity"))]
    if case == "alias":
        address = first["shipping_address"]
        address["postal_code"] = address.pop("postalCode")
        return [first], [
            (0, "forbidden_name", ("shipping_address", "postal_code")),
        ]
    assert case == "valid"
    return [first], []


@pytest.mark.parametrize("case", ("valid", "late-child", "capped", "coerce", "alias"))
def test_nested_wrapped_model_typed_dict_parity(case):
    orders, inner_findings = order_fixtures(case)
    rows = [{"order": order} for order in orders]
    payload = json.dumps(rows, ensure_ascii=False).encode()
    for schema in (ModelWrapper.compile(), DictWrapper.compile()):
        findings = inner_findings
        if case == "alias" and schema.model_name == "DictWrapper":
            # A TypedDict key has no alias, so the Python spelling is an ordinary extra.
            findings = [
                (0, "missing_field", ("shipping_address", "postalCode")),
                (0, "extra_field", ("shipping_address",)),
            ]
        expected = [(index, code, ("order", *path)) for index, code, path in findings]
        for cap in (0, 1, 100):
            for report in (
                lc.records.read(rows).validate(schema, options=lc.ValidationOptions(max_errors=cap)),
                lc.json.read(payload).validate(schema, options=lc.ValidationOptions(max_errors=cap)),
            ):
                assert (report.rows_examined, report.error_count) == (len(rows), len(expected))
                assert [(issue.row, issue.code, issue.path) for issue in report.errors] == expected[:cap]
        for index, row in enumerate(rows):
            report = lc.records.read_one(row).validate(schema)
            assert [(issue.code, issue.path) for issue in report.errors] == [
                (code, path) for i, code, path in expected if i == index
            ]
        row_report, py_output = lc.records.read(rows).normalize(schema, coerce=True, names="alias")
        json_report, json_output = lc.json.read(payload).normalize(schema, coerce=True, names="alias")
        assert row_report.valid == json_report.valid == (case in ("valid", "coerce"))
        # 0.13 normalization returns fresh containers on every route.
        if case == "valid":
            assert py_output == rows and json_output == [{"order": VALID}]
            assert py_output is not rows and py_output[0]["order"] is not orders[0]
        elif case == "coerce":
            original, converted = orders[0], py_output[0]["order"]
            assert py_output == json_output == [{"order": VALID}]
            assert py_output is not rows and py_output[0] is not rows[0] and converted is not original
            assert converted["products"] is not original["products"]
            assert all(converted[key] is not original[key] for key in ("shipping_address", "products"))
            assert original["products"][1]["quantity"] == "2"
        else:
            assert py_output is None and json_output is None


def assert_thread_runs_during(validate):
    ready, started = threading.Event(), threading.Event()
    timestamps = []

    def observe():
        ready.set()
        started.wait()
        timestamps.append(monotonic())

    thread = threading.Thread(target=observe)
    thread.start()
    assert ready.wait(10)
    switch_interval = sys.getswitchinterval()
    try:
        # Keep the event notification and native call in the same interpreter
        # time slice. Progress should occur during a detached part of the call.
        sys.setswitchinterval(1.0)
        before = monotonic()
        started.set()
        report = validate()
        after = monotonic()
    finally:
        sys.setswitchinterval(switch_interval)
        thread.join(timeout=10)
    assert not thread.is_alive()
    assert len(timestamps) == 1
    assert before <= timestamps[0] <= after
    return report
