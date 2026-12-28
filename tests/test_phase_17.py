"""Independent physical buffers and public installed-binding checks for 17A/C."""

from hashlib import sha256
import json
from pathlib import Path
import struct
from typing import Annotated

import pytest

import licanius as lc
import licanius.arrow as arrow

pa = pytest.importorskip("pyarrow")
ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "docs/phases/fixtures/0.16.0-order.contract.json"
IDS = ["123456789012", "1234567890123", "9007199254740993", "0", "18446744073709551616", "bad"]


class Order(lc.ValidationModel):
    order_id: Annotated[lc.UInt64, lc.Ge(1)]


def plan(annotation):
    return type("Model", (arrow.Model,), {"__annotations__": {"x": annotation}}).compile()


def batch(values):
    return pa.record_batch([values], names=["x"])


def findings(report):
    return [(issue.row, issue.code) for issue in report.errors]


def views(kind, slots, *buffers, bitmap=None):
    raw = b"".join(slots)
    assert len(raw) == len(slots) * 16
    return pa.Array.from_buffers(kind, len(slots), [
        None if bitmap is None else pa.py_buffer(bytes([bitmap])),
        pa.py_buffer(raw), *map(pa.py_buffer, buffers),
    ])


def inline(data):
    return struct.pack("<i12s", len(data), data)


def ref(data, index=0, offset=0):
    return struct.pack("<i4sii", len(data), data[:4], index, offset)


def test_frozen_order():
    raw = REFERENCE.read_bytes()
    assert sha256(raw).hexdigest() == "362a8f35f1ecc0ac388fefc1885ab835669cab10f24f890b87439cd68ff7d8ea"
    assert raw == lc.export_contract(lc.load_contract(raw)) == lc.export_contract(Order.compile())


@pytest.mark.parametrize("layout,kind", [
    (lc.Utf8, pa.string()), (arrow.LargeUtf8, pa.large_string()), (arrow.Utf8View, pa.string_view()),
])
def test_order(layout, kind):
    values = pa.array(IDS, kind)
    if layout is arrow.Utf8View:
        assert values.buffers()[1].to_pybytes()[:32] == inline(IDS[0].encode()) + ref(IDS[1].encode())
    data = pa.record_batch({"order_id": values})
    first, empty, last = data.slice(0, 3), data.slice(0, 0), data.slice(3)

    def read(*batches, limit=3):
        return arrow.read(pa.RecordBatchReader.from_batches(data.schema, batches), text_sources={"order_id": layout}, max_batches=limit)

    class Text(arrow.Model):
        order_id: Annotated[layout, lc.MinLength(12)]

    text = read(first, empty, last).validate(Text)
    assert text.rows_examined == 6 and findings(text) == [(3, "min_length"), (5, "min_length")]
    assert read(empty).validate(Text).stage == "data"

    for schema in [Order.compile(), lc.load_contract(REFERENCE.read_bytes())]:
        mismatch = read(data).validate(schema)
        assert mismatch.rows_examined == 0 and findings(mismatch) == [(None, "physical_type")]
        assert read(data).check_schema(schema, data.schema, coerce=True).valid
        assert read(first).validate(schema, coerce=True).valid
        report, out = read(first).normalize(schema, coerce=True, max_output_bytes=224)
        assert report.valid and out.column(0).to_pylist() == list(map(int, IDS[:3]))
        assert arrow.read(out).validate(schema).valid
        with pytest.raises(lc.LimitExceededError):
            read(first).normalize(schema, coerce=True, max_output_bytes=223)
        expected = [(3, "lower_bound"), (4, "out_of_range"), (5, "invalid_token")]
        for batches in [(first, last), (first, empty, last)]:
            for cap in [0, 1, 2, 3, 4, 100]:
                options = lc.ValidationOptions(max_errors=cap, summarize=True)
                result = read(*batches).validate(schema, coerce=True, options=options)
                report, out = read(*batches).normalize(schema, coerce=True, options=options)
                assert out is None
                for r in [result, report]:
                    assert r.rows_examined == 6 and r.error_count == 3 and r.truncated == (cap < 3)
                    assert findings(r) == expected[:cap]
                    assert [(g.code, g.count) for g in r.failure_summary] == [
                        ("invalid_token", 1), ("lower_bound", 1), ("out_of_range", 1),
                    ]
        with pytest.raises(lc.LimitExceededError):
            read(first, empty, last, limit=2).normalize(schema, coerce=True)


@pytest.mark.parametrize("annotation,values,expected", [
    (arrow.Null, pa.nulls(3), [(i, "null_not_allowed") for i in range(3)]),
    (arrow.Null | None, pa.nulls(3), []),
    (Annotated[arrow.Float16, lc.Ge(-0.)], pa.Array.from_buffers(pa.float16(), 9, [
        None, pa.py_buffer(struct.pack("<9H", 0x8000, 0, 1, 0x8001, 0x7bff, 0xfbff, 0x7c00, 0xfc00, 0x7e00))
    ]), [(3, "lower_bound"), (5, "lower_bound"), *[(i, "non_finite") for i in (6, 7, 8)]]),
    (Annotated[bytes, arrow.FixedSizeBinary(2), lc.OneOf(b"AB")],
     pa.array([b"AB", b"A\0", None], pa.binary(2)), [(1, "not_in_set"), (2, "null_not_allowed")]),
    (Annotated[bytes, arrow.FixedSizeBinary(0)], pa.array([b"", None], pa.binary(0)), [(1, "null_not_allowed")]),
    (Annotated[arrow.BinaryView, lc.ExactLength(12)], pa.array([b"", b"\0\xff"*6, b"x"*13], pa.binary_view()),
     [(0, "min_length"), (2, "max_length")]),
    (Annotated[arrow.Utf8View, lc.MaxLength(6)], pa.array(["é"*6, "é"*6+"x"], pa.string_view()), [(1, "max_length")]),
    (Annotated[arrow.Utf8View, lc.MaxByteLength(12)], pa.array(["é"*6, "é"*6+"x"], pa.string_view()),
     [(1, "max_byte_length")]),
])
def test_strict(annotation, values, expected):
    direct = plan(annotation)
    encoded = lc.export_contract(direct)
    other = lc.load_contract(encoded)
    assert lc.export_contract(other) == encoded
    for model in (direct, other):
        assert arrow.read(None).check_support(model, operation="check_schema").supported
        for reader in (lc.records.read([]), lc.columns.read({}), lc.json.read(b"[]")):
            assert not reader.check_support(model).supported
        reason = arrow.read(None).check_support(model, operation="normalize").reason
        assert reason.path == ("x",)
        report, output = arrow.read(None).normalize(model)
        assert report.unsupported == reason and output is None
        data = batch(values)
        for source in [data, pa.Table.from_batches([data.slice(0, 1), data.slice(1)])]:
            for workers in (1, 2):
                result = arrow.read(source, workers=workers).validate(model)
                assert findings(result) == expected and result.rows_examined == len(values)


@pytest.mark.parametrize("kind", [pa.string_view(), pa.binary_view()])
@pytest.mark.parametrize("bad", [
    inline(b"2")[:5] + b"\1" + bytes(10), ref(b"2"*13, offset=1), ref(b"2"*13, index=-1),
    ref(b"2"*13, offset=-1), ref(b"1"*13), struct.pack("<i12s", -1, b""), inline(b"\xff"),
])
def test_masked_slot(kind, bad):
    text = kind == pa.string_view()
    typ = arrow.Utf8View if text else arrow.BinaryView
    nullable = plan(typ | None)
    required = plan(typ)
    target = plan(lc.UInt64 | None)
    for present in (False, True):
        data = batch(views(kind, [inline(b"0"), inline(b"1"), bad], b"2"*13,
                           bitmap=7 if present else 3)).slice(1)
        snapshot = data.column(0).buffers()[1].to_pybytes()
        for source in (data, pa.Table.from_batches([data])):
            if present and bad == inline(b"\xff") and not text:
                assert arrow.read(source).validate(nullable).valid
                continue
            for cap in (0, 1):
                opts = lc.ValidationOptions(max_errors=cap)
                if present:
                    with pytest.raises(lc.UnsupportedInputError):
                        arrow.read(source).validate(nullable, options=opts)
                else:
                    assert arrow.read(source).validate(nullable, options=opts).valid
                    assert findings(arrow.read(source).validate(required)) == [(1, "null_not_allowed")]
                if text:
                    for op in ("validate", "normalize"):
                        reader = arrow.read(source, text_sources={"x": typ})
                        if present:
                            with pytest.raises(lc.UnsupportedInputError):
                                getattr(reader, op)(target, coerce=True, options=opts)
                        elif op == "validate":
                            assert reader.validate(target, coerce=True, options=opts).valid
                        else:
                            report, out = reader.normalize(target, coerce=True, options=opts)
                            assert report.valid and out.column(0).to_pylist() == [1, None]
        assert data.column(0).buffers()[1].to_pybytes() == snapshot


def test_shared_view_items_and_null_parent():
    data = b"1"*13
    values = views(pa.string_view(), [ref(data), ref(data)], data)
    model = plan(list[Annotated[arrow.Utf8View, lc.MaxByteLength(12)]] | None)
    for masked in (False, True):
        source = batch(pa.ListArray.from_arrays([0, 2], values, mask=pa.array([masked])))
        report = arrow.read(source).validate(model)
        assert [e.path for e in report.errors] == ([] if masked else [("x", 0), ("x", 1)])


def test_reused_nested_model_has_distinct_backing_buffers():
    class Child(arrow.Model):
        text: Annotated[arrow.Utf8View, lc.StartsWith("a")]

    class Pair(arrow.Model):
        left: Child
        right: Child

    def child(value):
        return pa.StructArray.from_arrays([pa.array([value], pa.string_view())], names=["text"])
    source = pa.record_batch({"left": child("a"*13), "right": child("b"*13)})
    assert [e.path for e in arrow.read(source).validate(Pair).errors] == [("right", "text")]


def test_half_rules_and_bounds():
    for annotation in [
        Annotated[arrow.Float16, lc.Ge(0.1)], Annotated[arrow.Float16, lc.Gt(1), lc.Lt(1+2**-10)],
        Annotated[arrow.Float16, lc.Gt(65504)], Annotated[arrow.Null, lc.Ge(1)],
        Annotated[bytes, arrow.FixedSizeBinary(2), lc.OneOf(b"A")],
        Annotated[bytes, arrow.FixedSizeBinary(2), lc.MaxLength(1)],
    ]:
        with pytest.raises(lc.SchemaError):
            plan(annotation)
    model = plan(Annotated[arrow.Float16, lc.MultipleOf(0.5), lc.OneOf(0., 1.)])
    assert findings(arrow.read(batch(pa.array([-0., .25, .5, 1.], pa.float16()))).validate(model)) == [
        (1, "not_multiple_of"), (2, "not_in_set")]
    for width in [-1, 2**31, 1.5, True]:
        with pytest.raises(lc.SchemaError):
            arrow.FixedSizeBinary(width)
    raw = json.loads(lc.export_contract(plan(Annotated[arrow.Float16, lc.Ge(-0.)])))
    literal = raw["root"]["fields"][0]["rules"][0]["value"]
    assert literal == {"kind": "f16", "value": "8000"}
    for bits in ["7c00", "7E00", "abcd1", "ffff"]:
        literal["value"] = bits
        with pytest.raises(lc.SchemaError):
            lc.load_contract(json.dumps(raw).encode())


class Scalars(arrow.Model):
    absent: arrow.Null | None
    half: Annotated[arrow.Float16, lc.Ge(-0.)]
    code: Annotated[bytes, arrow.FixedSizeBinary(2), lc.OneOf(b"AB")]
    blob: Annotated[arrow.BinaryView, lc.ExactLength(12)]
    title: Annotated[arrow.Utf8View, lc.MaxLength(6)]


def test_independently_authored_portable_contract():
    raw = (ROOT / "tests/fixtures/phase17-scalars.json").read_bytes()
    assert raw == lc.export_contract(Scalars.compile()) == lc.export_contract(lc.load_contract(raw))


@pytest.mark.parametrize("protocol", ["array", "stream"])
@pytest.mark.parametrize("corruption", ["count", "sizes", "negative", "payload", "slots", "nulls"])
def test_corrupt_c_view_tables_release_once(protocol, corruption):
    import ctypes as c
    from test_phase_04_ffi import TrackedArray, TrackedStream, child, replace

    def patch(root):
        raw = child(root, 0)
        assert raw.n_buffers == 4
        if corruption == "count":
            return replace(raw, "n_buffers", 2)
        if corruption == "nulls":
            return replace(raw, "null_count", 1)
        pointers = (c.c_void_p * 4).from_buffer_copy(c.string_at(raw.buffers, 4*c.sizeof(c.c_void_p)))
        sizes = c.c_int64(-1)
        if corruption == "negative":
            pointers[3] = c.addressof(sizes)
        else:
            pointers[{"slots": 1, "sizes": 3, "payload": 2}[corruption]] = None
        return replace(raw, "buffers", c.addressof(pointers), (pointers, sizes))

    data = batch(pa.array(["a"*13], pa.string_view()))
    source = TrackedArray(data, patch_batch=patch) if protocol == "array" else TrackedStream([data], patch_batch=patch)
    with pytest.raises(lc.UnsupportedInputError):
        arrow.read(source).validate(plan(arrow.Utf8View), options=lc.ValidationOptions(max_errors=0))
    assert source.released == {"batch": 1, "schema": 1, **({"stream": 1} if protocol == "stream" else {})}


def test_view_conversion_multiple_buffers_and_late_errors():
    data = b"1234567890123"
    other = b"9007199254740993"
    values = views(pa.string_view(), [ref(other, 1, 1), ref(data), ref(other, 1, 1)], data, b"_" + other)
    first = batch(values)
    original = [b.to_pybytes() for b in values.buffers() if b]
    mapping = {"x": arrow.Utf8View}
    schema = plan(Annotated[lc.UInt64, lc.Ge(1)])
    for suffix in [ref(data, offset=1), ref(b"1"*129+b"\xff", index=1)]:
        bad = batch(views(pa.string_view(), [suffix], data, b"1"*129+b"\xff"))
        for operation in ["validate", "normalize"]:
            source = pa.RecordBatchReader.from_batches(first.schema, [
                first, batch(pa.array(["0"], pa.string_view())), bad,
            ])
            with pytest.raises(lc.UnsupportedInputError):
                getattr(arrow.read(source, text_sources=mapping), operation)(
                    schema, coerce=True, options=lc.ValidationOptions(max_errors=1))
    report, out = arrow.read(first, text_sources=mapping).normalize(schema, coerce=True)
    assert report.valid and out.column(0).to_pylist() == [int(other), int(data), int(other)]
    assert original == [b.to_pybytes() for b in values.buffers() if b]


def test_exact_layout_identity_and_half_order():
    from decimal import Decimal
    from datetime import date

    for width, logical, kind in [(4, date, pa.date32()), (16, Annotated[Decimal, arrow.Decimal128(20, 2)], pa.decimal128(20, 2))]:
        fixed = plan(Annotated[bytes, arrow.FixedSizeBinary(width)])
        for schema, physical in [(fixed, kind), (fixed, pa.binary(width + 1)), (plan(logical), pa.binary(width))]:
            report = arrow.read(batch(pa.array([], physical))).validate(schema)
            assert report.stage == "metadata" and findings(report) == [(None, "physical_type")]

    class Half(arrow.Model):
        x: arrow.Float16

    schema = Half.compile(dataset_rules=(lc.Monotonic("sorted", lc.FieldRef("x")),))
    source = pa.Table.from_batches([batch(pa.array(v, pa.float16())) for v in [[-0., 0., 1.], [0., 1.]]])
    assert findings(arrow.read(source).validate(schema)) == [(3, "not_monotonic")]


@pytest.mark.parametrize("op", ["==", "!=", "<", "<=", ">", ">="])
def test_comparisons(op):
    import operator
    rule = lc.RowPredicate("rule", lc.Compare(lc.FieldRef("a"), op, lc.FieldRef("b")))
    compare = dict(zip(["==", "!=", "<", "<=", ">", ">="],
                       [operator.eq, operator.ne, operator.lt, operator.le, operator.gt, operator.ge]))[op]
    for typ, kind, values in [
        (arrow.Float16, pa.float16(), [-0., 1., 0.]),
        (arrow.Utf8View, pa.string_view(), ["a"*13, "b", "a"*13]),
        (arrow.BinaryView, pa.binary_view(), [b"a"*13, b"b", b"a"*13]),
        (Annotated[bytes, arrow.FixedSizeBinary(1)], pa.binary(1), [b"a", b"b", b"a"]),
        (arrow.Null, pa.null(), [None]*3),
    ]:
        model = type("Pair", (arrow.Model,), {"__annotations__": {"a": typ, "b": typ}})
        if typ is arrow.Null or (typ is not arrow.Float16 and op not in ("==", "!=")):
            with pytest.raises(lc.SchemaError):
                model.compile(predicates=(rule,))
            continue
        schema = model.compile(predicates=(rule,))
        b = values[1:] + values[:1]
        source = pa.record_batch({"a": pa.array(values, kind), "b": pa.array(b, kind)})
        report = arrow.read(source).validate(schema)
        assert [e.row for e in report.errors] == [i for i in range(3) if not compare(values[i], b[i])]


def test_mixed_alias_ledger_and_sliced_empty():
    from datetime import datetime
    from decimal import Decimal

    class Ledger(arrow.Model):
        posted: Annotated[datetime, lc.Timestamp("ns", timezone="UTC"), lc.Alias("time")]
        amount: Annotated[Decimal, arrow.Decimal128(20, 2)]

    mapping = {"posted": arrow.Utf8View, "amount": arrow.Utf8View}
    source = pa.record_batch({
        "time": pa.array(["1969-12-31T23:59:59.999999999Z"], pa.string_view()),
        "amount": pa.array(["90071992547409.93"], pa.string_view()),
    })
    report, result = arrow.read(source, text_sources=mapping).normalize(Ledger, coerce=True, names="alias")
    assert report.valid and result.column_names == ["time", "amount"]
    assert arrow.read(result).validate(Ledger).valid
    assert result.column(0).cast(pa.int64()).to_pylist() == [-1]
    assert result.column(1).to_pylist() == [Decimal("90071992547409.93")]
    for offset in (0, 1):
        empty = source.slice(offset, 0)
        report = arrow.read(empty, text_sources=mapping).validate(Ledger, coerce=True)
        assert report.valid and report.rows_examined == 0 and report.stage == "data"


@pytest.mark.parametrize("operation", ["strict", "convert", "normalize"])
def test_input_dependent_view_budget(operation):
    mapping = None if operation == "strict" else {"x": arrow.Utf8View}
    model = plan(arrow.Utf8View if mapping is None else lc.UInt64)
    buffers = [str(10**12 + i).encode() for i in range(3)]
    data = batch(views(pa.string_view(), [ref(b, i) for i, b in enumerate(buffers)], *buffers))
    data.validate(full=True)
    reader = arrow.read(None, text_sources=mapping)
    coerce = mapping is not None
    op = "normalize" if operation == "normalize" else "validate"
    options = lc.ValidationOptions(max_errors=0)
    estimate = reader.estimate_workspace(model, operation=op, options=options, coerce=coerce)
    assert (estimate.estimate, estimate.required_bytes, estimate.categories) == ("unknown", None, ())
    metadata = reader.estimate_workspace(model, operation="check_schema", options=options, coerce=coerce)
    assert metadata.required_bytes is not None

    def run(limit):
        reader = arrow.read(data, text_sources=mapping)
        result = getattr(reader, op)(model, coerce=coerce, options=lc.ValidationOptions(
            max_errors=0, max_workspace_bytes=limit))
        if op == "normalize":
            report, output = result
            assert output.column(0).to_pylist() == list(map(int, buffers))
        else:
            report = result
        assert report.valid
        return report.workspace.managed_bytes

    required = run(1 << 20)
    assert run(required) == required
    with pytest.raises(lc.MemoryBudgetError) as exc:
        run(required - 1)
    assert exc.value.required_bytes == required


def test_nested_and_parallel_view_estimates():
    for typ in [arrow.BinaryView, list[arrow.BinaryView], list[arrow.Utf8View]]:
        model = plan(typ)
        estimate = arrow.read(None, workers=2).estimate_workspace(model)
        assert (estimate.estimate, estimate.required_bytes, estimate.categories) == ("unknown", None, ())
    # A configured source does not affect strict validation.
    strict = arrow.read(None, text_sources={"x": arrow.Utf8View}).estimate_workspace(plan(lc.UInt64))
    assert strict.required_bytes is not None


@pytest.mark.parametrize("kind,slot", [
    (pa.string_view(), ref(b"1" * 13, offset=1)),
    (pa.binary_view(), ref(b"1" * 13, index=1)),
    (pa.string_view(), inline(b"\xff")),
])
@pytest.mark.parametrize("nested", [False, True])
def test_ignored_views_checked_before_projection(kind, slot, nested):
    from test_phase_04_ffi import TrackedArray, TrackedStream

    class Keep(arrow.Model, extra="ignore"):
        x: arrow.Utf8View

    class Number(lc.ValidationModel, extra="ignore"):
        x: lc.UInt64

    options = lc.ValidationOptions(max_errors=0)
    for present in (False, True):
        discard = views(kind, [slot], b"1" * 13, bitmap=int(present))
        if nested:
            discard = pa.StructArray.from_arrays([pa.ListArray.from_arrays([0, 1], discard)], names=["items"])
        data = pa.record_batch({"discard": discard, "x": pa.array(["1234567890123"], pa.string_view())})
        for source in (data, pa.Table.from_batches([data]), pa.RecordBatchReader.from_batches(data.schema, [data]),
                       TrackedArray(data), TrackedStream([data])):
            if present:
                with pytest.raises(lc.UnsupportedInputError):
                    arrow.read(source).validate(Keep, options=options)
            else:
                assert arrow.read(source).validate(Keep, options=options).valid
            if isinstance(source, (TrackedArray, TrackedStream)):
                assert source.released == {"batch": 1, "schema": 1,
                                           **({"stream": 1} if isinstance(source, TrackedStream) else {})}

        reader = arrow.read(data, text_sources={"x": arrow.Utf8View})
        if present:
            with pytest.raises(lc.UnsupportedInputError):
                reader.normalize(Number, options=options, coerce=True)
        else:
            report, output = reader.normalize(Number, options=options, coerce=True)
            assert report.valid and output.column(0).to_pylist() == [1234567890123]


@pytest.mark.parametrize("kind,code", [(pa.list_, "i"), (pa.large_list, "q")])
@pytest.mark.parametrize("middle", [-1, 1, 3])
def test_ignored_list_view_offsets_checked_before_projection(kind, code, middle):
    from test_phase_04_ffi import TrackedArray, TrackedStream

    class Keep(lc.ValidationModel, extra="ignore"):
        x: lc.Int32

    values = pa.array(["abcdefghijklm", "abc"], pa.string_view())
    offsets = struct.pack("<4" + code, 0, 0, middle, 2)
    items = pa.Array.from_buffers(kind(values.type), 3, [None, pa.py_buffer(offsets)], children=[values])
    data = pa.record_batch({"ignored": items.slice(1), "x": pa.array([1, 2], pa.int32())})
    options = lc.ValidationOptions(max_errors=0)
    for source in (data, pa.Table.from_batches([data]), pa.RecordBatchReader.from_batches(data.schema, [data]),
                   TrackedArray(data), TrackedStream([data])):
        if middle == 1:
            assert arrow.read(source).validate(Keep, options=options).valid
        else:
            with pytest.raises(lc.UnsupportedInputError, match="list offset"):
                arrow.read(source).validate(Keep, options=options)
        if isinstance(source, (TrackedArray, TrackedStream)):
            assert source.released == {"batch": 1, "schema": 1,
                                       **({"stream": 1} if isinstance(source, TrackedStream) else {})}


@pytest.mark.parametrize("kind,code", [(pa.list_view, "i"), (pa.large_list_view, "q")])
@pytest.mark.parametrize("start,size", [(1, 1), (-1, 1), (0, -1), (1, 2)])
def test_ignored_list_view_ranges(kind, code, start, size):
    from test_phase_04_ffi import TrackedArray, TrackedStream

    class Keep(lc.ValidationModel, extra="ignore"):
        x: lc.Int32

    values = pa.array(["abcdefghijklm", "abc"], pa.string_view())
    items = pa.Array.from_buffers(kind(values.type), 3, [
        None, pa.py_buffer(struct.pack("<3" + code, 0, 0, start)),
        pa.py_buffer(struct.pack("<3" + code, 1, 1, size)),
    ], children=[values])
    data = pa.record_batch({"ignored": items.slice(1), "x": pa.array([1, 2], pa.int32())})
    options = lc.ValidationOptions(max_errors=0)
    for source in (data, pa.Table.from_batches([data]), TrackedArray(data), TrackedStream([data])):
        if (start, size) == (1, 1):
            data.validate(full=True)
            assert arrow.read(source).validate(Keep, options=options).valid
        else:
            with pytest.raises(pa.ArrowInvalid):
                data.validate(full=True)
            with pytest.raises(lc.UnsupportedInputError, match="list view"):
                arrow.read(source).validate(Keep, options=options)
        if isinstance(source, (TrackedArray, TrackedStream)):
            assert source.released == {"batch": 1, "schema": 1,
                                       **({"stream": 1} if isinstance(source, TrackedStream) else {})}


@pytest.mark.parametrize("values,attr,supplied", [
    (pa.nulls(1), "null_count", 0),
    (pa.array([1.0], pa.float16()), "n_buffers", 1),
    (pa.array([b"AB"], pa.binary(2)), "n_buffers", 1),
])
def test_ignored_scalar_storage_checked_before_c_projection(values, attr, supplied):
    from test_phase_04_ffi import TrackedArray, TrackedStream, child, replace

    class Keep(lc.ValidationModel, extra="ignore"):
        x: lc.Int32

    def patch(root):
        return replace(child(root, 0), attr, supplied)

    data = pa.record_batch({"ignored": values, "x": pa.array([1], pa.int32())})
    options = lc.ValidationOptions(max_errors=0)
    assert arrow.read(data).validate(Keep, options=options).valid
    for source in (TrackedArray(data, patch_batch=patch), TrackedStream([data], patch_batch=patch)):
        with pytest.raises(lc.UnsupportedInputError):
            arrow.read(source).validate(Keep, options=options)
        assert source.released == {"batch": 1, "schema": 1,
                                   **({"stream": 1} if isinstance(source, TrackedStream) else {})}


@pytest.mark.parametrize("end_type", [pa.int16(), pa.int32(), pa.int64()])
@pytest.mark.parametrize("shorten_ends", [False, True])
def test_ignored_run_end_checks_child_counts_and_span(end_type, shorten_ends):
    from test_phase_04_ffi import TrackedArray, TrackedStream, child, replace

    class Keep(lc.ValidationModel, extra="ignore"):
        x: lc.Int32

    values = pa.array(["abcdefghijklm", "abc"], pa.string_view())
    runs = pa.RunEndEncodedArray.from_arrays(pa.array([2, 4], end_type), values)
    data = pa.record_batch({"ignored": runs, "x": pa.array([1, 2, 3, 4], pa.int32())}).slice(1)
    data.validate(full=True)
    options = lc.ValidationOptions(max_errors=0)

    def shorten_children(root):
        encoded = child(root, 0)
        restore_values = replace(child(encoded, 1), "length", 1)
        if not shorten_ends:
            return restore_values
        restore_ends = replace(child(encoded, 0), "length", 1)

        def restore():
            restore_ends()
            restore_values()

        return restore

    message = "do not cover the logical span" if shorten_ends else "have different lengths"
    for wrap in (TrackedArray, lambda data, **kw: TrackedStream([data], **kw)):
        good = wrap(data)
        bad = wrap(data, patch_batch=shorten_children)
        report = arrow.read(good).validate(Keep, options=options)
        assert report.valid and report.rows_examined == data.num_rows
        with pytest.raises(lc.UnsupportedInputError, match=message):
            arrow.read(bad).validate(Keep, options=options)
        for source in (good, bad):
            assert source.released == {"batch": 1, "schema": 1,
                                       **({"stream": 1} if isinstance(source, TrackedStream) else {})}


def check_ignored(column, message, **patches):
    """Read an ignored column through every producer route, flat and nested."""
    from test_phase_04_ffi import TrackedArray, TrackedStream

    class Keep(lc.ValidationModel, extra="ignore"):
        x: lc.Int32

    nested = pa.StructArray.from_arrays([column], names=["item"])
    for ignored in (column, nested) if not patches else (column,):
        data = pa.record_batch({"ignored": ignored, "x": pa.array(range(len(column)), pa.int32())})
        sources = [TrackedArray(data, **patches), TrackedStream([data], **patches)]
        if not patches:
            sources += [data, pa.Table.from_batches([data])]
        for source in sources:
            reader = arrow.read(source)
            options = lc.ValidationOptions(max_errors=0)
            if message is None:
                report = reader.validate(Keep, options=options)
                assert report.valid and report.rows_examined == len(column)
            else:
                with pytest.raises(lc.UnsupportedInputError, match=message):
                    reader.validate(Keep, options=options)
            if isinstance(source, (TrackedArray, TrackedStream)):
                assert source.released["batch"] == source.released["schema"] == 1


@pytest.mark.parametrize("kind,code", [
    (pa.int8(), "b"), (pa.uint8(), "B"), (pa.int16(), "h"), (pa.uint16(), "H"),
    (pa.int32(), "i"), (pa.uint32(), "I"), (pa.int64(), "q"), (pa.uint64(), "Q"),
])
def test_ignored_dictionary_keys_checked_before_projection(kind, code):
    dictionary = pa.array(["abcdefghijklm", "abc"], pa.string_view())

    def column(keys, bitmap=None):
        buffers = [None if bitmap is None else pa.py_buffer(bytes([bitmap])),
                   pa.py_buffer(struct.pack(f"<{len(keys)}{code}", *keys))]
        return pa.DictionaryArray.from_arrays(
            pa.Array.from_buffers(kind, len(keys), buffers), dictionary, safe=False)

    message = "key outside the dictionary"
    check_ignored(column([0, 1, 0]), None)
    check_ignored(column([0, 1, 2]), message)
    check_ignored(column([0, 9, 1], bitmap=0b101), None)
    check_ignored(column([0, 9, 1], bitmap=0b111), message)
    # Only the sliced window has to be in range.
    check_ignored(column([9, 0, 1]).slice(1), None)
    check_ignored(column([0, 1, 9]).slice(1), message)
    if code.islower():
        check_ignored(column([0, -1, 1]), message)


def test_ignored_union_children_checked_before_projection():
    from test_phase_04_ffi import child, replace

    text = pa.array(["abcdefghijklm", "abc"], pa.string_view())
    numbers = pa.array([1], pa.int32())

    def dense(ids, offsets):
        kind = pa.dense_union([pa.field("t", text.type), pa.field("n", numbers.type)], [5, 7])
        return pa.Array.from_buffers(kind, len(ids), [
            None, pa.py_buffer(struct.pack(f"<{len(ids)}b", *ids)),
            pa.py_buffer(struct.pack(f"<{len(ids)}i", *offsets))], children=[text, numbers])

    outside = "outside its children"
    check_ignored(dense([5, 7, 5], [0, 0, 1]), None)
    check_ignored(dense([5, 7, 5], [9, 0, 1]).slice(1), None)
    for ids, offsets in [([5, 7, 5], [0, 0, 2]), ([5, 7, 5], [0, 1, 1]), ([5, 7, 5], [-1, 0, 1]),
                         ([5, 6, 5], [0, 0, 1]), ([5, -1, 5], [0, 0, 1])]:
        check_ignored(dense(ids, offsets), outside)

    def sparse(ids):
        kind = pa.sparse_union([pa.field("t", text.type), pa.field("n", pa.int32())], [5, 7])
        return pa.Array.from_buffers(kind, 2, [None, pa.py_buffer(struct.pack("<2b", *ids))],
                                     children=[text, pa.array([1, 2], pa.int32())])

    check_ignored(sparse([5, 7]), None)
    check_ignored(sparse([9, 7]).slice(1), None)
    check_ignored(sparse([5, 6]), "undeclared Arrow union type id")
    for offset in (0, 1):
        check_ignored(sparse([5, 7]).slice(offset), "sparse union child does not cover",
                      patch_batch=lambda root: replace(child(child(root, 0), 0), "length", 1))


@pytest.mark.parametrize("offset", [0, 1])
def test_ignored_fixed_size_list_checks_child_span(offset):
    from test_phase_04_ffi import TrackedArray, TrackedStream, child, replace

    class Keep(lc.ValidationModel, extra="ignore"):
        x: lc.Int32

    values = pa.array(["abcdefghijklm", "b", "c", "d", "e", "f"], pa.string_view())
    items = pa.FixedSizeListArray.from_arrays(values, 2)
    data = pa.record_batch({"ignored": items, "x": pa.array([1, 2, 3], pa.int32())}).slice(offset)
    data.validate(full=True)
    options = lc.ValidationOptions(max_errors=0)

    def shorten_child(root):
        column = child(root, 0)
        values = child(column, 0)
        assert (column.offset, values.length) == (offset, 6)
        return replace(values, "length", 5)

    for wrap in (TrackedArray, lambda data, **kw: TrackedStream([data], **kw)):
        good = wrap(data)
        bad = wrap(data, patch_batch=shorten_child)
        report = arrow.read(good).validate(Keep, options=options)
        assert report.valid and report.rows_examined == data.num_rows
        with pytest.raises(lc.UnsupportedInputError, match="fixed-size list child does not cover"):
            arrow.read(bad).validate(Keep, options=options)
        for source in (good, bad):
            assert source.released == {"batch": 1, "schema": 1,
                                       **({"stream": 1} if isinstance(source, TrackedStream) else {})}


@pytest.mark.parametrize("nested", [False, True])
def test_null_columns_with_an_empty_validity_pointer(nested):
    # Polars exports Null arrays with one null buffer pointer instead of none.
    import ctypes

    from test_phase_04_ffi import TrackedArray, TrackedStream, child

    class Ignore(arrow.Model, extra="ignore"):
        i: lc.Int64

    slots = (ctypes.c_void_p * 1)(None)
    bitmap = ctypes.create_string_buffer(1)

    def patch(pointer):
        def apply(root):
            target = child(root, 1)
            if nested:
                target = child(target, 0)
            previous = target.n_buffers, target.buffers
            slots[0] = pointer
            target.n_buffers, target.buffers = 1, ctypes.addressof(slots)

            def restore():
                target.n_buffers, target.buffers = previous
            return restore
        return apply

    kind = pa.list_(pa.null()) if nested else pa.null()
    data = pa.record_batch({"i": pa.array([1, 2, 3]), "x": pa.array([None] * 3, kind)})
    field = list[arrow.Null | None] | None if nested else arrow.Null | None
    declared = type("Declared", (arrow.Model,), {"__annotations__": {"i": lc.Int64, "x": field}})
    for model in (declared, Ignore):
        for wrap in (TrackedArray, lambda data, **kw: TrackedStream([data], **kw)):
            source = wrap(data, patch_batch=patch(None))
            report = arrow.read(source).validate(model)
            assert report.valid and report.rows_examined == 3
            assert source.released["batch"] == 1
            source = wrap(data, patch_batch=patch(ctypes.addressof(bitmap)))
            with pytest.raises(lc.UnsupportedInputError, match="buffer or child structure"):
                arrow.read(source).validate(model)
            assert source.released["batch"] == 1


@pytest.mark.parametrize("workers", [1, 4])
@pytest.mark.parametrize("where", ["flat", "list", "ignored"])
def test_late_malformed_view(where, workers):
    parallel = where == "flat" and workers > 1
    size = 800_000 if parallel else 200_000
    prefix = inline(b"ok") * (size - 1)
    backing = b"1" * 13
    row_ids = pa.array(range(size))

    def make_batch(final_slot):
        values = pa.Array.from_buffers(pa.string_view(), size, [
            None, pa.py_buffer(prefix + final_slot), pa.py_buffer(backing)])
        if where == "list":
            values = pa.ListArray.from_arrays(pa.array(range(size + 1), pa.int32()), values)
        return pa.record_batch({"i": row_ids, "x": values})

    annotations = {"i": lc.Int64}
    if where != "ignored":
        annotations["x"] = list[arrow.Utf8View] if where == "list" else arrow.Utf8View
    model = type("Late", (arrow.Model,), {"__annotations__": annotations}, extra="ignore")
    options = lc.ValidationOptions(max_errors=0)

    if parallel:
        control = make_batch(ref(backing))
        report = arrow.read(control, workers=workers).validate(model, options=options)
        assert report.valid and report.rows_examined == size
        assert report.execution.effective_workers > 1

    data = make_batch(ref(backing, offset=1))
    for source in (data, pa.Table.from_batches([data])):
        with pytest.raises(lc.UnsupportedInputError):
            arrow.read(source, workers=workers).validate(model, options=options)
