"""Replay Arrow 26.0.1 extension cases on both installed bindings.

Run with python -I from a directory containing node_modules/licanius. Reuse
the 0.19 cap, summary, escalation, budget and contract replay checks.
"""

import hashlib
import runpy
import subprocess
from pathlib import Path
from random import Random
from tempfile import TemporaryFile
from typing import Annotated

import licanius as lc
import pyarrow as pa
from licanius import arrow


class Entry(arrow.Model):
    payload: arrow.Json(lc.Utf8)
    id: arrow.Uuid
    flag: Annotated[arrow.Bool8, lc.Eq(True)]
    blob: arrow.Opaque(lc.Binary, vendor_name="v", type_name="t")
    pair: arrow.FixedShapeTensor(lc.Int32, shape=(1, 2))
    image: arrow.VariableShapeTensor(lc.Int32, rank=2, uniform_shape=(2, None))
    time: arrow.TimestampWithOffset("ms")


def marked(field, kind, ty, metadata=""):
    return pa.field(
        field,
        ty,
        metadata={
            b"ARROW:extension:name": ("arrow." + kind).encode(),
            b"ARROW:extension:metadata": metadata.encode(),
        },
    )


def layouts():
    tensor = pa.struct(
        [("data", pa.list_(pa.int32())), ("shape", pa.list_(pa.int32(), 2))]
    )
    stamp = pa.struct(
        [
            pa.field("timestamp", pa.timestamp("ms", "UTC"), False),
            pa.field("offset_minutes", pa.int16(), False),
        ]
    )
    ty = pa.struct(
        [
            marked("payload", "json", pa.string(), '{"future":true}'),
            marked("id", "uuid", pa.binary(16)),
            marked("flag", "bool8", pa.int8()),
            marked(
                "blob", "opaque", pa.binary(), '{"type_name":"t","vendor_name":"v"}'
            ),
            marked(
                "pair", "fixed_shape_tensor", pa.list_(pa.int32(), 2), '{"shape":[1,2]}'
            ),
            marked(
                "image", "variable_shape_tensor", tensor, '{"uniform_shape":[2,null]}'
            ),
            marked("time", "timestamp_with_offset", stamp),
        ]
    )
    good = ("null", bytes(16), -128, b"", [1, 2], ([1, 2], [2, 1]), (0, -32768))
    bad = ("[1,]", None, 0, None, [1, None], ([1], [2, 1]), (0, None))
    problems = [
        (["payload"], "invalid_json"),
        (["id"], "null_not_allowed"),
        (["flag"], "not_equal"),
        (["blob"], "null_not_allowed"),
        (["pair", 1], "null_not_allowed"),
        (["image"], "invalid_tensor_shape"),
        (["time", "offset_minutes"], "null_not_allowed"),
    ]
    rows = [good, bad, good, bad]
    entries = pa.array(rows, ty)
    yield "struct", Entry, entries, [[], problems, [], problems]
    yield (
        "list",
        list[Entry] | None,
        pa.array([[good], [good, bad], None, []], pa.list_(ty)),
        [[], [([1, *path], code) for path, code in problems], [], []],
    )
    yield (
        "map",
        arrow.Map[lc.Int32, Entry],
        pa.array([[(0, good)], [(0, bad)], [], [(1, good)]], pa.map_(pa.int32(), ty)),
        [[], [([0, "value", *path], code) for path, code in problems], [], []],
    )
    item = Annotated[Entry, arrow.Variant(7, "entry")]
    other = Annotated[lc.Int32, arrow.Variant(2, "other")]
    ids = pa.array([7, 2, 7, 7], pa.int8())
    values = pa.array([1, 2, 3, 4], pa.int32())
    for layout, variant in [("dense", arrow.DenseUnion), ("sparse", arrow.SparseUnion)]:
        args = {
            "children": [entries, values],
            "field_names": ["entry", "other"],
            "type_codes": [7, 2],
        }
        # Row 1 has an invalid, unreachable payload in the sparse layout.
        union = (
            pa.UnionArray.from_dense(ids, pa.array(range(4), pa.int32()), **args)
            if layout == "dense"
            else pa.UnionArray.from_sparse(ids, **args)
        )
        yield (
            layout,
            variant[item, other],
            union,
            [[], [], [], [(["entry", *path], code) for path, code in problems]],
        )


def cases(replay):
    rng = Random(200020)
    for name, annotation, values, outcomes in layouts():
        yield name, annotation, values, outcomes
        for chain in ("D", "R", "RD", "DR"):
            for case in range(12):
                marker, key, end = replay["storage"](chain, case)
                data, logical = replay["encode"](rng, chain, values, outcomes, key, end)
                start = rng.randrange(len(logical))
                length = rng.randint(1, len(logical) - start)
                yield (
                    f"{name}-{chain}-{case}",
                    Annotated[annotation, marker],
                    data.slice(start, length),
                    logical[start : start + length],
                )


def main():
    previous = Path(__file__).with_name("qualify_phase19.py")
    replay = runpy.run_path(str(previous))
    digest = hashlib.sha256()
    with TemporaryFile() as output:
        for number, (name, annotation, array, logical) in enumerate(cases(replay)):
            expected = [
                [i, ["x", *path], code]
                for i, issues in enumerate(logical)
                for path, code in issues
            ]
            for split in (0, 1):
                replay["check"](
                    output,
                    digest,
                    2 * number + split,
                    name,
                    annotation,
                    array,
                    expected,
                    len(expected),
                    None,
                )
        print(
            "Python cases",
            2 * (number + 1),
            "fixture digest",
            digest.hexdigest(),
            flush=True,
        )
        output.seek(0)
        subprocess.run(["node", previous.with_suffix(".cjs")], stdin=output, check=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    main()
