"""Phase 0.13 reader-first behavior: the installed workflow, sessions, aliases,
names modes, settings, unsupported requests and report pickling."""

from __future__ import annotations

import dataclasses
import pickle
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any

import licanius as lc
import licanius_records as records
import pytest

ROOT = Path(__file__).resolve().parents[1]


class Order(lc.ValidationModel, extra="ignore"):
    order_id: int
    quantity: lc.Field = lc.Int64().where(lc.Gt(0))


class Sequenced(lc.ValidationModel):
    order_id: Annotated[int, lc.Alias("orderId")]


class Lenient(lc.ValidationModel):
    order_id: Annotated[int, lc.Alias("orderId", allow_name=True)]


class Accepting(lc.ValidationModel):
    order_id: Annotated[int, lc.Alias("orderId", accept=("order-id",))]


class Item(lc.ValidationModel):
    sku: Annotated[str, lc.Alias("SKU")]


class Basket(lc.ValidationModel):
    items: Annotated[list[Item], lc.Alias("lineItems")]


def findings(report: lc.ValidationReport) -> list[tuple[Any, ...]]:
    return [(e.row, e.field, e.code) for e in report.errors]


# Installed workflow (docs/phases/0.13.md)


def test_installed_workflow_records() -> None:
    source = [{"order_id": 1, "quantity": "2", "trace": "discard"}]
    with lc.records(source) as orders:
        strict = orders.validate(Order)
        assert strict.status == "invalid" and strict.error_count == 1
        assert strict.errors[0].code == "type_mismatch"
        report, result = orders.normalize(Order, coerce=True)
        assert report.valid and report.rows_examined == 1
        assert result == [{"order_id": 1, "quantity": 2}]
    assert source == [{"order_id": 1, "quantity": "2", "trace": "discard"}]

    plan = Order.compile()
    rows = [{"order_id": 1, "quantity": 2}, {"order_id": 2, "quantity": 0}]
    report, result = lc.records(rows).normalize(plan)
    assert result is None and report.rows_examined == 2
    assert report.status == "invalid" and report.error_count == 1
    assert findings(report) == [(1, "quantity", "lower_bound")]


def test_installed_workflow_native_readers() -> None:
    pa = pytest.importorskip("pyarrow")
    pytest.importorskip("licanius_json")
    plan = Order.compile()
    payload = b'[{"order_id":1,"quantity":2},{"order_id":2,"quantity":0}]'
    table = pa.table({"order_id": [1, 2], "quantity": [2, 0]})
    for reader in (lc.json(payload), lc.arrow(table)):
        assert reader.check_support(Order).supported
        report = reader.validate(plan)
        assert report.rows_examined == 2 and report.error_count == 1
        assert findings(report) == [(1, "quantity", "lower_bound")]


def test_installed_workflow_valid_output_survives_close() -> None:
    pa = pytest.importorskip("pyarrow")
    pytest.importorskip("licanius_json")
    rows = [{"order_id": 1, "quantity": 2}, {"order_id": 2, "quantity": 1}]
    payload = b'[{"order_id":1,"quantity":2},{"order_id":2,"quantity":1}]'
    expected = [{"order_id": 1, "quantity": 2}, {"order_id": 2, "quantity": 1}]
    options = lc.ValidationOptions(max_workspace_bytes=8 << 20, max_errors=5)

    for opts in (None, options):
        with lc.records(iter(rows)) as reader:
            report, result = reader.normalize(Order, options=opts)
        assert report.valid and report.rows_examined == 2 and result == expected

        reader = lc.json(bytes(payload))
        report, result = reader.normalize(Order, options=opts)
        del reader
        assert report.valid and result == expected

        table = pa.table({"order_id": [1, 2], "quantity": [2, 1]})
        stream = pa.RecordBatchReader.from_batches(table.schema, table.to_batches())
        with lc.arrow(stream) as reader:
            report, output = reader.normalize(Order, options=opts)
        del stream, table
        assert report.valid and report.rows_examined == 2
        assert output.to_pylist() == expected


def test_installed_workflow_boundaries() -> None:
    pa = pytest.importorskip("pyarrow")
    pytest.importorskip("licanius_json")
    steps = Sequenced.compile(
        dataset_rules=(lc.SequenceStep("next", lc.FieldRef("order_id"), step=1),)
    )
    events = iter([{"orderId": 1}, {"orderId": 2}, {"orderId": 4}])
    reader = lc.records(events)
    assert not reader.check_support(steps).supported
    report = reader.validate(steps)
    assert report.status == "unsupported" and report.error_count is None
    report, result = reader.normalize(Sequenced)  # the one-pass iterator is unused
    assert report.valid and result == [{"order_id": 1}, {"order_id": 2}, {"order_id": 4}]

    assert lc.record({"order_id": 1}).validate(Sequenced).errors[0].code == "forbidden_name"
    report = lc.arrow(pa.table({"orderId": [1, 2, 4]})).validate(steps)
    assert findings(report) == [(2, "order_id", "sequence_step")]

    plan = Order.compile()
    rows = [{"order_id": 1, "quantity": 2}, {"order_id": 2, "quantity": 0}]
    payload = b'[{"order_id":1,"quantity":2},{"order_id":2,"quantity":0}]'
    summary = lc.ValidationOptions(summarize=True)
    assert lc.json(payload).validate(plan, options=summary).status == "unsupported"
    assert lc.records(rows).validate(plan, options=summary).failure_summary is not None


# Sessions


def test_managed_session_rejects_reentry_and_manual_close() -> None:
    reader = lc.records([{"order_id": 1, "quantity": 1}])
    with reader as entered:
        assert entered is reader and reader.is_open and reader.reusable
        with pytest.raises(lc.ReaderStateError, match="nested"):
            reader.__enter__()
        with pytest.raises(lc.ReaderStateError, match="already open"):
            reader.open()
        with pytest.raises(lc.ReaderStateError, match="with block"):
            reader.close()
        assert reader.validate(Order).valid and reader.validate(Order).valid
    assert not reader.is_open and not reader.exhausted
    reader.open()
    reader.close()
    reader.close()  # idempotent once closed


def test_one_pass_reader_is_spent_after_its_pass() -> None:
    reader = lc.records(iter([{"order_id": 1, "quantity": 1}]))
    assert not reader.reusable
    with reader:
        assert reader.validate(Order).valid
        with pytest.raises(lc.ReaderExhaustedError, match="single pass"):
            reader.validate(Order)
    with pytest.raises(lc.ReaderExhaustedError):
        reader.open()
    assert issubclass(lc.ReaderExhaustedError, lc.ReaderStateError)
    assert issubclass(lc.ReaderStateError, lc.LicaniusError)


def test_producer_failure_poisons_the_session() -> None:
    def rows():
        yield {"order_id": 1, "quantity": 1}
        raise RuntimeError("boom")

    reader = lc.records(rows())
    with reader:
        with pytest.raises(lc.ProducerError):
            reader.validate(Order)
        assert reader.exhausted
        with pytest.raises(lc.ReaderStateError, match="failed"):
            reader.validate(Order)
        assert reader.check_support(Order).supported  # inspection still works
    assert not reader.is_open


@dataclasses.dataclass(frozen=True, slots=True)
class Counted(records.RecordsReader):
    rows: list[dict[str, object]]
    log: list[str]
    reusable = True
    reopenable = True

    @contextmanager
    def open_source(self):
        self.log.append("acquire")
        try:
            yield self.rows
        finally:
            self.log.append("release")


def test_custom_source_acquired_once_per_session() -> None:
    log: list[str] = []
    reader = Counted([{"order_id": 1, "quantity": 1}, {"order_id": "x", "quantity": 1}], log)
    assert reader.validate(Order).error_count == 1
    assert log == ["acquire", "release"]
    log.clear()
    with reader:
        reader.validate(Order)
        reader.normalize(Order)
        assert log == ["acquire"]
    assert log == ["acquire", "release"]


def test_custom_source_failure_leaves_no_session() -> None:
    log: list[str] = []

    @dataclasses.dataclass(frozen=True, slots=True)
    class Broken(records.RecordsReader):
        reusable = True
        reopenable = True

        @contextmanager
        def open_source(self):
            log.append("acquire")
            raise OSError("unavailable")
            yield

    reader = Broken()
    with pytest.raises(OSError, match="unavailable"):
        reader.validate(Order)
    assert log == ["acquire"] and not reader.is_open


# Aliases and names


def test_alias_matches_exact_key_by_default() -> None:
    report, result = lc.record({"orderId": 1}).normalize(Sequenced)
    assert report.valid and result == {"order_id": 1}
    report = lc.record({"order_id": 1}).validate(Sequenced)
    [issue] = report.errors
    assert (issue.code, issue.field, issue.path, issue.source_name) == (
        "forbidden_name", "order_id", ("order_id",), "order_id"
    )


def test_alias_allow_name_and_accept() -> None:
    for row in ({"orderId": 1}, {"order_id": 1}):
        report, result = lc.record(row).normalize(Lenient)
        assert report.valid and result == {"order_id": 1}
    report, result = lc.record({"order-id": 3}).normalize(Accepting)
    assert report.valid and result == {"order_id": 3}
    # Input-only alternatives are never echoed back.
    report, result = lc.record({"order-id": 3}).normalize(Accepting, names="alias")
    assert result == {"orderId": 3}


def test_names_modes_on_nested_models() -> None:
    row = {"lineItems": [{"SKU": "a"}, {"SKU": "b"}]}
    _, python = lc.record(row).normalize(Basket)
    _, alias = lc.record(row).normalize(Basket, names="alias")
    assert python == {"items": [{"sku": "a"}, {"sku": "b"}]}
    assert alias == row and alias is not row and alias["lineItems"] is not row["lineItems"]
    with pytest.raises(lc.InvalidOptionError, match="names"):
        lc.record(row).normalize(Basket, names="auto")


def test_nested_paths_use_python_names() -> None:
    report = lc.record({"lineItems": [{"SKU": "a"}, {"SKU": 2}]}).validate(Basket)
    [issue] = report.errors
    assert issue.field == "items" and issue.path == ("items", 1, "sku")
    assert issue.code == "type_mismatch"


# Settings


def test_builtin_settings_are_frozen_and_checked() -> None:
    settings = lc.RecordsSettings()
    with pytest.raises(dataclasses.FrozenInstanceError):
        settings.formats = {}  # type: ignore[misc]
    with pytest.raises(lc.InvalidOptionError, match="not a supported format"):
        lc.RecordsSettings(formats={"a": "json"})
    with pytest.raises(lc.InvalidOptionError, match="not a supported format"):
        lc.records([], formats={"a": object()})
    cleared = lc.RecordsSettings(formats={"a": None})
    assert dict(cleared.formats) == {("a",): None}
    source = {"a": None}
    snapshot = lc.RecordsSettings(formats=source)
    source["b"] = None
    assert dict(snapshot.formats) == {("a",): None}


def test_custom_settings_check_runs_on_construction_and_replace() -> None:
    calls: list[int] = []

    class Window(lc.BaseSettings):
        lo: int = 0
        hi: int = 10

        @lc.settings_check
        def ordered(self) -> None:
            calls.append(1)
            if self.lo > self.hi:
                raise ValueError("lo above hi")

    assert dataclasses.is_dataclass(Window) and Window.__dataclass_params__.frozen
    window = Window()
    assert len(calls) == 1
    moved = dataclasses.replace(window, lo=5)
    assert len(calls) == 2 and moved == Window(lo=5)
    with pytest.raises(lc.InvalidOptionError, match="ordered"):
        Window(lo=20)
    with pytest.raises(lc.InvalidOptionError, match="ordered"):
        dataclasses.replace(window, lo=50)
    with pytest.raises(TypeError):
        Window(1, 2)  # type: ignore[misc]


# Unsupported requests and input checks


def test_unsupported_request_does_not_consume_one_pass_source() -> None:
    steps = Sequenced.compile(
        dataset_rules=(lc.SequenceStep("next", lc.FieldRef("order_id"), step=1),)
    )
    consumed: list[int] = []

    def rows():
        for n in (1, 2):
            consumed.append(n)
            yield {"orderId": n}

    reader = lc.records(rows())
    support = reader.check_support(steps)
    assert not support.supported and support.reason
    for _ in range(2):
        report = reader.validate(steps)
        assert report.status == "unsupported" and report.unsupported is not None
    assert consumed == []
    assert reader.validate(Sequenced).valid and consumed == [1, 2]


def test_json_requires_exact_bytes() -> None:
    pytest.importorskip("licanius_json")
    for source in ("[]", bytearray(b"[]"), memoryview(b"[]")):
        with pytest.raises(lc.UnsupportedInputError, match="exact bytes"):
            lc.json(source).validate(Order)  # type: ignore[arg-type]


def test_adapter_protocol_version_is_exact() -> None:
    from licanius_api._adapter_protocol import ADAPTER_PROTOCOL, incompatible_adapter

    class Fake:
        name = "records"
        version: object = ADAPTER_PROTOCOL

    assert ADAPTER_PROTOCOL == 2
    assert incompatible_adapter(Fake(), "records") is None  # type: ignore[arg-type]
    for version in (1, 3, True, 2.0):
        fake = Fake()
        fake.version = version
        assert incompatible_adapter(fake, "records")  # type: ignore[arg-type]
    assert incompatible_adapter(Fake(), "json")  # type: ignore[arg-type]


# Reports


def test_reports_pickle_round_trip() -> None:
    report = lc.records([{"orderId": 1}, {"order_id": 2}]).validate(Sequenced)
    assert report.error_count == 1
    copy = pickle.loads(pickle.dumps(report))
    assert copy == report
    assert copy.errors[0].code == "forbidden_name" and copy.errors[0].row == 1
    assert str(copy.errors[0]) == str(report.errors[0])


def test_generated_catalog_is_current() -> None:
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "generate_catalog.py"), "--check"],
        cwd=ROOT, check=True,
    )


# Review regressions: Arrow binding, metadata caps and output budgets


class Child(lc.ValidationModel):
    x: Annotated[int, lc.Alias("X")]


class Parent(lc.ValidationModel):
    a: Child | None
    b: list[Child]


def test_nested_arrow_rename_keeps_child_values() -> None:
    pa = pytest.importorskip("pyarrow")
    child = pa.struct([("X", pa.int64())])
    table = pa.table({
        "a": pa.array([{"X": 17}, None], type=child),
        "b": pa.array([[{"X": 1}, {"X": 2}], []], type=pa.list_(child)),
    })
    report, output = lc.arrow(table).normalize(Parent)
    assert report.valid
    assert output.to_pylist() == [{"a": {"x": 17}, "b": [{"x": 1}, {"x": 2}]}, {"a": None, "b": []}]
    assert output.column("a").null_count == 1
    _, aliased = lc.arrow(table).normalize(Parent, names="alias")
    assert aliased.to_pylist() == table.to_pylist()


class Two(lc.ValidationModel):
    x: Annotated[int, lc.Alias("X")]
    y: int | None


class _OpaqueStream:
    """An Arrow C stream producer that PyArrow does not recognize as its own."""

    def __init__(self, table):
        self.table = table

    def __arrow_c_stream__(self, requested_schema=None):
        return self.table.__arrow_c_stream__(requested_schema)


@pytest.mark.parametrize("opaque", [False, True])
@pytest.mark.parametrize("cap", [0, 1, 2, 5])
def test_arrow_rejected_python_name_is_exact_at_every_cap(cap, opaque) -> None:
    pa = pytest.importorskip("pyarrow")
    table = pa.table({"x": [1]})
    for summarize in (False, True):
        options = lc.ValidationOptions(max_errors=cap, summarize=summarize)
        report = lc.arrow(_OpaqueStream(table) if opaque else table).validate(Two, options=options)
        assert report.error_count == 2
        assert [(e.field, e.code) for e in report.errors] == [
            ("x", "forbidden_name"), ("y", "missing_field"),
        ][:cap]
    report = lc.arrow(_OpaqueStream(table) if opaque else table).validate(Two, options=options)
    expected = [("x", "forbidden_name"), ("y", "missing_field")]
    assert report.error_count == 2
    assert [(e.field, e.code) for e in report.errors] == expected[:cap]
    assert {(g.field, g.code, g.count) for g in report.failure_summary} == {
        ("x", "forbidden_name", 1), ("y", "missing_field", 1),
    }


def test_arrow_metadata_summary_reserves_for_the_schema_not_u32() -> None:
    pa = pytest.importorskip("pyarrow")
    options = lc.ValidationOptions(max_errors=0, summarize=True)
    report = lc.arrow(pa.table({"order_id": ["1"], "quantity": [1]})).validate(Order, options=options)
    assert report.status == "invalid" and report.error_count == 1 and report.errors == ()
    assert report.workspace.managed_bytes < 1 << 20
    text = lc.arrow(None, text_sources={"order_id": lc.Utf8}).check_schema(
        Order, pa.schema([("order_id", pa.string()), ("quantity", pa.int64())]),
        coerce=True, options=options,
    )
    assert text.valid


def test_arrow_stream_budget_is_checked_before_pulling() -> None:
    pa = pytest.importorskip("pyarrow")
    pulls: list[int] = []
    batch = pa.record_batch({"order_id": [1], "quantity": [1]})

    def batches():
        for n in range(2):
            pulls.append(n)
            yield batch

    stream = pa.RecordBatchReader.from_batches(batch.schema, batches())
    with pytest.raises(lc.MemoryBudgetError):
        lc.arrow(stream).normalize(Order, options=lc.ValidationOptions(max_workspace_bytes=0))
    assert pulls == []


def test_arrow_output_budget_charges_the_whole_table() -> None:
    pa = pytest.importorskip("pyarrow")

    class Count(lc.ValidationModel):
        n: lc.Int64

    source = pa.table({"n": pa.array(["1"], type=pa.string())})
    reader = lc.arrow(source, text_sources={"n": lc.Utf8}, max_batches=1)
    with pytest.raises(lc.LimitExceededError):
        reader.normalize(Count, coerce=True, max_output_bytes=8)
    report, table = reader.normalize(Count, coerce=True, max_output_bytes=4096)
    assert report.valid and table.to_pydict() == {"n": [1]}
    with pytest.raises(lc.LimitExceededError):
        lc.arrow(pa.table({"n": [1]})).normalize(Count, max_output_bytes=8)


# Review regressions: records and JSON canonical passes


class Ignoring(lc.ValidationModel, extra="ignore"):
    x: int


@pytest.mark.parametrize("member", [b"1" * 1025, b"[" * 40 + b"]" * 40])
def test_json_parser_limits_apply_to_discarded_members(member) -> None:
    pytest.importorskip("licanius_json")
    document = b'[{"x":1,"y":' + member + b"}]"
    with pytest.raises(lc.LimitExceededError):
        lc.json(document).validate(Ignoring)


class ListOfAliased(lc.ValidationModel):
    y: list[Sequenced]


@pytest.mark.parametrize("cap", [1, 2])
def test_name_findings_merge_in_traversal_order(cap) -> None:
    row = {"y": [{"order_id": 1}, {"orderId": "bad"}]}
    report = lc.record(row).validate(ListOfAliased, options=lc.ValidationOptions(max_errors=cap))
    expected = [(("y", 0, "order_id"), "forbidden_name"), (("y", 1, "order_id"), "type_mismatch")]
    assert report.error_count == 2
    assert [(e.path, e.code) for e in report.errors] == expected[:cap]


@pytest.mark.parametrize("cap", [0, 3, 100])
def test_canonical_records_scan_streams_within_the_estimate(cap) -> None:
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    estimate = lc.records([]).estimate_workspace(Sequenced, options=options)
    pulled: list[int] = []

    def rows():
        for n in range(500):
            pulled.append(n)
            yield {"order_id": n} if n % 2 else {"orderId": n}

    report = lc.records(rows()).validate(Sequenced, options=options)
    assert report.workspace.managed_bytes == estimate.required_bytes
    assert report.error_count == 250 and len(report.errors) == min(cap, 250)
    assert all(e.code == "forbidden_name" for e in report.errors)
    assert [(g.field, g.code, g.count) for g in report.failure_summary] == [("order_id", "forbidden_name", 250)]
    with pytest.raises(lc.MemoryBudgetError):
        lc.records(rows()).validate(Sequenced, options=lc.ValidationOptions(
            max_errors=cap, max_workspace_bytes=estimate.required_bytes - 1, summarize=True,
        ))
    assert len(pulled) == 500


def test_configured_arrow_settings_survive_replace() -> None:
    settings = lc.ArrowSettings(text_sources={"x": lc.String})
    moved = dataclasses.replace(settings, workers=2)
    assert moved.workers == 2 and moved.text_sources == settings.text_sources
    assert dataclasses.replace(moved, workers=1) == settings


def test_records_output_ceiling_stops_the_pass_before_another_pull() -> None:
    class One(lc.ValidationModel):
        x: int

    def rows():
        yield {"x": 1}
        raise RuntimeError("second pull")

    with pytest.raises(lc.LimitExceededError):
        lc.records(rows()).normalize(One, max_output_bytes=216)
    report, output = lc.records([{"x": 1}]).normalize(One, max_output_bytes=217)
    assert report.valid and output == [{"x": 1}]
    report, output = lc.records(iter([{"x": "a"}, {"x": 2}])).normalize(One)
    assert output is None and report.error_count == 1


def test_records_coerced_output_ceiling_stops_the_pass_before_another_pull() -> None:
    class One(lc.ValidationModel):
        x: int

    class Text(lc.ValidationModel):
        s: str

    def rows(row):
        yield row
        raise RuntimeError("second pull")

    # Text converted to a number costs what the number does; kept text is exact.
    for model, row, cost in ((One, {"x": 1}, 217), (One, {"x": "1"}, 217), (Text, {"s": "abc"}, 252)):
        with pytest.raises(lc.LimitExceededError):
            lc.records(rows(row)).normalize(model, coerce=True, max_output_bytes=cost - 1)
        with pytest.raises(lc.ProducerError):
            lc.records(rows(row)).normalize(model, coerce=True, max_output_bytes=cost)
        report, output = lc.records([row]).normalize(model, coerce=True, max_output_bytes=cost)
        assert report.valid and len(output) == 1
    # A record the builder cannot shape is left to the kernel to report.
    report, output = lc.records(iter([{"y": 1}, {"x": "2"}])).normalize(One, coerce=True)
    assert output is None and report.error_count >= 1


def test_records_strict_normalization_reports_a_missing_key() -> None:
    class Pair(lc.ValidationModel):
        x: int
        y: int | None

    report, output = lc.records(iter([{"x": 1}, {"x": 2, "y": 3}])).normalize(Pair)
    assert output is None and [e.code for e in report.errors] == ["missing_field"]


def test_reader_is_not_closed_under_a_running_pass() -> None:
    import threading

    started, finish = threading.Event(), threading.Event()
    log: list[str] = []

    def rows():
        started.set()
        assert finish.wait(5)
        yield {"order_id": 1, "quantity": 1}

    @dataclasses.dataclass(frozen=True, slots=True)
    class Blocking(records.RecordsReader):
        reusable = True
        reopenable = True

        @contextmanager
        def open_source(self):
            log.append("acquire")
            try:
                yield rows()
            finally:
                log.append("release")

    for manual in ("open", "with", None):
        log.clear()
        started.clear()
        finish.clear()
        reader = Blocking()
        if manual == "open":
            reader.open()
        elif manual == "with":
            reader.__enter__()
        results: list[object] = []
        worker = threading.Thread(target=lambda: results.append(reader.validate(Order)))
        worker.start()
        assert started.wait(5)
        if manual == "open":
            with pytest.raises(lc.ReaderStateError, match="busy"):
                reader.close()
        elif manual == "with":
            with pytest.raises(lc.ReaderStateError, match="busy"):
                reader.__exit__(None, None, None)
        else:
            # A second automatic call finds the reader claimed and leaves it alone.
            with pytest.raises(lc.ReaderStateError):
                reader.validate(Order)
        assert log == ["acquire"]
        finish.set()
        worker.join(5)
        assert results and results[0].valid
        if manual == "with":
            reader.__exit__(None, None, None)
        reader.close()
        reader.close()
        assert log == ["acquire", "release"] and not reader.is_open


def test_arrow_ignored_columns_are_dropped_without_renames() -> None:
    pa = pytest.importorskip("pyarrow")

    class Loose(lc.ValidationModel, extra="ignore"):
        id: int

    table = pa.table({"id": [1], "junk": [2]})
    assert lc.arrow(table).validate(Loose).valid
    assert lc.arrow(_OpaqueStream(table)).validate(Loose).valid
    report, output = lc.arrow(table).normalize(Loose)
    assert report.valid and output.column_names == ["id"]
    assert lc.arrow(None).check_schema(Loose, table.schema).valid


def test_settings_constraints_run_without_the_records_adapter(monkeypatch) -> None:
    from licanius_api import _providers

    class Tuned(lc.JsonSettings):
        batch: Annotated[int, lc.Gt(0)] = 1
        label: Annotated[str, lc.MaxLength(3)] = "a"
        ratio: Annotated[float, lc.Gt(0)] | None = None

    adapter_for = _providers.adapter_for
    for missing in ({"records"}, {"records", "arrow"}):
        def only(name, missing=missing):
            if name in missing:
                raise ImportError(name)
            return adapter_for(name)

        monkeypatch.setattr(_providers, "adapter_for", only)
        assert Tuned(batch=2, ratio=None).batch == 2
        for kwargs, code in (
            ({"batch": 0}, "lower_bound"), ({"label": "abcd"}, "max_length"),
            ({"ratio": float("nan")}, "non_finite"), ({"label": "\ud800"}, "invalid_unicode"),
        ):
            with pytest.raises(lc.InvalidOptionError, match=code):
                Tuned(**kwargs)


def test_validation_findings_take_precedence_over_the_output_limit() -> None:
    pa = pytest.importorskip("pyarrow")

    class Short(lc.ValidationModel):
        s: Annotated[str, lc.MaxLength(10)]

    big = {"s": "a" * 100_000}

    def rows(*items):
        yield from items
        raise RuntimeError("pulled past the record that crossed the limit")

    for coerce in (False, True):
        for source in ([big], [{"s": "short"}, big], rows(big)):
            report, output = lc.records(source).normalize(Short, coerce=coerce, max_output_bytes=10_000)
            assert output is None and [e.code for e in report.errors] == ["max_length"]
        with pytest.raises(lc.LimitExceededError):
            lc.records(rows({"s": "a" * 20_000})).normalize(Text13, coerce=coerce, max_output_bytes=10_000)
    table = pa.table({"s": ["a" * 100_000]})
    assert lc.arrow(table).normalize(Short, max_output_bytes=10_000)[0].status == "invalid"

    def batches():
        yield table.to_batches()[0]
        raise RuntimeError("pulled past the batch that crossed the limit")

    stream = pa.RecordBatchReader.from_batches(table.schema, batches())
    assert lc.arrow(stream).normalize(Short, max_output_bytes=10_000)[0].status == "invalid"


class Text13(lc.ValidationModel):
    s: str


def test_json_output_limit_stops_before_the_result_is_built() -> None:
    import json as json_module
    import tracemalloc

    class Item(lc.ValidationModel):
        v: int

    class Nested(lc.ValidationModel):
        s: str
        items: list[Item]

    for model, row in ((Text13, {"s": "a" * 1000}), (Nested, {"s": "a" * 1000, "items": [{"v": 1}] * 3})):
        document = json_module.dumps([row] * 5000).encode()
        tracemalloc.start()
        try:
            with pytest.raises(lc.LimitExceededError):
                lc.json(document).normalize(model, max_output_bytes=100_000)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        # The full result would hold about 5 MB of text.
        assert peak < 2_000_000
    with pytest.raises(lc.LimitExceededError):
        lc.json(b'[{"s":"a"}]').normalize(Text13, max_output_bytes=249)
    report, output = lc.json(b'[{"s":"a"}]').normalize(Text13, max_output_bytes=250)
    assert report.valid and output == [{"s": "a"}]


def test_arrow_renamed_columns_keep_non_null_fields() -> None:
    pa = pytest.importorskip("pyarrow")

    class Order(lc.ValidationModel, extra="ignore"):
        order_id: Annotated[int, lc.Alias("orderId", accept=("oid",))]

    schema = pa.schema([pa.field("junk", pa.int64()), pa.field("oid", pa.int64(), nullable=False)])
    table = pa.table({"junk": [0, 0], "oid": [1, 2]}, schema=schema)
    assert lc.arrow(table).validate(Order).valid
    assert lc.arrow(_OpaqueStream(table)).validate(Order).valid
    report, output = lc.arrow(table).normalize(Order)
    assert report.valid
    assert output.to_pylist() == [{"order_id": 1}, {"order_id": 2}]
    assert lc.arrow(table.to_batches()[0]).normalize(Order)[0].valid


def test_model_formats_are_checked_when_the_model_compiles() -> None:
    from licanius_api._canonical import JsonFormat

    class Inner(lc.ValidationModel):
        a: int

    class Csv(lc.ValidationModel):
        payload: lc.Field = lc.Struct(Inner).format("csv")

    class Scalar(lc.ValidationModel):
        count: lc.Field = lc.Int64().format(JsonFormat())

    class Listed(lc.ValidationModel):
        items: lc.Field = lc.List(lc.Int64()).format(JsonFormat())

    with pytest.raises(lc.SchemaError, match="unsupported format"):
        lc.records([{"payload": '{"a":1}'}]).validate(Csv)
    with pytest.raises(lc.SchemaError, match="struct or list target"):
        lc.records([{"count": "1"}]).validate(Scalar)
    assert lc.records([{"items": "[1, 2]"}]).validate(Listed).valid


def test_adapter_from_another_release_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    from licanius_api import _providers

    def before_the_provider_protocol(name: str) -> Any:
        # A 0.12 adapter package imports, but has no provider module.
        error = ModuleNotFoundError(f"No module named {name!r}")
        error.name = name
        raise error

    monkeypatch.setattr(_providers, "import_module", before_the_provider_protocol)
    with pytest.raises(ImportError, match=r"licanius-records .*is not compatible with licanius-api .*matching versions"):
        _providers._schema_description_checker()


def test_native_output_copier_matches_the_python_cost_model(monkeypatch: pytest.MonkeyPatch) -> None:
    import datetime as dt
    import decimal

    import licanius_records._provider  # noqa: F401  # A normalization call loads it first.
    from licanius_api import _output

    assert _output._native_build() is not None

    class Item(lc.ValidationModel):
        label: Annotated[str, lc.Alias("Label")]
        weight: float | None

    # The copier keeps scalars as given; only their Python types set their cost.
    class Row(lc.ValidationModel):
        flag: bool
        count: int
        text: str
        data: str
        price: str
        day: str
        stamp: str
        span: str
        items: list[Item]
        tags: list[str | None]

    rows: list[object] = [
        {
            "flag": True, "count": 3, "text": "héllo \ud800", "data": b"\x00\x01", "price": decimal.Decimal("1.5"),
            "day": dt.date(2026, 1, 2), "stamp": dt.datetime(2026, 1, 2, 3), "span": dt.timedelta(seconds=1),
            "items": [{"Label": "a", "weight": None}, {"Label": "ünï", "weight": 2.5}], "tags": ["x", None],
        },
        {
            "flag": False, "count": -1, "text": "", "data": b"", "price": decimal.Decimal("0"),
            "day": dt.date(2026, 1, 3), "stamp": dt.datetime(2026, 1, 3), "span": dt.timedelta(0),
            "items": [], "tags": [],
        },
    ]
    root = Row.compile()._binding

    def build(names: str, limit: int, native: bool, single: bool) -> tuple[object, int]:
        if not native:
            monkeypatch.setattr(_output, "_native_build", lambda: None)
        try:
            builder = _output.Builder("direct", names, _output.OutputBudget(limit))  # type: ignore[arg-type]
            output = builder.struct(rows[0], root) if single else builder.records(rows, root)
            return output, builder.budget.used
        finally:
            monkeypatch.undo()

    for names in ("python", "alias"):
        for single in (False, True):
            python_output, total = build(names, 2**62, False, single)
            native_output, native_total = build(names, 2**62, True, single)
            assert native_output == python_output and native_total == total
            built = [native_output] if single else native_output
            assert all(row is not source for row, source in zip(built, rows))  # type: ignore[call-overload]
            # The ceiling trips at the same byte in both implementations.
            assert build(names, total, True, single)[1] == total
            for native in (False, True):
                with pytest.raises(lc.LimitExceededError):
                    build(names, total - 1, native, single)
    assert native_output["items"][1] == {"Label": "ünï", "weight": 2.5}  # type: ignore[index]


def test_bounded_output_skips_values_only_when_the_bound_fits() -> None:
    import decimal

    import licanius_records._provider as provider
    from licanius_api import _output

    class Inner(lc.ValidationModel):
        when: lc.Date32
        amount: float | None

    class Bounded(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]
        inner: Inner | None

    class Grows(lc.ValidationModel):
        qty: int
        note: str

    def builder(limit: int, *, fresh: bool = False, sources: list[object] | None = None) -> _output.Builder:
        return _output.Builder("direct", "python", _output.OutputBudget(limit), fresh=fresh, sources=sources)

    bounded = Bounded.compile()._binding
    grows = Grows.compile()._binding
    per_record = builder(0)._bound(bounded)
    assert per_record is not None
    assert builder(0)._bound(grows) is None

    import datetime as dt

    rows: list[object] = [{"qty": 3, "inner": {"when": dt.date(2026, 1, 2), "amount": None}}, {"qty": 4, "inner": None}]
    most = _output.LIST_BASE + len(rows) * (_output.LIST_ITEM + per_record)
    exact = builder(2**62)
    exact_output = exact.records([dict(row) for row in rows], bounded)  # type: ignore[call-overload]
    assert exact.budget.used < most

    # Fresh records are kept as they are when every record's bound fits.
    fresh_rows = [dict(row) for row in rows]  # type: ignore[call-overload]
    kept = builder(most, fresh=True)
    assert kept.records(fresh_rows, bounded) is fresh_rows
    assert kept.budget.used == most
    # Under the bound, each value is charged exactly, so the exact total still fits.
    tight = builder(exact.budget.used, fresh=True)
    assert tight.records([dict(row) for row in rows], bounded) == exact_output  # type: ignore[call-overload]
    assert tight.budget.used == exact.budget.used
    with pytest.raises(lc.LimitExceededError):
        builder(exact.budget.used - 1, fresh=True).records([dict(row) for row in rows], bounded)  # type: ignore[call-overload]

    # A record that is its own source is copied even when the bound fits.
    flat_rows: list[object] = [{"qty": 1, "inner": None}, {"qty": 2, "inner": None}]
    output = [{"qty": 1, "inner": None}, flat_rows[1]]
    built = builder(2**62, sources=flat_rows).records(output, bounded)
    assert built == flat_rows and built is not output
    assert all(row is not source for row, source in zip(built, flat_rows))
    # The native hook takes the bound only when asked.
    assert provider.build_output(
        output, ("struct", (("qty", "qty", None), ("inner", "inner", None))), 2**62, 0, decimal.Decimal, False,
        False, None, None,
    ) is not None


def test_flat_output_charges_surrogate_text_like_python(monkeypatch: pytest.MonkeyPatch) -> None:
    import licanius_records._provider  # noqa: F401
    from licanius_api import _output

    class Flat(lc.ValidationModel):
        qty: int
        note: str

    root = Flat.compile()._binding
    rows: list[object] = [{"qty": 1, "note": "a\ud800"}, {"qty": 2, "note": "ü"}, {"note": "keys out of order", "qty": 3}]

    def used(native: bool) -> int:
        if not native:
            monkeypatch.setattr(_output, "_native_build", lambda: None)
        try:
            builder = _output.Builder("direct", "python", _output.OutputBudget(2**62), fresh=True)
            output = builder.records([dict(row) for row in rows], root)  # type: ignore[call-overload]
            assert [list(row) for row in output] == [["qty", "note"]] * 3
            return builder.budget.used
        finally:
            monkeypatch.undo()

    assert used(True) == used(False)


def test_text_source_settings_reuse_their_prepared_operation() -> None:
    pytest.importorskip("pyarrow")
    import pyarrow as pa

    class Wide(lc.ValidationModel):
        a: int
        b: int

    batch = pa.record_batch([pa.array(["1"]), pa.array(["2"])], names=["a", "b"])
    schema = Wide.compile()
    first = lc.arrow(batch, text_sources={"a": lc.String, "b": lc.String})
    assert first.validate(schema, coerce=True).valid
    prepared = len(schema._prepared)
    # Equal snapshot mappings share one prepared operation; different ones do not.
    assert lc.arrow(batch, text_sources={"a": lc.String, "b": lc.String}).validate(schema, coerce=True).valid
    assert len(schema._prepared) == prepared
    with pytest.raises(lc.InvalidOptionError):
        lc.arrow(batch, text_sources={"a": lc.String, "c": lc.String}).validate(schema, coerce=True)
    report = lc.arrow(batch, text_sources={"a": lc.String}).validate(schema, coerce=True)
    assert not report.valid and len(schema._prepared) == prepared + 1
