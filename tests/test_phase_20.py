"""Independent Arrow 26.0.1 extension cases, checked on C Data and finite streams."""

import json
import random
import weakref
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from typing import Annotated

import licanius.api as lc
import pytest
from licanius import arrow

pa = pytest.importorskip("pyarrow")
NAME = b"ARROW:extension:name"
PAYLOAD = b"ARROW:extension:metadata"
D = arrow.Dictionary(lc.Int8)
NAMES = {"vendor_name": "v", "type_name": "t"}


def plans(annotation):
    plan = type(
        "Model", (arrow.Model,), {"__annotations__": {"x": annotation}}
    ).compile()
    raw = lc.export_contract(plan)
    other = lc.load_contract(raw)
    assert lc.export_contract(other) == raw
    return plan, other


def field(name, ty, payload=b"", key="x"):
    return pa.field(
        key, ty, metadata={NAME: ("arrow." + name).encode(), PAYLOAD: payload}
    )


def batch(name, ty, values, payload=b""):
    schema = pa.schema([field(name, ty, payload)])
    return pa.record_batch([pa.array(values, ty)], schema=schema)


def sources(b):
    yield b
    yield pa.Table.from_batches([b.slice(0, 1), b.slice(1, 0), b.slice(1)])


def results(report):
    return [(e.row, e.path, e.code) for e in report.errors]


def mismatch(plan, b):
    for r in [
        arrow.read(None).check_schema(plan, b.schema),
        arrow.read(b).validate(plan),
    ]:
        assert r.error_count == 1 and r.errors[0].code == "physical_type"


class Frame(arrow.Model):
    image: arrow.VariableShapeTensor(lc.Int32, rank=2, uniform_shape=(2, None))


def test_frame_and_logical_visit_boundary():
    expected = (
        Path(__file__).parents[1] / "docs/phases/fixtures/0.20.0-frame.contract.json"
    ).read_bytes()
    assert lc.export_contract(Frame.compile()) == expected
    ty = pa.struct([("data", pa.list_(pa.int32())), ("shape", pa.list_(pa.int32(), 2))])
    for count, width, invalid in [
        (4, 2, False),
        (3, 2, True),
        (4, None, True),
        (0, 0, False),
    ]:
        images = [([0, 1, 2, 3], [2, 2])] * 3
        images[1] = (list(range(count)), [2, width])
        f = field("variable_shape_tensor", ty, b'{"uniform_shape":[2,null]}', "image")
        b = pa.record_batch([pa.array(images, ty)], schema=pa.schema([f]))
        for plan in [Frame.compile(), lc.load_contract(expected)]:
            assert arrow.read(None).check_schema(plan, b.schema).valid
            for s in sources(b):
                for cap in (0, 1, 100):
                    options = lc.ValidationOptions(max_errors=cap, summarize=True)
                    r = arrow.read(s, max_logical_visits=14 + count).validate(
                        plan, options=options
                    )
                    assert (r.rows_examined, r.error_count) == (3, int(invalid))
                    assert results(r) == (
                        [(1, ("image",), "invalid_tensor_shape")]
                        if invalid and cap
                        else []
                    )
                    assert sum(g.count for g in r.failure_summary) == int(invalid)
                with pytest.raises(lc.LimitExceededError):
                    arrow.read(s, max_logical_visits=13 + count).validate(plan)


def test_tensor_products_and_component_nulls():
    ty = pa.struct([("data", pa.list_(pa.int32())), ("shape", pa.list_(pa.int32(), 3))])
    b = batch(
        "variable_shape_tensor",
        ty,
        [
            ([], [65536, 65536, 0]),
            ([], [65536, 65536, 1]),
            ([], [0, -1, None]),
            (None, [0, 1, 1]),
            ([], None),
            ([None], [1, 1, 1]),
            None,
        ],
    )
    for plan in plans(arrow.VariableShapeTensor(lc.Int32, rank=3) | None):
        for source in sources(b):
            r = arrow.read(source).validate(plan)
            assert results(r) == [
                (i, ("x",), "invalid_tensor_shape") for i in range(1, 5)
            ] + [
                (5, ("x", "data", 0), "null_not_allowed"),
            ]


@pytest.mark.parametrize("flag", [True, False])
def test_bool8_all_bytes(flag):
    signed = list(range(-128, 128))
    storage = pa.array(signed, pa.int8())
    b = pa.record_batch(
        [pa.ExtensionArray.from_storage(pa.bool8(), storage)], names=["x"]
    )
    want = [(i, ("x",), "not_equal") for i, v in enumerate(signed) if (v != 0) != flag]
    for plan in plans(Annotated[arrow.Bool8, lc.Eq(flag)]):
        for source in [
            b,
            pa.Table.from_batches([b.slice(0, 128), b.slice(128, 0), b.slice(128)]),
        ]:
            for cap in (0, 1, 100, 256):
                r = arrow.read(source, workers=4).validate(
                    plan, options=lc.ValidationOptions(max_errors=cap, summarize=True)
                )
                assert (r.rows_examined, r.error_count) == (256, len(want))
                assert results(r) == want[:cap]
                assert [(g.code, g.count) for g in r.failure_summary] == [
                    ("not_equal", len(want))
                ]
        mismatch(plan, batch("bool8", pa.uint8(), [1]))
        mismatch(plan, batch("bool8", pa.int8(), [1], b"{}"))
    assert storage.to_pylist() == signed


@pytest.mark.parametrize(
    "ty,annotation",
    [
        (pa.string(), lc.Utf8),
        (pa.large_string(), arrow.LargeUtf8),
        (pa.string_view(), arrow.Utf8View),
    ],
)
def test_json_slots_and_logical_references(ty, annotation):
    values = [
        "null",
        "[1,]",
        "{}",
        "",
        "true 0",
        "1e400",
        '{"x":1,"x":2}',
        " \n[false,-1.2e3]",
    ]
    b = batch("json", ty, values, b'{"future":true}')
    for plan in plans(arrow.Json(annotation)):
        for source in sources(b):
            r = arrow.read(source).validate(plan)
            assert results(r) == [(i, ("x",), "invalid_json") for i in (1, 3, 4)]
        mismatch(plan, pa.record_batch([pa.array(values, ty)], names=["x"]))
    if not pa.types.is_string_view(ty):
        arr = pa.ExtensionArray.from_storage(pa.json_(ty), pa.array(values, ty))
        d = pa.DictionaryArray.from_arrays(pa.array([0, 1, None, 1, 2], pa.int8()), arr)
        for plan in plans(Annotated[arrow.Json(annotation), D]):
            for s in sources(pa.record_batch([d], names=["x"])):
                r = arrow.read(s).validate(
                    plan, options=lc.ValidationOptions(max_errors=0, summarize=True)
                )
                assert (r.rows_examined, r.error_count) == (5, 3)
                assert {g.code: g.count for g in r.failure_summary} == {
                    "invalid_json": 2,
                    "null_not_allowed": 1,
                }


@pytest.mark.parametrize(
    "valid,over",
    [
        ("0" + " " * (2**20 - 1), "0" + " " * 2**20),
        ('"' + "s" * 262142 + '"', '"' + "s" * 262143 + '"'),
        ('{"' + r"\n" * 131071 + '":0}', '{"' + r"\n" * 131071 + 'x":0}'),
        ("1" * 1024, "1" * 1025),
        ("[" * 32 + "]" * 32, "[" * 33 + "]" * 33),
        ("{" + '"k":0,' * 4095 + '"k":0}', "{" + '"k":0,' * 4096 + '"k":0}'),
    ],
    ids=["bytes", "string", "escaped-key", "number", "depth", "members"],
)
def test_json_slot_limits_are_fatal(valid, over):
    plan = plans(arrow.Json(lc.Utf8))[0]
    assert arrow.read(batch("json", pa.string(), [valid])).validate(plan).valid
    with pytest.raises(lc.LimitExceededError):
        arrow.read(batch("json", pa.string(), ["[1,]", over])).validate(
            plan, options=lc.ValidationOptions(max_errors=0)
        )


def test_schema_metadata_parser_and_workspace():
    class Pair(arrow.Model):
        x: arrow.Json(lc.Utf8)
        y: arrow.Json(lc.Utf8)

    def schema(first, second=b""):
        return pa.schema(
            [field("json", pa.string(), first), field("json", pa.string(), second, "y")]
        )

    def members(n):
        return json.dumps({str(i): i for i in range(n)}).encode()

    options = lc.ValidationOptions(max_errors=0)
    for raw, over, other in [
        (b"{}".ljust(524288), b"{}".ljust(524289), b"{}".ljust(524288)),
        (members(2048), members(2049), members(2048)),
        (
            b'{"x":' + b"[" * 31 + b"]" * 31 + b"}",
            b'{"x":' + b"[" * 32 + b"]" * 32 + b"}",
            b"",
        ),
    ]:
        assert (
            arrow.read(None)
            .check_schema(Pair, schema(raw, other), options=options)
            .valid
        )
        s = schema(over, other)
        with pytest.raises(lc.LimitExceededError):
            arrow.read(None).check_schema(Pair, s, options=options)
        with pytest.raises(lc.LimitExceededError):
            arrow.read(pa.Table.from_batches([], schema=s)).validate(
                Pair, options=options
            )
    for bad in (b"\xff", b'{"a":1,"\\u0061":2}', b"{"):
        with pytest.raises(lc.UnsupportedInputError):
            arrow.read(None).check_schema(Pair, schema(bad))
    b = pa.Table.from_batches([], schema=schema(b"{}"))
    required = arrow.read(b).validate(Pair).workspace.managed_bytes
    with pytest.raises(lc.MemoryBudgetError):
        arrow.read(b).validate(
            Pair, options=lc.ValidationOptions(max_workspace_bytes=required - 1)
        )
    assert (
        arrow.read(b)
        .validate(Pair, options=lc.ValidationOptions(max_workspace_bytes=required))
        .valid
    )


def test_renamed_column_charges_selected_metadata_once():
    class Pair(arrow.Model):
        x: arrow.Json(lc.Utf8)
        y: lc.Int32

    for payload in (b"{}".ljust(600000), json.dumps(dict.fromkeys(range(2049))).encode()):
        schema = pa.schema([field("json", pa.string(), payload), ("z", pa.int32())])
        table = pa.Table.from_batches([], schema=schema)
        for report in (
            arrow.read(None).check_schema(Pair, schema),
            arrow.read(table).validate(Pair),
        ):
            assert [e.code for e in report.errors] == ["missing_field", "extra_field"]


def test_container_parameters_do_not_hide_child_metadata():
    text = arrow.Json(lc.Utf8)
    for annotation, container in (
        (Annotated[list[text], arrow.FixedSizeList(2)], lambda f: pa.list_(f, 3)),
        (
            arrow.DenseUnion[Annotated[text, arrow.Variant(0, "item")]],
            lambda f: pa.sparse_union([f]),
        ),
    ):
        for plan in plans(annotation):
            for payload in (b"{}", b"{"):
                child = field("json", pa.string(), payload, "item")
                schema = pa.schema([("x", container(child))])
                table = pa.Table.from_batches([], schema=schema)
                if payload == b"{}":
                    mismatch(plan, table)
                    continue
                with pytest.raises(lc.UnsupportedInputError):
                    arrow.read(None).check_schema(plan, schema)
                with pytest.raises(lc.UnsupportedInputError):
                    arrow.read(table).validate(plan)


def test_mismatch_does_not_hide_selected_sibling_metadata():
    class Pair(arrow.Model):
        a: arrow.Json(lc.Utf8)
        b: arrow.Json(lc.Utf8)

    def empty(payload):
        children = [
            field("json", pa.string(), b"[]", "a"),
            field("json", pa.string(), payload, "b"),
        ]
        schema = pa.schema([("x", pa.struct(children))])
        return pa.Table.from_batches([], schema=schema)

    for plan in plans(Pair):
        mismatch(plan, empty(b"{}".ljust(1048576 - 2)))
        for payload, error in [
            (b"{", lc.UnsupportedInputError),
            (b"{}".ljust(1048576 - 1), lc.LimitExceededError),
        ]:
            table = empty(payload)
            with pytest.raises(error):
                arrow.read(None).check_schema(plan, table.schema)
            with pytest.raises(error):
                arrow.read(table).validate(plan)


def test_opaque_dictionary_placement():
    values = pa.array([b"a", b"b"])
    keys = pa.array([0, 1, None, 1, 0], pa.int8())

    def opaque(a):
        return pa.ExtensionArray.from_storage(pa.opaque(a.type, "t", "v"), a)

    outer = pa.DictionaryArray.from_arrays(keys, opaque(values))
    inner = opaque(pa.DictionaryArray.from_arrays(keys, values))
    both = pa.DictionaryArray.from_arrays(keys, inner)
    storage = arrow.Opaque(Annotated[lc.Binary, D], **NAMES)
    declarations = (
        Annotated[arrow.Opaque(lc.Binary, **NAMES), D] | None,
        storage | None,
        Annotated[storage, D] | None,
    )
    for i, annotation in enumerate(declarations):
        for plan in plans(annotation):
            if i == 2:
                spec = json.loads(lc.export_contract(plan))["root"]["fields"][0]
                assert [r["kind"] for r in spec["rules"]] == ["dictionary"]
                rules = spec["type"]["storage"]["rules"]
                assert rules == spec["rules"]
            for j, arr in enumerate((outer, inner, both)):
                b = pa.record_batch([arr], names=["x"])
                if i == j:
                    for s in sources(b):
                        r = arrow.read(s).validate(plan)
                        assert r.valid and r.rows_examined == 5
                else:
                    mismatch(plan, b)


def test_opaque_uuid_and_fixed_tensor():
    names = b'{"type_name":"t","vendor_name":"v","extra":true}'

    class Child(arrow.Model):
        id: arrow.Uuid

    for plan in plans(arrow.Opaque(Child, **NAMES)):
        ty = pa.struct([field("uuid", pa.binary(16), key="id")])
        assert (
            arrow.read(batch("opaque", ty, [(bytes(16),), (b"\xff" * 16,)], names))
            .validate(plan)
            .valid
        )
        mismatch(plan, batch("opaque", ty, [], names.replace(b'"v"', b'"V"')))
    for plan in plans(
        arrow.FixedShapeTensor(lc.Int32, shape=[2, 3], permutation=[0, 1])
    ):
        assert (
            arrow.read(
                batch(
                    "fixed_shape_tensor",
                    pa.list_(pa.int32(), 6),
                    [[1] * 6],
                    b'{"shape":[2,3],"permutation":[0,1]}',
                )
            )
            .validate(plan)
            .valid
        )
        for payload in [b'{"shape":[3,2]}', b'{"shape":[2,3],"extra":0}']:
            mismatch(
                plan, batch("fixed_shape_tensor", pa.list_(pa.int32(), 6), [], payload)
            )


@pytest.mark.parametrize("unit", ["s", "ms", "us", "ns"])
def test_timestamp_with_offset(unit):
    def ty(nullable=False):
        return pa.struct(
            [
                pa.field("timestamp", pa.timestamp(unit, "UTC"), nullable=nullable),
                pa.field("offset_minutes", pa.int16(), nullable=False),
            ]
        )

    values = [(i, n) for i, n in enumerate([-32768, -60, 0, 60, 32767])] + [
        (0, None),
        (None, 1),
    ]
    for plan in plans(arrow.TimestampWithOffset(unit)):
        r = arrow.read(batch("timestamp_with_offset", ty(), values)).validate(plan)
        assert results(r) == [
            (5, ("x", "offset_minutes"), "null_not_allowed"),
            (6, ("x", "timestamp"), "null_not_allowed"),
        ]
        mismatch(plan, batch("timestamp_with_offset", ty(True), []))


def test_closed_declarations():
    for bad in (
        lambda: arrow.Json(Annotated[lc.Utf8, D]),
        lambda: arrow.Opaque(arrow.Uuid, **NAMES),
        lambda: arrow.FixedShapeTensor(lc.Int32, shape=[65536, 65536]),
        lambda: arrow.VariableShapeTensor(lc.Int32, rank=True),
        lambda: arrow.VariableShapeTensor(lc.Int32, rank=2, permutation=[0, 0]),
        lambda: plans(Annotated[arrow.Bool8, lc.Eq(1)]),
    ):
        with pytest.raises(lc.SchemaError):
            bad()
    obj = json.loads(lc.export_contract(plans(arrow.Uuid)[0]))
    obj["root"]["fields"][0]["type"]["storage"]["type"]["byte_width"]["value"] = "15"
    with pytest.raises(lc.SchemaError):
        lc.load_contract(json.dumps(obj).encode())


def test_seeded_json_shared_dictionary_and_release():
    rng = random.Random(200020)
    values = ["true", "null", "1e400", "", "{", "[0,]"]
    keys = [rng.randrange(6) for _ in range(1000)]
    items = pa.ExtensionArray.from_storage(pa.json_(), pa.array(values))
    dictionary = pa.DictionaryArray.from_arrays(pa.array(keys, pa.int8()), items)
    b = pa.record_batch([dictionary], names=["x"])
    plan = plans(Annotated[arrow.Json(lc.Utf8), D])[0]
    expected = [(i, ("x",), "invalid_json") for i, k in enumerate(keys) if k >= 3]
    fingerprint = sha256(dictionary.indices.buffers()[1]).digest()
    with ThreadPoolExecutor(4) as pool:
        for r in pool.map(lambda source: arrow.read(source).validate(plan), [b] * 12):
            assert results(r) == expected[:100] and r.error_count == len(expected)
    assert fingerprint == sha256(dictionary.indices.buffers()[1]).digest()
    ref = weakref.ref(b)
    del b
    assert ref() is None


@pytest.mark.parametrize("outcome", ["valid", "mismatch", "limit"])
def test_acquisition_and_cleanup(outcome, track_arrow_stream):
    plan = plans(arrow.Json(lc.Utf8))[0]
    first = batch("json" if outcome != "mismatch" else "opaque", pa.string(), ["null"])
    last = batch("json", pa.string(), ["1" * 1025]) if outcome == "limit" else first
    stream = track_arrow_stream(
        pa.RecordBatchReader.from_batches(first.schema, [first, last])
    )
    reader = arrow.read(stream)
    with pytest.raises(lc.MemoryBudgetError):
        arrow.read(stream).validate(
            plan, options=lc.ValidationOptions(max_workspace_bytes=0)
        )
    assert stream.stream_releases == 0
    if outcome == "limit":
        with pytest.raises(lc.LimitExceededError):
            reader.validate(plan)
    else:
        report = reader.validate(plan)
        assert report.valid == (outcome == "valid")
    assert stream.stream_releases == 1
    assert stream.batch_releases == (() if outcome == "mismatch" else (1, 1))


def test_timestamp_offset_encoding_and_nulls():
    for encoding in (D, arrow.RunEndEncoded(lc.Int16)):
        offsets = pa.array([-60, 0, 60], pa.int16())
        if encoding is D:
            encoded = pa.DictionaryArray.from_arrays(
                pa.array([0, 1, 2], pa.int8()), offsets
            )
        else:
            encoded = pa.RunEndEncodedArray.from_arrays(
                pa.array([1, 2, 3], pa.int16()), offsets
            )
        ts = pa.array([0, 1, 2], pa.timestamp("ns", "UTC"))
        data = pa.StructArray.from_arrays(
            [ts, encoded],
            fields=[
                pa.field("timestamp", ts.type, False),
                pa.field("offset_minutes", encoded.type, False),
            ],
        )
        b = pa.record_batch(
            [data], schema=pa.schema([field("timestamp_with_offset", data.type)])
        )
        for plan in plans(arrow.TimestampWithOffset("ns", offset_storage=encoding)):
            assert arrow.read(b).validate(plan).valid


def test_masked_and_repeated_nested_extensions():
    # An inactive extension slot is structurally valid but fails if reached.
    item = field("json", pa.string(), key="item")
    ty = pa.list_(item)
    b = pa.record_batch(
        [pa.array([["{}", "[1,]"], None, ["", "true"]], ty)], names=["x"]
    )
    for plan in plans(list[arrow.Json(lc.Utf8)] | None):
        for source in sources(b):
            r = arrow.read(source).validate(plan)
            assert results(r) == [
                (0, ("x", 1), "invalid_json"),
                (2, ("x", 0), "invalid_json"),
            ]
    values = pa.ExtensionArray.from_storage(pa.json_(), pa.array(["", "{}", "["]))
    runs = pa.RunEndEncodedArray.from_arrays(pa.array([3, 5, 9], pa.int16()), values)
    for plan in plans(Annotated[arrow.Json(lc.Utf8), arrow.RunEndEncoded(lc.Int16)]):
        r = arrow.read(pa.record_batch([runs.slice(2, 5)], names=["x"])).validate(plan)
        assert results(r) == [(i, ("x",), "invalid_json") for i in (0, 3, 4)]
    for plan in plans(arrow.Opaque(arrow.Null, **NAMES) | None):
        assert (
            arrow.read(
                batch(
                    "opaque", pa.null(), [None], b'{"type_name":"t","vendor_name":"v"}'
                )
            )
            .validate(plan)
            .valid
        )


@pytest.mark.parametrize(
    "key", [arrow.Bool8, arrow.Json(lc.Utf8), arrow.Opaque(lc.Int8, **NAMES)]
)
def test_extension_keys_cannot_inherit_storage_uniqueness(key):
    plans(arrow.Map[key, lc.Int32])
    with pytest.raises(lc.SchemaError, match="map uniqueness"):
        plans(Annotated[arrow.Map[key, lc.Int32], arrow.MapOptions(unique_keys=True)])


@pytest.mark.parametrize("workers", [1, 4])
def test_producer_error_after_bad_json_releases_batch_once(workers, track_arrow_stream):
    first = batch("json", pa.string(), ["[1,]"])

    def batches():
        yield first
        raise RuntimeError("failure after an invalid slot")

    source = track_arrow_stream(
        pa.RecordBatchReader.from_batches(first.schema, batches())
    )
    with pytest.raises(lc.ProducerError):
        arrow.read(source, workers=workers).validate(plans(arrow.Json(lc.Utf8))[0])
    assert source.stream_releases == 1 and source.batch_releases == (1,)


def test_raw_schema_projection_and_duplicate_reserved_keys():
    class Keep(arrow.Model, extra="ignore"):
        x: arrow.Bool8

    def check(metadata):
        s = pa.schema(
            [field("bool8", pa.int8()), pa.field("y", pa.string(), metadata=metadata)]
        )
        return arrow.read(None).check_schema(Keep, s)

    assert check({NAME: b"arrow.json", PAYLOAD: b"\xff"}).valid
    assert check({b"\xff": b"\xff"}).valid
    for key in (NAME, PAYLOAD):
        with pytest.raises(lc.UnsupportedInputError):
            check(pa.KeyValueMetadata([(key, b""), (key, b"")]))


def test_bool8_nullability_and_suppressed_children():
    b = batch("bool8", pa.int8(), [None, 0, -1])
    annotation = Annotated[arrow.Bool8, lc.Eq(True)]
    for plan in plans(annotation):
        assert results(arrow.read(b).validate(plan)) == [
            (0, ("x",), "null_not_allowed"),
            (1, ("x",), "not_equal"),
        ]
    for plan in plans(annotation | None):
        assert results(arrow.read(b).validate(plan)) == [(1, ("x",), "not_equal")]
    invalid = pa.array(["", ""])
    value = pa.StructArray.from_arrays(
        [invalid],
        fields=[field("json", pa.string(), key="payload")],
        mask=pa.array([True, False]),
    )

    class Inner(arrow.Model):
        payload: arrow.Json(lc.Utf8)

    for plan in plans(Inner | None):
        assert results(arrow.read(pa.record_batch({"x": value})).validate(plan)) == [
            (1, ("x", "payload"), "invalid_json")
        ]


@pytest.mark.parametrize("width", [15, 17])
def test_uuid_storage_is_exact_even_without_rows(width):
    for plan in plans(arrow.Uuid):
        mismatch(plan, batch("uuid", pa.binary(width), []))
        mismatch(plan, batch("uuid", pa.binary(16), [], b"{}"))
        mismatch(plan, batch("variant", pa.binary(16), []))


@pytest.mark.parametrize(
    "annotation",
    [
        arrow.VariableShapeTensor(lc.Int32, rank=2),
        arrow.VariableShapeTensor(arrow.LargeUtf8, rank=2),
        arrow.TimestampWithOffset("ms"),
        arrow.TimestampWithOffset("ms", offset_storage=D),
    ],
)
def test_generated_storage_families_are_inferred(annotation):
    canonical = lc.export_contract(plans(annotation)[0])
    doc = json.loads(canonical)
    fields = doc["root"]["fields"][0]["type"]["storage"]["type"]["fields"]
    for field in fields:
        required = field.pop("family", None) == "arrow"
        if not required:
            field["family"] = "arrow"
    assert lc.export_contract(lc.load_contract(json.dumps(doc).encode())) == canonical
    fields[1]["family"] = "records"
    with pytest.raises(lc.SchemaError):
        lc.load_contract(json.dumps(doc).encode())
