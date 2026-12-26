"""Phase 0.13 reader-first behavior: the installed workflow, sessions, aliases,
names modes, settings, unsupported requests and report pickling."""

from __future__ import annotations

import dataclasses
import math
import pickle
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any

import licanius as lc
import licanius.records as records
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
    with lc.records.read(source) as orders:
        strict = orders.validate(Order)
        assert strict.status == "invalid" and strict.error_count == 1
        assert strict.errors[0].code == "type_mismatch"
        report, result = orders.normalize(Order, coerce=True)
        assert report.valid and report.rows_examined == 1
        assert result == [{"order_id": 1, "quantity": 2}]
    assert source == [{"order_id": 1, "quantity": "2", "trace": "discard"}]

    plan = Order.compile()
    rows = [{"order_id": 1, "quantity": 2}, {"order_id": 2, "quantity": 0}]
    report, result = lc.records.read(rows).normalize(plan)
    assert result is None and report.rows_examined == 2
    assert report.status == "invalid" and report.error_count == 1
    assert findings(report) == [(1, "quantity", "lower_bound")]


def test_installed_workflow_native_readers() -> None:
    pa = pytest.importorskip("pyarrow")
    pytest.importorskip("licanius_json")
    plan = Order.compile()
    payload = b'[{"order_id":1,"quantity":2},{"order_id":2,"quantity":0}]'
    table = pa.table({"order_id": [1, 2], "quantity": [2, 0]})
    for reader in (lc.json.read(payload), lc.arrow.read(table)):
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
        with lc.records.read(iter(rows)) as reader:
            report, result = reader.normalize(Order, options=opts)
        assert report.valid and report.rows_examined == 2 and result == expected

        reader = lc.json.read(bytes(payload))
        report, result = reader.normalize(Order, options=opts)
        del reader
        assert report.valid and result == expected

        table = pa.table({"order_id": [1, 2], "quantity": [2, 1]})
        stream = pa.RecordBatchReader.from_batches(table.schema, table.to_batches())
        with lc.arrow.read(stream) as reader:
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
    reader = lc.records.read(events)
    assert not reader.check_support(steps).supported
    report = reader.validate(steps)
    assert report.status == "unsupported" and report.error_count is None
    report, result = reader.normalize(Sequenced)  # the one-pass iterator is unused
    assert report.valid and result == [{"order_id": 1}, {"order_id": 2}, {"order_id": 4}]

    assert lc.records.read_one({"order_id": 1}).validate(Sequenced).errors[0].code == "forbidden_name"
    report = lc.arrow.read(pa.table({"orderId": [1, 2, 4]})).validate(steps)
    assert findings(report) == [(2, "order_id", "sequence_step")]

    plan = Order.compile()
    rows = [{"order_id": 1, "quantity": 2}, {"order_id": 2, "quantity": 0}]
    payload = b'[{"order_id":1,"quantity":2},{"order_id":2,"quantity":0}]'
    summary = lc.ValidationOptions(summarize=True)
    assert lc.json.read(payload).validate(plan, options=summary).failure_summary == (
        lc.records.read(rows).validate(plan, options=summary).failure_summary
    )
    assert lc.records.read(rows).validate(plan, options=summary).failure_summary is not None


# Sessions


def test_managed_session_rejects_reentry_and_manual_close() -> None:
    reader = lc.records.read([{"order_id": 1, "quantity": 1}])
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
    reader = lc.records.read(iter([{"order_id": 1, "quantity": 1}]))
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

    reader = lc.records.read(rows())
    with reader:
        with pytest.raises(lc.ProducerError):
            reader.validate(Order)
        assert reader.exhausted
        with pytest.raises(lc.ReaderStateError, match="failed"):
            reader.validate(Order)
        assert reader.check_support(Order).supported  # inspection still works
    assert not reader.is_open


@dataclasses.dataclass(frozen=True, slots=True)
class Counted(records.Reader):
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
    class Broken(records.Reader):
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
    report, result = lc.records.read_one({"orderId": 1}).normalize(Sequenced)
    assert report.valid and result == {"order_id": 1}
    report = lc.records.read_one({"order_id": 1}).validate(Sequenced)
    [issue] = report.errors
    assert (issue.code, issue.field, issue.path, issue.source_name) == (
        "forbidden_name", "order_id", ("order_id",), "order_id"
    )


def test_alias_allow_name_and_accept() -> None:
    for row in ({"orderId": 1}, {"order_id": 1}):
        report, result = lc.records.read_one(row).normalize(Lenient)
        assert report.valid and result == {"order_id": 1}
    report, result = lc.records.read_one({"order-id": 3}).normalize(Accepting)
    assert report.valid and result == {"order_id": 3}
    # Input-only alternatives are never echoed back.
    report, result = lc.records.read_one({"order-id": 3}).normalize(Accepting, names="alias")
    assert result == {"orderId": 3}


def test_names_modes_on_nested_models() -> None:
    row = {"lineItems": [{"SKU": "a"}, {"SKU": "b"}]}
    _, python = lc.records.read_one(row).normalize(Basket)
    _, alias = lc.records.read_one(row).normalize(Basket, names="alias")
    assert python == {"items": [{"sku": "a"}, {"sku": "b"}]}
    assert alias == row and alias is not row and alias["lineItems"] is not row["lineItems"]
    with pytest.raises(lc.InvalidOptionError, match="names"):
        lc.records.read_one(row).normalize(Basket, names="auto")


def test_nested_paths_use_python_names() -> None:
    report = lc.records.read_one({"lineItems": [{"SKU": "a"}, {"SKU": 2}]}).validate(Basket)
    [issue] = report.errors
    assert issue.field == "items" and issue.path == ("items", 1, "sku")
    assert issue.code == "type_mismatch"


# Settings


def test_builtin_settings_are_frozen_and_checked() -> None:
    settings = lc.records.Settings()
    with pytest.raises(dataclasses.FrozenInstanceError):
        settings.formats = {}  # type: ignore[misc]
    with pytest.raises(lc.InvalidOptionError, match="not a supported format"):
        lc.records.Settings(formats={"a": "json"})
    with pytest.raises(lc.InvalidOptionError, match="not a supported format"):
        lc.records.read([], formats={"a": object()})
    cleared = lc.records.Settings(formats={"a": None})
    assert dict(cleared.formats) == {("a",): None}
    source = {"a": None}
    snapshot = lc.records.Settings(formats=source)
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

    reader = lc.records.read(rows())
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
            lc.json.read(source).validate(Order)  # type: ignore[arg-type]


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
    report = lc.records.read([{"orderId": 1}, {"order_id": 2}]).validate(Sequenced)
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
    report, output = lc.arrow.read(table).normalize(Parent)
    assert report.valid
    assert output.to_pylist() == [{"a": {"x": 17}, "b": [{"x": 1}, {"x": 2}]}, {"a": None, "b": []}]
    assert output.column("a").null_count == 1
    _, aliased = lc.arrow.read(table).normalize(Parent, names="alias")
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
        report = lc.arrow.read(_OpaqueStream(table) if opaque else table).validate(Two, options=options)
        assert report.error_count == 2
        assert [(e.field, e.code) for e in report.errors] == [
            ("x", "forbidden_name"), ("y", "missing_field"),
        ][:cap]
    report = lc.arrow.read(_OpaqueStream(table) if opaque else table).validate(Two, options=options)
    expected = [("x", "forbidden_name"), ("y", "missing_field")]
    assert report.error_count == 2
    assert [(e.field, e.code) for e in report.errors] == expected[:cap]
    assert {(g.field, g.code, g.count) for g in report.failure_summary} == {
        ("x", "forbidden_name", 1), ("y", "missing_field", 1),
    }


def test_arrow_metadata_summary_reserves_for_the_schema_not_u32() -> None:
    pa = pytest.importorskip("pyarrow")
    options = lc.ValidationOptions(max_errors=0, summarize=True)
    report = lc.arrow.read(pa.table({"order_id": ["1"], "quantity": [1]})).validate(Order, options=options)
    assert report.status == "invalid" and report.error_count == 1 and report.errors == ()
    assert report.workspace.managed_bytes < 1 << 20
    text = lc.arrow.read(None, text_sources={"order_id": lc.Utf8}).check_schema(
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
        lc.arrow.read(stream).normalize(Order, options=lc.ValidationOptions(max_workspace_bytes=0))
    assert pulls == []


def test_arrow_output_budget_charges_the_whole_table() -> None:
    pa = pytest.importorskip("pyarrow")

    class Count(lc.ValidationModel):
        n: lc.Int64

    source = pa.table({"n": pa.array(["1"], type=pa.string())})
    reader = lc.arrow.read(source, text_sources={"n": lc.Utf8}, max_batches=1)
    with pytest.raises(lc.LimitExceededError):
        reader.normalize(Count, coerce=True, max_output_bytes=8)
    report, table = reader.normalize(Count, coerce=True, max_output_bytes=4096)
    assert report.valid and table.to_pydict() == {"n": [1]}
    with pytest.raises(lc.LimitExceededError):
        lc.arrow.read(pa.table({"n": [1]})).normalize(Count, max_output_bytes=8)


# Review regressions: records and JSON canonical passes


class Ignoring(lc.ValidationModel, extra="ignore"):
    x: int


@pytest.mark.parametrize("member", [b"1" * 1025, b"[" * 40 + b"]" * 40])
def test_json_parser_limits_apply_to_discarded_members(member) -> None:
    pytest.importorskip("licanius_json")
    document = b'[{"x":1,"y":' + member + b"}]"
    with pytest.raises(lc.LimitExceededError):
        lc.json.read(document).validate(Ignoring)


class ListOfAliased(lc.ValidationModel):
    y: list[Sequenced]


@pytest.mark.parametrize("cap", [1, 2])
def test_name_findings_merge_in_traversal_order(cap) -> None:
    row = {"y": [{"order_id": 1}, {"orderId": "bad"}]}
    report = lc.records.read_one(row).validate(ListOfAliased, options=lc.ValidationOptions(max_errors=cap))
    expected = [(("y", 0, "order_id"), "forbidden_name"), (("y", 1, "order_id"), "type_mismatch")]
    assert report.error_count == 2
    assert [(e.path, e.code) for e in report.errors] == expected[:cap]


@pytest.mark.parametrize("cap", [0, 3, 100])
def test_canonical_records_scan_streams_within_the_estimate(cap) -> None:
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    estimate = lc.records.read([]).estimate_workspace(Sequenced, options=options)
    pulled: list[int] = []

    def rows():
        for n in range(500):
            pulled.append(n)
            yield {"order_id": n} if n % 2 else {"orderId": n}

    report = lc.records.read(rows()).validate(Sequenced, options=options)
    assert report.workspace.managed_bytes == estimate.required_bytes
    assert report.error_count == 250 and len(report.errors) == min(cap, 250)
    assert all(e.code == "forbidden_name" for e in report.errors)
    assert [(g.field, g.code, g.count) for g in report.failure_summary] == [("order_id", "forbidden_name", 250)]
    with pytest.raises(lc.MemoryBudgetError):
        lc.records.read(rows()).validate(Sequenced, options=lc.ValidationOptions(
            max_errors=cap, max_workspace_bytes=estimate.required_bytes - 1, summarize=True,
        ))
    assert len(pulled) == 500


def test_configured_arrow_settings_survive_replace() -> None:
    settings = lc.arrow.Settings(text_sources={"x": lc.String})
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
        lc.records.read(rows()).normalize(One, max_output_bytes=216)
    report, output = lc.records.read([{"x": 1}]).normalize(One, max_output_bytes=217)
    assert report.valid and output == [{"x": 1}]
    report, output = lc.records.read(iter([{"x": "a"}, {"x": 2}])).normalize(One)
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
            lc.records.read(rows(row)).normalize(model, coerce=True, max_output_bytes=cost - 1)
        with pytest.raises(lc.ProducerError):
            lc.records.read(rows(row)).normalize(model, coerce=True, max_output_bytes=cost)
        report, output = lc.records.read([row]).normalize(model, coerce=True, max_output_bytes=cost)
        assert report.valid and len(output) == 1
    # A record the builder cannot shape is left to the kernel to report.
    report, output = lc.records.read(iter([{"y": 1}, {"x": "2"}])).normalize(One, coerce=True)
    assert output is None and report.error_count >= 1


def test_records_strict_normalization_reports_a_missing_key() -> None:
    class Pair(lc.ValidationModel):
        x: int
        y: int | None

    report, output = lc.records.read(iter([{"x": 1}, {"x": 2, "y": 3}])).normalize(Pair)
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
    class Blocking(records.Reader):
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
    assert lc.arrow.read(table).validate(Loose).valid
    assert lc.arrow.read(_OpaqueStream(table)).validate(Loose).valid
    report, output = lc.arrow.read(table).normalize(Loose)
    assert report.valid and output.column_names == ["id"]
    assert lc.arrow.read(None).check_schema(Loose, table.schema).valid


def test_settings_constraints_run_without_the_records_adapter(monkeypatch) -> None:
    from licanius_api import _providers

    class Tuned(lc.json.Settings):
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

    def over_budget_row():
        yield {"s": "a" * 20_000}
        pytest.fail("pulled past a valid record that crossed the output limit")

    for coerce in (False, True):
        for source, errors in (([big], 1), ([{"s": "short"}, big], 1), (iter([big, big]), 2)):
            report, output = lc.records.read(source).normalize(Short, coerce=coerce, max_output_bytes=10_000)
            assert output is None and [e.code for e in report.errors] == ["max_length"] * errors
        with pytest.raises(lc.LimitExceededError):
            lc.records.read(over_budget_row()).normalize(Text13, coerce=coerce, max_output_bytes=10_000)
    table = pa.table({"s": ["a" * 100_000]})
    assert lc.arrow.read(table).normalize(Short, max_output_bytes=10_000)[0].status == "invalid"

    batch = table.to_batches()[0]
    stream = pa.RecordBatchReader.from_batches(table.schema, [batch, batch])
    report, output = lc.arrow.read(stream).normalize(Short, max_output_bytes=10_000)
    assert output is None and report.error_count == report.rows_examined == 2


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
                lc.json.read(document).normalize(model, max_output_bytes=100_000)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        # The full result would hold about 5 MB of text.
        assert peak < 2_000_000
    with pytest.raises(lc.LimitExceededError):
        lc.json.read(b'[{"s":"a"}]').normalize(Text13, max_output_bytes=249)
    report, output = lc.json.read(b'[{"s":"a"}]').normalize(Text13, max_output_bytes=250)
    assert report.valid and output == [{"s": "a"}]


def test_arrow_renamed_columns_keep_non_null_fields() -> None:
    pa = pytest.importorskip("pyarrow")

    class Order(lc.ValidationModel, extra="ignore"):
        order_id: Annotated[int, lc.Alias("orderId", accept=("oid",))]

    schema = pa.schema([pa.field("junk", pa.int64()), pa.field("oid", pa.int64(), nullable=False)])
    table = pa.table({"junk": [0, 0], "oid": [1, 2]}, schema=schema)
    assert lc.arrow.read(table).validate(Order).valid
    assert lc.arrow.read(_OpaqueStream(table)).validate(Order).valid
    report, output = lc.arrow.read(table).normalize(Order)
    assert report.valid
    assert output.to_pylist() == [{"order_id": 1}, {"order_id": 2}]
    assert lc.arrow.read(table.to_batches()[0]).normalize(Order)[0].valid


def test_model_formats_are_checked_when_the_model_compiles() -> None:
    from licanius.json import JsonFormat

    class Inner(lc.ValidationModel):
        a: int

    class Csv(lc.ValidationModel):
        payload: lc.Field = lc.Struct(Inner).format("csv")

    class Scalar(lc.ValidationModel):
        count: lc.Field = lc.Int64().format(JsonFormat())

    class Listed(lc.ValidationModel):
        items: lc.Field = lc.List(lc.Int64()).format(JsonFormat())

    with pytest.raises(lc.SchemaError, match="unsupported format"):
        lc.records.read([{"payload": '{"a":1}'}]).validate(Csv)
    with pytest.raises(lc.SchemaError, match="struct or list target"):
        lc.records.read([{"count": "1"}]).validate(Scalar)
    assert lc.records.read([{"items": "[1, 2]"}]).validate(Listed).valid


def test_adapter_from_another_release_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    from licanius_api import _providers

    def before_the_provider_protocol(name: str) -> Any:
        # A 0.12 adapter package imports, but has no provider module.
        error = ModuleNotFoundError(f"No module named {name!r}")
        error.name = name
        raise error

    monkeypatch.setattr(_providers, "import_module", before_the_provider_protocol)
    with pytest.raises(ImportError, match=r"licanius\.records .*is not compatible with licanius\.api .*matching versions"):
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
    first = lc.arrow.read(batch, text_sources={"a": lc.String, "b": lc.String})
    assert first.validate(schema, coerce=True).valid
    prepared = len(schema._prepared)
    # Equal snapshot mappings share one prepared operation; different ones do not.
    assert lc.arrow.read(batch, text_sources={"a": lc.String, "b": lc.String}).validate(schema, coerce=True).valid
    assert len(schema._prepared) == prepared
    with pytest.raises(lc.InvalidOptionError):
        lc.arrow.read(batch, text_sources={"a": lc.String, "c": lc.String}).validate(schema, coerce=True)
    report = lc.arrow.read(batch, text_sources={"a": lc.String}).validate(schema, coerce=True)
    assert not report.valid and len(schema._prepared) == prepared + 1


@pytest.mark.parametrize("route", ["records", "json"])
@pytest.mark.parametrize("cap", [0, 1, 3, 100])
def test_flat_external_spelling_resolves_in_native_scan(
    route: str, cap: int, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json
    from licanius_api import _routes

    class External(lc.ValidationModel):
        quantity: Annotated[int, lc.Ge(1), lc.Alias("Q")]
        code: int

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("flat aliases should reach native lookup without a Python pre-pass")

    monkeypatch.setattr(_routes, "Canonicalizer", unexpected)
    monkeypatch.setattr(json, "loads", unexpected)
    rows = [
        {"Q": 1, "code": 4},
        {"quantity": 2, "Q": 0, "code": 4},
        {"Q": 0, "quantity": 2, "code": 4},
        {"Q": 1, "quantity": 1, "extra": 0},
        {"quantity": 1, "code": 4},
        {"code": 4},
        {"Q": 0, "code": 4},
        {"Q": 2, "code": 4},
    ]
    expected = [
        (1, "quantity", "forbidden_name", "quantity"),
        (2, "quantity", "forbidden_name", "quantity"),
        (3, "quantity", "forbidden_name", "quantity"),
        (3, "code", "missing_field", None),
        (3, None, "extra_field", "extra"),
        (4, "quantity", "forbidden_name", "quantity"),
        (5, "quantity", "missing_field", None),
        (6, "quantity", "lower_bound", None),
    ]
    raw = json.dumps(rows).replace('"quantity"', '"qu\\u0061ntity"').encode()
    reader = lc.records.read(rows) if route == "records" else lc.json.read(raw)
    opts = lc.ValidationOptions(max_errors=cap)
    report = reader.validate(External, options=opts)
    assert report.rows_examined == len(rows)
    assert report.error_count == len(expected)
    assert [(e.row, e.field, e.code, e.source_name) for e in report.errors] == expected[:cap]
    normalized, output = reader.normalize(External, coerce=True, options=opts)
    assert output is None and normalized.errors == report.errors
    assert normalized.error_count == len(expected)
    valid = lc.records.read([{"code": 2, "Q": "1"}]) if route == "records" else lc.json.read(b'[{"code":2,"Q":"1"}]')
    for names, key in (("python", "quantity"), ("alias", "Q")):
        result, output = valid.normalize(External, names=names, coerce=True)
        assert result.valid and output == [{key: 1, "code": 2}]
        assert list(output[0]) == [key, "code"]


@pytest.mark.parametrize("key", [b"order_id", b"orderId"])
def test_flat_alias_repeated_decoded_json_key_still_raises(key: bytes) -> None:
    data = b'[{"' + key + b'":1,"\\u006f' + key[1:] + b'":2}]'
    with pytest.raises(lc.JsonDocumentError, match="duplicate_key"):
        lc.json.read(data).validate(Sequenced, options=lc.ValidationOptions(max_errors=0))


@pytest.mark.parametrize("converted", [(), (0,), (1, 2), (0, 1, 2)])
def test_mixed_normalization_detaches_only_after_budget_check(converted: tuple[int, ...]) -> None:
    class Pair(lc.ValidationModel):
        x: int
        y: int

    source = [{"x": "1" if i in converted else 1, "y": 2} for i in range(3)]
    snapshot = [row.copy() for row in source]
    exact = 64 + len(source) * (8 + 64 + 2 * (48 + 1 + 32))
    for limit in (exact, lc.DEFAULT_MAX_OUTPUT_BYTES):
        report, data = lc.records.read(source).normalize(Pair, coerce=True, max_output_bytes=limit)
        assert report.valid and data == [{"x": 1, "y": 2}] * len(source)
        assert data is not source and all(row is not orig for row, orig in zip(data, source))
        data[-1]["x"] = 3
        assert source == snapshot
    with pytest.raises(lc.LimitExceededError):
        lc.records.read(source).normalize(Pair, coerce=True, max_output_bytes=exact - 1)
    assert source == snapshot
    empty: list[dict[str, object]] = []
    _, output = lc.records.read(empty).normalize(Pair, coerce=True)
    assert output == [] and output is not empty


def test_default_reader_settings_preserve_strict_options_and_independent_state() -> None:
    with pytest.raises(lc.InvalidOptionError):
        lc.arrow.read(None, workers=True)
    with pytest.raises(lc.InvalidOptionError):
        lc.json.read(b"[]", large_string_cache=0)  # type: ignore[arg-type]
    with pytest.raises(lc.InvalidOptionError):
        lc.records.read([]).validate(Sequenced, coerce=0)  # type: ignore[arg-type]
    first, second = lc.records.read([]), lc.records.read([])
    with first:
        assert first.is_open and not second.is_open
        assert second.validate(Sequenced).valid
        assert first.is_open and not second.is_open


def test_repeated_issue_templates_keep_distinct_rows_and_lazy_messages() -> None:
    rows = [{"order_id": 1}, {"orderId": "bad"}] * 60
    result = lc.records.read(rows).validate(Sequenced)
    assert result.error_count == 120 and len(result.errors) == 100
    for i, issue in enumerate(result.errors):
        assert issue.row == i and issue.path == ("order_id",)
        assert issue.code == ("type_mismatch" if i % 2 else "forbidden_name")
        assert issue.source_name == (None if i % 2 else "order_id")
        restored = pickle.loads(pickle.dumps(issue))
        assert restored == issue and restored.message == issue.message


def test_wide_flat_alias_slot_clears_after_rejection() -> None:
    import json

    fields = {f"field_{i}": Annotated[int, lc.Alias(f"x{i}")] for i in range(70)}
    model = type("WideAliases", (lc.ValidationModel,), {"__annotations__": fields})
    valid = {f"x{i}": i for i in range(70)}
    rows = [dict(valid, field_69=1), {k: v for k, v in valid.items() if k != "x69"}, valid]
    for reader in (lc.records.read(rows), lc.json.read(json.dumps(rows).encode())):
        plan = reader.estimate_workspace(model)
        assert plan.required_bytes is not None
        opts = lc.ValidationOptions(max_workspace_bytes=plan.required_bytes)
        result = reader.validate(model, options=opts)
        assert result.error_count == 2 and findings(result) == [
            (0, "field_69", "forbidden_name"), (1, "field_69", "missing_field"),
        ]
        with pytest.raises(lc.MemoryBudgetError):
            reader.validate(model, options=dataclasses.replace(opts, max_workspace_bytes=plan.required_bytes - 1))


@pytest.mark.parametrize("cap", [0, 1, 4, 100])
def test_ordered_records_fall_back_without_counting_a_partial_row_twice(cap: int) -> None:
    class Pair(lc.ValidationModel):
        left: Annotated[lc.Int64, lc.Ge(1)]
        right: int

    rows = [
        {"left": 3, "right": 4},
        {"left": 0, "right": True},
        {"left": None, "right": 1},
        {"left": 0, "right": "5"},  # A conversion after a finding in the same row.
        {"right": 4, "left": 0},
        {"left": 5, "other": 3},
    ]
    before = [row.copy() for row in rows]
    expected = [
        (1, "left", "lower_bound"), (1, "right", "type_mismatch"),
        (2, "left", "null_not_allowed"), (3, "left", "lower_bound"),
        (4, "left", "lower_bound"), (5, "right", "missing_field"), (5, None, "extra_field"),
    ]
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    for reader in (lc.records.read(rows), lc.records.read(iter(rows))):
        result = reader.validate(Pair, coerce=True, options=options)
        assert result.rows_examined == len(rows) and result.error_count == len(expected)
        assert findings(result) == expected[:cap]
        assert {(g.field, g.code, g.count) for g in result.failure_summary} == {
            ("left", "lower_bound", 3), ("right", "type_mismatch", 1), ("left", "null_not_allowed", 1),
            ("right", "missing_field", 1), (None, "extra_field", 1),
        }
    result, output = lc.records.read(rows).normalize(Pair, coerce=True, options=options)
    assert result.error_count == len(expected) and findings(result) == expected[:cap]
    assert output is None and rows == before


def test_unchanged_records_detach_each_occurrence_and_respect_both_limits() -> None:
    class Pair(lc.ValidationModel):
        x: int
        y: int

    row = {"x": 1, "y": 2}
    source = [row] * 257
    reader = lc.records.read(source)
    required = reader.estimate_workspace(Pair, operation="normalize", coerce=True).required_bytes
    assert required is not None
    exact = 64 + len(source) * (8 + 64 + 2 * (48 + 1 + 32))
    options = lc.ValidationOptions(max_workspace_bytes=required)
    result, output = reader.normalize(Pair, options=options, coerce=True, max_output_bytes=exact)
    assert result.valid and output == source and output is not source
    assert len({id(item) for item in output}) == len(source)
    output[0]["x"] = 9
    assert row == output[-1] == {"x": 1, "y": 2}
    with pytest.raises(lc.MemoryBudgetError):
        reader.normalize(Pair, coerce=True, options=dataclasses.replace(options, max_workspace_bytes=required - 1))
    with pytest.raises(lc.LimitExceededError):
        reader.normalize(Pair, coerce=True, options=options, max_output_bytes=exact - 1)
    assert not reader.is_open and reader.validate(Pair).valid


def test_automatic_builtin_pass_is_claimed_and_closes_on_producer_failure() -> None:
    def rows():
        assert reader.is_open
        with pytest.raises(lc.ReaderStateError, match="overlapping"):
            reader.validate(Sequenced)
        with pytest.raises(lc.ReaderStateError, match="busy"):
            reader.close()
        yield {"orderId": 1}
        raise RuntimeError("broken stream")

    reader = lc.records.read(rows())
    with pytest.raises(lc.ProducerError):
        reader.validate(Sequenced)
    assert not reader.is_open and reader.exhausted
    with pytest.raises(lc.ReaderExhaustedError):
        reader.validate(Sequenced)


def test_factory_settings_bind_at_first_use_and_open_source_override_is_honored(monkeypatch) -> None:
    log = []
    reader = lc.records.read([])
    reader.settings = lc.records.Settings(max_rows=1)

    @contextmanager
    def opened():
        log.append("enter")
        try:
            yield [{"orderId": 3}]
        finally:
            log.append("exit")

    monkeypatch.setattr(reader, "open_source", opened)
    assert reader.validate(Sequenced).rows_examined == 1
    reader.settings = lc.records.Settings(max_rows=2)
    with pytest.raises(lc.ReaderStateError, match="settings changed"):
        reader.validate(Sequenced)
    assert log == ["enter", "exit"]


def test_arrow_identity_projection_preserves_fields_and_charges_full_output() -> None:
    pa = pytest.importorskip("pyarrow")

    class Pair(lc.ValidationModel):
        x: int
        y: int

    field = pa.field("x", pa.int64(), nullable=False, metadata={b"key": b"value"})
    schema = pa.schema([field, pa.field("y", pa.int64(), nullable=False)])
    batch = pa.record_batch([[1, 2], [3, 4]], schema=schema)
    for source in (batch, batch.replace_schema_metadata({b"source": b"private"})):
        reader = lc.arrow.read(source)
        report, table = reader.normalize(Pair)
        assert report.valid and table.schema.equals(schema, check_metadata=True)
        assert table.to_pylist() == [{"x": 1, "y": 3}, {"x": 2, "y": 4}]
        with pytest.raises(lc.LimitExceededError):
            reader.normalize(Pair, max_output_bytes=1)


def test_consecutive_diagnostics_keep_wire_paths_and_per_call_limits() -> None:
    class Ranges(lc.ValidationModel):
        x: Annotated[int, lc.Ge(1)]
        y: Annotated[int, lc.Ge(1)]

    rows = [{"x": 0, "y": 1}] * 35 + [{"x": 1, "y": 0}] * 35 + [{"x": 0, "y": 1}] * 35
    reader = lc.records.read(rows)
    full = reader.validate(Ranges, options=lc.ValidationOptions(max_errors=105))
    assert [(item.row, item.path) for item in full.errors] == [
        (i, ("y" if 35 <= i < 70 else "x",)) for i in range(105)
    ]
    assert len({id(issue) for issue in full.errors}) == 105
    count_only = reader.validate(Ranges, options=lc.ValidationOptions(max_errors=0, max_workspace_bytes=65536))
    assert count_only.error_count == full.error_count == 105 and not count_only.errors
    assert count_only.workspace.limit_bytes == 65536
    assert full.workspace.limit_bytes == lc.ValidationOptions().max_workspace_bytes
    empty = lc.records.read([]).validate(Ranges)
    assert empty.execution.effective_workers == 0 and full.execution.effective_workers == 1


@pytest.mark.parametrize("use_native", [True, False])
def test_direct_validation_checks_every_wire_result_even_on_a_template_hit(monkeypatch, use_native: bool) -> None:
    from licanius_api import _execution, _providers

    schema = Sequenced.compile()
    assert lc.records.read([{"orderId": 1}]).validate(schema).valid
    if use_native:
        assert _providers._native_diagnostic("check_validation_wire") is not None
    else:
        monkeypatch.setattr(_providers, "_native_diagnostic", lambda name: None)
    report = _execution.prepare_validation_report(_execution.Translator(schema._binding, "direct"), 2, 1, 1000)
    failures = ((0, 0, "orderId", "type_mismatch"), (1, 0, "orderId", "type_mismatch"))
    wire = ("data", 2, 2, failures, 8, (("report", 8),), 1, (), None)
    expected = [(0, "order_id", "type_mismatch"), (1, "order_id", "type_mismatch")]
    assert findings(report(wire)) == expected
    for index, value in (
        (0, "metadata"), (1, True), (2, -1), (2, 2**64), (3, failures[:1]), (3, failures[::-1]),
        (3, (failures[0], (2, *failures[1][1:]))), (3, (failures[0], (1, 0, "orderId", "unknown"))),
        (4, -1), (5, (("report", False),)), (6, 2), (7, ("other",)), (8, ((0, None, "type_mismatch", 2),)),
    ):
        changed = (*wire[:index], value, *wire[index + 1:])
        with pytest.raises(lc.AdapterProtocolError):
            report(changed)
    assert findings(report(wire)) == expected
    as_mapping = dict(zip((
        "kind", "rows_examined", "error_count", "errors", "managed_bytes",
        "capacities", "effective_workers", "simd_backends", "failure_summary",
    ), wire))
    assert report(as_mapping) == report(wire)
    assert pickle.loads(pickle.dumps(report(wire))) == report(wire)


def test_default_validation_cache_keeps_adapter_cardinality_options_and_models_separate() -> None:
    class Entry(lc.ValidationModel):
        x: int

    class Different(lc.ValidationModel):
        y: int

    first, second = Entry.compile(), Different.compile()
    row = {"x": 1}
    many = lc.records.read([row])
    for _ in range(2):
        assert lc.records.read_one(row).validate(first).rows_examined == 1
        assert many.validate(first, options=lc.ValidationOptions()).valid
        assert many.validate(second).error_count == 2
        assert lc.json.read(b"[]").validate(first).rows_examined == 0
        assert lc.records.read([]).validate(first).rows_examined == 0
        assert lc.records.read([{"x": "3"}]).validate(first, coerce=True).valid
        assert not lc.records.read([{"x": "3"}]).validate(first).valid
        with pytest.raises(lc.LimitExceededError):
            lc.records.read([row], max_rows=0).validate(first)
        with pytest.raises(lc.MemoryBudgetError):
            many.validate(first, options=lc.ValidationOptions(max_workspace_bytes=0))
        with pytest.raises(lc.InvalidOptionError):
            many.validate(first, coerce=0, options=lc.ValidationOptions())  # type: ignore[arg-type]
        with pytest.raises(lc.InvalidOptionError):
            many.validate(first, options=False)  # type: ignore[arg-type]
        row["x"] = 2
        assert many.validate(first).valid
        row["x"] = True
        assert findings(many.validate(first)) == [(0, "x", "type_mismatch")]
        row["x"] = 1


def test_direct_arrow_switches_between_empty_valid_dense_and_metadata_on_one_plan() -> None:
    pa = pytest.importorskip("pyarrow")

    class Entry(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    schema = Entry.compile()
    array = pa.array([1] * 4096 + [0] * 4096, type=pa.int64())
    batches = [pa.record_batch([array.slice(start, n)], names=["qty"])
               for start, n in [(0, 0), (0, 1), (0, 4096), (4096, 4096)]]
    bad = pa.record_batch([pa.array(["3"])], names=["qty"])
    for cap in (100, 0, 1, 5000):
        opts = lc.ValidationOptions(max_errors=cap)
        for batch in batches:
            result = lc.arrow.read(batch).validate(schema, options=opts)
            count = 4096 if batch is batches[-1] else 0
            assert result.rows_examined == batch.num_rows and result.error_count == count
            assert result.execution.effective_workers == int(bool(batch.num_rows))
            assert findings(result) == [(i, "qty", "lower_bound") for i in range(min(count, cap))]
            assert result.truncated == (count > cap)
            assert result.failure_summary is None
        mismatch = lc.arrow.read(bad).validate(schema, options=opts)
        assert mismatch.stage == "metadata" and not mismatch.valid and not mismatch.rows_examined
        summarized = lc.arrow.read(batches[-1]).validate(schema, options=dataclasses.replace(opts, summarize=True))
        assert [(item.code, item.count) for item in summarized.failure_summary] == [("lower_bound", 4096)]
        assert lc.arrow.read(batches[2]).validate(schema).valid


@pytest.mark.parametrize("table", [False, True])
@pytest.mark.parametrize("summarize", [False, True])
def test_empty_arrow_replay_keeps_reports_and_operations_separate(table, summarize) -> None:
    pa = pytest.importorskip("pyarrow")

    class Entry(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    schema = Entry.compile()
    options = lc.ValidationOptions(summarize=summarize)
    batch = pa.record_batch([pa.array([], type=pa.int64())], names=["qty"])
    reader = lc.arrow.read(pa.Table.from_batches([batch]) if table else batch)
    assert reader.reusable and reader.reopenable
    with reader:
        first = reader.validate(schema, options=options)
        normalized, result = reader.normalize(schema, options=options)
        assert result.num_rows == 0 and result.column_names == ["qty"]
        metadata = reader.check_schema(schema, batch.schema, options=options)
    again = reader.validate(schema, options=options)
    assert first == again and first is not again
    assert first.operation == "validate" and first.stage == "data"
    assert normalized.operation == "normalize" and normalized.stage == "data"
    assert metadata.operation == "check_schema" and metadata.stage == "metadata"
    for report in (first, normalized, metadata, again):
        assert report.valid and report.rows_examined == report.error_count == 0
        assert report.errors == () and not report.truncated
        assert report.failure_summary == (() if summarize else None)
        assert report.execution.effective_workers == 0 and report.execution.simd_backends == ()
        restored = pickle.loads(pickle.dumps(report))
        assert restored == report and hash(restored) == hash(report)

    wrong = pa.record_batch([pa.array([], type=pa.string())], names=["qty"])
    mismatch = lc.arrow.read(wrong).validate(schema, options=options)
    assert mismatch.stage == "metadata" and mismatch.error_count == 1
    assert mismatch.errors[0].code == "physical_type"
    assert reader.validate(schema, options=options) == first


def test_empty_arrow_stream_checks_budget_and_exhausts_once(track_arrow_stream) -> None:
    pa = pytest.importorskip("pyarrow")
    schema = Sequenced.compile()
    source = pa.RecordBatchReader.from_batches(pa.schema([("orderId", pa.int64())]), [])
    stream = track_arrow_stream(source)
    reader = lc.arrow.read(stream, max_batches=0)
    assert not reader.reusable and not reader.reopenable
    required = reader.estimate_workspace(schema).required_bytes
    assert required is not None
    with pytest.raises(lc.MemoryBudgetError):
        lc.arrow.read(stream, max_batches=0).validate(schema, options=lc.ValidationOptions(max_workspace_bytes=required - 1))
    assert stream.stream_releases == 0
    report = reader.validate(schema, options=lc.ValidationOptions(max_workspace_bytes=required))
    assert report.valid and report.stage == "data" and report.rows_examined == 0
    assert report.workspace.managed_bytes == report.workspace.limit_bytes == required
    assert reader.exhausted
    with pytest.raises(lc.ReaderExhaustedError):
        reader.validate(schema)
    assert stream.stream_releases == 1 and stream.batch_releases == ()


def test_arrow_text_stream_at_zero_batch_limit_probes_and_releases(track_arrow_stream) -> None:
    pa = pytest.importorskip("pyarrow")

    class Entry(lc.ValidationModel):
        qty: lc.Int64

    arrow_schema = pa.schema([("qty", pa.string())])
    empty = pa.record_batch([pa.array([], type=pa.string())], schema=arrow_schema)
    settings = {"max_batches": 0, "text_sources": {"qty": lc.Utf8}}
    ended = track_arrow_stream(pa.RecordBatchReader.from_batches(arrow_schema, []))
    report = lc.arrow.read(ended, **settings).validate(Entry, coerce=True)
    assert report.valid and report.rows_examined == 0 and report.stage == "data"
    assert ended.stream_releases == 1 and ended.batch_releases == ()

    live = track_arrow_stream(pa.RecordBatchReader.from_batches(arrow_schema, [empty]))
    with pytest.raises(lc.LimitExceededError, match="max_batches"):
        lc.arrow.read(live, **settings).validate(Entry, coerce=True)
    assert live.stream_releases == 1 and live.batch_releases == (1,)


@pytest.mark.parametrize("cap", [0, 1, 100, 101, 102])
def test_arrow_dense_prefix_across_batches_keeps_exact_summary_and_budget(cap: int) -> None:
    pa = pytest.importorskip("pyarrow")

    class Entry(lc.ValidationModel):
        quantity: Annotated[lc.Int64, lc.Alias("qty"), lc.Ge(1)]

    array = pa.array([8] + [0] * 100 + [None, 0], type=pa.int64())
    table = pa.table({"qty": pa.chunked_array([array.slice(1, 17), array.slice(18, 0), array.slice(18)])})
    schema = Entry.compile()
    reader = lc.arrow.read(table)
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    required = reader.estimate_workspace(schema, options=options).required_bytes
    assert required is not None
    with pytest.raises(lc.MemoryBudgetError):
        reader.validate(schema, options=dataclasses.replace(options, max_workspace_bytes=required - 1))
    report = reader.validate(schema, options=dataclasses.replace(options, max_workspace_bytes=required))
    assert report.rows_examined == report.error_count == 102
    assert report.truncated == (cap < 102)
    assert findings(report) == [
        (i, "quantity", "null_not_allowed" if i == 100 else "lower_bound") for i in range(cap)
    ]
    assert [(g.field_index, g.field, g.code, g.count) for g in report.failure_summary] == [
        (0, "quantity", "lower_bound", 101), (0, "quantity", "null_not_allowed", 1),
    ]
    assert len({id(e) for e in report.errors}) == cap
    assert all(e.path == ("quantity",) and e.field_index == 0 for e in report.errors)
    assert array.to_pylist() == [8] + [0] * 100 + [None, 0]
    del reader, table, array
    restored = pickle.loads(pickle.dumps(report))
    assert restored == report
    assert [e.message for e in restored.errors] == [e.message for e in report.errors]


def test_arrow_repeated_prefix_requires_all_flat_coordinates_to_match() -> None:
    from licanius_arrow import _provider

    def repeated(items):
        wire = ("data", 3, len(items), items, 8, (("report", 8),), 1, (), None)
        reason, shared = _provider.check_arrow_wire(wire, 3, 1)
        assert reason == _provider.check_validation_wire(wire, 3, 1)
        return shared
    first = (0, 0, "quantity", "lower_bound")
    second = (1, *first[1:])
    assert repeated((first, second))
    assert not repeated(()) and not repeated((first,))
    for last in (
        (2, 1, *first[2:]), (2, 0, "price", first[3]), (2, 0, first[2], "upper_bound"),
        (2, 0, "".join(["quant", "ity"]), first[3]), (2, *first[1:], ("quantity",), False),
        (2, *first[1:], None, False, "year"), (2, *first[1:], (), False, None, "rule"),
        (2,), None,
    ):
        assert not repeated((first, second, last))


@pytest.mark.parametrize("native", [False, True])
def test_arrow_direct_summary_checks_every_row_and_bucket(monkeypatch, native: bool) -> None:
    from licanius_api import _execution, _providers

    if not native:
        monkeypatch.setattr(_providers, "_native_diagnostic", lambda name: None)
    translate = _execution.Translator(Sequenced.compile()._binding, "direct")
    report = _execution.prepare_validation_report(translate, 2, 1, 1000, summarize=True, arrow=True)
    coordinates = (0, "orderId", "type_mismatch")
    prefix = ((1, *coordinates), (2, *coordinates))
    summary = ((*coordinates, 3),)
    wire = ("data", 4, 3, prefix, 8, (("report", 8),), 1, (), summary)
    expected = [(1, "order_id", "type_mismatch"), (2, "order_id", "type_mismatch")]
    assert findings(report(wire)) == expected
    for row in (False, 0, 4):
        with pytest.raises(lc.AdapterProtocolError):
            report((*wire[:3], (prefix[0], (row, *coordinates)), *wire[4:]))
    for malformed in (None, (), [summary[0]], ((*coordinates, 2),), ((*coordinates, 0), *summary)):
        with pytest.raises(lc.AdapterProtocolError):
            report((*wire[:-1], malformed))
    as_mapping = dict(zip((
        "kind", "rows_examined", "error_count", "errors", "managed_bytes",
        "capacities", "effective_workers", "simd_backends", "failure_summary",
    ), wire))
    assert report(as_mapping) == report(wire)
    assert findings(report(wire)) == expected


def test_prepared_default_pass_binds_settings_and_respects_source_hooks(monkeypatch) -> None:
    schema = Sequenced.compile()
    assert lc.records.read([]).check_support(schema).supported
    reader = lc.records.read([])
    original = reader.settings
    log = []

    @contextmanager
    def opened():
        log.append("enter")
        try:
            yield [{"orderId": 1}]
        finally:
            log.append("exit")

    monkeypatch.setattr(reader, "open_source", opened)
    assert reader.validate(schema).rows_examined == 1
    assert not reader.is_open
    reader.settings = lc.records.Settings(max_rows=0)
    with pytest.raises(lc.ReaderStateError, match="settings changed"):
        reader.validate(schema)
    assert log == ["enter", "exit"]

    # Replacing a factory setting before first use still binds that replacement.
    other = lc.records.read([{"orderId": 1}], max_rows=0)
    other.settings = original
    with other:
        assert other.validate(schema).valid
        assert other.validate(schema).valid
    limited = lc.records.read([{"orderId": 1}], max_rows=0)
    with pytest.raises(lc.LimitExceededError):
        limited.validate(schema)
    limited.settings = original
    with pytest.raises(lc.ReaderStateError, match="settings changed"):
        limited.validate(schema)


def test_prepared_default_pass_preserves_busy_poison_and_exhaustion() -> None:
    schema = Sequenced.compile()
    assert lc.records.read([]).validate(schema).valid

    def rows():
        assert reader.is_open
        with pytest.raises(lc.ReaderStateError, match="overlapping"):
            reader.validate(schema)
        yield {"orderId": 1}
        raise RuntimeError("broken producer")

    reader = lc.records.read(rows())
    with reader:
        with pytest.raises(lc.ProducerError):
            reader.validate(schema)
        with pytest.raises(lc.ReaderStateError, match="session failed"):
            reader.validate(schema)
    assert reader.exhausted and not reader.is_open
    with pytest.raises(lc.ReaderExhaustedError):
        reader.validate(schema)


@pytest.mark.parametrize("adapter", ["records", "json", "arrow"])
def test_capacity_reuse_tracks_reservations_and_keeps_results_independent(adapter, monkeypatch) -> None:
    from licanius_api import _routes

    class Entry(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    if adapter == "arrow":
        pa = pytest.importorskip("pyarrow")
        reader = lc.arrow.read(pa.record_batch([[0, 0]], names=["qty"]))
    elif adapter == "json":
        reader = lc.json.read(b'[{"qty":0},{"qty":0}]')
    else:
        reader = lc.records.read([{"qty": 0}, {"qty": 0}])
    schema = Entry.compile()
    call = _routes._call
    capacities = []

    def capture(execute, source):
        result = call(execute, source)
        capacities.append(result[5])
        return result

    monkeypatch.setattr(_routes, "_call", capture)
    first = reader.validate(schema)
    small = lc.ValidationOptions(max_errors=0)
    estimate = reader.estimate_workspace(schema, options=small)
    exact = dataclasses.replace(small, max_workspace_bytes=estimate.required_bytes)
    limited = reader.validate(schema, options=exact)
    with pytest.raises(lc.MemoryBudgetError):
        reader.validate(schema, options=dataclasses.replace(exact, max_workspace_bytes=estimate.required_bytes - 1))
    again = reader.validate(schema)
    assert first == again and first is not again and first.errors[0] is not again.errors[0]
    assert limited.error_count == first.error_count == 2 and not limited.errors
    assert limited.workspace.managed_bytes == limited.workspace.limit_bytes == estimate.required_bytes
    assert first.workspace.managed_bytes > limited.workspace.managed_bytes
    assert capacities[0] is capacities[2] and capacities[0] != capacities[1]
    for report in (first, limited, again):
        assert sum(size for _, size in report.workspace.categories) == report.workspace.managed_bytes


def test_checked_report_metadata_does_not_mask_inconsistent_restored_state() -> None:
    from licanius_api._reports import _restore_report

    report = lc.records.read([{"orderId": 1}]).validate(Sequenced.compile())
    fields = report._values()
    for index, value in (
        (2, 0), (5, dataclasses.replace(report.execution, effective_workers=2)),
        (6, dataclasses.replace(report.workspace, categories=())),
    ):
        with pytest.raises(lc.AdapterProtocolError):
            _restore_report((*fields[:index], value, *fields[index + 1:]))
    assert pickle.loads(pickle.dumps(report)) == report


def test_prepared_arrow_validation_rechecks_limits_and_stream_on_every_pass() -> None:
    pa = pytest.importorskip("pyarrow")

    class Entry(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    class Source:
        exports = 0

        def __arrow_c_stream__(self):
            self.exports += 1
            return self.batch.__arrow_c_stream__()

        def __arrow_c_array__(self):
            raise AssertionError("the stream has priority")

    schema = Entry.compile()
    producer = Source()
    producer.batch = pa.record_batch([[1] * 4096], names=["qty"])
    assert lc.arrow.read(producer).validate(schema).valid
    assert producer.exports == 1
    estimate = lc.arrow.read(producer, workers=2).estimate_workspace(schema)
    exact = lc.ValidationOptions(max_workspace_bytes=estimate.required_bytes)
    with pytest.raises(lc.MemoryBudgetError):
        lc.arrow.read(producer, workers=2).validate(
            schema, options=dataclasses.replace(exact, max_workspace_bytes=estimate.required_bytes - 1),
        )
    assert producer.exports == 1
    producer.batch = pa.record_batch([[1, 0, None, 1]], names=["qty"]).slice(1, 2)
    result = lc.arrow.read(producer, workers=2).validate(schema, options=exact)
    assert result.execution.requested_workers == 2
    assert findings(result) == [(0, "qty", "lower_bound"), (1, "qty", "null_not_allowed")]
    assert producer.exports == 2
    with pytest.raises(lc.LimitExceededError):
        lc.arrow.read(producer, max_batches=0).validate(schema)
    assert producer.exports == 3
    producer.batch = pa.record_batch([["wrong"]], names=["qty"])
    mismatch = lc.arrow.read(producer).validate(schema)
    assert mismatch.stage == "metadata" and mismatch.execution.requested_workers == 1
    assert producer.exports == 4


@pytest.mark.parametrize("coerce", [False, True])
@pytest.mark.parametrize("names", ["alias", "python"])
def test_whole_list_normalization_detaches_in_model_order_and_charges_actual_values(coerce, names) -> None:
    class Entry(lc.ValidationModel):
        order_id: Annotated[int, lc.Alias("id")]
        label: str

    schema = Entry.compile()
    row = {"id": 3, "label": "héllo"}
    source = [row, {"label": "二", "id": 4}, row]
    before = [item.copy() for item in source]
    key = "id" if names == "alias" else "order_id"
    expected = [{key: item["id"], "label": item["label"]} for item in before]
    # List, slot, dict, two keys, integer and exact UTF-8 text charges.
    exact = 64 + sum(
        8 + 64 + 2 * 48 + len(key) + len("label") + 32 + 64 + len(item["label"].encode())
        for item in before
    )
    reader = lc.records.read(source)
    result, output = reader.normalize(schema, coerce=coerce, names=names, max_output_bytes=exact)
    assert result.valid and result.rows_examined == 3
    assert output == expected and all(list(item) == [key, "label"] for item in output)
    assert output is not source and len({id(item) for item in output}) == len(source)
    assert all(copy is not original for copy, original in zip(output, source))
    output[0][key] = 55
    assert output[-1][key] == 3 and source == before
    with pytest.raises(lc.LimitExceededError):
        reader.normalize(schema, coerce=coerce, names=names, max_output_bytes=exact - 1)
    source.append({"id": False, "label": "bad"})
    invalid, output = reader.normalize(schema, coerce=coerce, names=names, max_output_bytes=exact - 1)
    assert invalid.rows_examined == 4 and output is None
    assert findings(invalid) == [(3, "order_id", "type_mismatch")]


def test_strict_list_normalization_is_recursive_and_iterator_snapshots_are_per_pull() -> None:
    class Entry(lc.ValidationModel):
        ids: list[int]

    repeated = {"ids": [1, 2]}
    source = [repeated, repeated]
    report, output = lc.records.read(source).normalize(Entry)
    assert report.valid and output == source
    output[0]["ids"].append(3)
    assert output[1] == repeated == {"ids": [1, 2]}

    def rows():
        yield repeated
        repeated["ids"].append(4)
        yield repeated

    result, snapshots = lc.records.read(rows()).normalize(Entry)
    assert result.valid and snapshots == [{"ids": [1, 2]}, {"ids": [1, 2, 4]}]
    assert snapshots[1]["ids"] is not repeated["ids"]


@pytest.mark.parametrize("cap", [0, 1, 100])
def test_ordered_prefix_before_conversion_or_late_failure(cap) -> None:
    class Entry(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    schema = Entry.compile()
    first = {"qty": 2}
    source = [first] * 1025 + [{"qty": "3"}, first]
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    reader = lc.records.read(source)
    report, output = reader.normalize(schema, coerce=True, options=options)
    assert report.valid and report.rows_examined == len(source)
    assert output[-2] == {"qty": 3} and source[-2] == {"qty": "3"}
    assert len({id(item) for item in output}) == len(source)
    assert all(a is not b for a, b in zip(source, output))
    source[1024] = {"qty": 0}
    source.append({"qty": 2**80})
    report, output = reader.normalize(schema, coerce=True, options=options)
    assert report.rows_examined == len(source) and report.error_count == 2 and output is None
    assert findings(report) == [(1024, "qty", "lower_bound"), (1027, "qty", "out_of_range")][:cap]
    assert sum(item.count for item in report.failure_summary) == 2


def test_records_reader_honors_explicit_limits_and_exact_option_types() -> None:
    reader = lc.records.read([{"orderId": False}])
    schema = Sequenced.compile()
    limited = reader.validate(schema, options=lc.ValidationOptions(max_errors=0, summarize=True))
    assert limited.error_count == 1 and not limited.errors and limited.failure_summary[0].count == 1
    with pytest.raises(lc.MemoryBudgetError):
        reader.validate(schema, options=lc.ValidationOptions(max_workspace_bytes=0))
    for invalid in ({"max_errors": 100.0}, {"max_workspace_bytes": float(64 * 1024**2)}, {"summarize": 0}):
        with pytest.raises(lc.InvalidOptionError):
            lc.ValidationOptions(**invalid)


@pytest.mark.parametrize("use_native", [False, True])
def test_prepared_report_rejects_loss_of_checked_prefix_and_bad_empty_counts(monkeypatch, use_native) -> None:
    from licanius_api import _execution, _providers

    schema = Sequenced.compile()
    assert lc.records.read([]).validate(schema).valid
    if use_native:
        assert _providers._native_diagnostic("check_validation_wire") is not None
    else:
        monkeypatch.setattr(_providers, "_native_diagnostic", lambda name: None)
    translate = _execution.Translator(schema._binding, "direct")
    publish = _execution.prepare_validation_report(translate, 1, 1, 1000)
    empty = ("data", 0, 0, (), 8, (("report", 8),), 0, (), None)
    assert publish(empty).valid
    for rows, count in ((True, 0), (0, False), (2**64, 0), (0, -1), (1, 1)):
        with pytest.raises(lc.AdapterProtocolError):
            publish(("data", rows, count, *empty[3:]))
    failure = ("data", 1, 1, ((0, 0, "orderId", "type_mismatch"),), 8, (("report", 8),), 1, (), None)
    assert findings(publish(failure)) == [(0, "order_id", "type_mismatch")]
    monkeypatch.setattr(_execution.Translator, "issues", lambda self, items: [])
    with pytest.raises(lc.AdapterProtocolError, match="prefix"):
        publish(failure)


@pytest.mark.parametrize("changes", [(0,), (0, 7, 1024, 2050), (1, 2, 6), (73, 2047)])
def test_normalization_keeps_valid_runs_between_converted_rows(changes) -> None:
    class Line(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    schema = Line.compile()
    repeated = {"qty": 5}
    source = [repeated] * 2051
    for index in changes:
        source[index] = {"qty": str(index + 1)}  # type: ignore[dict-item]
    original = [row.copy() for row in source]
    expected = [{"qty": int(row["qty"])} for row in source]
    reader = lc.records.read(source, max_rows=len(source))
    report, rows = reader.normalize(schema, coerce=True)
    assert report.valid and report.rows_examined == len(source)
    assert rows == expected and all(type(row["qty"]) is int for row in rows)
    assert len({id(row) for row in rows}) == len(rows)
    assert all(a is not b for a, b in zip(rows, source))
    rows[3]["qty"] = -1
    assert rows[4] == expected[4] and source == original
    strict, output = reader.normalize(schema)
    assert output is None and strict.error_count == len(changes)
    assert findings(strict) == [(row, "qty", "type_mismatch") for row in changes]
    with pytest.raises(lc.LimitExceededError):
        lc.records.read(source, max_rows=len(source) - 1).normalize(schema, coerce=True)


@pytest.mark.parametrize("cap", [0, 1, 4, 100])
def test_repeated_values_are_checked_again_on_key_rule_or_pass_changes(cap: int) -> None:
    class Line(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    class Higher(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(8)]

    schema = Line.compile()
    source = [{"qty": 7} for _ in range(2053)]
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    reader = lc.records.read(source)
    report = reader.validate(schema, options=options)
    assert report.valid and report.rows_examined == len(source)
    assert reader.validate(Higher, options=options).error_count == len(source)
    source[1023] = {"other": 7}
    source[1025] = {"qty": 0}
    source[2048] = {"qty": True}
    source[2051] = {"qty": 2**100}
    source[2052] = {"qty": 0}
    # An iterator cannot take the exact-list path.
    standard = lc.records.read(iter(source)).validate(schema, options=options)
    strict = reader.validate(schema, options=options)
    assert strict == standard and strict.rows_examined == len(source)
    assert strict.error_count == 6 and len(strict.errors) == min(6, cap)
    assert sum(item.count for item in strict.failure_summary) == 6
    invalid, output = reader.normalize(schema, options=options)
    assert not invalid.valid and output is None and findings(invalid) == findings(standard)


def test_ordered_runs_keep_field_positions_after_reorder_and_late_error() -> None:
    class Pair(lc.ValidationModel):
        low: Annotated[lc.Int64, lc.Le(5)]
        high: Annotated[lc.Int64, lc.Ge(5)]

    schema = Pair.compile()
    source = [{"low": 1, "high": 7} for _ in range(1026)]
    source[0] = {"high": 7, "low": 1}
    source[513] = {"low": "2", "high": 6}  # type: ignore[dict-item]
    report, output = lc.records.read(source).normalize(schema, coerce=True)
    assert report.valid and report.rows_examined == len(source)
    assert all(list(row) == ["low", "high"] for row in output)
    assert output[513] == {"low": 2, "high": 6}
    assert output[512] == output[514] == output[-1] == {"low": 1, "high": 7}
    source[-1] = {"low": 7, "high": 1}
    invalid, output = lc.records.read(source).normalize(schema, coerce=True)
    assert output is None and invalid.error_count == 2
    assert findings(invalid) == [(1025, "low", "upper_bound"), (1025, "high", "lower_bound")]


def test_strict_fixed_width_output_is_owned_and_honors_the_exact_charge() -> None:
    class Line(lc.ValidationModel):
        qty: lc.Int64 | None

    row = {"qty": 3}
    source = [row, row, {"qty": None}, row]
    reader = lc.records.read(source)
    cost = 64 + len(source) * (8 + 64 + 48 + 3 + 32)
    for budget in (cost, 2**32):
        report, output = reader.normalize(Line, max_output_bytes=budget)
        assert report.valid and output == source
        assert output is not source and len({id(d) for d in output}) == len(source)
        output[0]["qty"] = 8
        assert output[1]["qty"] == row["qty"] == 3
    with pytest.raises(lc.LimitExceededError):
        reader.normalize(Line, max_output_bytes=cost - 1)


def test_flat_json_signed_integer_tokens_preserve_rules_and_conversion_policy() -> None:
    class Numbers(lc.ValidationModel):
        a: Annotated[lc.Int8, lc.Ge(-5)]
        b: lc.Int16
        c: lc.Int32
        d: Annotated[lc.Int64, lc.Le(7)]

    schema = Numbers.compile()
    data = b'[{"a":-5, "b":-0\t,"c":9\n,"d":7 },{"d":-7,"c":-8,"b":910,"a":-128}]'
    report, output = lc.json.read(data).normalize(schema)
    assert report.valid is False and output is None
    assert findings(report) == [(1, "a", "lower_bound")]
    report, output = lc.json.read(data.replace(b"-128", b"-1")).normalize(schema)
    assert report.valid and output == [
        {"a": -5, "b": 0, "c": 9, "d": 7},
        {"a": -1, "b": 910, "c": -8, "d": -7},
    ]
    assert all(type(number) is int for row in output for number in row.values())
    reader = lc.json.read(b'[{"a":-2,"b":1e2,"c":-2.0,"d":-9223372036854775808}]')
    assert findings(reader.validate(schema)) == [(0, "b", "type_mismatch"), (0, "c", "type_mismatch")]
    report, output = reader.normalize(schema, coerce=True)
    assert report.valid and output == [{"a": -2, "b": 100, "c": -2, "d": -(2**63)}]
    invalid = lc.json.read(b'[{"a":-9,"b":32768,"c":0,"d":9}]')
    report = invalid.validate(schema, options=lc.ValidationOptions(max_errors=2))
    assert report.error_count == 3 and report.truncated
    assert findings(report) == [(0, "a", "lower_bound"), (0, "b", "out_of_range")]


@pytest.mark.parametrize("token", [b"01", b"-00", b"-", b"4x", b"3.", b"1e+", b"1]", b"0 1"])
def test_flat_json_signed_integer_rejects_bad_boundaries_after_cap(token: bytes) -> None:
    class Quantity(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    data = b'[{"qty":0},{"qty":' + token + b'}]'
    reader = lc.json.read(data)
    options = lc.ValidationOptions(max_errors=0)
    with pytest.raises(lc.JsonDocumentError):
        reader.validate(Quantity, options=options)
    with pytest.raises(lc.JsonDocumentError):
        reader.normalize(Quantity, coerce=True, options=options)


@pytest.mark.parametrize("coerce", [False, True])
@pytest.mark.parametrize("size,change", [
    (1023, None), (1024, None), (8191, 32), (8192, 31), (8193, 32), (8193, 33),
    (8193, 8192), (8193, None), (12289, None), (65536, None), (65536, 65535), (98305, None),
    (4095, None), (4096, None), (16383, None), (16384, None),
])
def test_large_single_field_output_has_independent_rows_and_preserves_values(
    size: int, change: int | None, coerce: bool,
) -> None:
    class Measurement(lc.ValidationModel):
        qty: float | None

    # Equal floats can have different signs. A key-sharing copy must
    # stop at the first different value object, even if it compares equal.

    shared = {"qty": 0.0}
    source = [shared] * size
    if change is not None:
        source[change] = {"qty": -0.0}
        if change + 1 < size:
            source[change + 1] = {"qty": None}
    reader = lc.records.read(source)
    report, rows = reader.normalize(Measurement, coerce=coerce)
    assert report.valid and report.rows_examined == size
    assert type(rows) is list and rows == source and rows is not source
    assert all(type(row) is dict for row in rows)
    assert len({id(row) for row in rows}) == size
    assert set(map(id, rows)).isdisjoint(map(id, source))
    if change is not None:
        assert math.copysign(1.0, rows[change]["qty"]) == -1.0
    for index in (0, 31, 32, size - 1):
        rows[index].clear()
        rows[index]["other"] = index
    assert shared == {"qty": 0.0} and rows[1] == rows[35] == shared
    _, again = reader.normalize(Measurement, coerce=coerce)
    assert again == source and set(map(id, rows)).isdisjoint(map(id, again))


@pytest.mark.parametrize("coerce", [False, True])
def test_large_unchanged_records_obey_budgets_and_late_failures(coerce: bool) -> None:
    class Line(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    schema = Line.compile()
    rows = [{"qty": 1 + i % 2} for i in range(8200)]
    reader = lc.records.read(rows)
    exact = 64 + len(rows) * (8 + 64 + 48 + 3 + 32)
    required = reader.estimate_workspace(schema, operation="normalize", coerce=coerce).required_bytes
    assert required is not None
    opts = lc.ValidationOptions(max_workspace_bytes=required)
    for limit in (exact, 2**32):
        report, output = reader.normalize(schema, coerce=coerce, options=opts, max_output_bytes=limit)
        assert report.valid and output == rows and all(a is not b for a, b in zip(output, rows))
    with pytest.raises(lc.LimitExceededError):
        reader.normalize(schema, coerce=coerce, options=opts, max_output_bytes=exact - 1)
    with pytest.raises(lc.MemoryBudgetError):
        reader.normalize(schema, coerce=coerce, options=dataclasses.replace(opts, max_workspace_bytes=required - 1))
    rows[8191] = {"qty": -1}
    rows[8192] = {"other": 2}
    rows[-1] = {"qty": 2**100}
    report, output = reader.normalize(schema, coerce=coerce, options=opts)
    assert output is None and report.rows_examined == len(rows)
    assert findings(report) == [
        (8191, "qty", "lower_bound"), (8192, "qty", "missing_field"),
        (8192, None, "extra_field"), (8199, "qty", "out_of_range"),
    ]


@pytest.mark.parametrize("coerce", [False, True])
def test_repeated_flat_normalization_materializes_only_after_exact_budget(monkeypatch, coerce: bool) -> None:
    from licanius_api import _output

    class Line(lc.ValidationModel):
        quantity: Annotated[lc.Int64, lc.Alias("qty"), lc.Ge(1)]

    schema = Line.compile()
    row = {"qty": 3}
    source = [row] * 4096
    reader = lc.records.read(source)
    exact = 64 + len(source) * (8 + 64 + 48 + 3 + 32)
    with monkeypatch.context() as scope:
        def other_builder(*_args, **_kwargs):
            pytest.fail("the provider already materialized the output")

        scope.setattr(_output.Builder, "records", other_builder)
        report, output = reader.normalize(schema, names="alias", coerce=coerce, max_output_bytes=exact)
    assert report.valid and report.rows_examined == len(source)
    assert report.operation is lc.ValidationOperation.NORMALIZE
    assert output == source and len(set(map(id, output))) == len(source)
    output[0]["qty"] = 5
    assert output[1]["qty"] == row["qty"] == 3
    with pytest.raises(lc.LimitExceededError):
        reader.normalize(schema, names="alias", coerce=coerce, max_output_bytes=exact - 1)
    report, renamed = reader.normalize(schema, names="python", coerce=coerce)
    assert report.valid and renamed == [{"quantity": 3}] * len(source)
    source[-1] = {"qty": "0"}
    report, output = reader.normalize(schema, names="alias", coerce=coerce, max_output_bytes=exact - 1)
    code = "lower_bound" if coerce else "type_mismatch"
    assert output is None and findings(report) == [(4095, "quantity", code)]


def test_exact_list_run_preserves_first_miss_and_tail_rows() -> None:
    class Line(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    rows = [{"qty": 3} for _ in range(1024)]
    rows.extend(({"qty": "4"}, {"qty": 0}, {"qty": 1, "extra": 2}, {"qty": 2}))
    for source in (rows, iter(rows)):
        report, output = lc.records.read(source).normalize(Line, coerce=True)
        assert output is None and report.error_count == 2
        assert report.rows_examined == len(rows)
        assert findings(report) == [(1025, "qty", "lower_bound"), (1026, None, "extra_field")]


@pytest.mark.parametrize("coerce", [False, True])
@pytest.mark.parametrize("count", [16_384, 65_536, 65_537])
def test_large_uniform_normalization_keeps_live_results_disjoint(coerce: bool, count: int) -> None:
    class Line(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    schema = Line.compile()
    source = [{"qty": 3} for _ in range(count)]
    reader = lc.records.read(source)
    required = reader.estimate_workspace(schema, operation="normalize", coerce=coerce).required_bytes
    assert required is not None
    opts = lc.ValidationOptions(max_workspace_bytes=required)
    limit = 64 + len(source) * (8 + 64 + 48 + 3 + 32)

    def normalize():
        report, result = reader.normalize(schema, coerce=coerce, options=opts, max_output_bytes=limit)
        assert report.valid and report.rows_examined == len(source)
        assert report.workspace.managed_bytes == required
        assert type(result) is list and result == source
        assert all(type(row) is dict for row in result)
        return result

    first = normalize()
    second = normalize()
    assert len({id(row) for group in (source, first, second) for row in group}) == 3 * len(source)
    # Compare with this interpreter's one-field layout, without assuming
    # a byte size, allocator, or that the interpreter shares keys at all.
    class Empty:
        pass

    examples = [vars(Empty()) for _ in range(64)]
    examples[-1]["qty"] = 3
    compact = sys.getsizeof(examples[-1].copy())
    ordinary = sys.getsizeof(source[-1].copy())
    if sys.platform == "linux" and sys.version_info[:2] == (3, 13) and count <= 65_536:
        # The Milan layout uses ordinary dictionaries throughout this range.
        assert sys.getsizeof(first[-1]) in {compact, ordinary}
    else:
        assert sys.getsizeof(first[-1]) <= compact
    assert sys.getsizeof(second[-1]) == sys.getsizeof(first[-1])
    for index, row in enumerate(first):
        row["qty"] = index
    for index in (0, 31, 32, 1023, 1024, count // 2, count - 1):
        second[index]["extra"] = index
        assert second[index] == {"qty": 3, "extra": index}
        second[index].clear()
    assert all(row == {"qty": i} for i, row in enumerate(first))
    assert source == [{"qty": 3}] * len(source)
    source[-1]["qty"] = 0
    report, output = reader.normalize(schema, coerce=coerce, options=opts, max_output_bytes=limit)
    assert output is None and findings(report) == [(count - 1, "qty", "lower_bound")]
    assert first[-1] == {"qty": count - 1} and second[-1] == {}


@pytest.mark.parametrize("index", [1, 4, 5, 8, 9, 1023, 1024, 65528, 65532, 65533, 65535])
def test_uniform_record_scan_checks_every_dictionary_and_tail(index: int) -> None:
    class Line(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    source = [{"qty": 3} for _ in range(65536)]
    reader = lc.records.read(source)
    schema = Line.compile()
    source[index] = {"qty": "4"}
    strict, output = reader.normalize(schema)
    assert output is None and findings(strict) == [(index, "qty", "type_mismatch")]
    converted, output = reader.normalize(schema, coerce=True)
    assert converted.valid and output[index] == {"qty": 4}
    assert output[index - 1] == {"qty": 3} and source[index] == {"qty": "4"}
    assert len({id(row) for row in output}) == len(source)
    source[index] = {"other": 3}
    expected = [(index, "qty", "missing_field"), (index, None, "extra_field")]
    assert findings(reader.validate(schema)) == expected
    report, output = reader.normalize(schema, coerce=True)
    assert output is None and findings(report) == expected


@pytest.mark.parametrize("coerce", [False, True])
def test_interrupted_uniform_run_discards_private_copies_and_resumes_at_miss(coerce: bool) -> None:
    class Line(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    qty = int("1125899906842641")
    original = {"qty": qty}
    rows = [original] * 65_537
    reader = lc.records.read(rows)
    schema = Line.compile()
    exact = 64 + len(rows) * (8 + 64 + 48 + 3 + 32)
    # A middle change must roll back even when both ends look uniform.
    rows[64000] = {"qty": 0}
    rows[64001] = {"qty": qty, "extra": 2}
    before = sys.getrefcount(qty)
    for budget in (exact, exact - 1):
        report, result = reader.normalize(schema, coerce=coerce, max_output_bytes=budget)
        assert result is None and report.rows_examined == len(rows)
        assert findings(report) == [(64000, "qty", "lower_bound"), (64001, None, "extra_field")]
        assert sys.getrefcount(qty) == before
    rows[64000] = {"qty": 4}
    rows[64001] = original
    report, result = reader.normalize(schema, coerce=coerce, max_output_bytes=exact)
    assert report.valid and result == rows
    assert len(set(map(id, result))) == len(rows)
    result[-1].clear()
    assert result[-2] == original == {"qty": qty}
    assert result[64000] == rows[64000] == {"qty": 4}


def test_uniform_prefix_keeps_request_limits_and_checks_the_last_row() -> None:
    class Line(lc.ValidationModel):
        quantity: Annotated[lc.Int64, lc.Alias("qty"), lc.Ge(1)]

    schema = Line.compile()
    source = [{"qty": 3} for _ in range(65536)]
    reader = lc.records.read(source)
    exact = 64 + len(source) * (8 + 64 + 48 + 3 + 32)
    report, rows = reader.normalize(schema, names="alias", coerce=True, max_output_bytes=exact)
    assert report.valid and rows == source
    assert len(set(map(id, rows))) == len(rows)
    rows[-1].clear()
    assert rows[0] == source[-1] == {"qty": 3}
    with pytest.raises(lc.LimitExceededError):
        reader.normalize(schema, names="alias", coerce=True, max_output_bytes=exact - 1)
    with pytest.raises(lc.LimitExceededError):
        reader.normalize(schema, names="python", coerce=True, max_output_bytes=exact)
    source[-1] = {"qty": "4"}
    strict, output = reader.normalize(schema, names="alias", max_output_bytes=exact)
    assert output is None and findings(strict) == [(65535, "quantity", "type_mismatch")]
    converted, output = reader.normalize(schema, names="alias", coerce=True, max_output_bytes=exact)
    assert converted.valid and output[-1] == {"qty": 4} and source[-1] == {"qty": "4"}


@pytest.mark.parametrize("kind", [lc.Int8, lc.Int16, lc.Int32, lc.Int64])
@pytest.mark.parametrize("coerce", [False, True])
def test_distinct_signed_records_preserve_bounds_and_diagnostics(kind, coerce: bool) -> None:
    model = type("Quantities", (lc.ValidationModel,), {
        "__annotations__": {"qty": Annotated[kind, lc.Ge(-5), lc.Le(99)]},
    })
    schema = model.compile()
    options = lc.ValidationOptions(max_errors=2, summarize=True)
    # After two distinct accepted values, the next exact int needs a new
    # range check. Include both endpoints and the valid value -1.
    rows = [{"qty": n} for n in (1, 2, -5, -1, 99, 0, 3)]
    report, output = lc.records.read(rows).normalize(schema, coerce=coerce, options=options)
    assert report.valid and output == rows
    assert all(a is not b for a, b in zip(output, rows))
    for value in (-6, 100, 128, -(2**100), 2**100, True, "7"):
        source = [*rows, {"qty": value}, {"qty": 8}, {"qty": 9}, {"qty": 10}]
        direct, output = lc.records.read(source).normalize(schema, coerce=coerce, options=options)
        reference, expected = lc.records.read(iter(source)).normalize(schema, coerce=coerce, options=options)
        assert direct == reference and output == expected
        if coerce and value == "7":
            assert direct.valid and output[len(rows)] == {"qty": 7}
        else:
            assert output is None and direct.error_count == 1
            assert direct.errors[0].row == len(rows)
        assert source[len(rows)]["qty"] is value


def test_strict_normalization_without_provider_materialization(monkeypatch) -> None:
    from licanius_records import _provider

    class Line(lc.ValidationModel):
        qty: int

    monkeypatch.setattr(_provider, "supports_strict_output", False)
    source = [{"qty": 3}] * 1024
    reader = lc.records.read(source)
    report, output = reader.normalize(Line)
    assert report.valid and output == source and len(set(map(id, output))) == len(source)
    source[-1] = {"qty": "3"}
    report, output = reader.normalize(Line)
    assert output is None and findings(report) == [(1023, "qty", "type_mismatch")]


def test_scalar_run_cannot_reuse_a_check_for_an_equal_noncanonical_value() -> None:
    class Line(lc.ValidationModel):
        qty: int

    rows = [{"qty": i % 2} for i in range(4096)]
    rows[1023] = {"qty": True}
    rows[2048] = {"qty": 0.0}
    rows[3072] = {"qty": 2**100}
    for coerce in (False, True):
        options = lc.ValidationOptions(max_errors=2, summarize=True)
        direct = lc.records.read(rows).validate(Line, coerce=coerce, options=options)
        reference = lc.records.read(iter(rows)).validate(Line, coerce=coerce, options=options)
        assert direct == reference and not direct.valid
    report, output = lc.records.read(rows).normalize(Line)
    assert output is None and report.error_count == 3


def test_flat_json_scalar_parsing_keeps_document_and_output_checks() -> None:
    class Line(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    payload = b'[' + b','.join([b'{"qty":3}', b'{"qty":"4"}'] * 2048) + b']'
    reader = lc.json.read(payload)
    strict = reader.validate(Line, options=lc.ValidationOptions(max_errors=2))
    assert strict.error_count == 2048 and findings(strict) == [
        (1, "qty", "type_mismatch"), (3, "qty", "type_mismatch"),
    ]
    report, rows = reader.normalize(Line, coerce=True)
    assert report.valid and rows == [{"qty": 3}, {"qty": 4}] * 2048
    with pytest.raises(lc.JsonDocumentError):
        lc.json.read(payload[:-1] + b',{"qty":1e}]').validate(Line, options=lc.ValidationOptions(max_errors=0))


def test_reversed_nested_record_maps_values_by_name_before_emitting_findings() -> None:
    class Pair(lc.ValidationModel):
        low: Annotated[int, lc.Ge(10)]
        high: Annotated[int, lc.Le(2)]

    class Row(lc.ValidationModel):
        pair: Pair

    source = [
        {"pair": {"high": 1, "low": 11}},
        {"pair": {"high": 7, "low": 3}},
        {"pair": {"other": 1, "low": 11}},
    ]
    reader = lc.records.read(source)
    options = lc.ValidationOptions(max_errors=3, summarize=True)
    required = reader.estimate_workspace(Row, options=options).required_bytes
    assert required is not None
    report = reader.validate(Row, options=dataclasses.replace(options, max_workspace_bytes=required))
    assert report.error_count == 4 and report.rows_examined == 3
    assert [(issue.row, issue.code, issue.path) for issue in report.errors] == [
        (1, "lower_bound", ("pair", "low")),
        (1, "upper_bound", ("pair", "high")),
        (2, "missing_field", ("pair", "high")),
    ]
    assert tuple(source[0]["pair"]) == ("high", "low")
    with pytest.raises(lc.MemoryBudgetError):
        reader.validate(Row, options=dataclasses.replace(options, max_workspace_bytes=required - 1))
