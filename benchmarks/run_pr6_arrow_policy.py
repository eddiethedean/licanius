#!/usr/bin/env python3
"""Paired installed-wheel check for the PR 6 Arrow execution refactor."""

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
import hashlib
import json
import platform
import random
import statistics
import subprocess
import sys
from pathlib import Path
from time import perf_counter_ns

if __package__:
    from .run_refactor_compatibility import _check_report, _import_verified_wheel
else:
    from run_refactor_compatibility import _check_report, _import_verified_wheel


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def worker(args: argparse.Namespace) -> dict[str, object]:
    import pyarrow as pa
    import pyarrow.compute as pc
    from typing import Annotated

    site = args.site.resolve()
    licanius, installed_files_checked = _import_verified_wheel(site, args.wheel)
    from licanius import (
        Dictionary,
        Float64,
        Int16,
        Int32,
        Nullable,
        Range,
        RunEndEncoded,
        UInt8,
        UInt64,
        ValidationModel,
    )

    package_path = Path(licanius.__file__).resolve()
    native_path = Path(licanius._native.__file__).resolve()

    class Flat(ValidationModel):
        number: Annotated[UInt64, Range(1, 4)]
        age: Annotated[UInt8, Range(2, 8)]
        score: Annotated[Float64, Range(-2.0, 4.0), Nullable()]

    class Mixed(ValidationModel):
        number: Annotated[UInt64, Range(1, 4)]
        age: Annotated[UInt8, Range(2, 8), Dictionary(Int16)]
        score: Annotated[Float64, Range(-2.0, 4.0), RunEndEncoded(Int32), Nullable()]

    schema = (Flat if args.layout == "flat" else Mixed).compile()
    names = ["number", "age", "score"]
    if args.findings == "dense":
        failure_rows = range(args.rows)
    elif args.findings == "sparse":
        failure_rows = sorted({*range(4092, args.rows, 4093), args.rows - 1})
    else:
        failure_rows = []

    def column(good, bad, dtype):
        if args.findings != "sparse":
            value = bad if args.findings == "dense" else good
            return pa.repeat(pa.scalar(value, type=dtype), args.rows)
        values = [good] * args.rows
        for row in failure_rows:
            values[row] = bad
        return pa.array(values, type=dtype)

    number = column(2, 0, pa.uint64())
    score = column(1.0, -4.0, pa.float64())
    if args.layout == "flat":
        age = column(4, 0, pa.uint8())
    else:
        keys = column(0, int(args.findings == "sparse"), pa.int16())
        dictionary = {"dense": [0], "valid": [4], "sparse": [4, 0]}[args.findings]
        age = pa.DictionaryArray.from_arrays(keys, pa.array(dictionary, type=pa.uint8()))
        score = pc.run_end_encode(score, run_end_type=pa.int32())
    batch = pa.record_batch([number, age, score], names=names)

    expected_count = 3 * len(failure_rows)
    expected_prefix = [
        (row, field, name, "lower_bound")
        for row in failure_rows[: (args.cap + 2) // 3]
        for field, name in enumerate(names)
    ][: args.cap]
    observed_workers: set[int] = set()

    def call():
        return legacy(schema).validate_many(batch, workers=args.workers, max_errors=args.cap)

    def verify(report) -> None:
        _check_report(report, expected_prefix, expected_count, args.rows)
        if args.workers > 1 and report.effective_workers <= 1:
            raise RuntimeError("the workload did not exercise a parallel partition")
        observed_workers.add(report.effective_workers)

    for _ in range(args.warmups):
        verify(call())

    samples_ns = []
    for _ in range(args.repetitions):
        started = perf_counter_ns()
        report = call()
        samples_ns.append(perf_counter_ns() - started)
        verify(report)
        del report

    return {
        "wheel_sha256": sha256(args.wheel),
        "installed_files_checked": installed_files_checked,
        "site": str(site),
        "package_path": str(package_path),
        "native_path": str(native_path),
        "python": platform.python_version(),
        "pyarrow": pa.__version__,
        "layout": args.layout,
        "findings": args.findings,
        "cap": args.cap,
        "rows": args.rows,
        "error_count": expected_count,
        "requested_workers": args.workers,
        "effective_workers": sorted(observed_workers),
        "warmups": args.warmups,
        "samples_ns": samples_ns,
        "median_ns": statistics.median(samples_ns),
    }


def run_worker(
    site: Path,
    wheel: Path,
    layout: str,
    findings: str,
    cap: int,
    rows: int,
    workers: int,
    warmups: int,
    repetitions: int,
) -> dict[str, object]:
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker",
        "--site",
        str(site.resolve()),
        "--wheel",
        str(wheel.resolve()),
        "--layout",
        layout,
        "--findings",
        findings,
        "--cap",
        str(cap),
        "--rows",
        str(rows),
        "--workers",
        str(workers),
        "--warmups",
        str(warmups),
        "--repetitions",
        str(repetitions),
    ]
    result = subprocess.check_output(command, text=True)
    return json.loads(result)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--parent-site", type=Path)
    result.add_argument("--parent-wheel", type=Path)
    result.add_argument("--parent-revision")
    result.add_argument("--candidate-site", type=Path)
    result.add_argument("--candidate-wheel", type=Path)
    result.add_argument("--candidate-revision")
    result.add_argument("--output", type=Path)
    result.add_argument("--rows", type=int, default=1_000_000)
    result.add_argument("--workers", type=int, default=4)
    result.add_argument("--processes", type=int, default=3)
    result.add_argument("--warmups", type=int, default=2)
    result.add_argument("--repetitions", type=int, default=5)
    result.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    result.add_argument("--site", type=Path, help=argparse.SUPPRESS)
    result.add_argument("--wheel", type=Path, help=argparse.SUPPRESS)
    result.add_argument("--layout", choices=("flat", "mixed"), help=argparse.SUPPRESS)
    result.add_argument("--findings", choices=("dense", "sparse", "valid"), help=argparse.SUPPRESS)
    result.add_argument("--cap", type=int, help=argparse.SUPPRESS)
    return result


def main() -> None:
    cli = parser()
    args = cli.parse_args()
    if min(args.rows, args.workers, args.processes, args.repetitions) < 1 or args.warmups < 0:
        cli.error("rows, workers, processes, and repetitions must be positive and warmups nonnegative")
    if args.worker:
        if None in (args.site, args.wheel, args.layout, args.findings, args.cap) or args.cap < 0:
            cli.error("worker mode requires --site, --wheel, --layout, --findings and a nonnegative --cap")
        sys.path.insert(0, str(args.site.resolve()))
        print(json.dumps(worker(args)))
        return

    required = (
        args.parent_site,
        args.parent_wheel,
        args.parent_revision,
        args.candidate_site,
        args.candidate_wheel,
        args.candidate_revision,
        args.output,
    )
    if any(value is None for value in required):
        cli.error("parent and candidate sites, wheels, revisions, and output are required")

    parent_wheel = args.parent_wheel.resolve()
    candidate_wheel = args.candidate_wheel.resolve()
    cases = (
        ("flat", "dense", 100),
        ("mixed", "dense", 100),
        ("mixed", "dense", 100_000),
        ("mixed", "valid", 100),
        ("flat", "sparse", 1025),
        ("mixed", "sparse", 1025),
    )
    order = ["parent", "candidate"]
    rng = random.Random(0x0606)
    results = []
    for layout, findings, cap in cases:
        for process_pair in range(args.processes):
            rng.shuffle(order)
            pair: dict[str, object] = {
                "layout": layout,
                "findings": findings,
                "cap": cap,
                "process_pair": process_pair,
                "order": list(order),
            }
            for name in order:
                if name == "parent":
                    site, wheel = args.parent_site, parent_wheel
                else:
                    site, wheel = args.candidate_site, candidate_wheel
                pair[name] = run_worker(
                    site,
                    wheel,
                    layout,
                    findings,
                    cap,
                    args.rows,
                    args.workers,
                    args.warmups,
                    args.repetitions,
                )
            parent_median = pair["parent"]["median_ns"]
            candidate_median = pair["candidate"]["median_ns"]
            pair["candidate_change_percent"] = 100 * (
                candidate_median / parent_median - 1
            )
            results.append(pair)

    aggregates = []
    for layout, findings, cap in cases:
        matching = [
            item for item in results
            if (item["layout"], item["findings"], item["cap"]) == (layout, findings, cap)
        ]
        aggregates.append(
            {
                "layout": layout,
                "findings": findings,
                "cap": cap,
                "median_paired_change_percent": statistics.median(
                    item["candidate_change_percent"] for item in matching
                ),
                "parent_process_median_ns": statistics.median(
                    item["parent"]["median_ns"] for item in matching
                ),
                "candidate_process_median_ns": statistics.median(
                    item["candidate"]["median_ns"] for item in matching
                ),
                "effective_workers": sorted(
                    {
                        worker_count
                        for item in matching
                        for name in ("parent", "candidate")
                        for worker_count in item[name]["effective_workers"]
                    }
                ),
            }
        )

    record = {
        "parent_revision": args.parent_revision,
        "parent_wheel_sha256": sha256(parent_wheel),
        "candidate_revision": args.candidate_revision,
        "candidate_wheel_sha256": sha256(candidate_wheel),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "pyarrow": results[0]["candidate"]["pyarrow"],
        "rows": args.rows,
        "requested_workers": args.workers,
        "processes": args.processes,
        "warmups": args.warmups,
        "repetitions": args.repetitions,
        "cases": results,
        "aggregates": aggregates,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=2) + "\n")
    for aggregate in aggregates:
        print(
            f"{aggregate['layout']} {aggregate['findings']} cap={aggregate['cap']}: "
            f"paired median {aggregate['median_paired_change_percent']:+.2f}% "
            f"(workers {aggregate['effective_workers']})"
        )
    print(f"saved {args.output}")


if __name__ == "__main__":
    main()
