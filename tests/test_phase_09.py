"""Phase 0.9 public conformance on the installed wheel."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from typing import Annotated
import gc
import json
import os
import random
import sys
import subprocess

import licanius as lc
import licanius.arrow as lca
import pytest


class Entry(lca.Model):
    posted: Annotated[datetime, lc.Timestamp("ns", timezone="UTC"), lc.Ge(lc.Ticks(0))]
    amount: Annotated[Decimal, lca.Decimal256(76, 2), lc.MultipleOf(lc.Coefficient(5))]
    day: date


class Ledger(lca.Model):
    entries: list[Entry] | None


def codes(report):
    return [e.code for e in report.errors]


def json_bytes(rows):
    return json.dumps(rows, ensure_ascii=True).encode()


def entry(**changes):
    return dict(posted="1970-01-01T01:00:00.000001000+01:00",
                amount="-0.0500", day="2000-02-29") | changes


def test_host_nested_parity_and_atomicity():
    schema = Ledger.compile()
    source = [{"entries": [entry(), entry(posted="1970-01-01T00:00:00.000000001Z", amount="0.03")]},
              {"entries": None}]
    for reader in (lc.records.read(source), lc.json.read(json_bytes(source))):
        report = reader.validate(schema, coerce=True, options=lc.ValidationOptions(max_errors=1))
        assert report.error_count == 2 and report.truncated
        assert report.errors[0].path == ("entries", 1, "posted")
        assert codes(report) == ["precision_loss"]
        report, rows = reader.normalize(schema, coerce=True)
        assert rows is None
        assert codes(report) == ["precision_loss", "not_multiple_of"]
    source[0]["entries"][1] = entry()
    with localcontext() as context:
        context.prec = 1
        report, rows = lc.records.read(source).normalize(schema, coerce=True)
        assert report.valid
        assert rows == lc.json.read(json_bytes(source)).normalize(schema, coerce=True)[1]
    # 0.13 normalization always returns fresh containers.
    assert rows[1] == source[1] and rows[1] is not source[1] and rows[0] is not source[0]
    assert rows[0]["entries"][0]["posted"] == datetime(1970, 1, 1, microsecond=1, tzinfo=timezone.utc)
    assert rows[0]["entries"][0]["posted"].tzinfo is timezone.utc
    assert rows[0]["entries"][0]["amount"].as_tuple() == Decimal("-0.05").as_tuple()
    assert rows[0]["entries"][0]["day"] == date(2000, 2, 29)
    assert lc.records.read(rows).validate(schema).valid
    assert lc.json.read(b'[]').validate(schema).valid
    with pytest.raises(lc.JsonDocumentError):
        lc.json.read(json_bytes([{"entries": [entry(day="bad")]}]) + b"x").normalize(
            schema, coerce=True, options=lc.ValidationOptions(max_errors=0)
        )


@pytest.mark.parametrize(("value", "code"), [
    ("0" * 127 + "1", None), ("0" * 128 + "1", "invalid_token"),
    ("0.991", "out_of_range"), ("0.989", "precision_loss"), ("99x", "invalid_token"),
    ("1e0", "invalid_token"), ("\ud800", "invalid_token"), ("０", "invalid_token"),
    ("+000.99", None), ("-0.000", None),
])
def test_host_decimal_boundaries(value, code):
    class Model(lca.Model):
        v: Annotated[Decimal, lca.Decimal32(2, 2)]

    # Exactly 128 decoded characters on a valid, precision-compatible token.
    if len(value) >= 128:
        value = value[:-1] + "0"
    schema = Model.compile()
    data = [{"v": value}]
    escaped = ('[{"v":"' + "".join(r"\u%04x" % ord(c) for c in value) + '"}]').encode()
    assert codes(lc.records.read(data).validate(schema, coerce=True)) == ([] if code is None else [code])
    assert codes(lc.json.read(escaped).validate(schema, coerce=True)) == ([] if code is None else [code])
    report, rows = lc.json.read(escaped).normalize(schema, coerce=True)
    if code is None:
        assert report.valid and rows[0]["v"].as_tuple().exponent == -2
        if value == "-0.000":
            assert rows[0]["v"].as_tuple().sign == 0
    else:
        assert codes(report) == [code] and rows is None


class Boolean(lca.Model):
    v: lc.Bool | None


def test_output_budget_bitmap_and_estimate():
    pa = pytest.importorskip("pyarrow")
    schema = Boolean.compile()
    mapping = {"v": lc.Utf8}
    batch = pa.record_batch([pa.array(["true", None, "0"] * 3)], names=["v"])
    for sizes, charge in [([9], 4), ([1, 8], 3), ([1, 7, 1], 4)]:
        # Table, UTF-8 field name, then one batch and array per chunk.
        charge += 64 + 1 + len(sizes) * (64 + 64)
        start = 0
        batches = []
        for size in sizes:
            batches.append(batch.slice(start, size))
            start += size
        def reader():
            return pa.RecordBatchReader.from_batches(batch.schema, batches)

        plan = lc.arrow.read(None, text_sources=mapping).estimate_workspace(
            schema, operation="normalize", coerce=True
        )
        report, typed = lc.arrow.read(reader(), text_sources=mapping, max_batches=len(sizes)).normalize(
            schema,
            coerce=True,
            max_output_bytes=charge,
            options=lc.ValidationOptions(max_workspace_bytes=plan.required_bytes),
        )
        assert report.workspace.managed_bytes == plan.required_bytes
        assert typed.column(0).to_pylist() == [True, None, False] * 3
        assert [len(chunk) for chunk in typed.column(0).chunks] == sizes
        with pytest.raises(lc.LimitExceededError) as exc:
            lc.arrow.read(reader(), text_sources=mapping, max_batches=len(sizes)).normalize(
                schema, coerce=True, max_output_bytes=charge - 1
            )
        assert (exc.value.limit_name, exc.value.limit) == ("max_output_bytes", charge - 1)

    class Untouched:
        def __arrow_c_stream__(self):
            pytest.fail("exported before preflight")
    with pytest.raises(lc.MemoryBudgetError):
        lc.arrow.read(Untouched(), text_sources=mapping, max_batches=1).normalize(
            schema, coerce=True, options=lc.ValidationOptions(max_workspace_bytes=plan.required_bytes - 1)
        )
    with pytest.raises(lc.InvalidOptionError):
        lc.arrow.read(Untouched(), text_sources={'v': lc.UInt8}).validate(schema, coerce=True)


def test_arrow_rich_ledger_exact_and_host_range():
    pa = pytest.importorskip("pyarrow")
    schema = Entry.compile()
    mapping = {"posted": lc.Utf8, "amount": lca.LargeUtf8, "day": lc.Utf8}

    def arrow(rows):
        return pa.record_batch([pa.array([row[key] for row in rows],
                              type=pa.large_string() if key == "amount" else pa.string())
                                for key in mapping], names=list(mapping))
    source = [entry(), entry(posted="1970-01-01T00:00:00.000000001Z")]
    report, typed = lc.arrow.read(arrow(source), text_sources=mapping, max_batches=1).normalize(schema, coerce=True)
    assert report.valid and lc.arrow.read(typed).validate(schema).valid
    assert typed.column(0).cast(pa.int64()).to_pylist() == [1000, 1]
    assert typed.column(1).to_pylist() == [Decimal("-0.05")] * 2
    assert codes(lc.json.read(json_bytes(source)).validate(schema, coerce=True)) == ["precision_loss"]
    source[1]["amount"] = "0.03"
    assert codes(lc.arrow.read(arrow(source), text_sources=mapping).validate(schema, coerce=True)) == ["not_multiple_of"]
    source[1]["posted"] = "1969-12-31T23:59:59.999999999Z"
    report, typed = lc.arrow.read(arrow(source), text_sources=mapping, max_batches=1).normalize(schema, coerce=True)
    assert codes(report) == ["lower_bound", "not_multiple_of"] and typed is None


def test_releases_and_extra_probe():
    pa = pytest.importorskip("pyarrow")
    from test_phase_04_ffi import TrackedArray, TrackedStream

    class Model(lca.Model):
        v: lc.UInt64
        source: lc.Bool

    schema = Model.compile()
    mapping = {"v": lc.Utf8}
    batch = pa.record_batch([pa.array(["9007199254740993"]), pa.array([True])], names=["v", "source"])
    for producer in [TrackedArray(batch), TrackedStream([batch])]:
        report, table = lc.arrow.read(producer, text_sources=mapping, max_batches=1).normalize(schema, coerce=True)
        assert report.valid and producer.released["batch"] == 0
        converted = table.column(0).chunk(0)
        shared = table.to_batches()[0].column(1)
        assert shared.buffers()[1].address == batch.column(1).buffers()[1].address
        del table
        assert shared[0].as_py() is True and producer.released["batch"] == 0
        del shared
        gc.collect()
        assert producer.released["batch"] == 1 and converted[0].as_py() == 9007199254740993

    tracked = TrackedStream([batch, batch.slice(0, 0)])
    with pytest.raises(lc.LimitExceededError) as exc:
        lc.arrow.read(tracked, text_sources=mapping, max_batches=1).validate(schema, coerce=True)
    assert exc.value.limit_name == "max_batches"
    assert (tracked.pulls, tracked.released["batch"], tracked.released["stream"]) == (2, 2, 1)


def test_missing_pyarrow_is_checked_before_export():
    script = """
import sys
sys.modules["pyarrow"] = None
import licanius as lc
import licanius.arrow as lca
class Model(lca.Model):
    v: lc.Bool
class Source:
    def __arrow_c_stream__(self):
        raise AssertionError("Arrow producer accessed")
try:
    lc.arrow.read(Source(), text_sources={"v": lc.Utf8}, max_batches=0).normalize(
        Model, coerce=True, max_output_bytes=0)
except ImportError:
    pass
else:
    raise AssertionError("missing pyarrow must raise")
"""
    subprocess.run([sys.executable, "-c", script], env=os.environ.copy(), check=True)


@pytest.mark.parametrize(("kind", "pa_type", "tokens", "expected", "failure"), [
    (lc.UInt8, "uint8", ["255", "256"], 255, "out_of_range"),
    (lc.UInt16, "uint16", ["65535", "65536"], 65535, "out_of_range"),
    (lc.UInt32, "uint32", ["4294967295", "4294967296"], 4294967295, "out_of_range"),
    (lc.UInt64, "uint64", ["18446744073709551615", "18446744073709551616"], 2**64 - 1, "out_of_range"),
    (lc.Int8, "int8", ["-128", "-129"], -128, "out_of_range"),
    (lc.Int16, "int16", ["-32768", "-32769"], -32768, "out_of_range"),
    (lc.Int32, "int32", ["-2147483648", "-2147483649"], -2**31, "out_of_range"),
    (lc.Int64, "int64", ["-9223372036854775808", "-9223372036854775809"], -2**63, "out_of_range"),
    (lc.Float32, "float32", ["-0.0", "0.1"], -0.0, "precision_loss"),
    (lc.Float64, "float64", ["-0.0", "1e400"], -0.0, "non_finite"),
    (lc.Bool, "bool_", [" TrUe ", "+1"], True, "invalid_token"),
])
@pytest.mark.parametrize("layout", [lc.Utf8, lca.LargeUtf8, lca.Utf8View])
def test_numeric_output_and_late_findings(kind, pa_type, tokens, expected, failure, layout):
    import math

    pa = pytest.importorskip("pyarrow")
    cls = type("Scalar", (lca.Model,), {"__annotations__": {"v": kind}})
    schema = cls.compile()
    text_type = {lc.Utf8: pa.string, lca.LargeUtf8: pa.large_string, lca.Utf8View: pa.string_view}[layout]()
    sources = {"v": layout}
    values = pa.array(["prefix", *tokens], type=text_type)
    batch = pa.record_batch([values], names=["v"]).slice(1)
    assert codes(lc.arrow.read(batch, text_sources=sources).validate(schema, coerce=True)) == [failure]
    report, table = lc.arrow.read(batch, text_sources=sources, max_batches=1).normalize(schema, coerce=True)
    assert codes(report) == [failure] and table is None
    report, table = lc.arrow.read(batch.slice(0, 1), text_sources=sources, max_batches=1).normalize(schema, coerce=True)
    assert report.valid and table.schema.types == [getattr(pa, pa_type)()]
    out = table.column(0)[0].as_py()
    assert out == expected
    if isinstance(out, float):
        assert math.copysign(1, out) == -1


def test_mapped_utf8_structure_has_precedence_over_output_limit():
    import ctypes as c

    pa = pytest.importorskip("pyarrow")
    from test_phase_04_ffi import TrackedStream, child, replace

    def bad_utf8(root):
        string = child(root, 0)
        pointers = (c.c_void_p * string.n_buffers).from_address(string.buffers)
        copied = (c.c_void_p * string.n_buffers)(*pointers)
        invalid = c.create_string_buffer(b"\xff")
        copied[2] = c.addressof(invalid)
        return replace(string, "buffers", c.addressof(copied), (copied, invalid))

    schema = Boolean.compile()
    sources = {"v": lc.Utf8}
    batch = pa.record_batch([pa.array(["1"])], names=["v"])
    tracked = TrackedStream([batch, batch], patch_batch=bad_utf8, bad_batch=2)
    with pytest.raises(lc.UnsupportedInputError):
        lc.arrow.read(tracked, text_sources=sources, max_batches=2).normalize(
            schema, coerce=True, max_output_bytes=64 + 1 + 128 + 2, options=lc.ValidationOptions(max_errors=0)
        )
    assert tracked.pulls == 2 and tracked.released["batch"] == 2


def test_worker_prefix_matches_independent_row_order():
    pa = pytest.importorskip("pyarrow")
    rows = 900_000
    values = ["bad" if i % 101 == 100 else "0" for i in range(rows)]
    expected = list(range(100, rows, 101))
    array = pa.array(values)
    chunked = pa.chunked_array([array.slice(0, 713_333), array.slice(713_333)])
    table = pa.table({"v": chunked})
    schema = Boolean.compile()
    sources = {"v": lc.Utf8}
    for cap in [0, 1, 100, 2048, len(expected), len(expected) + 1]:
        report = lc.arrow.read(table, text_sources=sources, workers=4).validate(
            schema, coerce=True, options=lc.ValidationOptions(max_errors=cap, summarize=True)
        )
        assert report.error_count == len(expected)
        assert [detail.row for detail in report.errors] == expected[:cap]
        assert [(item.code, item.count) for item in report.failure_summary] == [("invalid_token", len(expected))]


def test_exact_passthrough_keeps_native_parameters_and_values():
    pa = pytest.importorskip("pyarrow")

    class Model(lca.Model):
        v: lc.UInt64
        extreme: Annotated[Decimal, lca.Decimal256(3, -129)]
        posted: Annotated[datetime, lc.Timestamp("ns", timezone="Europe/Paris")] | None

    schema = Model.compile()
    kind = pa.decimal256(3, -129)
    coefficients = pa.py_buffer(b"".join(n.to_bytes(32, "little", signed=True) for n in [1, -999, 2]))
    exact = pa.Array.from_buffers(kind, 3, [None, coefficients])
    posted = pa.array([0, None, 1], type=pa.timestamp("ns", tz="Europe/Paris"))
    source = pa.record_batch([pa.array(["1", "2", "3"]), exact, posted], names=["v", "extreme", "posted"])
    report, table = lc.arrow.read(source.slice(1), text_sources={"v": lc.Utf8}, max_batches=1).normalize(
        schema, coerce=True
    )
    assert report.valid and lc.arrow.read(table).validate(schema).valid
    assert table.schema.field("extreme").type == kind
    assert table.schema.field("posted").type == posted.type
    # The native importer can rebase a slice while still borrowing its data.
    out = table.column("extreme").chunk(0)
    assert out.buffers()[1].address + 32 * out.offset == coefficients.address + 32
    assert table.column("posted").cast(pa.int64()).to_pylist() == [None, 1]


@pytest.mark.parametrize("stage", ["batch", "table"])
def test_failed_construction_releases_staged_shared_input(monkeypatch, stage):
    pa = pytest.importorskip("pyarrow")
    from test_phase_04_ffi import TrackedStream

    class Model(lca.Model):
        v: lc.Bool
        other: lc.UInt64

    schema = Model.compile()
    batch = pa.record_batch([pa.array(["true"]), pa.array([1], type=pa.uint64())], names=["v", "other"])
    tracked = TrackedStream([batch, batch])

    if stage == "batch":
        class BatchFailure:
            @staticmethod
            def from_arrays(arrays, *, schema):
                assert schema.names == ["v", "other"]
                if arrays[1][0].as_py() == 2:
                    raise MemoryError("test batch construction failure")
                return record_batch.from_arrays(arrays, schema=schema)

        record_batch = pa.RecordBatch
        second = pa.record_batch([batch.column(0), pa.array([2], type=pa.uint64())],
                                 schema=batch.schema)
        tracked = TrackedStream([batch, second])
        monkeypatch.setattr(pa, "RecordBatch", BatchFailure)
    else:
        class TableFailure:
            @staticmethod
            def from_batches(batches, arrow_schema):
                assert len(batches) == 2 and arrow_schema.names == ["v", "other"]
                raise MemoryError("test table construction failure")

        monkeypatch.setattr(pa, "Table", TableFailure)
    with pytest.raises(MemoryError) as error:
        lc.arrow.read(tracked, text_sources={'v': lc.Utf8}, max_batches=2).normalize(schema, coerce=True)
    assert tracked.released["batch"] == 2 and tracked.released["stream"] == 1
    assert error.value.__cause__ is None
    monkeypatch.undo()
    retry = TrackedStream([batch])
    report, table = lc.arrow.read(retry, text_sources={'v': lc.Utf8}, max_batches=1).normalize(schema, coerce=True)
    assert report.valid and table.column("other").to_pylist() == [1]


@pytest.mark.parametrize("protocol", ["__arrow_c_array__", "__arrow_c_stream__"])
@pytest.mark.parametrize("materialize", [False, True])
def test_producer_import_error_is_bounded(protocol, materialize):
    if materialize:
        pytest.importorskip("pyarrow")

    def export(self):
        raise ImportError("private producer detail " * 1000)

    source = type("FailingSource", (), {protocol: export})()
    schema = Boolean.compile()
    with pytest.raises(lc.ProducerError, match="^producer or export callback failed$"):
        if materialize:
            lc.arrow.read(source, text_sources={'v': lc.Utf8}, max_batches=1).normalize(schema, coerce=True)
        else:
            lc.arrow.read(source, text_sources={'v': lc.Utf8}).validate(schema, coerce=True)


@pytest.mark.parametrize("operation", ["validate", "normalize"])
@pytest.mark.parametrize("mapping", [
    # 0.13 settings accept any mapping and descriptor instances such as lc.Utf8().
    None, {}, {"v": lc.UInt8}, {"missing": lc.Utf8}, {1: lc.Utf8}, {"v": lca.LargeBinary},
])
def test_workspace_rejects_invalid_text_source_mapping(operation, mapping):
    with pytest.raises(lc.InvalidOptionError):
        lc.arrow.read(None, text_sources=mapping).estimate_workspace(Boolean.compile(), operation=operation, coerce=True)


def test_report_workspace_and_mapping_snapshot_before_export():
    pa = pytest.importorskip("pyarrow")

    class Model(lca.Model):
        value: Annotated[lc.UInt64, lc.Alias("External Name")]

    schema = Model.compile()
    sources = {"value": lc.Utf8}  # text_sources use Python names in 0.13
    batch = pa.record_batch([pa.array(["9007199254740993"])], names=["External Name"])

    class Source:
        exports = 0

        def __arrow_c_array__(self):
            self.exports += 1
            sources["value"] = lca.LargeUtf8
            return batch.__arrow_c_array__()

    source = Source()
    options = dict(text_sources=sources, max_errors=1, workers=4, summarize=True)
    plan = lc.arrow.read(None, text_sources=options["text_sources"], workers=options["workers"]).estimate_workspace(
        schema,
        coerce=True,
        options=lc.ValidationOptions(max_errors=options["max_errors"], summarize=options["summarize"]),
    )
    with pytest.raises(lc.MemoryBudgetError) as failure:
        lc.arrow.read(source, text_sources=options["text_sources"], workers=options["workers"]).validate(
            schema,
            coerce=True,
            options=lc.ValidationOptions(
                max_workspace_bytes=plan.required_bytes - 1,
                max_errors=options["max_errors"],
                summarize=options["summarize"],
            ),
        )
    assert failure.value.required_bytes == plan.required_bytes
    assert failure.value.budget_bytes == plan.required_bytes - 1
    assert source.exports == 0
    report = lc.arrow.read(source, text_sources=options["text_sources"], workers=options["workers"]).validate(
        schema,
        coerce=True,
        options=lc.ValidationOptions(
            max_workspace_bytes=plan.required_bytes,
            max_errors=options["max_errors"],
            summarize=options["summarize"],
        ),
    )
    assert report.valid and report.workspace.managed_bytes == plan.required_bytes and source.exports == 1
    with pytest.raises(lc.SchemaMismatchError):
        lc.arrow.read(batch, text_sources=options["text_sources"], workers=options["workers"]).validate(
            schema,
            coerce=True,
            options=lc.ValidationOptions(max_errors=options["max_errors"], summarize=options["summarize"]),
        ).raise_for_errors()


@pytest.mark.parametrize("materialize", [False, True])
def test_zero_batch_limit_distinguishes_empty_stream_and_empty_array(materialize):
    pa = pytest.importorskip("pyarrow")
    from test_phase_04_ffi import TrackedArray

    schema = Boolean.compile()
    batch = pa.record_batch([pa.array([], type=pa.string())], names=["v"])

    def check(source):
        if materialize:
            return lc.arrow.read(source, text_sources={'v': lc.Utf8}, max_batches=0).normalize(schema, coerce=True)
        return lc.arrow.read(source, text_sources={'v': lc.Utf8}, max_batches=0).validate(schema, coerce=True), None

    report, table = check(pa.RecordBatchReader.from_batches(batch.schema, []))
    assert report.valid and report.rows_examined == 0
    if materialize:
        assert table.schema == pa.schema([("v", pa.bool_())]) and table.num_rows == 0
    for source in (TrackedArray(batch), pa.RecordBatchReader.from_batches(batch.schema, [batch])):
        with pytest.raises(lc.LimitExceededError) as failure:
            check(source)
        assert failure.value.limit_name == "max_batches"


@pytest.mark.parametrize("factory", [lc.records.read, lc.json.read])
@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_rich_host_modes_at_exact_workspace_budget(factory, operation):
    schema = Ledger.compile()
    records = [{"entries": [entry()]}]
    reader = factory(records if factory is lc.records.read else json_bytes(records))
    plan = reader.estimate_workspace(
        schema, operation=operation, coerce=True, options=lc.ValidationOptions(max_errors=1),
    )

    def call(budget):
        options = lc.ValidationOptions(max_errors=1, max_workspace_bytes=budget)
        if operation == "normalize":
            return reader.normalize(schema, coerce=True, options=options)[0]
        return reader.validate(schema, coerce=True, options=options)

    with pytest.raises(lc.MemoryBudgetError) as failure:
        call(plan.required_bytes - 1)
    assert failure.value.required_bytes == plan.required_bytes
    report = call(plan.required_bytes)
    assert report.valid and report.workspace.managed_bytes == plan.required_bytes


@pytest.mark.parametrize(("annotation", "token", "arrow_value", "host_value", "arrow_error", "host_error"), [
    (date, "0001-01-01", -719162, date.min, None, None),
    (date, "0400-12-31", -573066, date(400, 12, 31), None, None),
    (date, "1969-12-31", -1, date(1969, 12, 31), None, None),
    (date, "1900-02-29", None, None, "invalid_token", "invalid_token"),
    (date, "0000-01-01", None, None, "invalid_token", "invalid_token"),
    (date, "9999-12-31", 2932896, date.max, None, None),
    (Annotated[datetime, lc.Timestamp("us")],
     "0001-01-01T00:00:00", -62135596800000000, datetime.min, None, None),
    (Annotated[datetime, lc.Timestamp("us", timezone="UTC")],
     "9999-12-31T23:59:59.999999Z", 253402300799999999,
     datetime.max.replace(tzinfo=timezone.utc), None, None),
    (Annotated[datetime, lc.Timestamp("us", timezone="UTC")],
     "2000-03-01T00:00:00.000001+01:00", 951865200000001,
     datetime(2000, 2, 29, 23, microsecond=1, tzinfo=timezone.utc), None, None),
    (Annotated[datetime, lc.Timestamp("us", timezone="UTC")],
     "1970-01-01T00:59:59.999999+01:00", -1,
     datetime(1969, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc), None, None),
    (Annotated[datetime, lc.Timestamp("s")],
     "1970-01-01T00:00:00", 0, datetime(1970, 1, 1), None, None),
    (Annotated[datetime, lc.Timestamp("s")],
     "1970-01-01T00:00:00Z", None, None, "invalid_token", "invalid_token"),
    (Annotated[datetime, lc.Timestamp("s", timezone="UTC")],
     "0001-01-01T00:00:00+01:00", -62135600400, None, None, "out_of_range"),
    (Annotated[datetime, lc.Timestamp("s")],
     "1969-12-31T23:59:59.000000001", None, None, "precision_loss", "precision_loss"),
    (Annotated[datetime, lc.Timestamp("us")],
     "9999-12-31T23:59:59.999999001", None, None, "precision_loss", "out_of_range"),
    (Annotated[datetime, lc.Timestamp("ms")],
     "1969-12-31T23:59:59.999000000", -1, datetime(1969, 12, 31, 23, 59, 59, 999000), None, None),
    (Annotated[datetime, lc.Timestamp("ms")],
     "1970-01-01T00:00:00.001000", 1, datetime(1970, 1, 1, microsecond=1000), None, None),
    (Annotated[datetime, lc.Timestamp("ms")],
     "1970-01-01T00:00:00.001001", None, None, "precision_loss", "precision_loss"),
    (Annotated[datetime, lc.Timestamp("us", timezone="UTC")],
     "1970-01-01T01:00:00.000001000+01:00", 1,
     datetime(1970, 1, 1, microsecond=1, tzinfo=timezone.utc), None, None),
    (Annotated[datetime, lc.Timestamp("us", timezone="UTC")],
     "1970-01-01T00:00:00.000001001Z", None, None, "precision_loss", "precision_loss"),
    (Annotated[datetime, lc.Timestamp("ns", timezone="UTC")],
     "1677-09-21T00:12:43.145224192Z", -2**63, None, None, "precision_loss"),
    (Annotated[datetime, lc.Timestamp("ns", timezone="UTC")],
     "1677-09-21T00:12:43.145224191Z", None, None, "out_of_range", "out_of_range"),
    (Annotated[datetime, lc.Timestamp("ns", timezone="UTC")],
     "2262-04-11T23:47:16.854775807Z", 2**63 - 1, None, None, "precision_loss"),
    (Annotated[datetime, lc.Timestamp("ns", timezone="UTC")],
     "2262-04-11T23:47:16.854775808Z", None, None, "out_of_range", "out_of_range"),
    (Annotated[datetime, lc.Timestamp("ns", timezone="UTC")],
     "1969-12-31T23:59:59.999999999Z", -1, None, None, "precision_loss"),
    (Annotated[datetime, lc.Timestamp("ns", timezone="UTC")],
     "1970-01-01T00:00:00-00:00", None, None, "invalid_token", "invalid_token"),
])
def test_calendar_boundaries_across_routes(annotation, token, arrow_value, host_value, arrow_error, host_error):
    pa = pytest.importorskip("pyarrow")
    cls = type("Calendar", (lca.Model,), {"__annotations__": {"v": annotation}})
    schema = cls.compile()
    row = [{"v": token}]
    for reader in (lc.records.read(row), lc.json.read(json_bytes(row))):
        report, output = reader.normalize(schema, coerce=True)
        expected = [host_error] if host_error else []
        assert codes(report) == codes(reader.validate(schema, coerce=True)) == expected
        if host_error:
            assert output is None
        else:
            assert output == [{"v": host_value}] and lc.records.read(output).validate(schema).valid
            if type(host_value) is datetime:
                assert output[0]["v"].tzinfo is host_value.tzinfo
                assert output[0]["v"].fold == 0
    for marker, layout in [(lc.Utf8, pa.string()), (lca.LargeUtf8, pa.large_string())]:
        source = pa.record_batch([pa.array([token], type=layout)], names=["v"])
        mapping = {"v": marker}
        report, table = lc.arrow.read(source, text_sources=mapping, max_batches=1).normalize(schema, coerce=True)
        expected = [arrow_error] if arrow_error else []
        assert (
            codes(report)
            == codes(lc.arrow.read(source, text_sources=mapping).validate(schema, coerce=True))
            == expected
        )
        if arrow_error:
            assert table is None
        else:
            assert lc.arrow.read(table).validate(schema).valid
            raw = table.column(0).chunk(0).buffers()[1].to_pybytes()
            assert int.from_bytes(raw, sys.byteorder, signed=True) == arrow_value


@pytest.mark.parametrize(("marker", "digits", "stride"), [
    (lca.Decimal32, 9, 4), (lca.Decimal64, 18, 8), (lca.Decimal128, 38, 16), (lca.Decimal256, 76, 32),
])
def test_signed_decimal_precision_at_every_width(marker, digits, stride):
    pa = pytest.importorskip("pyarrow")
    annotation = Annotated[Decimal, marker(digits, 0)]
    cls = type("Amount", (lca.Model,), {"__annotations__": {"v": annotation}})
    schema = cls.compile()
    limit = 10**digits
    tokens = [str(limit - 1), str(1 - limit), str(limit - 2), str(limit), str(-limit), str(limit) + "x"]
    expected = ["out_of_range", "out_of_range", "invalid_token"]
    rows = [{"v": v} for v in tokens]
    assert codes(lc.records.read(rows).validate(schema, coerce=True)) == expected
    assert codes(lc.json.read(json_bytes(rows)).validate(schema, coerce=True)) == expected
    assert lc.records.read(rows).normalize(schema, coerce=True)[1] is None
    assert lc.json.read(json_bytes(rows)).normalize(schema, coerce=True)[1] is None
    for source, dtype in [(lc.Utf8, pa.string()), (lca.LargeUtf8, pa.large_string())]:
        mapping = {"v": source}
        batch = pa.record_batch([pa.array(tokens, type=dtype)], names=["v"])
        assert codes(lc.arrow.read(batch, text_sources=mapping).validate(schema, coerce=True)) == expected
        report, output = lc.arrow.read(batch.slice(0, 3), text_sources=mapping, max_batches=1).normalize(
            schema, coerce=True
        )
        assert report.valid and lc.arrow.read(output).validate(schema).valid
        raw = output.column(0).chunk(0).buffers()[1].to_pybytes()
        assert [int.from_bytes(raw[i:i+stride], sys.byteorder, signed=True)
                for i in range(0, len(raw), stride)] == [limit - 1, 1 - limit, limit - 2]


@pytest.mark.parametrize("layout", [lca.Decimal32, lca.Decimal64, lca.Decimal128, lca.Decimal256])
def test_host_decimal_rules_use_scaled_digits_and_preserve_precedence(layout):
    class Model(lca.Model):
        integral: Annotated[Decimal, layout(5, 0), lc.MultipleOf(lc.Coefficient(5))]
        amount: Annotated[Decimal, layout(5, 2), lc.MultipleOf(lc.Coefficient(5))]
        positive: Annotated[Decimal, layout(5, 2), lc.Ge(lc.Coefficient(0))]
        bounded: Annotated[Decimal, layout(5, 2), lc.Ge(lc.Coefficient(10)),
                           lc.MultipleOf(lc.Coefficient(5))]

    schema = Model.compile()
    good = [{"integral": "-000.00", "amount": "-01.2", "positive": "-0.000", "bounded": "+00.100"},
            {"integral": "-105", "amount": "000.0500", "positive": "+00001", "bounded": "999.95"}]
    expected = [("0", "-1.20", "0.00", "0.10"), ("-105", "0.05", "1.00", "999.95")]
    bad = [dict(good[0], integral="103", amount="-0.0100", positive="-0.01", bounded="0.09"),
           dict(good[1], integral="99999.1", amount="0.011", positive="-1000x", bounded="0.11")]
    errors = ["not_multiple_of", "not_multiple_of", "lower_bound", "lower_bound",
              "out_of_range", "precision_loss", "invalid_token", "not_multiple_of"]
    for factory in (lc.records.read, lambda source: lc.json.read(json_bytes(source))):
        report, rows = factory(good).normalize(schema, coerce=True)
        assert report.valid and lc.records.read(rows).validate(schema).valid
        for row, want in zip(rows, expected, strict=True):
            assert [row[k].as_tuple() for k in good[0]] == [Decimal(v).as_tuple() for v in want]
        report, rows = factory(good + bad).normalize(schema, coerce=True)
        assert rows is None
        assert codes(report) == codes(factory(good + bad).validate(schema, coerce=True)) == errors


def test_wide_decimal_normalization_keeps_exact_quantum_at_maximum_scale():
    class Model(lca.Model):
        trailing: Annotated[Decimal, lca.Decimal256(76, 76)]
        integral: Annotated[Decimal, lca.Decimal256(76, 0)]

    schema = Model.compile()
    digits = "9" * 76
    split = "1" + "0" * 38
    source = [{"trailing": "-0." + digits, "integral": "-" + digits},
              {"trailing": "-0.000", "integral": "-0"},
              {"trailing": "0." + split, "integral": "-" + split}]
    expected = [{"trailing": Decimal("-0." + digits), "integral": Decimal("-" + digits)},
                {"trailing": Decimal("0e-76"), "integral": Decimal("0")},
                {"trailing": Decimal("0." + split + "0" * 37), "integral": Decimal("-" + split)}]
    with localcontext() as context:
        context.prec = 1
        context.Emin = -9
        context.Emax = 9
        for reader in (lc.records.read(source), lc.json.read(json_bytes(source))):
            report, output = reader.normalize(schema, coerce=True)
            assert report.valid and lc.records.read(output).validate(schema).valid
            for row, want in zip(output, expected, strict=True):
                assert all(type(row[name]) is Decimal and row[name].as_tuple() == want[name].as_tuple()
                           for name in want)


def test_report_only_with_producer_capsules_and_pyarrow_module_disabled(monkeypatch):
    pa = pytest.importorskip("pyarrow")
    from test_phase_04_ffi import TrackedArray

    batch = pa.record_batch([pa.array(["false", "true"])], names=["v"])
    source = TrackedArray(batch)
    monkeypatch.setitem(sys.modules, "pyarrow", None)
    report = lc.arrow.read(source, text_sources={'v': lc.Utf8}).validate(Boolean.compile(), coerce=True)
    assert report.valid and report.rows_examined == 2
    assert source.released["batch"] == 1


def test_seeded_rich_routes_against_host_oracle():
    pa = pytest.importorskip("pyarrow")

    class Model(lca.Model):
        day: date
        posted: Annotated[datetime, lc.Timestamp("us", timezone="UTC")]
        amount: Annotated[Decimal, lca.Decimal256(76, 6)]

    rng = random.Random(903)
    schema = Model.compile()
    source, expected, ticks, coefficients = [], [], [], []
    for _ in range(2048):
        day = date.fromordinal(rng.randrange(3, 3_652_057))
        offset = timezone(timedelta(minutes=rng.randrange(-1439, 1440)))
        local = datetime(day.year, day.month, day.day, rng.randrange(24), rng.randrange(60),
                         rng.randrange(60), rng.randrange(1_000_000), tzinfo=offset)
        utc = local.astimezone(timezone.utc)
        delta = utc - datetime(1970, 1, 1, tzinfo=timezone.utc)
        ticks.append((delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds)
        coefficient = rng.randrange(1 - 10**76, 10**76)
        coefficients.append(coefficient)
        amount = Decimal(f"{coefficient}e-6")
        source.append({"day": day.isoformat(), "posted": local.isoformat(),
                       "amount": format(amount, "f") + "000"})
        expected.append({"day": day, "posted": utc, "amount": amount})

    for reader in (lc.records.read(source), lc.json.read(json_bytes(source))):
        report, result = reader.normalize(schema, coerce=True)
        assert report.valid and result == expected and lc.records.read(result).validate(schema).valid
    for layout, marker in [(pa.string(), lc.Utf8), (pa.large_string(), lca.LargeUtf8)]:
        fields = list(source[0])
        batch = pa.RecordBatch.from_pylist(source, schema=pa.schema([(name, layout) for name in fields]))
        for arrow in (batch, pa.Table.from_batches([batch.slice(0, 175), batch.slice(175)])):
            report, output = lc.arrow.read(
                arrow, text_sources=dict.fromkeys(fields, marker), max_batches=2, workers=4
            ).normalize(schema, coerce=True)
            assert report.valid and lc.arrow.read(output).validate(schema).valid
            assert output["day"].to_pylist() == [row["day"] for row in expected]
            assert output["posted"].cast(pa.int64()).to_pylist() == ticks
            raw = output["amount"].combine_chunks().buffers()[1].to_pybytes()
            assert [int.from_bytes(raw[i:i + 32], sys.byteorder, signed=True)
                    for i in range(0, len(raw), 32)] == coefficients


def test_benchmark_samples_operation_before_running_oracle(monkeypatch):
    pytest.importorskip("pyarrow")
    pytest.importorskip("numpy")
    pytest.importorskip("psutil")
    from benchmarks import run_phase_09 as benchmark

    events = []

    class Sampler:
        def __init__(self, *, target):
            pass

        def start(self):
            events.append("start")

        def join(self):
            events.append("join")

    def operation():
        events.append("operation")
        return 42

    def checker(output):
        assert output == 42
        events.append("oracle")

    monkeypatch.setattr(benchmark, "Thread", Sampler)
    rss, _ = benchmark.sample_rss(operation, checker)
    assert events == ["start", "operation", "join", "oracle"]
    assert rss["sample_count"] == 2


@pytest.mark.parametrize("layout", ["utf8", "large-utf8"])
def test_benchmark_accounts_for_nullable_mixed_output(layout):
    pytest.importorskip("pyarrow")
    pytest.importorskip("numpy")
    pytest.importorskip("psutil")
    from benchmarks import run_phase_09 as benchmark

    case = benchmark.Case("output", 100, layout=layout, null_every=8)
    row = benchmark.measure(case, repeats=1, rss=False)
    assert row["source_pinned_buffer_bytes"] == row["source_backing_buffer_bytes"] > row["input_bytes"]
    assert row["borrowed_value_bytes_copied"] == 0
    lengths = (100,) if layout == "utf8" else (33, 67)
    converted = sum(8 * length + (length + 7) // 8 for length in lengths)
    assert row["retained_arrow_bytes"] == converted
    # The strict column starts at offset 101. Every imported slice includes its prefix.
    shared = sum(8 * (101 + sum(lengths[:end])) for end in range(1, len(lengths) + 1))
    assert row["output_charge_bytes"] == 64 + 16 + len(lengths) * 192 + shared + converted
