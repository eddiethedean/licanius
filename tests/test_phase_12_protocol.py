"""The installed adapter boundary accepts only complete protocol 2 providers."""

from types import SimpleNamespace

import pytest
import licanius as lc
from licanius_api import _providers
from licanius_api._adapter_operations import OPERATIONS
from licanius_api._execution import check_data


@pytest.mark.parametrize("adapter", ["records", "json", "arrow"])
def test_provider_operations(adapter):
    pytest.importorskip(f"licanius_{adapter}")
    provider = _providers.adapter_for(adapter)
    for name in OPERATIONS[adapter]:
        operations = {op: getattr(provider, op) for op in OPERATIONS[adapter]}
        operations[name] = 1
        with pytest.raises(ImportError, match="invalid provider"):
            _providers._checked_adapter(SimpleNamespace(name=adapter, version=2, **operations), adapter)


def test_schema_checker_rejects_expired_protocol(monkeypatch):
    def module(name):
        operations = dict.fromkeys(OPERATIONS[name], lambda: None)
        adapter = SimpleNamespace(name=name, version=1, **operations)
        return SimpleNamespace(ADAPTER=adapter, check_schema_description=lambda: pytest.fail("called"))

    monkeypatch.setattr(_providers, "_provider_module", module)
    with pytest.raises(ImportError, match="requires version 2"):
        _providers._schema_description_checker()


def test_data_requires_a_tag_and_excludes_requested_workers():
    with pytest.raises(lc.AdapterProtocolError):
        check_data((0, 0, (), 0, (), 1, 1, (), None), 100, 1)
    assert check_data(("data", 0, 0, (), 0, (), 1, (), None), 100, 1).rows == 0


def test_only_reader_operations_are_exposed():
    from licanius_api import _types
    from licanius_records import _records_native

    class Item(lc.ValidationModel):
        value: int

    schema = Item.compile()
    assert not hasattr(_types, "Column")
    assert not hasattr(_records_native, "check_issue_prefix")
    for name in ("records", "json", "arrow", "validate_many", "validate_rows", "estimate_workspace"):
        assert not hasattr(schema, name)
    report = lc.records.read([{"value": 3}]).validate(schema)
    assert report.workspace.managed_bytes == sum(size for _, size in report.workspace.categories)
    assert not hasattr(report, "managed_bytes")
