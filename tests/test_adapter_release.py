"""Exercise publication recovery entirely in a temporary directory."""

import pytest

from scripts.adapter_release import ORDER, digest, rehearse


def candidate(directory):
    directory.mkdir()
    manifest = {"version": "0.12.0.dev0", "commit": "candidate", "files": {}}
    for project in ORDER:
        artifact = directory / f"{project}.fixture"
        artifact.write_text(project, encoding="utf-8")
        manifest["files"][artifact.name] = {"project": project, "sha256": digest(artifact)}
    return manifest


def test_rehearsal_resumes_only_verified_missing_files(tmp_path):
    artifacts, registry = tmp_path / "artifacts", tmp_path / "registry"
    manifest = candidate(artifacts)
    ordered = [f"{project}.fixture" for project in ORDER]
    interrupted = rehearse(manifest, artifacts, registry, stop_after=4)
    assert interrupted == {"complete": False, "copied": ordered[:4]}
    resumed = rehearse(manifest, artifacts, registry)
    assert resumed == {"complete": True, "copied": ordered[4:]}
    assert rehearse(manifest, artifacts, registry) == {"complete": True, "copied": []}


def test_rehearsal_stops_before_copying_when_any_hash_differs(tmp_path):
    artifacts, registry = tmp_path / "artifacts", tmp_path / "registry"
    manifest = candidate(artifacts)
    rehearse(manifest, artifacts, registry, stop_after=3)
    name = f"{ORDER[0]}.fixture"
    (registry / name).write_text("corrupted", encoding="utf-8")
    missing = registry / f"{ORDER[3]}.fixture"
    with pytest.raises(ValueError, match="hash diverges"):
        rehearse(manifest, artifacts, registry)
    assert not missing.exists()
    changed = {**manifest, "commit": "different"}
    with pytest.raises(ValueError, match="different approved manifest"):
        rehearse(changed, artifacts, registry)
    assert not missing.exists()


def test_manifest_source_is_verified_independently_of_checkout(tmp_path, monkeypatch):
    import io
    import json
    import tarfile
    from scripts import adapter_release

    commit = "a" * 40
    revisions = (("licanius-engine", commit), ("licanius-pyo3", commit))
    paths = {}
    for project, revision in revisions:
        path = tmp_path / f"{project}-0.12.0.crate"
        data = json.dumps({"git": {"sha1": revision}}).encode()
        with tarfile.open(path, "w:gz") as archive:
            member = tarfile.TarInfo(f"{path.stem}/.cargo_vcs_info.json")
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
        paths[path.name] = {"kind": "crate", "sha256": digest(path)}
    inventory = {"version": "0.12.0", "targets": [], "files": paths}
    monkeypatch.setattr(adapter_release, "artifact_inventory", lambda *a, **k: inventory)

    manifest = adapter_release.make_manifest(tmp_path, set(), complete=True, expected_commit=commit)
    assert manifest["commit"] == commit
    assert adapter_release.make_manifest(tmp_path, set(), complete=True, supplied=manifest) == manifest
    with pytest.raises(ValueError, match="expected commit"):
        adapter_release.make_manifest(tmp_path, set(), complete=True, expected_commit="b" * 40)
    with pytest.raises(ValueError, match="supplied manifest"):
        adapter_release.make_manifest(tmp_path, set(), complete=True, supplied={**manifest, "commit": "b" * 40})

    path = tmp_path / next(iter(paths))
    with tarfile.open(path, "w:gz") as archive:
        data = json.dumps({"git": {"sha1": "b" * 40}}).encode()
        member = tarfile.TarInfo(f"{path.stem}/.cargo_vcs_info.json")
        member.size = len(data)
        archive.addfile(member, io.BytesIO(data))
    with pytest.raises(ValueError, match="different source revisions"):
        adapter_release.make_manifest(tmp_path, set(), complete=True)
