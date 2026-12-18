"""Shared semantic cases for the installed format routes and substitute providers."""

from _legacy import legacy
import json
import random
from typing import Annotated

import licanius as lc
import pytest

CAPS = (0, 1, 100, 1000)
SEED = 120031


class Line(lc.ValidationModel):
    ordered: Annotated[lc.Int64, lc.Alias("qty.ordered")]
    shipped: lc.Int64 | None
    price: Annotated[lc.Int64, lc.Ge(0)]


class Order(lc.ValidationModel):
    lines: list[Line | None] | None


class Quantity(lc.ValidationModel):
    qty: Annotated[lc.Int64, lc.Ge(1)]


RULES = (
    lc.ItemPredicate(
        "shipment",
        lc.FieldRef("lines"),
        lc.Compare(lc.FieldRef("shipped"), "<=", lc.FieldRef("ordered")),
    ),
)


def seeded_orders():
    rng = random.Random(SEED)
    return [
        {"lines": None if i % 13 == 0 else [
            None if rng.randrange(6) == 0 else {
                "price": rng.randrange(-2, 3),
                "shipped": None if rng.randrange(5) == 0 else rng.randrange(6),
                "qty.ordered": rng.randrange(6),
            }
            for _ in range(i % 7)
        ]}
        for i in range(89)
    ]


def order_oracle(rows):
    expected = []
    for row, order in enumerate(rows):
        for index, item in enumerate(order["lines"] or []):
            if item is None:
                continue
            path = ("lines", index)
            if item["shipped"] is not None and item["shipped"] > item["qty.ordered"]:
                expected.append((row, path, "predicate_failed", "shipment"))
            if item["price"] < 0:
                expected.append((row, (*path, "price"), "lower_bound", None))
    return expected


def assert_result(payload, expected, count, cap):
    assert type(payload["rows_examined"]) is int and payload["rows_examined"] == count
    assert type(payload["error_count"]) is int and payload["error_count"] == len(expected)
    assert tuple(
        (e["row"], e["path"], e["code"], e["rule_id"]) for e in payload["errors"]
    ) == tuple(expected[:cap])


@pytest.mark.parametrize("cap", CAPS)
@pytest.mark.parametrize("route", ["records", "json", "arrow"])
def test_shared_nested_conformance(cap, route):
    rows = seeded_orders()
    schema = Order.compile(predicates=RULES)
    expected = order_oracle(rows)
    match route:
        case "records":
            report = legacy(schema).validate_rows(iter(rows), max_errors=cap, summarize=True)
        case "json":
            report = legacy(schema).validate_json(json.dumps(rows).encode(), max_errors=cap)
        case "arrow":
            pa = pytest.importorskip("pyarrow")
            fields = [("qty.ordered", pa.int64()), ("shipped", pa.int64()), ("price", pa.int64())]
            column = pa.array([r["lines"] for r in rows], type=pa.list_(pa.struct(fields)))
            batch = pa.record_batch([column], names=["lines"])
            batches = [batch.slice(0, 17), batch.slice(17, 0), batch.slice(17)]
            reader = pa.RecordBatchReader.from_batches(batch.schema, batches)
            report = legacy(schema).validate_many(reader, max_errors=cap, workers=4, summarize=True)
    assert report.valid == (not expected)
    assert report.truncated == (len(expected) > cap)
    errors = [
        {"row": e.row, "path": e.path, "code": e.code, "rule_id": e.rule_id}
        for e in report.errors
    ]
    assert_result(
        {"rows_examined": report.rows_examined, "error_count": report.error_count, "errors": errors},
        expected, len(rows), cap,
    )
    if route == "json":
        assert report.failure_summary is None
    else:
        assert sum(bucket.count for bucket in report.failure_summary) == len(expected)


class Untouchable:
    def __iter__(self):
        pytest.fail("unexpected record access")

    def __arrow_c_array__(self, requested_schema=None):
        pytest.fail("unexpected Arrow array export")

    def __arrow_c_stream__(self, requested_schema=None):
        pytest.fail("unexpected Arrow stream export")


@pytest.mark.parametrize("adapter", ["records", "arrow"])
def test_no_source_access_on_known_budget_failure(adapter):
    schema = Quantity.compile()
    validate = legacy(schema).validate_rows if adapter == "records" else legacy(schema).validate_many
    with pytest.raises(lc.MemoryBudgetError):
        validate(Untouchable(), memory_budget=0)


def test_records_extra_pull_is_bounded():
    observed = []

    def source():
        for qty in (3, 0, -1):
            observed.append(qty)
            yield {"qty": qty}

    with pytest.raises(lc.LimitExceededError) as error:
        legacy(Quantity.compile()).validate_rows(source(), max_rows=1, max_errors=0)
    assert error.value.limit_name == "max_rows"
    assert observed == [3, 0]


def run_prepared_case(adapter, schema, source, expected, *, supported):
    from licanius_api._adapter_protocol import Unsupported

    plan = adapter.validate(schema, {"max_errors": 100})
    assert isinstance(plan, Unsupported) == (not supported)
    if callable(plan):
        assert_result(plan(source), expected, 1, 100)


@pytest.mark.parametrize(
    "mutation", ["skip", "count", "reorder", "malformed", "capability", "advertised"]
)
def test_conformance_rejects_faulty_providers(mutation):
    protocol = pytest.importorskip(
        "licanius_api._adapter_protocol", reason="substitute-provider contract targets Phase 0.12",
    )
    from licanius_api._compiler import describe_model

    expected = [
        (0, ("lines", 0), "predicate_failed", "shipment"),
        (0, ("lines", 0, "price"), "lower_bound", None),
    ]
    supported = mutation != "advertised"

    def prepare(schema, options):
        if mutation == "capability":
            return protocol.Unsupported("item_predicate")
        errors = [
            {"row": row, "path": path, "code": code, "rule_id": rule_id}
            for row, path, code, rule_id in expected
        ]
        if mutation == "skip":
            errors.pop(0)
        if mutation == "reorder":
            errors.reverse()
        if mutation == "malformed":
            errors[0].pop("code")
        count = len(expected) if mutation != "count" else 0
        return lambda source: {"rows_examined": 1, "error_count": count, "errors": errors}

    adapter = protocol.Adapter("records", protocol.ADAPTER_PROTOCOL, prepare)
    with pytest.raises((AssertionError, KeyError)):
        run_prepared_case(
            adapter, describe_model(Order, lc.ValidationModel), Untouchable(), expected,
            supported=supported,
        )
