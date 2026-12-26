"""Matched installed-package controls. Run from a directory with the candidate npm package.

Use one process per size and workload. Times include reader construction on Python.
This control records managed reservations and transport copies. Use separate process
sampling for RSS. It does not qualify a release or compare runtimes for speed.
"""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
from time import perf_counter_ns
from typing import Annotated

import licanius as lc
import pyarrow as pa


class Order(lc.ValidationModel):
    order_id: Annotated[lc.UInt64, lc.Ge(1)]


IDS = (9007199254740992, 9007199254740993)


def control(folder, size, density, mode, repeats):
    coerce = mode == "text"
    values = tuple(map(str, IDS)) if coerce else IDS
    failures = {
        "valid": range(0), "sparse": range(999, size, 1000),
        "late": range(size - 1, size), "dense": range(size),
    }[density]
    bad, code = ("bad", "invalid_token") if coerce else (0, "lower_bound")
    keys = [{"order_id": v} for v in (*values, bad)]
    plan = Order.compile()
    artifact = lc.export_contract(plan)
    (folder / "order.json").write_bytes(artifact)

    def records():
        for i in range(size):
            yield keys[2 if i in failures else i % 2]

    def check(result):
        cap = result["maxErrors"]
        assert result["rows"] == size and result["count"] == len(failures)
        assert result["truncated"] == (len(failures) > cap)
        assert result["details"] == [[i, ["order_id"], code] for i in failures[:cap]]
        groups = [["order_id", code, len(failures)]] if failures else []
        assert result["groups"] == (groups if result["summarize"] else None)

    def prepare(route):
        if route == "Records":
            return list(records())
        if route == "Iterator":
            return None
        if route == "Columns":
            return {"order_id": [row["order_id"] for row in records()]}
        if route == "Json":
            tokens = [json.dumps(row, separators=(",", ":")).encode() for row in keys]
            return b"[" + b",".join(tokens[2 if i in failures else i % 2] for i in range(size)) + b"]"
        arrays = []
        for start in range(0, size, 65536):
            arrays.append(pa.array([bad if i in failures else values[i % 2]
                                    for i in range(start, min(start + 65536, size))],
                                   type=pa.string() if coerce else pa.uint64()))
        return pa.table({"order_id": pa.chunked_array(arrays)})

    def reader(route, data):
        if route == "Ipc":
            return lc.arrow.read(data, text_sources={"order_id": lc.Utf8} if coerce else None, max_batches=65536)
        if route == "Iterator":
            return lc.records.read(records(), max_rows=5_000_000)
        return getattr(lc, route.lower()).read(data, max_rows=5_000_000)

    def check_arrow(table):
        assert table.num_rows == size and table.column(0).type == pa.uint64()
        for i, value in enumerate(table.column(0)):
            assert value.as_py() == IDS[i % 2]

    def measure(route, data, config):
        options = lc.ValidationOptions(max_errors=config["maxErrors"], summarize=config["summarize"])
        begin = perf_counter_ns()
        source = reader(route, data)
        if config["normalize"]:
            report, output = source.normalize(plan, coerce=coerce, options=options, max_output_bytes=2**30)
        else:
            report = source.validate(plan, coerce=coerce, options=options)
        elapsed = perf_counter_ns() - begin
        if config["normalize"]:
            if failures:
                assert output is None
            elif route == "Ipc":
                check_arrow(output)
            else:
                items = output["order_id"] if route == "Columns" else output
                assert len(items) == size
                for i, value in enumerate(items):
                    assert (value if route == "Columns" else value["order_id"]) == IDS[i % 2]
        result = dict(config, elapsedNs=elapsed, managedBytes=report.workspace.managed_bytes,
                      rows=report.rows_examined, count=report.error_count, truncated=report.truncated,
                      details=[[e.row, list(e.path), e.code] for e in report.errors],
                      groups=None if report.failure_summary is None else [
                          [e.field, e.code, e.count] for e in report.failure_summary])
        check(result)
        return result

    def emit(host, result):
        print(json.dumps(dict(host=host, size=size, density=density, mode=mode, **result)), flush=True)

    for route in ("Records", "Iterator", "Columns", "Json", "Ipc"):
        start = perf_counter_ns()
        data = prepare(route)
        prep = perf_counter_ns() - start
        if route == "Json":
            (folder / "rows.json").write_bytes(data)
        elif route == "Ipc":
            with pa.ipc.new_stream(str(folder / "rows.arrow"), data.schema) as writer:
                writer.write_table(data)
        for normalize in (False, True):
            for summarize in (False, True):
                for cap in (0, 100):
                    for repeat in range(repeats):
                        config = dict(route=route, normalize=normalize, summarize=summarize,
                                      maxErrors=cap, repeat=repeat, prepNs=prep)
                        emit("python", measure(route, data, config))
        del data

    script = Path(__file__).resolve().parent / "node" / "phase16.cjs"
    raw = subprocess.check_output(["node", script, folder, str(size), density, mode, str(repeats)], text=True)
    assert len(raw.splitlines()) == 40 * repeats
    for line in raw.splitlines():
        result = json.loads(line)
        check(result)
        emit("node", result)
    assert lc.export_contract(lc.load_contract((folder / "node.json").read_bytes())) == artifact
    if not failures:
        check_node_ipc(folder, repeats, check_arrow)


def check_node_ipc(folder, repeats, check_arrow):
    # Read one output at a time after the timed Node process has exited.
    for summarize in (0, 1):
        for cap in (0, 100):
            for repeat in range(repeats):
                path = folder / f"node-{summarize}-{cap}-{repeat}.arrow"
                with path.open("rb") as stream, pa.ipc.open_stream(stream) as source:
                    check_arrow(source.read_all())
                path.unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, choices=(100_000, 1_000_000, 5_000_000), required=True)
    parser.add_argument("--density", choices=("valid", "sparse", "late", "dense"), required=True)
    parser.add_argument("--mode", choices=("strict", "text"), required=True)
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("repeats must be positive")
    with tempfile.TemporaryDirectory() as tmp:
        control(Path(tmp), args.size, args.density, args.mode, args.repeats)
