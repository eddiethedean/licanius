"""Regressions for the reader, settings and migration fixes."""

import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Annotated

import licanius as lc
import pytest

from benchmarks.run_phase_12 import retained_plan_bytes


@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_clipped_json_alias_is_never_resolved_as_another_field(operation):
    long_name = "a" * 500
    prefix = long_name[:245]

    class Detail(lc.ValidationModel):
        amount: Annotated[int, lc.Alias(long_name)]
        price: Annotated[int, lc.Alias(prefix)]

    class Row(lc.ValidationModel):
        data: Detail

    for fields, expected in (
        ({long_name: "bad", prefix: 1}, "type_mismatch"),
        ({prefix: 1}, "missing_field"),
        ({"amount": 2, prefix: 1}, "forbidden_name"),
    ):
        reader = lc.json.read(json.dumps([{"data": fields}]).encode())
        result = getattr(reader, operation)(Row)
        report = result if operation == "validate" else result[0]
        issue, = report.errors
        assert (issue.code, issue.path, issue.path_truncated) == (expected, ("data", "amount"), False)


def test_clipped_json_item_predicate_retains_its_logical_path_and_rule_id():
    alias = "items" * 100

    class Item(lc.ValidationModel):
        quantity: int
        minimum: int

    class Row(lc.ValidationModel):
        items: Annotated[list[Item], lc.Alias(alias)]

    predicate = lc.ItemPredicate(
        "minimum_order", lc.FieldRef("items"), lc.Compare(lc.FieldRef("quantity"), ">=", lc.FieldRef("minimum")),
    )
    schema = Row.compile(predicates=(predicate,))
    source = json.dumps([{alias: [{"quantity": 1, "minimum": 2}]}]).encode()
    issue, = lc.json.read(source).validate(schema).errors
    assert (issue.path, issue.rule_id, issue.path_truncated) == (("items", 0), "minimum_order", False)


def test_redeclaring_settings_keeps_base_rules_and_builtin_validators():
    class Parent(lc.records.Settings):
        size: Annotated[int, lc.Gt(0)] = 10

    class NewDefault(Parent):
        size: int = 1
        max_rows: int | None = 10

    class Tightened(NewDefault):
        size: Annotated[int, lc.Gt(2), lc.Le(4)] = 3

    assert Tightened().size == 3
    with pytest.raises(lc.InvalidOptionError, match="NewDefault.size fails lower_bound"):
        NewDefault(size=0)
    for bad in (0, 2, 5):
        with pytest.raises(lc.InvalidOptionError, match="Tightened.size fails"):
            replace(Tightened(), size=bad)
    with pytest.raises(lc.InvalidOptionError, match="max_rows"):
        replace(NewDefault(), max_rows=-1)


class Payload(lc.records.Model):
    data = lc.List(lc.Int64()).format(lc.json.JsonFormat())


@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_invalid_embedded_unicode_reports_the_checked_reservation(operation):
    reader = lc.records.read([{"data": "x" * 200_000 + "\ud800"}])
    result = getattr(reader, operation)(Payload)
    report = result if operation == "validate" else result[0]
    assert [issue.code for issue in report.errors] == ["invalid_json"]
    budget = report.workspace.managed_bytes
    result = getattr(reader, operation)(Payload, options=lc.ValidationOptions(max_workspace_bytes=budget))
    repeated = result if operation == "validate" else result[0]
    assert repeated.errors == report.errors and repeated.workspace.managed_bytes == budget
    with pytest.raises(lc.MemoryBudgetError) as caught:
        getattr(reader, operation)(Payload, options=lc.ValidationOptions(max_workspace_bytes=budget - 1))
    assert caught.value.required_bytes == budget


@pytest.mark.parametrize("canonical", [False, True])
def test_json_capability_path_uses_python_names_on_all_operations(canonical):
    class Encoded(lc.arrow.Model, extra="ignore" if canonical else "forbid"):
        country: Annotated[lc.UInt64, lc.arrow.Dictionary(lc.UInt8), lc.Alias("countryCode")]

    reader = lc.json.read(b"unread source")
    for operation in ("validate", "normalize"):
        support = reader.check_support(Encoded, operation=operation).reason
        assert support.path == ("country",)
        assert reader.estimate_workspace(Encoded, operation=operation) == support
        result = getattr(reader, operation)(Encoded)
        assert (result if operation == "validate" else result[0]).unsupported == support


def test_json_only_settings_encode_unicode_without_expanding_it(monkeypatch):
    monkeypatch.setitem(sys.modules, "licanius_records", None)
    monkeypatch.setitem(sys.modules, "licanius_arrow", None)
    from licanius_api import _providers

    # The schema checker and selected operation must both take the JSON route.
    provider_module = _providers._provider_module

    def json_only(name):
        if name != "json":
            raise ImportError(name)
        return provider_module(name)

    monkeypatch.setattr(_providers, "_provider_module", json_only)
    adapter_for = _providers.adapter_for

    def json_adapter_only(name):
        if name != "json":
            raise ImportError(name)
        return adapter_for(name)

    monkeypatch.setattr(_providers, "adapter_for", json_adapter_only)

    class Label(lc.json.Settings):
        text: Annotated[str, lc.MinLength(1)]

    assert Label(text="é" * 50_000).text == "é" * 50_000
    assert Label(text="🍒" * 50_000).text == "🍒" * 50_000
    with pytest.raises(lc.InvalidOptionError, match="min_length"):
        Label(text="")


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [("count", -(1 << 63) - 1, "out_of_range"), ("count", 1 << 63, "out_of_range"),
     ("ratio", float("inf"), "non_finite"), ("ratio", float("nan"), "non_finite"),
     ("label", "\ud800", "invalid_unicode")],
)
def test_plain_settings_check_scalar_domains(field, value, code):
    class Settings(lc.records.Settings):
        count: int = 0
        ratio: float = 0.0
        label: str = "a"

    with pytest.raises(lc.InvalidOptionError, match=f"Settings.{field} fails {code}"):
        replace(Settings(), **{field: value})


def test_alias_benchmark_counts_retained_direct_plans():
    class Row(lc.ValidationModel):
        quantity: Annotated[int, lc.Alias("qty"), lc.Ge(1)]

    model = Row.compile()
    assert retained_plan_bytes(model) == (0, 0)
    assert lc.json.read(b'[{"qty":1}]').validate(model).valid
    shallow, native = retained_plan_bytes(model)
    assert shallow > 0
    assert native == model._wire("direct").plans.retained_rule_bytes() > 0


def test_rule_reference_migration_uses_python_names():
    class Row(lc.ValidationModel):
        quantity: Annotated[int, lc.Alias("qty")]

    assert "Python field names" in lc.FieldRef.__doc__
    Row.compile(dataset_rules=(lc.Monotonic("ordered", lc.FieldRef("quantity")),))
    with pytest.raises(lc.SchemaError, match="one literal Python field name"):
        Row.compile(dataset_rules=(lc.Monotonic("ordered", lc.FieldRef("quantity", "qty")),))
    with pytest.raises(lc.SchemaError, match="unknown"):
        Row.compile(dataset_rules=(lc.Monotonic("ordered", lc.FieldRef("qty")),))


def test_workspace_reference_documents_unknown_estimates():
    root = Path(__file__).resolve().parents[1]
    api = (root / "docs" / "API.md").read_text(encoding="utf-8")
    resources = (root / "docs" / "guide" / "RESOURCES.md").read_text(encoding="utf-8")
    estimate = lc.records.read([]).estimate_workspace(Payload)
    assert (estimate.required_bytes, estimate.categories, estimate.estimate) == (None, (), "unknown")
    assert r"required_bytes: int \| None" in api and "| `unknown` |" in api
    assert '`estimate="unknown"`' in resources and "`required_bytes=None`" in resources
