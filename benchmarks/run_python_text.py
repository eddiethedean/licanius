#!/usr/bin/env python3
"""Compare installed 0.5 wheels on matched Python text validation workloads."""

from __future__ import annotations

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
from importlib.metadata import version
from itertools import permutations
import json
import os
from pathlib import Path
import platform
import random
import shlex
import sys
from typing import Annotated

from run_phase_02 import command_version, cpu_model, parent_run
from run_phase_03 import check_artifact, report_verifier, require, worker


CASES = (
    "ascii:4:repeated", "ascii:4:distinct", "ascii:8:repeated", "ascii:32:repeated",
    "unicode:4:repeated", "ascii:0:repeated", "prefix:4:repeated", "binary:4:repeated",
)
ROWS = 250_000
CAP = 100
ROUNDS = 6


def prepare(scenario, _engine):
    import licanius as lc

    kind, length, shape = scenario.split(":")
    length = int(length)
    names = ("first", "second", "third", "fourth")
    if kind == "binary":
        annotation, value = bytes, b"text"
    else:
        chunk = "é中💡x" if kind == "unicode" else "text"
        annotation, value = str, (chunk * length)[:length]
        if kind == "prefix":
            annotation = Annotated[str, lc.StartsWith("te"), lc.MinByteLength(4)]

    if shape == "distinct":
        rows = []
        for index in range(ROWS):
            word = "".join(chr(65 + ((index >> shift) & 31)) for shift in (0, 5, 10, 15))
            rows.append(dict.fromkeys(names, word))
    else:
        example = dict.fromkeys(names, value)
        rows = [example.copy() for _ in range(ROWS)]

    schema = type("Fixture", (lc.ValidationModel,), {
        "__annotations__": dict.fromkeys(names, annotation),
    }).compile()
    estimate = legacy(schema).estimate_workspace(mode="rows", max_errors=CAP)
    verify_report = report_verifier(ROWS, {}, [], CAP, names, summarize=False)

    def verify(report):
        verification = verify_report(report)
        require(report.managed_bytes == estimate.required_bytes,
                "reported managed bytes differ from the workspace estimate")
        return verification

    return (
        lambda: legacy(schema).validate_rows(rows, max_errors=CAP), verify,
        {"rows": ROWS, "max_errors": CAP, "requested_workers": 1, "layout": shape,
         "workspace_estimate_bytes": estimate.required_bytes,
         "workspace_estimate_categories": dict(estimate.categories)},
        None,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--sample-before-verification", action="store_true")
    for option in ("scenario", "engine", "package-path"):
        parser.add_argument(f"--{option}")
    parser.add_argument("--build", action="append", nargs=4,
                        metavar=("NAME", "COMMIT", "WHEEL", "SITE"),
                        help="Supply two or three installed wheels. The first is the baseline.")
    parser.add_argument("--case", action="append", choices=CASES)
    parser.add_argument("--seed", type=int, default=76119)
    parser.add_argument("--warmups", type=int, default=3)
    parser.add_argument("--repetitions", type=int, default=9)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.worker:
        worker(args, prepare_case=prepare, verify_every_call=True)
        return
    if args.output is None or args.warmups < 0 or args.repetitions < 1:
        parser.error("specify --output and valid repetition counts")
    if args.build is None or len(args.build) not in (2, 3):
        parser.error("specify --build two or three times")

    sites, artifacts = {}, {}
    for name, commit, wheel, site in args.build:
        if name in sites:
            parser.error(f"duplicate build name: {name}")
        sites[name] = str(Path(site).resolve())
        artifacts[name] = {"commit": commit, **check_artifact(Path(site), Path(wheel))}
    if len({artifact["sha256"] for artifact in artifacts.values()}) != len(artifacts):
        parser.error("each build must have a distinct wheel hash")
    cases = list(dict.fromkeys(args.case or CASES))
    rng = random.Random(args.seed)
    orders = {}
    for case in cases:
        orders[case] = list(permutations(sites)) * (3 if len(sites) == 2 else 1)
        rng.shuffle(orders[case])

    script = Path(__file__).resolve()
    evidence = {
        "artifacts": artifacts, "baseline": next(iter(sites)), "seed": args.seed,
        "command": shlex.join([sys.executable, *sys.argv]), "cwd": str(Path.cwd()),
        "cpu": cpu_model(), "platform": platform.platform(), "python": platform.python_version(),
        "runner_commit": command_version(["git", "-C", str(script.parent), "rev-parse", "HEAD"]),
        "rustc": command_version(["rustc", "-Vv"]),
        "dependencies": {"psutil": version("psutil")},
        "process_rounds": ROUNDS, "warmups": args.warmups, "repetitions": args.repetitions, "runs": [],
    }
    env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for index in range(ROUNDS):
        rng.shuffle(cases)
        for case in cases:
            round_runs = []
            for name in orders[case][index]:
                run = parent_run(script, case, name, sites[name], index,
                                 args.warmups, args.repetitions, 0.5, env)
                round_runs.append(run)
            require(all(run["workspace_estimate_categories"] == round_runs[0]["workspace_estimate_categories"]
                        and run["workspace_estimate_bytes"] == round_runs[0]["workspace_estimate_bytes"]
                        and run["verification"]["capacities"] == round_runs[0]["verification"]["capacities"]
                        for run in round_runs), f"workspace differs across builds on {case}")
            evidence["runs"].extend(round_runs)
            args.output.write_text(json.dumps(evidence, separators=(",", ":")) + "\n")
            print(index + 1, case, {run["engine"]: run["median_ns"] for run in round_runs}, flush=True)


if __name__ == "__main__":
    main()
