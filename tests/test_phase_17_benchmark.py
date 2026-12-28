"""Evidence invariants that do not depend on timing or the local CPU."""
import gzip
import json
from pathlib import Path
from statistics import median
from xml.etree import ElementTree

import pytest

from benchmarks.phase17_evidence import NAME, chart, check_evidence, logical_bytes


ROOT = Path(__file__).resolve().parents[1]


def test_phase17_measurements_and_charts():
    with gzip.open(ROOT / "docs/benchmark-results" / NAME) as stream:
        evidence = json.load(stream)
    check_evidence(evidence)
    cases = evidence["cases"]
    assert len(cases) == 594
    for sample in cases:
        times = sample["elapsed_ns"]
        assert len(times) == 3 and all(len(trial) == 7 for trial in times)
        measured = [ns for trial in times for ns in trial[2:]]
        assert min(measured) == sample["min_ns"] > 0
        assert median(measured) == sample["median_ns"]
        assert max(measured) == sample["max_ns"]
        assert sample["logical_payload_bytes"] == logical_bytes(sample)
    for host in ("python", "node"):
        path = ROOT / f"docs/benchmark-graphics/phase-0.17-{host}.svg"
        assert path.read_text(encoding="utf-8") == chart(cases, host)
        ElementTree.parse(path)
    with pytest.raises(ValueError, match="manifest"):
        check_evidence(dict(evidence, commit="0" * 40))
    with pytest.raises(ValueError, match="Missing RSS"):
        check_evidence(dict(evidence, rss=evidence["rss"][1:]))
    with pytest.raises(ValueError, match="Missing workload"):
        check_evidence(dict(evidence, cases=cases[1:]))


@pytest.mark.parametrize(("values", "density", "failed", "payload"), [
    ("mixed", "sparse", 1, 12490), ("unique", "late", 1, 12990),
    ("shared", "valid", 0, 13000), ("mixed", "dense", 1000, 3000),
])
def test_logical_view_lengths(values, density, failed, payload):
    case = dict(rows=1000, layout="Utf8View", values=values, density=density, count=failed)
    assert logical_bytes(case) == payload


def test_phase17_normalization_oracle_checks_the_entire_column():
    pa = pytest.importorskip("pyarrow")
    from benchmarks.phase17_roundtrip import check_output

    values = [10**12 - 1, 10**12, 2**53 + 1]
    column = pa.chunked_array([values[:2], values[2:]], type=pa.uint64())
    table = pa.table({"order_id": column})
    check_output(table, values)
    with pytest.raises(AssertionError):
        check_output(table, [*values[:2], 2**53])
