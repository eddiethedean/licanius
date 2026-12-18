#!/usr/bin/env python3
"""Local comparison of installed release builds. Python 3.11, numpy, pyarrow, psutil.
Supply --site NAME=PATH (phase02_before, phase02, poc, optional poc_original and portable) and --wheel NAME=PATH for each.
"""

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
import gc
import hashlib
import importlib.metadata
import json
import os
import platform
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

CASES = {
    "arrow-10k": (10000, "valid"),
    "arrow-1m": (1000000, "valid"),
    "arrow-5m": (5000000, "valid"),
    "arrow-dense": (1000000, "dense"),
    "arrow-sparse": (1000000, "sparse"),
    "arrow-null-12": (1000000, "null12"),
    "arrow-null-50": (1000000, "null50"),
    "arrow-null-50-fragmented": (1000000, "null50frag"),
    "arrow-null-90": (1000000, "null90"),
    "arrow-5m-cap0": (5000000, "valid"),
    "row-typed": (100000, "typed"),
    "row-reversed": (100000, "reversed"),
    "row-wide": (100000, "wide"),
    "row-wide-reversed": (100000, "wide-reversed"),
    "row-late": (100000, "late"),
    "row-coerce-10": (100000, "10"),
    "row-coerce-100": (100000, "100"),
    "row-coerce-repeat": (100000, "repeat"),
    "row-output-0": (100000, "typed"),
    "row-output-100": (100000, "100"),
    "row-output-repeat": (100000, "repeat"),
}


def worker(a):
    import licanius as li
    from typing import Annotated

    n, kind = CASES[a.case]
    arrow = a.case.startswith("arrow")
    poc = a.engine not in ("phase02", "phase02_before")
    cap = 0 if a.case.endswith("cap0") else 100
    fields = {
        "id": Annotated[li.UInt64, li.Range(1, 1_000_000_000)],
        "age": Annotated[li.UInt8, li.Range(18, 120)],
        "salary": Annotated[li.Float64, li.Range(0.0, 1e9)],
    }
    if kind == "sparse" or kind.startswith("null"):
        fields["salary"] = fields["salary"] | None
    if not arrow:
        fields["active"] = li.Bool
    if kind.startswith("wide"):
        fields.update({f"f{i}": li.UInt64 for i in range(12)})
    schema = type(
        "Reading", (li.ValidationModel,), {"__annotations__": fields}
    ).compile()
    count = 0
    prefix = []
    output = a.case.startswith("row-output")
    coerce = output or a.case.startswith("row-coerce")
    if arrow:
        import numpy as np, pyarrow as pa

        ids = np.arange(1, n + 1, dtype=np.uint64)
        age = np.full(n, 35, dtype=np.uint8)
        salary = np.full(n, 1000.0, dtype=np.float64)
        mask = None
        if kind == "dense":
            ids[:] = 0
            age[:] = 0
            salary[:] = -1.0
            count = 3 * n
            prefix = [(i, k) for i in range(34) for k in fields][:cap]
        if kind == "sparse":
            mask = np.zeros(n, dtype=bool)
            mask[::997] = True
            salary[::997] = float("nan")
            salary[-1] = -1.0
            mask[-1] = False
            count = 1
            prefix = [(n - 1, "salary")][:cap]
        if kind.startswith("null"):
            # Deterministic periodic distribution, with a final failing valid value.
            mask = (
                np.arange(n) % 2 == 0
                if kind.endswith("frag")
                else np.arange(n) % 100 < int(kind[4:])
            )
            salary[mask] = float("nan")
            salary[-1] = -1.0
            mask[-1] = False
            count = 1
            prefix = [(n - 1, "salary")][:cap]
        data = pa.table(
            {
                "id": pa.array(ids),
                "age": pa.array(age),
                "salary": pa.array(salary, mask=mask),
            }
        )
        kwargs = (
            {"workers": a.workers, "reuse_threads": False, "copy_policy": "never"}
            if poc
            else {}
        )
        call = lambda: legacy(schema).validate_many(
            data, max_errors=cap, memory_budget=64 * 1024**2, **kwargs
        )
    else:

        def row(i):
            values = {"id": i + 1, "age": 35, "salary": 1000.0, "active": True}
            if kind.startswith("wide"):
                values.update({f"f{j}": j for j in range(12)})
            if kind in ("reversed", "wide-reversed"):
                values = dict(reversed(list(values.items())))
            if kind == "late" and i == n - 1:
                values["age"] = 0
            if kind in ("100", "repeat") or (kind == "10" and i < n // 10):
                values = {
                    "id": str(1 if kind == "repeat" else i + 1),
                    "age": "35",
                    "salary": "1000.0",
                    "active": "true",
                }
            return values

        data = [row(i) for i in range(n)]
        if kind == "late":
            count = 1
            prefix = [(n - 1, "age")]
        kwargs = {"cache": a.cache} if poc else {}
        call = (
            (
                lambda: legacy(schema).coerce_rows(
                    data, max_errors=cap, memory_budget=64 * 1024**2, **kwargs
                )
            )
            if output
            else (
                lambda: legacy(schema).validate_rows(
                    data,
                    max_errors=cap,
                    memory_budget=64 * 1024**2,
                    coerce=coerce,
                    **kwargs,
                )
            )
        )

    def verify(result):
        report, normalized = result if output else (result, None)
        assert (report.rows if poc else report.rows_examined) == n
        assert report.error_count == count, (report.error_count, count)
        assert [(e.row, e.field) for e in report.errors] == prefix
        if not poc:
            assert all(e.code == "lower_bound" for e in report.errors)
        if output:
            assert normalized is not None and len(normalized) == n
            if kind == "typed":
                assert normalized is data
            else:
                for i, r in enumerate(normalized):
                    assert r == {
                        "id": 1 if kind == "repeat" else i + 1,
                        "age": 35,
                        "salary": 1000.0,
                        "active": True,
                    }
                    assert tuple(map(type, r.values())) == (int, int, float, bool)
        return {
            "managed_bytes": report.managed_bytes,
            "codes": [e.code for e in report.errors],
            "error_count": count,
        }

    for _ in range(a.warmups):
        verify(call())
    gc.collect()
    print(
        json.dumps(
            {
                "version": importlib.metadata.version("licanius"),
                "module": li.__file__,
                "backend": li.simd_backend() if poc else "serial",
                "rows": n,
            }
        ),
        flush=True,
    )
    assert sys.stdin.readline().strip() == "START"
    timings = []
    for _ in range(a.repetitions):
        t = time.perf_counter_ns()
        result = call()
        timings.append(time.perf_counter_ns() - t)
        # RSS-only process samples exactly the call; stop before verification.
        if a.repetitions == 1:
            print("DONE", flush=True)
            assert sys.stdin.readline().strip() == "VERIFY"
        detail = verify(result)
        del result
    print(json.dumps({"times_ns": timings, **detail}), flush=True)


def run(a):
    import psutil

    sites = dict(s.split("=", 1) for s in a.site)
    wheels = dict(s.split("=", 1) for s in a.wheel)
    configs = [
        ("phase02_before", 1, False),
        ("phase02", 1, False),
        ("poc", 1, False),
        ("poc", 4, False),
        ("portable", 1, False),
        ("poc", 1, True),
        ("poc_original", 1, False),
    ]
    records = []
    selections = a.cases or list(CASES)
    for case in selections:
        for engine, workers, cache in configs:
            if engine not in sites:
                continue
            if case.startswith("arrow"):
                if cache:
                    continue
            elif (
                workers != 1
                or engine == "portable"
                or (cache and not ("coerce" in case or "output" in case))
            ):
                continue
            for replicate in range(a.processes + 1):
                memory = replicate == a.processes
                cmd = [
                    sys.executable,
                    __file__,
                    "--worker",
                    "--case",
                    case,
                    "--engine",
                    engine,
                    "--workers",
                    str(workers),
                    "--warmups",
                    "0" if memory else "2",
                    "--repetitions",
                    "1" if memory else "5",
                ] + (["--cache"] if cache else [])
                p = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                    env={
                        **os.environ,
                        "PYTHONPATH": str(Path(sites[engine]).resolve()),
                    },
                )
                ready = json.loads(p.stdout.readline())
                proc = psutil.Process(p.pid)
                base = proc.memory_info().rss
                peak = [base]
                stop = threading.Event()

                def sample():
                    while not stop.is_set():
                        try:
                            peak[0] = max(peak[0], proc.memory_info().rss)
                        except psutil.Error:
                            break
                        stop.wait(0.0005)

                thread = threading.Thread(target=sample)
                if memory:
                    thread.start()
                p.stdin.write("START\n")
                p.stdin.flush()
                if memory:
                    assert p.stdout.readline().strip() == "DONE"
                    stop.set()
                    thread.join()
                    peak[0] = max(peak[0], proc.memory_info().rss)
                    p.stdin.write("VERIFY\n")
                    p.stdin.flush()
                result = json.loads(p.stdout.readline())
                assert p.wait() == 0
                ready.pop("module")
                records.append(
                    {
                        "case": case,
                        "engine": engine,
                        "workers_requested": workers,
                        "cache": cache,
                        "replicate": replicate,
                        "rss_only": memory,
                        **ready,
                        **result,
                        **(
                            {
                                "rss_baseline": base,
                                "rss_peak": peak[0],
                                "rss_delta": peak[0] - base,
                            }
                            if memory
                            else {}
                        ),
                    }
                )
            print(
                case,
                engine,
                workers,
                cache,
                round(
                    statistics.median(
                        statistics.median(r["times_ns"])
                        for r in records
                        if r["case"] == case
                        and r["engine"] == engine
                        and r["workers_requested"] == workers
                        and r["cache"] == cache
                        and not r["rss_only"]
                    )
                    / 1e6,
                    3,
                ),
                flush=True,
            )
    data = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "ram_bytes": psutil.virtual_memory().total,
        "artifacts": {
            k: {
                "name": Path(v).name,
                "sha256": hashlib.sha256(Path(v).read_bytes()).hexdigest(),
            }
            for k, v in wheels.items()
        },
        "records": records,
        "protocol": "3 fresh processes by default; 2 warmups 5 calls; separate first-call RSS at 0.5ms; local advisory; POC portable disables explicit SIMD only",
    }
    Path(a.output).write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--worker", action="store_true")
    p.add_argument("--case")
    p.add_argument("--engine")
    p.add_argument("--workers", type=int, default=1)
    p.add_argument("--cache", action="store_true")
    p.add_argument("--warmups", type=int, default=2)
    p.add_argument("--repetitions", type=int, default=5)
    p.add_argument("--site", action="append")
    p.add_argument("--wheel", action="append")
    p.add_argument("--processes", type=int, default=3)
    p.add_argument("--output")
    p.add_argument("--cases", nargs="+")
    a = p.parse_args()
    worker(a) if a.worker else run(a)
