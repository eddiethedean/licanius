from argparse import Namespace
from pathlib import Path
from zipfile import ZipFile

import pytest

import licanius


@pytest.fixture
def benchmark(monkeypatch):
    pytest.importorskip("psutil", reason="Phase 0.3 benchmark dependency")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    import run_phase_03

    return run_phase_03


def test_unknown_row_pattern_is_rejected_before_allocating_rows(benchmark, monkeypatch):
    def unexpected_input(*args):
        pytest.fail("invalid benchmark scenarios should be rejected before preparing rows")

    monkeypatch.setattr(benchmark, "make_rows", unexpected_input)
    with pytest.raises(ValueError, match="unknown Python record pattern: misssing"):
        benchmark.rows_case(101, "misssing+iterable", 100, "candidate-1")


@pytest.mark.parametrize("package_matches", [False, True], ids=["python-package", "native-extension"])
def test_worker_rejects_a_preloaded_install(benchmark, monkeypatch, tmp_path, package_matches):
    if package_matches:
        monkeypatch.setattr(licanius, "__file__", str(tmp_path / "licanius" / "__init__.py"))
    module = "licanius._native" if package_matches else "licanius"
    with pytest.raises(RuntimeError, match=f"expected {module} in"):
        benchmark.worker(Namespace(package_path=str(tmp_path)))


def test_wheel_check_rejects_an_extra_native_module(benchmark, tmp_path):
    shadow, expected = benchmark.NATIVE_MODULE_FILES[:2]
    package = tmp_path / "site" / "licanius"
    package.mkdir(parents=True)
    (package / expected).write_bytes(b"packaged extension")
    (package / shadow).write_bytes(b"extension from a different build")
    wheel = tmp_path / "test.whl"
    with ZipFile(wheel, "w") as archive:
        archive.write(package / expected, f"licanius/{expected}")

    with pytest.raises(ValueError, match="contains a native module absent from"):
        benchmark.check_artifact(package.parent, wheel)
