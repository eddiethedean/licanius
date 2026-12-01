#!/usr/bin/env python3
"""Run the phase 0.1 workload in independent fresh processes."""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path


WORKLOADS = {
    "P-5M-valid": 5_000_000,
    "P-1M-invalid": 1_000_000,
    "P-sparse-null": 1_000_000,
    "P-10K-valid": 10_000,
}
COMPETITORS = ("licanius", "pyarrow", "polars")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--workloads", nargs="*", choices=tuple(WORKLOADS), default=tuple(WORKLOADS))
    parser.add_argument("--competitors", nargs="*", choices=COMPETITORS, default=COMPETITORS)
    parser.add_argument("--output", type=Path, default=Path("benchmarks/results/phase-0.1-local.json"))
    args = parser.parse_args()
    if min(args.processes, args.repetitions) <= 0 or args.warmups < 0:
        parser.error("processes and repetitions must be positive; warmups must be nonnegative")

    script = Path(__file__).with_name("phase_01.py").resolve()
    env = os.environ.copy()
    env["POLARS_MAX_THREADS"] = "1"
    all_results = []
    started_all = time.perf_counter()
    for workload in args.workloads:
        for competitor in args.competitors:
            for process_index in range(args.processes):
                command = [
                    sys.executable,
                    str(script),
                    "--scenario",
                    workload,
                    "--rows",
                    str(WORKLOADS[workload]),
                    "--competitor",
                    competitor,
                    "--warmups",
                    str(args.warmups),
                    "--repetitions",
                    str(args.repetitions),
                ]
                completed = subprocess.run(
                    command,
                    check=True,
                    capture_output=True,
                    text=True,
                    env=env,
                )
                result = json.loads(completed.stdout.splitlines()[-1])
                result["fresh_process_index"] = process_index
                all_results.append(result)
                print(
                    f"{workload} / {competitor} / process {process_index + 1}/{args.processes}: "
                    f"median {result['median_ns'] / 1e6:.3f} ms, "
                    f"RSS sample delta {result['rss_sampled_delta_bytes'] / 1024**2:.3f} MiB",
                    flush=True,
                )
    payload = {
        "evidence_status": "local advisory; not release-gate certification",
        "hardware": platform.platform(),
        "machine": platform.machine(),
        "processes_per_case": args.processes,
        "warmups_per_process": args.warmups,
        "timed_repetitions_per_process": args.repetitions,
        "elapsed_seconds": time.perf_counter() - started_all,
        "runs": all_results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(f"Wrote {len(all_results)} fresh-process runs to {args.output}")


if __name__ == "__main__":
    main()
