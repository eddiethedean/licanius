"""Public CSV operations against independently constructed rows and wire bytes."""

import csv
import re
from contextlib import contextmanager
from dataclasses import replace
from io import StringIO
from itertools import cycle

import licanius.api as lc
import licanius.csv as csv_reader
import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from report_checks import check_paths, check_summary

pytest.importorskip("licanius_csv")


class Labels(csv_reader.Model):
    left: str | None
    right: str | None


class Stock(lc.ValidationModel, extra="ignore"):
    units: lc.UInt8
    cost: lc.Int8


TEXT = st.sampled_from(("", "NA", " NA ", 'a"b', "☃\r\n🍎")) | st.text(
    alphabet='a0 \t\r\n,;|"é中🍎', max_size=12
)
WINDOW = st.sampled_from((1, 2, 7, 64, 65536))
CUTS = st.lists(st.integers(0, 100), max_size=6)


def chunks(raw, cuts):
    """Percentage cuts allow empty chunks and splits inside UTF-8 or CRLF."""
    start = 0
    for percent in sorted(cuts):
        end = len(raw) * percent // 100
        yield raw[start:end]
        start = end
    yield raw[start:]


def record(values, delimiter=",", quoted=False):
    output = StringIO(newline="")
    # Let the standard library protect both CR and LF, even for a final
    # record whose terminator is omitted on the wire.
    quoting = csv.QUOTE_ALL if quoted else csv.QUOTE_MINIMAL
    csv.writer(output, delimiter=delimiter, quoting=quoting, lineterminator="\r\n").writerow(values)
    return output.getvalue()[:-2].encode()


@given(
    rows=st.lists(st.tuples(TEXT, TEXT, st.booleans()), max_size=8),
    delimiter=st.sampled_from((",", ";", "|", "\t")),
    ending=st.sampled_from((b"\n", b"\r\n", b"")),
    cuts=CUTS,
    window=WINDOW,
)
@example([("NA", "", False), ("NA", "", True), ('é;"\r\n🍎', " NA ", False)], ";", b"", [0, 50, 50], 1)
def test_text_roundtrip_and_exact_output_budget(rows, delimiter, ending, cuts, window):
    records = [record(("right", "left"), delimiter, quoted=True)]
    expected = []
    for left, right, quoted in rows:
        records.append(record((right, left), delimiter, quoted))
        expected.append(
            {
                key: None if not quoted and value in ("NA", "") else value
                for key, value in (("left", left), ("right", right))
            }
        )
    raw = b"\r\n".join(records) + ending
    settings = {
        "delimiter": delimiter,
        "null_tokens": ("NA", ""),
        "chunk_bytes": window,
        "max_rows": len(rows),
    }

    # Public logical output charges for the outer list, dictionaries, keys and values.
    budget = 64 + 8 * len(rows)
    for row in expected:
        budget += 64 + sum(48 + len(key.encode()) for key in row)
        budget += sum(32 if value is None else 64 + len(value.encode()) for value in row.values())

    reader = csv_reader.read(chunks(raw, cuts), **settings)
    report, output = reader.normalize(Labels, max_output_bytes=budget)
    assert report.valid and report.rows_examined == len(rows)
    assert output == expected
    assert all(list(row) == ["left", "right"] for row in output)
    with csv_reader.read(chunks(raw, cuts), **settings).open_valid_rows(Labels) as typed:
        assert list(typed) == expected
        assert typed.report.valid and typed.report.rows_examined == len(rows)
    with pytest.raises(lc.LimitExceededError) as caught:
        csv_reader.read(raw, **settings).normalize(Labels, max_output_bytes=budget - 1)
    assert caught.value.limit_name == "max_output_bytes"
    with csv_reader.read(chunks(raw, cuts), **settings).open_valid_csv(Labels) as stream:
        assert stream.read() == raw
        assert stream.rows_skipped == 0 and stream.report.valid


NUMBER = st.integers(-130, 257).map(str) | st.sampled_from(
    ("-129", "-128", "-0", "+001", " 2 ", "127", "128", "255", "256", "NA", "bad", "١", "")
)
VALID_STOCK = st.tuples(st.integers(-128, 127).map(str), st.integers(0, 255).map(str))
STOCK_ROWS = st.lists(st.tuples(TEXT, VALID_STOCK | st.lists(NUMBER, max_size=4)), max_size=10)
STOCK_HEADER = b'note,"cost",units\r\n'


def stock_oracle(rows, coerce):
    """The second and third source columns bind in reverse model order."""
    findings, accepted, normalized = [], [], []
    for index, (_, cells) in enumerate(rows):
        before = len(findings)
        row = {}
        for field, position, low, high in (("units", 1, 0, 255), ("cost", 0, -128, 127)):
            if position >= len(cells):
                code = "missing_field"
            elif cells[position] == "NA":
                code = "null_not_allowed"
            elif not coerce:
                code = "type_mismatch"
            elif not re.fullmatch(r"[+-]?[0-9]+", cells[position].strip(" \t\r\n\v\f")):
                code = "invalid_token"
            elif not low <= int(cells[position]) <= high:
                code = "out_of_range"
            else:
                row[field] = int(cells[position])
                continue
            findings.append((index, (field,), code, None))
        if len(cells) > 2:
            findings.append((index, (), "extra_field", None))
        if len(findings) == before:
            accepted.append(index)
            normalized.append(row)
    return findings, accepted, normalized


def drain(stream, sizes):
    """Alternate short reads and guarded writes into a slice of a reused buffer."""
    output = bytearray()
    buffer = bytearray(max(sizes) + 2)
    for index, size in enumerate(cycle(sizes)):
        assert stream.read(0) == b"" and stream.readinto(bytearray()) == 0
        assert stream.report is stream.rows_skipped is None
        if index % 2:
            block = stream.read(size)
            assert len(block) <= size
        else:
            buffer[:] = b"!" * len(buffer)
            n = stream.readinto(memoryview(buffer)[1 : 1 + size])
            assert 0 <= n <= size
            assert buffer[:1] == b"!" and buffer[1 + n :] == b"!" * (len(buffer) - 1 - n)
            block = buffer[1 : 1 + n]
        if not block:
            break
        output.extend(block)
    assert stream.read() == b"" and stream.readinto(buffer) == 0
    return bytes(output)


@given(
    rows=STOCK_ROWS,
    coerce=st.booleans(),
    cuts=CUTS,
    window=WINDOW,
    sizes=st.lists(st.integers(1, 32), min_size=1, max_size=5),
    cap=st.integers(0, 5),
)
@example(
    [("ok", ["-128", "+001"]), ("a,\nb", ["128", "-1", "3"]), ("🍎", ["0", "255"]), ("tail", [])],
    True,
    [1, 30, 60, 100],
    1,
    [1, 7, 3],
    1,
)
@example([("all", ["NA", "bad"]), ("rejected", ["0"])], True, [], 64, [3], 0)
@example([("valid", ["-0", " 2 "]), ('a"b', ["127", "255"])], True, [50], 7, [8], 0)
def test_stock_reports_and_filtering(rows, coerce, cuts, window, sizes, cap):
    records = [
        record((note, *cells)) + (b"\n" if i % 2 else b"\r\n") for i, (note, cells) in enumerate(rows)
    ]
    raw = STOCK_HEADER + b"".join(records)
    findings, accepted, normalized = stock_oracle(rows, coerce)
    expected = STOCK_HEADER + b"".join(records[i] for i in accepted)
    fields = {("units",): 0, ("cost",): 1, (): None}
    buckets = [(fields[path], code) for _, path, code, _ in findings]

    def reader():
        return csv_reader.read(chunks(raw, cuts), null_tokens=("NA",), chunk_bytes=window)

    for limit in dict.fromkeys((cap, len(findings) + 1)):
        options = lc.ValidationOptions(max_errors=limit, summarize=True)
        validation = reader().validate(Stock, coerce=coerce, options=options)
        normalization, output = reader().normalize(Stock, coerce=coerce, options=options)
        assert output == (None if findings else normalized)
        with reader().open_valid_csv(Stock, coerce=coerce, options=options) as stream:
            assert drain(stream, sizes) == expected
            assert stream.rows_skipped == len(rows) - len(accepted)
        with reader().open_valid_rows(Stock, coerce=coerce, options=options) as typed:
            assert list(typed) == normalized
            assert typed.rows_skipped == len(rows) - len(accepted)
        for report, operation in (
            (validation, "validate"),
            (normalization, "normalize"),
            (stream.report, "validate"),
            (typed.report, "validate"),
        ):
            check_paths(report, findings, len(rows), limit, summarize=True, operation=operation)
            check_summary(report, buckets)


def check_failed_filter(reader, error, expected):
    with reader.open_valid_csv(Stock, coerce=True) as stream:
        delivered = bytearray()
        with pytest.raises(error) as caught:
            while block := stream.read(13):
                delivered.extend(block)
        assert delivered == expected
        assert stream.report is stream.rows_skipped is None
    return caught.value


# Absolute offsets must count the bytes of earlier records, including skipped
# ones. The corrupt cell belongs to the ignored "note" column.
CORRUPTION = st.sampled_from(
    (
        (b'a"b,1,2\n', 1),
        (b'"ok"x,1,2\n', 4),
        (b"bad\rx,1,2\n", 3),
        (b"\xf0\x9f\xff,1,2\n", 0),
        (b'"\xed\xa0\x80",1,2\n', 1),
        (b'"unfinished', 11),
    )
)


@given(notes=st.lists(TEXT, max_size=6), damage=CORRUPTION, cuts=CUTS, window=WINDOW)
@example(["🍎\r\n", 'é"é', "ok"], (b'a"b,1,2\n', 1), [0, 99], 1)
def test_ignored_cell_corruption_is_fatal(notes, damage, cuts, window):
    records = [record((note, "1", "256" if i % 2 else "2")) + b"\r\n" for i, note in enumerate(notes)]
    prefix = STOCK_HEADER + b"".join(records)
    suffix, offset = damage
    raw = prefix + suffix

    def reader():
        return csv_reader.read(chunks(raw, cuts), chunk_bytes=window)

    for method in ("validate", "normalize"):
        with pytest.raises(lc.CsvDocumentError) as caught:
            getattr(reader(), method)(Stock, coerce=True)
        assert caught.value.byte_offset == len(prefix) + offset

    error = check_failed_filter(reader(), lc.CsvDocumentError, STOCK_HEADER + b"".join(records[::2]))
    assert error.byte_offset == len(prefix) + offset


@given(
    rows=st.lists(st.tuples(TEXT, st.booleans()), max_size=6),
    cuts=CUTS,
    tail=st.sampled_from(("eof", "buffered", "extra", "failure")),
    window=WINDOW,
)
@example([], [], "buffered", 1)
@example([("a\r\nb", False)], [99], "failure", 2)
@example([("é\n🍎", True), ("last", False)], [99], "extra", 65536)
def test_row_limit_probe_counts_logical_records(rows, cuts, tail, window):
    records = [record((note, "1", "2" if ok else "bad")) + b"\r\n" for note, ok in rows]
    raw = STOCK_HEADER + b"".join(records)
    accepted = [wire for wire, (_, ok) in zip(records, rows, strict=True) if ok]
    blocks = list(chunks(raw, cuts))
    if tail == "buffered":
        blocks[-1] += b"\xff"
    else:
        blocks.extend((b"", b""))
        if tail == "extra":
            blocks.append(b'"')

    def source():
        yield from blocks
        if tail == "failure":
            raise OSError("probe failed")
        if tail != "eof":
            pytest.fail("pulled beyond the first excess byte")

    def reader():
        return csv_reader.read(source(), max_rows=len(rows), chunk_bytes=window)

    if tail == "eof":
        report, output = reader().normalize(Stock, coerce=True)
        rejected = len(rows) - len(accepted)
        assert report.rows_examined == len(rows) and report.error_count == rejected
        assert output == (None if rejected else [{"units": 2, "cost": 1}] * len(rows))
        with reader().open_valid_csv(Stock, coerce=True) as stream:
            assert stream.read() == STOCK_HEADER + b"".join(accepted)
            assert stream.rows_skipped == rejected
            assert stream.report.rows_examined == len(rows)
        return

    error = lc.ProducerError if tail == "failure" else lc.LimitExceededError
    failures = [check_failed_filter(reader(), error, STOCK_HEADER + b"".join(accepted))]
    for method in ("validate", "normalize"):
        with pytest.raises(error) as caught:
            getattr(reader(), method)(Stock, coerce=True)
        failures.append(caught.value)
    for failure in failures:
        if tail == "failure":
            assert isinstance(failure.__cause__, OSError)
        else:
            assert failure.limit_name == "max_rows"


@given(
    names=st.lists(st.sampled_from(("left", "right", "z", "é", "a,b", 'a"b')), max_size=7),
    cap=st.sampled_from((0, 1, 3, 100)),
    cuts=CUTS,
)
@example(["right", "é", "right", "a,b", "é"], 100, [0, 50])
def test_header_failures_stop_before_data(names, cap, cuts):
    # An extra name guarantees bad metadata. Repeated occurrences must also
    # generate duplicates, independently of the limit on retained details.
    names = [*names, "extra"]
    expected = [("duplicate_field", None, name, i) for i, name in enumerate(names) if name in names[:i]]
    expected.extend(("missing_field", name, None, None) for name in ("left", "right") if name not in names)
    expected.extend(("extra_field", None, name, None) for name in sorted(set(names) - {"left", "right"}))

    def header_only():
        yield from chunks(record(names) + b"\r\n", cuts)
        pytest.fail("read past an invalid header")

    opts = lc.ValidationOptions(max_errors=cap, summarize=True)
    validation = csv_reader.read(header_only()).validate(Labels, options=opts)
    normalization, output = csv_reader.read(header_only()).normalize(Labels, options=opts)
    assert output is None
    with csv_reader.read(header_only()).open_valid_csv(Labels, options=opts) as stream:
        with pytest.raises(lc.SchemaMismatchError) as caught:
            stream.read(1)
        assert stream.report is stream.rows_skipped is None
    indices = {"left": 0, "right": 1, None: None}
    for report in (validation, normalization, caught.value.report):
        assert (report.status, report.stage, report.rows_examined) == ("invalid", "metadata", 0)
        assert report.error_count == len(expected) and report.truncated == (len(expected) > cap)
        assert [(e.code, e.field, e.source_name, e.source_index) for e in report.errors] == expected[:cap]
        check_summary(report, [(indices[field], code) for code, field, _, _ in expected])


@given(
    mode=st.sampled_from(("validate", "normalize", "filter", "cancel")),
    window=WINDOW,
    cap=st.integers(0, 10),
    summarize=st.booleans(),
)
@example("cancel", 1, 0, True)
def test_workspace_rejection_preserves_single_pass(mode, window, cap, summarize):
    events = []

    def blocks():
        yield STOCK_HEADER
        events.append("data")
        yield b"ignored,-1,2\n"

    class Once(csv_reader.Reader):
        settings = csv_reader.Settings(chunk_bytes=window, max_fields=3, max_record_bytes=64)

        @contextmanager
        def open_source(self):
            events.append("open")
            try:
                yield blocks()
            finally:
                events.append("close")

    reader = Once()
    operation = "filter" if mode == "cancel" else mode
    options = lc.ValidationOptions(max_errors=cap, summarize=summarize)
    estimate = reader.estimate_workspace(Stock, operation=operation, coerce=True, options=options)
    required = estimate.required_bytes
    run = reader.open_valid_csv if operation == "filter" else getattr(reader, operation)
    with pytest.raises(lc.MemoryBudgetError):
        run(Stock, coerce=True, options=replace(options, max_workspace_bytes=required - 1))
    assert not events and not reader.exhausted

    result = run(Stock, coerce=True, options=replace(options, max_workspace_bytes=required))
    if operation == "filter":
        with result as stream:
            if mode == "cancel":
                assert stream.read(1) == STOCK_HEADER[:1]
            else:
                assert stream.read() == STOCK_HEADER + b"ignored,-1,2\n"
        report = stream.report
    elif operation == "normalize":
        report, rows = result
        assert rows == [{"units": 2, "cost": -1}]
    else:
        report = result
    assert reader.exhausted and not reader.is_open
    if mode == "cancel":
        assert events == ["open", "close"]
        assert report is stream.rows_skipped is None
    else:
        assert events == ["open", "data", "close"]
        assert report.valid and report.workspace.managed_bytes == required
