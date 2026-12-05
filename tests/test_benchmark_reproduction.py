import json
from pathlib import Path
import sys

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
