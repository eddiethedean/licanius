import gzip
import json
import sys
from argparse import Namespace
from dataclasses import replace
from io import StringIO
from pathlib import Path

import pytest

from licanius import JsonDocumentError

from benchmarks import run_phase_06_peers as peers
from benchmarks.run_phase_06_peers import CASES, build_route, compatibility_probes, verify_dict_output


def test_native_route_agrees_with_the_feature_probes():
    for name, (payload, strict, coerce) in compatibility_probes().items():
        for case_name, expected in (("strict-text", strict), ("output-typed", coerce)):
            case = replace(CASES[case_name], rows=1)
            route = build_route("native", case, payload)
            try:
                result = route.call()
            except JsonDocumentError:
                assert name == "duplicate_key"
                assert not expected
                continue
            if case.mode == "output":
                report, output = result
                assert (output is not None) == expected
            else:
                report = result
            assert report.valid == expected, (name, case.mode)


def test_normalized_dictionary_oracle_checks_order_and_types():
    case = replace(CASES["output-typed"], rows=1, text_heavy=False)
    good = {"order_id": 2**53 + 1, "quantity": 3, "expedited": False}
    verify_dict_output([good], case, 0)
    with pytest.raises(AssertionError, match="keys"):
        verify_dict_output([dict(reversed(tuple(good.items())))], case, 0)
    with pytest.raises(RuntimeError, match="quantity"):
        verify_dict_output([{**good, "quantity": 3.0}], case, 0)


def test_preserved_peer_results_identify_distinct_failure_contracts():
    root = Path(__file__).resolve().parents[1]
    archive = root / "docs/benchmark-results/phase-0.6-competitors-macos-arm64.json.gz"
    with gzip.open(archive, "rt", encoding="utf-8") as handle:
        record = json.load(handle)
    assert record["process_rounds"] == 3 and record["timed_calls"] == 5
    assert record["cases"].keys() == CASES.keys()
    cases = record["cases"]
    for test in cases.values():
        for engine in test["engines"].values():
            assert len(engine["timing"]) == 3
            assert all(len(run["timings_ns"]) == 5 for run in engine["timing"])
            assert engine["rss"]["external_rss_peak_bytes"] >= engine["rss"]["external_rss_baseline_bytes"]
    sparse = cases["strict-sparse"]["engines"]
    assert sparse["native"]["timing"][0]["verification"]["findings"] == 200
    assert sparse["native"]["timing"][0]["verification"]["samples"] == 100
    assert sparse["msgspec"]["timing"][0]["verification"] == {"first_failure_row": 499}
    assert sparse["pydantic"]["timing"][0]["verification"] == {"findings": 200}


@pytest.mark.parametrize("layout", ["patch-reversed", "patch-escaped", "patch-random",
                                    "patch-alternating", "patch-wide", "patch-output-unique",
                                    "patch-output-unique-unicode", "patch-switch", "patch-mixed"])
def test_patch_controls_preserve_fixture_semantics(layout, tmp_path):
    from hashlib import sha256

    from benchmarks.run_phase_06_peers import PATCH_CASES

    case = replace(PATCH_CASES[layout], rows=6)
    path = tmp_path / "fixture.json"
    size, digest = case.payload(path)
    payload = path.read_bytes()
    assert (size, digest) == (len(payload), sha256(payload).hexdigest())
    rows = json.loads(payload)
    assert all(row["order_id"] == 2**53 + 1 + index for index, row in enumerate(rows))
    route = build_route("native", case, payload)
    assert route.verify(route.call(), True)["findings"] == 0


@pytest.mark.parametrize(
    "variant_labels, reserved_label",
    [(["baseline-native"], "baseline-native"), (["comparison", "comparison"], "comparison")],
)
def test_benchmark_rejects_reserved_and_duplicate_variant_labels(
    monkeypatch, capsys, variant_labels, reserved_label
):
    command = ["run_phase_06_peers.py", "--site", "candidate", "--wheel", "candidate.whl",
               "--output", "result.json"]
    for label in variant_labels:
        command.extend(["--variant", label, "comparison-revision", "peer", "peer.whl"])
    monkeypatch.setattr(sys, "argv", command)

    def unexpected_parent(_args):
        pytest.fail("invalid variant label reached wheel verification")

    monkeypatch.setattr(peers, "parent", unexpected_parent)

    with pytest.raises(SystemExit, match="^2$"):
        peers.main()
    assert f"variant label {reserved_label!r} is reserved or already in use" in capsys.readouterr().err


def test_pyarrow_adapter_returns_an_empty_report_without_running_compute(monkeypatch):
    pa = pytest.importorskip("pyarrow")
    pc = pytest.importorskip("pyarrow.compute")
    empty = pa.table({
        "order_id": pa.array([], type=pa.uint64()),
        "quantity": pa.array([], type=pa.uint16()),
        "expedited": pa.array([], type=pa.bool_()),
    })
    monkeypatch.setattr(peers, "arrow_loader", lambda _case: lambda _payload: empty)

    def unexpected_compute(_failed):
        pytest.fail("indices_nonzero must not run on an empty table")

    monkeypatch.setattr(pc, "indices_nonzero", unexpected_compute)
    case = peers.PATCH_CASES["patch-empty"]
    route = build_route("pyarrow", case, b"[]")
    assert route.verify(route.call(), True) == {"findings": 0, "samples": 0}


def test_timing_worker_waits_for_start_before_calling_adapter(monkeypatch, capsys, tmp_path):
    payload = tmp_path / "empty.json"
    payload.write_bytes(b"[]")

    def unexpected_call():
        pytest.fail("timing worker started before the parent signaled readiness")

    route = peers.Route(unexpected_call, lambda *_args: {}, "empty fixture")
    monkeypatch.setattr(peers, "build_route", lambda *_args: route)
    monkeypatch.setattr(sys, "stdin", StringIO(""))
    args = Namespace(case=["patch-empty"], engine=["pydantic"], input=payload, rss=False)

    with pytest.raises(RuntimeError, match="missing benchmark start signal"):
        peers.worker(args)

    assert json.loads(capsys.readouterr().out) == {"ready": True, "paths": []}
