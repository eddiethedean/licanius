"""Bind the npm handoff to a protected tag before any release uploads."""

import argparse
import json
import os
import re
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import urlopen

REGISTRY = "https://registry.npmjs.org/licanius"


def approval(message):
    def field(prefix, pattern):
        values = [line.removeprefix(prefix) for line in message.splitlines() if line.startswith(prefix)]
        if len(values) != 1 or not re.fullmatch(pattern, values[0]):
            raise ValueError(f"Missing, repeated or invalid tag field: {prefix}")
        return values[0]

    return field("Node candidate run: ", r"[1-9][0-9]*"), field("Verified npm manifest SHA-256 ", r"[a-f0-9]{64}")


def check_run(run, repository, commit):
    if not (
        run["head_repository"]["full_name"] == repository
        and run["head_sha"] == commit
        and run["head_branch"] == "main"
        and run["path"] == ".github/workflows/node-candidate.yml"
        and run["event"] == "workflow_dispatch"
        and run["conclusion"] == "success"
    ):
        raise ValueError("Expected a successful Node candidate dispatch on main at the approved commit")


def check_bundle(bundle, source, commit, tag, expected_hash):
    raw = (bundle / "manifest.json").read_bytes()
    if sha256(raw).hexdigest() != expected_hash:
        raise ValueError("Unapproved npm manifest")
    manifest = json.loads(raw)
    if manifest["name"] != "licanius" or f"v{manifest['version']}" != tag:
        raise ValueError("npm package does not match the release tag")
    # Use the tagged verifier with its own package sources, target set and dependency locks.
    subprocess.run([
        sys.executable, str(source / "scripts/package_node.py"), "--bundle", str(bundle), "--commit", commit,
    ], check=True)
    return manifest


def already_public(manifest):
    try:
        with urlopen(f"{REGISTRY}/{manifest['version']}", timeout=30) as response:
            metadata = json.load(response)
    except HTTPError as error:
        if error.code == 404:
            return False
        raise
    url = f"{REGISTRY}/-/{manifest['tarball']}"
    if (metadata["name"] != manifest["name"] or metadata["version"] != manifest["version"]
            or metadata["dist"]["integrity"] != manifest["integrity"] or metadata["dist"]["tarball"] != url):
        raise ValueError("Public npm metadata differs from the approved release")
    with urlopen(url, timeout=60) as response:
        if sha256(response.read()).hexdigest() != manifest["sha256"]:
            raise ValueError("Public npm tarball differs from the approved release")
    return True


def verify_public_release(version, checkout_commit):
    """Verify the public tarball after npm approval, even if CI artifacts have expired."""
    tag = f"v{version}"
    ref = json.loads(subprocess.check_output(["gh", "api", f"repos/{{owner}}/{{repo}}/git/ref/tags/{tag}"]))["object"]
    if ref["type"] != "tag":
        raise ValueError("Expected an annotated release tag")
    annotation = json.loads(subprocess.check_output([
        "gh", "api", f"repos/{{owner}}/{{repo}}/git/tags/{ref['sha']}",
    ]))
    if annotation["object"]["sha"] != checkout_commit:
        raise ValueError("Checked-out commit differs from the annotated release tag")
    _, digest = approval(annotation["message"])
    raw = subprocess.check_output([
        "gh", "release", "download", tag, "--pattern", "npm-manifest.json", "--output", "-",
    ])
    if sha256(raw).hexdigest() != digest:
        raise ValueError("Unapproved npm manifest")
    manifest = json.loads(raw)
    if (manifest["version"] != version or manifest["name"] != "licanius"
            or manifest["commit"] != annotation["object"]["sha"]
            or manifest["tarball"] != f"licanius-{version}.tgz"):
        raise ValueError("npm manifest does not match the release tag")
    if not already_public(manifest):
        raise ValueError("npm version is not yet public. Retry after npm approval.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--message", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    args = parser.parse_args()
    message = args.message.read_text(encoding="utf-8")
    package = args.source / "npm/licanius/package.json"
    if not package.exists() or json.loads(package.read_bytes())["version"] != args.tag.removeprefix("v"):
        if re.search(r"^(Node candidate run:|Verified npm manifest SHA-256)", message, re.MULTILINE):
            raise ValueError("npm approval on a tag without a matching npm package")
        print("No npm release for this tag")
        return

    run_id, expected_hash = approval(message)
    repository = os.environ["GITHUB_REPOSITORY"]
    run = subprocess.check_output(["gh", "api", f"repos/{repository}/actions/runs/{run_id}"])
    check_run(json.loads(run), repository, args.commit)
    with TemporaryDirectory() as directory:
        subprocess.run([
            "gh", "run", "download", run_id, "--repo", repository,
            "--name", "node-release-candidate", "--dir", directory,
        ], check=True)
        manifest = check_bundle(Path(directory), args.source, args.commit, args.tag, expected_hash)
        public = already_public(manifest)
    print("Verified existing npm release" if public else "npm version is not yet public")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        print(f"npm_run={run_id}", file=output)
        print(f"npm_manifest_sha={expected_hash}", file=output)
        print(f"npm_sha={manifest['sha256']}", file=output)
        print(f"npm_public={str(public).lower()}", file=output)


if __name__ == "__main__":
    main()
