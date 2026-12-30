"""Replay handwritten logical outcomes on installed Python and Node packages.

Run with python -I from the directory containing node_modules/licanius.
Only the small oracle expands references. Large runs use closed-form counts.
"""

import base64
import hashlib
import itertools
import json
import subprocess
from collections import Counter
from datetime import datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from random import Random
from tempfile import TemporaryFile
from typing import Annotated

import licanius as lc
import pyarrow as pa
from licanius import arrow

Positive = Annotated[lc.Int32, lc.Gt(0)]
Qty = Annotated[Positive, arrow.Variant(7, "qty")]
Label = Annotated[lc.Utf8, arrow.Variant(2, "label"), lc.MinLength(1)]


class Pair(arrow.Model):
    a: Positive
    b: Positive


def scalar_layouts():
    for name in (
        "Int8",
        "Int16",
        "Int32",
        "Int64",
        "UInt8",
        "UInt16",
        "UInt32",
        "UInt64",
        "Float32",
        "Float64",
    ):
        yield getattr(lc, name), getattr(pa, name.lower())(), 1
    yield lc.Bool, pa.bool_(), True
    yield arrow.Float16, pa.float16(), 1.0
    yield arrow.LargeUtf8, pa.large_string(), "é"
    yield arrow.Utf8View, pa.string_view(), "external payload"
    yield bytes, pa.binary(), b"x"
    yield arrow.LargeBinary, pa.large_binary(), b"x"
    yield arrow.BinaryView, pa.binary_view(), b"external payload"
    yield Annotated[bytes, arrow.FixedSizeBinary(2)], pa.binary(2), b"xy"
    yield lc.Date32, pa.date32(), 1
    yield lc.Date64, pa.date64(), 86400000
    yield Annotated[time, lc.Time32("ms")], pa.time32("ms"), 1
    yield Annotated[time, lc.Time64("ns")], pa.time64("ns"), 1
    yield (
        Annotated[datetime, lc.Timestamp("us", timezone="UTC")],
        pa.timestamp("us", tz="UTC"),
        1,
    )
    yield Annotated[timedelta, lc.Duration("ns")], pa.duration("ns"), 1
    yield lc.MonthDayNanoInterval, pa.month_day_nano_interval(), (1, 2, 3)
    for width in (32, 64, 128, 256):
        descriptor = getattr(arrow, f"Decimal{width}")(7, 2)
        yield (
            Annotated[Decimal, descriptor],
            getattr(pa, f"decimal{width}")(7, 2),
            Decimal("1.20"),
        )


def layouts():
    """Each entry pairs an original physical slot with its ordered failures."""
    null = [([], "null_not_allowed")]
    yield "null", arrow.Null, pa.nulls(2), [null, null]
    for declaration, kind, value in scalar_layouts():
        yield str(kind), declaration, pa.array([None, value], kind), [null, []]
    bad = "lower_bound"
    yield (
        "text",
        Annotated[str, lc.MinLength(2)],
        pa.array(["é", "ok"]),
        [[([], "min_length")], []],
    )
    yield "number", Positive, pa.array([0, 2], pa.int32()), [[([], bad)], []]
    yield (
        "struct",
        Pair,
        pa.StructArray.from_arrays(
            [pa.array([0, 2], pa.int32()), pa.array([2, 0], pa.int32())],
            names=["a", "b"],
        ),
        [[(["a"], bad)], [(["b"], bad)]],
    )
    for name, declaration, kind in [
        ("list", list[Positive], pa.list_(pa.int32())),
        ("large", arrow.LargeList[Positive], pa.large_list(pa.int32())),
        (
            "fixed",
            Annotated[list[Positive], arrow.FixedSizeList(2)],
            pa.list_(pa.int32(), 2),
        ),
        ("view", arrow.ListView[Positive], pa.list_view(pa.int32())),
        ("large_view", arrow.LargeListView[Positive], pa.large_list_view(pa.int32())),
    ]:
        yield (
            name,
            declaration,
            pa.array([[2, 0], [0, 2]], kind),
            [[([1], bad)], [([0], bad)]],
        )
    yield (
        "map",
        arrow.Map[Positive, Positive],
        pa.array([[(0, 1), (0, 0)], [(1, 2)]], pa.map_(pa.int32(), pa.int32())),
        [[([0, "key"], bad), ([1, "key"], bad), ([1, "value"], bad)], []],
    )
    tags = pa.array([7, 2], pa.int8())
    fields = {"field_names": ["qty", "label"], "type_codes": [7, 2]}
    dense = pa.UnionArray.from_dense(
        tags,
        pa.array([0, 0], pa.int32()),
        [pa.array([0], pa.int32()), pa.array([""])],
        **fields,
    )
    sparse = pa.UnionArray.from_sparse(
        tags, [pa.array([0, -1], pa.int32()), pa.array(["", ""])], **fields
    )
    outcomes = [[(["qty"], bad)], [(["label"], "min_length")]]
    yield "dense", arrow.DenseUnion[Qty, Label], dense, outcomes
    yield "sparse", arrow.SparseUnion[Qty, Label], sparse, outcomes


def storage(chain, case):
    key = ("Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32", "UInt64")[
        case % 8
    ]
    end = ("Int16", "Int32", "Int64")[case % 3]
    layers = [
        arrow.Dictionary(getattr(lc, key))
        if c == "D"
        else arrow.RunEndEncoded(getattr(lc, end))
        for c in chain
    ]
    return (
        layers[0] if len(layers) == 1 else arrow.EncodingChain(*layers),
        getattr(pa, key.lower())(),
        getattr(pa, end.lower())(),
    )


def encode(rng, chain, values, logical, key, end):
    for layer in reversed(chain):
        if layer == "D":
            keys = [rng.randrange(len(logical)) for _ in range(6)]
            values = pa.DictionaryArray.from_arrays(pa.array(keys, key), values)
            logical = [logical[k] for k in keys]
        else:
            ends, expanded = [], []
            for item in logical:
                expanded.extend([item] * rng.randint(1, 4))
                ends.append(len(expanded))
            values = pa.RunEndEncodedArray.from_arrays(pa.array(ends, end), values)
            logical = expanded
    return values, logical


def small_cases():
    rng = Random(190019)
    for name, annotation, values, outcomes in layouts():
        for chain in ("D", "R", "RD", "DR"):
            for case in range(100):
                marker, key, end = storage(chain, case)
                array, logical = encode(rng, chain, values, outcomes, key, end)
                start = rng.randrange(len(logical))
                length = rng.randint(1, len(logical) - start)
                expected = [
                    [row, ["x", *path], code]
                    for row, issues in enumerate(logical[start : start + length])
                    for path, code in issues
                ]
                yield (
                    f"{name}-{chain}-{case}",
                    Annotated[annotation, marker],
                    array.slice(start, length),
                    expected,
                    len(expected),
                    None,
                )


def nested_cases():
    rng = Random(190019)
    for chain in ("D", "R", "RD", "DR"):
        for case in range(100):
            marker, key, end = storage(chain, case)
            child, logical = encode(
                rng, chain, pa.array([2, 0], pa.int32()), [2, 0], key, end
            )
            split = rng.randrange(len(child) + 1)
            items = pa.ListArray.from_arrays([0, split, len(child)], child)
            rows = [logical[:split], logical[split:]]
            keys = [1, 0, 1]
            outer = pa.DictionaryArray.from_arrays(pa.array(keys, key), items)
            expected = [
                [i, ["x", j], "lower_bound"]
                for i, k in enumerate(keys)
                for j, value in enumerate(rows[k])
                if value == 0
            ]
            outer_marker, _, _ = storage("D", case)
            yield (
                f"items-{chain}-{case}",
                Annotated[list[Annotated[Positive, marker]], outer_marker],
                outer,
                expected,
                len(expected),
                None,
            )


def large_cases():
    for n in (1000, 2_000_000_000):

        def run(values, n=n):
            return pa.RunEndEncodedArray.from_arrays(pa.array([n], pa.int32()), values)

        marker = arrow.RunEndEncoded(lc.Int32)
        for name, kind, declaration, value in [
            ("list", pa.list_(pa.int32()), list[Positive], []),
            ("map", pa.map_(pa.int32(), pa.int32()), arrow.Map[Positive, Positive], []),
        ]:
            arr = run(pa.array([value], kind))
            yield f"empty-{name}-{n}", Annotated[declaration, marker], arr, [], 0, 0
            prefix = [[i, ["x"], "min_length"] for i in range(100)]
            yield (
                f"short-{name}-{n}",
                Annotated[declaration, marker, lc.MinLength(1)],
                arr,
                prefix,
                n,
                0,
            )
        zeros = pa.array([0], pa.int32())
        for name, declaration, child in [
            ("list", list[Positive], pa.array([None], pa.list_(pa.int32()))),
            (
                "struct",
                Pair,
                pa.StructArray.from_arrays(
                    [zeros, zeros], names=["a", "b"], mask=pa.array([True])
                ),
            ),
        ]:
            prefix = [[i, ["x"], "null_not_allowed"] for i in range(100)]
            yield (
                f"null-{name}-{n}",
                Annotated[declaration, marker],
                run(child),
                prefix,
                n,
                0,
            )
            yield (
                f"nullable-{name}-{n}",
                Annotated[declaration | None, marker],
                run(child),
                [],
                0,
                0,
            )
        pair = run(pa.StructArray.from_arrays([zeros, zeros], names=["a", "b"]))
        prefix = [
            [i, ["x", field], "lower_bound"] for i in range(50) for field in ("a", "b")
        ]
        yield f"pair-{n}", Annotated[Pair, marker], pair, prefix, 2 * n, 0


def check(output, digest, number, name, annotation, array, expected, total, visits):
    model = type(
        "Sample", (arrow.Model,), {"__annotations__": {"x": annotation}}
    ).compile()
    batch = pa.record_batch({"x": array})
    check_batch(output, digest, number, name, model, batch, expected, total, visits)


def check_batch(output, digest, number, name, model, batch, expected, total, visits):
    contract = lc.export_contract(model)
    assert lc.export_contract(lc.load_contract(contract)) == contract
    batches = [batch]
    if number % 2 and visits is None:
        split = len(batch) // 2
        batches = [batch.slice(0, split), batch.slice(split, 0), batch.slice(split)]
    source = pa.Table.from_batches(batches) if number % 2 else batch
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, batch.schema) as stream:
        for part in batches:
            stream.write_batch(part)
    data = sink.getvalue().to_pybytes()
    digest.update(hashlib.sha256(contract).digest())
    digest.update(hashlib.sha256(data).digest())
    caps = [0, 1, 2, 100, 500] if visits is None else [0, 1, 100]
    summary = Counter(issue[2] for issue in expected)
    if total > len(expected):
        summary[expected[0][2]] = total
    for cap in caps:
        for summarize in [True, False] if visits == 0 else [True]:
            options = lc.ValidationOptions(max_errors=cap, summarize=summarize)
            report = arrow.read(
                source,
                workers=1 + number % 2,
                max_logical_visits=0 if visits == 0 else 16777216,
            ).validate(model, options=options)
            assert (
                report.status == ("invalid" if total else "valid")
                and report.stage == "data"
            ), name
            assert report.rows_examined == len(batch) and report.error_count == total, (
                name
            )
            assert report.truncated == (cap < total), name
            assert [[e.row, list(e.path), e.code] for e in report.errors] == expected[
                :cap
            ], name
            if name == "groups":
                assert [e.rule_id for e in report.errors] == [
                    None,
                    "orders",
                    None,
                    "orders",
                ][:cap]
            if number % 100 == 0 and cap == 1 and summarize:
                size = report.workspace.managed_bytes
                for budget in (0, size - 1, size):
                    try:
                        retry = arrow.read(
                            source,
                            workers=1,
                            max_logical_visits=0 if visits == 0 else 16777216,
                        ).validate(
                            model,
                            options=lc.ValidationOptions(
                                max_errors=cap,
                                summarize=True,
                                max_workspace_bytes=budget,
                            ),
                        )
                    except lc.MemoryBudgetError:
                        assert budget < size, name
                    else:
                        assert budget == size and retry.error_count == total, name
            if summarize:
                counts = Counter()
                for g in report.failure_summary:
                    counts[g.code] += g.count
                assert counts == summary, name
            try:
                report.raise_for_errors()
            except lc.ValidationError:
                assert total, name
            else:
                assert not total, name
    line = {
        "name": name,
        "contract": contract.decode(),
        "ipc": base64.b64encode(data).decode(),
        "rows": len(batch),
        "expected": expected,
        "total": total,
        "visits": visits,
        "summary": summary,
        "caps": caps,
        "budget": number % 100 == 0,
    }
    output.write(json.dumps(line).encode() + b"\n")


def group_case(output, digest):
    class Orders(arrow.Model):
        account: lc.Int32
        qty: Annotated[list[Positive], arrow.Dictionary(lc.Int8)]

    model = Orders.compile(
        dataset_rules=(lc.GroupCount("orders", by=(lc.FieldRef("account"),), lower=3),)
    )
    qty = pa.DictionaryArray.from_arrays(
        pa.array([0, 1, 1], pa.int8()), pa.array([[2, 3], [4, 0]], pa.list_(pa.int32()))
    )
    batch = pa.record_batch({"account": pa.array([7, 7, 8], pa.int32()), "qty": qty})
    expected = [
        issue
        for row in (1, 2)
        for issue in ([row, ["qty", 1], "lower_bound"], [row, [], "group_count_bounds"])
    ]
    check_batch(output, digest, 1, "groups", model, batch, expected, 4, None)


def main():
    digest = hashlib.sha256()
    with TemporaryFile() as output:
        for number, case in enumerate(
            itertools.chain(small_cases(), nested_cases(), large_cases())
        ):
            try:
                check(output, digest, number, *case)
            except Exception:
                print("Failed", case[0])
                raise
        group_case(output, digest)
        print(
            "Python cases", number + 2, "fixture digest", digest.hexdigest(), flush=True
        )
        output.seek(0)
        subprocess.run(
            ["node", Path(__file__).with_suffix(".cjs")], stdin=output, check=True
        )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    main()
