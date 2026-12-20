import json
import sys
from argparse import Namespace
from io import StringIO
from types import ModuleType
from zipfile import ZipFile

import pytest

from benchmarks import run_phase_06 as runner


@pytest.mark.parametrize("changed_file", ["__init__.py", "_bridge.py"])
def test_json_benchmark_rejects_mismatched_installed_python_file(tmp_path, changed_file):
    from benchmarks.benchmark_wheels import PACKAGES

    wheel = tmp_path / "licanius-0.13.0-test.whl"
    site = tmp_path / "site"
    members = {}
    for package in PACKAGES:
        (site / package).mkdir(parents=True)
        with ZipFile(tmp_path / f"{package}-0.13.0-test.whl", "w") as archive:
            for name in ("__init__.py", "_bridge.py"):
                member = f"{package}/{name}"
                members[member] = b"# original"
                archive.writestr(member, members[member])
                (site / member).write_bytes(members[member])

    artifact = runner.installed_wheel(str(site), str(wheel))
    assert artifact.verified_files == {site / name for name in members}

    changed = "licanius_json/" + changed_file
    (site / changed).write_bytes(b"# modified Python file\n")
    with pytest.raises(RuntimeError, match="installed file does not match wheel") as error:
        runner.installed_wheel(str(site), str(wheel))
    assert changed in str(error.value)


@pytest.mark.parametrize("paired", [False, True], ids=["single-wheel", "paired-wheels"])
def test_json_benchmark_preserves_wheel_order_and_sample_pairs(monkeypatch, tmp_path, paired):
    output = tmp_path / "record.json"
    command = ["run_phase_06.py", "--site", "candidate", "--wheel", "candidate.whl",
               "--rows", "1", "--output", str(output)]
    if paired:
        command.extend(["--baseline-site", "baseline", "--baseline-wheel", "baseline.whl"])
    monkeypatch.setattr(sys, "argv", command)
    monkeypatch.setitem(sys.modules, "psutil", ModuleType("psutil"))

    def installed_wheel(site, wheel):
        return runner.InstalledWheel(tmp_path / site, tmp_path / wheel, site, frozenset())

    measured = []
    samples = {"baseline": (100, 200, 400), "candidate": (110, 220, 50)}

    def measure_call(args, artifact, input_path, engine, psutil):
        label = artifact.site.name
        repetition = measured.count((label, engine))
        measured.append((label, engine))
        return {
            "engine": engine,
            "median_ns": samples[label][repetition],
            "external_rss_delta_bytes": 0,
        }

    monkeypatch.setattr(runner, "installed_wheel", installed_wheel)
    monkeypatch.setattr(runner, "measure_call", measure_call)
    assert runner.run_parent(runner.parse_args()) == 0
    record = json.loads(output.read_text())

    if not paired:
        assert record["wheel_sha256"] == "candidate"
        assert record["medians"]["native"]["latency_ns"] == [110, 220, 50]
        assert len(record["runs"]) == 6
        assert "rounds" not in record
        return

    assert record["rounds"] == [
        {"repetition": 0, "wheel_order": ["baseline", "candidate"],
         "engine_order": ["native", "python_json_rows"]},
        {"repetition": 1, "wheel_order": ["candidate", "baseline"],
         "engine_order": ["python_json_rows", "native"]},
        {"repetition": 2, "wheel_order": ["baseline", "candidate"],
         "engine_order": ["native", "python_json_rows"]},
    ]
    assert measured == [
        (label, engine)
        for round_ in record["rounds"]
        for engine in round_["engine_order"]
        for label in round_["wheel_order"]
    ]
    for engine in runner.ENGINES:
        latency = record["paired_latency"][engine]
        assert latency["change_percent_by_round"] == pytest.approx([10, 10, -87.5])
        assert latency["median_change_percent"] == pytest.approx(10)


def test_json_timing_worker_waits_for_start_before_validating(monkeypatch, capsys, tmp_path):
    payload = tmp_path / "empty.json"
    payload.write_bytes(b"[]")

    def unexpected_verification(_args):
        pytest.fail("timing worker began verification before the parent sent the start signal")

    monkeypatch.setattr(runner, "expected_result", unexpected_verification)
    monkeypatch.setattr(sys, "stdin", StringIO(""))
    args = Namespace(input=payload, text_heavy=False, measure_rss=False, max_errors=100)

    with pytest.raises(RuntimeError, match="did not receive a start signal"):
        runner.installed_worker(args)

    assert json.loads(capsys.readouterr().out)["ready"] is True
