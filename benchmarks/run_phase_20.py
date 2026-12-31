"""Run one installed Phase 20 case. Invoke from a local npm installation.

One process per case. Results are JSON lines including two warmups. Set
--samples 1 for a single smoke measurement without warmups.
"""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from typing import Annotated

import licanius.api as lc
import numpy as np
import pyarrow as pa
from licanius import arrow

BATCH = 50_000


def fixture(case, rows, bad, width):
    if case == "tensor":
        name = "image"
        annotation = arrow.VariableShapeTensor(
            lc.Int32, rank=2, uniform_shape=(2, None)
        )
        counts = np.full(BATCH, 2 * width, dtype=np.int32)
        if bad:
            counts[::1000] -= 1
        offsets = np.concatenate(([0], counts.cumsum())).astype(np.int32)
        values = pa.array(np.arange(offsets[-1], dtype=np.int32))
        data = pa.ListArray.from_arrays(offsets, values)
        dims = pa.array(np.tile([2, width], BATCH).astype(np.int32))
        column = pa.StructArray.from_arrays(
            [data, pa.FixedSizeListArray.from_arrays(dims, 2)], names=["data", "shape"]
        )
        metadata = {
            "ARROW:extension:name": "arrow.variable_shape_tensor",
            "ARROW:extension:metadata": '{"uniform_shape":[2,null]}',
        }
        visits = rows * (2 * width + 2)
        code = "invalid_tensor_shape"
    elif case == "adjacent":
        name = "x"
        annotation = Annotated[
            lc.Utf8,
            arrow.EncodingChain(arrow.Dictionary(lc.Int8), arrow.Dictionary(lc.Int16)),
            lc.MinLength(2),
        ]
        inner = pa.DictionaryArray.from_arrays(
            pa.array([1, 0], type=pa.int16()), pa.array(["ok", ""])
        )
        schema = pa.schema([(name, pa.dictionary(pa.int8(), inner.type))])
        batches = []
        for start in range(0, rows, BATCH):
            cycle = np.arange(start, start + BATCH) % 3
            keys = pa.array((cycle == 2).astype(np.int8), mask=cycle == 1)
            batches.append(
                pa.record_batch([pa.DictionaryArray.from_arrays(keys, inner)], schema)
            )
        count = (rows + 2) // 3 + (rows + 1) // 3
        errors = [
            [3 * (i // 2) + i % 2, [name], ["min_length", "null_not_allowed"][i % 2]]
            for i in range(100)
        ]
        return name, annotation, batches, 0, count, errors
    else:
        name = "payload"
        annotation = lc.Utf8 if case == "plain" else arrow.Json(lc.Utf8)
        value = " " * width + '{"x":[1,2]}'
        values = [value] * BATCH
        if bad:
            values[::1000] = [value[:-1] + ","] * (BATCH // 1000)
        column = pa.array(values, pa.string())
        metadata = None if case == "plain" else {"ARROW:extension:name": "arrow.json"}
        code = "invalid_json"
        visits = 0
    schema = pa.schema([pa.field(name, column.type, metadata=metadata)])
    batch = pa.record_batch([column], schema)
    count = rows // 1000 if bad and case != "plain" else 0
    errors = [[1000 * i, [name], code] for i in range(min(100, count))]
    return name, annotation, [batch] * (rows // BATCH), visits, count, errors


def measure(args, folder):
    name, annotation, batches, visits, count, errors = fixture(
        args.case, args.rows, args.bad, args.width
    )
    plan = type(
        "Probe", (arrow.Model,), {"__annotations__": {name: annotation}}
    ).compile()
    contract = lc.export_contract(plan)
    (folder / "plan.json").write_bytes(contract)
    config = dict(
        vars(args),
        visits=visits,
        count=count,
        max_batches=len(batches),
        contract_sha256=hashlib.sha256(contract).hexdigest(),
        producer_bytes=pa.Table.from_batches(batches).get_total_buffer_size(),
    )
    if args.case != "adjacent":
        path = folder / "input.arrow"
        with pa.ipc.new_stream(str(path), batches[0].schema) as out:
            for b in batches:
                out.write_batch(b)
        with path.open("rb") as stream:
            config.update(
                ipc_bytes=path.stat().st_size,
                ipc_sha256=hashlib.file_digest(stream, "sha256").hexdigest(),
            )
    warmups = 0 if args.samples == 1 else 2
    config["warmups"] = warmups
    (folder / "config.json").write_text(json.dumps(dict(config, errors=errors)))
    options = lc.ValidationOptions(max_errors=100, max_workspace_bytes=64 << 20)
    table = pa.Table.from_batches(batches)
    for i in range(warmups + args.samples):
        start = perf_counter_ns()
        report = arrow.read(
            table, max_batches=len(batches), workers=1, max_logical_visits=visits
        ).validate(plan, options=options)
        elapsed = perf_counter_ns() - start
        actual = [[e.row, list(e.path), e.code] for e in report.errors]
        if (
            report.rows_examined != args.rows
            or report.error_count != count
            or actual != errors
        ):
            raise ValueError("Python report differs from the independent oracle")
        print(
            json.dumps(
                dict(
                    config,
                    host="python",
                    iteration=i,
                    elapsed_ns=elapsed,
                    managed_bytes=report.workspace.managed_bytes,
                )
            ),
            flush=True,
        )
    subprocess.run(
        ["node", Path(__file__).parent / "node/phase20.cjs", folder], check=True
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=("tensor", "json", "plain", "adjacent"))
    parser.add_argument(
        "--rows", type=int, choices=(100_000, 1_000_000, 5_000_000), default=1_000_000
    )
    parser.add_argument(
        "--width",
        type=int,
        default=2,
        help="physical width for tensors or leading spaces for text",
    )
    parser.add_argument("--bad", action="store_true")
    parser.add_argument("--samples", type=int, default=5)
    with TemporaryDirectory() as folder:
        measure(parser.parse_args(), Path(folder))
