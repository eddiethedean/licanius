"""Exercise the coordinated GitHub Release with temporary bundles and a fake gh."""

import json
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError

import pytest

from scripts import github_release as release

TAG = "v0.15.0"
COMMIT = "b" * 40
TAG_OBJECT = "c" * 40
PYTHON = json.dumps({
    "version": "0.15.0", "commit": COMMIT, "files": {"x.whl": {"sha256": "a" * 64}},
}).encode()
NODE = json.dumps({
    "version": "0.15.0", "commit": COMMIT, "name": "licanius",
    "tarball": "licanius-0.15.0.tgz", "sha256": "d" * 64,
}).encode()
PY_DIGESTS = b"a" * 64 + b"  x.whl\n"
ALL_DIGESTS = b"d" * 64 + b"  licanius-0.15.0.tgz\n" + PY_DIGESTS


@pytest.fixture
def registry(monkeypatch):
    for name, value in {
        "RELEASE_TAG": TAG, "RELEASE_COMMIT": COMMIT, "TAG_OBJECT": TAG_OBJECT,
        "GITHUB_REPOSITORY": "example/licanius", "GITHUB_RUN_ID": "42",
        "CI_RUN": "123", "MANIFEST_SHA": sha256(PYTHON).hexdigest(),
        "NODE_RUN": "456", "NODE_MANIFEST_SHA": sha256(NODE).hexdigest(),
    }.items():
        monkeypatch.setenv(name, value)

    state = {"entries": [], "created": [], "published": [], "refs": [TAG_OBJECT, TAG_OBJECT]}
    state["message"] = f"Node candidate run: 456\nVerified npm manifest SHA-256 {sha256(NODE).hexdigest()}"

    def fake_gh(*args):
        if args[:2] == ("run", "download"):
            run = args[2]
            name = {"123": "release-distributions", "456": "node-release-candidate"}[run]
            assert args[args.index("--name") + 1] == name
            directory = Path(args[args.index("--dir") + 1])
            (directory / "manifest.json").write_bytes({"123": PYTHON, "456": NODE}[run])
        elif args[0] == "api" and "/git/ref/tags/" in args[1]:
            return json.dumps({"object": {"type": "tag", "sha": state["refs"].pop(0)}})
        elif args[0] == "api" and args[1].endswith("/git/tags/" + TAG_OBJECT):
            return json.dumps({"object": {"sha": COMMIT}, "message": state["message"]})
        elif args[:2] == ("api", "--paginate"):
            return json.dumps([state["entries"]])
        elif args[:2] == ("release", "create"):
            assert args[2] == TAG and "--verify-tag" in args and "--generate-notes" in args
            assert args[args.index("--target") + 1] == COMMIT
            state["created"].append(args[args.index("--notes") + 1])
            files = {Path(p).name: Path(p).read_bytes() for p in args[args.index("--notes") + 2:]}
            state["published"].append(files)
            state["entries"].append({
                "tag_name": TAG, "draft": False, "prerelease": False, "html_url": "release",
                "assets": [{"name": name, "digest": "sha256:" + sha256(data).hexdigest(),
                            "state": "uploaded"} for name, data in files.items()],
            })
            return "release"
        else:
            pytest.fail(f"Unexpected gh operation: {args}")

    monkeypatch.setattr(release, "gh", fake_gh)
    monkeypatch.setattr(release, "already_public", lambda node: True)
    return state


def test_publish_exact_assets_then_verify_idempotently(registry):
    registry["entries"].append({"tag_name": "apple-silicon-handoff", "draft": True})
    release.release(publish=True)
    assert registry["published"] == [{
        "manifest.json": PYTHON, "digests.sha256": PY_DIGESTS,
        "npm-manifest.json": NODE, "public-files.sha256": ALL_DIGESTS,
    }]
    assert "npmjs.com/package/licanius/v/0.15.0" in registry["created"][0]
    registry["refs"].append(TAG_OBJECT)
    release.release(publish=True)
    assert len(registry["created"]) == 1


def test_python_only_never_waits_for_node(monkeypatch, registry):
    registry["message"] = "Python and Rust only"
    monkeypatch.setenv("NODE_RUN", "")
    monkeypatch.setenv("NODE_MANIFEST_SHA", "")
    monkeypatch.setattr(release, "already_public", lambda _: pytest.fail("unexpected npm lookup"))
    release.release(publish=True)
    assert registry["published"] == [{"manifest.json": PYTHON, "digests.sha256": PY_DIGESTS}]
    assert "npm" not in registry["created"][0]


def test_missing_node_outputs_cannot_skip_npm_approval(monkeypatch, registry):
    monkeypatch.setenv("NODE_RUN", "")
    monkeypatch.setenv("NODE_MANIFEST_SHA", "")
    with pytest.raises(ValueError, match="npm approval differs"):
        release.release(publish=True)
    assert not registry["created"]


def test_wrong_public_tarball_stops_immediately(monkeypatch, registry):
    def mismatch(_):
        raise ValueError("Public npm tarball differs")

    monkeypatch.setattr(release, "already_public", mismatch)
    with pytest.raises(ValueError, match="tarball differs"):
        release.release(publish=True)
    assert not registry["created"]


def test_rehearsal_does_not_create_a_release(registry):
    release.release(publish=False)
    assert not registry["created"]


@pytest.mark.parametrize("field", ["MANIFEST_SHA", "NODE_MANIFEST_SHA", "RELEASE_COMMIT", "RELEASE_TAG"])
def test_mismatched_approval_stops_before_publication(monkeypatch, registry, field):
    monkeypatch.setenv(field, "v0.15.1" if field == "RELEASE_TAG" else "0" * 64)
    with pytest.raises(ValueError, match="Unapproved manifest|Wrong release"):
        release.release(publish=True)
    assert not registry["created"]


def test_tag_replaced_before_creation(registry):
    registry["refs"][-1] = "e" * 40
    with pytest.raises(ValueError, match="tag changed"):
        release.release(publish=True)
    assert not registry["created"]


@pytest.mark.parametrize("existing", [{"draft": True}, {"prerelease": True}, {"assets": []}])
def test_never_overwrite_a_draft_prerelease_or_incomplete_release(registry, existing):
    registry["entries"].append({"tag_name": TAG, "draft": False, "prerelease": False, **existing})
    with pytest.raises(ValueError, match="Review|Missing or different"):
        release.release(publish=True)
    assert not registry["created"]


def test_wait_for_approval_and_registry_propagation(monkeypatch, registry):
    responses = iter([False, HTTPError("tarball", 404, "pending", None, None), True])

    def public(_):
        value = next(responses)
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(release, "already_public", public)
    monkeypatch.setattr(release.time, "sleep", lambda _: None)
    release.release(publish=True)
    assert len(registry["created"]) == 1


def test_timeout_never_announces_an_unpublished_tarball(monkeypatch, registry):
    times = iter([0, 1201])
    monkeypatch.setattr(release.time, "monotonic", lambda: next(times))
    monkeypatch.setattr(release, "already_public", lambda _: False)
    with pytest.raises(TimeoutError, match="rerun only"):
        release.release(publish=True)
    assert not registry["created"]
