"""Summarize complete pairs and keep each within-round delta in the result."""

from collections import defaultdict
import csv
import json
from pathlib import Path
from statistics import median
import sys


def summaries(path):
    trial = json.loads(path.read_text())
    rounds = trial.get("timing_processes") or trial["process_rounds"]
    pairs = defaultdict(dict)
    for run in trial["runs"]:
        assert run.get("kind", "timing") == "timing"
        version = run["engine"].split("/", 1)[0]
        assert version in ("published", "candidate")
        key = run.get("fixture", run["scenario"]), run["fresh_process_index"]
        assert version not in pairs[key]
        assert len(run["timings_ns"]) == trial["repetitions"]
        pairs[key][version] = run

    for fixture in sorted({fixture for fixture, _ in pairs}):
        selected = [pairs[fixture, i] for i in range(rounds)]
        assert all(set(pair) == {"published", "candidate"} for pair in selected), fixture
        baseline = [pair["published"] for pair in selected]
        candidate = [pair["candidate"] for pair in selected]
        deltas = [100 * (new["median_ns"] / old["median_ns"] - 1)
                  for old, new in zip(baseline, candidate, strict=True)]
        for before, after in zip(baseline, candidate, strict=True):
            for field in ("rows", "calls_per_sample", "layout"):
                assert before.get(field) == after.get(field), (fixture, field)
            for field in ("error_count", "samples"):
                assert before["verification"][field] == after["verification"][field], (fixture, field)
        yield {
            "suite": path.stem,
            "fixture": fixture,
            "fresh_pairs": len(selected),
            "published_ms": round(median(row["median_ns"] for row in baseline) / 1e6, 6),
            "candidate_ms": round(median(row["median_ns"] for row in candidate) / 1e6, 6),
            "paired_change_pct": round(median(deltas), 2),
            "pair_min_pct": round(min(deltas), 2),
            "pair_max_pct": round(max(deltas), 2),
            "pairs_candidate_slower": sum(delta > 0 for delta in deltas),
            "published_managed_bytes": max(row["verification"]["managed_bytes"] for row in baseline),
            "candidate_managed_bytes": max(row["verification"]["managed_bytes"] for row in candidate),
            "published_effective_workers": max(row["verification"]["effective_workers"] for row in baseline),
            "candidate_effective_workers": max(row["verification"]["effective_workers"] for row in candidate),
            "pair_changes_pct": ", ".join(f"{delta:.2f}" for delta in deltas),
        }


output = Path(sys.argv[1])
rows = [row for path in sys.argv[2:] for row in summaries(Path(path))]
with output.open("w", newline="") as stream:
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
for row in rows:
    print(f"{row['suite']:13} {row['fixture']:52} {row['published_ms']:10.6f} "
          f"{row['candidate_ms']:10.6f} {row['paired_change_pct']:+7.2f}% "
          f"[{row['pair_min_pct']:+6.2f}, {row['pair_max_pct']:+6.2f}] "
          f"{row['pairs_candidate_slower']}/{row['fresh_pairs']}")
