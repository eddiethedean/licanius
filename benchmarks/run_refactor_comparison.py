#!/usr/bin/env python3
"""Compare two installed release builds using paired Phase 0.3 workloads."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import re
import statistics

from run_phase_02 import command_version, cpu_model, parent_run
from run_phase_03 import SEED, check_artifact, parse_scenario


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

ENGINE_MODES = {
    "arrow": {"", "summary", "chunked", "large-chunked", "concurrent", "frame"},
    "rows": {"", "summary"},
    "width": {""},
}


def validate_case(scenario, engine):
    category, _, _, _ = parse_scenario(scenario)
    match = re.fullmatch(r"candidate-([1-9][0-9]?)(?:-([a-z-]+))?", engine)
    if match is None:
        raise ValueError(f"refactor comparisons require a Licanius candidate engine, got {engine!r}")
    workers = int(match[1])
    mode = match[2] or ""
    if workers > 64 or (category == "rows" and workers != 1) or mode not in ENGINE_MODES[category]:
        raise ValueError(f"unsupported engine {engine!r} for {category} scenarios")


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

    cases = list(args.case or CASES)
    for scenario, engine in cases:
        try:
            validate_case(scenario, engine)
        except ValueError as error:
            parser.error(f"{scenario!r} with {engine!r}: {error}")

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
        **os.environ, "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1", "PYTHONHASHSEED": "0",
    }
    shuffle = random.Random(SEED)
    ratios = {tuple(case): [] for case in cases}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for index in range(args.processes):
        shuffle.shuffle(cases)
        for scenario, engine in cases:
            order = list(sites)
            shuffle.shuffle(order)
            polars_threads = engine.split("-")[1] if engine.endswith("-frame") else "1"
            worker_env = {**env, "POLARS_MAX_THREADS": polars_threads}
            runs = {
                key: parent_run(worker, scenario, engine, str(sites[key]), index, 2, 5, 1, worker_env)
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
