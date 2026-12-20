"""Exercise publication recovery entirely in a temporary directory."""

from email.message import Message

import pytest

from scripts.adapter_release import ORDER, check_requirements, digest, rehearse


@pytest.mark.parametrize("dependency", [None, "typing_extensions", "typing_extensions>=4.15,<5"])
def test_interface_requires_a_conditional_typing_backport(dependency):
    metadata = Message()
    if dependency is not None:
        metadata["Requires-Dist"] = dependency
    with pytest.raises(ValueError, match="typing_extensions only on Python 3.11"):
        check_requirements("licanius-api", metadata, "0.13.0")

    metadata = Message()
    metadata["Requires-Dist"] = 'typing_extensions<5,>=4.15; python_version < "3.13"'
    check_requirements("licanius-api", metadata, "0.13.0")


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


@pytest.mark.parametrize("filename", [
    "licanius_records-0.12.0-cp311-abi3-macosx_11_0_arm64.whl",
    "licanius_records-0.12.0.tar.gz",
])
def test_manifest_rejects_mixed_python_artifact_revisions(filename, tmp_path, monkeypatch):
    from scripts import adapter_release

    commit = "a" * 40
    old_commit = "b" * 40
    artifact = tmp_path / filename
    second = tmp_path / "licanius-0.12.0-py3-none-any.whl"
    artifact.write_bytes(b"current build")
    second.write_bytes(b"current interface")
    adapter_release.record_python_artifact(second, commit)

    def inventory(*args, **kwargs):
        return {
            "version": "0.12.0", "targets": [],
            "files": {
                artifact.name: {
                    "kind": "wheel" if artifact.suffix == ".whl" else "sdist",
                    "sha256": digest(artifact),
                },
                second.name: {"kind": "wheel", "sha256": digest(second)},
            },
        }

    monkeypatch.setattr(adapter_release, "artifact_inventory", inventory)
    with pytest.raises(ValueError, match="missing build provenance"):
        adapter_release.make_manifest(tmp_path, set(), complete=True, expected_commit=commit)

    adapter_release.record_python_artifact(artifact, commit)
    new = adapter_release.make_manifest(tmp_path, set(), complete=True, expected_commit=commit)
    assert new["commit"] == commit
    assert new["files"][artifact.name]["sha256"] == digest(artifact)

    artifact.write_bytes(b"previous build of same version")
    with pytest.raises(ValueError, match="build provenance hash differs"):
        adapter_release.make_manifest(tmp_path, set(), complete=True, expected_commit=commit)

    adapter_release.record_python_artifact(artifact, old_commit)
    with pytest.raises(ValueError, match="different source revisions"):
        adapter_release.make_manifest(tmp_path, set(), complete=True, expected_commit=commit)


@pytest.mark.parametrize("project", ["licanius-records", "licanius-json", "licanius-arrow"])
def test_sdist_declared_license_must_exist_at_archive_root(project, tmp_path):
    import io
    import tarfile

    from scripts import adapter_release

    version = "0.12.1"
    stem = f"{project.replace('-', '_')}-{version}"
    archive = tmp_path / f"{stem}.tar.gz"
    members = {
        "pyproject.toml": b"[build-system]\n",
        "PKG-INFO": (
            f"Metadata-Version: 2.4\nName: {project}\nVersion: {version}\n"
            f"Requires-Dist: licanius-api=={version}\n"
            "License-File: LICENSE\n\n"
        ).encode(),
    }
    for name in adapter_release.LICENSE_FILES:
        # Maturin included the notices in the nested crate. The archive root
        # LICENSE declared in PKG-INFO was missing.
        nested = "LICENSES/LICENSE" if name == "LICENSE" else name
        members[f"crates/{project}/{nested}"] = (adapter_release.ROOT / name).read_bytes()

    def write_archive():
        with tarfile.open(archive, "w:gz") as stream:
            for name, content in members.items():
                entry = tarfile.TarInfo(f"{stem}/{name}")
                entry.size = len(content)
                stream.addfile(entry, io.BytesIO(content))

    write_archive()
    with pytest.raises(ValueError, match=r"declared License-File 'LICENSE' missing"):
        adapter_release.sdist_details(archive, version)

    members["LICENSE"] = (adapter_release.ROOT / "LICENSE").read_bytes()
    write_archive()
    assert adapter_release.sdist_details(archive, version) == project
