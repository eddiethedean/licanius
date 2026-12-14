"""Keep the ledger and prototype comparison tied to raw candidate evidence."""

from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path


def test_candidate_ledger_evidence():
    root = Path(__file__).resolve().parents[1]
    notes = (root / "docs/releases/0.8.0.md").read_text(encoding="utf-8")
    raw = (root / "docs/releases/0.8.0-macos-arm64.json.gz").read_bytes()
    assert hashlib.sha256(raw).hexdigest() in notes
    evidence = json.loads(gzip.decompress(raw))
    artifact = evidence["candidate"]
    manifest = json.loads((root / "docs/releases/0.8.0-candidate-manifest.json").read_bytes())
    assert manifest["commit"] == artifact["revision"]
    assert len(manifest["files"]) == 9
    assert manifest["files"][artifact["wheel"]] == artifact["wheel_sha256"]
    runs = artifact["cases"]["ledger-1000000"]["runs"]
    assert len(runs) == 3
    expected = [
        [row, field, code, [], None]
        for row in range(999, 50_000, 1_000)
        for field, code in ((0, "lower_bound"), (1, "not_multiple_of"))
    ]
    for run in runs:
        assert len(run["samples_ns"]) == 5
        assert run["expected"] == [1_000_000, 2_000, expected]
        assert run["logical_input_bytes"] == 40_000_000
        assert run["effective_workers"] == 1
    profiles = evidence["memory_profile"]
    assert {p["rows"] for p in profiles} == {100_000, 1_000_000, 5_000_000}
    assert {p["managed_bytes"] for p in profiles} == {56_800}
    assert all(p["producer_array_values_shared"] and p["producer_stream_values_shared"] for p in profiles)


def test_prototype_comparison_evidence():
    root = Path(__file__).resolve().parents[1] / "docs/releases"
    notes = (root / "0.8.0.md").read_text(encoding="utf-8")
    raw = (root / "0.8.0-poc-macos-arm64.json.gz").read_bytes()
    assert hashlib.sha256(raw).hexdigest() in notes
    evidence = json.loads(gzip.decompress(raw))
    original = "12cbe439132fa2ba2883b0cc0b613b6a6a9f8cbdb574ebb90e3e56655fd2dbde"
    variants = {"candidate", "poc", "poc_original"}
    assert evidence["comparison"]["artifacts"] == evidence["repeat"]["artifacts"]

    for group, cells in (("comparison", 54), ("repeat", 9)):
        run = evidence[group]
        assert set(run["artifacts"]) == variants
        assert run["artifacts"]["poc_original"]["sha256"] == original
        assert all(artifact["sha256"] in notes for artifact in run["artifacts"].values())
        timing_counts = Counter((row["scenario"], row["engine"]) for row in run["runs"])
        rss_counts = Counter((row["scenario"], row["engine"]) for row in run["rss_runs"])
        assert len(timing_counts) == cells
        assert timing_counts == {cell: 5 for cell in rss_counts}
        assert set(rss_counts.values()) == {1}
        assert all(len(row["timings_ns"]) == 9 for row in run["runs"])

    json_sparse = [
        row for row in evidence["comparison"]["runs"]
        if row["scenario"] == "json:500000:sparse:100"
    ]
    assert len(json_sparse) == 15
    assert len({row["input_sha256"] for row in json_sparse}) == 1
    assert {(row["verification"]["error_count"], row["verification"]["samples"]) for row in json_sparse} == {(500, 100)}
