"""Coordinated upload of the three exact reviewed 0.13.0 Cargo archives."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import tarfile
import time
import tomllib
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

VERSION = "0.13.0"
REVISION = "07455c7768ac2b92e50814da1eea8dbc53a14d0c"
MANIFEST_SHA = "1d7fca2e31a63f8fc25842b820d4fb31c788e671dfa451d2f84f76c00b83f746"
PROJECTS = ("licanius-engine", "licanius-core", "licanius-pyo3")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url):
    request = Request(url, headers={"User-Agent": "licanius-coordinated-release"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=30) as response:
            return response.read()
    except HTTPError as error:
        if error.code == 404:
            error.close()
            return None
        raise


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def metadata(path, project):
    with tarfile.open(path, "r:gz") as archive:
        with archive.extractfile(f"{path.stem}/Cargo.toml") as stream:
            contents = tomllib.loads(stream.read().decode())
        with archive.extractfile(f"{path.stem}/.cargo_vcs_info.json") as stream:
            revision = json.load(stream)["git"]
        with archive.extractfile(f"{path.stem}/README.md") as stream:
            readme = stream.read().decode("utf-8")
    if revision.get("sha1") != REVISION or revision.get("dirty", False):
        raise ValueError(f"Unapproved source revision for {project}")
    if set(contents) - {"package", "dependencies", "build-dependencies", "lib", "example", "test", "features"}:
        raise ValueError(f"Unexpected section in {project}")
    pkg = contents["package"]
    if (pkg["name"], pkg["version"], pkg.get("readme")) != (project, VERSION, "README.md"):
        raise ValueError(f"Unexpected package declaration in {project}")
    if not readme.startswith(f"# {project}\n"):
        raise ValueError(f"Unexpected packaged README for {project}")
    dependencies = []
    for section, kind in (("dependencies", "normal"), ("build-dependencies", "build")):
        for name, declaration in contents.get(section, {}).items():
            if set(declaration) - {"version", "features", "default-features"}:
                raise ValueError(f"Unexpected dependency declaration in {project}")
            dependencies.append({
                "name": name, "version_req": declaration["version"],
                "features": declaration.get("features", []), "optional": False,
                "default_features": declaration.get("default-features", True),
                "target": None, "kind": kind, "registry": None,
                "explicit_name_in_toml": None,
            })
    return {
        "name": project, "vers": VERSION, "deps": dependencies,
        "features": contents.get("features", {}), "authors": [],
        "description": pkg["description"], "documentation": None,
        "homepage": None, "readme": readme, "readme_file": pkg["readme"],
        "keywords": [], "categories": [], "license": None,
        "license_file": pkg["license-file"], "repository": pkg["repository"],
        "badges": {}, "links": None, "rust_version": pkg["rust-version"],
    }


def publish(token, declaration, package):
    header = json.dumps(declaration).encode()
    payload = struct.pack("<I", len(header)) + header + struct.pack("<I", len(package)) + package
    request = Request("https://crates.io/api/v1/crates/new", data=payload, method="PUT", headers={
        "Authorization": token, "Content-Type": "application/octet-stream",
        "Accept": "application/json", "User-Agent": "licanius-coordinated-release",
    })
    try:
        with build_opener(NoRedirect()).open(request, timeout=90) as response:
            result = json.load(response)
    except HTTPError as error:
        try:
            # Report the registry's diagnostic without ever printing request headers.
            detail = json.loads(error.read()).get("errors", [])
            messages = " ".join(entry.get("detail", "") for entry in detail)
        except (AttributeError, TypeError, ValueError):
            messages = ""
        raise RuntimeError(f'crates.io rejected {declaration["name"]} (HTTP {error.code}) {messages}'.replace(token, "[redacted]")) from None
    if result.get("errors"):
        raise RuntimeError(f'crates.io returned an error for {declaration["name"]}')


def indexed_checksum(project):
    response = fetch(f"https://index.crates.io/li/ca/{project}")
    if response is not None:
        for line in response.splitlines():
            entry = json.loads(line)
            if entry["vers"] == VERSION:
                if entry.get("yanked"):
                    raise ValueError(f"{project} {VERSION} is yanked")
                return entry["cksum"]
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if MANIFEST_SHA is None or REVISION is None:
        raise ValueError("Set the exact approved commit and manifest digest before using this publisher")
    raw = (args.bundle / "manifest.json").read_bytes()
    if checksum(raw) != MANIFEST_SHA:
        raise ValueError("Manifest does not match the maintainer-approved SHA-256")
    manifest = json.loads(raw)
    if (manifest["version"], manifest["commit"]) != (VERSION, REVISION):
        raise ValueError("Manifest does not match the approved version and commit")
    validated = []
    for project in PROJECTS:
        filename = f"{project}-{VERSION}.crate"
        path = args.bundle / filename
        package = path.read_bytes()
        entry = manifest["files"][filename]
        digest = checksum(package)
        if (entry["kind"], entry["project"], entry["sha256"]) != ("crate", project, digest):
            raise ValueError(f"Unapproved Cargo artifact: {filename}")
        declaration = metadata(path, project)
        if args.publish and indexed_checksum(project) not in (None, digest):
            raise ValueError(f"Published archive differs from the approved hash: {project}")
        validated.append((project, filename, declaration, package, digest))
    if not args.publish:
        print("Validated all three exact candidate Cargo payloads")
        return
    token = os.environ["CARGO_REGISTRY_TOKEN"]
    if not token:
        raise ValueError("Repository Cargo publishing credential is missing")
    for project, filename, declaration, package, digest in validated:
        if indexed_checksum(project) is None:
            publish(token, declaration, package)
        for _ in range(36):
            public_hash = indexed_checksum(project)
            if public_hash is not None and public_hash != digest:
                raise ValueError(f"Public index checksum differs for {project}")
            if public_hash == digest:
                download = fetch(f"https://static.crates.io/crates/{project}/{filename}")
                if download is not None:
                    if checksum(download) != digest:
                        raise ValueError(f"Public download checksum differs for {project}")
                    print(f"Verified public Cargo archive {filename} {digest}", flush=True)
                    break
            time.sleep(5)
        else:
            raise RuntimeError(f"Timed out waiting to verify {project} on crates.io")


if __name__ == "__main__":
    main()
