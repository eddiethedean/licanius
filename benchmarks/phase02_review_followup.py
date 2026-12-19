#!/usr/bin/env python3
"""Paired fresh-process review-hardening check (release-profile wheels)."""
from __future__ import annotations

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
import hashlib
import json
import platform
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path

from phase02_release_matrix import SCENARIOS, prepare

CASES = (
    "primitive:1000000:valid:100",
    "primitive:1000000:dense:100",
    "typed:100000:valid:list:100",
    "lookup:100000:16:shuffled:valid",
    "dynamic-keys:4", "dynamic-keys:16",
    "coercion:100000:100:unique:report:valid:100",
    "coercion:100000:100:unique:output:valid:100",
    "compile:4:cold:0", "compile:4:warm:0",
)


def worker(case: str, site: str, repetitions: int) -> dict:
    if case.startswith("dynamic-keys:"):
        sys.path.insert(0, site)
        import licanius as li

        width = int(case.split(":")[1])
        names = [f"field_{i}" for i in range(width)]
        schema = type("Dynamic", (li.ValidationModel,), {"__annotations__": dict.fromkeys(names, li.UInt8)}).compile()
        keys = [(" " + name)[1:] for name in names]
        assert all(a == b and a is not b for a, b in zip(names, keys))
        random.Random(20261201).shuffle(keys)
        rows = [dict.fromkeys(keys, 4) for _ in range(100_000)]
        estimate = legacy(schema).estimate_workspace(mode="rows")
        call = lambda: legacy(schema).validate_rows(rows, memory_budget=estimate.required_bytes)
        def verify(result):
            assert result.valid and result.rows_examined == len(rows)
            assert result.managed_bytes == estimate.required_bytes
            return {"rows_examined": result.rows_examined, "error_count": result.error_count,
                    "managed_bytes": result.managed_bytes}
    else:
        call, verify, _ = prepare(SCENARIOS[case], "current", site)
    for _ in range(3):
        verify(call())
    batch = 128 if case.startswith("compile:") else 1
    timings = []
    for _ in range(repetitions):
        start = time.perf_counter_ns()
        for _ in range(batch):
            result = call()
        timings.append((time.perf_counter_ns() - start) / batch)
        verification = verify(result)
        del result
    return {"median_ns": statistics.median(timings), "timings_ns": timings, "verification": verification}


def sha(path: str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--site")
    parser.add_argument("--baseline-site")
    parser.add_argument("--candidate-site")
    parser.add_argument("--baseline-wheel")
    parser.add_argument("--candidate-wheel")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--repetitions", type=int, default=7)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(worker(args.case, args.site, args.repetitions)))
        return
    sites = {"baseline": args.baseline_site, "candidate": args.candidate_site}
    assert args.output and all(sites.values())
    rng = random.Random(20261201)
    records = []
    for case in CASES:
        pairs = []
        for round_number in range(args.rounds):
            order = list(sites)
            rng.shuffle(order)
            pair = {"round": round_number, "order": order}
            for label in order:
                result = subprocess.check_output([sys.executable, __file__, "--worker", "--case", case,
                    "--site", sites[label], "--repetitions", str(args.repetitions)], text=True)
                pair[label] = json.loads(result)
            pairs.append(pair)
        changes = [(p["candidate"]["median_ns"] / p["baseline"]["median_ns"] - 1) * 100 for p in pairs]
        records.append({"case": case, "pairs": pairs, "paired_median_percent_change": statistics.median(changes),
                        "baseline_median_ns": statistics.median(p["baseline"]["median_ns"] for p in pairs),
                        "candidate_median_ns": statistics.median(p["candidate"]["median_ns"] for p in pairs)})
        print(case, f"{statistics.median(changes):+.2f}%", flush=True)
    result = {"kind": "advisory paired review regression check (not a published-wheel certification)",
              "platform": platform.platform(), "machine": platform.machine(), "python": sys.version,
              "rounds": args.rounds, "repetitions": args.repetitions, "workers": 1,
              "baseline_wheel_sha256": sha(args.baseline_wheel), "candidate_wheel_sha256": sha(args.candidate_wheel),
              "records": records}
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
