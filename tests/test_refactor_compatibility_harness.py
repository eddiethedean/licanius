import json
from pathlib import Path
import shutil
import subprocess
import sys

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


def test_manifest_binds_the_wheel_digest(tmp_path):
    wheel = tmp_path / "licanius.whl"
    wheel.write_bytes(b"wheel bytes")
    manifest = tmp_path / "wheel-manifest.json"
    data = {
        "schema_version": 1,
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

    wheel = tmp_path / "dist" / "licanius.whl"
    run = subprocess.run

    def run_build(command, **kwargs):
        if command[:2] != ["maturin", "build"]:
            return run(command, **kwargs)
        source = kwargs["cwd"]
        assert source.joinpath("Cargo.lock").read_bytes() == b"committed lockfile\n"
        assert not source.joinpath("untracked").exists()
        wheel.write_bytes(b"stub wheel")

    monkeypatch.setattr(harness.subprocess, "run", run_build)
    monkeypatch.setattr(harness, "_tool_version", lambda *args, **kwargs: "test")
    manifest = harness._build_wheel(commit, wheel.parent)
    data = harness._verified_manifest(manifest, wheel)
    assert data["commit"] == commit
    assert data["cargo_lock_sha256"] == expected_digest
