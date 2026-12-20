"""Exercise the reader and adapter boundaries independently of the engine."""

import json
from datetime import date
from types import SimpleNamespace
from typing import Annotated

import licanius as lc
import pytest
from hypothesis import example, given, strategies as st
from licanius_api import _providers
from licanius_api._adapter_operations import OPERATIONS
from licanius_api._execution import check_data


@given(st.sampled_from(tuple(OPERATIONS)), st.sampled_from([None, 0, False, "validate"]), st.data())
def test_only_complete_providers_are_admitted(adapter, replacement, data):
    methods = dict.fromkeys(OPERATIONS[adapter], lambda: None)
    provider = SimpleNamespace(name=adapter, version=2, **methods)
    assert _providers._checked_adapter(provider, adapter) is provider
    operation = data.draw(st.sampled_from(OPERATIONS[adapter]))
    setattr(provider, operation, replacement)
    with pytest.raises(ImportError):
        _providers._checked_adapter(provider, adapter)


@given(st.integers(0, 10_000), st.integers(1, 8))
def test_tag_cannot_be_replaced_by_an_external_worker_count(rows, workers):
    payload = ("data", rows, 0, (), 0, (), 1, (), None)
    assert check_data(payload, 0, workers).rows == rows
    with pytest.raises(lc.AdapterProtocolError):
        check_data((rows, 0, (), 0, (), workers, 1, (), None), 0, workers)


@given(st.text(alphabet="ab. _é", min_size=1, max_size=8), st.integers(-10, 10), st.booleans())
@example("wire.name", -1, False)
@example("wire.name", 1, True)
def test_alias_lowering_for_nested_scalar_and_exact_fields(alias, quantity, python_names):
    class Item(lc.ValidationModel):
        units: Annotated[int, lc.Ge(0), lc.Alias(alias)]
        posted: Annotated[date, lc.Alias("day")]

    class Envelope(lc.ValidationModel):
        items: list[Item]

    schema = Envelope.compile()
    key = "units" if python_names else alias
    rows = [{"items": [{key: quantity, "day": "2026-12-20"}]}]
    for reader in (lc.records.read(rows), lc.json.read(json.dumps(rows).encode())):
        report, output = reader.normalize(schema, coerce=True)
        if python_names or quantity < 0:
            assert output is None
            (issue,) = report.errors
            assert issue.path == ("items", 0, "units")
            assert issue.code == ("forbidden_name" if python_names else "lower_bound")
            if python_names:
                assert issue.source_name == key
        else:
            assert output == [{"items": [{"units": quantity, "posted": date(2026, 12, 20)}]}]
            _, aliased = reader.normalize(schema, coerce=True, names="alias")
            assert aliased == [{"items": [{alias: quantity, "day": date(2026, 12, 20)}]}]
        assert rows == [{"items": [{key: quantity, "day": "2026-12-20"}]}]


@given(st.integers(1, 450), st.sampled_from(["valid", "sparse"]))
@example(338, "sparse")
def test_benchmark_readers_count_all_invalid_cells(size, scenario):
    from benchmarks.run_adapter_competitors import build

    expected = len(range(37, size, 100)) if scenario == "sparse" else 0
    for route in ("records", "json"):
        data, run, count = build(route, "licanius", size, scenario)
        assert run(data) == count == expected
