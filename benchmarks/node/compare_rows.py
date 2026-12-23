"""Compare installed Node report paths with pinned peers on records and JSON."""

import argparse
from hashlib import sha256
from itertools import islice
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
from run_cross_language import Case, oracle, run_worker, verify, write_fixture  # noqa: E402
from run_phase_02 import cpu_model  # noqa: E402

SEED = 20261223
ENGINES = ("node-licanius-rows", "ajv", "typia", "zod")
CASES = ("rows:100000:valid:100", "rows:100000:sparse:100", "rows:100000:dense:100",
         "rows:1000000:sparse:100")


STRING_LAYOUTS = ("strings", "unique", "mixed")
EXTENDED = {
    **{layout: (("name", "min_length"), ("city", "min_length")) for layout in STRING_LAYOUTS},
    "surrogates": (("name", "invalid_unicode"), ("city", "invalid_unicode")),
    "bigint": (("id", "lower_bound"), ("cents", "lower_bound")),
    "nested": (("customer.id", "lower_bound"), ("customer.name", "min_length")),
    "arrays": (("values.1", "lower_bound"), ("values.3", "lower_bound")),
    "orders": (("id", "lower_bound"), ("items.1.quantity", "lower_bound")),
}


def parse_case(value):
    layout, _, rest = value.partition(":")
    if layout in EXTENDED:
        case = Case.parse(f"rows:{rest}")
        return Case(layout, case.rows, case.distribution, case.cap)
    return Case.parse(value)


def base36(value):
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    result = ""
    while value:
        value, remainder = divmod(value, 36)
        result = digits[remainder] + result
    return result.zfill(4)


def write_records(case, directory):
    if case.layout == "rows":
        return write_fixture(case, directory)
    path = directory / (case.fixture_name + ".json")
    with path.open("w", encoding="utf-8") as output:
        output.write("[")
        for i in range(case.rows):
            bad = case.distribution == "dense" or (case.distribution == "sparse" and i % 997 == 17)
            name = ("Zoë", "Mina", "李")[i % 3]
            number = 0 if bad else i + 1
            wide = str(2**53 if bad else 2**53 + 1 + i)
            if case.layout == "strings":
                row = {"name": "" if bad else name, "city": "" if bad else "東京"}
            elif case.layout == "unique":
                row = {"name": "" if bad else base36(i), "city": "" if bad else base36(case.rows - 1 - i)}
            elif case.layout == "mixed":
                names = ("Zoë", "Lisa", "🧪", "名", "Camille", "A", "Devi", "सिया")
                cities = ("東京", "New York", "東京市", "São Paulo", "A", "⚡", "Köln")
                row = {"name": "" if bad else names[i % len(names)] + str(i),
                       "city": "" if bad else cities[i % len(cities)]}
            elif case.layout == "surrogates":
                row = {"name": "\ud800" if bad else name, "city": "a\udfff" if bad else "🧪"}
            elif case.layout == "bigint":
                row = {"id": wide, "cents": str(0 if bad else 2**62 + i)}
            elif case.layout == "nested":
                row = {"customer": {"id": number, "name": "" if bad else name}}
            elif case.layout == "arrays":
                row = {"values": [1, number, 3, number]}
            else:
                row = {"id": wide, "customer": {"name": name},
                       "items": [{"sku": "X", "quantity": 1}, {"sku": "Y", "quantity": number}]}
            if i:
                output.write(",")
            output.write(json.dumps(row, separators=(",", ":"), ensure_ascii=case.layout == "surrogates"))
        output.write("]")
    return path


def verify_records(case, engine, result):
    if case.layout == "rows":
        return verify(case, engine, result)
    bad = oracle(case)
    expected = list(islice(([i, path, code] for i in bad for path, code in EXTENDED[case.layout]), case.cap))
    if result["valid"] != (not bad) or result["count"] != 2 * len(bad) or result["details"] != expected:
        raise ValueError(f"{engine} disagreed with {case}: {result}")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True, help="Peer project with the candidate tarball installed")
    parser.add_argument("--bundle", type=Path, required=True, help="Verified Node candidate bundle directory")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--records-only", action="store_true", help="Skip raw JSON timings")
    parser.add_argument("--long-warmup", action="store_true",
                        help="Use five processes with ten warmups and fifteen measured calls each")
    parser.add_argument("--warmups", type=int, help="Override the warmup count per process")
    parser.add_argument("--unicode", action="store_true", help="Require well-formed UTF-16 in all string validators")
    parser.add_argument("--case", type=parse_case, action="append")
    args = parser.parse_args()
    processes, warmups, repetitions = (5, 10, 15) if args.long_warmup else (3, 2, 5)
    if args.warmups is not None:
        if args.warmups < 0:
            parser.error("--warmups must be nonnegative")
        warmups = args.warmups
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
    extended = any(case.layout in EXTENDED for case in cases)
    if extended and not args.records_only:
        parser.error("extended workloads require --records-only")
    if args.unicode and any(case.layout not in (*STRING_LAYOUTS, "surrogates", "nested") for case in cases):
        parser.error("--unicode requires strings, unique, mixed, surrogates or nested cases")
    if not args.unicode and any(case.layout == "surrogates" for case in cases):
        parser.error("surrogates cases require --unicode")
    if any(case.layout not in (*EXTENDED, "rows") for case in cases) or len(set(cases)) != len(cases):
        parser.error("provide unique record cases")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    description = {
        "status": "local synthetic installed-package comparison",
        "artifact": manifest,
        "command": sys.argv,
        "configuration": {"seed": SEED, "unicode": args.unicode, "processes": processes, "warmups": warmups,
                          "repetitions": repetitions, "rss_interval_ms": 1},
        "input_boundaries": {
            "records": "Prepared JavaScript objects to exact count and capped ordered findings.",
            "json": "Existing UTF-8 bytes through parsing, validation and report. Peers use JSON.parse.",
        },
        "notes": [
            "node-licanius-trusted opts into direct property access on stable plain records.",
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
            project / "tsconfig.json", project / "unicode.ts", project / "build/unicode.js",
            installed / "trusted.cjs",
        )},
        "fixtures": {}, "runs": [], "summary": [],
    }

    if extended:
        description["harness_sha256"]["extended.mjs"] = digest(project / "extended.mjs")
        if any(case.layout in ("bigint", "orders") for case in cases):
            description["notes"].append("Prepared BigInts use Ajv bigintRange and exact Typia tag expressions.")
        description["notes"].append(
            "Ajv format, Typia tag and Zod refinement share a UTF-16 well-formedness check."
            if args.unicode else "Only Licanius requires well-formed UTF-16. Text fixtures contain valid Unicode.")
    engines = {"records": (*ENGINES, "node-licanius-trusted")}
    if args.records_only:
        del description["input_boundaries"]["json"]
    else:
        engines["json"] = ENGINES
        description["notes"].extend([
            "The JSON corpus uses integer ID tokens, fractional score tokens and unique object keys.",
            "Licanius checks strict token types and duplicate decoded keys. JSON.parse loses those distinctions.",
        ])
    jobs = [(case, route, engine) for case in cases for route, peers in engines.items() for engine in peers]
    randomizer = random.Random(SEED)
    with tempfile.TemporaryDirectory(prefix="licanius-node-rows-") as tmp:
        paths = {case.fixture_name: write_records(case, Path(tmp)) for case in cases}
        for fixture, path in paths.items():
            description["fixtures"][fixture] = {"bytes": path.stat().st_size, "sha256": digest(path)}
        for trial in range(processes):
            order = jobs.copy()
            randomizer.shuffle(order)
            for case, route, engine in order:
                print(f"round {trial + 1} {case} {route} {engine}", file=sys.stderr, flush=True)
                settings = {
                    "engine": engine, "layout": case.layout, "extended": case.layout in EXTENDED,
                    "unicode": args.unicode,
                    "fixture": str(paths[case.fixture_name]),
                    "rows": case.rows, "cap": case.cap, "parseJson": route == "json",
                    "warmups": warmups, "repetitions": repetitions,
                }
                command = ["node", str(project / "peers.mjs"), json.dumps(settings)]
                result = run_worker(command, 0.001, os.environ.copy())
                for output in result["outputs"]:
                    verify_records(case, engine, output)
                description["runs"].append({"trial": trial, "case": str(case), "route": route,
                                            "engine": engine, "command": command, **result})
                if len(description["runs"]) % 10 == 0:
                    args.output.write_text(json.dumps(description) + "\n")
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
