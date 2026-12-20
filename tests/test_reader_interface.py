"""Regressions for the public 0.13 reader interface."""

from __future__ import annotations

from collections import UserDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from typing import Annotated, Generic, Iterable, TypedDict, TypeVar

import licanius as lc
import licanius.records as records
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
    reader = lc.arrow.read(source)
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
    report, table = lc.arrow.read(source).normalize(ProjectedEntry)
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
        getattr(lc.arrow.read(Source()), operation)(model, options=lc.ValidationOptions(summarize=summarize))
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
    report = lc.arrow.read(source).validate(Entry, options=lc.ValidationOptions(summarize=True))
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
        report = lc.arrow.read(None).check_schema(model, source, options=options)
    else:
        report = lc.arrow.read(source).validate(model, options=options)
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
        lc.arrow.read(source()).normalize(Model, max_output_bytes=cost - 1)
    report, output = lc.arrow.read(source()).normalize(Model, max_output_bytes=cost)
    assert report.valid and output.to_pylist() == [{"x": value} for value in values]


@pytest.mark.parametrize(("storage", "cost"), [("dictionary", 275), ("run_end", 355)])
def test_arrow_encoded_output_charges_child_nodes_and_buffers(storage, cost) -> None:
    pa = pytest.importorskip("pyarrow")
    pytest.importorskip("licanius_arrow")
    arrow = lc.arrow
    values = pa.array([10, 20], type=pa.int64())
    if storage == "dictionary":
        array = pa.DictionaryArray.from_arrays(pa.array([0, 1], type=pa.int8()), values)
        encoded = arrow.Dictionary(lc.Int8)
    else:
        array = pa.RunEndEncodedArray.from_arrays(pa.array([1, 2], type=pa.int16()), values)
        encoded = arrow.RunEndEncoded(lc.Int16)
    model = type("Encoded", (arrow.Model,), {"__annotations__": {"x": Annotated[int, encoded]}})
    reader = lc.arrow.read(pa.table({"x": array}))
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
    reader = lc.records.read(source)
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

    class Reader(lc.records.Reader):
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
        base, source = lc.records.Reader, iter([{"x": 1}])
    elif adapter == "json":
        pytest.importorskip("licanius_json")
        base, source = lc.json.Reader, b'[{"x":1}]'
    else:
        pa = pytest.importorskip("pyarrow")
        base = lc.arrow.Reader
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
    reader = lc.records.read(iter([{"x": 1}]))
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

    reader = lc.arrow.read(Source())
    with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
        reader.normalize(Model, names=names, max_output_bytes=minimum - 1)
    assert not reader.exhausted and exports == []
    report, output = reader.normalize(Model, names=names, max_output_bytes=minimum)
    assert report.valid and output.num_rows == 0 and exports == [True]


@pytest.mark.parametrize(
    ("base", "settings_base"),
    [
        (lc.records.Reader, lc.records.Settings),
        (lc.json.Reader, lc.json.Settings),
        (lc.arrow.Reader, lc.arrow.Settings),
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
    class TenantSettings(lc.records.Settings):
        tenant_id: int

    @dataclass(frozen=True, slots=True)
    class TenantReader(lc.records.Reader[TenantSettings]):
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
    class LeftSettings(lc.records.Settings):
        left: int

    class RightSettings(lc.records.Settings):
        right: int

    class Left(lc.records.Reader[LeftSettings]):
        pass

    class Right(lc.records.Reader[RightSettings]):
        pass

    settings_type = TypeVar("settings_type", bound=lc.records.Settings)
    with pytest.raises(TypeError, match="requires a concrete lc.records.Settings type"):
        class Unresolved(lc.records.Reader[settings_type]):
            pass

    with pytest.raises(TypeError, match="conflicting reader settings types"):
        class Conflicting(Left, Right):
            pass


CursorT = TypeVar("CursorT")


def test_indirect_reader_generic_arguments_preserve_specialized_settings() -> None:
    class TenantSettings(lc.records.Settings):
        tenant_id: int

    class Cursor(lc.records.Reader[TenantSettings], Generic[CursorT]):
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


def test_record_factory_distinguishes_single_and_batch_readers() -> None:
    row = {"x": 1}
    reader = records.read_one(row)
    assert records.SingleReader is lc.records.SingleReader
    assert isinstance(reader, lc.records.SingleReader)
    assert isinstance(reader, lc.BaseReader)
    assert not isinstance(reader, lc.records.Reader)
    report, output = reader.normalize(Entry)
    assert report.valid and output == row and output is not row


def test_typed_records_still_require_exact_dicts() -> None:
    class Row(TypedDict):
        x: int

    row: Row = {"x": 1}
    report, output = records.read_one(row).normalize(Entry)
    assert report.valid and output == row and output is not row
    report, output = records.read([row]).normalize(Entry)
    assert report.valid and output == [row] and output[0] is not row

    report, output = records.read_one(UserDict(row)).normalize(Entry)
    assert report.status is lc.ValidationStatus.INVALID and output is None
    assert [issue.code for issue in report.errors] == [lc.DiagnosticCode.INVALID_ROW]


def test_single_record_reader_accepts_specialized_settings() -> None:
    class TenantSettings(records.Settings):
        tenant_id: int

    class Single(records.SingleReader[TenantSettings]):
        settings = TenantSettings(tenant_id=42)

        @contextmanager
        def open_source(self):
            yield {"x": self.settings.tenant_id}

    reader = Single()
    report, output = reader.normalize(Entry)
    assert report.valid and output == {"x": 42}


@pytest.mark.parametrize("extra", [(Iterable[dict[str, object]],), (Iterable[dict[str, object]], list[dict[str, object]])])
def test_records_reader_rejects_legacy_specialization(extra) -> None:
    with pytest.raises(TypeError, match="Too many arguments"):
        lc.records.Reader[(lc.records.Settings, *extra)]


def test_operation_members_and_report_operations_are_accepted() -> None:
    class OtherOperation(str, Enum):
        NORMALIZE = "normalize"

    reader = lc.records.read([{"x": 1}])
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


@pytest.mark.parametrize("coerce", [False, True])
@pytest.mark.parametrize("nested", [False, True])
def test_records_normalization_keeps_counting_after_invalid_input(coerce, nested) -> None:
    class Nested(lc.ValidationModel):
        x: list[int]

    model = Nested if nested else Entry
    bad = {"x": [None]} if nested else {"x": None}
    output_limit = 64  # Only an empty output fits.
    rows = [bad] * 3
    opts = lc.ValidationOptions(max_errors=0, summarize=True)
    report, result = lc.records.read(iter(rows)).normalize(model, coerce=coerce, options=opts, max_output_bytes=output_limit)
    assert result is None and report.rows_examined == report.error_count == 3
    assert report.failure_summary[0].count == 3
    with pytest.raises(lc.LimitExceededError, match="max_rows"):
        lc.records.read(iter(rows), max_rows=2).normalize(model, coerce=coerce, max_output_bytes=output_limit)


def test_coercing_records_iterator_snapshots_and_charges_each_normalized_row() -> None:
    def rows():
        row = {}
        for value in ("1", "2"):
            row["x"] = value
            yield row

    report, output = lc.records.read(rows()).normalize(Entry, coerce=True, max_output_bytes=370)
    assert report.valid and output == [{"x": 1}, {"x": 2}]
    assert output[0] is not output[1]


@pytest.mark.parametrize("coerce", [False, True])
def test_arrow_stream_normalization_keeps_counting_after_invalid_input(coerce) -> None:
    pa = pytest.importorskip("pyarrow")
    data = pa.array(["bad"] if coerce else [None], type=pa.string() if coerce else pa.int64())
    batch = pa.record_batch({"x": data})

    def reader(max_batches=None):
        source = pa.RecordBatchReader.from_batches(batch.schema, [batch] * 3)
        return lc.arrow.read(source, max_batches=max_batches, text_sources={"x": lc.Utf8})

    opts = lc.ValidationOptions(max_errors=0, summarize=True)
    report, result = reader().normalize(Entry, coerce=coerce, options=opts, max_output_bytes=65)
    assert result is None and report.rows_examined == report.error_count == 3
    assert report.failure_summary[0].count == 3
    with pytest.raises(lc.LimitExceededError, match="max_batches"):
        reader(2).normalize(Entry, coerce=coerce, max_output_bytes=65)


@pytest.mark.parametrize("coerce", [False, True])
@pytest.mark.parametrize("shared", [False, True])
def test_arrow_stream_charges_entire_output_before_pulling_another_batch(coerce, shared) -> None:
    pa = pytest.importorskip("pyarrow")

    class Pair(lc.ValidationModel):
        x: int
        y: int

    columns = {"x": ["1"] if coerce else [1]}
    if shared:
        columns["y"] = [2]
    batch = pa.record_batch(columns)
    model = Pair if shared else Entry
    exact = 274 if shared else 201

    def reader(batches):
        return lc.arrow.read(pa.RecordBatchReader.from_batches(batch.schema, batches), text_sources={"x": lc.Utf8})

    pulls = []

    def source():
        for _ in range(3):
            pulls.append(1)
            yield batch

    with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
        reader(source()).normalize(model, coerce=coerce, max_output_bytes=exact - 1)
    assert pulls == [1]
    report, output = reader([batch]).normalize(model, coerce=coerce, max_output_bytes=exact)
    assert report.valid and output.num_rows == 1


@pytest.mark.parametrize("target", [str, list[int]])
def test_arrow_text_metadata_rejects_unsupported_targets_before_export(target) -> None:
    model = type("Model", (lc.ValidationModel,), {"__annotations__": {"x": target}})

    class Source:
        def __arrow_c_schema__(self):
            pytest.fail("unsupported metadata check tried to export the source")

    reader = lc.arrow.read(None, text_sources={"x": lc.Utf8})
    support = reader.check_support(model, operation="check_schema", coerce=True)
    report = reader.check_schema(model, Source(), coerce=True)
    assert not support.supported and report.unsupported == support.reason


@pytest.mark.parametrize("cap", [0, 1, 4])
@pytest.mark.parametrize("columns", [("x", "x", "y"), ("y", "x"), ("x", "z", "y")])
def test_arrow_text_metadata_matches_validation_counts_order_and_source_indices(columns, cap) -> None:
    pa = pytest.importorskip("pyarrow")

    class Pair(lc.ValidationModel):
        x: int
        y: int

    batch = pa.record_batch([pa.array(["1"] if key == "x" else [2]) for key in columns], names=columns)
    reader = lc.arrow.read(batch, text_sources={"x": lc.Utf8})
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    metadata = reader.check_schema(Pair, batch.schema, coerce=True, options=options)
    scan = reader.validate(Pair, coerce=True, options=options)
    assert metadata.stage == scan.stage == "metadata"
    assert metadata.error_count == scan.error_count > 0
    assert metadata.errors == scan.errors and metadata.failure_summary == scan.failure_summary


@pytest.mark.parametrize("operation", ["check_schema", "validate", "normalize"])
@pytest.mark.parametrize("coerce", [False, True])
def test_arrow_projection_checks_ignored_duplicates_and_keeps_source_positions(operation, coerce) -> None:
    pa = pytest.importorskip("pyarrow")
    batch = pa.record_batch([pa.array([1]), pa.array([2]), pa.array([True])], names=["z", "z", "x"])
    reader = lc.arrow.read(batch, text_sources={"x": lc.Utf8})
    options = lc.ValidationOptions(summarize=True)
    args = (batch.schema,) if operation == "check_schema" else ()
    report = getattr(reader, operation)(ProjectedEntry, *args, coerce=coerce, options=options)
    if operation == "normalize":
        report, result = report
        assert result is None
    assert report.status == "invalid" and report.error_count == 2
    assert [(e.code, e.source_name, e.source_index) for e in report.errors] == [
        ("duplicate_field", "z", 1), ("physical_type", "x", 2),
    ]
    assert [(g.code, g.field, g.count) for g in report.failure_summary] == [
        ("physical_type", "x", 1), ("duplicate_field", None, 1),
    ]
    # A unique ignored column still shifts the original coordinate.
    unique = pa.record_batch([pa.array([1]), pa.array([True])], names=["z", "x"])
    scan = lc.arrow.read(unique, text_sources={"x": lc.Utf8}).validate(ProjectedEntry, coerce=coerce)
    assert scan.error_count == 1 and scan.errors[0].source_index == 1


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("cap", [0, 1, 12])
def test_arrow_metadata_reports_peak_scan_and_schema_reservations(nested, cap) -> None:
    pa = pytest.importorskip("pyarrow")

    class Nested(lc.ValidationModel):
        x: list[int]

    model = Nested if nested else Entry
    reader = lc.arrow.read(pa.record_batch({"y": [1], "z": [2]}))
    opts = lc.ValidationOptions(max_errors=cap, summarize=True)
    report = reader.validate(model, options=opts)
    used = report.workspace.managed_bytes
    assert used == sum(size for _, size in report.workspace.categories)
    assert used > reader.estimate_workspace(model, options=opts).required_bytes
    exact = lc.ValidationOptions(max_errors=cap, summarize=True, max_workspace_bytes=used)
    assert reader.validate(model, options=exact).workspace.managed_bytes == used
    short = lc.ValidationOptions(max_errors=cap, summarize=True, max_workspace_bytes=used - 1)
    with pytest.raises(lc.MemoryBudgetError) as exc:
        reader.validate(model, options=short)
    assert exc.value.required_bytes == used


def test_records_reader_accepts_settings_specialization() -> None:
    from contextlib import nullcontext

    class Batch(lc.records.Reader[lc.records.Settings]):
        def open_source(self):
            return nullcontext([{"x": 1}])

    report, output = Batch().normalize(Entry)
    assert report.valid and output == [{"x": 1}]


@pytest.mark.parametrize("cap", [0, 1, 2, 8])
def test_arrow_metadata_merges_rejected_aliases_with_native_summary(cap) -> None:
    pa = pytest.importorskip("pyarrow")

    class Alias(lc.ValidationModel, extra="ignore"):
        x: Annotated[int, lc.Alias("X", accept=("XX",))]
        y: int

    batch = pa.record_batch(
        [pa.array(["1"]), pa.array([2]), pa.array([3]), pa.array(["4"])],
        names=["x", "z", "z", "y"],
    )
    opts = lc.ValidationOptions(max_errors=cap, summarize=True)
    reader = lc.arrow.read(batch, text_sources={"x": lc.Utf8})
    metadata = reader.check_schema(Alias, batch.schema, coerce=True, options=opts)
    scan = reader.validate(Alias, coerce=True, options=opts)
    assert metadata.errors == scan.errors
    assert [(e.code, e.source_index) for e in metadata.errors] == [
        ("duplicate_field", 2), ("forbidden_name", 0), ("physical_type", 3),
    ][:cap]
    assert metadata.error_count == scan.error_count == 3
    assert metadata.failure_summary == scan.failure_summary
    assert [(g.field, g.code, g.count) for g in metadata.failure_summary] == [
        ("x", "forbidden_name", 1), ("y", "physical_type", 1), (None, "duplicate_field", 1),
    ]


def test_arrow_text_normalization_charges_sliced_shared_and_nullable_buffers() -> None:
    pa = pytest.importorskip("pyarrow")

    class Model(lc.ValidationModel):
        x: int | None
        y: str

    batch = pa.record_batch({"x": ["1", None], "y": ["first", "last"]}).slice(1, 1)
    # Table, two names, batch, two array nodes, Int64 plus validity, and
    # the emitted UTF-8 buffers. The C Data round trip rebases the offsets
    # buffer to two offsets and keeps all nine bytes of the data buffer.
    exact = 64 + 2 + 64 + 2 * 64 + 8 + 1 + 8 + 9

    def reader():
        return lc.arrow.read(pa.RecordBatchReader.from_batches(batch.schema, [batch]), text_sources={"x": lc.Utf8})

    with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
        reader().normalize(Model, coerce=True, max_output_bytes=exact - 1)
    report, output = reader().normalize(Model, coerce=True, max_output_bytes=exact)
    assert report.valid and output.to_pylist() == [{"x": None, "y": "last"}]
