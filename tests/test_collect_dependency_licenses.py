import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import collect_dependency_licenses as collect


def _dependency(tmp_path, name, contents=None):
    source = tmp_path / name
    source.mkdir()
    if contents is not None:
        (source / "LICENSE").write_bytes(contents)
    return {
        "name": name,
        "version": "1.0.0",
        "source": "registry+test",
        "manifest_path": str(source / "Cargo.toml"),
        "license": "MIT",
    }


def _snapshot():
    return (
        collect.NOTICE_FILE.read_bytes(),
        {path.name: path.read_bytes() for path in collect.LICENSE_DIR.iterdir()},
    )


@pytest.fixture
def existing_bundle(tmp_path, monkeypatch):
    packages = [_dependency(tmp_path, "original", b"original license")]
    monkeypatch.setattr(collect, "ROOT", tmp_path)
    monkeypatch.setattr(collect, "LICENSE_DIR", tmp_path / "LICENSES" / "third_party")
    monkeypatch.setattr(collect, "NOTICE_FILE", tmp_path / "LICENSES" / "THIRD-PARTY-NOTICES.md")

    def cargo(*args, **kwargs):
        return SimpleNamespace(stdout=json.dumps({"packages": packages}))

    monkeypatch.setattr(collect.subprocess, "run", cargo)
    collect.main()
    next(collect.LICENSE_DIR.iterdir()).write_bytes(b"local edits to the previous license")
    return packages


def test_late_dependency_failure_preserves_previous_bundle(tmp_path, existing_bundle):
    previous = _snapshot()
    valid = _dependency(tmp_path, "a-valid", b"replacement license")
    missing = _dependency(tmp_path, "z-missing")
    existing_bundle[:] = [missing, valid]

    with pytest.raises(SystemExit, match=r"No upstream license or notice file found for z-missing 1\.0\.0"):
        collect.main()

    assert _snapshot() == previous

    existing_bundle[:] = [valid]
    collect.main()
    inventory, files = _snapshot()
    assert list(files.values()) == [b"replacement license"]
    assert f"(LICENSES/third_party/{next(iter(files))})" in inventory.decode("utf-8")
    assert b"`a-valid`" in inventory


def test_inventory_install_failure_restores_previous_bundle(tmp_path, existing_bundle, monkeypatch):
    previous = _snapshot()
    existing_bundle[:] = [_dependency(tmp_path, "replacement", b"replacement license")]
    replace = Path.replace

    def fail_inventory_replace(path, target):
        if target == collect.NOTICE_FILE:
            raise PermissionError("injected inventory install failure")
        return replace(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_inventory_replace)
        with pytest.raises(PermissionError, match="injected inventory install failure"):
            collect.main()

    assert _snapshot() == previous
    assert set(collect.LICENSE_DIR.parent.iterdir()) == {collect.LICENSE_DIR, collect.NOTICE_FILE}


def test_rollback_failure_keeps_recovery_files(tmp_path, existing_bundle, monkeypatch, capsys):
    previous_inventory, previous_files = _snapshot()
    existing_bundle[:] = [_dependency(tmp_path, "replacement", b"replacement license")]
    rename = Path.rename

    def fail_inventory_replace(path, target):
        raise PermissionError("injected inventory install failure")

    def fail_backup_restore(path, target):
        if path.name == "previous":
            raise PermissionError("injected backup restore failure")
        return rename(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_inventory_replace)
        patch.setattr(Path, "rename", fail_backup_restore)
        with pytest.raises(PermissionError, match="injected backup restore failure"):
            collect.main()

    with pytest.raises(SystemExit, match="License refresh is blocked by"):
        collect.main()

    staging, = tmp_path.glob(".license-refresh-*")
    assert f"Recovery files are at {staging}" in capsys.readouterr().err
    backup = staging / "previous"
    assert collect.NOTICE_FILE.read_bytes() == previous_inventory
    assert {path.name: path.read_bytes() for path in backup.iterdir()} == previous_files


def test_backup_cleanup_failure_allows_next_refresh(tmp_path, existing_bundle, monkeypatch, capsys):
    _, previous_files = _snapshot()
    existing_bundle[:] = [_dependency(tmp_path, "replacement", b"replacement license")]

    def fail_cleanup(path):
        raise PermissionError("injected backup cleanup failure")

    with monkeypatch.context() as patch:
        patch.setattr(collect.shutil, "rmtree", fail_cleanup)
        collect.main()

    staging, = tmp_path.glob(".license-refresh-*")
    assert f"Could not remove license refresh files at {staging}" in capsys.readouterr().err
    backup = staging / "previous"
    assert {path.name: path.read_bytes() for path in backup.iterdir()} == previous_files
    inventory, files = _snapshot()
    assert b"`replacement`" in inventory
    assert list(files.values()) == [b"replacement license"]

    existing_bundle[:] = [_dependency(tmp_path, "next", b"next license")]
    collect.main()

    inventory, files = _snapshot()
    assert b"`next`" in inventory
    assert list(files.values()) == [b"next license"]
    assert list(tmp_path.glob(".license-refresh-*")) == [staging]
