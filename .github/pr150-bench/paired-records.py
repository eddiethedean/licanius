"""Rotate the published baseline, previous candidate and updated candidate."""
from itertools import permutations
from pathlib import Path
from statistics import median
import json
import subprocess
import sys

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "benchmarks"))
import run_phase_12 as harness

target = Path(sys.argv[1])
sites = dict(zip(("baseline", "previous", "candidate"), map(Path, sys.argv[2:]), strict=True))
results = {}
for route, case, counts in (
    ("records", "normalize_unchanged", (4096, 65536)),
    ("records", "normalize_mixed", (4096, 65536)),
    ("arrow", "wide_arrow_text", (0,)),
):
    for count in counts:
        runs = {key: [] for key in sites}
        results[f"{route}.{case}.{count}"] = runs
        for order in permutations(sites):
            for key in order:
                run = harness.measure(sites[key], route, case, count, 31)
                assert run["rows"] == count and run["error_count"] == 0 and run["prefix"] == []
                assert len(run["budget_checks"]) == 3
                runs[key].append(run)
            target.write_text(json.dumps(results, indent=2) + "\n")
        a, b, c = ([median(r["warm_ns"]) for r in group] for group in runs.values())
        print(case, count, *(round(median(series)/1e3, 2) for series in (a,b,c)),
              f"{median(z/x-1 for x,z in zip(a,c)):+.1%}",
              f"{median(z/y-1 for y,z in zip(b,c)):+.1%}", flush=True)
