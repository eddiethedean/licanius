"""Compare installed Python record and JSON readers on the same strict validation cases."""

import argparse
import gc
import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from typing import Annotated


def measure(lc, model, rows, expected, route):
    data = rows if route == "records" else json.dumps(rows, separators=(",", ":"), ensure_ascii=False).encode()
    read = getattr(lc, route).read
    schema = model.compile()
    options = lc.ValidationOptions(max_errors=100)

    def digest():
        encoded = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        return hashlib.sha256(encoded).hexdigest()

    def check(report):
        assert report.valid == (not expected)
        assert report.rows_examined == len(rows) and report.error_count == len(expected)
        assert report.truncated == (len(expected) > 100)
        assert [(e.row, e.path, e.code) for e in report.errors] == expected[:100]
        assert report.execution.effective_workers == 1

    fingerprint = digest()
    first = read(data).validate(schema, options=options)
    check(first)
    size = first.workspace.managed_bytes
    check(read(data).validate(schema, options=lc.ValidationOptions(max_workspace_bytes=size)))
    try:
        read(data).validate(schema, options=lc.ValidationOptions(max_workspace_bytes=size - 1))
    except lc.MemoryBudgetError:
        pass
    else:
        raise AssertionError("one byte short must fail")
    gc.collect()
    elapsed = []
    for _ in range(12):
        start = perf_counter_ns()
        report = read(data).validate(schema, options=options)
        elapsed.append(perf_counter_ns() - start)
        check(report)
        assert report.workspace.managed_bytes == size
        del report
    assert digest() == fingerprint
    return {
        "sha256": fingerprint,
        "errors": len(expected),
        "managed_bytes": size,
        "categories": first.workspace.categories,
        "warmup_ns": elapsed[:3],
        "samples_ns": elapsed[3:],
    }


def worker():
    import licanius as lc

    class Numbers(lc.ValidationModel):
        ident: Annotated[int, lc.Ge(1), lc.Le(1_000_000_000)]
        age: Annotated[int, lc.Ge(18), lc.Le(120)]
        salary: Annotated[float, lc.Ge(0.0), lc.Le(1_000_000_000.0)]

    class Text(lc.ValidationModel):
        name: Annotated[str, lc.MinLength(1), lc.MaxLength(32)]
        city: Annotated[str, lc.MinLength(1), lc.MaxLength(32)]

    class Array(lc.ValidationModel):
        values: list[int]

    results = {}
    for n in (100_000, 500_000):
        for shape, model in (
            ("ascii", Text),
            ("distinct", Text),
            ("unicode", Text),
            ("valid", Numbers),
            ("sparse", Numbers),
            ("dense", Numbers),
            ("array", Array),
        ):
            if model is Numbers:
                rows = [{"ident": i + 1, "age": 34, "salary": 45321.75} for i in range(n)]
            elif shape == "ascii":
                rows = [{"name": "Alice", "city": "London"} for _ in range(n)]
            elif shape == "distinct":
                rows = [{"name": f"alice{i:06}", "city": f"city{i:06}"} for i in range(n)]
            elif shape == "unicode":
                rows = [{"name": "Joséphine🧪", "city": "東京市"} for _ in range(n)]
            else:
                rows = [{"values": [i + 10000]} for i in range(n)]
            expected = []
            if shape in ("sparse", "dense"):
                step = 1000 if shape == "sparse" else 1
                for i in range(step - 1, n, step):
                    rows[i].update(age=12, salary=-1.25)
                    expected.extend([(i, ("age",), "lower_bound"), (i, ("salary",), "lower_bound")])
            for route in ("records", "json"):
                results[f"{n}/{route}/{shape}"] = measure(lc, model, rows, expected, route)
            del rows, expected
    print(json.dumps({"version": lc.__version__, "python": platform.python_version(), "cases": results}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    runs = []
    for python in (args.baseline, args.candidate, args.candidate, args.baseline, args.baseline, args.candidate):
        raw = subprocess.check_output(
            [python, "-s", "-B", __file__, "--worker"],
            env={**os.environ, "PYTHONHASHSEED": "150013", "PYTHONPATH": ""},
        )
        run = json.loads(raw)
        runs.append(run)
        print(run["version"], len(run["cases"]), flush=True)
    versions = ["0.14.0", "0.15.0"]
    assert [r["version"] for r in runs] == [versions[i] for i in (0, 1, 1, 0, 0, 1)]
    assert all(r["python"] == runs[0]["python"] and r["cases"].keys() == runs[0]["cases"].keys() for r in runs)
    for case, first in runs[0]["cases"].items():
        times = []
        for run in runs:
            result = run["cases"][case]
            assert result["sha256"] == first["sha256"] and result["errors"] == first["errors"]
        for version in versions:
            times.append(
                median(median(r["cases"][case]["samples_ns"]) for r in runs if r["version"] == version)
            )
        before, after = times
        print(f"{case:26} {before / 1e6:7.3f} {after / 1e6:7.3f} {(after / before - 1) * 100:+6.1f}%")
    args.output.write_text(json.dumps(runs, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        worker()
    else:
        main()
