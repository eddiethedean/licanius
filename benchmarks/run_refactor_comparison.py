#!/usr/bin/env python3
"""Compare two installed release builds using paired Phase 0.3 workloads."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import statistics

from run_phase_02 import command_version, cpu_model, parent_run
from run_phase_03 import SEED, check_artifact


CASES = (
    ("arrow:0:valid:100", "candidate-1"),
    ("arrow:10000:valid:100", "candidate-1"),
    ("arrow:5000000:valid:100", "candidate-1"),
    ("arrow:5000000:valid:100", "candidate-4"),
    ("arrow:1000000:dense:100", "candidate-4"),
    ("arrow:1000000:dense:0", "candidate-4"),
    ("arrow:1000000:sparse:100", "candidate-4"),
    ("arrow:1000000:nullable:100", "candidate-4"),
    ("arrow:100000:valid:100", "candidate-8-summary"),
    ("arrow:1000000:valid:100", "candidate-8-summary"),
    ("arrow:5000000:valid:100", "candidate-8-summary"),
    ("arrow:100000000:valid:100", "candidate-8-summary"),
    ("rows:500000:valid:100", "candidate-1"),
    ("rows:500000:range:100", "candidate-1"),
    ("rows:500000:missing:100", "candidate-1"),
    ("rows:500000:null:100", "candidate-1"),
    ("rows:500000:mixed:100", "candidate-1"),
    ("rows:500000:mixed:100", "candidate-1-summary"),
    ("rows:500000:coerce:100", "candidate-1"),
    ("rows:500000:output:100", "candidate-1"),
    ("rows:500000:valid+iterable:100", "candidate-1"),
    ("rows:500000:valid+shuffled:100", "candidate-1"),
    ("rows:500000:valid+runtime:100", "candidate-1"),
    ("rows:500000:mixed+runtime-shuffled+iterable:100", "candidate-1-summary"),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for build in ("baseline", "candidate"):
        parser.add_argument(f"--{build}-wheel", required=True, type=Path)
        parser.add_argument(f"--{build}-site", required=True, type=Path)
        parser.add_argument(f"--{build}-commit", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--case", nargs=2, action="append", metavar=("SCENARIO", "ENGINE"))
    args = parser.parse_args()
    if args.processes < 1:
        parser.error("--processes must be positive")

    worker = Path(__file__).with_name("run_phase_03.py").resolve()
    sites = {"baseline": args.baseline_site.resolve(), "candidate": args.candidate_site.resolve()}
    artifacts = {
        key: {
            **check_artifact(site, getattr(args, f"{key}_wheel")),
            "source_commit": getattr(args, f"{key}_commit"),
        }
        for key, site in sites.items()
    }
    evidence = {
        "artifacts": artifacts,
        "platform": platform.platform(),
        "cpu": cpu_model(),
        "python": platform.python_version(),
        "rustc": command_version(["rustc", "-Vv"]),
        "maturin": command_version(["maturin", "--version"]),
        "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "worker_sha256": hashlib.sha256(worker.read_bytes()).hexdigest(),
        "configuration": {
            "processes": args.processes, "warmups": 2, "repetitions": 5,
            "shuffle_seed": SEED, "rss_interval_ms": 1,
        },
        "pairs": [],
    }
    env = {
        **os.environ, "POLARS_MAX_THREADS": "1", "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1", "PYTHONHASHSEED": "0",
    }
    cases = list(args.case or CASES)
    shuffle = random.Random(SEED)
    ratios = {tuple(case): [] for case in cases}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for index in range(args.processes):
        shuffle.shuffle(cases)
        for scenario, engine in cases:
            order = list(sites)
            shuffle.shuffle(order)
            runs = {
                key: parent_run(worker, scenario, engine, str(sites[key]), index, 2, 5, 1, env)
                for key in order
            }
            if runs["baseline"]["verification"] != runs["candidate"]["verification"]:
                raise RuntimeError(f"report or workspace metadata changed on {scenario}, {engine}")
            ratio = runs["candidate"]["median_ns"] / runs["baseline"]["median_ns"]
            ratios[scenario, engine].append(ratio)
            evidence["pairs"].append({"order": order, "ratio": ratio, **runs})
            print(f"{index + 1}/{args.processes} {scenario} {engine} {ratio:.3f}x", flush=True)
        args.output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    evidence["summary"] = [
        {
            "scenario": scenario, "engine": engine,
            "median_candidate_to_baseline": statistics.median(values),
        }
        for (scenario, engine), values in sorted(ratios.items())
    ]
    args.output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
