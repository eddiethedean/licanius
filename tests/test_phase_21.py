"""Installed CSV reader. Expected framing is independent of the native scanner."""
import csv
import math
from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO, StringIO
from typing import Annotated

import pytest
import licanius as lc

pytest.importorskip("licanius_csv")


class Order(lc.ValidationModel):
    order_id: int
    quantity: Annotated[int, lc.Ge(1)]
    price_cents: Annotated[int, lc.Ge(0)]


class Text(lc.csv.Model):
    x: str | None


class Pair(lc.ValidationModel):
    a: str
    b: str


HEADER = b"order_id,quantity,price_cents\r\n"
DATA = HEADER + b'1,"2",100\r\n2,0,-1\r\n3,1,0\r\n4,0,25'
ACCEPTED = HEADER + b'1,"2",100\r\n3,1,0\r\n'


def splits(data):
    for i in range(len(data) + 1):
        yield iter((data[:i], b"", data[i:]))


@pytest.mark.parametrize("cap", [0, 1, 3, 100])
def test_orders(cap, tmp_path):
    plan = lc.load_contract(lc.export_contract(Order.compile()))
    opts = lc.ValidationOptions(max_errors=cap, summarize=True)
    path = tmp_path / "orders.csv"
    path.write_bytes(DATA)
    control = csv.DictReader(StringIO(DATA.decode(), newline=""), strict=True)
    expected = lc.records.read(control).validate(Order, coerce=True, options=opts)
    for source in (path, DATA):
        reader = lc.csv.read(source, chunk_bytes=1)
        assert reader.validate(plan).error_count == 12
        report, output = reader.normalize(plan, coerce=True, options=opts)
        assert output is None
        assert report.error_count == expected.error_count == 3
        assert report.failure_summary == expected.failure_summary
        assert report.errors == expected.errors
    for chunks in splits(DATA):
        with lc.csv.read(chunks).open_valid_csv(plan, coerce=True, options=opts) as stream:
            assert stream.read(0) == b"" and stream.report is stream.rows_skipped is None
            buf = bytearray(1)
            assert stream.readinto(buf) == 1
            assert buf + b"".join(iter(lambda: stream.read(1), b"")) == ACCEPTED
        assert stream.rows_skipped == 2
        assert stream.report.errors == expected.errors
        assert stream.report.rows_examined == 4 and stream.report.error_count == 3
        assert stream.report.truncated == (cap < 3)
        assert stream.report.failure_summary == expected.failure_summary
    assert lc.csv.read(ACCEPTED).normalize(plan, coerce=True)[1] == [
        dict(order_id=1, quantity=2, price_cents=100), dict(order_id=3, quantity=1, price_cents=0),
    ]


def test_oracle_and_protected_nulls():
    data = 'a;b\r\né;"a;\r\nb"\n"foo""bar";\r\n;\nx;y'.encode()
    expected = list(csv.DictReader(StringIO(data.decode(), newline=""), delimiter=";", strict=True))
    for chunks in splits(data):
        assert lc.csv.read(chunks, delimiter=";").normalize(Pair)[1] == expected
    data = b'x\nN\nA\nNA\n"NA"\n\n""\n NA \n'
    report, rows = lc.csv.read(data, null_tokens=("NA", "")).normalize(Text)
    assert report.valid
    assert [row["x"] for row in rows] == ["N", "A", None, "NA", None, "", " NA "]


@pytest.mark.parametrize(("data", "offset"), [
    (b"", 0), (b"\xef\xbb\xbfx\n", 0), (b'x\na"b\n', 3), (b'x\n"a"b', 5), (b'x\n"a', 4),
    (b"x\r", 1), (b"x\nabc\rx", 5), (b"x\n\xc2", 2), (b"x\n\xed\xa0\x80", 2), (b"x\n\xff", 2),
])
def test_document_failures(data, offset):
    for chunks in splits(data):
        with pytest.raises(lc.CsvDocumentError) as exc:
            lc.csv.read(chunks).normalize(Text)
        assert exc.value.byte_offset == offset


def test_filter_errors_and_partial_consumption():
    class Y(lc.ValidationModel, extra="ignore"):
        y: str

    for chunks in splits(b'x,y\na"b,ok\n'):
        with lc.csv.read(chunks).open_valid_csv(Y) as stream:
            assert stream.read(4) == b"x,y\n"
            with pytest.raises(lc.CsvDocumentError) as exc:
                stream.read()
            assert exc.value.byte_offset == 5
            assert stream.report is stream.rows_skipped is None
    with lc.csv.read([ACCEPTED, b'4,"unfinished']).open_valid_csv(Order, coerce=True) as stream:
        assert b"".join(stream.read(1) for _ in ACCEPTED) == ACCEPTED
        with pytest.raises(lc.CsvDocumentError):
            stream.read()
        assert stream.report is stream.rows_skipped is None
    with lc.csv.read(DATA).open_valid_csv(Order) as stream:
        assert stream.read(1) == b"o"
    assert stream.report is stream.rows_skipped is None


@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_supplied_header_is_bound_before_acquisition(operation):
    from contextlib import contextmanager

    opens = []

    class Reader(lc.csv.Reader):
        def __init__(self, names):
            self.settings = lc.csv.Settings(header=names)

        @contextmanager
        def open_source(self):
            opens.append(True)
            yield b"second,first\n"

    reader = Reader(("a", "a"))
    assert reader.check_support(Pair, operation=operation).supported
    assert reader.estimate_workspace(Pair, operation=operation).required_bytes
    result = getattr(reader, operation)(Pair)
    report, output = result if operation == "normalize" else (result, None)
    assert output is None
    assert (report.operation, report.stage, report.rows_examined) == (operation, "metadata", 0)
    assert [error.code for error in report.errors] == ["duplicate_field", "missing_field"]
    assert not opens and not reader.exhausted

    valid = Reader(("b", "a"))
    report, rows = valid.normalize(Pair)
    assert report.valid and rows == [{"a": "first", "b": "second"}]
    assert opens == [True]


@pytest.mark.parametrize("cap", [0, 1])
def test_header_summary_orders_unbound_codes_after_fields(cap):
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    for model, source, bound in (
        (Text, b"x,x,z\n", []),
        (Pair, b"a,a,a,z,y\n", [("b", "missing_field", 1)]),
    ):
        report = lc.csv.read(source).validate(model, options=options)
        n = 1 if model is Text else 2
        assert report.error_count == 2 * n + len(bound)
        assert [(e.code, e.source_index) for e in report.errors] == [("duplicate_field", 1)][:cap]
        assert [(g.field, g.code, g.count) for g in report.failure_summary] == [
            *bound, (None, "duplicate_field", n), (None, "extra_field", n),
        ]


def test_header_and_arity():
    source = b'a,"a",z\n"bad'
    report = lc.csv.read(source).validate(Pair, options=lc.ValidationOptions(summarize=True))
    assert report.stage == "metadata" and report.rows_examined == 0
    assert [(e.field, e.code) for e in report.errors] == [
        (None, "duplicate_field"), ("b", "missing_field"), (None, "extra_field"),
    ]
    with pytest.raises(lc.SchemaMismatchError):
        lc.csv.read(source).open_valid_csv(Pair).read()
    report = lc.csv.read(b"b,a\nx\na,b,c,d").validate(Pair)
    assert [(e.row, e.field, e.code) for e in report.errors] == [
        (0, "a", "missing_field"), (1, None, "extra_field"),
    ]
    assert lc.csv.read(b"", header=["a", "b"]).normalize(Pair)[1] == []
    assert lc.csv.read(b"x", max_rows=0).open_valid_csv(Text).read() == b"x"


def test_limits_and_probe():
    data = b'1,"x\ny"\r\n'
    for chunks in splits(data):
        reader = lc.csv.read(chunks, header=["a", "b"], max_fields=2, max_record_bytes=9, max_rows=1)
        assert reader.normalize(Pair)[1] == [{"a": "1", "b": "x\ny"}]
    for n, width, limit in [(1, 1, "max_record_bytes"), (8, 2, "max_record_bytes"), (9, 1, "max_fields")]:
        with pytest.raises(lc.LimitExceededError) as exc:
            lc.csv.read(data, header=["x"], max_fields=width, max_record_bytes=n).validate(Text)
        assert exc.value.limit_name == limit
    pulls = []

    def blocks():
        for block in [b"x\none\r", b"\n", b"", b'"', b"bad"]:
            pulls.append(block)
            yield block
        raise OSError

    with pytest.raises(lc.LimitExceededError, match="max_rows"):
        lc.csv.read(blocks(), max_rows=1).normalize(Text)
    assert pulls == [b"x\none\r", b"\n", b"", b'"']
    with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
        lc.csv.read(b"x\none\n").normalize(Text, max_output_bytes=100)


@pytest.mark.parametrize("value", ["x", "é"])
def test_logical_record_byte_limits_at_every_split(value):
    data = f'1,"{value}\ny"\r\n'.encode()
    size = 9 if value == "x" else 10
    for chunks in splits(data):
        reader = lc.csv.read(chunks, header=("a", "b"), max_fields=2, max_record_bytes=size)
        report, rows = reader.normalize(Pair)
        assert report.valid and rows == [{"a": "1", "b": value + "\ny"}]

    # The final LF counts toward the byte limit. At the comma the byte
    # limit wins a tie with the field limit, whichever chunk contains it.
    for names, limit, expected in (
        (("a", "b"), size - 1, "max_record_bytes"),
        (("x",), 1, "max_record_bytes"),
        (("x",), size, "max_fields"),
    ):
        for chunks in splits(data):
            reader = lc.csv.read(chunks, header=names, max_fields=len(names), max_record_bytes=limit)
            with pytest.raises(lc.LimitExceededError) as caught:
                reader.validate(Pair if len(names) == 2 else Text)
            assert caught.value.limit_name == expected


def test_numeric_boundaries_and_atomic_late_failure():
    class Numbers(lc.ValidationModel):
        i: lc.Int64
        u: lc.UInt64
        f: lc.Float32
        d: lc.Float64
        b: bool

    good = b'i,u,f,d,b\n-9223372036854775808,"18446744073709551615",-0.0,-1e-999,TrUe\r\n'
    bad = b"-9223372036854775809,18446744073709551616,0.1,1e309,yes"
    reader = lc.csv.read(good, chunk_bytes=1)
    assert [e.code for e in reader.validate(Numbers).errors] == ["type_mismatch"] * 5
    report, rows = reader.normalize(Numbers, coerce=True)
    assert report.valid
    row, = rows
    assert list(row) == ["i", "u", "f", "d", "b"]
    assert [type(value) for value in row.values()] == [int, int, float, float, bool]
    assert tuple(row.values()) == (-(2**63), 2**64 - 1, 0.0, 0.0, True)
    assert math.copysign(1, row["f"]) == math.copysign(1, row["d"]) == -1

    reader = lc.csv.read(good + bad, chunk_bytes=1)
    report, rows = reader.normalize(Numbers, coerce=True)
    assert rows is None and report.rows_examined == 2 and report.error_count == 5
    assert [(e.row, e.field, e.code) for e in report.errors] == [
        (1, "i", "out_of_range"), (1, "u", "out_of_range"), (1, "f", "precision_loss"),
        (1, "d", "non_finite"), (1, "b", "invalid_token"),
    ]
    with reader.open_valid_csv(Numbers, coerce=True, options=lc.ValidationOptions(max_errors=0)) as stream:
        assert stream.read() == good
        assert stream.rows_skipped == 1 and stream.report.error_count == 5
        assert stream.report.truncated and not stream.report.errors


def test_preflight():
    def bomb():
        pytest.fail("unexpected acquisition")
        yield b""

    for opts in (dict(null_tokens="NA"), dict(header="x"), dict(delimiter="\n"),
                 dict(max_fields=1, header=["a", "b"]), dict(chunk_bytes=False), dict(max_rows=-1)):
        with pytest.raises(lc.InvalidOptionError):
            lc.csv.read(bomb(), **opts)
    reader = lc.csv.read(bomb())
    estimate = reader.estimate_workspace(Order, operation="filter")
    with pytest.raises(lc.MemoryBudgetError):
        reader.open_valid_csv(Order, options=lc.ValidationOptions(max_workspace_bytes=estimate.required_bytes - 1))
    model = Order.compile(dataset_rules=(lc.Monotonic("id", lc.FieldRef("order_id")),))
    reason = reader.check_support(model, operation="filter").reason
    assert reason.feature == "filter_dataset_rules"
    assert reader.estimate_workspace(model, operation="filter") == reason
    with pytest.raises(lc.UnsupportedOperationError) as exc:
        reader.open_valid_csv(model)
    assert exc.value.report.unsupported == reason
    opts = lc.ValidationOptions(max_workspace_bytes=estimate.required_bytes)
    with lc.csv.read(DATA).open_valid_csv(Order, options=opts) as stream:
        assert stream.read() == HEADER
        assert stream.report.workspace.managed_bytes == estimate.required_bytes


def test_alias_predicate_and_exact_output():
    class Range(lc.ValidationModel):
        low: Annotated[int, lc.Alias("L", accept=("l",))]
        high: int

    rule = lc.RowPredicate("range", lc.Compare(lc.FieldRef("low"), "<=", lc.FieldRef("high")))
    plan = Range.compile(predicates=(rule,))
    reader = lc.csv.read(b"high,l\n2,3\n3,1")
    assert reader.validate(plan, coerce=True).errors[0].rule_id == "range"
    data = reader.open_valid_csv(plan, coerce=True).read()
    assert lc.csv.read(data).normalize(plan, coerce=True, names="alias")[1] == [{"L": 1, "high": 3}]

    class Entry(lc.ValidationModel):
        issued: date
        posted: Annotated[datetime, lc.Timestamp("ns", timezone="UTC")]
        amount: Annotated[Decimal, lc.Decimal(precision=20, scale=2)]

    good = b"issued,posted,amount\n1969-12-31,1969-12-31T23:59:59.999999Z,90071992547409.93\n"
    bad = b"2025-02-29,1969-12-31T23:59:59.999999999Z,1.001"
    assert lc.csv.read(good).normalize(Entry, coerce=True)[1] == [
        dict(issued=date(1969, 12, 31), posted=datetime(1969, 12, 31, 23, 59, 59, 999999, timezone.utc),
             amount=Decimal("90071992547409.93")),
    ]
    report, rows = lc.csv.read(good + bad).normalize(Entry, coerce=True)
    assert rows is None
    assert [e.code for e in report.errors] == ["invalid_token", "precision_loss", "precision_loss"]


def test_embedded():
    class Container(lc.ValidationModel):
        values: list[int]

    reader = lc.csv.read(b'values\n"[1,2]"\nBAD\n', formats={"values": lc.json.JsonFormat()})
    report, rows = reader.normalize(Container)
    assert rows is None
    assert [(e.row, e.code) for e in report.errors] == [(1, "invalid_json")]
    with reader.open_valid_csv(Container) as stream:
        assert stream.read() == b'values\n"[1,2]"\n'
        assert stream.rows_skipped == 1


def test_one_pass_and_producer():
    def broken():
        yield b"x\none\n"
        raise OSError

    reader = lc.csv.read(broken())
    with reader.open_valid_csv(Text) as stream:
        assert stream.read(1) == b"x"
        with pytest.raises(lc.ReaderStateError):
            reader.validate(Text)
        with pytest.raises(lc.ProducerError):
            stream.read()
        assert stream.report is stream.rows_skipped is None


def test_pandas():
    pd = pytest.importorskip("pandas")
    for chunksize in (None, 1):
        with lc.csv.read(DATA).open_valid_csv(Order, coerce=True) as stream:
            frame = pd.read_csv(stream, engine="c", na_filter=False, chunksize=chunksize)
            if chunksize:
                frame = pd.concat(frame)
            pd.testing.assert_frame_equal(frame, pd.read_csv(BytesIO(ACCEPTED)))
            assert stream.rows_skipped == 2


def test_unknown_scratch_and_atomic_embedded_output():
    class Container(lc.ValidationModel):
        values: list[int]

    def reader(data):
        return lc.csv.read(data, formats={"values": lc.json.JsonFormat()})

    valid = b"values\n[1]\n"
    assert reader(valid).estimate_workspace(Container).estimate == "unknown"
    assert reader(valid).normalize(Container)[1] == [{"values": [1]}]
    with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
        reader(valid + b"[2]\n").normalize(Container, max_output_bytes=300)
    # After a rejected record no later row can consume the projection budget.
    report, rows = reader(b"values\nBAD\n[2]\n").normalize(Container, max_output_bytes=100)
    assert rows is None and report.error_count == 1


@pytest.mark.parametrize("operation", ["validate", "normalize", "filter"])
def test_embedded_budget_errors_include_csv_workspace(operation):
    class Container(lc.ValidationModel):
        values: list[int]

    def run(budget):
        reader = lc.csv.read(b"values\n[1]\n", formats={"values": lc.json.JsonFormat()})
        options = lc.ValidationOptions(max_workspace_bytes=budget)
        if operation == "filter":
            with reader.open_valid_csv(Container, options=options) as stream:
                assert stream.read() == b"values\n[1]\n"
                return stream.report
        result = getattr(reader, operation)(Container, options=options)
        return result[0] if operation == "normalize" else result

    required = run(64 * 1024 ** 2).workspace.managed_bytes
    assert run(required).valid
    with pytest.raises(lc.MemoryBudgetError) as caught:
        run(required - 1)
    assert (caught.value.required_bytes, caught.value.budget_bytes) == (required, required - 1)


def test_embedded_preflight_budget_error_includes_csv_workspace():
    class Container(lc.ValidationModel):
        values: list[int]

    reader = lc.csv.read(b"values\n", formats={"values": lc.json.JsonFormat()})
    csv_bytes = reader.validate(Container).workspace.managed_bytes
    with pytest.raises(lc.MemoryBudgetError) as caught:
        reader.validate(Container, options=lc.ValidationOptions(max_workspace_bytes=csv_bytes))
    assert caught.value.required_bytes > csv_bytes
    assert caught.value.budget_bytes == csv_bytes


def test_custom_csv_reader_inherits_standard_settings():
    from contextlib import contextmanager

    class Reader(lc.csv.Reader):
        @contextmanager
        def open_source(self):
            yield b"x\nok\n"

    reader = Reader()
    assert reader.settings is lc.csv.Reader.settings
    assert reader.validate(Text).valid
    assert reader.exhausted


def test_preflight_and_one_pass_state():
    class Binary(lc.ValidationModel):
        x: bytes

    data = BytesIO(b"x\nok\n")
    reader = lc.csv.read(data)
    assert reader.check_support(Binary).reason.feature == "csv_target"
    assert reader.validate(Binary).status == "unsupported"
    assert data.tell() == 0
    with reader.open_valid_csv(Text) as stream:
        assert stream.read() == b"x\nok\n"
    with pytest.raises(lc.ReaderExhaustedError):
        reader.validate(Text)
    assert not data.closed
    assert lc.csv.read(b"ok", header=["x"]).check_support(Text, operation="filter").reason.feature == "filter_header"
    assert lc.records.read([]).check_support(Text, operation="filter").reason.feature == "filter_unavailable"


def test_owned_file_probe_and_early_close(monkeypatch):
    import licanius_api.csv as adapter

    sizes = []
    handles = []

    class Source(BytesIO):
        def read(self, n=-1):
            sizes.append(n)
            return super().read(n)

    def acquire(*args, **kwargs):
        source = Source(b"x\none\n")
        handles.append(source)
        return source

    monkeypatch.setattr(adapter, "open", acquire, raising=False)
    reader = lc.csv.read("fixture.csv", max_rows=1, chunk_bytes=6)
    assert reader.validate(Text).valid
    assert sizes == [6, 1] and handles[0].closed
    with reader.open_valid_csv(Text) as stream:
        assert stream.read(1) == b"x"
    assert sizes == [6, 1, 6] and handles[1].closed


@pytest.mark.parametrize("nullable", [False, True])
def test_predicate_null_parity_with_records(nullable):
    class Bounds(lc.ValidationModel):
        a: int | None if nullable else int
        b: int

    rule = lc.RowPredicate("ordered", lc.Compare(lc.FieldRef("a"), "<=", lc.FieldRef("b")), on_null="fail")
    plan = Bounds.compile(predicates=(rule,))
    opts = lc.ValidationOptions(max_errors=1, summarize=True)
    control = lc.records.read([{"a": None, "b": 2}]).validate(plan, options=opts)
    reader = lc.csv.read(b"a,b\nNA,2\n", null_tokens=["NA"])
    with reader.open_valid_csv(plan, coerce=True, options=opts) as stream:
        assert stream.read() == b"a,b\n"
        assert stream.rows_skipped == 1
        report = stream.report
    assert report.error_count == 1 and not report.truncated
    assert report.errors[0].code == ("predicate_null" if nullable else "null_not_allowed")
    assert report.errors == control.errors
    assert report.failure_summary == control.failure_summary


@pytest.mark.parametrize("operation", ["validate", "filter"])
def test_multiple_file_windows_at_exact_budget(tmp_path, operation):
    import tracemalloc

    size = 4 * 1024**2
    path = tmp_path / "windows.csv"
    rows = (3 if operation == "filter" else 1) * size // 4 + 2
    path.write_bytes(b"x\n" + b"abc\n" * rows)
    reader = lc.csv.read(path, chunk_bytes=size, max_record_bytes=4, max_fields=1)
    required = reader.estimate_workspace(Text, operation=operation).required_bytes
    run = reader.open_valid_csv if operation == "filter" else reader.validate
    with pytest.raises(lc.MemoryBudgetError):
        run(Text, options=lc.ValidationOptions(max_workspace_bytes=required - 1))

    # Exclude the consumer buffer. Python owns one input window plus at
    # most one forwarded window. The native forwarding vector is separate.
    target = bytearray(size) if operation == "filter" else None
    tracing = tracemalloc.is_tracing()
    if not tracing:
        tracemalloc.start()
    try:
        options = lc.ValidationOptions(max_workspace_bytes=required)
        if target is None:
            report = reader.validate(Text, options=options)
        else:
            with reader.open_valid_csv(Text, options=options) as stream:
                total = 0
                while n := stream.readinto(target):
                    total += n
                assert total == 2 + 4 * rows
                report = stream.report
        if not tracing:
            windows = 1 if target is None else 2
            assert tracemalloc.get_traced_memory()[1] < windows * size + size // 2
    finally:
        if not tracing:
            tracemalloc.stop()
    assert report.valid and report.rows_examined == rows
    assert report.workspace.managed_bytes == required


@pytest.mark.parametrize("operation", [
    "validate", "normalize", "open_valid_csv", "open_invalid_csv", "open_valid_rows",
    "open_invalid_rows", "open_csv_events", "open_valid_batches", "open_rows", "preview",
])
@pytest.mark.parametrize("suffix,code,offset", [
    (b'bad"quote\n', "unexpected_quote", 8),
    (b'"bad', "unclosed_quote", 9),
])
def test_document_error_survives_iterator_close_failure(operation, suffix, code, offset):
    calls = []
    cleanup = OSError("close failed")

    class Source:
        def __iter__(self):
            return self

        def __next__(self):
            calls.append("pull")
            if len(calls) == 1:
                return b"x\nok\n" + suffix
            raise StopIteration

        def close(self):
            calls.append("close")
            raise cleanup

    source = Source()
    reader = lc.csv.read(source)
    with pytest.raises(lc.CsvDocumentError) as caught:
        if operation == "preview":
            lc.csv.preview(source, rows=5)
        elif operation in ("validate", "normalize"):
            getattr(reader, operation)(Text)
        else:
            kwargs = {"batch_rows": 1} if operation == "open_valid_batches" else {}
            stream = lc.csv.open_rows(source) if operation == "open_rows" else getattr(reader, operation)(Text, **kwargs)
            with stream:
                list(stream)
    assert (caught.value.code, caught.value.byte_offset) == (code, offset)
    assert caught.value.__cause__.__cause__ is cleanup
    assert calls == ["pull"] * (2 if code == "unclosed_quote" else 1) + ["close"]
    assert not reader.is_open
    if operation.startswith("open_") and operation != "open_rows":
        assert stream.report is stream.rows_skipped is None


@pytest.mark.parametrize("managed", [False, True])
def test_document_error_survives_source_manager_failure(managed):
    from contextlib import contextmanager, nullcontext

    exits = []
    cleanup = OSError("close failed")

    class Reader(lc.csv.Reader):
        @contextmanager
        def open_source(self):
            try:
                yield b'x\nok\nbad"quote'
            except lc.CsvDocumentError as error:
                exits.append(error)
                raise cleanup

    reader = Reader()
    with pytest.raises(lc.CsvDocumentError) as caught:
        with reader if managed else nullcontext():
            reader.validate(Text)
    assert exits == [caught.value] and caught.value.byte_offset == 8
    assert caught.value.__cause__ is cleanup
    assert not reader.is_open


@pytest.mark.parametrize("embedded", [False, True])
@pytest.mark.parametrize("cleanup_failure,suffix", [
    (False, b'"unfinished'), (True, b""), (True, b'"unfinished'), (True, b'bad"quote'),
])
def test_retained_exception_releases_provisional_rows(embedded, cleanup_failure, suffix, monkeypatch):
    import tracemalloc
    import licanius_api.csv as adapter

    class Nested(lc.ValidationModel):
        x: list[str]

    class Source(BytesIO):
        def close(self):
            super().close()
            if cleanup_failure:
                raise OSError("close failed")

    row = b"a" * (16 * 1024)
    if embedded:
        row = b'"[""' + row + b'""]"'
    data = b"x\n" + (row + b"\n") * 64 + suffix
    monkeypatch.setattr(adapter, "open", lambda *args, **kwargs: Source(data), raising=False)
    model = Nested if embedded else Text
    settings = {"formats": {"x": lc.json.JsonFormat()}} if embedded else {}
    assert lc.csv.read(b"x\n" + row, **settings).normalize(model)[0].valid
    reader = lc.csv.read("input.csv", **settings)
    expected = lc.CsvDocumentError if suffix else lc.ProducerError

    tracing = tracemalloc.is_tracing()
    if not tracing:
        tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        with pytest.raises(expected) as caught:
            reader.normalize(model)
        # Retain the complete traceback. A leaked list would keep at least
        # one MiB of decoded text alive, independently of dictionary overhead.
        assert caught.value.__traceback__ is not None
        assert tracemalloc.get_traced_memory()[0] - before < 512 * 1024
    finally:
        if not tracing:
            tracemalloc.stop()


@pytest.mark.parametrize("interval", [lc.YearMonthInterval, lc.DayTimeInterval, lc.MonthDayNanoInterval])
def test_interval_unsupported_before_acquisition(interval):
    class Interval(lc.ValidationModel):
        value: interval

    def bomb():
        pytest.fail("unsupported interval acquired input")
        yield b""

    reader = lc.csv.read(bomb())
    reason = reader.check_support(Interval).reason
    assert reason.feature == "csv_target" and reason.path == ("value",)
    assert reader.estimate_workspace(Interval) == reason
    assert reader.validate(Interval).unsupported == reason
    report, rows = reader.normalize(Interval)
    assert rows is None and report.unsupported == reader.check_support(Interval, operation="normalize").reason
    with pytest.raises(lc.UnsupportedOperationError) as exc:
        reader.open_valid_csv(Interval)
    assert exc.value.report.unsupported == reason


@pytest.mark.parametrize("collection", [False, True])
def test_unsupported_nested_leaf_path(collection):
    class Child(lc.ValidationModel):
        a: int
        b: Annotated[bytes, lc.Alias("binary")]

    class Container(lc.ValidationModel):
        v: list[Child] if collection else Child
        after: int

    reader = lc.csv.read(b"v,after\n", formats={"v": lc.json.JsonFormat()})
    for plan in (Container, lc.load_contract(lc.export_contract(Container.compile()))):
        for operation in ("validate", "normalize", "filter"):
            reason = reader.check_support(plan, operation=operation).reason
            assert reason.feature == "csv_target" and reason.path == ("v", "b")
            assert reader.estimate_workspace(plan, operation=operation) == reason
        assert reader.validate(plan).unsupported.path == ("v", "b")


def test_unsupported_path_is_bounded():
    name = "x" * 1000
    model = lc.compile_schema((lc.RuntimeField(name, lc.Binary()),))
    assert lc.csv.read(b"").check_support(model).reason.path == ("x" * 249,)


@pytest.mark.parametrize("window", [1, 4, 65536])
@pytest.mark.parametrize(("suffix", "options", "failure"), [
    (b'c"\n', {}, lc.CsvDocumentError),
    (b'c"', {}, lc.CsvDocumentError),
    (b"c\n", {"max_rows": 2}, lc.LimitExceededError),
])
def test_filter_drains_prefix_before_same_window_failure(window, suffix, options, failure):
    prefix = b"x\na\nb\n"

    def one_chunk():
        yield prefix + suffix
        pytest.fail("source pulled after a decisive error")

    for source in (prefix + suffix, one_chunk()):
        reader = lc.csv.read(source, chunk_bytes=window, **options)
        with reader.open_valid_csv(Text) as stream:
            output = bytearray()
            with pytest.raises(failure) as caught:
                while block := stream.read(65536):
                    output.extend(block)
            assert output == prefix
            if failure is lc.CsvDocumentError:
                assert caught.value.byte_offset == 7
            else:
                assert caught.value.limit_name == "max_rows"
            assert stream.report is stream.rows_skipped is None


def test_automatic_filter_source_sees_completion_failure_or_cancellation():
    from contextlib import contextmanager

    exits = []

    class Reader(lc.csv.CsvReader):
        def __init__(self, data):
            self.settings = lc.csv.CsvSettings()
            self.data = data

        @contextmanager
        def open_source(self):
            try:
                yield self.data
            except BaseException as exc:
                exits.append(exc)
                raise
            else:
                exits.append(None)

    reader = Reader(b"x\nok\n")
    with reader.open_valid_csv(Text) as stream:
        assert stream.read() == b"x\nok\n"
    assert exits == [None]
    assert not reader.is_open

    reader = Reader(b'x\nok\n"bad')
    with reader.open_valid_csv(Text) as stream:
        with pytest.raises(lc.CsvDocumentError) as caught:
            stream.read()
    assert exits == [None, caught.value]
    assert not reader.is_open

    reader = Reader(b"x\nok\n")
    with reader.open_valid_csv(Text) as stream:
        assert stream.read(1) == b"x"
        assert len(exits) == 2
    assert len(exits) == 3 and isinstance(exits[-1], GeneratorExit)
    assert stream.report is stream.rows_skipped is None
    assert not reader.is_open

    reader = Reader(b'x\nok\nbad"quote\n')
    with reader.open_valid_rows(Text) as rows:
        assert next(rows) == {"x": "ok"}
        with pytest.raises(lc.CsvDocumentError) as caught:
            next(rows)
        assert exits[-1] is caught.value
        assert rows.report is None
        assert next(rows, None) is None
    assert len(exits) == 4 and not reader.is_open

    reader = Reader(b"x\none\ntwo\n")
    with reader.open_valid_rows(Text) as rows:
        assert next(rows) == {"x": "one"}
        rows.close()
        assert next(rows, None) is None
    assert len(exits) == 5 and isinstance(exits[-1], GeneratorExit)
    assert rows.report is None and not reader.is_open


def test_dialect_and_original_bytes_across_windows():
    from codecs import BOM_UTF8

    opts = dict(allow_utf8_bom=True, allow_bare_cr=True, skipinitialspace=True,
                quotechar="'", escapechar="\\", doublequote=False, skip_blank_lines=True)
    header = BOM_UTF8 + b"'a', b\r"
    good = "  'd\\'été',x\\,y\r\n'one\ntwo',\\東京\n".encode()
    data = header + b"\r\n" + good + b"bad\r"
    expected = [{"a": "d'été", "b": "x,y"}, {"a": "one\ntwo", "b": "東京"}]
    for parts in splits(data):
        with lc.csv.read(parts, **opts).open_valid_csv(Pair) as stream:
            assert stream.read() == header + good
            assert stream.blank_rows_skipped == stream.rows_skipped == 1
            assert stream.report.rows_examined == 4
            assert stream.report.errors[0].row == 3
    for parts in splits(header + good):
        assert lc.csv.read(parts, **opts).normalize(Pair)[1] == expected
    raw = b"x\none\\\r\ntwo\n\"q\"\n"
    for parts in splits(raw):
        assert lc.csv.read(parts, quotechar=None, escapechar="\\").normalize(Text)[1] == [
            {"x": "one\r\ntwo"}, {"x": '"q"'}]
    assert lc.csv.read(b"x\n NA\n 'NA'\n", quotechar="'", skipinitialspace=True,
                       null_tokens=("NA",)).normalize(Text)[1] == [{"x": None}, {"x": "NA"}]


@pytest.mark.parametrize("delimiter,quotechar", [("|", "'"), ('"', None)])
def test_custom_controls_between_plain_records(delimiter, quotechar):
    dialect = dict(delimiter=delimiter, quotechar=quotechar, escapechar="\\", doublequote=False)
    quoting = csv.QUOTE_NONE if quotechar is None else csv.QUOTE_MINIMAL
    wire = StringIO(newline="")
    csv.writer(wire, quoting=quoting, **dialect).writerows([
        ("a", "b"), ("plain", "one"), ('a"b', "it's"), ("x|y", "x\\y"),
        ("next", "two"), ("東京", "line\r\nbreak"), ("final", "three"),
    ])
    data = wire.getvalue().encode()
    wire.seek(0)
    expected = list(csv.DictReader(wire, strict=True, quoting=quoting, **dialect))
    for parts in splits(data):
        assert lc.csv.read(parts, **dialect).normalize(Pair)[1] == expected
    with lc.csv.read(data, **dialect).open_valid_csv(Pair) as stream:
        assert stream.read() == data


def test_dialect_rejections_and_boundaries():
    for kw in (dict(quotechar=","), dict(delimiter=None), dict(escapechar='"'), dict(escapechar="é"),
               dict(quotechar=""), dict(doublequote=1), dict(max_field_bytes=0),
               dict(skipinitialspace=True, delimiter=" ")):
        with pytest.raises(lc.InvalidOptionError):
            lc.csv.read(b"", **kw)
    for blob, offset in [(b"x\na\\", 3), (b'x\n"a""b"', 5), (b"x\n\\\xff", 3)]:
        for parts in splits(blob):
            with pytest.raises(lc.CsvDocumentError) as exc:
                lc.csv.read(parts, escapechar="\\", doublequote=False).validate(Text)
            assert exc.value.byte_offset == offset
    opts = dict(header=["x"], allow_utf8_bom=True, allow_bare_cr=True)
    bom = b"\xef\xbb\xbf"
    for parts in splits(bom):
        assert lc.csv.read(parts, max_rows=0, **opts).validate(Text).rows_examined == 0
    for parts in splits(bom + b"'x'\r"):
        assert lc.csv.read(parts, quotechar="'", max_record_bytes=7, max_field_bytes=3, **opts).validate(Text).valid
    for parts in splits(bom + b"'x'\r!"):
        with pytest.raises(lc.LimitExceededError, match="max_rows"):
            lc.csv.read(parts, max_record_bytes=7, max_rows=1, **opts).validate(Text)
    for capacity, name in [(5, "max_record_bytes"), (6, "max_field_bytes")]:
        with pytest.raises(lc.LimitExceededError, match=name):
            lc.csv.read(bom + b'"x"', max_field_bytes=2, max_record_bytes=capacity, **opts).validate(Text)


def test_typed_csv_delivery_and_file_ownership():
    class Upload:
        def __init__(self):
            self.source = BytesIO(DATA[len(HEADER):])
            self.reads = []

        def read(self, size):
            self.reads.append(size)
            return self.source.read(min(size, 3))

    handle = Upload()
    reader = lc.csv.read_file(handle, header=Order.compile().fields, chunk_bytes=5)
    assert reader.check_support(Order, operation="filter_rows", coerce=True).supported
    assert not reader.check_support(Order, operation="filter").supported
    required = reader.estimate_workspace(
        Order, operation="filter_rows", coerce=True, options=lc.ValidationOptions(max_errors=0, summarize=True),
    ).required_bytes
    with pytest.raises(lc.MemoryBudgetError):
        reader.open_valid_rows(Order, coerce=True, options=lc.ValidationOptions(
            max_errors=0, summarize=True, max_workspace_bytes=required - 1))
    assert not handle.reads
    opts = lc.ValidationOptions(max_workspace_bytes=required, max_errors=0, summarize=True)
    with reader.open_valid_rows(Order, coerce=True, options=opts) as rows:
        first = next(rows)
        assert rows.report is None and handle.source.tell() < len(DATA) - len(HEADER)
        assert [r["order_id"] for r in rows] == [3]
    assert first == {"order_id": 1, "quantity": 2, "price_cents": 100}
    assert rows.report.error_count == 3 and rows.report.errors == ()
    assert rows.rows_skipped == 2 and rows.blank_rows_skipped == 0
    assert rows.report.rows_examined == 4 and rows.report.workspace.managed_bytes == required
    assert max(handle.reads) == 5 and not handle.source.closed
    with pytest.raises(lc.ReaderExhaustedError):
        reader.validate(Order)
    with pytest.raises(lc.UnsupportedInputError):
        lc.csv.read_file(StringIO("x\n1")).validate(Text)
    with pytest.raises(lc.SchemaMismatchError):
        lc.csv.read_file(handle, header=["wrong"]).open_valid_rows(Text)


@pytest.mark.parametrize("supplied", [False, True])
def test_typed_window_stops_before_next_row_and_preserves_offsets(supplied):
    events = []

    def chunks():
        events.append("first")
        yield (b"" if supplied else b"x\n") + b"one\ntwo\r\n"
        events.append("second")
        yield b'"three"\nfour\nbad"quote\n'

    def stream():
        return lc.csv.read(chunks(), header=["x"] if supplied else True).open_valid_rows(Text)

    with stream() as rows:
        first = next(rows)
        assert next(rows) == {"x": "two"}
        assert events == ["first"]
    assert rows.report is None and events == ["first"]
    assert first == {"x": "one"}

    with stream() as rows:
        assert [next(rows)["x"] for _ in range(4)] == ["one", "two", "three", "four"]
        with pytest.raises(lc.CsvDocumentError) as caught:
            next(rows)
        assert caught.value.byte_offset == len(b'one\ntwo\r\n"three"\nfour\nbad') + (0 if supplied else 2)
    assert rows.report is rows.rows_skipped is None


@pytest.mark.parametrize("window", [1, 31, 65536])
def test_typed_wide_rows_are_independent_and_charged_before_delivery(window):
    class Mixed(lc.ValidationModel):
        ident: Annotated[lc.UInt64, lc.Alias("id")]
        qty: lc.UInt8
        price: float
        paid: bool
        memo: str
        note: str | None

    data = ('qty,id,price,paid,memo,note\r\n'
            '\v1\v,18446744073709551615,-0.0,TRUE,plain,NA\r\n'
            '2,7,1.01,0,"東京,\r\nx","NA"\n'
            '3,8,1.02,false,final,NA').encode()
    expected = {"id": 2**64 - 1, "qty": 1, "price": -0.0, "paid": True, "memo": "plain", "note": None}
    base = 64 + sum(48 + len(k.encode()) for k in expected)
    limit = base + 5 * 32 + 64 + len(b"plain")
    reader = lc.csv.read(data, null_tokens=("NA",), chunk_bytes=window)
    required = reader.estimate_workspace(Mixed, operation="filter_rows", coerce=True).required_bytes
    with pytest.raises(lc.MemoryBudgetError):
        reader.open_valid_rows(Mixed, coerce=True, options=lc.ValidationOptions(max_workspace_bytes=required - 1))
    opts = lc.ValidationOptions(max_workspace_bytes=required)
    with reader.open_valid_rows(Mixed, coerce=True, names="alias", options=opts) as rows:
        assert isinstance(rows, lc.csv.ValidRows) and iter(rows) is rows
        first = next(rows)
        assert first == expected and list(first) == list(expected)
        assert math.copysign(1, first["price"]) == -1
        first.clear()
        second, third = rows
        assert second["memo"] == "東京,\r\nx" and second["note"] == "NA"
        assert third["memo"] == "final" and third["note"] is None
        assert list(second) == list(third) == list(expected)
        assert rows.report.workspace.managed_bytes == required
    with reader.open_valid_rows(Mixed, coerce=True, names="alias", max_row_output_bytes=limit) as rows:
        first = next(rows)
        with pytest.raises(lc.LimitExceededError, match="max_row_output_bytes"):
            next(rows)
        assert rows.report is None and first == expected


def test_typed_csv_per_row_budget_and_late_failure():
    class Number(lc.ValidationModel):
        x: Annotated[int, lc.Ge(1)]

    data = b"x\n1\n\n0\n2\n"
    for parts in splits(data):
        with lc.csv.read(parts, skip_blank_lines=True).open_valid_rows(
            Number, coerce=True, max_row_output_bytes=145
        ) as rows:
            assert list(rows) == [{"x": 1}, {"x": 2}]
            assert rows.report.rows_examined == 4 and rows.report.errors[0].row == 2
            assert rows.rows_skipped == rows.blank_rows_skipped == 1
    with pytest.raises(lc.LimitExceededError, match="max_row_output_bytes"):
        with lc.csv.read(data).open_valid_rows(Number, coerce=True, max_row_output_bytes=144) as rows:
            next(rows)
    assert rows.report is None
    with lc.csv.read(data + b'"bad').open_valid_rows(Number, coerce=True) as rows:
        assert next(rows)["x"] == 1 and next(rows)["x"] == 2
        with pytest.raises(lc.CsvDocumentError):
            next(rows)
    assert rows.report is rows.rows_skipped is None
    with lc.csv.read(data).open_valid_rows(Number, coerce=True) as rows:
        assert next(rows)["x"] == 1
    assert rows.report is rows.rows_skipped is None


def test_typed_csv_embedded_after_invalid_and_blank():
    class Container(lc.ValidationModel):
        values: Annotated[list[int], lc.Alias("items")]

    reader = lc.csv.read(b"items\n[1]\n\nBAD\n[2]\n", skip_blank_lines=True, formats={"values": lc.json.JsonFormat()})
    with reader.open_valid_rows(Container, names="alias", max_row_output_bytes=300) as rows:
        assert list(rows) == [{"items": [1]}, {"items": [2]}]
    assert rows.report.rows_examined == 4 and rows.report.errors[0].row == 2
    assert rows.blank_rows_skipped == rows.rows_skipped == 1
    assert reader.normalize(Container)[1] is None


def test_typed_embedded_output_charged_only_on_delivery():
    class Container(lc.ValidationModel):
        x: list[int]

    def scan(data):
        return lc.csv.read(data, formats={"x": lc.json.JsonFormat()}).open_valid_rows(
            Container, max_row_output_bytes=0)

    with scan(b"x\nbad\n") as rows:
        assert list(rows) == [] and rows.rows_skipped == 1
    with scan(b"x\n[1]\n") as rows:
        with pytest.raises(lc.LimitExceededError, match="max_row_output_bytes"):
            next(rows)
        assert rows.report is None


def test_field_ceiling_in_headers_and_ignored_columns():
    class Keep(lc.ValidationModel, extra="ignore"):
        x: str

    for data in (b"x,long\n1,y\n", b"x,z\n1, abc", b"x,z\n1,'ab'", b"x,z\n1,a\\,b"):
        for parts in splits(data):
            with pytest.raises(lc.LimitExceededError, match="max_field_bytes"):
                lc.csv.read(parts, quotechar="'", escapechar="\\", skipinitialspace=True,
                            max_field_bytes=3).validate(Keep)


def test_borrowed_binary_probe_failure_and_oversized_block():
    class Source:
        def __init__(self):
            self.sizes = []

        def read(self, size):
            self.sizes.append(size)
            if len(self.sizes) == 1:
                return b"x\n1\n"
            raise OSError("probe")

    upload = Source()
    with lc.csv.read_file(upload, chunk_bytes=4, max_rows=1).open_valid_rows(Text) as rows:
        assert next(rows) == {"x": "1"}
        with pytest.raises(lc.ProducerError):
            next(rows)
        assert rows.report is rows.blank_rows_skipped is None
    assert upload.sizes == [4, 1]
    with pytest.raises(lc.UnsupportedInputError):
        lc.csv.read_file(Source(), chunk_bytes=3).validate(Text)
