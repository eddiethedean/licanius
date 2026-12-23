"""Compare installed Node report paths with pinned peers on records and JSON."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import random
import statistics
import subprocess
import sys
import tempfile

import psutil

BENCHMARKS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BENCHMARKS))
from run_cross_language import Case, run_worker, verify, write_fixture  # noqa: E402
from run_phase_02 import cpu_model  # noqa: E402

SEED = 20261223
ENGINES = ("node-licanius-rows", "ajv", "typia", "zod")
CASES = ("rows:100000:valid:100", "rows:100000:sparse:100", "rows:100000:dense:100",
         "rows:1000000:sparse:100")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True, help="Peer project with the candidate tarball installed")
    parser.add_argument("--bundle", type=Path, required=True, help="Verified Node candidate bundle directory")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--records-only", action="store_true", help="Skip raw JSON timings")
    parser.add_argument("--case", type=Case.parse, action="append")
    args = parser.parse_args()
    project = args.project.resolve()
    bundle = args.bundle.resolve()
    manifest = json.loads((bundle / "manifest.json").read_text())
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    assert manifest["commit"] == revision
    assert manifest["sha256"] == digest(bundle / manifest["tarball"])
    target = {"darwin": "darwin-arm64", "linux": f"linux-{'x64' if platform.machine() == 'x86_64' else 'arm64'}-gnu"}[sys.platform]
    installed = project / "node_modules/licanius"
    assert manifest["binaries"][target] == digest(installed / "native" / (target + ".node"))
    lock = json.loads((project / "package-lock.json").read_text())
    for engine in ("ajv", "typia", "zod"):
        version = json.loads((project / "node_modules" / engine / "package.json").read_text())["version"]
        assert version == lock["packages"]["node_modules/" + engine]["version"]

    cases = args.case or [Case.parse(case) for case in CASES]
    if any(case.layout != "rows" for case in cases) or len(set(cases)) != len(cases):
        parser.error("provide unique rows cases")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    description = {
        "status": "local synthetic installed-package comparison",
        "artifact": manifest,
        "command": sys.argv,
        "configuration": {"seed": SEED, "processes": 3, "warmups": 2, "repetitions": 5, "rss_interval_ms": 1},
        "input_boundaries": {
            "records": "Prepared JavaScript objects to exact count and capped ordered findings.",
            "json": "Existing UTF-8 bytes through parsing, validation and report. Peers use JSON.parse.",
        },
        "notes": [
            "node-licanius-trusted opts into direct property access on stable plain records.",
            "The JSON corpus uses integer ID tokens, fractional score tokens and unique object keys.",
            "Licanius checks strict token types and duplicate decoded keys. JSON.parse loses those distinctions.",
            "Zod constructs regular parse output per row. Only reports are retained.",
            "Externally sampled RSS includes the host runtime and prepared input.",
        ],
        "environment": {
            "platform": platform.platform(), "cpu": cpu_model(), "ram_bytes": psutil.virtual_memory().total,
            "cpu_count": psutil.cpu_count(), "node": subprocess.check_output(["node", "-v"], text=True).strip(),
            "rustc": subprocess.check_output(["rustc", "--version"], text=True).strip(),
            "python": platform.python_version(), "psutil": psutil.__version__,
        },
        "harness_sha256": {file.name: digest(file) for file in (
            Path(__file__), BENCHMARKS / "run_cross_language.py", project / "peers.mjs",
            project / "build/typia.js", project / "typia.ts", project / "package-lock.json",
        )},
        "fixtures": {}, "runs": [], "summary": [],
    }

    engines = {"records": (*ENGINES, "node-licanius-trusted")}
    if args.records_only:
        del description["input_boundaries"]["json"]
    else:
        engines["json"] = ENGINES
    jobs = [(case, route, engine) for case in cases for route, peers in engines.items() for engine in peers]
    randomizer = random.Random(SEED)
    with tempfile.TemporaryDirectory(prefix="licanius-node-rows-") as tmp:
        paths = {case.fixture_name: write_fixture(case, Path(tmp)) for case in cases}
        for fixture, path in paths.items():
            description["fixtures"][fixture] = {"bytes": path.stat().st_size, "sha256": digest(path)}
        for trial in range(3):
            order = jobs.copy()
            randomizer.shuffle(order)
            for case, route, engine in order:
                print(f"round {trial + 1} {case} {route} {engine}", file=sys.stderr, flush=True)
                settings = {
                    "engine": engine, "layout": "rows", "fixture": str(paths[case.fixture_name]),
                    "rows": case.rows, "cap": case.cap, "parseJson": route == "json",
                    "warmups": 2, "repetitions": 5,
                }
                command = ["node", str(project / "peers.mjs"), json.dumps(settings)]
                result = run_worker(command, 0.001, os.environ.copy())
                for output in result["outputs"]:
                    verify(case, engine, output)
                description["runs"].append({"trial": trial, "case": str(case), "route": route,
                                            "engine": engine, "command": command, **result})
                args.output.write_text(json.dumps(description, indent=2) + "\n")
    for case, route, engine in jobs:
        samples = [r for r in description["runs"]
                   if (r["case"], r["route"], r["engine"]) == (str(case), route, engine)]
        process_medians = [statistics.median(s["timings_ns"]) / 1e6 for s in samples]
        description["summary"].append({
            "case": str(case), "route": route, "engine": engine, "count": samples[0]["outputs"][0]["count"],
            "median_ms": statistics.median(process_medians), "process_medians_ms": process_medians,
            "median_peak_rss_bytes": statistics.median(s["rss"]["peak_bytes"] for s in samples),
            "median_input_ready_rss_bytes": statistics.median(s["rss"]["baseline_bytes"] for s in samples),
            "managed_bytes": samples[0]["outputs"][0].get("managed_bytes"),
        })
    args.output.write_text(json.dumps(description, indent=2) + "\n")


if __name__ == "__main__":
    main()
