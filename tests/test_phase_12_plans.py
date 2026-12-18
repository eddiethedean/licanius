"""Verify declaration checking and execution plan lifetime independently."""

from _legacy import legacy
import gc
import weakref
from typing import Annotated

import licanius as lc
import licanius_records
import pytest
from licanius_api import _providers


def test_compile_checks_declaration_and_defers_execution(monkeypatch):
    prepare = licanius_records._plan
    prepared = []

    def track(description, interval_types):
        prepared.append(description)
        return prepare(description, interval_types)

    monkeypatch.setattr(licanius_records, "_plan", track)

    class Order(lc.ValidationModel):
        qty: int

    class Invalid(lc.ValidationModel):
        label: Annotated[str, lc.Pattern("(")]

    schema = Order.compile()
    assert not prepared
    with pytest.raises(lc.SchemaError):
        Invalid.compile()
    assert not prepared
    assert legacy(schema).validate_row({"qty": 3}).valid
    assert not legacy(schema).validate_row({"qty": "3"}).valid
    assert legacy(schema).validate_row({"qty": "3"}, coerce=True).valid
    assert len(prepared) == 1
    assert legacy(schema).validate_row({"qty": 3}).valid
    assert len(prepared) == 1
    Order.clear_schema_cache()
    replacement = Order.compile()
    assert replacement is not schema
    assert len(prepared) == 1
    assert legacy(replacement).validate_row({"qty": 3}).valid
    assert len(prepared) == 2


def test_preparation_retries_and_snapshot_releases(monkeypatch):
    prepare = licanius_records._plan
    calls = 0

    def fail_once(description, interval_types):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise MemoryError("injected preparation failure")
        return prepare(description, interval_types)

    monkeypatch.setattr(licanius_records, "_plan", fail_once)

    def model_refs():
        class Model(lc.ValidationModel):
            qty: int

        compiled = Model.compile()
        with pytest.raises(MemoryError, match="injected"):
            legacy(compiled).validate_row({"qty": 3})
        source = ({"qty": qty} for qty in [1, 2])
        source_ref = weakref.ref(source)
        assert legacy(compiled).validate_rows(source).valid and calls == 2
        return weakref.ref(Model), weakref.ref(compiled), source_ref

    model, schema, source = model_refs()
    gc.collect()
    assert model() is None and schema() is None and source() is None


def test_plan_cache_is_bounded_and_versioned():
    class Marker:
        pass

    plans = _providers.PlanCache()
    refs = []
    for cap in range(_providers.PLAN_CACHE_SIZE + 13):
        key = _providers.PlanKey("arrow", 1, "validate", (("max_errors", cap),))
        marker = plans.get(key, Marker)
        refs.append(weakref.ref(marker))
        assert plans.get(key, Marker) is marker
    gc.collect()
    assert sum(ref() is not None for ref in refs) == _providers.PLAN_CACHE_SIZE
    assert plans.get(_providers.PlanKey("arrow", 2, "validate", key.options), Marker) is not marker
    assert plans.get(_providers.PlanKey("arrow", 1, "coerce", key.options), Marker) is not marker

@pytest.mark.parametrize("adapter", ["records", "json", "arrow"])
def test_native_schema_is_shared_across_operation_cache_eviction(monkeypatch, adapter):
    from importlib import import_module

    provider = import_module(f"licanius_{adapter}")
    prepare = provider._plan
    prepared = []

    def track(*args):
        plan = prepare(*args)
        prepared.append(plan)
        return plan

    monkeypatch.setattr(provider, "_plan", track)

    class Label(lc.ValidationModel):
        name: Annotated[str, lc.Pattern("[a-z]+")]

    schema = Label.compile()
    mode = "rows" if adapter == "records" else adapter
    for cap in range(_providers.PLAN_CACHE_SIZE + 2):
        assert legacy(schema).check_support(adapter=adapter, max_errors=cap).supported
    legacy(schema).estimate_workspace(mode=mode)
    assert len(prepared) == 1
    assert schema._plans.retained_rule_bytes() == prepared[0].retained_rule_bytes > 0
