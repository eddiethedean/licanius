from pathlib import Path

import pytest


@pytest.fixture
def benchmark(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    import run_cross_language

    return run_cross_language


def test_u64_fixture_preserves_adjacent_values_past_safe_integer_limit(benchmark, tmp_path):
    import pyarrow as pa

    case = benchmark.Case.parse("arrow-u64:20:sparse:3")
    fixture = benchmark.write_fixture(case, tmp_path)
    with pa.ipc.open_stream(str(fixture)) as batches:
        table = batches.read_all()
    assert table.schema.field("id").type == pa.uint64()
    assert table["id"][0].as_py() == 9007199254740993
    assert table["id"][17].as_py() == 9007199254740992
    assert table["id"][18].as_py() == 9007199254741011


def test_exact_count_and_order_are_independent_of_cap(benchmark):
    case = benchmark.Case.parse("rows:1015:sparse:3")
    expected = [[17, 0, "lower_bound"], [17, 1, "upper_bound"], [1014, 0, "lower_bound"]]
    benchmark.verify(case, "licanius", {"valid": False, "count": 4, "details": expected})
    with pytest.raises(ValueError, match="exact count"):
        benchmark.verify(case, "ajv", {"valid": False, "count": 3, "details": expected})
    with pytest.raises(ValueError, match="ordered prefix"):
        benchmark.verify(case, "typia", {"valid": False, "count": 4, "details": expected[::-1]})
    zero_cap = benchmark.Case.parse("rows:1015:sparse:0")
    benchmark.verify(zero_cap, "zod", {"valid": False, "count": 4, "details": []})


def test_sample_only_peer_checks_membership_without_claiming_exact_count(benchmark):
    case = benchmark.Case.parse("arrow:1015:sparse:3")
    one_finding = [[1014, 1, "lower_bound"]]
    benchmark.verify(case, "frictionless", {"valid": False, "count": None, "details": one_finding})
    with pytest.raises(ValueError, match="unexpected sampled report"):
        benchmark.verify(case, "frictionless", {"valid": False, "count": 1, "details": one_finding})
    with pytest.raises(ValueError, match="unexpected sampled finding"):
        benchmark.verify(case, "frictionless", {"valid": False, "count": None,
                                                "details": [[18, 0, "lower_bound"]]})
