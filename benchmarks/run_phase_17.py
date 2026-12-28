"""One installed Arrow workload per process. Run in the npm candidate directory.

The input and compiled plan precede timing. Both public calls include the full
report. Use separate processes for RSS sampling and record artifact hashes
alongside the emitted JSON lines as described in docs/PERFORMANCE.md.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from typing import Annotated

import licanius as lc
import licanius.arrow as arrow
import pyarrow as pa


LAYOUTS = {
    "Utf8": (lc.Utf8, pa.string()), "LargeUtf8": (arrow.LargeUtf8, pa.large_string()),
    "Utf8View": (arrow.Utf8View, pa.string_view()),
    "Binary": (lc.Binary, pa.binary()), "LargeBinary": (arrow.LargeBinary, pa.large_binary()),
    "BinaryView": (arrow.BinaryView, pa.binary_view()),
    "Null": (arrow.Null, pa.null()), "Float16": (arrow.Float16, pa.float16()),
    "FixedSizeBinary": (Annotated[bytes, arrow.FixedSizeBinary(2)], pa.binary(2)),
}


def run(args, folder):
    layout, size = args.layout, args.rows
    ignored = getattr(args, "ignored", None)
    buffers = getattr(args, "buffers", 1)
    table_route = getattr(args, "table", False)
    field, dtype = LAYOUTS[layout]
    convert = args.mode != "strict"
    normalize = args.mode == "normalize"
    failures = {"sparse": range(999, size, 1000), "dense": range(size),
                "late": range(size - 1, size), "valid": range(0)}[args.density]
    code = "invalid_token" if convert else "min_length"
    if convert:
        annotation = Annotated[lc.UInt64, lc.Ge(1)]
    elif layout == "Float16":
        annotation, code = Annotated[arrow.Float16, lc.Ge(0)], "lower_bound"
    elif layout == "FixedSizeBinary":
        annotation, code = Annotated[field, lc.OneOf(b"AB")], "not_in_set"
    elif layout == "Null":
        annotation, code = (field if failures else field | None), "null_not_allowed"
    else:
        annotation = Annotated[field, lc.MinLength(12)]
    model = type("Order", (lc.ValidationModel if convert else arrow.Model,),
                 {"__annotations__": {"order_id": annotation}},
                 **({"extra": "ignore"} if ignored else {})).compile()
    contract = lc.export_contract(model)
    (folder / "order.json").write_bytes(contract)

    def token(i):
        if args.values == "unique":
            return str(10**12 + i)
        return "123456789012" if args.values == "inline" or (args.values == "mixed" and i % 2 == 0) else "1234567890123"

    valid = [token(0), token(1)]
    bad = "bad"
    if layout == "Float16":
        valid, bad = [1., 1.], -1.
    elif layout == "FixedSizeBinary":
        valid, bad = [b"AB", b"AB"], b"ZZ"
    elif "Binary" in layout:
        valid, bad = [v.encode() for v in valid], b"bad"

    def chunk(start):
        n = min(65536, size - start)
        if layout == "Null":
            return pa.nulls(n)
        if args.values == "shared":
            data = token(0).encode()
            slots = b"".join(struct.pack("<i4sii", len(data), data[:4], i, 0) for i in range(buffers))
            raw = (slots * ((n + buffers - 1) // buffers))[:16*n]
            backing = [pa.py_buffer(memoryview(data).tobytes()) for _ in range(buffers)]
            return pa.Array.from_buffers(dtype, n, [None, pa.py_buffer(raw), *backing])
        if args.density == "dense":
            return pa.array([bad] * n, type=dtype)
        if args.values == "unique":
            items = [token(i) for i in range(start, start+n)]
            if "Binary" in layout:
                items = [v.encode() for v in items]
        else:
            # All chunks start at an even index.
            items = valid * (n // 2) + valid[:n % 2]
        if args.density == "sparse":
            for pos in range((999 - start) % 1000, n, 1000):
                items[pos] = bad
        elif args.density == "late" and start + n == size:
            items[-1] = bad
        return pa.array(items, type=dtype)

    table = pa.table({"order_id": pa.chunked_array([chunk(i) for i in range(0, size, 65536)])})
    if ignored:
        # Keep the projected column and the physical batch boundaries identical.
        extra = pa.string_view() if ignored == "Utf8View" else pa.binary_view()
        table = table.append_column("discard", pa.chunked_array([
            pa.array([b"1234567890123"] * len(batch), type=extra)
            for batch in table.column(0).chunks
        ]))
    source = folder / "input.arrow"
    with pa.ipc.new_stream(str(source), table.schema) as writer:
        writer.write_table(table)
    digest = sha256(source.read_bytes()).hexdigest()
    expected = [[i, ["order_id"], code] for i in failures[:100]]

    def verify(host, iteration, elapsed, rows, count, truncated, details, managed, copies, output,
               encoded=0, decoder_bound=0):
        assert rows == size and count == len(failures)
        assert details == expected and truncated == (count > 100)
        if normalize and not failures:
            assert output.num_rows == size and output.column(0).type == pa.uint64()
            assert output.column(0).equals(expected_output)
        else:
            assert output is None
        print(json.dumps(dict(**vars(args), host=host, iteration=iteration, warmup=iteration < 2,
                              elapsed_ns=elapsed, count=count, managed_bytes=managed, ipc_copy_bytes=copies,
                              ipc_sha256=digest, producer_bytes=table.get_total_buffer_size(),
                              ipc_bytes=source.stat().st_size, encoded_bytes=encoded, decoder_bound=decoder_bound,
                              output_value_bytes=0 if output is None else output.nbytes)),
              flush=True)

    if normalize and not failures:
        expected_output = pa.chunked_array([
            pa.array([int(token(i)) for i in range(start, min(size, start+65536))], pa.uint64())
            for start in range(0, size, 65536)
        ])
    sources = {"order_id": field} if convert else None
    for iteration in range(args.repeats + 2):
        start = perf_counter_ns()
        reader = arrow.read(table, text_sources=sources, max_batches=65536)
        if normalize:
            report, output = reader.normalize(model, coerce=True, max_output_bytes=2**30)
        else:
            report, output = reader.validate(model, coerce=convert), None
        elapsed = perf_counter_ns() - start
        verify("python", iteration, elapsed, report.rows_examined, report.error_count, report.truncated,
               [[e.row, list(e.path), e.code] for e in report.errors], report.workspace.managed_bytes, 0, output)
        del output

    script = Path(__file__).parent / "node/phase17.cjs"
    raw = subprocess.check_output(["node", script, folder, layout, args.mode, str(args.repeats + 2),
                                   "table" if table_route else "ipc"], text=True)
    assert len(raw.splitlines()) == args.repeats + 2
    for iteration, line in enumerate(raw.splitlines()):
        result = json.loads(line)
        path = folder / f"{iteration}.arrow"
        output = pa.ipc.open_stream(str(path)).read_all() if path.exists() else None
        verify("node-table" if table_route else "node", iteration, *result[:-2], output, *result[-2:])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--layout", choices=LAYOUTS, default="Utf8View")
    parser.add_argument("--density", choices=["valid", "sparse", "dense", "late"], default="sparse")
    parser.add_argument("--values", choices=["mixed", "inline", "referenced", "shared", "unique"], default="mixed")
    parser.add_argument("--mode", choices=["strict", "convert", "normalize"], default="strict")
    args = parser.parse_args()
    if args.rows < 1 or args.repeats < 1:
        parser.error("rows and repeats must be positive")
    if args.mode != "strict" and "Utf8" not in args.layout:
        parser.error("conversion requires a text source")
    if args.layout == "Null" and args.density not in ("valid", "dense"):
        parser.error("Null is either valid or dense")
    if args.values == "shared" and (not args.layout.endswith("View") or args.density != "valid"):
        parser.error("shared ranges require valid views")
    with TemporaryDirectory() as tmp:
        run(args, Path(tmp))
