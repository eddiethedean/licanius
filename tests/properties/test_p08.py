"""Independent prefix and ownership checks for the single-pass reader kernels."""

import json
from typing import Annotated
from unittest.mock import patch

import licanius as lc
import pytest
from hypothesis import example, given, strategies as st
from licanius_api import _routes


class Product(lc.ValidationModel):
    quantity: Annotated[int, lc.Ge(1)]


class Order(lc.ValidationModel):
    products: list[Product]


class Shipment(lc.ValidationModel, extra="ignore"):
    products: Annotated[list[Product], lc.Alias("p", accept=("items",))]
    tail: Annotated[int, lc.Ge(1)]


@given(st.lists(st.integers(-1, 2), max_size=32), st.integers(0, 35))
@example([0, 1, 1, 1], 1)
def test_singleton_nested_records(values, cap):
    row = {"products": [{"quantity": value} for value in values]}
    reader = lc.records.read([row, row])
    options = lc.ValidationOptions(max_errors=cap)
    expected = [(r, ("products", i, "quantity")) for r in (0, 1) for i, v in enumerate(values) if v < 1]
    report = reader.validate(Order, options=options)
    assert report.error_count == len(expected)
    assert [(issue.row, issue.path) for issue in report.errors] == expected[:cap]
    assert all(issue.message == "Value must be at least 1." for issue in report.errors)
    assert len({id(issue._description) for issue in report.errors}) <= 1
    assert reader.normalize(Order, options=options)[0].errors == report.errors


@given(st.permutations(("p", "tail", "items", "skip")), st.integers(0, 8), st.booleans())
@example(["p", "tail", "skip", "items"], 2, False)
def test_late_conflict_releases_the_provisional_prefix(keys, cap, coerce):
    row = {key: ([{"quantity": 0}] * 100 if key in ("items", "p") else 0) for key in keys}
    source = json.dumps([row] * 3).encode()
    reader = lc.json.read(source)
    opts = lc.ValidationOptions(max_errors=cap)
    second = [key for key in keys if key in ("p", "items")][1]
    expected = [(r, name, code, spelling) for r in range(3) for name, code, spelling in (
        ("products", "duplicate_field", second), ("tail", "lower_bound", None),
    )]
    for operation in ("validate", "normalize"):
        required = reader.estimate_workspace(Shipment, operation=operation, coerce=coerce, options=opts).required_bytes
        with patch.object(_routes, "_call", wraps=_routes._call) as execute:
            result = getattr(reader, operation)(Shipment, options=opts, coerce=coerce)
        assert execute.call_count == 1 and execute.call_args.args[1] is source
        report, output = result if operation == "normalize" else (result, None)
        assert output is None and report.error_count == len(expected)
        assert [(e.row, e.field, e.code, e.source_name) for e in report.errors] == expected[:cap]
        assert report.workspace.managed_bytes == required
        with pytest.raises(lc.MemoryBudgetError):
            getattr(reader, operation)(Shipment, coerce=coerce, options=lc.ValidationOptions(
                max_errors=cap, max_workspace_bytes=required - 1,
            ))


@given(st.integers(0, 20), st.booleans(), st.booleans())
@example(1, False, True)
def test_json_overflow_still_finishes_validation(rows, coerce, nested):
    valid = {"products": [{"quantity": 1}]} if nested else {"quantity": 1}
    invalid = {"products": [{"quantity": 0}]} if nested else {"quantity": 0}
    model = Order if nested else Product
    source = json.dumps([valid] * rows + [invalid]).encode()
    with patch.object(_routes, "_call", wraps=_routes._call) as execute:
        report, data = lc.json.read(source).normalize(model, coerce=coerce, max_output_bytes=64)
    assert execute.call_count == 1 and data is None
    assert report.error_count == 1 and report.errors[0].row == rows
    with pytest.raises(lc.JsonDocumentError):
        lc.json.read(source + b"!").normalize(model, coerce=coerce, max_output_bytes=64)


@given(st.integers(0, 3), st.booleans())
@example(1, True)
def test_arrow_metadata_packed_directly(cap, summarize):
    pa = pytest.importorskip("pyarrow")
    batch = pa.record_batch([pa.array(["1"])], names=["quantity"])
    reader = lc.arrow.read(batch)
    options = lc.ValidationOptions(max_errors=cap, summarize=summarize)
    with patch.object(_routes, "_call", wraps=_routes._call) as execute:
        report = reader.check_schema(Product, batch.schema, options=options)
    operation, source = execute.call_args.args
    raw = operation(source)
    assert type(raw) is tuple and raw[:2] == ("metadata", 1)
    assert len(raw[2]) == min(cap, 1)
    assert all(type(item) is tuple and len(item) == 6 for item in raw[2])
    assert reader.validate(Product, options=options).errors == report.errors


@given(st.permutations(("p", "tail", "ignored")), st.sampled_from(("python", "alias")))
@example(["tail", "p", "ignored"], "python")
def test_unordered_json_output_follows_model_order(keys, names):
    row = {key: [{"quantity": 1}] if key == "p" else 1 for key in keys}
    report, data = lc.json.read(json.dumps([row]).encode()).normalize(Shipment, names=names)
    assert report.valid and list(data[0]) == ["p" if names == "alias" else "products", "tail"]


@given(st.integers(-10, 10), st.text(alphabet="abcd", min_size=1, max_size=10))
@example(0, "suffix")
def test_arrow_schema_identity_never_caches_values_or_truncated_names(value, suffix):
    import gc
    import weakref

    pa = pytest.importorskip("pyarrow")
    batch = pa.record_batch([pa.array([value])], names=["quantity"])
    ref = weakref.ref(batch.schema)
    with patch.object(_routes, "_arrow_probe", wraps=_routes._arrow_probe) as probe:
        for _ in range(2):
            assert lc.arrow.read(batch).validate(Product).valid == (value >= 1)
        assert probe.call_count == 1
    other = pa.record_batch([pa.array([1 - value])], schema=batch.schema)
    assert lc.arrow.read(other).validate(Product).valid == (value < 1)
    del other, batch
    gc.collect()
    assert ref() is None
    invalid = pa.record_batch([pa.array([1])], names=["quantity\0" + suffix])
    for _ in range(2):
        with pytest.raises(lc.UnsupportedInputError):
            lc.arrow.read(invalid).validate(Product)


@given(st.integers(1, 1000), st.integers(0, 8))
@example(123, 8)
def test_descriptions_only_expose_permitted_parameters(limit, cap):
    class Row(lc.ValidationModel):
        a: Annotated[int, lc.Ge(limit)]
        b: Annotated[int, lc.Ge(limit)]
        c: Annotated[float, lc.Ge(float(limit))]
        hidden: Annotated[int, lc.Range(limit, limit)]
        text: Annotated[str, lc.ExactByteLength(limit)]
        interval: Annotated[lc.DayTimeInterval, lc.Component("days", lc.Ge(limit))]

    row = dict(a=0, b=0, c=0.0, hidden=0, text="", interval=lc.DayTimeInterval(0, 0))
    report = lc.records.read([row]).validate(Row, options=lc.ValidationOptions(max_errors=cap))
    assert report.error_count == 6 and len(report.errors) == min(6, cap)
    if cap >= 3:
        a, b, c = report.errors[:3]
        assert a._description is b._description and a._description is not c._description
        assert a.message == b.message == c.message == f"Value must be at least {limit}."
    if cap >= 4:
        assert report.errors[3]._description is None
        assert str(limit) not in report.errors[3].message
    if cap >= 5:
        assert report.errors[4].message == f"UTF-8 length must be exactly {limit} byte{'s' if limit != 1 else ''}."
    if cap >= 6:
        assert report.errors[5].message == f"Value must be at least {limit}."
