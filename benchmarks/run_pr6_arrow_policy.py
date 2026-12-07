#!/usr/bin/env python3
"""Paired installed-wheel check for the PR 6 Arrow execution refactor."""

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


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def worker(args: argparse.Namespace) -> dict[str, object]:
    import pyarrow as pa
    from typing import Annotated

    import licanius
    import licanius._native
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

    site = args.site.resolve()
    package_path = Path(licanius.__file__).resolve()
    native_path = Path(licanius._native.__file__).resolve()
    if not package_path.is_relative_to(site) or not native_path.is_relative_to(site):
        raise RuntimeError("the installed package was not imported from the supplied site")

    class Flat(ValidationModel):
        number: Annotated[UInt64, Range(1, 4)]
        age: Annotated[UInt8, Range(2, 8)]
        score: Annotated[Float64, Range(-2.0, 4.0), Nullable()]

    class Mixed(ValidationModel):
        number: Annotated[UInt64, Range(1, 4)]
        age: Annotated[UInt8, Range(2, 8), Dictionary(Int16)]
        score: Annotated[Float64, Range(-2.0, 4.0), RunEndEncoded(Int32), Nullable()]

    schema = (Flat if args.layout == "flat" else Mixed).compile()
    number = pa.repeat(pa.scalar(0, type=pa.uint64()), args.rows)
    if args.layout == "flat":
        columns = [
            number,
            pa.repeat(pa.scalar(0, type=pa.uint8()), args.rows),
            pa.repeat(pa.scalar(-4.0, type=pa.float64()), args.rows),
        ]
    else:
        keys = pa.repeat(pa.scalar(0, type=pa.int16()), args.rows)
        age = pa.DictionaryArray.from_arrays(keys, pa.array([0], type=pa.uint8()))
        score = pa.RunEndEncodedArray.from_arrays(
            pa.array([args.rows], type=pa.int32()),
            pa.array([-4.0], type=pa.float64()),
        )
        columns = [number, age, score]
    batch = pa.record_batch(columns, names=["number", "age", "score"])

    expected_prefix = [
        (row, field, "lower_bound")
        for row in range((args.cap + 2) // 3)
        for field in range(3)
    ][: args.cap]
    observed_workers: set[int] = set()

    def call():
        return schema.validate_many(batch, workers=args.workers, max_errors=args.cap)

    def verify(report) -> None:
        assert report.rows_examined == args.rows
        assert report.error_count == 3 * args.rows
        assert not report.valid and report.truncated
        assert len(report.errors) == args.cap
        assert [
            (issue.row, issue.field_index, issue.code) for issue in report.errors
        ] == expected_prefix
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

    if args.workers > 1 and max(observed_workers, default=1) <= 1:
        raise RuntimeError("the workload did not exercise a parallel partition")

    return {
        "wheel_sha256": sha256(args.wheel),
        "site": str(site),
        "package_path": str(package_path),
        "native_path": str(native_path),
        "python": platform.python_version(),
        "pyarrow": pa.__version__,
        "layout": args.layout,
        "cap": args.cap,
        "rows": args.rows,
        "error_count": 3 * args.rows,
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
    result.add_argument("--cap", type=int, help=argparse.SUPPRESS)
    return result


def main() -> None:
    args = parser().parse_args()
    if args.worker:
        if args.site is None or args.wheel is None or args.cap is None:
            raise ValueError("worker mode requires --site, --wheel, and --cap")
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
        parser().error("parent and candidate sites, wheels, revisions, and output are required")

    parent_wheel = args.parent_wheel.resolve()
    candidate_wheel = args.candidate_wheel.resolve()
    cases = (("flat", 100), ("mixed", 100), ("mixed", 100_000))
    order = ["parent", "candidate"]
    rng = random.Random(0x0606)
    results = []
    for layout, cap in cases:
        for process_pair in range(args.processes):
            rng.shuffle(order)
            pair: dict[str, object] = {
                "layout": layout,
                "cap": cap,
                "process_pair": process_pair,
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
    for layout, cap in cases:
        matching = [
            item for item in results if item["layout"] == layout and item["cap"] == cap
        ]
        aggregates.append(
            {
                "layout": layout,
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
            f"{aggregate['layout']} cap={aggregate['cap']}: "
            f"paired median {aggregate['median_paired_change_percent']:+.2f}% "
            f"(workers {aggregate['effective_workers']})"
        )
    print(f"saved {args.output}")


if __name__ == "__main__":
    main()
