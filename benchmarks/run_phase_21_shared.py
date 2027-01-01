"""Local 0.21 regression controls against installed 0.20.0, using the same Python and Node.

python benchmarks/run_phase_21_shared.py DATA OUT REFERENCE_PYTHON REFERENCE_NPM_DIR
DATA contains the candidate npm install, order.json and the frozen plain CSV.
An optional final argument selects which controls to repeat (comma-separated).
"""

import csv
import gc
import hashlib
import json
import resource
import subprocess
import sys
import time
from pathlib import Path

ROWS = 100_000
ROUTES = ("records", "normalize", "columns", "json", "arrow")
HERE = Path(__file__).resolve()


def inputs(root, out):
    import pyarrow as pa

    with (root / "plain-valid.csv").open("r", encoding="utf8", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        rows = [next(reader) for _ in range(ROWS)]
    for i, r in enumerate(rows, 1):
        assert r["order_id"] == str(i)
        if not i % 1009:
            r["quantity"] = "oops"
    (out / "orders.json").write_bytes(json.dumps(rows, separators=(",", ":")).encode())
    keys = ["order_id", "quantity", "price", "paid", "memo", "comment"]
    table = pa.table({key: [row[key] for row in rows] for key in keys})
    with pa.ipc.new_stream(str(out / "orders.arrow"), table.schema) as writer:
        writer.write_table(table)


def worker(root, out, route, mode):
    import licanius as lc

    model = lc.load_contract((root / "order.json").read_bytes())
    options = lc.ValidationOptions(max_errors=100, summarize=True)
    reader_args = {}
    if route == "arrow":
        import pyarrow as pa

        data = pa.ipc.open_stream(str(out / "orders.arrow")).read_all()
        reader = lc.arrow.read
        reader_args = {
            "text_sources": dict.fromkeys(
                ("quantity", "order_id", "price", "paid"), lc.Utf8
            )
        }
    elif route == "json":
        data = (out / "orders.json").read_bytes()
        reader = lc.json.read
    else:
        data = json.loads((out / "orders.json").read_bytes())
        reader = lc.records.read
        if route == "columns":
            data = {k: [row[k] for row in data] for k in data[0]}
            reader = lc.columns.read
        if route == "normalize":
            for i in range(1009, ROWS + 1, 1009):
                data[i - 1]["quantity"] = str(i % 20 + 1)

    def call(check=False):
        start = time.perf_counter_ns()
        source = reader(data, **reader_args)
        if route == "normalize":
            report, output = source.normalize(model, coerce=True, options=options)
        else:
            report = source.validate(model, coerce=True, options=options)
        seconds = (time.perf_counter_ns() - start) / 1e9
        errors = 0 if route == "normalize" else ROWS // 1009
        assert report.rows_examined == ROWS and report.error_count == errors
        assert len(report.errors) == errors and not report.truncated
        assert [(e.row, e.field, e.code) for e in report.errors] == [
            (i - 1, "quantity", "invalid_token")
            for i in range(1009, ROWS + 1, 1009)
            if errors
        ]
        assert [(g.field, g.code, g.count) for g in report.failure_summary] == (
            [("quantity", "invalid_token", errors)] if errors else []
        )
        if route == "normalize":
            assert len(output) == ROWS
            if check:
                for i, row in enumerate(output, 1):
                    assert tuple(row.values()) == (
                        i,
                        i % 20 + 1,
                        float(f"{i % 491}.{i % 100:02}"),
                        True,
                        "shipment",
                        "",
                    )
        return {
            "seconds": seconds,
            "managedBytes": report.workspace.managed_bytes,
            "errors": errors,
        }

    if mode == "rss":
        gc.collect()
        print("ready", flush=True)
        input()
        sample = call()
        sample["highWaterBytes"] = resource.getrusage(
            resource.RUSAGE_SELF
        ).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
        print(json.dumps(sample), flush=True)
        input()
    else:
        warmup = call(check=True)
        samples = []
        for _ in range(5):
            gc.collect()
            samples.append(call())
        print(json.dumps({"warmup": warmup, "samples": samples}))


def run(root, out, reference, npm, routes):
    from run_phase_21_import import memory, save, spread

    out.mkdir(parents=True, exist_ok=True)
    inputs(root, out)
    commands = {
        "python": {
            "release": [reference, str(HERE)],
            "candidate": [sys.executable, str(HERE)],
        },
        "node": {
            build: ["node", "--expose-gc", str(HERE.with_suffix(".cjs")), str(package)]
            for build, package in (("release", npm), ("candidate", root))
        },
    }
    results = {
        "rows": ROWS,
        "fixtures": {
            f.name: hashlib.sha256(f.read_bytes()).hexdigest()
            for f in (out / "orders.json", out / "orders.arrow", root / "order.json")
        },
    }
    for language, programs in commands.items():
        results[language] = {}
        for route in routes:
            assert route in ROUTES
            record = {"time": [], "rss": []}
            for mode in ("time", "rss"):
                for i in range(3):
                    pair = {}
                    for build in list(programs) if i % 2 == 0 else reversed(programs):
                        cmd = [*programs[build], str(root), str(out), route, mode]
                        pair[build] = (
                            memory(cmd)
                            if mode == "rss"
                            else json.loads(subprocess.check_output(cmd))
                        )
                    record[mode].append(pair)
            samples = {
                b: [s["seconds"] for pair in record["time"] for s in pair[b]["samples"]]
                for b in programs
            }
            record["seconds"] = {b: spread(v) for b, v in samples.items()}
            record["candidate_over_release"] = spread(
                [
                    a / b
                    for a, b in zip(
                        samples["candidate"], samples["release"], strict=True
                    )
                ]
            )
            results[language][route] = record
            save(out / "shared.json", results)
            print(
                language, route, record["candidate_over_release"]["median"], flush=True
            )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    root, out, *args = sys.argv[1:]
    if args[-1] in ("rss", "time"):
        worker(Path(root), Path(out), *args)
    else:
        run(
            Path(root).resolve(),
            Path(out).resolve(),
            args[0],
            Path(args[1]).resolve(),
            args[2].split(",") if len(args) == 3 else ROUTES,
        )
