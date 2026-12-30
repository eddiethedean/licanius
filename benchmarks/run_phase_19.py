"""Measure one prebuilt Arrow fixture per process using the installed bindings.

Run from a directory with licanius installed in node_modules. See Phase 19B
for repetition, independent RSS sampling and release artifact requirements.
"""

import argparse
import json
import subprocess
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from typing import Annotated

import licanius as lc
import pyarrow as pa
from licanius import arrow


def fixture(layout, rows):
    positive = Annotated[lc.Int32, lc.Gt(0)]
    if layout == "listview":

        def chunk():
            return pa.ListViewArray.from_arrays(
                [0, 1] * 25000, [2] * 50000, pa.array([2, 0, 3, 4, 5], pa.int32())
            )

        class View(arrow.Model):
            qty: arrow.ListView[positive]

        column = pa.chunked_array([chunk() for _ in range(rows // 50000)])
        errors = [[i, ["qty", 1 - i % 2], "lower_bound"] for i in range(100)]
        return pa.table({"qty": column}), View.compile(), rows, errors

    if layout in ("dictionary", "runs"):
        if layout == "dictionary":
            storage = arrow.Dictionary(lc.Int32)
            keys = pa.array([0, 1] * (rows // 2), pa.int32())
            column = pa.DictionaryArray.from_arrays(keys, pa.array([0, 2], pa.int32()))
            step = 2
        else:
            storage = arrow.RunEndEncoded(lc.Int32)
            ends = pa.array([rows // 2, rows], pa.int32())
            column = pa.RunEndEncodedArray.from_arrays(
                ends, pa.array([0, 2], pa.int32())
            )
            step = 1

        class Scalar(arrow.Model):
            qty: Annotated[positive, storage]

        errors = [[i * step, ["qty"], "lower_bound"] for i in range(100)]
        return pa.table({"qty": column}), Scalar.compile(), rows // 2, errors

    if layout == "orders":
        runs = rows // 1000
        ends = pa.array(range(1000, rows + 1, 1000), pa.int32())
        quantities = pa.array(
            [[2, 0 if i % 10 == 0 else 3] for i in range(runs)], pa.list_(pa.int32())
        )
        column = pa.RunEndEncodedArray.from_arrays(ends, quantities)

        class Order(arrow.Model):
            qty: Annotated[list[positive], arrow.RunEndEncoded(lc.Int32)]

        errors = [[i, ["qty", 1], "lower_bound"] for i in range(100)]
        return pa.table({"qty": column}), Order.compile(), rows // 10, errors

    size = 16 if layout == "plain" else int(layout)
    values = pa.array([("B" if i % 2 else "A") + f"{i:06d}" for i in range(size)])
    keys = pa.array((i % size for i in range(rows)), pa.int32())
    text = Annotated[str, lc.StartsWith("A")]
    if layout == "plain":
        column = values.take(keys)
    else:
        column = pa.DictionaryArray.from_arrays(keys, values)
        text = Annotated[text, arrow.Dictionary(lc.Int32)]

    class Product(arrow.Model):
        sku: text

    errors = [[i, ["sku"], "prefix_mismatch"] for i in range(1, 200, 2)]
    return pa.table({"sku": column}), Product.compile(), rows // 2, errors


def measure(layout, rows, folder):
    table, plan, count, errors = fixture(layout, rows)
    contract = lc.export_contract(plan)
    (folder / "plan.json").write_bytes(contract)
    source = folder / "input.arrow"
    with pa.ipc.new_stream(str(source), table.schema) as stream:
        stream.write_table(table)
    metadata = {
        "layout": layout,
        "rows": rows,
        "errors": count,
        "producer_bytes": table.get_total_buffer_size(),
        "ipc_bytes": source.stat().st_size,
        "ipc_sha256": sha256(source.read_bytes()).hexdigest(),
        "contract_sha256": sha256(contract).hexdigest(),
    }

    def record(host, iteration, elapsed, actual, managed, copied):
        if actual != ["invalid", "data", rows, count, True, errors]:
            raise ValueError(f"{host} result differs from the logical oracle: {actual}")
        print(
            json.dumps(
                dict(
                    **metadata,
                    host=host,
                    iteration=iteration,
                    warmup=iteration < 2,
                    elapsed_ns=elapsed,
                    managed_bytes=managed,
                    copied_ipc_bytes=copied,
                )
            ),
            flush=True,
        )

    options = lc.ValidationOptions(max_errors=100, max_workspace_bytes=64 << 20)
    for i in range(7):
        start = perf_counter_ns()
        result = arrow.read(table, workers=1, max_logical_visits=2 * rows).validate(
            plan, options=options
        )
        elapsed = perf_counter_ns() - start
        actual = [
            result.status,
            result.stage,
            result.rows_examined,
            result.error_count,
            result.truncated,
            [[e.row, list(e.path), e.code] for e in result.errors],
        ]
        record("python", i, elapsed, actual, result.workspace.managed_bytes, 0)
        del result

    script = Path(__file__).parent / "node/phase19.cjs"
    output = subprocess.check_output(["node", script, folder, str(rows)], text=True)
    for i, line in zip(range(7), output.splitlines(), strict=True):
        record("node-ipc", i, *json.loads(line))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "layout",
        choices=["orders", "16", "100000", "plain", "listview", "dictionary", "runs"],
    )
    parser.add_argument(
        "--rows", type=int, choices=[100_000, 1_000_000, 5_000_000], default=1_000_000
    )
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        measure(args.layout, args.rows, Path(directory))
