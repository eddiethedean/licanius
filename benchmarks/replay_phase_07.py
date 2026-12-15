"""Replay the published 0.7.0 workloads on installed Licanius wheels."""

import argparse
import gzip
import json
import os
import platform
import statistics
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path
from zipfile import BadZipFile

from run_phase_03 import NATIVE_MODULE_FILES
from run_phase_07 import Case, digest, require, run_worker, work_items, write_payload
from run_phase_08 import snapshot_environment, snapshot_package

REPO = Path(__file__).resolve().parent.parent
ARCHIVE = REPO / "docs/releases/0.7.0-macos-arm64.json.gz"
MANIFEST = REPO / "docs/releases/0.7.0-pypi-manifest.json"
ROUTES = ("native_", "decoded_")


def load_archive():
    with gzip.open(ARCHIVE, "rt") as source:
        archive = json.load(source)
    cases = {}
    for section in archive.values():
        if not isinstance(section, dict) or "suite" not in section:
            continue
        for record in section["cases"]:
            case = Case(*(record[key] for key in Case._fields))
            for label, runs in record["runs"].items():
                build, engine = label.split("/")
                if build == "candidate" and engine.startswith(ROUTES):
                    key = (case, engine, runs[0]["large_string_cache"])
                    cases[key] = record.get("fixture", {}).get("sha256")
    require(all(
        (case, engine, False) in cases
        for case, engines in work_items("all")
        for engine in engines if engine.startswith(ROUTES)
    ), "0.7 replay contains the full Licanius suite")
    return cases, archive["peer-0"]["dependencies"]


def paired_change(reference, candidate):
    return statistics.median(
        statistics.median(test["samples_ns"]) / statistics.median(base["samples_ns"])
        for base, test in zip(reference, candidate, strict=True)
    ) - 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--reference", nargs=2, metavar=("WHEEL", "SITE"), required=True)
    parser.add_argument("--candidate", nargs=2, metavar=("WHEEL", "SITE"), required=True)
    parser.add_argument("--baseline", nargs=2, metavar=("WHEEL", "SITE"))
    parser.add_argument("--revision", required=True, help="Source revision of the candidate wheel")
    parser.add_argument("--case", type=int, action="append", help="Case IDs from a previous run")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--reps", type=int, default=5)
    parser.add_argument("--offset", type=int, default=0, help="Rotate the first wheel in each pair")
    args = parser.parse_args()
    cases, dependencies = load_archive()
    if args.rounds < 1 or args.reps < 1:
        parser.error("rounds and reps must be positive")
    if args.case and any(not 0 <= case < len(cases) for case in args.case):
        parser.error("unknown case ID")
    builds = {"reference": args.reference, "candidate": args.candidate}
    if args.baseline:
        builds["baseline"] = args.baseline
    with tempfile.TemporaryDirectory(prefix="licanius-phase07-replay-") as directory:
        run_replay(args, parser, builds, cases, dependencies, Path(directory))


def run_replay(args, parser, builds, cases, dependencies, directory):
    artifacts, snapshots, environments = {}, {}, {}
    for name, (wheel, site) in builds.items():
        snapshot = directory / name / "site"
        try:
            artifact = snapshot_package(Path(site), Path(wheel), snapshot)
        except (OSError, ValueError, BadZipFile) as error:
            parser.error(str(error))
        native = next((snapshot / "licanius" / filename for filename in NATIVE_MODULE_FILES
                       if (snapshot / "licanius" / filename).is_file()), None)
        if native is None:
            parser.error(f"{wheel} has no Licanius extension for this interpreter")
        artifacts[name] = {**artifact, "native_module_sha256": digest(native)}
        environments[name] = snapshot_environment(snapshot)
        snapshots[name] = snapshot
    reference = artifacts["reference"]
    manifest = json.loads(MANIFEST.read_text())["files"]
    require(manifest.get(reference["filename"]) == reference["sha256"], "published 0.7.0 wheel")

    evidence = {
        "complete": False,
        "archive_sha256": digest(ARCHIVE),
        "runner_sha256": digest(REPO / "benchmarks/run_phase_07.py"),
        "replay_sha256": digest(Path(__file__)),
        "revision": args.revision,
        "artifacts": artifacts,
        "platform": platform.platform(),
        "python": sys.version,
        "dependencies": {name: version(name) for name in dependencies},
        "load_start": os.getloadavg(),
        "rounds": args.rounds,
        "reps": args.reps,
        "offset": args.offset,
        "cases": [],
    }

    def save():
        target = args.output
        target.parent.mkdir(parents=True, exist_ok=True)
        pending = target.with_suffix(target.suffix + ".tmp")
        pending.write_text(json.dumps(evidence, indent=2) + "\n")
        pending.replace(target)

    order = list(builds)
    for index, ((case, engine, cache), expected_hash) in enumerate(cases.items()):
        if args.case and index not in args.case:
            continue
        path = None
        if case.workload.startswith(("python_", "json_")):
            path = directory / "fixture.json"
            write_payload(path, case)
        runs = {name: [] for name in builds}
        for round_index in range(args.rounds):
            start = (args.offset + index + round_index) % len(order)
            for name in order[start:] + order[:start]:
                sample = run_worker(case, engine, path, sys.executable, args.reps,
                                    large_string_cache=cache, env=environments[name],
                                    package_path=snapshots[name])
                if expected_hash is not None:
                    require(sample["fixture_sha256"] == expected_hash, "archived fixture hash")
                runs[name].append(sample)
        expected = runs["reference"][0]
        for samples in runs.values():
            for sample in samples:
                for field in ("fixture_sha256", "source_buffer_bytes", "findings",
                              "retained_findings", "output_rows"):
                    require(sample.get(field) == expected.get(field), f"{case} {field}")
        latency_change = paired_change(runs["reference"], runs["candidate"])
        capacity_change = runs["candidate"][0]["managed_bytes"] - expected["managed_bytes"]
        evidence["cases"].append({
            "id": index, **case._asdict(), "engine": engine, "large_string_cache": cache,
            "paired_latency_change": latency_change, "managed_byte_change": capacity_change,
            "runs": runs,
        })
        save()
        print(f"{index:03d} {case.workload} {engine} {latency_change:+.1%} {capacity_change:+d} bytes",
              flush=True)
    evidence["load_end"] = os.getloadavg()
    evidence["complete"] = True
    save()


if __name__ == "__main__":
    main()
