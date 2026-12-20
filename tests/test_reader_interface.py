"""Regressions for the public 0.13 reader interface."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from typing import Annotated, Generic, TypeVar

import licanius as lc
import licanius_records as records
import pytest


class Entry(lc.ValidationModel):
    x: int


class ProjectedEntry(lc.ValidationModel, extra="ignore"):
    x: int


@pytest.mark.parametrize("protocol", ["stream", "array"])
@pytest.mark.parametrize("operation", ["normalize", "validate"])
def test_arrow_export_type_error_is_not_retried(protocol, operation) -> None:
    pa = pytest.importorskip("pyarrow")
    batch = pa.record_batch({"x": [1]})
    calls = []
    failure = TypeError("first export failed")

    def export(requested_schema=None):
        calls.append(requested_schema)
        if len(calls) == 1:
            raise failure
        if protocol == "stream":
            return pa.Table.from_batches([batch]).__arrow_c_stream__()
        return batch.__arrow_c_array__()

    source = type("Producer", (), {f"__arrow_c_{protocol}__": staticmethod(export)})()
    reader = lc.arrow(source)
    with reader:
        with pytest.raises(lc.ProducerError) as caught:
            getattr(reader, operation)(ProjectedEntry)
        assert caught.value.__cause__ is failure
        assert calls == [None]
        with pytest.raises(lc.ReaderStateError, match="session failed"):
            reader.validate(ProjectedEntry)


@pytest.mark.parametrize("protocol", ["stream", "array"])
def test_arrow_normalizes_exports_with_no_schema_parameter(protocol) -> None:
    pa = pytest.importorskip("pyarrow")
    batch = pa.record_batch({"x": [1]})
    calls = []

    def export():
        calls.append(True)
        if protocol == "stream":
            return pa.Table.from_batches([batch]).__arrow_c_stream__()
        return batch.__arrow_c_array__()

    source = type("Producer", (), {f"__arrow_c_{protocol}__": staticmethod(export)})()
    report, table = lc.arrow(source).normalize(ProjectedEntry)
    assert report.valid and table.to_pylist() == [{"x": 1}]
    assert calls == [True]


@pytest.mark.parametrize(
    ("operation", "model", "summarize"),
    [("normalize", Entry, False), ("validate", ProjectedEntry, False), ("validate", Entry, True)],
)
def test_arrow_descriptor_failure_prevents_array_fallback(operation, model, summarize) -> None:
    pa = pytest.importorskip("pyarrow")
    batch = pa.record_batch({"x": [1]})
    events = []
    failure = AttributeError("stream initialization failed")

    class Source:
        @property
        def __arrow_c_stream__(self):
            events.append("bind")
            raise failure

        def __arrow_c_array__(self):
            events.append("array")
            return batch.__arrow_c_array__()

    with pytest.raises(lc.ProducerError) as caught:
        getattr(lc.arrow(Source()), operation)(model, options=lc.ValidationOptions(summarize=summarize))
    assert caught.value.__cause__ is failure
    assert events == ["bind"]


@pytest.mark.parametrize("protocol", ["stream", "array"])
def test_arrow_summaries_bind_the_export_descriptor_once(protocol) -> None:
    pa = pytest.importorskip("pyarrow")
    table = pa.table({"x": [1]})
    events = []

    def bind(self):
        events.append("bind")

        def export():
            events.append("export")
            if protocol == "stream":
                return table.__arrow_c_stream__()
            return table.to_batches()[0].__arrow_c_array__()

        return export

    source = type("Source", (), {f"__arrow_c_{protocol}__": property(bind)})()
    report = lc.arrow(source).validate(Entry, options=lc.ValidationOptions(summarize=True))
    assert report.valid and events == ["bind", "export"]


@pytest.mark.parametrize("cap", [0, 1])
@pytest.mark.parametrize("protocol", ["array", "stream", "schema"])
@pytest.mark.parametrize("nested", [False, True])
def test_raw_arrow_metadata_summary_is_exact_at_small_caps(cap, protocol, nested, monkeypatch) -> None:
    pa = pytest.importorskip("pyarrow")
    from licanius_api import _routes

    class Nested(lc.ValidationModel):
        x: list[int]

    model = Nested if nested else Entry
    table = pa.table({"y": [1], "z": [2]})
    exports = []

    def export(self):
        exports.append(protocol)
        if protocol == "schema":
            return table.schema.__arrow_c_schema__()
        if protocol == "stream":
            return table.__arrow_c_stream__()
        return table.to_batches()[0].__arrow_c_array__()

    def no_pyarrow():
        raise ImportError("simulate an installation without PyArrow")

    monkeypatch.setattr(_routes, "_pyarrow", no_pyarrow)
    source = type("Source", (), {f"__arrow_c_{protocol}__": export})()
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    if protocol == "schema":
        report = lc.arrow(None).check_schema(model, source, options=options)
    else:
        report = lc.arrow(source).validate(model, options=options)
    assert exports == [protocol]
    assert report.status == "invalid" and report.stage == "metadata"
    assert report.rows_examined == 0 and report.error_count == 3 and len(report.errors) == cap
    assert [(group.field, group.code, group.count) for group in report.failure_summary] == [
        ("x", "missing_field", 1), (None, "extra_field", 2),
    ]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(("values", "cost"), [([], 69), ([[1]], 277)])
def test_arrow_list_output_charges_each_name_and_node_once(stream, values, cost) -> None:
    pa = pytest.importorskip("pyarrow")

    class Model(lc.ValidationModel):
        x: list[int]

    batch = pa.record_batch({"x": pa.array(values, type=pa.list_(pa.int64()))})

    def source():
        if stream:
            return pa.RecordBatchReader.from_batches(batch.schema, [batch])
        return pa.Table.from_batches([batch])

    with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
        lc.arrow(source()).normalize(Model, max_output_bytes=cost - 1)
    report, output = lc.arrow(source()).normalize(Model, max_output_bytes=cost)
    assert report.valid and output.to_pylist() == [{"x": value} for value in values]


@pytest.mark.parametrize(("storage", "cost"), [("dictionary", 275), ("run_end", 355)])
def test_arrow_encoded_output_charges_child_nodes_and_buffers(storage, cost) -> None:
    pa = pytest.importorskip("pyarrow")
    arrow = pytest.importorskip("licanius_arrow")
    values = pa.array([10, 20], type=pa.int64())
    if storage == "dictionary":
        array = pa.DictionaryArray.from_arrays(pa.array([0, 1], type=pa.int8()), values)
        encoded = arrow.Dictionary(lc.Int8)
    else:
        array = pa.RunEndEncodedArray.from_arrays(pa.array([1, 2], type=pa.int16()), values)
        encoded = arrow.RunEndEncoded(lc.Int16)
    model = type("Encoded", (arrow.Model,), {"__annotations__": {"x": Annotated[int, encoded]}})
    reader = lc.arrow(pa.table({"x": array}))
    with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
        reader.normalize(model, max_output_bytes=cost - 1)
    report, output = reader.normalize(model, max_output_bytes=cost)
    assert report.valid and output.to_pylist() == [{"x": 10}, {"x": 20}]


class DictSubclass(dict):
    pass


@pytest.mark.parametrize("source", [{}, {"x": 1}, DictSubclass(), "", b"", None])
@pytest.mark.parametrize(
    ("model", "operation", "coerce"),
    [
        (Entry, "validate", False),
        (ProjectedEntry, "validate", False),
        (Entry, "normalize", False),
        (ProjectedEntry, "normalize", False),
        (Entry, "normalize", True),
        (ProjectedEntry, "normalize", True),
    ],
)
def test_unsupported_row_collections_are_rejected_on_every_route(source, model, operation, coerce) -> None:
    reader = lc.records(source)
    with pytest.raises(lc.UnsupportedInputError):
        getattr(reader, operation)(model, coerce=coerce)


@pytest.mark.parametrize(
    ("operation", "model", "coerce"),
    [("validate", Entry, False), ("validate", ProjectedEntry, False),
     ("normalize", Entry, False), ("normalize", ProjectedEntry, True)],
)
@pytest.mark.parametrize("descriptor", [False, True])
def test_iterator_setup_failure_poisons_reusable_session(operation, model, coerce, descriptor) -> None:
    failure = TypeError("rewind failed")
    events = []

    def fail(self):
        events.append("rewind")
        raise failure

    source = type("Source", (), {"__iter__": property(fail) if descriptor else fail})()

    class Reader(lc.RecordsReader):
        reusable = True

        @contextmanager
        def open_source(self):
            try:
                yield source
            finally:
                events.append("close")

    with Reader() as reader:
        with pytest.raises(lc.ProducerError) as caught:
            getattr(reader, operation)(model, coerce=coerce)
        assert caught.value.__cause__ is failure
        assert reader.exhausted
        with pytest.raises(lc.ReaderStateError, match="session failed"):
            reader.validate(Entry)
    assert events == ["rewind", "close"]


@pytest.mark.parametrize("adapter", ["records", "json", "arrow"])
@pytest.mark.parametrize("opened", [False, True])
@pytest.mark.parametrize("budget", ["workspace", "output"])
def test_known_budget_failures_do_not_claim_a_pass(adapter, opened, budget) -> None:
    if adapter == "records":
        base, source = lc.RecordsReader, iter([{"x": 1}])
    elif adapter == "json":
        pytest.importorskip("licanius_json")
        base, source = lc.JsonReader, b'[{"x":1}]'
    else:
        pa = pytest.importorskip("pyarrow")
        base = lc.ArrowReader
        batch = pa.record_batch({"x": [1]})
        source = pa.RecordBatchReader.from_batches(batch.schema, [batch])

    entries = []
    exits = []

    class Reader(base):
        @contextmanager
        def open_source(self):
            entries.append(True)
            try:
                yield source
            finally:
                exits.append(True)

    reader = Reader()
    if opened:
        reader.open()
    try:
        if budget == "workspace":
            required = reader.estimate_workspace(Entry).required_bytes
            assert required and required > 0
            with pytest.raises(lc.MemoryBudgetError):
                reader.validate(Entry, options=lc.ValidationOptions(max_workspace_bytes=required - 1))
        else:
            with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
                reader.normalize(Entry, max_output_bytes=0)
        assert len(entries) == int(opened)
        assert not exits and not reader.exhausted
        assert reader.validate(Entry).rows_examined == 1
    finally:
        reader.close()
    assert len(entries) == len(exits) == 1


def test_builtin_iterator_can_retry_after_preflight_failure() -> None:
    reader = lc.records(iter([{"x": 1}]))
    with pytest.raises(lc.MemoryBudgetError):
        reader.validate(Entry, options=lc.ValidationOptions(max_workspace_bytes=0))
    with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
        reader.normalize(Entry, max_output_bytes=0)
    assert not reader.exhausted and reader.validate(Entry).valid


@pytest.mark.parametrize(("names", "minimum"), [("python", 70), ("alias", 72)])
def test_arrow_preflight_counts_projected_field_names(names, minimum) -> None:
    pa = pytest.importorskip("pyarrow")

    class Nested(lc.ValidationModel):
        y: Annotated[int, lc.Alias("éé")]

    class Model(lc.ValidationModel, extra="ignore"):
        child: Annotated[Nested, lc.Alias("nest")]

    table = pa.table({
        "nest": pa.array([], type=pa.struct([pa.field("éé", pa.int64())])),
        "discard": pa.array([], type=pa.int64()),
    })
    exports = []

    class Source:
        def __arrow_c_stream__(self):
            exports.append(True)
            return table.__arrow_c_stream__()

    reader = lc.arrow(Source())
    with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
        reader.normalize(Model, names=names, max_output_bytes=minimum - 1)
    assert not reader.exhausted and exports == []
    report, output = reader.normalize(Model, names=names, max_output_bytes=minimum)
    assert report.valid and output.num_rows == 0 and exports == [True]


@pytest.mark.parametrize(
    ("base", "settings_base"),
    [
        (lc.RecordsReader, lc.RecordsSettings),
        (lc.JsonReader, lc.JsonSettings),
        (lc.ArrowReader, lc.ArrowSettings),
    ],
)
def test_custom_readers_require_their_specialized_settings(base, settings_base) -> None:
    class TenantSettings(settings_base):
        tenant_id: int

    class TenantReader(base[TenantSettings]):
        def open_source(self):
            pytest.fail("missing or mismatched settings must fail before acquisition")

    class Child(TenantReader):
        pass

    reader = Child()
    assert not hasattr(reader, "settings")
    for action in (lambda: reader.check_support(Entry), lambda: reader.validate(Entry), reader.open):
        with pytest.raises(lc.InvalidOptionError, match="TenantSettings"):
            action()

    reader.settings = settings_base()
    with pytest.raises(lc.InvalidOptionError, match="TenantSettings"), reader:
        pytest.fail("the reader should have rejected the settings")
    reader.settings = TenantSettings(tenant_id=1)
    assert reader.settings.tenant_id == 1


def test_specialized_settings_work_with_dataclass_fields_and_factories() -> None:
    class TenantSettings(lc.RecordsSettings):
        tenant_id: int

    @dataclass(frozen=True, slots=True)
    class TenantReader(lc.RecordsReader[TenantSettings]):
        settings: TenantSettings

        @contextmanager
        def open_source(self):
            yield [{"x": self.settings.tenant_id}]

    @dataclass(frozen=True, slots=True)
    class DefaultTenant(TenantReader):
        settings: TenantSettings = field(default_factory=lambda: TenantSettings(tenant_id=2))

    with pytest.raises(TypeError, match="settings"):
        TenantReader()
    assert TenantReader(TenantSettings(tenant_id=1)).normalize(Entry)[1] == [{"x": 1}]
    assert DefaultTenant().normalize(Entry)[1] == [{"x": 2}]


def test_ambiguous_reader_settings_declarations_are_rejected() -> None:
    class LeftSettings(lc.RecordsSettings):
        left: int

    class RightSettings(lc.RecordsSettings):
        right: int

    class Left(lc.RecordsReader[LeftSettings]):
        pass

    class Right(lc.RecordsReader[RightSettings]):
        pass

    settings_type = TypeVar("settings_type", bound=lc.RecordsSettings)
    with pytest.raises(TypeError, match="requires a concrete RecordsSettings type"):
        class Unresolved(lc.RecordsReader[settings_type]):
            pass

    with pytest.raises(TypeError, match="conflicting reader settings types"):
        class Conflicting(Left, Right):
            pass


CursorT = TypeVar("CursorT")


def test_indirect_reader_generic_arguments_preserve_specialized_settings() -> None:
    class TenantSettings(lc.RecordsSettings):
        tenant_id: int

    class Cursor(lc.RecordsReader[TenantSettings], Generic[CursorT]):
        @contextmanager
        def open_source(self):
            yield [{"x": self.settings.tenant_id}]

    class IntegerCursor(Cursor[int]):
        pass

    reader = IntegerCursor()
    assert not hasattr(reader, "settings")
    with pytest.raises(lc.InvalidOptionError, match="TenantSettings"):
        reader.validate(Entry)
    reader.settings = TenantSettings(tenant_id=1)
    assert reader.normalize(Entry)[1] == [{"x": 1}]


def test_record_factory_preserves_runtime_reader_family() -> None:
    row = {"x": 1}
    reader = records.record(row)
    assert records.RecordReader is lc.RecordReader
    assert isinstance(reader, lc.RecordReader)
    assert isinstance(reader, lc.RecordsReader)
    report, output = reader.normalize(Entry)
    assert report.valid and output == row and output is not row


@pytest.mark.parametrize(
    ("source", "output"),
    [(list[dict[str, object]], int), (dict[str, object], list[dict[str, object]])],
)
def test_records_reader_rejects_incompatible_output_specialization(source, output) -> None:
    with pytest.raises(TypeError, match="matching dictionary or batch"):
        class Invalid(lc.RecordsReader[lc.RecordsSettings, source, output]):
            pass


def test_operation_members_and_report_operations_are_accepted() -> None:
    class OtherOperation(str, Enum):
        NORMALIZE = "normalize"

    reader = lc.records([{"x": 1}])
    report, _ = reader.normalize(Entry)
    assert report.operation is lc.ValidationOperation.NORMALIZE
    for inspect in (reader.check_support, reader.estimate_workspace):
        expected = inspect(Entry, operation="normalize")
        assert inspect(Entry, operation=report.operation) == expected
        assert inspect(Entry, operation=lc.ValidationOperation.VALIDATE) == inspect(Entry)
        assert inspect(Entry, operation=lc.ValidationOperation.CHECK_SCHEMA) == inspect(
            Entry, operation="check_schema",
        )
        for bad in (OtherOperation.NORMALIZE, "unknown"):
            with pytest.raises(lc.InvalidOptionError):
                inspect(Entry, operation=bad)
