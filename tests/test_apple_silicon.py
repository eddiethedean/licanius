"""Check the split-package release inventory and local handoff boundary."""

import json
from pathlib import Path, PurePosixPath
import re
import shlex
from zipfile import ZipFile

import pytest

from scripts import adapter_release, apple_silicon, package_node, release_artifacts


ROOT = Path(__file__).resolve().parents[1]


def node_example_pages():
    runner = (ROOT / "tests/node/docs.mjs").read_text(encoding="utf-8")
    pages = set(re.findall(r"""['"](README\.md|docs/[\w/.-]+\.md)['"]""", runner))
    assert {"README.md", "docs/NODE_API.md", "docs/guide/CSV_RECORDS.md"} <= pages
    return pages


def test_apple_silicon_archive_includes_node_example_pages():
    script = (ROOT / "scripts/test_apple_silicon_node.sh").read_text(encoding="utf-8")
    command, = (line for line in script.splitlines() if line.strip().startswith("git archive "))
    paths = shlex.split(command.split("|")[0])[3:]
    for page in node_example_pages():
        assert any(PurePosixPath(page).is_relative_to(path) for path in paths), page


def test_node_candidate_triggers_on_example_pages():
    workflow = (ROOT / ".github/workflows/node-candidate.yml").read_text(encoding="utf-8")
    paths = workflow.split("  pull_request:", 1)[1].split("  workflow_dispatch:", 1)[0]
    triggers = set(re.findall(r"^      - '([^']+)'$", paths, re.MULTILINE))
    assert node_example_pages() <= triggers


def test_default_ci_and_release_inventories():
    matrix = Path(__file__).resolve().parents[1] / ".github/release-wheels.json"
    ci = {job["name"] for job in release_artifacts.wheel_matrix(matrix)}
    assert len(ci) == 6 and not any(name.startswith("macos-") for name in ci)
    assert adapter_release.ADAPTER_TARGETS == ci | {"macos-aarch64"}
    assert len(apple_silicon.inventory("0.15.0")) == 10  # five wheels plus provenance
    platforms = package_node.TARGETS - {"darwin-arm64"}
    package_node.check_targets(platforms, local=False, ci_only=True)
    for invalid, ci_only in ((platforms, False), (platforms - {"win32-x64"}, True),
                             (package_node.TARGETS, True)):
        with pytest.raises(ValueError, match="binary targets"):
            package_node.check_targets(invalid, local=False, ci_only=ci_only)


@pytest.mark.parametrize("change", ["ok", "archive", "missing", "revision", "report", "addon"])
def test_split_package_handoff(tmp_path, monkeypatch, change):
    commit = "a" * 40
    monkeypatch.setattr(apple_silicon.mac, "approved_tree", lambda root, sha: "b" * 40)
    # The adapter verifier's native wheels, hashes and revision have separate tests.
    def verify_wheels(directory, targets, *, complete, expected_commit):
        assert targets == {"macos-aarch64"} and not complete and expected_commit == commit

    monkeypatch.setattr(adapter_release, "make_manifest", verify_wheels)
    stage = tmp_path / "stage"
    stage.mkdir()
    names = apple_silicon.inventory(adapter_release.project_version())
    for name in names:
        (stage / name).write_bytes(b"fixture")
    for name in apple_silicon.REPORTS:
        (stage / name).write_bytes(b'<testsuite tests="1" failures="0" errors="0" skipped="0"/>')
    (stage / "darwin-arm64.node").write_bytes(b"native")
    (stage / "darwin-arm64.toolchain").write_text(apple_silicon.TRIPLE)
    (stage / "darwin-arm64.commit").write_text(commit)
    manifest = apple_silicon.validate(stage, commit)
    if change == "revision":
        manifest["commit"] = "c" * 40
    if change == "report":
        (stage / "stress.xml").write_bytes(b'<testsuite tests="1" failures="1" errors="0" skipped="0"/>')
    if change == "addon":
        (stage / "darwin-arm64.node").write_bytes(b"different")
    path = tmp_path / "handoff.zip"
    with ZipFile(path, "w") as archive:
        for file in stage.iterdir():
            if change != "missing" or file.name != "python-3.14.xml":
                archive.write(file, file.name)
        archive.writestr("handoff.json", json.dumps(manifest))
    digest = "0" * 64 if change == "archive" else adapter_release.digest(path)
    wheels, node = tmp_path / "wheels", tmp_path / "node"
    if change == "ok":
        apple_silicon.verify(path, digest, commit, wheels=wheels, node=node)
        assert {file.name for file in wheels.iterdir()} == names
        assert {file.name for file in node.iterdir()} == set(apple_silicon.NODE_FILES)
    else:
        with pytest.raises(ValueError):
            apple_silicon.verify(path, digest, commit, wheels=wheels, node=node)
        assert not wheels.exists() and not node.exists()
