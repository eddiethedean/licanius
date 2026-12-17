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
