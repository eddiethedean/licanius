import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import ModuleType
from zipfile import ZipFile

from benchmarks.benchmark_wheels import PACKAGES

import pytest

from benchmarks import run_refactor_compatibility as harness


@pytest.mark.parametrize("value", [2.0, True, type("IntSubclass", (int,), {})(2)])
def test_normalized_output_requires_exact_scalar_types(value):
    expected = 1 if type(value) is bool else 2
    with pytest.raises(RuntimeError, match="incorrect type or value"):
        harness._check_normalized_output(
            [{"quantity": value}], [{"quantity": expected}], ["quantity"], "JSON",
        )


def test_optimized_python_rejects_a_wrong_report_count():
    result = subprocess.run(
        [sys.executable, "-O", "-c", """
from types import SimpleNamespace
from benchmarks.run_refactor_compatibility import _check_report

report = SimpleNamespace(errors=(), error_count=123)
_check_report(report, [], 4)
"""],
        cwd=Path(harness.__file__).resolve().parents[1],
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "expected 4 errors, got 123" in result.stderr


@pytest.mark.parametrize("worker", [harness._capture_worker, harness._measurement_worker])
@pytest.mark.parametrize(
    "mismatched_module",
    [
        "licanius",
        "licanius_api",
        "licanius.arrow",
        "licanius_api.records",
        "licanius_arrow._arrow_native",
        "licanius_records._records_native",
        "licanius_json._json_native",
    ],
)
def test_worker_rejects_imports_that_do_not_match_wheel(monkeypatch, tmp_path, worker, mismatched_module):
    site = tmp_path / "site"
    wheel = tmp_path / "licanius-0.13.0-test.whl"
    modules = {}
    for package in PACKAGES:
        with ZipFile(tmp_path / f"{package}-0.13.0-test.whl", "w") as archive:
            files = {package: "__init__.py"}
            if package in PACKAGES[:2]:
                for namespace in ("arrow", "json", "records"):
                    files[f"{package}.{namespace}"] = namespace + ".py"
            else:
                native = f"_{package.split('_')[1]}_native"
                files[f"{package}.{native}"] = native + ".so"
            for name, filename in files.items():
                member = f"{package}/{filename}"
                installed = site / member
                installed.parent.mkdir(parents=True, exist_ok=True)
                installed.write_bytes(b"verified file")
                archive.write(installed, member)
                module = ModuleType(name)
                module.__file__ = str(installed)
                modules[name] = module

    # Exercise both a package from another site and an extra extension inside
    # the right site whose filename was absent from the wheel.
    wrong_file = (
        tmp_path / "other-site" / "licanius" / "__init__.py"
        if mismatched_module == "licanius"
        else site / mismatched_module.split(".")[0] / "other.so"
    )
    wrong_file.parent.mkdir(parents=True, exist_ok=True)
    wrong_file.write_bytes(b"different file")
    modules[mismatched_module].__file__ = str(wrong_file)
    monkeypatch.setattr(harness, "import_module", modules.__getitem__)
    with pytest.raises(RuntimeError, match="imported outside verified wheel files") as caught:
        worker(site, wheel)
    assert str(caught.value).startswith(f"{mismatched_module} imported outside")


@pytest.mark.parametrize("bad_call", [2, 5], ids=["warmup", "timed"])
def test_dispatch_timing_checks_results_after_the_first_call(monkeypatch, bad_call):
    pa = pytest.importorskip("pyarrow")
    import licanius

    original = licanius.arrow.Reader.validate
    calls = 0

    def validate_arrow_reader(self, source, **options):
        nonlocal calls
        calls += 1
        report = original(self, source, **options)
        return (
            original(
                licanius.arrow.read(
                    pa.table(
                        {
                            "ident": pa.array([], pa.uint64()),
                            "quantity": pa.array([], pa.uint16()),
                            "label": pa.array([], pa.string()),
                        }
                    )
                ),
                source,
                **options,
            )
            if calls == bad_call
            else report
        )

    monkeypatch.setattr(licanius.arrow.Reader, "validate", validate_arrow_reader)
    with pytest.raises(RuntimeError, match="Arrow validation: expected 1 rows, got 0"):
        harness._dispatch_timings(licanius, warmups=1, repetitions=2, calls_per_sample=2)


def test_scalar_batch_checks_later_numeric_output(monkeypatch):
    import licanius

    original = licanius.json.Reader.normalize
    calls = 0

    def normalize_json_reader(self, source, **options):
        nonlocal calls
        calls += 1
        report, rows = original(self, source, **options)
        if calls == 3:
            rows[1]["wide"] = int(rows[1]["wide"])
        return report, rows

    monkeypatch.setattr(licanius.json.Reader, "normalize", normalize_json_reader)
    with pytest.raises(RuntimeError, match="numeric_json_output, call 3: .*field wide"):
        harness._scalar_batch_timings(licanius, rows=4, warmups=1, repetitions=2)


def test_manifest_binds_the_wheel_digest(tmp_path):
    wheel = tmp_path / "licanius-0.13.0-test.whl"
    for package in PACKAGES:
        (tmp_path / f"{package}-0.13.0-test.whl").write_bytes(b"wheel bytes")
    manifest = tmp_path / "wheel-manifest.json"
    data = {
        "schema_version": 2,
        "distributions": harness._wheel_digests(wheel),
        "commit": "a" * 40,
        "cargo_lock_sha256": "b" * 64,
        "wheel": wheel.name,
        "wheel_sha256": harness._sha256(wheel),
        "build_environment": {},
    }
    manifest.write_text(json.dumps(data), encoding="utf-8")
    assert harness._verified_manifest(manifest, wheel) == data

    wheel.write_bytes(b"different wheel bytes")
    with pytest.raises(RuntimeError, match="wheel SHA-256 does not match"):
        harness._verified_manifest(manifest, wheel)


@pytest.mark.skipif(shutil.which("git") is None, reason="Git is needed to archive a committed build")
def test_build_manifest_uses_the_requested_commit(monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.chdir(repo)
    lockfile = repo / "Cargo.lock"
    lockfile.write_bytes(b"committed lockfile\n")
    (repo / ".gitattributes").write_bytes(b"Cargo.lock text eol=lf\n")
    expected_digest = harness._sha256(lockfile)
    subprocess.run(["git", "init", "-q"], check=True)
    subprocess.run(["git", "add", ".gitattributes", "Cargo.lock"], check=True)
    subprocess.run([
        "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "-qm", "Pin the original lockfile",
    ], check=True)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    lockfile.write_bytes(b"modified lockfile\n")
    (repo / "untracked").touch()

    wheel = tmp_path / "dist" / "licanius-0.13.0-test.whl"
    run = subprocess.run

    def run_build(command, **kwargs):
        if command[:2] != [sys.executable, "scripts/build_adapter_wheels.py"]:
            return run(command, **kwargs)
        source = kwargs["cwd"]
        assert source.joinpath("Cargo.lock").read_bytes() == b"committed lockfile\n"
        assert not source.joinpath("untracked").exists()
        for package in PACKAGES:
            (wheel.parent / f"{package}-0.13.0-test.whl").write_bytes(b"stub wheel")

    monkeypatch.setattr(harness.subprocess, "run", run_build)
    monkeypatch.setattr(harness, "_tool_version", lambda *args, **kwargs: "test")
    manifest = harness._build_wheel(commit, wheel.parent)
    data = harness._verified_manifest(manifest, wheel)
    assert data["commit"] == commit
    assert data["cargo_lock_sha256"] == expected_digest


def test_capture_records_all_namespaced_constructors_and_reader_methods(monkeypatch):
    import inspect

    import licanius as lc

    before = harness._capture_reader_interfaces(lc)
    assert before["arrow"]["constructors"]["Settings"] == str(inspect.signature(lc.arrow.Settings))
    assert before["records"]["constructors"]["read_one"] == str(inspect.signature(lc.records.read_one))
    assert "normalize" in before["json"]["readers"]["Reader"]
    assert "validate" in before["records"]["readers"]["SingleReader"]
    assert "check_schema" in before["arrow"]["readers"]["Reader"]
    monkeypatch.setattr(lc.arrow, "__all__", [name for name in lc.arrow.__all__ if name != "Dictionary"])
    monkeypatch.delattr(lc.arrow, "Dictionary")
    after = harness._capture_reader_interfaces(lc)
    assert "Dictionary" in before["arrow"]["exports"]
    assert "Dictionary" not in after["arrow"]["exports"]
    assert before["arrow"]["constructors"] == after["arrow"]["constructors"]
