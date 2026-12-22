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

if __package__:
    from .benchmark_wheels import check_split_package, distribution_wheels
else:
    from benchmark_wheels import check_split_package, distribution_wheels


SCAN = "benchmarks/run_phase_14.py"
OUTPUT = "benchmarks/run_phase_14_column_output.py"
EMBEDDED = "benchmarks/run_phase_14_embedded.py"
ROWS = (100_000, 1_000_000, 5_000_000)
PROCESSES = 3
RSS_INTERVAL = 0.001


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def run(python: Path, script: str, args: tuple[str, ...]) -> dict:
    import psutil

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
    packages = distribution_wheels(wheelhouse / f"licanius-{version}-py3-none-any.whl")
    if version == "0.14.0":
        columns, = wheelhouse.glob(f"licanius_columns-{version}-*.whl")
        packages["licanius_columns"] = columns
    if set(wheelhouse.glob("*.whl")) != set(packages.values()):
        raise ValueError("wheelhouse must contain one coordinated build")

    # Resolve the actual imports with the interpreter that will run the workers.
    probe = """
import importlib.util
import json
import sys
import sysconfig
site = sysconfig.get_path("purelib")
print(json.dumps([site, {name: importlib.util.find_spec(name).origin for name in sys.argv[1:]}]))
"""
    site, origins = json.loads(check_output([str(python), "-I", "-c", probe, *packages], text=True))
    site = Path(site).resolve()
    for package, origin in origins.items():
        if Path(origin).resolve() != site / package / "__init__.py":
            raise ValueError(f"unexpected import location for {package}: {origin}")
    wheels = {}
    facade_wheels = (packages["licanius"],)
    if version == "0.14.0":
        facade_wheels += (packages["licanius_api"],)
    wheels.update(check_split_package(site, facade_wheels, package="licanius"))
    for package, path in packages.items():
        if package != "licanius":
            wheels.update(check_split_package(site, (path,), package=package))
    distributions = json.loads(check_output([str(python), "-I", "-m", "pip", "list", "--format", "json"], text=True))
    installed = {item["name"].lower().replace("-", "_").replace(".", "_"): item["version"] for item in distributions}
    if {name: installed.get(name) for name in packages} != dict.fromkeys(packages, version):
        raise ValueError("installed Licanius distributions do not match the wheelhouse version")
    return {"revision": revision, "wheels": wheels, "installed_distributions": distributions}


def check_workspace(columns: dict, records: dict) -> None:
    """Check one matched pair from the fixed C6 workloads (summaries off)."""
    for key in ("rows", "cap", "case", "width", "operation", "coerce"):
        if columns.get(key) != records.get(key):
            raise ValueError(f"unmatched C6 workload: {key}")
    width = columns.get("width", 1)
    nested = columns.get("case") in {"valid", "sparse", "dense"}
    binding = 224 + 8 * width
    scratch = 160 + 104 * width if nested else 0
    metadata = binding + 96 * columns["cap"]
    parts = dict(columns["managed_categories"])
    peak = columns["managed_bytes"]
    if sum(parts.values()) != peak:
        raise ValueError("columns categories do not match the reported peak")
    if "column_metadata" in parts:
        if parts != {"column_metadata": metadata}:
            raise ValueError("incorrect columns metadata reservation")
    elif (parts.pop("column_binding", 0) != binding
          or parts.pop("column_row_scratch", 0) != scratch
          or sum(parts.values()) > records["managed_bytes"]):
        raise ValueError("columns exceeded the C6 scan allowance")


def main() -> None:
    import psutil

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

    embedded = json.loads(check_output([str(args.candidate_python), "-I", EMBEDDED], text=True))
    observations = []
    evidence = {
        "platform": platform.platform(), "cpu": args.cpu, "conditions": args.conditions,
        "memory_bytes": psutil.virtual_memory().total, "builds": builds,
        "benchmark_sha256": {name: sha256(Path(name)) for name in (SCAN, OUTPUT, EMBEDDED, "benchmarks/benchmark_wheels.py", __file__)},
        "rust": check_output(["rustc", "--version"], text=True).strip(),
        "maturin": check_output(["maturin", "--version"], text=True).strip(),
        "rss_sampling_interval_seconds": RSS_INTERVAL, "processes": PROCESSES,
        "warmups_per_process": 2, "timed_calls_per_process": 5, "runs": observations,
        "embedded_workspace_probe": {"suite": "candidate", **embedded},
    }

    def collect(script: str, workload: tuple[str, ...], routes: list[tuple[str, str]]) -> None:
        for index in range(PROCESSES):
            candidate = {}
            for suite, route in routes[index % len(routes):] + routes[:index % len(routes)]:
                python = args.candidate_python if suite == "candidate" else args.baseline_python
                result = run(python, script, (route, *workload))
                if suite == "candidate":
                    candidate[route] = result
                observations.append({**result, "suite": suite, "round": index})
                print(f"{suite} {route} {median(result['samples_ns']) / 1e6:.3f} ms", flush=True)
            check_workspace(candidate["columns"], candidate["records"])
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
                workload = (*dimensions, "--operation", operation, *conversion)
                collect(OUTPUT, workload, routes)
                if width == 500:
                    collect(OUTPUT, (*workload, "--cap", "0"), routes)


if __name__ == "__main__":
    main()
