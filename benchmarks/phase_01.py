#!/usr/bin/env python3
"""One-process, one-competitor phase 0.1 Arrow benchmark.

Install the release-profile Licanius wheel, then run this script in fresh
processes. Input creation is outside the timer. Results are local synthetic
measurements; they do not certify release gates on dedicated hardware.
"""

from __future__ import annotations

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
import gc
import json
import os
import platform
import statistics
import threading
import time
from pathlib import Path
from typing import Annotated

os.environ.setdefault("POLARS_MAX_THREADS", "1")

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import psutil
from licanius import Ge, Le, UInt8, UInt64, ValidationModel


SCENARIOS = ("P-5M-valid", "P-1M-invalid", "P-10K-valid", "P-sparse-null")


def prepare(rows: int, scenario: str):
    if scenario == "P-1M-invalid":
        ids = np.zeros(rows, dtype=np.uint64)
        ages = np.zeros(rows, dtype=np.uint8)
        salaries = np.full(rows, -1.0, dtype=np.float64)
    else:
        ids = np.arange(1, rows + 1, dtype=np.uint64)
        ids %= 1_000_000_000
        ids[ids == 0] = 1
        ages = np.full(rows, 35, dtype=np.uint8)
        salaries = np.full(rows, 1000.0, dtype=np.float64)
    if scenario == "P-sparse-null":
        salaries[::997] = np.nan
        salaries[-1] = -1.0
        salary_mask = np.zeros(rows, dtype=bool)
        salary_mask[::997] = True
        salary_mask[-1] = False
        salary_array = pa.array(np.ma.array(salaries, mask=salary_mask), type=pa.float64())
    else:
        salary_array = pa.array(salaries, type=pa.float64())
    arrow = pa.table(
        {
            "employee_id": pa.array(ids, type=pa.uint64()),
            "age": pa.array(ages, type=pa.uint8()),
            "salary": salary_array,
        }
    )
    return ids, ages, salaries, arrow


def expected_errors(rows: int, scenario: str) -> int:
    if scenario == "P-1M-invalid":
        return rows * 3
    if scenario == "P-sparse-null":
        return 1
    return 0


def pyarrow_check(table: pa.Table) -> int:
    expected_schema = pa.schema(
        [
            pa.field("employee_id", pa.uint64()),
            pa.field("age", pa.uint8()),
            pa.field("salary", pa.float64()),
        ]
    )
    if not table.schema.equals(expected_schema, check_metadata=False):
        raise AssertionError("unexpected benchmark schema")
    invalid = []
    checks = (
        ("employee_id", 1, 1_000_000_000, False),
        ("age", 18, 120, False),
        ("salary", 0.0, 1_000_000_000.0, True),
    )
    for name, lower, upper, finite in checks:
        column = table[name].chunk(0)
        bad = pc.or_kleene(pc.less(column, lower), pc.greater(column, upper))
        if name != "salary":
            bad = pc.or_kleene(pc.is_null(column), bad)
        if finite:
            bad = pc.or_kleene(bad, pc.invert(pc.is_finite(column)))
        invalid.append(pc.sum(pc.cast(pc.fill_null(bad, False), pa.uint64())).as_py() or 0)
    return int(sum(invalid))


def polars_check(frame, nullable_salary: bool) -> int:
    import polars as pl

    if frame.schema != {
        "employee_id": pl.UInt64,
        "age": pl.UInt8,
        "salary": pl.Float64,
    }:
        raise AssertionError("unexpected benchmark schema")
    salary_null = pl.lit(False) if nullable_salary else pl.col("salary").is_null()
    expressions = [
        (
            pl.col("employee_id").is_null()
            | (pl.col("employee_id") < 1)
            | (pl.col("employee_id") > 1_000_000_000)
        ).cast(pl.UInt64).sum(),
        (
            pl.col("age").is_null()
            | (pl.col("age") < 18)
            | (pl.col("age") > 120)
        ).cast(pl.UInt64).sum(),
        (
            salary_null
            | (pl.col("salary") < 0.0)
            | (pl.col("salary") > 1_000_000_000.0)
            | ~pl.col("salary").is_finite()
        ).cast(pl.UInt64).sum(),
    ]
    result = frame.select(expressions).row(0)
    return int(sum(int(value or 0) for value in result))


def build_licanius_schema(nullable_salary: bool):
    class BenchmarkModel(ValidationModel):
        employee_id: Annotated[UInt64, Ge(1), Le(1_000_000_000)]
        age: Annotated[UInt8, Ge(18), Le(120)]

    salary_annotation = Annotated[float, Ge(0.0), Le(1_000_000_000.0)]
    BenchmarkModel.__annotations__["salary"] = (
        salary_annotation | None if nullable_salary else salary_annotation
    )
    return BenchmarkModel.compile()


def sample_memory(call):
    process = psutil.Process()
    before = process.memory_info().rss
    peak = [before]
    done = threading.Event()

    def sample():
        while not done.is_set():
            try:
                peak[0] = max(peak[0], process.memory_info().rss)
            except psutil.Error:
                pass
            time.sleep(0.001)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    started = time.perf_counter_ns()
    count = call()
    elapsed = time.perf_counter_ns() - started
    done.set()
    sampler.join()
    peak[0] = max(peak[0], process.memory_info().rss)
    return count, elapsed, before, peak[0]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=SCENARIOS, required=True)
    parser.add_argument("--rows", type=int, required=True)
    parser.add_argument("--competitor", choices=("licanius", "pyarrow", "polars"), required=True)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.rows <= 0 or args.warmups < 0 or args.repetitions <= 0:
        parser.error("rows/repetitions must be positive and warmups nonnegative")

    ids, ages, salaries, table = prepare(args.rows, args.scenario)
    nullable_salary = args.scenario == "P-sparse-null"
    if args.competitor == "polars":
        import polars as pl

        frame = pl.from_arrow(table)
        check = lambda: polars_check(frame, nullable_salary)
        effective_threads = pl.thread_pool_size()
    elif args.competitor == "pyarrow":
        pa.set_cpu_count(1)
        check = lambda: pyarrow_check(table)
        effective_threads = 1
    else:
        compile_started = time.perf_counter_ns()
        compiled_schema = build_licanius_schema(nullable_salary)
        compile_ns = time.perf_counter_ns() - compile_started
        check = lambda: legacy(compiled_schema).validate_many(table, max_errors=100).error_count
        effective_threads = 1

    expected = expected_errors(args.rows, args.scenario)
    for _ in range(args.warmups):
        if check() != expected:
            raise AssertionError("warm-up result differs from independent workload count")
    timings_ns = []
    for _ in range(args.repetitions):
        started = time.perf_counter_ns()
        count = check()
        timings_ns.append(time.perf_counter_ns() - started)
        if count != expected:
            raise AssertionError(f"{args.competitor} count {count} != expected {expected}")

    gc.collect()
    sampled_count, sampled_time_ns, rss_before, rss_peak = sample_memory(check)
    if sampled_count != expected:
        raise AssertionError("sampled memory call returned a different result")
    result = {
        "scenario": args.scenario,
        "rows": args.rows,
        "competitor": args.competitor,
        "expected_invalid_cells": expected,
        "licanius_max_errors": 100 if args.competitor == "licanius" else None,
        "warmups": args.warmups,
        "repetitions": args.repetitions,
        "timings_ns": timings_ns,
        "median_ns": int(statistics.median(timings_ns)),
        "min_ns": min(timings_ns),
        "max_ns": max(timings_ns),
        "memory_sampled_call_ns": sampled_time_ns,
        "rss_baseline_bytes": rss_before,
        "rss_sampled_peak_bytes": rss_peak,
        "rss_sampled_delta_bytes": max(0, rss_peak - rss_before),
        "rss_sampler_interval_ms": 1,
        "managed_bytes": None,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "pyarrow": pa.__version__,
        "numpy": np.__version__,
        "polars": None,
        "effective_threads": effective_threads,
        "schema_compile_ns": compile_ns if args.competitor == "licanius" else None,
    }
    if args.competitor == "polars":
        import polars as pl

        result["polars"] = pl.__version__
    if args.competitor == "licanius":
        report = legacy(compiled_schema).validate_many(table, max_errors=100)
        result["managed_bytes"] = report.managed_bytes
        result["managed_capacities"] = dict(report.capacities)

    payload = json.dumps(result, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n")
    print(payload)


if __name__ == "__main__":
    main()
