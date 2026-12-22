#!/usr/bin/env python3
"""Collect the Phase 0.14 C6 benchmark matrix from installed wheels."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import platform
from statistics import median
from subprocess import PIPE, Popen, check_output
import sys
from time import sleep

import psutil


SCAN = "benchmarks/run_phase_14.py"
OUTPUT = "benchmarks/run_phase_14_column_output.py"
ROWS = (100_000, 1_000_000, 5_000_000)
PROCESSES = 3
RSS_INTERVAL = 0.001


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def run(python: Path, script: str, args: tuple[str, ...]) -> dict:
    command = [str(python), "-I", script, *args, "--wait"]
    print(" ".join(command), file=sys.stderr, flush=True)
    with Popen(command, stdin=PIPE, stdout=PIPE, text=True) as child:
        assert child.stdin is not None and child.stdout is not None
        if child.stdout.readline().strip() != "ready":
            raise RuntimeError(f"benchmark failed before sampling: {command}")
        process = psutil.Process(child.pid)
        baseline = peak = process.memory_info().rss
        child.stdin.write("\n")
        child.stdin.flush()
        while child.poll() is None:
            try:
                peak = max(peak, process.memory_info().rss)
            except psutil.NoSuchProcess:
                break
            sleep(RSS_INTERVAL)
        result = child.stdout.read()
        if child.wait():
            raise RuntimeError(f"benchmark failed during sampling: {command}")
    observation = json.loads(result)
    assert len(observation["samples_ns"]) == 5
    return {
        **observation, "command": command[1:], "rss_before_bytes": baseline,
        "rss_peak_bytes": peak, "rss_delta_bytes": peak - baseline,
    }


def metadata(python: Path, wheelhouse: Path, revision: str, version: str) -> dict:
    wheels = {path.name: sha256(path) for path in sorted(wheelhouse.glob("*.whl"))}
    if not wheels:
        raise ValueError(f"no wheels found in {wheelhouse}")
    distributions = json.loads(check_output([str(python), "-I", "-m", "pip", "list", "--format", "json"], text=True))
    assert any(item["name"] == "licanius" and item["version"] == version for item in distributions)
    return {"revision": revision, "wheels": wheels, "installed_distributions": distributions}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-python", type=Path, required=True)
    parser.add_argument("--candidate-wheels", type=Path, required=True)
    parser.add_argument("--candidate-revision", required=True)
    parser.add_argument("--baseline-python", type=Path, required=True)
    parser.add_argument("--baseline-wheels", type=Path, required=True)
    parser.add_argument("--cpu", required=True, help="CPU model on the benchmark host")
    parser.add_argument("--conditions", required=True, help="Power and load conditions during the run")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    builds = {
        "candidate": metadata(args.candidate_python, args.candidate_wheels, args.candidate_revision, "0.14.0"),
        "published_013": metadata(args.baseline_python, args.baseline_wheels, "v0.13.0", "0.13.0"),
    }
    for name, digest in builds["candidate"]["wheels"].items():
        provenance = json.loads((args.candidate_wheels / f"{name}.provenance.json").read_text())
        assert provenance == {"commit": args.candidate_revision, "sha256": digest}

    observations = []
    evidence = {
        "platform": platform.platform(), "cpu": args.cpu, "conditions": args.conditions,
        "memory_bytes": psutil.virtual_memory().total, "builds": builds,
        "benchmark_sha256": {name: sha256(Path(name)) for name in (SCAN, OUTPUT, __file__)},
        "rust": check_output(["rustc", "--version"], text=True).strip(),
        "maturin": check_output(["maturin", "--version"], text=True).strip(),
        "rss_sampling_interval_seconds": RSS_INTERVAL, "processes": PROCESSES,
        "warmups_per_process": 2, "timed_calls_per_process": 5, "runs": observations,
    }

    def collect(script: str, workload: tuple[str, ...], routes: list[tuple[str, str]]) -> None:
        for index in range(PROCESSES):
            for suite, route in routes[index % len(routes):] + routes[:index % len(routes)]:
                python = args.candidate_python if suite == "candidate" else args.baseline_python
                result = run(python, script, (route, *workload))
                observations.append({**result, "suite": suite, "round": index})
                print(f"{suite} {route} {median(result['samples_ns']) / 1e6:.3f} ms", flush=True)
        args.out.write_text(json.dumps(evidence, indent=2) + "\n")

    prepared = [("candidate", "records"), ("candidate", "columns")]
    records_baseline = [("published_013", "records")]
    for case in ("flat", "sparse"):
        collect(SCAN, (case,), records_baseline + prepared + [("candidate", "arrow"), ("candidate", "transpose")])
    for case in ("valid", "dense"):
        collect(SCAN, (case,), records_baseline + prepared)
    for rows in (ROWS[0], ROWS[-1]):
        collect(SCAN, ("sparse", "--rows", str(rows)), prepared)

    for width, rows in [(500, 200), *((1, rows) for rows in ROWS)]:
        dimensions = ("--width", str(width), "--rows", str(rows))
        operations = ("validate", "normalize") if width == 500 else ("normalize",)
        for operation in operations:
            for conversion in ((), ("--coerce",)):
                routes = prepared + records_baseline
                collect(OUTPUT, (*dimensions, "--operation", operation, *conversion), routes)


if __name__ == "__main__":
    main()
