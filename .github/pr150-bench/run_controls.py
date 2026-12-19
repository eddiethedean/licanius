"""Measure matched public calls and compatibility wrappers on the same host."""
from pathlib import Path
from statistics import median
import json
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks"))
import run_phase_12 as harness

old, candidate, destination = map(Path, sys.argv[1:])
worker = Path(__file__).with_name("controls_worker.py")
sites = [("baseline", old), ("candidate", candidate)]
calls = {name: [] for name, _ in sites}
focused = {case: {name: [] for name, _ in sites} for case in ("empty", "dense")}
for round_index in range(12):
    for name, site in sites[::1 if round_index % 2 == 0 else -1]:
        raw = subprocess.check_output([sys.executable, "-I", "-S", str(worker), str(ROOT), str(site)])
        calls[name].append(json.loads(raw))
        for case, expected in (("empty", 0), ("dense", 4096)):
            run = harness.measure(site, "arrow", case, 4096, 151)
            assert run["rows"] == run["error_count"] == expected
            assert len(run["prefix"]) == min(100, expected)
            assert run["managed_bytes"] == 56080
            focused[case][name].append(run)
    destination.write_text(json.dumps({"calls": calls, "focused": focused}, indent=2) + "\n")

for case, variants in calls["candidate"][0].items():
    old_medians = [median(run[case]["fresh"]) for run in calls["baseline"]]
    for variant in variants:
        new_medians = [median(run[case][variant]) for run in calls["candidate"]]
        paired = [new / old - 1 for old, new in zip(old_medians, new_medians, strict=True)]
        print(f"{case} {variant}: {median(paired):+.1%}, {sum(p > 0.15 for p in paired)}/12 above 15%")
for case, pair in focused.items():
    paired = [median(new["warm_ns"]) / median(old["warm_ns"]) - 1
              for old, new in zip(pair["baseline"], pair["candidate"], strict=True)]
    print(f"arrow.{case} project harness: {median(paired):+.1%}, {sum(p > 0.15 for p in paired)}/12 above 15%")
