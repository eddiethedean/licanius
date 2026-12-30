"""Prepare and verify the immutable distribution bundle used for releases."""
import argparse
from email.parser import Parser
import hashlib
import json
from pathlib import Path
from posixpath import normpath
import re
import shutil
import subprocess
import tarfile
from time import sleep
import tomllib
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def commit_sha():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()


def release_version():
    python = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    rust = tomllib.loads(Path("Cargo.toml").read_text())["workspace"]["package"]["version"]
    if not re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", python):
        raise ValueError("Candidate must have a final numeric release version")
    if python != rust:
        raise ValueError("Python and Cargo versions differ")
    return python


RELEASE_TARGETS = {
    "manylinux-x86_64": r"manylinux_2_17_x86_64|manylinux2014_x86_64",
    "manylinux-aarch64": r"manylinux_2_28_aarch64",
    "musllinux-x86_64": r"musllinux_1_2_x86_64",
    "musllinux-aarch64": r"musllinux_1_2_aarch64",
    "macos-x86_64": r"macosx_\d+_\d+_x86_64",
    "macos-aarch64": r"macosx_\d+_\d+_arm64",
    "windows-x86_64": r"win_amd64",
    "windows-arm64": r"win_arm64",
}


MACOS_TARGETS = {
    "none": frozenset(),
    "arm64": frozenset({"macos-aarch64"}),
    "all": frozenset({"macos-aarch64", "macos-x86_64"}),
}
REQUIRED_TARGETS = RELEASE_TARGETS.keys() - MACOS_TARGETS["all"]


def wheel_matrix(path, *, macos="none", supplied_apple_silicon=False):
    entries = json.loads(path.read_text(encoding="utf-8"))
    names = [entry["name"] for entry in entries]
    if len(names) != len(RELEASE_TARGETS) or set(names) != RELEASE_TARGETS.keys():
        raise ValueError("Wheel matrix must declare every release target exactly once")
    selected = REQUIRED_TARGETS | MACOS_TARGETS[macos]
    if supplied_apple_silicon:
        if "macos-aarch64" not in selected:
            raise ValueError("An Apple Silicon handoff requires an Apple Silicon bundle")
        selected.remove("macos-aarch64")
    return [entry for entry in entries if entry["name"] in selected]


def wheel_target(path, version):
    prefix = f"licanius-{version}-cp311-abi3-"
    if not path.name.startswith(prefix) or path.suffix != ".whl":
        raise ValueError(f"Expected a matching CPython 3.11 stable-ABI wheel: {path.name}")
    platform_tags = path.name[len(prefix):-4].split(".")
    for target, pattern in RELEASE_TARGETS.items():
        if all(re.fullmatch(pattern, tag) for tag in platform_tags):
            return target
    raise ValueError(f"Unexpected wheel platform: {path.name}")


def expected_license_files(project_root):
    project_root = Path(project_root)
    required = {"LICENSE", "LICENSES/THIRD-PARTY-NOTICES.md"}
    vendored_dir = project_root / "LICENSES" / "third_party"
    if not vendored_dir.is_dir():
        raise ValueError("Missing vendored third-party license directory")
    expected = required | {
        path.relative_to(project_root).as_posix()
        for path in vendored_dir.iterdir()
        if path.is_file()
    }
    if not expected <= {
        path.relative_to(project_root).as_posix()
        for path in project_root.rglob("*")
        if path.is_file()
    }:
        raise ValueError("A required project license or notice file is missing")
    return expected


def _package_readme(project_root):
    config = (Path(project_root) / "pyproject.toml").read_text(encoding="utf-8")
    return tomllib.loads(config)["project"]["readme"]


def _check_metadata(metadata, expected, project_root, version):
    headers, separator, description = metadata.replace("\r\n", "\n").partition("\n\n")
    parsed = Parser().parsestr(headers)
    expressions = parsed.get_all("License-Expression", [])
    declared = set(parsed.get_all("License-File", []))
    if parsed.defects or expressions != ["MIT"] or declared != expected:
        raise ValueError("Distribution license metadata differs from the declared license bundle")

    if version is None:
        return
    required_headers = {}
    for field in ("Name", "Version", "Description-Content-Type"):
        values = parsed.get_all(field, [])
        if len(values) != 1:
            raise ValueError(f"Distribution metadata must contain exactly one {field} header")
        required_headers[field] = values[0]
    if required_headers["Name"] != "licanius" or required_headers["Version"] != version:
        raise ValueError("Distribution name or version differs from the project")
    readme = (Path(project_root) / _package_readme(project_root)).read_text(encoding="utf-8")
    content_type = required_headers["Description-Content-Type"].split(";", 1)[0].strip()
    if content_type != "text/markdown" or not separator or description.strip() != readme.strip():
        raise ValueError("Distribution description must be the package README in Markdown")


def _check_license_contents(project_root, relative, contents):
    source = (Path(project_root) / relative).read_bytes()
    if contents.replace(b"\r\n", b"\n") != source.replace(b"\r\n", b"\n"):
        raise ValueError(f"Packaged license contents differ from source: {relative}")


def check_wheel_license_bundle(path, project_root=Path.cwd(), *, version=None):
    expected = expected_license_files(project_root)
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        metadata_paths = [name for name in names if name.endswith(".dist-info/METADATA")]
        if len(metadata_paths) != 1:
            raise ValueError("Wheel must contain exactly one metadata file")
        metadata_path = metadata_paths[0]
        metadata = archive.read(metadata_path).decode("utf-8")
        _check_metadata(metadata, expected, project_root, version)
        license_prefix = metadata_path.rsplit("/", 1)[0] + "/licenses/"
        licenses = [
            (entry.filename[len(license_prefix):], entry)
            for entry in archive.infolist()
            if entry.filename.startswith(license_prefix) and not entry.is_dir()
        ]
        if {relative for relative, _ in licenses} != expected:
            raise ValueError("Wheel does not contain the complete declared license bundle")
        for relative, entry in licenses:
            _check_license_contents(project_root, relative, archive.read(entry))


def check_sdist(path, version, project_root=Path.cwd()):
    if path.name != f"licanius-{version}.tar.gz":
        raise ValueError(f"Expected licanius-{version}.tar.gz")
    expected = expected_license_files(project_root)
    prefix = f"licanius-{version}/"
    with tarfile.open(path, "r:gz") as archive:
        members = archive.getmembers()
        metadata_path = prefix + "PKG-INFO"
        # Tar readers can unpack different spellings to the same file.
        metadata_entries = [
            member for member in members if normpath(member.name.lstrip("/")) == metadata_path
        ]
        if not metadata_entries:
            raise ValueError("Source archive is missing PKG-INFO")
        if len(metadata_entries) != 1:
            raise ValueError("Source archive must contain exactly one PKG-INFO regular file")
        (metadata_entry,) = metadata_entries
        if metadata_entry.name != metadata_path or not metadata_entry.isfile():
            raise ValueError("Source archive PKG-INFO must be a regular file at the expected path")
        with archive.extractfile(metadata_entry) as contents:
            metadata = contents.read().decode("utf-8")
        _check_metadata(metadata, expected, project_root, version)
        readme_path = _package_readme(project_root)
        readme = archive.extractfile(prefix + readme_path)
        source = (Path(project_root) / readme_path).read_text(encoding="utf-8")
        if readme is None or readme.read().decode("utf-8").replace("\r\n", "\n") != source:
            raise ValueError("Source archive does not contain the package README")
        licenses = {}
        for member in members:
            if not (member.name == prefix + "LICENSE" or member.name.startswith(prefix + "LICENSES/")):
                continue
            relative = member.name[len(prefix):]
            if member.isdir() and relative not in expected:
                continue
            if relative in licenses:
                raise ValueError(f"Duplicate source archive license entry: {relative}")
            if not member.isfile():
                raise ValueError(f"Source archive license entry must be a regular file: {relative}")
            licenses[relative] = member
        if licenses.keys() != expected:
            raise ValueError("Source archive does not contain the complete declared license bundle")
        for relative, member in licenses.items():
            with archive.extractfile(member) as contents:
                _check_license_contents(project_root, relative, contents.read())


def check_wheel(directory, version, target, project_root=Path.cwd()):
    wheels = list(directory.glob("*.whl"))
    if len(wheels) != 1 or wheel_target(wheels[0], version) != target:
        raise ValueError(f"Expected exactly one matching stable-ABI wheel for {target}")
    check_wheel_license_bundle(wheels[0], project_root, version=version)


def distribution_hashes(directory, version, *, macos="none"):
    paths = sorted(directory.iterdir())
    if any(not p.is_file() or p.is_symlink() for p in paths):
        raise ValueError("Expected regular distribution files")
    source_name = f"licanius-{version}.tar.gz"
    if not any(p.name == source_name for p in paths):
        raise ValueError(f"Expected the matching source archive: {source_name}")
    targets = set()
    for path in paths:
        if path.name == source_name:
            continue
        if path.suffix != ".whl":
            raise ValueError(f"Unexpected distribution file: {path.name}")
        target = wheel_target(path, version)
        if target in targets:
            raise ValueError(f"Duplicate wheel for release platform: {target}")
        targets.add(target)
    required = REQUIRED_TARGETS | MACOS_TARGETS[macos]
    missing = required - targets
    if missing:
        raise ValueError(f"Missing wheels for release platforms: {', '.join(sorted(missing))}")
    return {p.name: sha256(p) for p in paths}


def prepare(source, bundle, commit, version, *, macos="none"):
    dist = bundle / "dist"
    dist.mkdir(parents=True)
    for path in sorted(source.glob("*/*")):
        if not path.is_file() or path.is_symlink() or (dist / path.name).exists():
            raise ValueError(f"Unexpected or duplicate artifact: {path.name}")
        shutil.copyfile(path, dist / path.name)
    manifest = {"commit": commit, "version": version,
                "files": distribution_hashes(dist, version, macos=macos)}
    (bundle / "manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")


def verify(bundle, commit, version, *, macos="none", apple_silicon_sha256=""):
    manifest_path = bundle / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    expected = {"commit": commit, "version": version,
                "files": distribution_hashes(bundle / "dist", version, macos=macos)}
    if manifest != expected:
        raise ValueError("Release commit, version or distribution hashes differ")
    if apple_silicon_sha256:
        name = f"licanius-{version}-cp311-abi3-macosx_11_0_arm64.whl"
        if manifest["files"].get(name) != apple_silicon_sha256:
            raise ValueError("Release bundle does not contain the approved Apple Silicon wheel")


def registry_metadata(url):
    request = Request(url, headers={"User-Agent": "licanius-release-ci"})
    try:
        with urlopen(request, timeout=10) as response:
            return response.read()
    except HTTPError as error:
        if error.code != 404:
            raise
        error.close()
        return None


def crate_version_published(name, version):
    payload = registry_metadata(f"https://index.crates.io/li/ca/{name}")
    if payload is None:
        return False
    if not payload.strip():
        raise ValueError(f"Empty crates.io index response for {name}")
    return any(json.loads(line)["vers"] == version for line in payload.splitlines())


def check_unpublished(version):
    if registry_metadata(f"https://pypi.org/pypi/licanius/{version}/json") is not None:
        raise ValueError(f"licanius {version} is already published on PyPI")
    for name in ("licanius-core", "licanius-python"):
        if crate_version_published(name, version):
            raise ValueError(f"{name} {version} is already published on crates.io")


def wait_for_core_crate(version):
    for attempt in range(12):
        if crate_version_published("licanius-core", version):
            return
        if attempt < 11:
            sleep(5)
    raise TimeoutError(f"licanius-core {version} has not reached the crates.io index")


def validate_tag(tag):
    if tag != f"v{release_version()}":
        raise ValueError(f"Tag must be v{release_version()}")


def validate_release_maintainer(actor, allowlist):
    allowed = {name.strip().casefold() for name in allowlist.split(",") if name.strip()}
    if not allowed or actor.strip().casefold() not in allowed:
        raise ValueError(f"Tagger {actor!r} is not in the release maintainer allowlist")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("version")
    sub.add_parser("check-unpublished")
    sub.add_parser("wait-for-core-crate")
    matrix_parser = sub.add_parser("wheel-matrix")
    matrix_parser.add_argument("--macos", choices=MACOS_TARGETS, default="none")
    matrix_parser.add_argument("--supplied-apple-silicon", action="store_true")
    wheel_parser = sub.add_parser("check-wheel")
    wheel_parser.add_argument("directory", type=Path)
    wheel_parser.add_argument("target", choices=RELEASE_TARGETS)
    sdist_parser = sub.add_parser("check-sdist")
    sdist_parser.add_argument("path", type=Path)
    prepare_parser = sub.add_parser("prepare")
    prepare_parser.add_argument("source", type=Path)
    prepare_parser.add_argument("bundle", type=Path)
    prepare_parser.add_argument("--macos", choices=MACOS_TARGETS, default="none")
    verify_parser = sub.add_parser("verify")
    verify_parser.add_argument("bundle", type=Path)
    verify_parser.add_argument("--macos", choices=MACOS_TARGETS, default="none")
    verify_parser.add_argument("--apple-silicon-sha256", default="")
    tag_parser = sub.add_parser("check-tag")
    tag_parser.add_argument("tag")
    maintainer_parser = sub.add_parser("check-maintainer")
    maintainer_parser.add_argument("actor")
    maintainer_parser.add_argument("allowlist")
    args = parser.parse_args()
    if args.command == "version":
        print(release_version())
    elif args.command == "check-unpublished":
        check_unpublished(release_version())
    elif args.command == "wait-for-core-crate":
        wait_for_core_crate(release_version())
    elif args.command == "wheel-matrix":
        matrix = wheel_matrix(Path(".github/release-wheels.json"), macos=args.macos,
                              supplied_apple_silicon=args.supplied_apple_silicon)
        print(f"include={json.dumps(matrix, separators=(',', ':'))}")
    elif args.command == "check-wheel":
        version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
        check_wheel(args.directory, version, args.target)
    elif args.command == "check-sdist":
        check_sdist(args.path, release_version())
    elif args.command == "prepare":
        prepare(args.source, args.bundle, commit_sha(), release_version(), macos=args.macos)
        print(sha256(args.bundle / "manifest.json"))
    elif args.command == "verify":
        verify(args.bundle, commit_sha(), release_version(), macos=args.macos,
               apple_silicon_sha256=args.apple_silicon_sha256)
    elif args.command == "check-tag":
        validate_tag(args.tag)
    elif args.command == "check-maintainer":
        validate_release_maintainer(args.actor, args.allowlist)


if __name__ == "__main__":
    main()
