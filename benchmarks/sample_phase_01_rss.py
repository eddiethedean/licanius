#!/usr/bin/env python3
"""Measure phase 0.1 RSS from a separate parent process.

Unlike the in-process sampler in phase_01.py, the observer can sample while
the native validator holds the Python interpreter lock. Input creation,
imports and warmups finish before the parent records the input-ready baseline.
"""

from __future__ import annotations

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import psutil

from phase_01 import (
    SCENARIOS,
    build_licanius_schema,
    expected_errors,
    polars_check,
    prepare,
    pyarrow_check,
)


def worker(args: argparse.Namespace) -> None:
    import pyarrow as pa
    import platform

    ids, ages, salaries, table = prepare(args.rows, args.scenario)
    nullable_salary = args.scenario == "P-sparse-null"
    compiled_schema = None
    if args.competitor == "licanius":
        compiled_schema = build_licanius_schema(nullable_salary)
        check = lambda: legacy(compiled_schema).validate_many(table, max_errors=100)
        effective_threads = 1
    elif args.competitor == "pyarrow":
        pa.set_cpu_count(1)
        check = lambda: pyarrow_check(table)
        effective_threads = 1
    else:
        import polars as pl

        frame = pl.from_arrow(table)
        check = lambda: polars_check(frame, nullable_salary)
        effective_threads = pl.thread_pool_size()

    expected = expected_errors(args.rows, args.scenario)
    for _ in range(args.warmups):
        report = check()
        count = report.error_count if args.competitor == "licanius" else report
        if count != expected:
            raise AssertionError(f"warm-up count {count} != expected {expected}")

    report = check() if args.competitor == "licanius" else None
    diagnostic_prefix_verified = False
    if report is not None:
        errors = [(item.row, item.field, item.code) for item in report.errors]
        if args.scenario == "P-1M-invalid":
            expected_prefix = [
                (row, field, "lower_bound")
                for row in range(34)
                for field in ("employee_id", "age", "salary")
            ][:100]
            if errors != expected_prefix:
                raise AssertionError("all-invalid diagnostic prefix differs from oracle")
            diagnostic_prefix_verified = True
        elif args.scenario == "P-sparse-null":
            expected_diagnostics = [(args.rows - 1, "salary", "lower_bound")]
            if errors != expected_diagnostics:
                raise AssertionError("sparse diagnostic differs from oracle")
            diagnostic_prefix_verified = True
        else:
            if errors:
                raise AssertionError("valid workload returned diagnostic details")
            diagnostic_prefix_verified = True
        del errors
    managed_bytes = report.managed_bytes if report else None
    managed_capacities = dict(report.capacities) if report else None
    del report
    ready = {
        "phase": "ready",
        "scenario": args.scenario,
        "rows": args.rows,
        "competitor": args.competitor,
        "expected_invalid_cells": expected,
        "managed_bytes": managed_bytes,
        "managed_capacities": managed_capacities,
        "python": platform.python_version(),
        "effective_threads": effective_threads,
        "rss_ready_bytes": psutil.Process().memory_info().rss,
    }
    print(json.dumps(ready, sort_keys=True), flush=True)
    if sys.stdin.readline().strip() != "START":
        raise RuntimeError("parent did not release worker")

    started = time.perf_counter_ns()
    outcome = check()
    elapsed_ns = time.perf_counter_ns() - started
    count = outcome.error_count if args.competitor == "licanius" else outcome
    if count != expected:
        raise AssertionError(f"measured count {count} != expected {expected}")
    print(json.dumps({
        "phase": "result",
        "elapsed_ns": elapsed_ns,
        "error_count": count,
        "diagnostic_prefix_verified": diagnostic_prefix_verified,
    }, sort_keys=True), flush=True)


def parent(args: argparse.Namespace) -> dict:
    script = Path(__file__).resolve()
    command = [
        sys.executable, str(script), "--worker",
        "--scenario", args.scenario,
        "--rows", str(args.rows),
        "--competitor", args.competitor,
        "--warmups", str(args.warmups),
    ]
    env = os.environ.copy()
    env["POLARS_MAX_THREADS"] = "1"
    process = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, env=env,
    )
    rss_process = psutil.Process(process.pid)
    line = process.stdout.readline()
    if not line:
        raise RuntimeError(f"worker failed before readiness: {process.stderr.read()}")
    ready = json.loads(line)
    if ready.get("phase") != "ready":
        raise RuntimeError(f"unexpected worker readiness record: {ready}")
    baseline = rss_process.memory_info().rss
    peak = baseline
    samples = 1
    process.stdin.write("START\n")
    process.stdin.flush()
    while process.poll() is None:
        try:
            peak = max(peak, rss_process.memory_info().rss)
            samples += 1
        except psutil.Error:
            break
        time.sleep(args.interval_ms / 1000)
    stdout_rest = process.stdout.read()
    stderr = process.stderr.read()
    if process.returncode:
        raise RuntimeError(f"worker failed ({process.returncode}): {stderr}\n{stdout_rest}")
    result_lines = [line for line in stdout_rest.splitlines() if line]
    if not result_lines:
        raise RuntimeError(f"worker omitted result record: {stderr}")
    result = json.loads(result_lines[-1])
    if result.get("phase") != "result":
        raise RuntimeError(f"unexpected worker result record: {result}")
    return {
        **ready,
        **result,
        "rss_external_baseline_bytes": baseline,
        "rss_external_peak_bytes": peak,
        "rss_external_delta_bytes": max(0, peak - baseline),
        "rss_external_samples": samples,
        "rss_external_interval_ms": args.interval_ms,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS, required=True)
    parser.add_argument("--rows", type=int, required=True)
    parser.add_argument("--competitor", choices=("licanius", "pyarrow", "polars"), required=True)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--interval-ms", type=float, default=0.5)
    parser.add_argument("--worker", action="store_true")
    args = parser.parse_args()
    if args.rows <= 0 or args.warmups < 0 or args.interval_ms <= 0:
        parser.error("rows and interval must be positive; warmups must be nonnegative")
    if args.worker:
        worker(args)
    else:
        print(json.dumps(parent(args), sort_keys=True))


if __name__ == "__main__":
    main()
