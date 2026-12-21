"""Regression tests for Arrow source integrity, diagnostic budgets and settings."""

from dataclasses import field
from pathlib import Path
from typing import Annotated
import json

import licanius as lc
import pytest


class Pair(lc.ValidationModel):
    left: int
    right: int


class Projected(Pair, extra="ignore"):
    pass


class Direct(lc.ValidationModel):
    amount: Annotated[int, lc.Alias("x")]


class Aliased(lc.ValidationModel):
    amount: Annotated[int, lc.Alias("x", accept=("alternate",))]


class Ignored(Aliased, extra="ignore"):
    pass


def arrow_report(source, model, operation, *, coerce=False, options=None):
    settings = {"text_sources": {"left": lc.Utf8, "right": lc.Utf8}} if coerce else {}
    reader = lc.arrow.read(source, **settings)
    if operation == "check_schema":
        return reader.check_schema(model, source.schema, coerce=coerce, options=options)
    if operation == "normalize":
        return reader.normalize(model, coerce=coerce, options=options)[0]
    return reader.validate(model, coerce=coerce, options=options)


def nul_source(pa, suffix, nested):
    name = "left\0" + suffix
    if not nested:
        return pa.table({name: [1], "right": [2]}), Pair

    class Nested(lc.ValidationModel):
        pairs: list[Pair]

    data_type = pa.list_(pa.struct([(name, pa.int64()), ("right", pa.int64())]))
    return pa.table({"pairs": pa.array([[{name: 1, "right": 2}]], type=data_type)}), Nested


def stream_source(pa, left, right, *, projected, coerce, drift):
    if coerce:
        left, right = str(left), str(right)
    data = {"left": [left], "right": [right]}
    if projected:
        data["unused"] = [0]
    batch = pa.record_batch(data)
    names = list(data)
    if drift:
        names[0], names[1] = names[1], names[0]
    later = pa.record_batch({name: data[name] for name in names})
    return pa.RecordBatchReader.from_batches(batch.schema, [batch, later])


@pytest.mark.parametrize("operation", ["validate", "normalize", "check_schema"])
@pytest.mark.parametrize("nested", [False, True])
def test_arrow_rejects_visible_nul_names_throughout_schema(operation, nested):
    pa = pytest.importorskip("pyarrow")
    table, model = nul_source(pa, "hidden", nested)
    with pytest.raises(lc.UnsupportedInputError, match="NUL"):
        arrow_report(table, model, operation)


@pytest.mark.parametrize("operation", ["validate", "normalize"])
@pytest.mark.parametrize("projected", [False, True])
@pytest.mark.parametrize("coerce", [False, True])
def test_arrow_rejects_reordered_batch_before_reading_its_values(operation, projected, coerce):
    pa = pytest.importorskip("pyarrow")
    source = stream_source(pa, 1, 20, projected=projected, coerce=coerce, drift=True)
    with pytest.raises(lc.ProducerError):
        arrow_report(source, Projected if projected else Pair, operation, coerce=coerce)


def test_arrow_rejects_a_visible_batch_schema_metadata_change():
    pa = pytest.importorskip("pyarrow")
    batch = pa.record_batch({"left": [1], "right": [2]})
    later = batch.replace_schema_metadata({"version": "changed"})
    source = pa.RecordBatchReader.from_batches(batch.schema, [batch, later])
    with pytest.raises(lc.ProducerError):
        lc.arrow.read(source).normalize(Pair)


@pytest.mark.parametrize("operation", ["validate", "normalize", "check_schema"])
@pytest.mark.parametrize("cap", [0, 1, 2, 3])
def test_rebound_arrow_duplicate_prefix_uses_original_source_indices(operation, cap):
    pa = pytest.importorskip("pyarrow")
    table = pa.Table.from_arrays([[1]] * 6, names=["extra", "x", "extra", "x", "other", "other"])
    report = arrow_report(table, Ignored, operation, options=lc.ValidationOptions(max_errors=cap, summarize=True))
    assert report.error_count == 3
    assert [(i.code, i.field, i.source_index, i.source_name) for i in report.errors] == [
        ("duplicate_field", None, 2, "extra"),
        ("duplicate_field", None, 3, "x"),
        ("duplicate_field", None, 5, "other"),
    ][:cap]
    assert report.failure_summary == (lc.FailureCount(None, None, "duplicate_field", 3),)


@pytest.mark.parametrize("operation", ["validate", "normalize", "check_schema"])
def test_unused_alternate_does_not_affect_physical_duplicate_diagnostics(operation):
    pa = pytest.importorskip("pyarrow")
    table = pa.Table.from_arrays([["bad physical type"], [1]], names=["x", "x"])
    options = lc.ValidationOptions(summarize=True)
    direct = arrow_report(table, Direct, operation, options=options)
    rebound = arrow_report(table, Aliased, operation, options=options)
    assert rebound.error_count == direct.error_count == 1
    assert rebound.errors == direct.errors
    assert rebound.failure_summary == direct.failure_summary == (lc.FailureCount(None, None, "duplicate_field", 1),)

    distinct = pa.Table.from_arrays([["bad physical type"], [1], [2]], names=["x", "alternate", "alternate"])
    report = arrow_report(distinct, Aliased, operation, options=options)
    assert report.error_count == 2
    assert [(i.field, i.source_index, i.source_name) for i in report.errors] == [
        ("amount", 1, "alternate"), (None, 2, "alternate"),
    ]
    assert report.failure_summary == (
        lc.FailureCount(0, "amount", "duplicate_field", 1),
        lc.FailureCount(None, None, "duplicate_field", 1),
    )


def extra_path_issues(parent, extra, normalize):
    class Child(lc.ValidationModel):
        value: int

    model = type("Row", (lc.ValidationModel,), {"__annotations__": {parent: Child}})
    row = {parent: {"value": 1, extra: 2}}
    for reader in (lc.records.read([row]), lc.json.read(json.dumps([row]).encode())):
        report = reader.normalize(model)[0] if normalize else reader.validate(model)
        issue, = report.errors
        yield issue


@pytest.mark.parametrize("normalize", [False, True])
def test_oversized_extra_name_cannot_shorten_full_parent(normalize):
    parent = "p" * 256
    for issue in extra_path_issues(parent, "x" * 257, normalize):
        assert issue.path == (parent,) and not issue.path_truncated
        assert issue.render_path() == parent and issue.source_name == "x" * 253 + "…"


@pytest.mark.parametrize("rule", [lc.Gt[int], lc.OneOf[int]])
def test_parameterized_metadata_requires_a_constraint_instance(rule):
    class Settings(lc.BaseSettings):
        count: Annotated[int, rule] = -1

    with pytest.raises(TypeError, match="Settings.count.*not supported"):
        Settings()


class ForeignHook:
    def __post_init__(self):
        pytest.fail("a settings mixin supplied a custom lifecycle hook")


def test_settings_reject_inherited_lifecycle_override():
    with pytest.raises(TypeError, match="cannot inherit a custom __post_init__"):
        class Settings(ForeignHook, lc.records.Settings):
            count: Annotated[int, lc.Gt(0)] = -1

    class Allowed(lc.records.Settings, ForeignHook):
        count: Annotated[int, lc.Gt(0)] = -1

    with pytest.raises(lc.InvalidOptionError, match="lower_bound"):
        Allowed()


def test_settings_reject_positional_fields_at_class_definition():
    with pytest.raises(TypeError, match="keyword-only"):
        class Settings(lc.BaseSettings):
            size: int = field(kw_only=False)

    class Allowed(lc.BaseSettings):
        size: int = field(kw_only=True)

    assert Allowed(size=3).size == 3


def resources_example(rows):
    guide = (Path(__file__).resolve().parents[1] / "docs/guide/RESOURCES.md").read_text(encoding="utf-8")
    assert "its `source_name` is `None`" in guide
    assert "same `options=lc.ValidationOptions(summarize=True)`" in guide

    class Address(lc.ValidationModel):
        postal_code: Annotated[int, lc.Alias("postalCode")]

    class Order(lc.ValidationModel):
        shipping_address: Address

    reader = lc.records.read(rows)
    options = lc.ValidationOptions(summarize=True)
    estimate = reader.estimate_workspace(Order, options=options)
    report = reader.validate(Order, options=options)
    assert isinstance(estimate, lc.WorkspaceEstimate)
    assert estimate.required_bytes == report.workspace.managed_bytes
    return report


def test_resources_summary_option_and_missing_alias_description():
    report = resources_example([{"shipping_address": {}}])
    issue, = report.errors
    assert (issue.path, issue.source_name) == (("shipping_address", "postal_code"), None)
    assert report.failure_summary == (lc.FailureCount(0, "shipping_address", "missing_field", 1),)


def test_prepared_cache_eviction_tolerates_concurrent_inserts():
    import threading

    from licanius_api import _routes

    class Item(lc.ValidationModel):
        id: int

    schema = Item.compile()
    rows = [{"id": 1}]

    def validate(limit):
        return lc.records.read(rows, max_rows=limit).validate(schema)

    # One slot stays free, as after another thread's eviction.
    for limit in range(1, _routes._PREPARED_LIMIT):
        assert validate(limit).valid
    main = threading.get_ident()
    inserter_done = threading.Event()
    errors = []

    def insert_other():
        try:
            assert validate(10_000).valid
        except BaseException as error:  # noqa: BLE001 - reported below
            errors.append(error)
        finally:
            inserter_done.set()

    class RacingCache(dict):
        raced = False

        def __len__(self):
            # The main thread decides to evict while another thread still
            # sees the free slot and inserts without evicting.
            return super().__len__() + (threading.get_ident() == main and not RacingCache.raced)

        def __iter__(self):
            iterator = super().__iter__()
            if threading.get_ident() == main and not RacingCache.raced:
                RacingCache.raced = True
                threading.Thread(target=insert_other).start()
                inserter_done.wait(0.5)
            return iterator

    object.__setattr__(schema, "_prepared", RacingCache(schema._prepared))
    assert validate(20_000).valid
    assert inserter_done.wait(5)
    assert not errors
    assert dict.__len__(schema._prepared) <= _routes._PREPARED_LIMIT
