"""Run the installed-wheel Python record and Arrow patch release gates."""

import argparse
from collections import defaultdict
import gzip
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import random
import re
from statistics import median
import sys
from tempfile import NamedTemporaryFile

from phase051_cases import (
    ARROW_SPEED_CASES, HISTORICAL_CONTROLS, LINUX_CONTROLS, MEMORY_CASES, PEER_CASES,
    RELEASE_CONTROLS, SEED as FIXTURE_SEED, prepare,
)
from run_phase_02 import command_version, cpu_model, file_sha256, parent_run
from run_phase_03 import check_artifact, require, worker

ROOT = Path(__file__).resolve().parents[1]
ORDER_SEED = 505073
ROUNDS = 6
WARMUPS = 2
SAMPLES = 5


def prepare_case(scenario, engine):
    call, verify, metadata, executor = prepare(scenario, engine)
    metadata["collect_before_sample"] = True
    if scenario == "compile:2":
        metadata["timing_batch_size"] = 32
    return call, verify, metadata, executor


def workloads(profile):
    if profile == "historical":
        return (*PEER_CASES[:4], *HISTORICAL_CONTROLS), ()
    if profile == "linux":
        return (*PEER_CASES, *LINUX_CONTROLS), ()
    return (*PEER_CASES, *RELEASE_CONTROLS), MEMORY_CASES


def record_results(runs, profile):
    timings = defaultdict(dict)
    observations = {}
    for run in runs:
        if run["kind"] != "timing":
            continue
        case, engine = run["scenario"], run["engine"]
        key = case, engine
        observation = run["verification"]
        require(observation == observations.setdefault(key, observation),
                f"{case} {engine} verification changed across processes")
        index = run["fresh_process_index"]
        require(index not in timings[key], f"duplicate timing round for {case} {engine}")
        timings[key][index] = run["median_ns"]

    cases = defaultdict(dict)
    for (case, engine), samples in timings.items():
        cases[case][engine] = {
            "median_ms": median(samples.values()) / 1e6,
            "process_min_ms": min(samples.values()) / 1e6,
            "process_max_ms": max(samples.values()) / 1e6,
        }
    review, missed = [], []
    for case, engines in cases.items():
        candidate = timings[case, "candidate"]
        for baseline in ("published", "pydantic"):
            if baseline not in engines:
                continue
            others = timings[case, baseline]
            require(candidate.keys() == others.keys(), f"{case} {baseline} timing rounds differ")
            ratio = median(candidate[i] / others[i] for i in candidate)
            engines["candidate"][f"paired_ratio_to_{baseline}"] = ratio
            if baseline == "published" and ratio > 1.15:
                review.append({"case": case, "paired_ratio": ratio})
            if (profile == "release" and ratio >= 1.0
                    and (case in PEER_CASES or (baseline == "published" and case in ARROW_SPEED_CASES))):
                missed.append({"case": case, "baseline": baseline, "paired_ratio": ratio})
    return dict(sorted(cases.items())), review, missed


def check_memory(runs):
    capacities = defaultdict(list)
    for run in runs:
        if run["kind"] == "first_call_rss":
            family = run["scenario"].split(":")[0]
            capacities[family].append((run["scenario"], run["engine"], run["verification"]["managed_bytes"]))
    return {family: values for family, values in capacities.items() if len({v[2] for v in values}) > 1}


def save(path, result):
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        temporary_path = Path(temporary.name)
    try:
        with gzip.open(temporary_path, "wt", encoding="utf-8") as output:
            json.dump(result, output, separators=(",", ":"))
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--scenario")
    parser.add_argument("--engine")
    parser.add_argument("--package-path")
    parser.add_argument("--warmups", type=int, default=WARMUPS)
    parser.add_argument("--repetitions", type=int, default=SAMPLES)
    parser.add_argument("--sample-before-verification", action="store_true")
    parser.add_argument("--build", action="append", nargs=3, metavar=("NAME", "WHEEL", "SITE"))
    parser.add_argument("--candidate-commit", help="Full Git commit ID used to build the candidate")
    parser.add_argument("--output", type=Path, help="gzip-compressed JSON")
    parser.add_argument("--profile", choices=("historical", "release", "linux"), default="historical")
    parser.add_argument("--case", action="append", help="Limit the run to selected cases in the chosen profile")
    parser.add_argument("--rounds", type=int, default=ROUNDS)
    args = parser.parse_args()
    if args.worker:
        worker(args, prepare_case=prepare_case, verify_every_call=True)
        return
    import psutil

    builds = args.build or []
    names = [name for name, _, _ in builds]
    if (args.output is None or args.rounds < 1 or args.warmups < 0 or args.repetitions < 1
            or not {"published", "candidate"}.issubset(names) or "pydantic" in names
            or len(set(names)) != len(names)):
        parser.error("supply published and candidate builds, unique names, valid repetitions, and an output")
    if args.candidate_commit is not None and not re.fullmatch("[0-9a-f]{40}", args.candidate_commit):
        parser.error("--candidate-commit must be a full Git commit ID")

    timing_cases, memory_cases = workloads(args.profile)
    if args.case:
        if unknown := set(args.case) - set(timing_cases) - set(memory_cases):
            parser.error(f"cases unavailable for {args.profile}: {', '.join(sorted(unknown))}")
        timing_cases = tuple(case for case in timing_cases if case in args.case)
        memory_cases = tuple(case for case in memory_cases if case in args.case)
    full_run = not args.case and args.rounds >= ROUNDS and args.warmups >= WARMUPS and args.repetitions >= SAMPLES
    if full_run and args.profile != "historical" and not args.candidate_commit:
        parser.error("a full patch gate run requires --candidate-commit")

    sites = {name: str(Path(site).resolve()) for name, _, site in builds}
    artifacts = {name: check_artifact(Path(site), Path(wheel)) for name, wheel, site in builds}
    manifest = json.loads((ROOT / "docs/releases/0.5.0-release-manifest.json").read_text())
    release = artifacts["published"]
    require(manifest["files"].get(release["filename"]) == release["sha256"], "unknown baseline wheel")
    release["source_commit"] = manifest["commit"]
    if args.candidate_commit:
        artifacts["candidate"]["source_commit"] = args.candidate_commit
    if args.profile != "historical":
        require(artifacts["candidate"]["filename"].startswith("licanius-0.5.1-"), "expected a 0.5.1 wheel")
        require(version("pydantic") == "2.13.4", "the patch gates pin Pydantic 2.13.4")
    result = {
        "profile": args.profile, "complete": False, "full_run": full_run,
        "timing_cases": timing_cases, "memory_cases": memory_cases, "release_commit": manifest["commit"],
        "artifacts": artifacts, "cpu": cpu_model(), "platform": platform.platform(),
        "ram_bytes": psutil.virtual_memory().total, "python": platform.python_version(),
        "rustc": command_version(["rustc", "-Vv"]),
        "runner_commit": command_version(["git", "-C", str(ROOT), "rev-parse", "HEAD"]),
        "runner_cargo_lock_sha256": file_sha256(ROOT / "Cargo.lock"),
        "rounds": args.rounds, "warmups": args.warmups, "samples": args.repetitions,
        "seed": ORDER_SEED, "fixture_seed": FIXTURE_SEED, "cap": 100,
        "runs": [], "packages": {p: version(p) for p in ("pydantic", "pydantic-core", "numpy", "pyarrow", "psutil")},
    }
    script = Path(__file__).resolve()
    rng = random.Random(ORDER_SEED)
    cases = list(timing_cases)
    orders = {}
    for case in cases:
        engines = [*names, "pydantic"] if case in PEER_CASES else ["published", "candidate"]
        rng.shuffle(engines)
        orders[case] = engines
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", PYTHONHASHSEED="0",
               PYTHONDONTWRITEBYTECODE="1")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for index in range(args.rounds) if cases else ():
        rng.shuffle(cases)
        for case in cases:
            engines = orders[case]
            offset = index % len(engines)
            for engine in engines[offset:] + engines[:offset]:
                run = parent_run(script, case, engine, sites.get(engine), index, args.warmups, args.repetitions,
                                 0.5, env, measure_rss=False)
                result["runs"].append({"kind": "timing", **run})
        save(args.output, result)
        print(f"Completed timing round {index + 1}/{args.rounds}", flush=True)
    for case in memory_cases:
        for engine in ("published", "candidate"):
            run = parent_run(script, case, engine, sites[engine], 0, 0, 1, 0.5, env,
                             sample_before_verification=True)
            result["runs"].append({"kind": "first_call_rss", **run})
        save(args.output, result)
        print(f"Completed first-call RSS for {case}", flush=True)
    result["summary"], result["regression_review"], result["missed_speed_targets"] = record_results(
        result["runs"], args.profile,
    )
    result["workspace_differences"] = check_memory(result["runs"])
    result["complete"] = True
    save(args.output, result)
    for case, engines in result["summary"].items():
        values = "  ".join(f"{engine}={stats['median_ms']:.3f} ms" for engine, stats in engines.items())
        print(case, values)
    for key in ("regression_review", "missed_speed_targets", "workspace_differences"):
        print(f"{key}: {json.dumps(result[key])}")
    if summary_path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary_path).open("a", encoding="utf-8") as summary:
            print("### Python record benchmark gates", file=summary)
            print(file=summary)
            for label, key in (
                ("Regressions to investigate", "regression_review"),
                ("Missed speed targets", "missed_speed_targets"),
                ("Workspace differences", "workspace_differences"),
            ):
                print(f"- {label} — {len(result[key])}", file=summary)
                for item in result[key]:
                    case = item if isinstance(item, str) else item["case"]
                    print(f"  - `{case}`", file=summary)
    if result["missed_speed_targets"] or result["workspace_differences"]:
        raise SystemExit("Benchmark gates failed. The completed evidence was saved.")


if __name__ == "__main__":
    main()
