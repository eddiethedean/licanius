#!/usr/bin/env python3
"""Paired, batched empty/small-call latency follow-up for Phase 0.2."""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path

import psutil

from phase02_release_matrix import prepare
from run_phase_02 import cpu_model, file_sha256


def worker(args):
    # Measure allocation and release of each public result equally in both builds.
    case = {"group": "primitive", "n": args.rows, "pattern": "valid", "cap": args.cap}
    call, verify, _ = prepare(case, args.engine, args.site)
    verify(call())
    calls_per_batch = 256 if args.rows == 0 else 64

    def batch():
        start = time.perf_counter_ns()
        for _ in range(calls_per_batch):
            result = call()
            del result
        return (time.perf_counter_ns() - start) / calls_per_batch

    warmup = [batch() for _ in range(3)]
    samples = [batch() for _ in range(10)]
    verification = verify(call())
    return {
        "rows": args.rows, "cap": args.cap, "engine": args.engine,
        "version": importlib.metadata.version("licanius"),
        "calls_per_batch": calls_per_batch, "warmups_ns": warmup,
        "batch_average_ns": samples, "median_ns": statistics.median(samples),
        "verification": verification,
        "load": os.getloadavg() if hasattr(os, "getloadavg") else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--rows", type=int)
    parser.add_argument("--cap", type=int)
    parser.add_argument("--engine")
    parser.add_argument("--site")
    parser.add_argument("--current-site", type=Path)
    parser.add_argument("--v01-site", type=Path)
    parser.add_argument("--current-wheel", type=Path)
    parser.add_argument("--v01-wheel", type=Path)
    parser.add_argument("--output", type=Path)
    a = parser.parse_args()
    if a.worker:
        print(json.dumps(worker(a)))
        return
    if not all((a.current_site, a.v01_site, a.current_wheel, a.v01_wheel, a.output)):
        parser.error("both installed sites, wheel artifacts and output path are required")

    cases = [(n, cap, engine) for n in (0, 10_000) for cap in (0, 1, 100)
             for engine in ("baseline", "current")]
    rng = random.Random(20261201)
    records = []
    evidence = {
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "hardware": platform.platform(), "cpu": cpu_model(),
        "ram_bytes": psutil.virtual_memory().total, "python": platform.python_version(),
        "pyarrow": importlib.metadata.version("pyarrow"),
        "load_start": os.getloadavg() if hasattr(os, "getloadavg") else None,
        "github_run_id": os.getenv("GITHUB_RUN_ID"),
        "artifact_sha256": {"current": file_sha256(a.current_wheel), "baseline": file_sha256(a.v01_wheel)},
        "rounds": 7, "shuffle_seed": 20261201, "runs": records,
    }
    env = {**os.environ, "POLARS_MAX_THREADS": "1", "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
    for round_number in range(7):
        rng.shuffle(cases)
        for n, cap, engine in cases:
            command = [sys.executable, str(Path(__file__).resolve()), "--worker",
                       "--rows", str(n), "--cap", str(cap), "--engine", engine,
                       "--site", str(a.current_site if engine == "current" else a.v01_site)]
            result = json.loads(subprocess.check_output(command, env=env, text=True))
            records.append({"round": round_number, **result})
            print(f"round {round_number + 1}: {n} rows / cap {cap} / {engine}: {result['median_ns']:.0f} ns", flush=True)
    evidence["load_end"] = os.getloadavg() if hasattr(os, "getloadavg") else None
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
