"""Prepare the released 14B archive and independent Arrow transport cases."""

from __future__ import annotations

import argparse
from decimal import Decimal
from datetime import datetime, time, timedelta
from hashlib import sha256
from io import BytesIO
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Annotated
import zipfile

import licanius as lc
import pyarrow as pa

ARCHIVE_SHA256 = "81f986056717a12538c2bf3b45f5db3af46c92577ae2c6b6f9c039e7e4cf8463"


def phase20(target: Path) -> None:
    """Use plain physical arrays and raw Arrow 26.0.1 markers."""
    expected = Path(__file__).resolve().parents[2] / "docs/phases/fixtures/0.20.0-frame.contract.json"
    (target / "phase20-frame.json").write_bytes(expected.read_bytes())

    def write(label, name, physical, values, payload=b"", column="x"):
        schema = pa.schema([pa.field(column, physical, metadata={
            b"ARROW:extension:name": b"arrow." + name.encode(),
            b"ARROW:extension:metadata": payload,
        })])
        batch = pa.record_batch([pa.array(values, physical)], schema=schema)
        with pa.ipc.new_stream(str(target / f"phase20-{label}.arrow"), schema) as writer:
            split = 128 if name == "bool8" else 1
            writer.write_batch(batch.slice(0, split))
            writer.write_batch(batch.slice(split, 0))
            writer.write_batch(batch.slice(split))

    storage = pa.struct([("data", pa.list_(pa.int32())), ("shape", pa.list_(pa.int32(), 2))])
    for label, n, width in [("pass", 4, 2), ("short", 3, 2), ("null", 4, None)]:
        images = [([1, 2, 3, 4], [2, 2])] * 3
        images[1] = (list(range(n)), [2, width])
        write(label, "variable_shape_tensor", storage, images, b'{"uniform_shape":[2,null]}', "image")
    write("bool8", "bool8", pa.int8(), list(range(-128, 128)))
    for label, ty in [("text", pa.string()), ("large", pa.large_string()), ("view", pa.string_view())]:
        write(label, "json", ty, ["null", "[1,]", None, "1e400", '{"x":1,"x":2}', ""], b'{"future":true}')
    write("duplicate", "json", pa.string(), [], b'{"a":0,"\\u0061":1}')
    def child(name, payload):
        return pa.field(name, pa.string(), metadata={
            b"ARROW:extension:name": b"arrow.json",
            b"ARROW:extension:metadata": payload,
        })

    def empty(label, fields):
        with pa.ipc.new_stream(str(target / f"phase20-{label}.arrow"), pa.schema(fields)):
            pass

    empty("renamed-bytes", [child("x", b"{}".ljust(600000)), ("z", pa.int32())])
    members = json.dumps(dict.fromkeys(range(2049))).encode()
    empty("renamed-members", [child("x", members), ("z", pa.int32())])
    for label, payload in [("valid", b"{}"), ("bad", b"{")]:
        item = child("item", payload)
        empty("width-" + label, [("x", pa.list_(item, 3))])
        empty("mode-" + label, [("x", pa.sparse_union([item]))])

    for label, payload in [("fit", b"{}".ljust(1048574)), ("over", b"{}".ljust(1048575)), ("bad", b"{")]:
        pair = pa.struct([child("a", b"[]"), child("b", payload)])
        empty("sibling-" + label, [("x", pair)])

    write("opaque", "opaque", pa.binary(), [b"abc"], b'{"type_name":"t","vendor_name":"v","future":2}')
    write("uuid", "uuid", pa.binary(16), [bytes(16), b"\xff" * 16])
    write("fixed", "fixed_shape_tensor", pa.list_(pa.int32(), 6), [list(range(6))], b'{"shape":[2,3]}')
    stamp = pa.struct([pa.field("timestamp", pa.timestamp("us", tz="UTC"), nullable=False),
                       pa.field("offset_minutes", pa.int16(), nullable=False)])
    write("stamp", "timestamp_with_offset", stamp, [(0, -32768), (0, 32767), (0, None)])


def phase19(target: Path) -> None:
    # The replay environment uses the released 0.14 compiler. Verify these
    # frozen contract bytes separately with the candidate Python package.
    contracts = Path(__file__).resolve().parents[1] / "fixtures" / "phase19"
    for name in ("text", "order", "empty"):
        filename = f"phase19-{name}.json"
        (target / filename).write_bytes((contracts / filename).read_bytes())

    def write(name, field, arrays):
        batches = [pa.record_batch({field: a}) for a in arrays]
        options = pa.ipc.IpcWriteOptions(emit_dictionary_deltas=True)
        with pa.ipc.new_stream(str(target / f"phase19-{name}.arrow"), batches[0].schema, options=options) as stream:
            for batch in batches:
                stream.write_batch(batch)

    def dictionary(keys, values):
        return pa.DictionaryArray.from_arrays(pa.array(keys, pa.int8()), values)

    def case(name, fields):
        batch = pa.record_batch(fields)
        with pa.ipc.new_stream(str(target / f"phase19-{name}.arrow"), batch.schema) as stream:
            stream.write_batch(batch)

    for name, kind, prefix, payload, size in [
        ("text", pa.string(), [pa.array([0, 1, 3], pa.int32()).buffers()[1]], b"xok", 1),
        ("large", pa.large_string(), [pa.array([0, 1, 3], pa.int64()).buffers()[1]], b"xok", 1),
        ("binary", pa.binary_view(), [], bytes(16) + bytes([2, 0, 0, 0]) + b"ok" + bytes(10), 16),
        ("view", pa.string_view(), [], bytes(16) + bytes([2, 0, 0, 0]) + b"ok" + bytes(10), 16),
    ]:
        for state, bits in [("masked", 2), ("live", 3)]:
            data = bytearray(payload)
            values = pa.Array.from_buffers(kind, 2, [pa.py_buffer(bytes([bits])), *prefix, pa.py_buffer(data)])
            runs = pa.RunEndEncodedArray.from_arrays(pa.array([1, 2], pa.int16()), values)
            encoded = dictionary([0, 1], values)
            # Construct through PyArrow first, then inject identical bytes in both fixtures.
            data[:size] = bytes([255]) * size
            if state == "masked":
                values.validate(full=True)
            case(f"{state}-{name}-dict", {"x": encoded})
            case(f"{state}-{name}-runs", {"x": runs})

    numbers = pa.array([1, 2], pa.int32())
    # Producer nullability is advisory. Test actual null slots in each
    # container behind both dictionary and run-end storage.
    slots = pa.array([None, 1], pa.int32())
    for name, container in [
        ("list", pa.ListArray.from_arrays([0, 1, 2], slots, type=pa.list_(pa.field("item", pa.int32(), False)))),
        ("struct", pa.StructArray.from_arrays([slots], fields=[pa.field("a", pa.int32(), False)])),
    ]:
        container.validate(full=True)
        case("null-" + name + "-dict", {"x": dictionary([0, 1], container)})
        case("null-" + name + "-runs", {"x": pa.RunEndEncodedArray.from_arrays(
            pa.array([1, 2], pa.int16()), container)})
    pair = pa.StructArray.from_arrays([numbers, numbers], names=["a", "b"])
    case("view", {"x": dictionary([0, 1], pair), "y": pa.array(["a", "0123456789abcdef"], pa.string_view())})
    for label, keys in [
        ("dict", dictionary([0, 1], pa.array(["ok", None]))),
        ("unused", dictionary([0, 0], pa.array(["ok", None]))),
        ("runs", pa.RunEndEncodedArray.from_arrays(pa.array([1, 2], pa.int16()), pa.array(["ok", None]))),
    ]:
        case("map-" + label, {"x": pa.MapArray.from_arrays([0, 1, 2], keys, numbers), "y": numbers})
    for label, kind, width in [("text", pa.string(), pa.int32()), ("large", pa.large_string(), pa.int64())]:
        offsets = pa.array([0, 2, 3], width).buffers()[1]
        bad = pa.Array.from_buffers(kind, 2, [None, offsets, pa.py_buffer(b"ok\xff")])
        case("bad-" + label, {"x": dictionary([0, 0], bad), "y": numbers})

    first = dictionary([1, 0, None, 2, 1], pa.array(["ok", "é", None, ""]))
    write("text", "sku", [first, first.slice(0, 0), dictionary([1, 0, 1], pa.array(["x", "ok"])),
                                dictionary([2, 1], pa.array(["x", "ok", ""]))])
    lists = dictionary([0, 1], pa.array([[2, 3], [2, 0]], pa.list_(pa.int32())))
    write("order", "qty", [pa.RunEndEncodedArray.from_arrays(pa.array([1, 3], pa.int16()), lists)])
    empty = pa.array([[]], pa.list_(pa.int32()))
    size = 2_000_000_000
    run = pa.RunEndEncodedArray.from_arrays(pa.array([size], pa.int32()), empty)
    write("empty", "items", [run])
    case("wrapped", {"row": pa.StructArray.from_arrays([run], names=["items"])})
    case("sibling", {"items": run, "other": pa.nulls(size)})


def phase16(target: Path) -> None:
    class ArrowFields(lc.arrow.Model):
        text: lc.arrow.LargeUtf8
        blob: lc.arrow.LargeBinary
        labels: list[list[lc.arrow.LargeUtf8]]
        amounts: list[Annotated[Decimal, lc.arrow.Decimal32(7, 2)]]

    (target / "phase16-arrow-fields.json").write_bytes(lc.export_contract(ArrowFields.compile()))

    class DecimalBounds(lc.arrow.Model):
        a: Annotated[Decimal, lc.arrow.Decimal128(20, 2), lc.Eq(lc.Coefficient(9223372036854775807))]
        b: Annotated[Decimal, lc.arrow.Decimal128(20, 2), lc.Eq(lc.Coefficient(9223372036854775808))]
        c: Annotated[Decimal, lc.arrow.Decimal128(20, 2), lc.Eq(lc.Coefficient(18446744073709551615))]
        d: Annotated[Decimal, lc.arrow.Decimal128(20, 2), lc.Eq(lc.Coefficient(18446744073709551616))]

    (target / "decimal-bounds.json").write_bytes(lc.export_contract(DecimalBounds.compile()))

    class Order(lc.ValidationModel):
        order_id: Annotated[lc.UInt64, lc.Ge(1)]

    (target / "phase16-order.json").write_bytes(lc.export_contract(Order.compile()))
    ids = ["9007199254740992", "9007199254740993", "0", "18446744073709551616", "bad"]
    for width, dtype in (("Utf8", pa.string()), ("LargeUtf8", pa.large_string()), ("Utf8View", pa.string_view())):
        for label, data in (
            ("orders", {"order_id": ids}),
            ("orders-pass", {"order_id": ids[:2]}),
            ("controls", {"order_id": ["123456789012", "1234567890123", *ids[1:]]}),
            ("entry", {
                "issued": ["1969-12-31"] * 2,
                "posted": ["1969-12-31T23:59:59.999999Z", "1969-12-31T23:59:59.999999999Z"],
                "amount": ["90071992547409.93"] * 2,
            }),
        ):
            batch = pa.record_batch({key: pa.array(values, type=dtype) for key, values in data.items()})
            with pa.ipc.new_stream(str(target / f"phase16-{label}-{width}.arrow"), batch.schema) as writer:
                split = 3 if label == "controls" else 2
                writer.write_batch(batch.slice(0, split))
                writer.write_batch(batch.slice(split, 0))
                writer.write_batch(batch.slice(split))


def collection_cases():
    """Generate physical arrays and independent triples from the original lists."""
    from random import Random

    rng = Random(180018)
    for case in range(100):
        rows = rng.randrange(1, 9)
        child = [rng.randrange(-1, 4) for _ in range(2 * rows)]
        values = pa.array(child, pa.int32())
        starts = [rng.randrange(len(child) + 1) for _ in range(rows)]
        sizes = [rng.randrange(len(child) - start + 1) for start in starts]
        boundaries = [0, *sorted(starts[1:]), len(child)]
        for name, array, spans in [
            ("view", pa.ListViewArray.from_arrays(starts, sizes, values), zip(starts, sizes)),
            ("largeview", pa.LargeListViewArray.from_arrays(starts, sizes, values), zip(starts, sizes)),
            ("fixed", pa.FixedSizeListArray.from_arrays(values, 1), ((i, 1) for i in range(len(child)))),
            ("large", pa.LargeListArray.from_arrays(boundaries, values),
             ((a, b - a) for a, b in zip(boundaries, boundaries[1:]))),
        ]:
            issues = [(r, ["x", i], "lower_bound") for r, (start, size) in enumerate(spans)
                      for i, v in enumerate(child[start:start + size]) if v <= 0]
            yield name, array, issues

        pairs = [[(rng.randrange(3), rng.randrange(4)) for _ in range(rng.randrange(6))] for _ in range(rows)]
        issues = []
        for r, entries in enumerate(pairs):
            for i, (key, value) in enumerate(entries):
                if key <= 0:
                    issues.append((r, ["x", i, "key"], "lower_bound"))
                if any(key == k for k, _ in entries[:i]):
                    issues.append((r, ["x", i, "key"], "duplicate_key"))
                if value <= 0:
                    issues.append((r, ["x", i, "value"], "lower_bound"))
        yield "map", pa.array(pairs, pa.map_(pa.int32(), pa.int32())), issues

        ids = [rng.choice([7, 2]) for _ in child]
        tags = pa.array(ids, pa.int8())
        labels = [rng.choice(["", "ok"]) for _ in child]
        issues = []
        offsets = []
        quantities, texts = [], []
        for row, tag in enumerate(ids):
            if tag == 7:
                offsets.append(len(quantities))
                quantities.append(child[row])
                if child[row] <= 0:
                    issues.append((row, ["x", "qty"], "lower_bound"))
            else:
                offsets.append(len(texts))
                texts.append(labels[row])
                if not labels[row]:
                    issues.append((row, ["x", "label"], "min_length"))
        names = dict(field_names=["qty", "label"], type_codes=[7, 2])
        dense = pa.UnionArray.from_dense(tags, pa.array(offsets, pa.int32()),
            [pa.array(quantities, pa.int32()), pa.array(texts, pa.string())], **names)
        yield "dense", dense, issues
        yield "sparse", pa.UnionArray.from_sparse(tags, [values, pa.array(labels)], **names), issues


def phase18(target: Path) -> None:
    """Exchange the same ordered model and physical arrays on both bindings."""
    # CI replays the original archive with 0.14.0. Candidate exports are
    # checked against these contracts by test_node_collection_contracts.
    contracts = Path(__file__).resolve().parents[1] / "fixtures" / "phase18"

    cases = {}
    for name, values, issues in collection_cases():
        batches, findings = cases.setdefault(name, ([], []))
        base = sum(batch.num_rows for batch in batches)
        findings.extend((base + r, path, code) for r, path, code in issues)
        batches.append(pa.record_batch({"x": values}))
    for name, (batches, findings) in cases.items():
        with pa.ipc.new_stream(str(target / f"phase18-{name}-cases.arrow"), batches[0].schema) as writer:
            for batch in batches:
                writer.write_batch(batch)
        (target / f"phase18-{name}-cases.json").write_text(json.dumps(findings))

    child = pa.array([2, 0, 3], pa.int32())
    tags = pa.array([7, 2, 7], pa.int8())
    names = dict(field_names=["qty", "label"], type_codes=[7, 2])
    dense = pa.UnionArray.from_dense(tags, pa.array([0, 0, 1], pa.int32()),
                                   [child.slice(0, 2), pa.array([""])], **names)
    sparse = pa.UnionArray.from_sparse(tags, [pa.array([2, -1, 0], pa.int32()), pa.array(["", "", ""])], **names)
    def write(name, values):
        batch = pa.record_batch({"x": values, "y": pa.array([1] * len(values), pa.int32())})
        with pa.ipc.new_stream(str(target / f"phase18-{name}.arrow"), batch.schema) as writer:
            writer.write_batch(batch)

    gaps = pa.UnionArray.from_dense(
        pa.array([2, 7, 2, 7], pa.int8()), pa.array([0, 0, 1, 2], pa.int32()),
        [pa.array([1, 1, 0], pa.int32()), pa.array(["a", "b"])], **names,
    )
    write("map-budget", pa.array([[(i, 1) for i in range(10000)]], pa.map_(pa.int32(), pa.int32())))
    write("gaps", gaps)
    write("list-gaps", pa.ListArray.from_arrays([0, 1, 4], gaps))
    write("large-null", pa.array([[None], [None]], pa.large_list(pa.null())))
    write("map-null", pa.array([[(1, None)], [(2, None)]], pa.map_(pa.int32(), pa.null())))
    write("required-value", pa.MapArray.from_arrays(
        [0, 2], pa.array([1, 2], pa.int32()), pa.array([1, None], pa.int32()),
        type=pa.map_(pa.int32(), pa.field("value", pa.int32(), nullable=False)),
    ))
    for tag in (7, 2):
        keys = pa.UnionArray.from_sparse(
            pa.array([7, tag], pa.int8()), [pa.array([1, 2], pa.int32()), pa.nulls(2)],
            field_names=["qty", "none"], type_codes=[7, 2],
        )
        write(f"key-{tag}", pa.MapArray.from_arrays([0, 1, 2], keys, child.slice(0, 2)))
        nested = pa.UnionArray.from_dense(
            pa.array([4], pa.int8()), pa.array([1], pa.int32()), [keys],
            field_names=["nested"], type_codes=[4],
        )
        write(f"nested-key-{tag}", pa.MapArray.from_arrays([0, 1], nested, child.slice(0, 1)))

    for label_name, offsets in (("decreasing", [1, 0, 0]), ("repeated", [0, 0, 0])):
        unordered = pa.UnionArray.from_dense(tags, pa.array(offsets, pa.int32()),
                                           [child.slice(0, 2), pa.array([""])], **names)
        batch = pa.record_batch({"x": unordered, "y": child})
        with pa.ipc.new_stream(str(target / f"phase18-{label_name}.arrow"), batch.schema) as writer:
            writer.write_batch(batch)
    for name, values in [
        ("view", pa.ListViewArray.from_arrays([0, 1], [2, 2], child)),
        ("largeview", pa.LargeListViewArray.from_arrays([0, 1], [2, 2], child)),
        ("large", pa.LargeListArray.from_arrays([0, 2, 3], child)),
        ("fixed", pa.FixedSizeListArray.from_arrays(child, 1)),
        ("map", pa.array([[(0, 1), (0, 0)], [(1, 2)]], pa.map_(pa.int32(), pa.int32()))),
        ("dense", dense),
        ("sparse", sparse),
        ("replay", pa.ListViewArray.from_arrays([1, 0], [2, 2], dense)),
    ]:
        filename = f"phase18-{name}.json"
        (target / filename).write_bytes((contracts / filename).read_bytes())
        batch = pa.record_batch({"x": values})
        with pa.ipc.new_stream(str(target / f"phase18-{name}.arrow"), batch.schema) as writer:
            writer.write_batch(batch)


def phase17(target: Path) -> None:
    """Build IPC directly with PyArrow, including slots the decoder must skip."""
    import struct

    root = Path(__file__).resolve().parents[2]
    reference = (root / "docs/phases/fixtures/0.16.0-order.contract.json").read_bytes()
    assert sha256(reference).hexdigest() == "362a8f35f1ecc0ac388fefc1885ab835669cab10f24f890b87439cd68ff7d8ea"
    (target / "phase17-reference.json").write_bytes(reference)
    (target / "phase17-scalars.json").write_bytes((root / "tests/fixtures/phase17-scalars.json").read_bytes())

    def write(label, *batches):
        with pa.ipc.new_stream(str(target / f"phase17-{label}.arrow"), batches[0].schema) as writer:
            for batch in batches:
                writer.write_batch(batch)

    strings = ["123456789012", "1234567890123", "9007199254740993", "0", "18446744073709551616", "bad"]
    values = pa.array(strings, pa.string_view())
    data = pa.record_batch({"order_id": values})
    first = data.slice(0, 3)
    extra = pa.array(["abcdefghijklm", "abc"], pa.string_view())
    for label, column in {
        "large-list": pa.LargeListArray.from_arrays([0, 1, 2], extra),
        "fixed-list": pa.FixedSizeListArray.from_arrays(extra, 1),
        "list-view": pa.ListViewArray.from_arrays([0, 1], [1, 1], extra),
        "large-list-view": pa.LargeListViewArray.from_arrays([0, 1], [1, 1], extra),
        "map": pa.MapArray.from_arrays([0, 1, 2], ["a", "b"], extra),
        "runs": pa.RunEndEncodedArray.from_arrays(pa.array([1, 2], pa.int16()), extra),
        "union": pa.UnionArray.from_sparse(pa.array([5, 5], pa.int8()), [extra], type_codes=[5]),
    }.items():
        batch = pa.record_batch({"ignored": column, "score": pa.array([1, 0], pa.int32()), "title": extra})
        batch.validate(full=True)
        write("ignored-" + label, batch)
    for label, kind, code in [("list-view", pa.list_view, "i"), ("large-list-view", pa.large_list_view, "q")]:
        for defect, start, size in [("offset", -1, 1), ("size", 0, -1), ("range", 1, 2)]:
            column = pa.Array.from_buffers(kind(extra.type), 2, [
                None, pa.py_buffer(struct.pack("<2" + code, 0, start)),
                pa.py_buffer(struct.pack("<2" + code, 1, size)),
            ], children=[extra])
            batch = pa.record_batch({"ignored": column, "score": pa.array([1, 1], pa.int32())})
            write("ignored-" + label + "-" + defect, batch)
    for width, end_type in [(2, pa.int16()), (4, pa.int32()), (8, pa.int64())]:
        runs = pa.RunEndEncodedArray.from_arrays(pa.array([2, 4], end_type), extra)
        batch = pa.record_batch({"ignored": runs, "score": pa.array([1, 2, 3, 4], pa.int32())})
        batch.validate(full=True)
        write(f"ignored-runs-{width}", batch)
        write(f"ignored-runs-sliced-{width}", batch.slice(1, 2))
    scores = pa.array([1, 2, 3], pa.int32())

    def ignore(label, column):
        write("ignored-" + label, pa.record_batch({"ignored": column, "score": scores}))

    for label, keys, bitmap in [("valid", (0, 1, 0), 7), ("masked", (0, 9, 1), 5),
                                ("high", (0, 1, 2), 7), ("negative", (0, -1, 1), 7)]:
        for width, kind, code in [(8, pa.int8(), "b"), (16, pa.int16(), "h"),
                                  (32, pa.int32(), "i"), (64, pa.int64(), "q")]:
            indices = pa.Array.from_buffers(kind, 3, [
                pa.py_buffer(bytes([bitmap])), pa.py_buffer(struct.pack("<3" + code, *keys))])
            ignore(f"dictionary-{label}-{width}", pa.DictionaryArray.from_arrays(indices, extra, safe=False))
    union = pa.dense_union([pa.field("t", extra.type), pa.field("n", pa.int32())], [5, 7])
    for label, ids, offsets in [("valid", (5, 7, 5), (0, 0, 1)), ("high", (5, 7, 5), (0, 0, 2)),
                                ("negative", (5, 7, 5), (-1, 0, 1)), ("id", (5, 6, 5), (0, 0, 1))]:
        ignore("dense-" + label, pa.Array.from_buffers(union, 3, [
            None, pa.py_buffer(struct.pack("<3b", *ids)), pa.py_buffer(struct.pack("<3i", *offsets)),
        ], children=[extra, pa.array([1], pa.int32())]))
    children = [pa.array(["abcdefghijklm", "abc", "d"], pa.string_view()), scores]
    sparse = pa.sparse_union([pa.field("t", extra.type), pa.field("n", pa.int32())], [5, 7])
    for label, ids in [("valid", (5, 7, 5)), ("id", (5, 6, 5))]:
        ignore("sparse-" + label, pa.Array.from_buffers(
            sparse, 3, [None, pa.py_buffer(struct.pack("<3b", *ids))], children=children))
    # The second batch needs the values added by a delta or a replacement.
    grown = [pa.record_batch({
        "ignored": pa.DictionaryArray.from_arrays(pa.array(keys, pa.int8()), pa.array(words)),
        "score": scores,
    }) for keys, words in [([0, 1, 0], ["a", "b"]), ([0, 2, 1], ["a", "b", "c"])]]
    for label, deltas in [("delta", True), ("replacement", False)]:
        options = pa.ipc.IpcWriteOptions(emit_dictionary_deltas=deltas)
        with pa.ipc.new_stream(str(target / f"phase17-ignored-dictionary-{label}.arrow"),
                               grown[0].schema, options=options) as writer:
            for batch in grown:
                writer.write_batch(batch)
    delta_path = target / "phase17-ignored-dictionary-delta.arrow"
    frames = list(pa.ipc.MessageReader.open_stream(pa.py_buffer(delta_path.read_bytes())))
    assert [frame.type for frame in frames] == ["schema", "dictionary", "record batch", "dictionary", "record batch"]
    (target / "phase17-ignored-dictionary-orphan-delta.arrow").write_bytes(
        b"".join(frames[index].serialize().to_pybytes() for index in (0, 3, 4)) + bytes.fromhex("ffffffff00000000")
    )
    shrunk = pa.DictionaryArray.from_arrays(pa.array([0, 1, 0], pa.int8()), pa.array(["a"]), safe=False)
    write("ignored-dictionary-shrunk", grown[0], pa.record_batch({"ignored": shrunk, "score": scores}))
    write("runs-before-view", pa.record_batch({
        "runs": pa.RunEndEncodedArray.from_arrays(pa.array([6], pa.int16()), pa.array([1], pa.int32())),
        "order_id": values,
    }))
    write("first", first)
    write("split", first, data.slice(3))
    write("empty", first, data.slice(0, 0), data.slice(3))
    write("late", first, data.slice(3, 1), pa.record_batch({"order_id": pa.array(strings[4:], pa.string_view())}))
    late = target / "phase17-late.arrow"
    raw = bytearray(late.read_bytes())
    slot = struct.pack("<i4sii", 20, b"1844", 0, 0)
    assert raw.count(slot) == 1
    raw[raw.index(slot) + 12] = 1
    late.write_bytes(raw)
    write("scalars", pa.record_batch({
        "absent": pa.nulls(3),
        "half": pa.array([-0., -1., float("inf")], pa.float16()),
        "code": pa.array([b"AB", b"A\0", None], pa.binary(2)),
        "blob": pa.array([b"", b"\0\xff" * 6, b"x" * 13], pa.binary_view()),
        "title": pa.array(["é" * 6, "é" * 6 + "x", "ok"], pa.string_view()),
    }))
    span = b"1" * 13
    slot = struct.pack("<i4sii", 13, span[:4], 0, 0)
    items = pa.Array.from_buffers(pa.string_view(), 2, [None, pa.py_buffer(slot * 2), pa.py_buffer(span)])
    # Different variadic counts, a nonzero buffer index, and a trailing scalar.
    second = struct.pack("<i4sii", 13, b"2222", 1, 1)
    multi = pa.Array.from_buffers(pa.string_view(), 2, [
        None, pa.py_buffer(slot + second), pa.py_buffer(span), pa.py_buffer(b"_" + b"2" * 13),
    ])
    write("counts", pa.record_batch({
        "discard": items, "order_id": multi, "score": pa.array([1, 0], pa.int32()),
    }))
    write("items", pa.record_batch({"items": pa.ListArray.from_arrays([0, 2], items)}))
    for name, kind in [("text", pa.string_view()), ("bytes", pa.binary_view())]:
        for label, second in [
            ("control", struct.pack("<i12s", 1, b"2")),
            ("padding", struct.pack("<i12s", 1, b"2\1")),
            ("span", struct.pack("<i4sii", 13, span[:4], 0, 1)),
            ("utf8", struct.pack("<i12s", 1, b"\xff")),
        ]:
            slots = struct.pack("<i12s", 1, b"1") + second
            for bits in (1, 3):
                column = pa.Array.from_buffers(kind, 2, [
                    pa.py_buffer(bytes([bits])), pa.py_buffer(slots), pa.py_buffer(span),
                ])
                key = f"{name}-{label}-{bits}"
                write(key, pa.record_batch({"x": column}))
                assert slots in (target / f"phase17-{key}.arrow").read_bytes()


def original(path: Path, target: Path) -> None:
    content = path.read_bytes()
    assert sha256(content).hexdigest() == ARCHIVE_SHA256
    with zipfile.ZipFile(BytesIO(content)) as archive:
        assert sorted(archive.namelist()) == [
            "invalid.arrow", "manifest.json", "model.py", "order.contract.json", "valid.arrow",
        ]
        manifest = json.loads(archive.read("manifest.json"))
        for entry in (manifest["artifact"], *manifest["cases"]):
            assert sha256(archive.read(entry["path"])).hexdigest() == entry["sha256"]
        archive.extractall(target)


def fixed(data_type, values, width):
    """Build exact fixed-width coefficient buffers, independent of decimal rescaling."""
    content = b"".join(value.to_bytes(width, byteorder="little", signed=True) for value in values)
    return pa.Array.from_buffers(data_type, len(values), [None, pa.py_buffer(content)])


def guide_examples(target: Path) -> None:
    """Generate Node example inputs, keeping the archived 14B contract intact."""
    guides = Path(__file__).resolve().parents[2] / "docs/guide"
    for name, output in (("CONTRACTS.md", target / "guide"), ("NODE.md", target)):
        page = (guides / name).read_text(encoding="utf-8")
        exporter = re.search(r"^```python\n(.*?)^```", page, re.M | re.S)
        assert exporter, name
        output.mkdir(exist_ok=True)
        subprocess.run([sys.executable, "-I", "-c", exporter[1]], cwd=output, check=True)


def loader_cases(target: Path) -> None:
    order = (target / "order.contract.json").read_bytes()
    unnamed = json.loads(order)
    unnamed["model_name"] = ""
    plan = lc.load_contract(json.dumps(unnamed).encode())
    assert plan.model_name == ""
    (target / "unnamed.json").write_bytes(lc.export_contract(plan))

    # Keep the original spellings since export can omit explicit base families.
    accepted, rejected = [], []
    for name in ("root-true", "root-false", "nested-base", "nested-arrow", "field-arrow", "decimal-arrow"):
        artifact = json.loads(order)
        artifact["model_name"] = name
        artifact["family"] = "arrow"
        root = artifact["root"]
        if name.startswith("root-"):
            root["typed_dict"] = name == "root-true"
        else:
            nested = root["fields"][2]["type"]["item"]["type"]
            nested["typed_dict"] = True
            field = nested["fields"][0]
            if name == "nested-base":
                nested["family"] = field["family"] = "base"
            elif name == "nested-arrow":
                nested["family"] = "arrow"
            elif name == "field-arrow":
                field["family"] = "arrow"
            else:
                exact = json.loads((target / "exact.json").read_bytes())
                nested["fields"] = [f for f in exact["root"]["fields"] if f["name"] in ("d128", "d256")]
        try:
            lc.load_contract(json.dumps(artifact).encode())
        except lc.SchemaError:
            rejected.append(artifact)
        else:
            accepted.append(artifact)
    assert [case["model_name"] for case in accepted] == ["nested-base", "decimal-arrow"]
    (target / "typed-dict.json").write_text(json.dumps({"accepted": accepted, "rejected": rejected}), encoding="utf-8")


def extra(target: Path) -> None:
    manifest = []

    def save(name, model, columns, findings, *, predicates=(), dataset_rules=(), names=None):
        plan = model.compile(predicates=predicates, dataset_rules=dataset_rules)
        artifact = lc.export_contract(plan)
        if names is None:
            names = tuple(model.__annotations__)
        table = pa.Table.from_arrays(columns, names=names)
        if name == "exact":
            with pa.ipc.new_stream(str(target / "phase16-wide.arrow"), table.schema) as writer:
                writer.write_table(table.slice(0, 1))
        batches = table.to_batches(max_chunksize=2)
        output = pa.BufferOutputStream()
        with pa.ipc.new_stream(output, table.schema) as writer:
            for batch in batches:
                writer.write_batch(batch)
        stream = output.getvalue().to_pybytes()
        for cap in (0, 1, 100, 101):
            # The published C Data reader requires aligned exact buffers.
            # IPC itself permits the weaker alignment handled by the Node path.
            alignment = pa.ipc.IpcReadOptions(ensure_alignment=pa.ipc.Alignment.At64Byte)
            with pa.ipc.open_stream(stream, options=alignment) as source:
                report = lc.arrow.read(source).validate(lc.load_contract(artifact), options=lc.ValidationOptions(max_errors=cap))
            assert (report.rows_examined, report.error_count) == (table.num_rows, len(findings)), (name, report)
            actual = [[e.row, list(e.path), e.code] for e in report.errors]
            assert actual == findings[:cap], (name, actual, findings[:cap])
        (target / f"{name}.json").write_bytes(artifact)
        (target / f"{name}.arrow").write_bytes(stream)
        manifest.append({"name": name, "rows": table.num_rows, "findings": findings})

    class Primitive(lc.arrow.Model):
        flag: Annotated[bool, lc.Eq(True)]
        i8: Annotated[lc.Int8, lc.Ge(0)]
        i16: Annotated[lc.Int16, lc.Ge(0)]
        i32: Annotated[lc.Int32, lc.Ge(0)]
        i64: Annotated[lc.Int64, lc.Ge(0)]
        u8: Annotated[lc.UInt8, lc.Ge(1)]
        u16: Annotated[lc.UInt16, lc.Ge(1)]
        u32: Annotated[lc.UInt32, lc.Ge(1)]
        u64: Annotated[lc.UInt64, lc.Ge(2**64 - 1)]
        f32: Annotated[lc.Float32, lc.Eq(0.5)]
        f64: Annotated[lc.Float64, lc.Eq(-0.5)]
        text: Annotated[str, lc.MinLength(2), lc.Pattern("^[éa-z]+$")]
        large: Annotated[lc.arrow.LargeUtf8, lc.StartsWith("é")]
        blob: Annotated[bytes, lc.OneOf(b"\x00", b"\xff")]
        large_blob: Annotated[lc.arrow.LargeBinary, lc.ExactLength(1)]

    scalar_columns = [
        pa.array([True, False]),
        *(pa.array([1, -1], type=kind) for kind in (pa.int8(), pa.int16(), pa.int32(), pa.int64())),
        *(pa.array([1, 0], type=kind) for kind in (pa.uint8(), pa.uint16(), pa.uint32())),
        pa.array([2**64 - 1, 2**64 - 2], type=pa.uint64()),
        pa.array([0.5, 0.25], type=pa.float32()),
        pa.array([-0.5, float("inf")], type=pa.float64()),
        pa.array(["éa", "a"]),
        pa.array(["é", "a"], type=pa.large_string()),
        pa.array([b"\x00", b"wrong"], type=pa.binary()),
        pa.array([b"\xff", b"wrong"], type=pa.large_binary()),
    ]
    scalar_codes = [
        "not_equal", *["lower_bound"] * 8, "not_equal", "non_finite",
        "min_length", "prefix_mismatch", "not_in_set", "max_length",
    ]
    save("primitive", Primitive, scalar_columns,
         [[1, [name], code] for name, code in zip(Primitive.__annotations__, scalar_codes, strict=True)])

    class Exact(lc.arrow.Model):
        date32: Annotated[lc.Date32, lc.Ge(lc.Ticks(0))]
        date64: Annotated[lc.Date64, lc.Ge(lc.Ticks(0))]
        time32: Annotated[time, lc.Time32("ms"), lc.Ge(lc.Ticks(1))]
        time64: Annotated[time, lc.Time64("ns"), lc.Ge(lc.Ticks(1))]
        timestamp: Annotated[datetime, lc.Timestamp("ns", "America/New_York"), lc.Eq(lc.Ticks(-1))]
        duration: Annotated[timedelta, lc.Duration("us"), lc.Ge(lc.Ticks(1))]
        interval: Annotated[lc.MonthDayNanoInterval, lc.Component("days", lc.Ge(0))]
        d32: Annotated[Decimal, lc.arrow.Decimal32(8, -20), lc.Eq(lc.Coefficient(1))]
        d64: Annotated[Decimal, lc.arrow.Decimal64(18, 200), lc.Eq(lc.Coefficient(1))]
        d128: Annotated[Decimal, lc.arrow.Decimal128(20, -200), lc.Eq(lc.Coefficient(2**64 + 1))]
        d256: Annotated[Decimal, lc.arrow.Decimal256(76, 200), lc.Eq(lc.Coefficient(2**128 + 1))]

    exact_columns = [
        pa.array([0, -1], type=pa.date32()),
        pa.array([0, -86_400_000], type=pa.date64()),
        pa.array([1, 0], type=pa.time32("ms")),
        pa.array([1, 0], type=pa.time64("ns")),
        pa.array([-1, 0], type=pa.timestamp("ns", "America/New_York")),
        pa.array([1, 0], type=pa.duration("us")),
        pa.array([(1, 1, 5), (1, -1, 5)], type=pa.month_day_nano_interval()),
        fixed(pa.decimal32(8, -20), [1, 2], 4),
        fixed(pa.decimal64(18, 200), [1, 2], 8),
        fixed(pa.decimal128(20, -200), [2**64 + 1, 2**64], 16),
        fixed(pa.decimal256(76, 200), [2**128 + 1, 2**128], 32),
    ]
    exact_codes = ["lower_bound"] * 4 + ["not_equal", "lower_bound", "lower_bound"] + ["not_equal"] * 4
    save("exact", Exact, exact_columns,
         [[1, [name], code] for name, code in zip(Exact.__annotations__, exact_codes, strict=True)])

    temporal = {}
    temporal_columns = []
    for unit in ("s", "ms", "us", "ns"):
        for name, marker, dtype, host in (
            ("time", lc.Time32(unit) if unit in ("s", "ms") else lc.Time64(unit),
             pa.time32(unit) if unit in ("s", "ms") else pa.time64(unit), time),
            ("stamp", lc.Timestamp(unit, "UTC"), pa.timestamp(unit, "UTC"), datetime),
            ("span", lc.Duration(unit), pa.duration(unit), timedelta),
        ):
            temporal[f"{name}_{unit}"] = Annotated[host, marker, lc.Eq(lc.Ticks(1))]
            temporal_columns.append(pa.array([1, 2], type=dtype))
    TemporalUnits = type("TemporalUnits", (lc.arrow.Model,), {"__annotations__": temporal})
    save("temporal_units", TemporalUnits, temporal_columns,
         [[1, [name], "not_equal"] for name in temporal])

    limits = {}
    extreme_columns = []
    precision = 7
    for name, scale in (("minimum_scale", -(2**31)), ("maximum_scale", 2**31 - 1)):
        limits[name] = Annotated[Decimal, lc.arrow.Decimal128(precision, scale), lc.Eq(lc.Coefficient(1))]
        extreme_columns.append(fixed(pa.decimal128(precision, scale), [1, 2], 16))
    ExtremeScales = type("ExtremeScales", (lc.arrow.Model,), {"__annotations__": limits})
    save("extreme_decimal_scales", ExtremeScales, extreme_columns,
         [[1, [name], "not_equal"] for name in limits])

    class Encoded(lc.arrow.Model):
        dictionary: Annotated[lc.Int64, lc.arrow.Dictionary(lc.Int16), lc.Ge(1)]
        runs: Annotated[lc.Int64, lc.arrow.RunEndEncoded(lc.Int32), lc.Ge(1)]

    dictionary = pa.DictionaryArray.from_arrays(pa.array([0, 1, None, 0], type=pa.int16()), pa.array([1, 0]))
    runs = pa.RunEndEncodedArray.from_arrays(pa.array([2, 4], type=pa.int32()), pa.array([0, 1]))
    save("encoded", Encoded, [dictionary, runs], [
        [0, ["runs"], "lower_bound"],
        [1, ["dictionary"], "lower_bound"],
        [1, ["runs"], "lower_bound"],
        [2, ["dictionary"], "null_not_allowed"],
    ])

    physical = {}
    encoded_columns = []
    widths = (
        ("int8", lc.Int8, pa.int8), ("int16", lc.Int16, pa.int16),
        ("int32", lc.Int32, pa.int32), ("int64", lc.Int64, pa.int64),
        ("uint8", lc.UInt8, pa.uint8), ("uint16", lc.UInt16, pa.uint16),
        ("uint32", lc.UInt32, pa.uint32), ("uint64", lc.UInt64, pa.uint64),
    )
    for name, width, dtype in widths:
        physical[f"dict_{name}"] = Annotated[lc.Float32, lc.arrow.Dictionary(width), lc.Ge(1.0)]
        encoded_columns.append(pa.DictionaryArray.from_arrays(
            pa.array([0, 1, 0, 0], type=dtype()), pa.array([1.0, 0.0], type=pa.float32()),
        ))
    for name, width, dtype in widths[1:4]:
        physical[f"runs_{name}"] = Annotated[bool, lc.arrow.RunEndEncoded(width), lc.Eq(True)]
        encoded_columns.append(pa.RunEndEncodedArray.from_arrays(
            pa.array([1, 2, 4], type=dtype()), pa.array([True, False, True]),
        ))
    EncodedWidths = type("EncodedWidths", (lc.arrow.Model,), {"__annotations__": physical})
    save("encoded_widths", EncodedWidths, encoded_columns,
         [[1, [name], "not_equal" if name.startswith("runs_") else "lower_bound"] for name in physical])

    wrong_families = []
    for fixture, field_name in (
        ("encoded", "dictionary"), ("encoded", "runs"), ("exact", "d32"), ("primitive", "large"),
    ):
        for scope in ("root", "field"):
            artifact = json.loads((target / f"{fixture}.json").read_bytes())
            artifact["model_name"] = f"{fixture}-{field_name}-{scope}"
            field = next(field for field in artifact["root"]["fields"] if field["name"] == field_name)
            artifact["root"]["fields"] = [field]
            if scope == "root":
                artifact["family"] = "base"
                del field["family"]
            else:
                field["family"] = "base"
            try:
                lc.load_contract(json.dumps(artifact).encode())
            except lc.SchemaError:
                wrong_families.append(artifact)
            else:
                raise AssertionError("Python accepted an Arrow declaration outside its family")
    (target / "invalid-families.json").write_text(json.dumps(wrong_families) + "\n", encoding="utf-8")

    # The middle fields only participate in source binding. Reaching the
    # trailing field in both batches checks the node and buffer cursors.
    class Projected(lc.ValidationModel, extra="ignore"):
        first: Annotated[lc.Int32, lc.Gt(0)]
        last: Annotated[lc.Int32, lc.Gt(0)]

    class Strict(lc.ValidationModel):
        first: Annotated[lc.Int32, lc.Gt(0)]
        last: Annotated[lc.Int32, lc.Gt(0)]

    class Text(lc.ValidationModel):
        name: str

    opaque = {
        "dictionary": pa.array(["a", "b", None, "b"]).dictionary_encode(),
        "view": pa.array(["a", "a long string outside a view", None, "b"], type=pa.string_view()),
        "map": pa.array([[("x", 1)], [], None, [("y", 2)]], type=pa.map_(pa.string(), pa.int32())),
        "half": pa.array([0.5, 1.0, None, 2.0], type=pa.float16()),
        "nothing": pa.nulls(4),
        "fixed_list": pa.array([[1, 2], [2, 3], [4, 5], [6, 7]], type=pa.list_(pa.int32(), 2)),
        "fixed_binary": pa.array([b"abc", None, b"def", b"ghi"], type=pa.binary(3)),
        "large_list": pa.array([[1], [], None, [3, 4]], type=pa.large_list(pa.int32())),
    }
    save("projected", Projected, [
        pa.array([1, 2, 0, 4], type=pa.int32()), *opaque.values(),
        pa.array([1, 0, 3, -1], type=pa.int32()),
    ], [[1, ["last"], "lower_bound"], [2, ["first"], "lower_bound"], [3, ["last"], "lower_bound"]],
        names=("first", *opaque, "last"))
    with pa.ipc.open_stream((target / "projected.arrow").read_bytes()) as source:
        report = lc.arrow.read(source).validate(Strict)
        assert report.stage == "metadata" and report.rows_examined == 0
        assert [issue.code for issue in report.errors] == ["extra_field"] * len(opaque)
    for key in ("dictionary", "view"):
        table = pa.table({"name": opaque[key]})
        report = lc.arrow.read(table).validate(Text)
        assert report.stage == "metadata" and [issue.code for issue in report.errors] == ["physical_type"]
        with pa.ipc.new_stream(str(target / f"mismatch-{key}.arrow"), table.schema) as writer:
            writer.write_table(table)

    class Rules(lc.ValidationModel):
        left: Annotated[int, lc.Alias("l", accept=("alternative",))]
        right: int

    left = lc.FieldRef("left")
    right = lc.FieldRef("right")
    save("rules", Rules, [pa.array([1, 3, 2]), pa.array([2, 2, 3])], [
        [1, [], "predicate_failed"], [2, ["left"], "not_monotonic"],
    ], names=("alternative", "right"),
        predicates=(lc.RowPredicate("less", lc.Compare(left, "<", right)),),
        dataset_rules=(lc.Monotonic("ordered", left),))
    with pa.ipc.open_stream((target / "valid.arrow").read_bytes()) as source:
        model = lc.load_contract((target / "order.contract.json").read_bytes())
        report = lc.arrow.read(source).validate(model)
        assert report.valid and report.rows_examined == 1
    (target / "extra.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    original(args.archive, args.out)
    extra(args.out)
    phase16(args.out)
    phase17(args.out)
    phase18(args.out)
    phase19(args.out)
    phase20(args.out)
    loader_cases(args.out)
    guide_examples(args.out)
