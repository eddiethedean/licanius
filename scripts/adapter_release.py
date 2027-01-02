"""Validate the coordinated candidate bundle and rehearse its publication locally."""

from __future__ import annotations

import argparse
from email.parser import BytesParser
import hashlib
import json
from pathlib import Path
import re
import shutil
import tarfile
import tomllib
from zipfile import ZipFile

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name, parse_sdist_filename, parse_wheel_filename

if __package__:
    from .release_artifacts import REQUIRED_TARGETS, RELEASE_TARGETS
else:
    from release_artifacts import REQUIRED_TARGETS, RELEASE_TARGETS

# Split packages ship on Linux, Windows and Apple Silicon. The legacy
# single-wheel verifier still recognizes historical Intel Mac releases.
ADAPTER_TARGETS = REQUIRED_TARGETS | {"macos-aarch64"}

ROOT = Path(__file__).resolve().parents[1]
INTERFACE = "licanius"
API = "licanius-api"
INTERFACES = (API, INTERFACE)
ADAPTERS = ("licanius-records", "licanius-columns", "licanius-json", "licanius-arrow", "licanius-csv")
CRATES = ("licanius-engine", "licanius-core", "licanius-pyo3")
PROJECTS = (*INTERFACES, *ADAPTERS)
# Publish dependencies first: every adapter and the facade pin licanius-api.
ORDER = (*CRATES, API, *ADAPTERS, INTERFACE)
LICENSE_FILES = (
    "LICENSE", "LICENSES/THIRD-PARTY-NOTICES.md",
    *(f"LICENSES/third_party/{path.name}" for path in sorted((ROOT / "LICENSES/third_party").iterdir()) if path.is_file()),
)


def digest(path):
    with path.open("rb") as contents:
        return hashlib.file_digest(contents, "sha256").hexdigest()


def project_version():
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_requirements(project, metadata, version):
    project = canonicalize_name(project)
    requirements = [Requirement(entry) for entry in metadata.get_all("Requires-Dist", [])]
    if project == API:
        expected = Requirement("typing_extensions>=4.15,<5; python_version < '3.13'")
        require(requirements == [expected], f"{project} must require typing_extensions only on Python 3.11–3.12")
        return
    if project in ADAPTERS:
        pins = {canonicalize_name(item.name) + str(item.specifier) for item in requirements}
        require(len(requirements) == 1 and requirements[0].marker is None and pins == {f"{API}=={version}"},
                f"{project} must depend only on {API}=={version}")
        return
    base, extras = set(), {"json": set(), "arrow": set(), "csv": set()}
    for requirement in requirements:
        name = canonicalize_name(requirement.name)
        text = name + str(requirement.specifier)
        if requirement.marker is None:
            base.add(text)
        else:
            matched = [extra for extra in extras if requirement.marker.evaluate({"extra": extra})]
            require(len(matched) == 1, f"ambiguous optional requirement {requirement}")
            extras[matched[0]].add(text)
    require(base == {f"{API}=={version}", f"licanius-records=={version}", f"licanius-columns=={version}"}, "incorrect required interface pins")
    require(extras["csv"] == {f"licanius-csv=={version}"}, "incorrect CSV extra")
    require(extras["json"] == {f"licanius-json=={version}"}, "incorrect JSON extra")
    require(extras["arrow"] == {f"licanius-arrow=={version}", "pyarrow"}, "incorrect Arrow extra")


def check_license_files(names, read, prefix, project):
    for source in LICENSE_FILES:
        destination = f"{prefix}{source}"
        if destination not in names and source == "LICENSE" and project != INTERFACE:
            destination = f"{prefix}LICENSES/LICENSE"
        require(destination in names, f"{project} is missing {source}")
        actual = read(destination).replace(b"\r\n", b"\n")
        expected = (ROOT / source).read_bytes().replace(b"\r\n", b"\n")
        require(actual == expected, f"{project} contains modified notice {source}")


def wheel_details(path, version):
    project, artifact_version, build, tags = parse_wheel_filename(path.name)
    require(project in PROJECTS and str(artifact_version) == version and not build, f"unexpected wheel identity {path.name}")
    if project in INTERFACES:
        require({str(tag) for tag in tags} == {"py3-none-any"}, "interface wheel must be pure Python")
        target = "any"
    else:
        require(all(tag.interpreter == "cp311" and tag.abi == "abi3" for tag in tags), f"invalid stable ABI in {path.name}")
        matches = [
            name for name, pattern in RELEASE_TARGETS.items()
            if all(re.fullmatch(pattern, tag.platform) for tag in tags)
        ]
        require(len(matches) == 1, f"unrecognized native platform tag in {path.name}")
        target = matches[0]
    with ZipFile(path) as wheel:
        names = wheel.namelist()
        require(len(names) == len(set(names)), f"duplicate members in {path.name}")
        metadata, = (name for name in names if name.endswith(".dist-info/METADATA"))
        info = BytesParser().parsebytes(wheel.read(metadata))
        require(canonicalize_name(info["Name"]) == project and info["Version"] == version, f"wheel metadata differs from {path.name}")
        check_requirements(project, info, version)
        check_license_files(set(names), wheel.read, metadata.removesuffix("METADATA") + "licenses/", project)
        extensions = [name for name in names if name.endswith((".so", ".pyd"))]
        if project in INTERFACES:
            require(not extensions, "a native binary leaked into the interface wheel")
        else:
            adapter = project.removeprefix("licanius-")
            prefix = f"licanius_{adapter}/_{adapter}_native."
            require(sum(name.startswith(prefix) for name in extensions) == 1, f"missing adapter extension in {path.name}")
    return project, target


def sdist_details(path, version):
    project, artifact_version = parse_sdist_filename(path.name)
    require(project in PROJECTS and str(artifact_version) == version, f"unexpected source archive {path.name}")
    with tarfile.open(path, "r:gz") as archive:
        members = [member for member in archive.getmembers() if member.isfile()]
        files = {member.name: member for member in members}
        require(len(files) == len(members), f"duplicate source members in {path.name}")

        def read(name):
            stream = archive.extractfile(files[name])
            require(stream is not None, f"unreadable source member {name}")
            with stream:
                return stream.read()

        metadata, = (name for name in files if name.endswith("/PKG-INFO") and name.count("/") == 1)
        root = metadata.removesuffix("PKG-INFO")
        require(root + "pyproject.toml" in files, f"missing build metadata in {path.name}")
        info = BytesParser().parsebytes(read(metadata))
        require(canonicalize_name(info["Name"]) == project and info["Version"] == version, f"source metadata differs from {path.name}")
        check_requirements(project, info, version)
        for license_path in info.get_all("License-File", []):
            require(root + license_path in files,
                    f"declared License-File {license_path!r} missing from source archive {path.name}")
        if project in INTERFACES:
            check_license_files(set(files), read, root, project)
        else:
            crate_root = root + "crates/" + project + "/"
            check_license_files(set(files), read, crate_root, project)
    return project


def crate_details(path):
    cargo = tomllib.loads((ROOT / "Cargo.toml").read_text(encoding="utf-8"))
    rust_version = cargo["workspace"]["package"]["version"]
    projects = [name for name in CRATES if path.name == f"{name}-{rust_version}.crate"]
    require(len(projects) == 1, f"unexpected Cargo package identity {path.name}")
    project = projects[0]
    with tarfile.open(path, "r:gz") as archive:
        root = f"{project}-{rust_version}/"
        metadata = archive.getmember(root + "Cargo.toml")
        stream = archive.extractfile(metadata)
        require(stream is not None, f"unreadable Cargo metadata in {path.name}")
        with stream:
            package = tomllib.loads(stream.read().decode("utf-8"))["package"]
        require(package["name"] == project and package["version"] == rust_version,
                f"Cargo metadata differs from {path.name}")
        require(archive.getmember(root + package["license-file"]).isfile(),
                f"missing Cargo license in {path.name}")
    return project


def artifact_inventory(directory, targets, *, complete):
    version = project_version()
    files = {}
    wheels = set()
    sources = set()
    crates = set()
    for path in sorted(directory.iterdir()):
        if path.suffix == ".whl":
            project, target = wheel_details(path, version)
            require((project, target) not in wheels, f"duplicate wheel target for {project}: {target}")
            wheels.add((project, target))
            kind = "wheel"
        elif path.name.endswith(".tar.gz"):
            project = sdist_details(path, version)
            require(project not in sources, f"duplicate sdist for {project}")
            sources.add(project)
            kind, target = "sdist", None
        elif path.suffix == ".crate":
            project = crate_details(path)
            require(project not in crates, f"duplicate Cargo package for {project}")
            crates.add(project)
            kind, target = "crate", None
        else:
            continue
        files[path.name] = {"project": project, "kind": kind, "target": target,
                            "sha256": digest(path), "bytes": path.stat().st_size}
    expected = {(project, target) for project in ADAPTERS for target in targets}
    if complete:
        expected.update((project, "any") for project in INTERFACES)
        require(sources == set(PROJECTS), f"source distributions differ from {PROJECTS}")
        require(crates == set(CRATES), f"Cargo packages differ from {CRATES}")
    require(wheels == expected, f"wheel matrix differs; missing={sorted(expected - wheels)}, extra={sorted(wheels - expected)}")
    return {"version": version, "targets": sorted(targets), "files": files}


def provenance_path(artifact):
    return artifact.with_name(f"{artifact.name}.provenance.json")


def record_python_artifact(artifact, commit):
    path = provenance_path(artifact)
    data = {"commit": commit, "sha256": digest(artifact)}
    path.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _python_revision(artifact, sha256):
    path = provenance_path(artifact)
    require(path.is_file(), f"missing build provenance for {artifact.name}")
    data = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(data, dict) and data.keys() == {"commit", "sha256"},
            f"invalid build provenance for {artifact.name}")
    commit = data["commit"]
    require(isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit),
            f"invalid Python source revision in {artifact.name}")
    require(data["sha256"] == sha256, f"build provenance hash differs for {artifact.name}")
    return commit


def _crate_revision(path):
    with tarfile.open(path, "r:gz") as archive:
        try:
            with archive.extractfile(f"{path.stem}/.cargo_vcs_info.json") as stream:
                git = json.load(stream)["git"]
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise ValueError(f"missing or invalid Cargo source revision in {path.name}") from error
    require(isinstance(git, dict), f"invalid Cargo source metadata in {path.name}")
    commit = git.get("sha1")
    require(
        isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit)
        and git.get("dirty", False) is False,
        f"invalid or dirty Cargo source revision in {path.name}",
    )
    return commit


def make_manifest(directory, targets, *, complete, expected_commit=None, supplied=None):
    inventory = artifact_inventory(directory, targets, complete=complete)
    revisions = {
        _crate_revision(directory / name) if entry["kind"] == "crate"
        else _python_revision(directory / name, entry["sha256"])
        for name, entry in inventory["files"].items()
    }
    require(len(revisions) <= 1, "artifacts have different source revisions")
    commit = next(iter(revisions), None)
    if expected_commit is not None:
        require(commit == expected_commit, "artifact source revision differs from expected commit")
    manifest = {"version": inventory["version"], "commit": commit,
                "targets": inventory["targets"], "files": inventory["files"]}
    if supplied is not None:
        require(supplied == manifest, "supplied manifest differs from artifact inventory or source revision")
    return manifest


def rehearse(manifest, artifacts, registry, *, stop_after=None):
    registry.mkdir(parents=True, exist_ok=True)
    approved = registry / "approved-manifest.json"
    if approved.exists():
        require(json.loads(approved.read_text(encoding="utf-8")) == manifest,
                "an existing version has a different approved manifest")
    for name, entry in manifest["files"].items():
        require(Path(name).name == name and name not in (".", ".."), "invalid artifact name")
        for location in (artifacts / name, registry / name):
            if location.parent == artifacts or location.exists():
                require(location.is_file() and digest(location) == entry["sha256"], f"artifact hash diverges: {location}")
    require({entry["project"] for entry in manifest["files"].values()} == set(ORDER),
            "rehearsal requires the shared crates, all adapters and the interface")
    if not approved.exists():
        approved.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    ordered = sorted(manifest["files"], key=lambda name: (ORDER.index(manifest["files"][name]["project"]), name))
    written = []
    for name in ordered:
        destination = registry / name
        if destination.exists():
            continue
        if stop_after is not None and len(written) == stop_after:
            return {"complete": False, "copied": written}
        pending = registry / f".{name}.pending"
        shutil.copyfile(artifacts / name, pending)
        require(digest(pending) == manifest["files"][name]["sha256"], f"staged copy differs: {name}")
        pending.replace(destination)
        written.append(name)
    return {"complete": True, "copied": written}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="command")
    check = commands.add_parser("check")
    check.add_argument("directory", type=Path)
    selection = check.add_mutually_exclusive_group()
    selection.add_argument("--target", choices=sorted(ADAPTER_TARGETS), action="append")
    selection.add_argument("--ci-only", action="store_true", help="Require just Linux and Windows")
    check.add_argument("--native-only", action="store_true")
    check.add_argument("--out", type=Path)
    check.add_argument("--expected-commit", help="Require all artifact build revisions to match this commit")
    check.add_argument("--manifest", type=Path, help="Verify a supplied manifest against the bundle")
    replay = commands.add_parser("rehearse")
    replay.add_argument("manifest", type=Path)
    replay.add_argument("artifacts", type=Path)
    replay.add_argument("registry", type=Path)
    replay.add_argument("--stop-after", type=int)
    args = parser.parse_args()
    if args.command == "check":
        manifest = args.manifest or args.directory / "manifest.json"
        supplied = None
        if args.manifest or manifest.is_file():
            supplied = json.loads(manifest.read_text(encoding="utf-8"))
            require(isinstance(supplied, dict), "supplied manifest must be a JSON object")
        targets = REQUIRED_TARGETS if args.ci_only else set(args.target or ADAPTER_TARGETS)
        output = make_manifest(
            args.directory, targets, complete=not args.native_only,
            expected_commit=args.expected_commit, supplied=supplied,
        )
        if args.out:
            args.out.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
        else:
            print(json.dumps(output, indent=2))
    else:
        if args.stop_after is not None and args.stop_after < 0:
            parser.error("--stop-after must be nonnegative")
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        print(json.dumps(rehearse(manifest, args.artifacts, args.registry, stop_after=args.stop_after), indent=2))


if __name__ == "__main__":
    main()
