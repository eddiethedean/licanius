"""Publish the exact, approved crate archives and Python distributions."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
import time
import tomllib
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from packaging.utils import canonicalize_name

if __package__:
    from .adapter_release import CRATES, ORDER, digest, require
else:
    from adapter_release import CRATES, ORDER, digest, require


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(url, **kwargs):
    return Request(url, headers={"User-Agent": "licanius-coordinated-release"}, **kwargs)


def fetch(url):
    try:
        with build_opener(NoRedirect()).open(request(url), timeout=45) as response:
            return response.read()
    except HTTPError as error:
        if error.code == 404:
            error.close()
            return None
        raise


def verify_download(url, expected, filename):
    data = fetch(url)
    require(data is not None and sha256(data).hexdigest() == expected,
            f"Public download differs from the approved artifact: {filename}")
    print(f"Verified {filename} {expected}", flush=True)


def load_bundle(bundle, tag, commit, manifest_sha256):
    path = bundle / "manifest.json"
    require(digest(path) == manifest_sha256, "Manifest differs from the digest in the release tag")
    manifest = json.loads(path.read_bytes())
    require((f"v{manifest['version']}", manifest["commit"]) == (tag, commit),
            "Manifest differs from the release tag or commit")
    inventory = {project: {} for project in ORDER}
    for filename, entry in manifest["files"].items():
        project = entry["project"]
        kind = entry["kind"]
        require(Path(filename).name == filename and filename not in (".", "..") and project in inventory,
                f"Unexpected distribution: {filename}")
        if project in CRATES:
            require(kind == "crate" and filename == f"{project}-{manifest['version']}.crate",
                    f"Unexpected crate: {filename}")
        else:
            require(kind in {"sdist", "wheel"}, f"Unexpected Python distribution: {filename}")
        require(digest(bundle / filename) == entry["sha256"], f"Local artifact hash differs: {filename}")
        inventory[project][filename] = entry
    require(all(inventory.values()), "The release bundle is missing a project")
    return manifest["version"], inventory


def cargo_metadata(path, project, version):
    with tarfile.open(path, "r:gz") as archive:
        with archive.extractfile(f"{path.stem}/Cargo.toml") as stream:
            contents = tomllib.loads(stream.read().decode("utf-8"))
        with archive.extractfile(f"{path.stem}/README.md") as stream:
            readme = stream.read().decode("utf-8")
    require(not (set(contents) - {"package", "dependencies", "build-dependencies", "lib", "example", "test", "features"}),
            f"Unsupported Cargo publication metadata for {project}")
    package = contents["package"]
    require((package["name"], package["version"], package["readme"]) == (project, version, "README.md"),
            f"Unexpected Cargo package declaration for {project}")
    dependencies = []
    for section, kind in (("dependencies", "normal"), ("build-dependencies", "build")):
        for name, declaration in contents.get(section, {}).items():
            require(not (set(declaration) - {"version", "features", "default-features"}),
                    f"Unsupported Cargo dependency declaration for {project}: {name}")
            dependencies.append({
                "name": name, "version_req": declaration["version"], "features": declaration.get("features", []),
                "optional": False, "default_features": declaration.get("default-features", True),
                "target": None, "kind": kind, "registry": None, "explicit_name_in_toml": None,
            })
    return {
        "name": project, "vers": version, "deps": dependencies, "features": contents.get("features", {}),
        "authors": package.get("authors", []), "description": package["description"],
        "documentation": package.get("documentation"), "homepage": package.get("homepage"),
        "readme": readme, "readme_file": package["readme"], "keywords": package.get("keywords", []),
        "categories": package.get("categories", []), "license": package.get("license"),
        "license_file": package["license-file"], "repository": package["repository"],
        "badges": {}, "links": None, "rust_version": package["rust-version"],
    }


def upload_crate(token, metadata, path):
    declaration = json.dumps(metadata).encode("utf-8")
    archive = path.read_bytes()
    payload = struct.pack("<I", len(declaration)) + declaration + struct.pack("<I", len(archive)) + archive
    upload = request("https://crates.io/api/v1/crates/new", data=payload, method="PUT")
    upload.add_unredirected_header("Authorization", token)
    upload.add_header("Content-Type", "application/octet-stream")
    upload.add_header("Accept", "application/json")
    try:
        with build_opener(NoRedirect()).open(upload, timeout=90) as response:
            result = json.load(response)
    except HTTPError as error:
        with error:
            try:
                details = " ".join(item.get("detail", "") for item in json.load(error).get("errors", []))
            except (AttributeError, TypeError, ValueError):
                details = ""
        raise RuntimeError(f"crates.io rejected {path.name} (HTTP {error.code}) {details}".replace(token, "[redacted]")) from None
    require(not result.get("errors"), f"crates.io rejected {path.name}")


def crate_url(project, version, expected):
    response = fetch(f"https://index.crates.io/li/ca/{project}")
    for line in (response or b"").splitlines():
        entry = json.loads(line)
        if entry["vers"] == version:
            require(not entry.get("yanked") and entry["cksum"] == expected,
                    f"Public crate index differs from the approved archive: {project} {version}")
            return f"https://static.crates.io/crates/{project}/{project}-{version}.crate"
    return None


def pypi_urls(project, version, expected):
    response = fetch(f"https://pypi.org/pypi/{project}/{version}/json")
    if response is None:
        return {}
    data = json.loads(response)
    require((canonicalize_name(data["info"]["name"]), data["info"]["version"]) == (project, version),
            f"Unexpected PyPI project or version for {project} {version}")
    urls = {}
    for file in data["urls"]:
        name = file["filename"]
        url = urlsplit(file["url"])
        require(name in expected and name not in urls and not file["yanked"], f"Unexpected public PyPI file: {name}")
        require(file["digests"]["sha256"] == expected[name]["sha256"], f"Public PyPI index hash differs: {name}")
        require((url.scheme, url.netloc) == ("https", "files.pythonhosted.org"), f"Unexpected download host: {name}")
        urls[name] = file["url"]
    return urls


def upload_python(path):
    environment = os.environ.copy()
    environment.pop("CARGO_REGISTRY_TOKEN", None)
    environment.pop("GH_TOKEN", None)
    subprocess.run([
        sys.executable, "-m", "twine", "upload", "--non-interactive", "--disable-progress-bar",
        "--repository-url", "https://upload.pypi.org/legacy/", str(path),
    ], check=True, env=environment)


def reconcile(version, inventory):
    published = set()
    # Check every existing file before starting either registry's uploads.
    for project, files in inventory.items():
        if project in CRATES:
            filename, = files
            url = crate_url(project, version, files[filename]["sha256"])
            urls = {filename: url} if url else {}
        else:
            urls = pypi_urls(project, version, files)
        for filename, url in urls.items():
            verify_download(url, files[filename]["sha256"], filename)
            published.add(filename)
    return published


def wait_for_download(find_url, expected, filename):
    for attempt in range(36):
        url = find_url()
        if url:
            verify_download(url, expected, filename)
            return
        if attempt < 35:
            time.sleep(5)
    raise TimeoutError(f"Timed out waiting to verify the published file: {filename}")


def publish(bundle, version, inventory, metadata, published, cargo_token):
    for project, files in inventory.items():
        if project in CRATES:
            filename, = files
            if filename not in published:
                upload_crate(cargo_token, metadata[project], bundle / filename)
                expected = files[filename]["sha256"]
                wait_for_download(lambda: crate_url(project, version, expected), expected, filename)
            continue

        for filename in sorted(files, key=lambda name: (files[name]["kind"], name)):
            if filename not in published:
                upload_python(bundle / filename)
                wait_for_download(lambda: pypi_urls(project, version, files).get(filename),
                                  files[filename]["sha256"], filename)


def verify_publication(version, inventory):
    total = sum(map(len, inventory.values()))
    for attempt in range(18):
        published = reconcile(version, inventory)
        if len(published) == total:
            return
        if attempt < 17:
            time.sleep(5)
    missing = sorted(set().union(*inventory.values()) - published)
    raise TimeoutError(f"Registry indexes did not show all approved artifacts: {', '.join(missing)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()

    version, inventory = load_bundle(args.bundle, args.tag, args.commit, args.manifest_sha256)
    metadata = {
        project: cargo_metadata(args.bundle / next(iter(inventory[project])), project, version)
        for project in CRATES
    }
    published = reconcile(version, inventory)
    total = sum(map(len, inventory.values()))
    print(f"Verified {total} approved artifacts. {len(published)} are already public.", flush=True)
    if args.publish:
        cargo_token = os.environ.get("CARGO_REGISTRY_TOKEN")
        require(cargo_token and os.environ.get("TWINE_PASSWORD"), "Both registry credentials are required")
        publish(args.bundle, version, inventory, metadata, published, cargo_token)
        verify_publication(version, inventory)


if __name__ == "__main__":
    main()
