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
