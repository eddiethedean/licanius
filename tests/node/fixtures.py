"""Prepare the released 14B archive and independent Arrow transport cases."""

from __future__ import annotations

import argparse
from decimal import Decimal
from datetime import datetime, time, timedelta
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from typing import Annotated
import zipfile

import licanius as lc
import pyarrow as pa

ARCHIVE_SHA256 = "81f986056717a12538c2bf3b45f5db3af46c92577ae2c6b6f9c039e7e4cf8463"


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


def extra(target: Path) -> None:
    manifest = []

    def save(name, model, columns, findings, *, predicates=(), dataset_rules=(), names=None, batches=None):
        plan = model.compile(predicates=predicates, dataset_rules=dataset_rules)
        artifact = lc.export_contract(plan)
        if names is None:
            names = tuple(model.__annotations__)
        table = pa.Table.from_arrays(columns, names=names)
        if batches is None:
            batches = table.to_batches(max_chunksize=2)
        output = pa.BufferOutputStream()
        with pa.ipc.new_stream(output, table.schema) as writer:
            for batch in batches:
                writer.write_batch(batch)
        stream = output.getvalue().to_pybytes()
        for cap in (0, 1, 100, 101):
            with pa.ipc.open_stream(stream) as source:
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
    (target / "extra.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    original(args.archive, args.out)
    extra(args.out)
