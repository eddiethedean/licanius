import pytest

from scripts.release_artifacts import parse_approval, prepare, sha256, verify


@pytest.fixture
def candidate(tmp_path):
    source = tmp_path / "tested"
    for index in range(6):
        directory = source / f"dist-{index}"
        directory.mkdir(parents=True)
        (directory / f"licanius-0.1.0-wheel{index}.whl").write_bytes(bytes([index]))
    directory = source / "dist-sdist"
    directory.mkdir()
    (directory / "licanius-0.1.0.tar.gz").write_bytes(b"source")
    bundle = tmp_path / "candidate"
    prepare(source, bundle, "abc", "0.1.0")
    return bundle, sha256(bundle / "manifest.json")


def test_approved_candidate(candidate):
    bundle, digest = candidate
    verify(bundle, "abc", "0.1.0", digest)


@pytest.mark.parametrize("change", ["wheel", "source", "extra", "missing", "manifest", "commit", "approval"])
def test_candidate_rejects_changes(candidate, change):
    bundle, digest = candidate
    wheel = next((bundle / "dist").glob("*.whl"))
    commit = "abc"
    if change == "wheel":
        wheel.write_bytes(b"changed")
    elif change == "source":
        (bundle / "dist/licanius-0.1.0.tar.gz").write_bytes(b"changed")
    elif change == "extra":
        (bundle / "dist/extra.whl").touch()
    elif change == "missing":
        wheel.unlink()
    elif change == "manifest":
        (bundle / "manifest.json").write_text("{}")
    elif change == "commit":
        commit = "different"
    else:
        digest = "0" * 64
    with pytest.raises(ValueError):
        verify(bundle, commit, "0.1.0", digest)


def test_annotated_approval():
    digest = "a" * 64
    message = f"Release v0.1.0\n\ncandidate-run: 123\nmanifest-sha256: {digest}"
    assert parse_approval(message) == {"candidate-run": "123", "manifest-sha256": digest}
    for invalid in ("", message + "\ncandidate-run: 456", message.replace("123", "abc"),
                    message.replace(digest, "short")):
        with pytest.raises(ValueError):
            parse_approval(invalid)


def test_release_tag(tmp_path, monkeypatch):
    import subprocess

    from scripts.release_artifacts import tag_approval

    monkeypatch.chdir(tmp_path)

    def git(*args):
        return subprocess.check_output(["git", *args], text=True).strip()

    git("init", "-q")
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.1.0"\n')
    (tmp_path / "Cargo.toml").write_text('[workspace.package]\nversion = "0.1.0"\n')
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "candidate")
    git("tag", "v0.1.0")
    with pytest.raises(ValueError, match="annotated"):
        tag_approval("v0.1.0")
    git("tag", "-d", "v0.1.0")
    digest = "a" * 64
    git("-c", "user.name=Test", "-c", "user.email=test@example.org", "tag", "-a",
        "v0.1.0", "-m", f"candidate-run: 123\nmanifest-sha256: {digest}")
    assert tag_approval("v0.1.0")["manifest-sha256"] == digest
    with pytest.raises(ValueError, match="version"):
        tag_approval("v0.2.0")
    git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "--allow-empty", "-qm", "later")
    with pytest.raises(ValueError, match="checked-out"):
        tag_approval("v0.1.0")
