import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from benchmarks.phase03_arrow_peers import acero_partitioned_input, run_benchmark_worker


def test_benchmark_worker_loads_the_tagged_fixture_first(tmp_path):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    fixture_directory = tmp_path / "tagged"
    fixture_directory.mkdir()
    (checkout / "run_phase_02.py").write_text("ORIGIN = 'checkout'\n", encoding="utf-8")
    (fixture_directory / "run_phase_02.py").write_text("ORIGIN = 'tagged'\n", encoding="utf-8")
    (checkout / "runner_helper.py").write_text(
        "from run_phase_02 import ORIGIN\n", encoding="utf-8"
    )
    script = checkout / "runner.py"
    script.write_text(
        "import json\nfrom runner_helper import ORIGIN\nprint(json.dumps(ORIGIN))\n",
        encoding="utf-8",
    )

    assert run_benchmark_worker(script, fixture_directory, "test") == "tagged"


def test_acero_partitioning_keeps_all_batches_in_every_slice():
    pa = pytest.importorskip("pyarrow")
    batches = [pa.record_batch([pa.array([value], type=pa.uint64())], names=["employee_id"])
               for value in (1, 0, 2, 0, 3, 0, 4, 0)]
    table = pa.Table.from_batches(batches)

    partitioned = acero_partitioned_input(table)

    assert partitioned.num_rows == table.num_rows
    assert partitioned.equals(table)


def test_python_text_evidence_uses_runner_checkout_and_keeps_verified_rounds(monkeypatch, tmp_path):
    benchmarks = Path(__file__).resolve().parents[1] / "benchmarks"
    monkeypatch.syspath_prepend(str(benchmarks))
    import run_python_text as benchmark

    monkeypatch.chdir(tmp_path)
    output = tmp_path / "evidence.json"
    monkeypatch.setattr(sys, "argv", [
        str(benchmarks / "run_python_text.py"),
        "--build", "base", "base-commit", "base.whl", "base",
        "--build", "candidate", "candidate-commit", "candidate.whl", "candidate",
        "--case", "ascii:4:repeated", "--output", str(output),
    ])
    monkeypatch.setattr(benchmark, "check_artifact", lambda site, wheel: {"sha256": wheel.name})
    monkeypatch.setattr(benchmark, "version", lambda _: "test")

    def command_version(command):
        if command == ["git", "-C", str(benchmarks), "rev-parse", "HEAD"]:
            return "runner-commit"
        return None

    def parent_run(script, case, engine, site, index, *args):
        workspace = {"samples": 128 if index == 1 and engine == "candidate" else 64}
        return {
            "engine": engine,
            "median_ns": 100,
            "fresh_process_index": index,
            "workspace_estimate_categories": workspace,
            "workspace_estimate_bytes": workspace["samples"],
            "verification": {"capacities": workspace},
        }

    monkeypatch.setattr(benchmark, "command_version", command_version)
    monkeypatch.setattr(benchmark, "parent_run", parent_run)
    with pytest.raises(RuntimeError, match="workspace differs across builds"):
        benchmark.main()

    evidence = json.loads(output.read_text())
    assert evidence["runner_commit"] == "runner-commit"
    assert evidence["cwd"] == str(tmp_path.resolve())
    assert sorted(run["engine"] for run in evidence["runs"]) == ["base", "candidate"]
    assert [run["fresh_process_index"] for run in evidence["runs"]] == [0, 0]


def test_patch_evidence_gates_peer_arrow_and_compile_cases(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    import python_record_candidates as patch

    macos, memory = patch.workloads("release")
    linux, _ = patch.workloads("linux")
    assert len(set(macos)) == len(macos)
    assert len(patch.PEER_CASES) == 8
    assert set(patch.PEER_CASES) <= set(macos) & set(linux)
    assert len(memory) == 6

    def run(case, engine, index, time):
        return {"kind": "timing", "scenario": case, "engine": engine, "fresh_process_index": index,
                "median_ns": time, "verification": {"error_count": 0}}

    peer = "wide:valid"
    arrow = patch.ARROW_SPEED_CASES[0]
    compile = "compile:accelerated"
    runs = []
    for i in (0, 1):
        runs += [
            run(peer, "published", i, 20), run(peer, "pydantic", i, 10),
            run(peer, "candidate", i, 11), run(arrow, "published", i, 20),
            run(arrow, "candidate", i, 10), run(compile, "published", i, 10),
            run(compile, "candidate", i, 12),
        ]
    summary, review, missed = patch.record_results(runs, "release")
    assert summary[peer]["candidate"]["paired_ratio_to_published"] == 0.55
    assert summary[arrow]["candidate"]["paired_ratio_to_published"] == 0.5
    assert review == [{"case": compile, "paired_ratio": 1.2}]
    assert missed == [{"case": peer, "baseline": "pydantic", "paired_ratio": 1.1}]
    assert patch.record_results(runs, "linux")[2] == []
    with pytest.raises(RuntimeError, match="rounds differ"):
        patch.record_results(runs[:-1], "release")


@pytest.mark.parametrize(("profile", "candidate_ns", "managed_bytes", "fails"), [
    ("release", 120, 100, True),
    ("release", 80, 200, True),
    ("linux", 120, 100, False),
])
def test_patch_runner_saves_evidence_and_signals_mandatory_gate_failures(
    monkeypatch, tmp_path, profile, candidate_ns, managed_bytes, fails,
):
    benchmarks = Path(__file__).resolve().parents[1] / "benchmarks"
    monkeypatch.syspath_prepend(str(benchmarks))
    import python_record_candidates as patch

    baseline = "licanius-0.13.0-py3-none-any.whl"
    baseline_sha = "b" * 64
    (tmp_path / "wheel-manifest.json").write_text(json.dumps({
        "commit": "c" * 40, "distributions": {baseline: baseline_sha},
    }))
    output = tmp_path / "evidence.json.gz"
    step_summary = tmp_path / "step-summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(step_summary))
    monkeypatch.setattr(sys, "argv", [
        "runner", "--profile", profile, "--rounds", "1",
        "--build", "published", str(tmp_path / baseline), "published-site",
        "--build", "candidate", "licanius-0.13.0-test.whl", "candidate-site",
        "--output", str(output),
    ])
    monkeypatch.setattr(
        patch,
        "check_artifact",
        lambda site, wheel: {
            "distributions": {
                "licanius": {
                    "filename": wheel.name,
                    "sha256": baseline_sha if wheel.name == baseline else "candidate-sha",
                }
            },
        },
    )
    monkeypatch.setattr(patch, "version", lambda _: "2.13.4")
    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(
        virtual_memory=lambda: SimpleNamespace(total=1),
    ))
    monkeypatch.setattr(patch, "workloads", lambda _: (("wide:valid",), ("records-memory:100000",)))

    def parent_run(script, scenario, engine, site, index, *args, **kwargs):
        return {"scenario": scenario, "engine": engine, "fresh_process_index": index,
                "median_ns": candidate_ns if engine == "candidate" else 100,
                "verification": {"managed_bytes": managed_bytes if engine == "candidate" else 100}}

    monkeypatch.setattr(patch, "parent_run", parent_run)
    if fails:
        with pytest.raises(SystemExit, match="Benchmark gates failed"):
            patch.main()
    else:
        patch.main()
    with gzip.open(output, "rt", encoding="utf-8") as source:
        evidence = json.load(source)
    assert evidence["complete"]
    assert bool(evidence["missed_speed_targets"]) == (profile == "release" and candidate_ns >= 100)
    assert bool(evidence["workspace_differences"]) == (managed_bytes != 100)
    assert bool(evidence["regression_review"]) == (candidate_ns > 115)
    if candidate_ns > 115:
        assert "Regressions to investigate — 1\n  - `wide:valid`" in step_summary.read_text(encoding="utf-8")


def test_text_peer_worker_uses_selected_installation(tmp_path):
    import licanius

    shadow = tmp_path / "licanius"
    shadow.mkdir()
    (shadow / "__init__.py").write_text("raise RuntimeError('shadowed wheel')\n", encoding="utf-8")
    benchmarks = Path(__file__).resolve().parents[1] / "benchmarks"
    installed_site = Path(licanius.__file__).resolve().parents[1]
    run = subprocess.run([
        sys.executable, str(benchmarks / "phase05_peers.py"),
        "--worker", "python", "valid", "licanius", "1",
        "--warmups", "0", "--samples", "1", "--package-path", str(installed_site),
    ], env={**os.environ, "PYTHONPATH": str(tmp_path)}, check=True, capture_output=True, text=True)
    assert json.loads(run.stdout)["verified"]["error_count"] == 0


@pytest.mark.parametrize("route", ["records", "json", "arrow"])
def test_phase_12_worker_dispatches_through_namespaced_reader(route):
    import licanius as lc

    if route == "arrow":
        pytest.importorskip("pyarrow")
    if route != "records":
        pytest.importorskip(f"licanius_{route}")
    worker = Path(__file__).resolve().parents[1] / "benchmarks" / "run_phase_12.py"
    site = Path(lc.__file__).resolve().parent.parent
    result = subprocess.run(
        [sys.executable, str(worker), "--worker", "--site", str(site), "--route", route,
         "--case", "sparse", "--rows", "4096", "--warmups", "0"],
        input="\n", capture_output=True, text=True, check=True, timeout=20,
    )
    ready, measurements = map(json.loads, result.stdout.splitlines())
    assert ready["producer_bytes"] >= 0
    assert measurements["rows"] == 4096
    assert measurements["error_count"] == 1
    assert measurements["budget_checks"] == ["exact_fit", "one_byte_short", "detail_count_overflow"]


def test_benchmark_verifies_shared_namespace_against_both_wheels(tmp_path):
    from benchmarks.benchmark_wheels import check_split_package

    site = tmp_path / "site"
    facade = tmp_path / "licanius.whl"
    api = tmp_path / "licanius_api.whl"
    for wheel, name in [(facade, "licanius/__init__.py"), (api, "licanius/columns/__init__.py")]:
        path = site / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"current wheel")
        with ZipFile(wheel, "w") as archive:
            archive.writestr(name, path.read_bytes())

    assert set(check_split_package(site, (facade, api), package="licanius")) == {facade.name, api.name}
    (site / "licanius/columns/__init__.py").write_bytes(b"earlier build")
    with pytest.raises(ValueError, match="differs from"):
        check_split_package(site, (facade, api), package="licanius")


def test_c6_rejects_hidden_scan_and_staging_regressions():
    from benchmarks.run_phase_14_c6 import check_workspace

    workload = dict(rows=200, width=500, operation="normalize", coerce=True, cap=0)
    records = dict(workload, managed_bytes=1244)
    parts = {"column_binding": 4224, "report": 1244}
    columns = dict(workload, managed_bytes=sum(parts.values()), managed_categories=parts)
    check_workspace(columns, records)
    with pytest.raises(ValueError, match="unmatched"):
        check_workspace(columns, dict(records, cap=1))
    with pytest.raises(ValueError, match="scan allowance"):
        check_workspace(columns, dict(records, managed_bytes=1243))
    with pytest.raises(ValueError, match="scan allowance"):
        check_workspace(dict(columns, managed_categories={**parts, "report": 1243, "column_row_scratch": 1}), records)
    with pytest.raises(ValueError, match="metadata reservation"):
        check_workspace(dict(columns, managed_categories={"column_metadata": columns["managed_bytes"]}), records)
