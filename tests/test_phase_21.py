"""Installed CSV reader. Expected framing is independent of the native scanner."""
import csv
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
