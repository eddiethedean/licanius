"""Publish exact reviewed PyPI files and safely resume a partial upload."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

VERSION = "0.13.0"
REVISION = "07455c7768ac2b92e50814da1eea8dbc53a14d0c"
MANIFEST_SHA = "1d7fca2e31a63f8fc25842b820d4fb31c788e671dfa451d2f84f76c00b83f746"
PROJECTS = ("licanius-api", "licanius-records", "licanius-json", "licanius-arrow", "licanius")


def fetch(url):
    request = Request(url, headers={"User-Agent": "licanius-coordinated-release"})
    try:
        with urlopen(request, timeout=45) as response:
            return response.read()
    except HTTPError as error:
        if error.code == 404:
            error.close()
            return None
        raise


def digest(data):
    return hashlib.sha256(data).hexdigest()


def approved_inventory(bundle):
    raw = (bundle / "manifest.json").read_bytes()
    if digest(raw) != MANIFEST_SHA:
        raise ValueError("Manifest differs from the approved digest")
    manifest = json.loads(raw)
    if (manifest["version"], manifest["commit"]) != (VERSION, REVISION):
        raise ValueError("Manifest differs from the approved version or commit")
    inventory = {name: {} for name in PROJECTS}
    for filename, item in manifest["files"].items():
        if item["kind"] == "crate":
            continue
        if (Path(filename).name != filename or item["project"] not in inventory
                or item["kind"] not in ("sdist", "wheel")):
            raise ValueError(f"Unexpected Python distribution {filename}")
        if digest((bundle / filename).read_bytes()) != item["sha256"]:
            raise ValueError(f"Local artifact hash differs for {filename}")
        inventory[item["project"]][filename] = item
    for project, files in inventory.items():
        actual = sorted(item["kind"] for item in files.values())
        if actual != ["sdist"] + ["wheel"] * (1 if project in {"licanius-api", "licanius"} else 8):
            raise ValueError(f"Python inventory differs for {project}")
    return inventory


def public_files(project, expected):
    raw = fetch(f"https://pypi.org/pypi/{project}/{VERSION}/json")
    if raw is None:
        return {}
    response = json.loads(raw)
    if response["info"]["version"] != VERSION:
        raise ValueError(f"Unexpected version for {project}")
    files = {}
    for item in response["urls"]:
        name = item["filename"]
        if name in files or name not in expected or item["yanked"]:
            raise ValueError(f"Unexpected public artifact {name}")
        if item["digests"]["sha256"] != expected[name]["sha256"]:
            raise ValueError(f"Public index hash differs for {name}")
        url = urlparse(item["url"])
        if url.scheme != "https" or url.netloc != "files.pythonhosted.org":
            raise ValueError(f"Unexpected public file host for {name}")
        files[name] = item["url"]
    return files


def check_file(name, url, expected):
    actual = fetch(url)
    if actual is None or digest(actual) != expected[name]["sha256"]:
        raise ValueError(f"Public download hash differs for {name}")
    print(f"Verified public PyPI artifact {name} {expected[name]['sha256']}", flush=True)


def publish(bundle, inventory):
    # Reconcile all existing project versions before attempting the first upload.
    for project, expected in inventory.items():
        for name, url in public_files(project, expected).items():
            check_file(name, url, expected)

    for project, expected in inventory.items():
        for name, item in sorted(expected.items(), key=lambda part: (part[1]["kind"], part[0])):
            existing = public_files(project, expected)
            if name in existing:
                check_file(name, existing[name], expected)
                continue
            subprocess.run(
                [sys.executable, "-m", "twine", "upload", "--non-interactive", "--disable-progress-bar",
                 "--repository-url", "https://upload.pypi.org/legacy/", str(bundle / name)],
                check=True,
            )
            for _ in range(36):
                files = public_files(project, expected)
                if name in files:
                    check_file(name, files[name], expected)
                    break
                time.sleep(5)
            else:
                raise RuntimeError(f"Timed out waiting to verify {name} on PyPI")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--publish", action="store_true")
    mode.add_argument("--verify-public", action="store_true")
    args = parser.parse_args()
    inventory = approved_inventory(args.bundle)
    if args.publish:
        publish(args.bundle, inventory)
    elif args.verify_public:
        for project, expected in inventory.items():
            existing = public_files(project, expected)
            if set(existing) != set(expected):
                raise ValueError(f"Missing public files for {project}: {sorted(set(expected) - set(existing))}")
            for name, url in existing.items():
                check_file(name, url, expected)
    else:
        print("Validated all 31 approved PyPI artifacts")


if __name__ == "__main__":
    main()
