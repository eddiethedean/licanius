"""Keep the ledger summary and fixture handoff tied to raw candidate evidence."""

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
