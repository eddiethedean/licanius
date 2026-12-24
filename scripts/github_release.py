"""Publish the existing approved tag only after its distributions are public."""

import argparse
import json
import os
import re
import subprocess
import time
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError

from scripts.verify_npm_release import already_public, approval


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True).strip()


def manifest(run, artifact, digest, tag, commit):
    with TemporaryDirectory() as directory:
        gh("run", "download", run, "--name", artifact, "--dir", directory)
        raw = (Path(directory) / "manifest.json").read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"Unapproved manifest in {artifact}")
    data = json.loads(raw)
    if data["commit"] != commit or f"v{data['version']}" != tag:
        raise ValueError(f"Wrong release in {artifact}")
    return raw, data


def checksums(files):
    return "".join(f"{digest}  {name}\n" for name, digest in sorted(files.items())).encode()


def assets(tag, commit, ci_run, ci_sha, node_run, node_sha):
    if bool(node_run) != bool(node_sha):
        raise ValueError("Incomplete npm approval")
    raw, distribution = manifest(ci_run, "release-distributions", ci_sha, tag, commit)
    files = {name: item["sha256"] for name, item in distribution["files"].items()}
    result = {"manifest.json": raw, "digests.sha256": checksums(files)}
    node = None
    if node_run:
        raw, node = manifest(node_run, "node-release-candidate", node_sha, tag, commit)
        if node["name"] != "licanius" or node["tarball"] != f"licanius-{tag[1:]}.tgz":
            raise ValueError("Unexpected npm release package")
        files[node["tarball"]] = node["sha256"]
        result["npm-manifest.json"] = raw
        result["public-files.sha256"] = checksums(files)
    return result, node


def wait_for_npm(node):
    deadline = time.monotonic() + 20 * 60
    print("Waiting for maintainer approval and the verified public npm tarball.", flush=True)
    while True:
        try:
            if already_public(node):
                return
        except HTTPError as error:
            # npm metadata can appear before the tarball reaches the download cache.
            if error.code != 404:
                raise
        if time.monotonic() >= deadline:
            raise TimeoutError("After npm approval, rerun only the failed GitHub Release job")
        time.sleep(30)


def check_tag(tag, tag_object, commit, node_run, node_sha):
    ref = json.loads(gh("api", f"repos/{{owner}}/{{repo}}/git/ref/tags/{tag}"))["object"]
    if ref["type"] != "tag" or ref["sha"] != tag_object:
        raise ValueError("The annotated release tag changed")
    current = json.loads(gh("api", f"repos/{{owner}}/{{repo}}/git/tags/{tag_object}"))
    if current["object"]["sha"] != commit:
        raise ValueError("Release commit changed")
    # Missing job outputs must never turn a combined tag into a Python/Rust-only release.
    message = current["message"]
    has_node = re.search(r"^(Node candidate run:|Verified npm manifest SHA-256)", message, re.MULTILINE)
    if (node_run or has_node) and approval(message) != (node_run, node_sha):
        raise ValueError("npm approval differs from the tag")


def published(tag, expected):
    # Include drafts so a partial upload or a maintainer draft is never overwritten.
    pages = json.loads(gh("api", "--paginate", "--slurp", "repos/{owner}/{repo}/releases?per_page=100"))
    matches = [item for page in pages for item in page if item["tag_name"] == tag]
    if not matches:
        return False
    if len(matches) != 1 or matches[0]["draft"] or matches[0]["prerelease"]:
        raise ValueError(f"Review the existing draft or prerelease for {tag}")
    actual = {item["name"]: item.get("digest") for item in matches[0]["assets"] if item["state"] == "uploaded"}
    for name, content in expected.items():
        if actual.get(name) != "sha256:" + sha256(content).hexdigest():
            raise ValueError(f"Missing or different GitHub Release asset: {name}")
    print(f"Verified {matches[0]['html_url']}")
    return True


def notes(tag, commit, ci_run, node_run):
    version = tag[1:]
    repo = f"https://github.com/{os.environ['GITHUB_REPOSITORY']}"
    links = [
        f"[PyPI](https://pypi.org/project/licanius/{version}/)",
        f"[crates.io](https://crates.io/crates/licanius-core/{version})",
        f"[Documentation](https://licanius.readthedocs.io/en/{tag}/)",
        f"[Changelog]({repo}/blob/{tag}/CHANGELOG.md)",
        f"[Release notes]({repo}/blob/main/docs/releases/{version}.md)",
    ]
    evidence = [
        f"[Source]({repo}/commit/{commit})",
        f"[Release CI]({repo}/actions/runs/{ci_run})",
        f"[Publication]({repo}/actions/runs/{os.environ['GITHUB_RUN_ID']})",
    ]
    details = "Use `manifest.json` and `digests.sha256` to verify Python wheels, source archives and Rust crates."
    if node_run:
        links.insert(2, f"[npm](https://www.npmjs.com/package/licanius/v/{version})")
        evidence.append(f"[Node candidate]({repo}/actions/runs/{node_run})")
        details += (" `npm-manifest.json` covers the npm tarball and its native binaries. "
                    "`public-files.sha256` lists all registry downloads.")
    return "\n\n".join([" · ".join(links), details, " · ".join(evidence)])


def release(*, publish):
    tag, commit = os.environ["RELEASE_TAG"], os.environ["RELEASE_COMMIT"]
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("Invalid release tag")
    tag_object = os.environ["TAG_OBJECT"]
    ci_run, node_run = os.environ["CI_RUN"], os.environ["NODE_RUN"]
    node_sha = os.environ["NODE_MANIFEST_SHA"]
    expected, node = assets(tag, commit, ci_run, os.environ["MANIFEST_SHA"], node_run, node_sha)
    body = notes(tag, commit, ci_run, node_run)
    print(f"Release assets for {tag}: {', '.join(expected)}")
    check_tag(tag, tag_object, commit, node_run, node_sha)
    if publish and node:
        wait_for_npm(node)
    if published(tag, expected):
        return
    if not publish:
        print(body)
        return
    with TemporaryDirectory() as directory:
        paths = []
        for name, content in expected.items():
            path = Path(directory) / name
            path.write_bytes(content)
            paths.append(str(path))
        check_tag(tag, tag_object, commit, node_run, node_sha)
        print(gh("release", "create", tag, "--verify-tag", "--target", commit,
                 "--title", f"Licanius {tag[1:]}", "--generate-notes", "--notes", body, *paths))
    if not published(tag, expected):
        raise RuntimeError(f"Could not verify GitHub Release {tag}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true")
    release(publish=parser.parse_args().publish)
