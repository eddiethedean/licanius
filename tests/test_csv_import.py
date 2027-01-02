"""CSV import and routing on installed packages, with byte-level expectations."""
import gzip
from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO
from typing import Annotated

import pytest
import licanius as lc

standalone = pytest.importorskip("licanius_csv")


class Order(lc.ValidationModel):
    order_id: int
    quantity: Annotated[int, lc.Ge(1)]
    price_cents: Annotated[int, lc.Ge(0)]


class Number(lc.ValidationModel):
    x: int


HEADER = b"order_id,quantity,price_cents\r\n"
DATA = HEADER + b'1,"2",100\r\n2,0,-1\r\n3,1,0\r\n4,0,25'
REJECTED = HEADER + b"2,0,-1\r\n4,0,25"


def splits(data):
    for i in range(len(data) + 1):
        yield iter((data[:i], b"", data[i:]))


@pytest.mark.parametrize("cap,local", [(0, 1), (1, 0), (100, 100), (1, 5)])
def test_routing(cap, local):
    model = lc.load_contract(lc.export_contract(Order.compile()))
    opts = lc.ValidationOptions(max_errors=cap, summarize=True)
    expected = lc.csv.read(DATA).validate(model, coerce=True, options=opts)
    for source in splits(DATA):
        with lc.csv.read(source).open_csv_events(model, coerce=True, options=opts,
                                                 include_raw=True, max_row_errors=local) as stream:
            assert stream.report is None and stream.progress.rows_examined == 0
            events = list(stream)
        assert [e.kind for e in events] == ["accepted", "rejected"] * 2
        assert [e.row["order_id"] for e in events if e.row] == [1, 3]
        assert [(e.row_index, e.start, e.end, e.error_count) for e in events] == [
            (0, 31, 42, 0), (1, 42, 50, 2), (2, 50, 57, 0), (3, 57, 63, 1)]
        for e in events:
            assert e.raw_bytes == DATA[e.start:e.end]
            assert len(e.errors) == min(local, e.error_count)
            assert e.truncated == (e.error_count > local)
            assert all(issue.row == e.row_index for issue in e.errors)
        assert stream.report.errors == expected.errors
        assert stream.report.failure_summary == expected.failure_summary
        assert stream.report.error_count == 3 and stream.rows_accepted == stream.rows_rejected == 2
        assert stream.progress.bytes_processed == len(DATA)
    with lc.csv.read(DATA).open_invalid_rows(model, coerce=True, options=opts, max_row_errors=local) as rows:
        rejected = list(rows)
    assert [r.error_count for r in rejected] == [2, 1]
    assert all(r.raw_bytes is None for r in rejected)
    with lc.csv.read(DATA, chunk_bytes=1).open_invalid_csv(model, coerce=True, options=opts) as stream:
        assert b"".join(iter(lambda: stream.read(1), b"")) == REJECTED
    assert stream.report.errors == expected.errors and stream.rows_rejected == 2


def test_vendor_import():
    class Vendor(lc.ValidationModel):
        name: Annotated[str | None, lc.Alias("id")]
        label: str | None

    bom = b"\xef\xbb\xbf"
    pre = bom + b'# "\r\n"one\ntwo"\n'
    header = b" External \t,label\r\n"
    good = b' NA\t , NULL \n"NA"," a\n#b "\r\n'
    data = pre + header + b"#u\n\n\n" + good + b"short"
    settings = dict(allow_utf8_bom=True, comment="#", skip_rows=1, skip_rows_after_header=1,
                    skip_blank_lines=True, header_trim=True, header_map={"External": "id"},
                    trim="both", null_tokens=["NA", "NULL"], column_null_tokens={"name": ["NA"], "label": []},
                    max_preamble_bytes=len(pre))
    for source in splits(data):
        with lc.csv.read(source, **settings).open_valid_rows(
                Vendor, names="alias", include_source_position=True) as rows:
            events = list(rows)
        assert [e.row for e in events] == [{"id": None, "label": "NULL"}, {"id": "NA", "label": " a\n#b "}]
        assert [e.row_index for e in events] == [3, 4]
        assert data[events[0].start:events[1].end] == good
        assert rows.report.rows_examined == 6
        assert (rows.comments_skipped, rows.rows_skipped_after_header, rows.blank_rows_skipped) == (1, 1, 1)
    for method, body in [("open_valid_csv", good), ("open_invalid_csv", b"short")]:
        with getattr(lc.csv.read(data, chunk_bytes=1, **settings), method)(Vendor) as stream:
            assert stream.read() == bom + header + body
    with pytest.raises(lc.LimitExceededError):
        lc.csv.read(data, **{**settings, "max_preamble_bytes": len(pre)-1}).validate(Vendor)
    with pytest.raises(lc.LimitExceededError):
        lc.csv.read(data, **settings, max_rows=5).validate(Vendor)
    with lc.csv.read(bom + b"7\n", header=["x"], allow_utf8_bom=True).open_csv_events(
            Number, coerce=True, include_raw=True) as stream:
        event, = stream
    assert (event.start, event.end, event.raw_bytes) == (3, 5, b"7\n")


def test_formats_and_preflight():
    class Sale(lc.ValidationModel):
        active: bool
        cost: Annotated[Decimal, lc.Decimal(precision=10, scale=2)]
        day: date
        time: Annotated[datetime, lc.Timestamp("ms", timezone="UTC")]

    formats = dict(active={"true_values": ["Y"], "false_values": ["N"]},
                   cost={"decimal_point": ",", "thousands": "."},
                   day={"pattern": "DD/MM/YYYY"}, time={"pattern": "MM/DD/YYYY HH:mm:ss.SSSZ"})
    good = b"active;cost;day;time\nY;1.234,50;01/02/2024;01/02/2024 12:30:00.123Z\n"
    bad = b"true;12.34,50;29/02/2023;02/29/2024 12:30:00.1234Z\n"
    reader = lc.csv.read(good, delimiter=";", column_formats=formats)
    formats["active"]["true_values"].clear()
    expected = dict(active=True, cost=Decimal("1234.50"), day=date(2024, 2, 1),
                    time=datetime(2024, 1, 2, 12, 30, 0, 123000, timezone.utc))
    assert reader.normalize(Sale, coerce=True)[1] == [expected]
    formats["active"]["true_values"].append("Y")
    reader = lc.csv.read(good + bad, delimiter=";", column_formats=formats)
    report, output = reader.normalize(Sale, coerce=True)
    assert output is None and report.error_count == 4
    with reader.open_csv_events(Sale, coerce=True) as events:
        first, second = events
    assert first.row == expected and second.error_count == 4
    for fmt in [formats, {"unknown": {"pattern": "YYYY-MM-DD"}}, {"day": {"decimal_point": "."}},
                {"cost": {"decimal_point": ",", "thousands": ","}},
                {"active": {"true_values": ["X"], "false_values": ["X"]}}]:
        with pytest.raises(lc.InvalidOptionError):
            lc.csv.read("should-not-open", column_formats=fmt).open_csv_events(Sale, coerce=fmt is not formats)


def test_batches_workspace_and_gzip():
    data = b"x\n1\n0\nb\n3\n"
    with gzip.open(BytesIO(gzip.compress(data)), "rb") as handle:
        with lc.csv.read_file(handle).open_valid_batches(Number, coerce=True, batch_rows=2) as batches:
            assert list(batches) == [[{"x": 1}, {"x": 0}], [{"x": 3}]]
        assert not handle.closed
    assert batches.rows_rejected == 1
    with lc.csv.read(data).open_valid_batches(Number, coerce=True, batch_rows=2, max_batch_output_bytes=217) as batches:
        assert [len(batch) for batch in batches] == [1, 1, 1]
    with pytest.raises(lc.LimitExceededError):
        with lc.csv.read(data).open_valid_batches(Number, coerce=True, batch_rows=2, max_batch_output_bytes=216) as it:
            next(it)
    assert it.report is None
    for operation, method, kwargs in [
        ("events", "open_csv_events", {"max_row_errors": 4}),
        ("invalid_rows", "open_invalid_rows", {"max_row_errors": 0}),
        ("invalid_csv", "open_invalid_csv", {}), ("batches", "open_valid_batches", {"batch_rows": 1}),
    ]:
        reader = lc.csv.read(data)
        cap = kwargs.get("max_row_errors")
        n = reader.estimate_workspace(Number, operation=operation, coerce=True, max_row_errors=cap).required_bytes
        with pytest.raises(lc.MemoryBudgetError):
            getattr(reader, method)(Number, coerce=True, options=lc.ValidationOptions(max_workspace_bytes=n-1), **kwargs)
        with getattr(reader, method)(Number, coerce=True, options=lc.ValidationOptions(max_workspace_bytes=n), **kwargs) as it:
            it.read() if operation == "invalid_csv" else list(it)
        assert it.report.workspace.managed_bytes == n


@pytest.mark.parametrize("cap", [0, 2, 5, 20])
def test_dense_validation_keeps_field_order(cap):
    raw = HEADER + b"bad,0,-1\n" * 4 + b"5,1,0"
    opts = lc.ValidationOptions(max_errors=cap, summarize=True)
    report = lc.csv.read(raw, chunk_bytes=7).validate(Order, coerce=True, options=opts)
    errors = [("order_id", "invalid_token"), ("quantity", "lower_bound"), ("price_cents", "lower_bound")]
    assert (report.rows_examined, report.error_count, report.truncated) == (5, 12, cap < 12)
    assert [(e.row, e.field, e.code) for e in report.errors] == [
        (i, f, c) for i in range(4) for f, c in errors
    ][:cap]
    assert [(s.field, s.code, s.count) for s in report.failure_summary] == [(f, c, 4) for f, c in errors]


@pytest.mark.parametrize("window", [1, 255, 256, 65536])
@pytest.mark.parametrize("tokens", [[], ["NA"]])
def test_dense_checks_distinguish_columns_quotes_and_complete_tokens(window, tokens):
    zero = b"0" * 16
    rows = [b'1,0,0', b'2,0,0', b'3,"NA",0', b'4,NA,0', b'5,"NA",0',
            b'6,' + zero + b',0', b'7,' + zero + b'1,0', b'8,' + zero + b'x,0',
            b'9,1,0', b'10,0,0', b'11,1', b'12,1,0,extra']
    data = HEADER + b"\n".join(rows * 6)
    report = lc.csv.read(data, chunk_bytes=window, null_tokens=tokens).validate(
        Order, coerce=True, options=lc.ValidationOptions(summarize=True))
    assert (report.rows_examined, report.error_count) == (72, 60)
    expected = [
        (0, "quantity", "lower_bound"), (1, "quantity", "lower_bound"),
        (2, "quantity", "invalid_token"), (3, "quantity", "null_not_allowed" if tokens else "invalid_token"),
        (4, "quantity", "invalid_token"), (5, "quantity", "lower_bound"),
        (7, "quantity", "invalid_token"), (9, "quantity", "lower_bound"),
        (10, "price_cents", "missing_field"), (11, None, "extra_field"),
    ]
    assert [(e.row, e.field, e.code) for e in report.errors] == [
        (base + i, f, c) for base in range(0, 72, 12) for i, f, c in expected
    ]


def test_positional_owned_rows_and_last_location():
    prefix = b'h,i\n"\xc3\xa9\n\x00",\n'
    raw = prefix + b'#ignored\n\n"unfinished'
    for source in splits(raw):
        with lc.csv.open_rows(source, header=True, comment="#", skip_blank_lines=True) as stream:
            assert stream.location is None
            row = next(stream)
            assert stream.header == ["h", "i"]
            with pytest.raises(lc.CsvDocumentError):
                next(stream)
        assert stream.location == (0, 4, len(prefix))
        assert row == ["é\n\x00", ""]
    with lc.csv.open_rows(b"a,b\rx\n", allow_bare_cr=True) as stream:
        assert next(stream) == ["a", "b"]
        assert stream.location == (0, 0, 4)
    assert stream.location == (0, 0, 4)


def test_positional_and_sniff():
    sample = b'a,b\n"c,d",e\n"unfinished'
    guess = lc.csv.sniff(sample)
    assert (guess.delimiter, guess.records, guess.quotechar) == (",", 2, '"')
    for prefix in (b"a,b\n", b"a,b;c\nd,e;f\n", b"x"*65536):
        assert lc.csv.sniff(prefix).inconclusive
    with pytest.raises(lc.LimitExceededError):
        lc.csv.sniff(b"x"*65537)
    data = b'a\tb\n1\t\n2\n'
    for source in splits(data):
        result = lc.csv.preview(source, rows=3, header=True, **lc.csv.TSV)
        assert result.rows == [["1", ""], ["2"]] and result.header == ["a", "b"] and result.eof
        assert result.locations == [(0, 4, 7), (1, 7, 9)]
    with lc.csv.open_rows(data, **lc.csv.TSV) as rows:
        assert list(rows) == [["a", "b"], ["1", ""], ["2"]]
    assert rows.progress.rows_examined == 3
    with pytest.raises(lc.InvalidOptionError):
        lc.csv.preview(data, rows=2, max_rows=1)
    assert not lc.csv.preview(b"a\n", rows=1, max_output_bytes=305).eof
    with pytest.raises(lc.LimitExceededError):
        lc.csv.preview(b"a\n", rows=1, max_output_bytes=304)
    closed = []

    def source():
        try:
            yield b"x\n1\n"
            pytest.fail("excess pull")
        finally:
            closed.append(True)

    assert lc.csv.preview(source(), header=True, rows=1).rows == [["1"]]
    with lc.csv.read(source()).open_csv_events(Number, coerce=True) as it:
        assert next(it).row == {"x": 1}
    assert it.report is None and closed == [True, True]


def test_nested_and_late_failure():
    class Nested(lc.ValidationModel):
        x: list[int]

    reader = lc.csv.read(b"x\n[1]\nbad\n", formats={"x": lc.json.JsonFormat()})
    with reader.open_csv_events(Nested, include_raw=True) as it:
        one, bad = it
    assert one.row == {"x": [1]} and bad.raw_bytes == b"bad\n" and bad.errors
    with reader.open_invalid_csv(Nested) as stream:
        assert stream.read() == b"x\nbad\n"
    for source, settings in [(b'x\n1\n"', {}), (b'#\xff\nx\n', {"comment": "#"}),
                             (b'"bad', {"skip_rows": 1}), (b'x\n', {"skip_rows": 2})]:
        with pytest.raises(lc.CsvDocumentError):
            with lc.csv.read(source, **settings).open_csv_events(Number, coerce=True) as it:
                list(it)
        assert it.report is None


@pytest.mark.parametrize("header", [b"x", b"x\n", b'"x"', b"x\r\n"])
def test_missing_post_header_row_at_eof(header):
    reader = lc.csv.read(header, skip_rows_after_header=1, chunk_bytes=1)
    for operation in (reader.validate, reader.normalize):
        with pytest.raises(lc.CsvDocumentError) as exc:
            operation(Number)
        assert (exc.value.code, exc.value.byte_offset) == ("short_preamble", len(header))
    for operation in (reader.open_valid_csv, reader.open_csv_events, reader.open_valid_rows):
        with operation(Number) as stream, pytest.raises(lc.CsvDocumentError, match="short_preamble"):
            list(stream)
        assert stream.report is stream.rows_skipped is None


def test_post_header_skip_preserves_header_precedence():
    assert lc.csv.read(b"wrong", skip_rows_after_header=1).validate(Number).stage == "metadata"
    assert lc.csv.read(b"x\nunits", skip_rows_after_header=1).validate(Number).valid
    assert lc.csv.read(b"x").validate(Number).valid


def test_import_boundaries_and_drain():
    with pytest.raises(lc.CsvDocumentError):
        lc.csv.sniff(b"x,y\n1,\xff\n")
    assert lc.csv.sniff(b"x,y\n1,2\n\xe6").delimiter == ","
    data = b"\xef\xbb\xbf#\nx\n7\n"
    for n in range(5):
        with pytest.raises(lc.LimitExceededError):
            lc.csv.read(data, max_preamble_bytes=n, allow_utf8_bom=True, comment="#").validate(Number)
    assert lc.csv.read(data, max_preamble_bytes=5, allow_utf8_bom=True, comment="#").validate(Number, coerce=True).valid
    with lc.csv.read(b"x\n1\n2\n").open_invalid_csv(Number, coerce=True) as stream:
        assert stream.read() == b"x\n" and stream.rows_rejected == 0
    with lc.csv.read(b"x\n" + b"!\n" * 2000).open_valid_batches(Number, coerce=True, batch_rows=8) as it:
        assert list(it) == [] and it.rows_rejected == 2000
    with lc.csv.read(b"x\n1\n2\n").open_valid_batches(Number, coerce=True, batch_rows=8) as it:
        batch = next(it)
        assert it.report is None
    assert it.report is None and batch == [{"x": 1}, {"x": 2}]
    with pytest.raises(lc.CsvDocumentError):
        with lc.csv.read(b'x\n1\n"').open_valid_batches(Number, coerce=True, batch_rows=2) as it:
            next(it)
    assert it.report is None
    with pytest.raises(lc.InvalidOptionError):
        lc.csv.read(data, header=["x"], skip_rows_after_header=1)
    with pytest.raises(lc.InvalidOptionError):
        lc.csv.read(b"x\n1\n", header_map={"unused": "x"}).validate(Number)
    with pytest.raises(lc.InvalidOptionError):
        lc.csv.read(b"x\n1\n").open_valid_batches(Number, batch_rows=0)
    with lc.csv.read(b"intro\n1\n", skip_rows=1, header=["x"]).open_csv_events(Number, coerce=True) as it:
        event, = it
    assert event.start == 6 and event.row == {"x": 1}
