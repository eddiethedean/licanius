"""Check the annotated npm handoff without registry writes or credentials."""

import io
import json
from hashlib import sha256
from urllib.error import HTTPError

import pytest

from scripts import verify_npm_release as npm

COMMIT = "b" * 40
REPO = "example/licanius"
MESSAGE = f"Verified npm manifest SHA-256 {'a' * 64}\nNode candidate run: 123"
RUN = {
    "head_repository": {"full_name": REPO},
    "head_sha": COMMIT,
    "head_branch": "main",
    "path": ".github/workflows/node-candidate.yml",
    "event": "workflow_dispatch",
    "conclusion": "success",
}
MANIFEST = {
    "name": "licanius",
    "version": "0.15.0",
    "tarball": "licanius-0.15.0.tgz",
    "integrity": "sha512-test",
    "sha256": sha256(b"archive").hexdigest(),
}


def test_annotated_tag_and_candidate():
    assert npm.approval(MESSAGE) == ("123", "a" * 64)
    npm.check_run(RUN, REPO, COMMIT)


@pytest.mark.parametrize("text", ["", MESSAGE + "\n" + MESSAGE, MESSAGE[:-1] + "x", MESSAGE[1:]])
def test_reject_ambiguous_or_missing_approval(text):
    with pytest.raises(ValueError, match="tag field"):
        npm.approval(text)


@pytest.mark.parametrize("changes", [
    {"head_repository": {"full_name": "fork/licanius"}},
    {"head_sha": "c" * 40},
    {"head_branch": "feature"},
    {"path": ".github/workflows/ci.yml"},
    {"event": "pull_request"},
    {"conclusion": "cancelled"},
])
def test_only_the_approved_candidate_run(changes):
    with pytest.raises(ValueError, match="successful Node candidate"):
        npm.check_run(RUN | changes, REPO, COMMIT)


def test_manifest_must_match_digest_and_tag_before_verification(tmp_path):
    raw = json.dumps(MANIFEST).encode()
    (tmp_path / "manifest.json").write_bytes(raw)
    with pytest.raises(ValueError, match="Unapproved"):
        npm.check_bundle(tmp_path, tmp_path, COMMIT, "v0.15.0", "0" * 64)
    with pytest.raises(ValueError, match="release tag"):
        npm.check_bundle(tmp_path, tmp_path, COMMIT, "v0.15.1", sha256(raw).hexdigest())


@pytest.mark.parametrize("status", [404, 403, 429, 500])
def test_only_metadata_404_permits_staging(monkeypatch, status):
    def unavailable(url, timeout):
        raise HTTPError(url, status, "registry", None, None)

    monkeypatch.setattr(npm, "urlopen", unavailable)
    if status == 404:
        assert not npm.already_public(MANIFEST)
    else:
        with pytest.raises(HTTPError):
            npm.already_public(MANIFEST)


@pytest.mark.parametrize("case", ["identical", "integrity", "different host", "bytes", "missing archive"])
def test_retries_check_the_public_bytes(monkeypatch, case):
    tarball = f"{npm.REGISTRY}/{MANIFEST['version']}"
    url = f"{npm.REGISTRY}/-/{MANIFEST['tarball']}"
    metadata = {
        "name": MANIFEST["name"],
        "version": MANIFEST["version"],
        "dist": {
            "integrity": "wrong" if case == "integrity" else MANIFEST["integrity"],
            "tarball": "https://example.org/wrong" if case == "different host" else url,
        },
    }

    def fetch(request, timeout):
        if request == tarball:
            return io.BytesIO(json.dumps(metadata).encode())
        assert request == url
        if case == "missing archive":
            raise HTTPError(url, 404, "absent", None, None)
        return io.BytesIO(b"different" if case == "bytes" else b"archive")

    monkeypatch.setattr(npm, "urlopen", fetch)
    if case == "identical":
        assert npm.already_public(MANIFEST)
    else:
        with pytest.raises(HTTPError if case == "missing archive" else ValueError):
            npm.already_public(MANIFEST)


@pytest.mark.parametrize("case", ["published", "pending", "changed", "wrong_commit", "wrong_checkout"])
def test_post_approval_check(monkeypatch, case):
    manifest_commit = "c" * 40 if case == "wrong_commit" else COMMIT
    checkout = "e" * 40 if case == "wrong_checkout" else COMMIT
    raw = json.dumps(dict(MANIFEST, commit=manifest_commit)).encode()
    annotation = {
        "object": {"sha": COMMIT},
        "message": MESSAGE.replace("a" * 64, sha256(raw).hexdigest()),
    }
    responses = iter([
        json.dumps({"object": {"type": "tag", "sha": "d" * 40}}),
        json.dumps(annotation),
        raw + b" " if case == "changed" else raw,
    ])
    monkeypatch.setattr(npm.subprocess, "check_output", lambda args: next(responses))
    checked = []

    def check(manifest):
        checked.append(manifest)
        return case == "published"

    monkeypatch.setattr(npm, "already_public", check)
    if case == "published":
        npm.verify_public_release("0.15.0", checkout)
    else:
        errors = {
            "pending": "not yet public", "changed": "Unapproved",
            "wrong_commit": "does not match", "wrong_checkout": "Checked-out commit differs",
        }
        with pytest.raises(ValueError, match=errors[case]):
            npm.verify_public_release("0.15.0", checkout)
    assert checked == ([json.loads(raw)] if case in ("published", "pending") else [])
