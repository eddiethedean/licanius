"""Phase 0.9 public conformance on the installed wheel."""
from datetime import date, datetime, timezone
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Annotated
import gc
import json
import os
import sys
import subprocess

import licanius as lc
import pytest


class Entry(lc.ValidationModel):
    posted: Annotated[datetime, lc.Timestamp("ns", timezone="UTC"), lc.Ge(lc.Ticks(0))]
    amount: Annotated[Decimal, lc.Decimal256(76, 2), lc.MultipleOf(lc.Coefficient(5))]
    day: date


class Ledger(lc.ValidationModel):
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
    for validate, coerce, data in [
        (schema.validate_rows, schema.coerce_rows, source),
        (schema.validate_json, schema.coerce_json, json_bytes(source)),
    ]:
        report = validate(data, coerce=True, max_errors=1)
        assert report.error_count == 2 and report.truncated
        assert report.errors[0].path == ("entries", 1, "posted")
        assert codes(report) == ["precision_loss"]
        report, rows = coerce(data)
        assert rows is None
        assert codes(report) == ["precision_loss", "not_multiple_of"]
    source[0]["entries"][1] = entry()
    with localcontext() as context:
        context.prec = 1
        report, rows = schema.coerce_rows(source)
        assert report.valid
        assert rows == schema.coerce_json(json_bytes(source))[1]
    assert rows[1] is source[1] and rows[0] is not source[0]
    assert rows[0]["entries"][0]["posted"] == datetime(1970, 1, 1, microsecond=1, tzinfo=timezone.utc)
    assert rows[0]["entries"][0]["posted"].tzinfo is timezone.utc
    assert rows[0]["entries"][0]["amount"].as_tuple() == Decimal("-0.05").as_tuple()
    assert rows[0]["entries"][0]["day"] == date(2000, 2, 29)
    assert schema.validate_rows(rows).valid
    with pytest.raises(lc.SchemaError):
        schema.validate_json(b"[]")
    with pytest.raises(lc.JsonDocumentError):
        schema.coerce_json(json_bytes([{"entries": [entry(day="bad")]}]) + b"x", max_errors=0)


@pytest.mark.parametrize(("value", "code"), [
    ("0" * 127 + "1", None), ("0" * 128 + "1", "invalid_token"),
    ("0.991", "out_of_range"), ("0.989", "precision_loss"), ("99x", "invalid_token"),
    ("1e0", "invalid_token"), ("\ud800", "invalid_token"), ("０", "invalid_token"),
    ("+000.99", None), ("-0.000", None),
])
def test_host_decimal_boundaries(value, code):
    class Model(lc.ValidationModel):
        v: Annotated[Decimal, lc.Decimal32(2, 2)]

    # Exactly 128 decoded characters on a valid, precision-compatible token.
    if len(value) >= 128:
        value = value[:-1] + "0"
    schema = Model.compile()
    data = [{"v": value}]
    escaped = ('[{"v":"' + "".join(r"\u%04x" % ord(c) for c in value) + '"}]').encode()
    assert codes(schema.validate_rows(data, coerce=True)) == ([] if code is None else [code])
    assert codes(schema.validate_json(escaped, coerce=True)) == ([] if code is None else [code])
    report, rows = schema.coerce_json(escaped)
    if code is None:
        assert report.valid and rows[0]["v"].as_tuple().exponent == -2
        if value == "-0.000":
            assert rows[0]["v"].as_tuple().sign == 0
    else:
        assert codes(report) == [code] and rows is None


def test_plan_example():
    pytest.importorskip("pyarrow")
    plan = (Path(__file__).resolve().parents[1] / "docs/phases/0.9.md").read_text()
    exec(compile(plan.split("```python\n", 1)[1].split("\n```", 1)[0], "Phase 0.9 example", "exec"), {})


class Boolean(lc.ValidationModel):
    v: lc.Bool | None


def test_output_budget_bitmap_and_estimate():
    pa = pytest.importorskip("pyarrow")
    schema = Boolean.compile()
    mapping = {"v": lc.Utf8}
    batch = pa.record_batch([pa.array(["true", None, "0"] * 3)], names=["v"])
    for sizes, charge in [([9], 4), ([1, 8], 4), ([1, 7, 1], 6)]:
        start = 0
        batches = []
        for size in sizes:
            batches.append(batch.slice(start, size))
            start += size
        def reader():
            return pa.RecordBatchReader.from_batches(batch.schema, batches)

        plan = schema.estimate_workspace(mode="arrow_text_output", text_sources=mapping)
        report, typed = schema.coerce_arrow_text(
            reader(), text_sources=mapping, max_batches=len(sizes), max_output_bytes=charge,
            memory_budget=plan.required_bytes,
        )
        assert report.managed_bytes == plan.required_bytes
        assert typed.column(0).to_pylist() == [True, None, False] * 3
        assert [len(chunk) for chunk in typed.column(0).chunks] == sizes
        with pytest.raises(lc.LimitExceededError) as exc:
            schema.coerce_arrow_text(reader(), text_sources=mapping, max_batches=len(sizes),
                                     max_output_bytes=charge - 1)
        assert (exc.value.limit_name, exc.value.limit) == ("max_output_bytes", charge - 1)

    class Untouched:
        def __arrow_c_stream__(self):
            pytest.fail("exported before preflight")
    with pytest.raises(lc.MemoryBudgetError):
        schema.coerce_arrow_text(Untouched(), text_sources=mapping, max_batches=1,
                                 max_output_bytes=4, memory_budget=plan.required_bytes - 1)
    with pytest.raises(lc.InvalidOptionError):
        schema.validate_arrow_text(Untouched(), text_sources={"v": lc.Utf8()})


def test_arrow_rich_ledger_exact_and_host_range():
    pa = pytest.importorskip("pyarrow")
    schema = Entry.compile()
    mapping = {"posted": lc.Utf8, "amount": lc.LargeUtf8, "day": lc.Utf8}

    def arrow(rows):
        return pa.record_batch([pa.array([row[key] for row in rows],
                              type=pa.large_string() if key == "amount" else pa.string())
                                for key in mapping], names=list(mapping))
    source = [entry(), entry(posted="1970-01-01T00:00:00.000000001Z")]
    report, typed = schema.coerce_arrow_text(arrow(source), text_sources=mapping,
                                             max_batches=1, max_output_bytes=88)
    assert report.valid and schema.validate_many(typed).valid
    assert typed.column(0).cast(pa.int64()).to_pylist() == [1000, 1]
    assert typed.column(1).to_pylist() == [Decimal("-0.05")] * 2
    assert codes(schema.validate_json(json_bytes(source), coerce=True)) == ["precision_loss"]
    source[1]["amount"] = "0.03"
    assert codes(schema.validate_arrow_text(arrow(source), text_sources=mapping)) == ["not_multiple_of"]
    source[1]["posted"] = "1969-12-31T23:59:59.999999999Z"
    report, typed = schema.coerce_arrow_text(arrow(source), text_sources=mapping,
                                             max_batches=1, max_output_bytes=88)
    assert codes(report) == ["lower_bound", "not_multiple_of"] and typed is None


def test_releases_and_extra_probe():
    pa = pytest.importorskip("pyarrow")
    from test_phase_04_ffi import TrackedArray, TrackedStream

    class Model(lc.ValidationModel):
        v: lc.UInt64
        source: lc.Bool

    schema = Model.compile()
    mapping = {"v": lc.Utf8}
    batch = pa.record_batch([pa.array(["9007199254740993"]), pa.array([True])], names=["v", "source"])
    for producer in [TrackedArray(batch), TrackedStream([batch])]:
        report, table = schema.coerce_arrow_text(producer, text_sources=mapping,
                                                 max_batches=1, max_output_bytes=8)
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
        schema.validate_arrow_text(tracked, text_sources=mapping, max_batches=1)
    assert exc.value.limit_name == "max_batches"
    assert (tracked.pulls, tracked.released["batch"], tracked.released["stream"]) == (2, 2, 1)


def test_missing_pyarrow_is_checked_before_export():
    script = """
import sys
sys.modules["pyarrow"] = None
import licanius as lc
class Model(lc.ValidationModel):
    v: lc.Bool
class Source:
    def __arrow_c_stream__(self):
        raise AssertionError("Arrow producer accessed")
try:
    Model.compile().coerce_arrow_text(Source(), text_sources={"v": lc.Utf8},
                                     max_output_bytes=0, max_batches=0)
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
@pytest.mark.parametrize("large", [False, True])
def test_numeric_output_and_late_findings(kind, pa_type, tokens, expected, failure, large):
    import math

    pa = pytest.importorskip("pyarrow")
    cls = type("Scalar", (lc.ValidationModel,), {"__annotations__": {"v": kind}})
    schema = cls.compile()
    text_type = pa.large_string() if large else pa.string()
    sources = {"v": lc.LargeUtf8 if large else lc.Utf8}
    values = pa.array(["prefix", *tokens], type=text_type)
    batch = pa.record_batch([values], names=["v"]).slice(1)
    assert codes(schema.validate_arrow_text(batch, text_sources=sources)) == [failure]
    report, table = schema.coerce_arrow_text(batch, text_sources=sources, max_batches=1, max_output_bytes=16)
    assert codes(report) == [failure] and table is None
    report, table = schema.coerce_arrow_text(batch.slice(0, 1), text_sources=sources,
                                            max_batches=1, max_output_bytes=8)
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
        schema.coerce_arrow_text(tracked, text_sources=sources, max_batches=2,
                                 max_errors=0, max_output_bytes=2)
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
        report = schema.validate_arrow_text(table, text_sources=sources, max_errors=cap,
                                            workers=4, summarize=True)
        assert report.error_count == len(expected)
        assert [detail.row for detail in report.errors] == expected[:cap]
        assert [(item.code, item.count) for item in report.failure_summary] == [("invalid_token", len(expected))]


def test_exact_passthrough_keeps_native_parameters_and_values():
    pa = pytest.importorskip("pyarrow")

    class Model(lc.ValidationModel):
        v: lc.UInt64
        extreme: Annotated[Decimal, lc.Decimal256(3, -129)]
        posted: Annotated[datetime, lc.Timestamp("ns", timezone="Europe/Paris")] | None

    schema = Model.compile()
    kind = pa.decimal256(3, -129)
    coefficients = pa.py_buffer(b"".join(n.to_bytes(32, "little", signed=True) for n in [1, -999, 2]))
    exact = pa.Array.from_buffers(kind, 3, [None, coefficients])
    posted = pa.array([0, None, 1], type=pa.timestamp("ns", tz="Europe/Paris"))
    source = pa.record_batch([pa.array(["1", "2", "3"]), exact, posted], names=["v", "extreme", "posted"])
    report, table = schema.coerce_arrow_text(source.slice(1), text_sources={"v": lc.Utf8},
                                            max_batches=1, max_output_bytes=16)
    assert report.valid and schema.validate_many(table).valid
    assert table.schema.field("extreme").type == kind
    assert table.schema.field("posted").type == posted.type
    # The native importer can rebase a slice while still borrowing its data.
    out = table.column("extreme").chunk(0)
    assert out.buffers()[1].address + 32 * out.offset == coefficients.address + 32
    assert table.column("posted").cast(pa.int64()).to_pylist() == [None, 1]


def test_failed_table_construction_releases_staged_shared_input(monkeypatch):
    pa = pytest.importorskip("pyarrow")
    from test_phase_04_ffi import TrackedStream

    class Model(lc.ValidationModel):
        v: lc.Bool
        other: lc.UInt64

    schema = Model.compile()
    batch = pa.record_batch([pa.array(["true"]), pa.array([1], type=pa.uint64())], names=["v", "other"])
    tracked = TrackedStream([batch, batch])

    class Failure:
        @staticmethod
        def from_batches(batches, arrow_schema):
            assert len(batches) == 2 and arrow_schema.names == ["v", "other"]
            raise MemoryError("test output construction failure")

    monkeypatch.setattr(pa, "Table", Failure)
    with pytest.raises(MemoryError):
        schema.coerce_arrow_text(tracked, text_sources={"v": lc.Utf8},
                                 max_batches=2, max_output_bytes=2)
    assert tracked.released["batch"] == 2 and tracked.released["stream"] == 1


@pytest.mark.parametrize(("annotation", "token", "arrow_value", "host_value", "arrow_error", "host_error"), [
    (date, "1969-12-31", -1, date(1969, 12, 31), None, None),
    (date, "1900-02-29", None, None, "invalid_token", "invalid_token"),
    (date, "0000-01-01", None, None, "invalid_token", "invalid_token"),
    (Annotated[datetime, lc.Timestamp("s")],
     "1970-01-01T00:00:00", 0, datetime(1970, 1, 1), None, None),
    (Annotated[datetime, lc.Timestamp("s")],
     "1970-01-01T00:00:00Z", None, None, "invalid_token", "invalid_token"),
    (Annotated[datetime, lc.Timestamp("s", timezone="UTC")],
     "0001-01-01T00:00:00+01:00", -62135600400, None, None, "out_of_range"),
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
    cls = type("Calendar", (lc.ValidationModel,), {"__annotations__": {"v": annotation}})
    schema = cls.compile()
    row = [{"v": token}]
    for validate, normalize, data in [
        (schema.validate_rows, schema.coerce_rows, row),
        (schema.validate_json, schema.coerce_json, json_bytes(row)),
    ]:
        report, output = normalize(data)
        expected = [host_error] if host_error else []
        assert codes(report) == codes(validate(data, coerce=True)) == expected
        if host_error:
            assert output is None
        else:
            assert output == [{"v": host_value}] and schema.validate_rows(output).valid
    for marker, layout in [(lc.Utf8, pa.string()), (lc.LargeUtf8, pa.large_string())]:
        source = pa.record_batch([pa.array([token], type=layout)], names=["v"])
        mapping = {"v": marker}
        report, table = schema.coerce_arrow_text(source, text_sources=mapping,
                                                 max_batches=1, max_output_bytes=8)
        expected = [arrow_error] if arrow_error else []
        assert codes(report) == codes(schema.validate_arrow_text(source, text_sources=mapping)) == expected
        if arrow_error:
            assert table is None
        else:
            assert schema.validate_many(table).valid
            raw = table.column(0).chunk(0).buffers()[1].to_pybytes()
            assert int.from_bytes(raw, sys.byteorder, signed=True) == arrow_value


@pytest.mark.parametrize(("marker", "digits", "stride"), [
    (lc.Decimal32, 9, 4), (lc.Decimal64, 18, 8), (lc.Decimal128, 38, 16), (lc.Decimal256, 76, 32),
])
def test_signed_decimal_precision_at_every_width(marker, digits, stride):
    pa = pytest.importorskip("pyarrow")
    annotation = Annotated[Decimal, marker(digits, 0)]
    cls = type("Amount", (lc.ValidationModel,), {"__annotations__": {"v": annotation}})
    schema = cls.compile()
    limit = 10**digits
    tokens = [str(limit - 1), str(1 - limit), str(limit - 2), str(limit), str(-limit), str(limit) + "x"]
    expected = ["out_of_range", "out_of_range", "invalid_token"]
    rows = [{"v": v} for v in tokens]
    assert codes(schema.validate_rows(rows, coerce=True)) == expected
    assert codes(schema.validate_json(json_bytes(rows), coerce=True)) == expected
    assert schema.coerce_rows(rows)[1] is None
    assert schema.coerce_json(json_bytes(rows))[1] is None
    for source, dtype in [(lc.Utf8, pa.string()), (lc.LargeUtf8, pa.large_string())]:
        mapping = {"v": source}
        batch = pa.record_batch([pa.array(tokens, type=dtype)], names=["v"])
        assert codes(schema.validate_arrow_text(batch, text_sources=mapping)) == expected
        report, output = schema.coerce_arrow_text(batch.slice(0, 3), text_sources=mapping,
                                                  max_batches=1, max_output_bytes=3 * stride)
        assert report.valid and schema.validate_many(output).valid
        raw = output.column(0).chunk(0).buffers()[1].to_pybytes()
        assert [int.from_bytes(raw[i:i+stride], sys.byteorder, signed=True)
                for i in range(0, len(raw), stride)] == [limit - 1, 1 - limit, limit - 2]


def test_report_only_with_producer_capsules_and_pyarrow_module_disabled(monkeypatch):
    pa = pytest.importorskip("pyarrow")
    from test_phase_04_ffi import TrackedArray

    batch = pa.record_batch([pa.array(["false", "true"])], names=["v"])
    source = TrackedArray(batch)
    monkeypatch.setitem(sys.modules, "pyarrow", None)
    report = Boolean.compile().validate_arrow_text(source, text_sources={"v": lc.Utf8})
    assert report.valid and report.rows_examined == 2
    assert source.released["batch"] == 1
