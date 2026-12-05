"""Summarize exact benchmark pairs and verify the archived fixture coverage."""

from collections import defaultdict
import json
from pathlib import Path
from statistics import median
import sys


ROOT = Path(sys.argv[1])
print("| Run | Workload | Baseline | Baseline ms | Candidate ms | Paired change | Faster pairs | Workers | Managed bytes |")
print("| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |")
for name, cases, labels in (
    ("arrow", 5, {"published", "pr63", "candidate"}),
    ("arrow-repeat", 3, {"published", "pr63", "candidate"}),
    ("rows", 5, {"pr63", "candidate"}),
):
    evidence = json.loads((ROOT / f"{name}.json").read_text())
    assert len(evidence["runs"]) == cases * 6 * len(labels), name
    fixtures = defaultdict(lambda: defaultdict(dict))
    for item in evidence["runs"]:
        label = item["engine"].split("/", 1)[0]
        pair = fixtures[item["fixture"]][item["fresh_process_index"]]
        assert label not in pair
        pair[label] = item
    assert len(fixtures) == cases
    for fixture, rounds in sorted(fixtures.items()):
        assert set(rounds) == set(range(6))
        pairs = [rounds[index] for index in range(6)]
        assert all(set(pair) == labels for pair in pairs)
        candidates = [pair["candidate"] for pair in pairs]
        candidate_ms = median(item["median_ns"] for item in candidates) / 1e6
        for baseline in sorted(labels - {"candidate"}):
            bases = [pair[baseline] for pair in pairs]
            baseline_ms = median(item["median_ns"] for item in bases) / 1e6
            deltas = []
            for base, candidate in zip(bases, candidates, strict=True):
                before, after = base["verification"], candidate["verification"]
                assert before["error_count"] == after["error_count"]
                assert before["effective_workers"] == after["effective_workers"]
                if baseline == "pr63":
                    assert before["capacities"] == after["capacities"]
                deltas.append(100 * (candidate["median_ns"] / base["median_ns"] - 1))
            verified = candidates[0]["verification"]
            faster = sum(delta < 0 for delta in deltas)
            print(f"| {name} | {fixture} | {baseline} | {baseline_ms:.6f} | {candidate_ms:.6f} | "
                  f"{median(deltas):+.2f}% | {faster}/6 | {verified['effective_workers']} | "
                  f"{verified['managed_bytes']} |")
