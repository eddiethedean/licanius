#!/usr/bin/env python3
"""Pack the Node addon candidates and verify the complete tarball manifest."""

from __future__ import annotations

import argparse
from base64 import b64encode
from hashlib import sha256, sha512
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "npm" / "licanius"
TARGETS = {
    "linux-x64-gnu",
    "linux-arm64-gnu",
    "darwin-arm64",
    "win32-x64",
}


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return sha256(source.read()).hexdigest()


def check_targets(targets: set[str], *, local: bool, ci_only: bool) -> None:
    expected = TARGETS - {"darwin-arm64"} if ci_only else TARGETS
    if not targets or not targets <= expected or (not local and targets != expected):
        raise ValueError("Unexpected Node binary targets")


def verify(bundle: Path, manifest: dict, *, local: bool = False, ci_only: bool = False) -> None:
    expected = json.loads((PACKAGE / "package.json").read_text(encoding="utf-8"))
    if manifest["name"] != expected["name"] or manifest["version"] != expected["version"]:
        raise ValueError("Node package identity does not match the source")
    name = f"{expected['name']}-{expected['version']}.tgz"
    data = (bundle / name).read_bytes()
    if manifest["tarball"] != name or sha256(data).hexdigest() != manifest["sha256"]:
        raise ValueError("Node tarball digest mismatch")
    integrity = "sha512-" + b64encode(sha512(data).digest()).decode("ascii")
    if manifest["integrity"] != integrity or manifest["size"] != len(data):
        raise ValueError("Node integrity or size mismatch")
    targets = set(manifest["binaries"])
    check_targets(targets, local=local, ci_only=ci_only)
    with tarfile.open(bundle / name, mode="r:gz") as archive:
        files = archive.getmembers()
        names = {file.name for file in files if file.isfile()}
        if len(names) != len(files):
            raise ValueError("Unexpected files or duplicate paths in Node tarball")
        required = {f"package/{path.name}" for path in PACKAGE.iterdir() if path.is_file()}
        required |= {f"package/native/{target}.node" for target in targets}
        required |= {"package/LICENSE"}
        required |= {
            f"package/{path.relative_to(ROOT).as_posix()}"
            for path in (ROOT / "LICENSES").rglob("*")
            if path.is_file()
        }
        if required != names:
            raise ValueError("Node tarball does not match the expected file inventory")
        for member in sorted(names):
            content = archive.extractfile(member)
            assert content is not None
            filename = member.removeprefix("package/")
            if filename.startswith("native/"):
                target = Path(filename).stem
                if sha256(content.read()).hexdigest() != manifest["binaries"][target]:
                    raise ValueError(f"Binary digest mismatch for {target}")
                continue
            source = ROOT if filename == "LICENSE" or filename.startswith("LICENSES/") else PACKAGE
            if content.read() != (source / filename).read_bytes():
                raise ValueError(f"Tarball member differs from source for {filename}")


def pack(binaries: Path, out: Path, commit: str, *, local: bool, ci_only: bool = False) -> None:
    paths = sorted(binaries.glob("*.node"))
    targets = {path.stem for path in paths}
    check_targets(targets, local=local, ci_only=ci_only)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="licanius-npm-") as directory:
        staging = Path(directory) / "package"
        shutil.copytree(PACKAGE, staging)
        shutil.copy2(ROOT / "LICENSE", staging / "LICENSE")
        shutil.copytree(ROOT / "LICENSES", staging / "LICENSES")
        native = staging / "native"
        native.mkdir()
        for path in paths:
            shutil.copy2(path, native / path.name)
        npm = shutil.which("npm")
        if npm is None:
            raise ValueError("npm is required to pack the Node package")
        result = subprocess.check_output(
            [npm, "pack", "--ignore-scripts", "--json", "--pack-destination", str(out)],
            cwd=staging, text=True,
        )
        metadata, = json.loads(result)
        manifest = {
            "commit": commit,
            "name": metadata["name"],
            "version": metadata["version"],
            "tarball": metadata["filename"],
            "sha256": digest(out / metadata["filename"]),
            "integrity": metadata["integrity"],
            "binaries": {path.stem: digest(path) for path in paths},
            "cargo_lock": digest(ROOT / "Cargo.lock"),
            "npm_test_lock": digest(ROOT / "tests" / "node" / "package-lock.json"),
            "size": metadata["size"],
        }
        verify(out, manifest, local=local, ci_only=ci_only)
        (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(manifest["tarball"], manifest["sha256"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", required=True, type=Path)
    parser.add_argument("--binaries", type=Path, help="Pack from the supplied .node files. Omit to verify.")
    parser.add_argument("--commit", required=True)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--ci-only", action="store_true", help="Require just Linux and Windows")
    selection.add_argument("--local", action="store_true", help="Allow a reduced local test bundle")
    args = parser.parse_args()
    if args.binaries is not None:
        pack(args.binaries, args.bundle.resolve(), args.commit, local=args.local, ci_only=args.ci_only)
    else:
        manifest = json.loads((args.bundle / "manifest.json").read_text(encoding="utf-8"))
        if manifest["commit"] != args.commit:
            raise ValueError("Candidate commit does not match the manifest")
        if (manifest["cargo_lock"] != digest(ROOT / "Cargo.lock")
                or manifest["npm_test_lock"] != digest(ROOT / "tests" / "node" / "package-lock.json")):
            raise ValueError("Candidate dependency lock does not match the source")
        verify(args.bundle, manifest, local=args.local, ci_only=args.ci_only)
        print("Verified", manifest["tarball"], manifest["sha256"])


if __name__ == "__main__":
    main()
