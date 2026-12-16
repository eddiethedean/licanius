from io import BytesIO
import json
from pathlib import Path
import tarfile
from urllib.error import HTTPError
import zipfile

import pytest

from scripts import release_artifacts
from scripts.release_artifacts import (
    RELEASE_TARGETS, check_sdist, check_wheel, check_wheel_license_bundle, distribution_hashes,
    expected_license_files, prepare, validate_release_maintainer, validate_tag, verify,
)


WHEEL_PLATFORMS = {
    "manylinux-x86_64": "manylinux_2_17_x86_64.manylinux2014_x86_64",
    "manylinux-aarch64": "manylinux_2_28_aarch64",
    "musllinux-x86_64": "musllinux_1_2_x86_64",
    "musllinux-aarch64": "musllinux_1_2_aarch64",
    "macos-x86_64": "macosx_10_12_x86_64",
    "macos-aarch64": "macosx_11_0_arm64",
    "windows-x86_64": "win_amd64",
    "windows-arm64": "win_arm64",
}


@pytest.fixture
def candidate(tmp_path):
    source = tmp_path / "tested"
    for index, (target, platform) in enumerate(WHEEL_PLATFORMS.items()):
        directory = source / f"dist-{target}"
        directory.mkdir(parents=True)
        (directory / f"licanius-0.1.0-cp311-abi3-{platform}.whl").write_bytes(bytes([index]))
    directory = source / "dist-sdist"
    directory.mkdir()
    (directory / "licanius-0.1.0.tar.gz").write_bytes(b"source")
    bundle = tmp_path / "candidate"
    prepare(source, bundle, "abc", "0.1.0")
    return bundle


def test_release_bundle_verifies(candidate):
    verify(candidate, "abc", "0.1.0")


@pytest.mark.parametrize("change", ["wheel", "source", "extra", "missing", "manifest", "commit"])
def test_candidate_rejects_changes(candidate, change):
    bundle = candidate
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
    with pytest.raises(ValueError):
        verify(bundle, commit, "0.1.0")


@pytest.mark.parametrize(("macos", "expected_runners"), [
    ("none", {}),
    ("arm64", {"macos-aarch64": "macos-15"}),
    ("all", {"macos-aarch64": "macos-15", "macos-x86_64": "macos-15-intel"}),
])
def test_wheel_matrix_selects_only_requested_targets(macos, expected_runners):
    matrix_file = Path(__file__).resolve().parents[1] / ".github/release-wheels.json"
    jobs = release_artifacts.wheel_matrix(matrix_file, macos=macos)
    required = set(WHEEL_PLATFORMS) - {"macos-x86_64", "macos-aarch64"}
    assert {job["name"] for job in jobs} == required | expected_runners.keys()
    assert {job["name"]: job["runner"] for job in jobs if job["name"].startswith("macos-")} == expected_runners


@pytest.mark.parametrize("optional_targets", [(), ("macos-aarch64",), ("macos-x86_64",),
                                               ("macos-x86_64", "macos-aarch64")])
def test_bundle_checks_requested_macos_wheels(tmp_path, optional_targets):
    source = tmp_path / "tested"
    for target, platform in WHEEL_PLATFORMS.items():
        if target.startswith("macos-") and target not in optional_targets:
            continue
        folder = source / f"dist-{target}"
        folder.mkdir(parents=True)
        (folder / f"licanius-0.9.0-cp311-abi3-{platform}.whl").write_bytes(target.encode())
    folder = source / "dist-sdist"
    folder.mkdir()
    (folder / "licanius-0.9.0.tar.gz").write_bytes(b"source")
    bundle = tmp_path / "bundle"
    prepare(source, bundle, "abc", "0.9.0")
    manifest = json.loads((bundle / "manifest.json").read_text())
    assert len(manifest["files"]) == 7 + len(optional_targets)
    verify(bundle, "abc", "0.9.0")
    for macos, required in [("arm64", {"macos-aarch64"}), ("all", {"macos-aarch64", "macos-x86_64"})]:
        prepared = tmp_path / macos
        missing = required - set(optional_targets)
        if missing:
            error = f"Missing wheels for release platforms: {', '.join(sorted(missing))}"
            with pytest.raises(ValueError, match=error):
                verify(bundle, "abc", "0.9.0", macos=macos)
            with pytest.raises(ValueError, match=error):
                prepare(source, prepared, "abc", "0.9.0", macos=macos)
        else:
            verify(bundle, "abc", "0.9.0", macos=macos)
            prepare(source, prepared, "abc", "0.9.0", macos=macos)
            verify(prepared, "abc", "0.9.0", macos=macos)


def test_release_tag_matches_package_version(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.1.0"\n')
    (tmp_path / "Cargo.toml").write_text('[workspace.package]\nversion = "0.1.0"\n')
    validate_tag("v0.1.0")
    with pytest.raises(ValueError, match="v0.1.0"):
        validate_tag("v0.2.0")


def test_release_requires_tagging_maintainer():
    validate_release_maintainer("eddiethedean", "eddiethedean,release-helper")
    validate_release_maintainer("RELEASE-HELPER", "eddiethedean, release-helper")
    with pytest.raises(ValueError, match="allowlist"):
        validate_release_maintainer("contributor", "eddiethedean,release-helper")
    with pytest.raises(ValueError, match="allowlist"):
        validate_release_maintainer("eddiethedean", "")


PYPI_RELEASE_URL = "https://pypi.org/pypi/licanius/0.3.0/json"
CORE_INDEX_URL = "https://index.crates.io/li/ca/licanius-core"
BINDING_INDEX_URL = "https://index.crates.io/li/ca/licanius-python"


@pytest.mark.parametrize("conflict", [None, PYPI_RELEASE_URL, CORE_INDEX_URL, BINDING_INDEX_URL])
def test_release_preflight_checks_all_registries(monkeypatch, conflict):
    looked_up = []
    version = b'{"vers":"0.3.0","yanked":true}\n'

    def open_registry(request, *, timeout):
        url = request.full_url
        looked_up.append(url)
        if url == conflict:
            return BytesIO(version)
        if url == CORE_INDEX_URL:
            return BytesIO(b'{"vers":"0.2.0","yanked":false}\n')
        raise HTTPError(url, 404, "not found", None, None)

    monkeypatch.setattr(release_artifacts, "urlopen", open_registry)
    if conflict is None:
        release_artifacts.check_unpublished("0.3.0")
        assert looked_up == [PYPI_RELEASE_URL, CORE_INDEX_URL, BINDING_INDEX_URL]
    else:
        with pytest.raises(ValueError, match=r"0\.3\.0 is already published"):
            release_artifacts.check_unpublished("0.3.0")
        assert looked_up[-1] == conflict


def test_registry_outage_does_not_clear_preflight(monkeypatch):
    def unavailable(request, *, timeout):
        raise HTTPError(request.full_url, 503, "service unavailable", None, None)

    monkeypatch.setattr(release_artifacts, "urlopen", unavailable)
    with pytest.raises(HTTPError, match="503"):
        release_artifacts.check_unpublished("0.3.0")


@pytest.mark.parametrize("published", [True, False])
def test_binding_waits_for_matching_core_version(monkeypatch, published):
    lookups = []
    waits = []

    def open_registry(request, *, timeout):
        assert request.full_url == CORE_INDEX_URL
        lookups.append(request.full_url)
        version = b"0.3.0" if published and len(lookups) == 2 else b"0.2.0"
        return BytesIO(b'{"vers":"' + version + b'"}\n')

    monkeypatch.setattr(release_artifacts, "urlopen", open_registry)
    monkeypatch.setattr(release_artifacts, "sleep", waits.append)
    if published:
        release_artifacts.wait_for_core_crate("0.3.0")
        assert len(lookups) == 2 and waits == [5]
    else:
        with pytest.raises(TimeoutError, match=r"licanius-core 0\.3\.0"):
            release_artifacts.wait_for_core_crate("0.3.0")
        assert len(lookups) == 12 and waits == [5] * 11


@pytest.mark.parametrize("target, platform", WHEEL_PLATFORMS.items())
def test_matching_stable_abi_wheel(tmp_path, target, platform):
    assert WHEEL_PLATFORMS.keys() == RELEASE_TARGETS.keys()
    project = _license_tree(tmp_path / "project")
    directory = tmp_path / "dist"
    directory.mkdir()
    wheel = directory / f"licanius-0.0.0.dev0-cp311-abi3-{platform}.whl"
    _write_wheel(wheel, "0.0.0.dev0", project)
    check_wheel(directory, "0.0.0.dev0", target, project)


def test_wheel_rejects_incomplete_license_bundle(tmp_path):
    project = _license_tree(tmp_path / "project")
    directory = tmp_path / "dist"
    directory.mkdir()
    wheel = directory / "licanius-0.0.0.dev0-cp311-abi3-win_amd64.whl"
    _write_wheel(wheel, "0.0.0.dev0", project, omit="LICENSES/third_party/dependency.txt")
    with pytest.raises(ValueError, match="complete declared license bundle"):
        check_wheel(directory, "0.0.0.dev0", "windows-x86_64", project)


def _license_tree(project):
    (project / "LICENSES/third_party").mkdir(parents=True)
    (project / "LICENSE").write_text("project license\n")
    (project / "README.md").write_text("# Project\n", encoding="utf-8")
    (project / "LICENSES/THIRD-PARTY-NOTICES.md").write_text("third-party notices\n")
    (project / "LICENSES/third_party/dependency.txt").write_text("dependency license\n")
    return project


def _metadata(project, version, *, leading_headers=(), extra_headers=()):
    files = sorted(expected_license_files(project))
    headers = [
        "Metadata-Version: 2.4",
        *leading_headers,
        "Name: licanius",
        f"Version: {version}",
        "License-Expression: MIT",
        "Description-Content-Type: text/markdown; charset=UTF-8",
        *(f"License-File: {path}" for path in files),
        *extra_headers,
        "",
    ]
    return "\n".join(headers) + "\n" + (project / "README.md").read_text()


def _write_wheel(path, version, project, omit=None, *, leading_headers=(), extra_headers=()):
    dist_info = f"licanius-{version}.dist-info"
    metadata = _metadata(project, version, leading_headers=leading_headers, extra_headers=extra_headers)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{dist_info}/METADATA", metadata)
        for relative in expected_license_files(project) - ({omit} if omit else set()):
            archive.write(project / relative, f"{dist_info}/licenses/{relative}")


def _write_sdist(path, version, project, omit=None, *, leading_headers=(), extra_headers=()):
    prefix = f"licanius-{version}/"
    metadata = _metadata(project, version, leading_headers=leading_headers, extra_headers=extra_headers)
    with tarfile.open(path, "w:gz") as archive:
        pkg_info = project / "PKG-INFO"
        pkg_info.write_text(metadata)
        archive.add(pkg_info, arcname=prefix + "PKG-INFO")
        archive.add(project / "README.md", arcname=prefix + "README.md")
        for relative in expected_license_files(project) - ({omit} if omit else set()):
            archive.add(project / relative, arcname=prefix + relative)


@pytest.mark.parametrize(
    "write_artifact, check_artifact, filename",
    [
        (_write_wheel, check_wheel_license_bundle, "licanius-0.1.0-cp311-abi3-win_amd64.whl"),
        (_write_sdist, check_sdist, "licanius-0.1.0.tar.gz"),
    ],
    ids=["wheel", "sdist"],
)
@pytest.mark.parametrize("extra_headers", [
    (),
    ("License-Expression: Apache-2.0",),
    ("License-File: docs/unexpected.txt",),
    ("invalid header", "License-Expression: Apache-2.0"),
], ids=["readme-only", "conflicting-expression", "unexpected-license-file", "malformed-header-block"])
def test_license_verification_uses_metadata_headers(
    tmp_path, write_artifact, check_artifact, filename, extra_headers,
):
    project = _license_tree(tmp_path / "project")
    (project / "README.md").write_text(
        "License-Expression: MIT\nLicense-File: docs/example.txt\n\n# Project\n",
        encoding="utf-8",
    )
    artifact = tmp_path / filename
    write_artifact(artifact, "0.1.0", project, extra_headers=extra_headers)
    if extra_headers:
        with pytest.raises(ValueError, match="Distribution license metadata differs"):
            check_artifact(artifact, version="0.1.0", project_root=project)
    else:
        check_artifact(artifact, version="0.1.0", project_root=project)


@pytest.mark.parametrize(
    "write_artifact, check_artifact, filename",
    [
        (_write_wheel, check_wheel_license_bundle, "licanius-0.1.0-cp311-abi3-win_amd64.whl"),
        (_write_sdist, check_sdist, "licanius-0.1.0.tar.gz"),
    ],
    ids=["wheel", "sdist"],
)
@pytest.mark.parametrize(
    "relative", ["LICENSE", "LICENSES/THIRD-PARTY-NOTICES.md", "LICENSES/third_party/dependency.txt"],
)
@pytest.mark.parametrize("change", ["empty", "different", "crlf"])
def test_packaged_license_matches_source(
    tmp_path, write_artifact, check_artifact, filename, relative, change,
):
    project = _license_tree(tmp_path / "project")
    source = project / relative
    original = source.read_bytes().replace(b"\r\n", b"\n")
    if change == "empty":
        source.write_bytes(b"")
    elif change == "different":
        source.write_bytes(b"!" + original[1:])
    else:
        source.write_bytes(original.replace(b"\n", b"\r\n"))

    artifact = tmp_path / filename
    write_artifact(artifact, "0.1.0", project)
    source.write_bytes(original)

    if change == "crlf":
        check_artifact(artifact, version="0.1.0", project_root=project)
    else:
        with pytest.raises(ValueError, match="license contents differ") as exc:
            check_artifact(artifact, version="0.1.0", project_root=project)
        assert str(exc.value).endswith(relative)


@pytest.mark.parametrize(
    ("duplicate_path", "duplicate_version", "before_original"),
    [
        ("{path}", "0.1.0", False),
        ("{path}", "0.0.9", False),
        ("{path}", "0.0.9", True),
        ("{path}", None, False),
        ("./{path}", "0.0.9", False),
        ("{prefix}/./PKG-INFO", "0.0.9", False),
        ("{prefix}//PKG-INFO", "0.0.9", False),
    ],
    ids=[
        "identical", "stale-last", "stale-first", "nonregular-duplicate",
        "leading-dot", "internal-dot", "repeated-slash",
    ],
)
def test_sdist_rejects_duplicate_pkg_info(tmp_path, duplicate_path, duplicate_version, before_original):
    project = _license_tree(tmp_path / "project")
    prefix = "licanius-0.1.0"
    sdist = tmp_path / f"{prefix}.tar.gz"
    _write_sdist(sdist, "0.1.0", project)

    with tarfile.open(sdist, "r:gz") as source:
        entries = [(member, source.extractfile(member).read()) for member in source]
    duplicate = tarfile.TarInfo(duplicate_path.format(prefix=prefix, path=f"{prefix}/PKG-INFO"))
    if duplicate_version is None:
        duplicate.type = tarfile.DIRTYPE
        contents = b""
    else:
        contents = _metadata(project, duplicate_version).encode("utf-8")
        duplicate.size = len(contents)
    entries.insert(0 if before_original else len(entries), (duplicate, contents))
    with tarfile.open(sdist, "w:gz") as archive:
        for member, data in entries:
            archive.addfile(member, BytesIO(data))

    with pytest.raises(ValueError, match="Source archive must contain exactly one PKG-INFO"):
        check_sdist(sdist, "0.1.0", project)


def test_sdist_carries_license_and_all_third_party_notices(tmp_path):
    project = _license_tree(tmp_path / "project")
    sdist = tmp_path / "licanius-0.1.0.tar.gz"
    _write_sdist(sdist, "0.1.0", project)
    check_sdist(sdist, "0.1.0", project)


@pytest.mark.parametrize(
    "entry_type",
    [tarfile.REGTYPE, tarfile.SYMTYPE, tarfile.LNKTYPE],
    ids=["regular-file", "symlink", "hard-link"],
)
def test_sdist_rejects_duplicate_license_paths(tmp_path, entry_type):
    project = _license_tree(tmp_path / "project")
    sdist = tmp_path / "licanius-0.1.0.tar.gz"
    relative = "LICENSES/third_party/dependency.txt"
    _write_sdist(sdist, "0.1.0", project)

    name = f"licanius-0.1.0/{relative}"
    with tarfile.open(sdist, "r:gz") as source:
        members = [(member, source.extractfile(member).read()) for member in source]
    with tarfile.open(sdist, "w:gz") as archive:
        for member, data in members:
            archive.addfile(member, BytesIO(data))
        duplicate = tarfile.TarInfo(name)
        duplicate.type = entry_type
        if duplicate.isfile():
            data = (project / relative).read_bytes()
            duplicate.size = len(data)
            archive.addfile(duplicate, BytesIO(data))
        else:
            archive.addfile(duplicate)

    with pytest.raises(ValueError, match="Duplicate source archive license entry") as exc:
        check_sdist(sdist, "0.1.0", project)
    assert str(exc.value).endswith(relative)


@pytest.mark.parametrize("missing", ["LICENSE", "LICENSES/third_party/dependency.txt"])
def test_sdist_rejects_incomplete_license_bundle(tmp_path, missing):
    project = _license_tree(tmp_path / "project")
    sdist = tmp_path / "licanius-0.1.0.tar.gz"
    _write_sdist(sdist, "0.1.0", project, omit=missing)
    with pytest.raises(ValueError, match="complete declared license bundle"):
        check_sdist(sdist, "0.1.0", project)


@pytest.mark.parametrize("tag", [
    "cp312-cp312-win_arm64",
    "cp312-abi3-win_arm64",
    "cp311-abi3-macosx_10_13_x86_64",
    "cp311-abi3-linux_aarch64",
])
def test_wrong_abi_or_duplicate_target_rejected(candidate, tag):
    bundle = candidate
    dist = bundle / "dist"
    (dist / "licanius-0.1.0-cp311-abi3-win_arm64.whl").unlink()
    # Preserve the file count while replacing ARM64 with the wrong ABI or platform.
    (dist / f"licanius-0.1.0-{tag}.whl").touch()
    with pytest.raises(ValueError):
        distribution_hashes(dist, "0.1.0")

def test_wheel_rejects_stale_readme(tmp_path):
    project = _license_tree(tmp_path / "project")
    directory = tmp_path / "dist"
    directory.mkdir()
    wheel = directory / "licanius-0.2.0-cp311-abi3-win_amd64.whl"
    _write_wheel(wheel, "0.2.0", project)
    (project / "README.md").write_text("# Changed\n")
    with pytest.raises(ValueError, match="root README"):
        check_wheel(directory, "0.2.0", "windows-x86_64", project)


@pytest.mark.parametrize(
    "write_artifact, check_artifact, filename",
    [
        (_write_wheel, check_wheel_license_bundle, "licanius-0.1.0-cp311-abi3-win_amd64.whl"),
        (_write_sdist, check_sdist, "licanius-0.1.0.tar.gz"),
    ],
    ids=["wheel", "sdist"],
)
@pytest.mark.parametrize("field, expected, conflict", [
    ("Name", "licanius", "other"),
    ("Version", "0.1.0", "0.0.9"),
    ("Description-Content-Type", "text/markdown; charset=UTF-8", "text/html"),
])
@pytest.mark.parametrize("variant", ["identical", "conflict-first", "conflict-last"])
def test_distribution_rejects_duplicate_metadata_headers(
    tmp_path, write_artifact, check_artifact, filename, field, expected, conflict, variant,
):
    project = _license_tree(tmp_path / "project")
    artifact = tmp_path / filename
    value = expected if variant == "identical" else conflict
    headers = (f"{field.lower()}: {value}",)
    placement = "leading_headers" if variant == "conflict-first" else "extra_headers"
    write_artifact(artifact, "0.1.0", project, **{placement: headers})

    with pytest.raises(ValueError, match=f"exactly one {field} header"):
        check_artifact(artifact, version="0.1.0", project_root=project)


def test_sdist_rejects_stale_readme(tmp_path):
    project = _license_tree(tmp_path / "project")
    source = tmp_path / "licanius-0.2.0.tar.gz"
    _write_sdist(source, "0.2.0", project)
    (project / "README.md").write_text("# Changed\n")
    with pytest.raises(ValueError, match="root README"):
        check_sdist(source, "0.2.0", project)


def test_handoff_only_replaces_the_apple_silicon_runner():
    matrix_path = Path(__file__).resolve().parents[1] / ".github/release-wheels.json"
    for mode in ("arm64", "all"):
        hosted = release_artifacts.wheel_matrix(matrix_path, macos=mode)
        assert release_artifacts.wheel_matrix(matrix_path, macos=mode, supplied_apple_silicon=True) == [
            job for job in hosted if job["name"] != "macos-aarch64"
        ]
    with pytest.raises(ValueError, match="Apple Silicon bundle"):
        release_artifacts.wheel_matrix(matrix_path, macos="none", supplied_apple_silicon=True)


def test_release_bundle_checks_the_handoff_digest(candidate):
    name = "licanius-0.1.0-cp311-abi3-macosx_11_0_arm64.whl"
    digest = release_artifacts.sha256(candidate / "dist" / name)
    verify(candidate, "abc", "0.1.0", macos="arm64", apple_silicon_sha256=digest)
    with pytest.raises(ValueError, match="approved Apple Silicon wheel"):
        verify(candidate, "abc", "0.1.0", macos="arm64", apple_silicon_sha256="0" * 64)


PASSING_JUNIT = b'<testsuites><testsuite tests="2" failures="0" errors="0" skipped="1"/></testsuites>'


@pytest.fixture
def macos_submission(tmp_path):
    import hashlib
    import subprocess
    from scripts import macos_handoff

    root = _license_tree(tmp_path / "project")
    subprocess.run(["git", "init", "-q", root], check=True)
    subprocess.run(["git", "-C", root, "add", "."], check=True)
    subprocess.run(["git", "-C", root, "-c", "user.name=Test", "-c", "user.email=test@example.test",
                    "-c", "commit.gpgsign=false", "commit", "-qm", "Approved tree"], check=True)
    commit = macos_handoff.git(root, "rev-parse", "HEAD")
    version = "0.9.0"
    filename = macos_handoff.wheel_filename(version)
    wheel = tmp_path / filename
    _write_wheel(wheel, version, root)
    contents = {filename: wheel.read_bytes(), **dict.fromkeys(macos_handoff.REPORT_NAMES, PASSING_JUNIT)}
    record = {
        "commit": commit, "tree": macos_handoff.approved_tree(root, commit), "version": version,
        "target": "macos-aarch64", "wheel": filename, "wheel_sha256": release_artifacts.sha256(wheel),
        "reports": {name: hashlib.sha256(data).hexdigest() for name, data in contents.items()
                    if name in macos_handoff.REPORT_NAMES},
    }
    return root, commit, version, record, contents


@pytest.mark.parametrize(("change", "error"), [
    (None, None), ("archive", "archive SHA-256"),
    ("commit", "approved release"), ("tree", "approved release"), ("version", "approved release"),
    ("wheel", "wheel SHA-256"), ("report", "report SHA-256"),
    ("failed", "passing tests"), ("skipped", "passing tests"), ("extra", "Unexpected contents"),
    ("missing", "Unexpected contents"), ("abi", "complete declared license bundle"),
])
def test_apple_silicon_handoff_rejects_unapproved_or_untested_input(tmp_path, macos_submission, change, error):
    import hashlib
    from scripts import macos_handoff

    root, commit, version, record, contents = macos_submission
    report = macos_handoff.REPORT_NAMES[0]
    if change in {"commit", "tree", "version"}:
        record[change] = "wrong"
    elif change == "wheel":
        contents[record["wheel"]] = b"changed wheel"
    elif change == "report":
        contents[report] += b" "
    elif change in {"failed", "skipped"}:
        old, new = (b'failures="0"', b'failures="1"') if change == "failed" else (b'skipped="1"', b'skipped="2"')
        contents[report] = PASSING_JUNIT.replace(old, new)
        record["reports"][report] = hashlib.sha256(contents[report]).hexdigest()
    elif change == "extra":
        contents["../unexpected.whl"] = b"extra"
    elif change == "missing":
        del contents[report]
    elif change == "abi":
        wheel = tmp_path / record["wheel"]
        _write_wheel(wheel, version, root, omit="LICENSE")
        contents[record["wheel"]] = wheel.read_bytes()
        record["wheel_sha256"] = hashlib.sha256(contents[record["wheel"]]).hexdigest()

    upload = tmp_path / "archive.zip"
    with zipfile.ZipFile(upload, "w") as archive:
        for name, data in contents.items():
            archive.writestr(name, data)
        archive.writestr("handoff.json", json.dumps(record))
    digest = "0" * 64 if change == "archive" else release_artifacts.sha256(upload)
    output = tmp_path / "out"
    if error:
        with pytest.raises(ValueError, match=error):
            macos_handoff.verify_archive(upload, digest, root, commit, version, output)
        assert not output.exists()
    else:
        digest = macos_handoff.verify_archive(upload, digest, root, commit, version, output)
        assert digest == record["wheel_sha256"]
        assert (output / record["wheel"]).read_bytes() == contents[record["wheel"]]
