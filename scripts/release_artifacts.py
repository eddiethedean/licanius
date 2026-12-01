"""Prepare and verify the immutable distribution bundle used for releases."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tomllib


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


def distribution_hashes(directory, version):
    paths = sorted(directory.iterdir())
    prefix = f"licanius-{version}-"
    wheels = [p for p in paths if p.name.startswith(prefix) and p.suffix == ".whl"]
    sources = [p for p in paths if p.name == f"licanius-{version}.tar.gz"]
    if len(wheels) != 6 or len(sources) != 1 or len(paths) != 7:
        raise ValueError("Expected exactly six matrix wheels and one matching sdist")
    if any(not p.is_file() or p.is_symlink() for p in paths):
        raise ValueError("Expected regular distribution files")
    return {p.name: sha256(p) for p in paths}


def prepare(source, bundle, commit, version):
    dist = bundle / "dist"
    dist.mkdir(parents=True)
    for path in sorted(source.glob("*/*")):
        if not path.is_file() or (dist / path.name).exists():
            raise ValueError(f"Unexpected or duplicate artifact: {path.name}")
        shutil.copyfile(path, dist / path.name)
    manifest = {"commit": commit, "version": version,
                "files": distribution_hashes(dist, version)}
    (bundle / "manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")


def verify(bundle, commit, version, approved_hash):
    manifest_path = bundle / "manifest.json"
    if sha256(manifest_path) != approved_hash:
        raise ValueError("Manifest does not match the approved SHA-256")
    manifest = json.loads(manifest_path.read_text())
    expected = {"commit": commit, "version": version,
                "files": distribution_hashes(bundle / "dist", version)}
    if manifest != expected:
        raise ValueError("Candidate commit, version or distribution hashes differ")


def parse_approval(message):
    values = {}
    for line in message.splitlines():
        match = re.fullmatch(r"(candidate-run|manifest-sha256): (\S+)", line)
        if match:
            key, value = match.groups()
            if key in values:
                raise ValueError(f"Duplicate approval field: {key}")
            values[key] = value
    if not re.fullmatch(r"[1-9]\d*", values.get("candidate-run", "")):
        raise ValueError("Missing or invalid candidate run ID")
    if not re.fullmatch(r"[a-f0-9]{64}", values.get("manifest-sha256", "")):
        raise ValueError("Missing or invalid approved manifest SHA-256")
    return values


def tag_approval(tag):
    if tag != f"v{release_version()}":
        raise ValueError("Tag does not match the release version")
    ref = f"refs/tags/{tag}"
    if subprocess.check_output(["git", "cat-file", "-t", ref], text=True).strip() != "tag":
        raise ValueError("Release requires an annotated tag")
    target = subprocess.check_output(["git", "rev-parse", f"{ref}^{{commit}}"], text=True).strip()
    if target != commit_sha():
        raise ValueError("Tag must target the checked-out candidate")
    message = subprocess.check_output(["git", "for-each-ref", "--format=%(contents)", ref], text=True)
    return parse_approval(message)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("version")
    prepare_parser = sub.add_parser("prepare")
    prepare_parser.add_argument("source", type=Path)
    prepare_parser.add_argument("bundle", type=Path)
    verify_parser = sub.add_parser("verify")
    verify_parser.add_argument("bundle", type=Path)
    verify_parser.add_argument("approved_hash")
    tag_parser = sub.add_parser("tag")
    tag_parser.add_argument("tag")
    args = parser.parse_args()
    if args.command == "version":
        print(release_version())
    elif args.command == "prepare":
        prepare(args.source, args.bundle, commit_sha(), release_version())
        print(sha256(args.bundle / "manifest.json"))
    elif args.command == "verify":
        verify(args.bundle, commit_sha(), release_version(), args.approved_hash)
    elif args.command == "tag":
        for key, value in tag_approval(args.tag).items():
            print(f"{key}={value}")


if __name__ == "__main__":
    main()
