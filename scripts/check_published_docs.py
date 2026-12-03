#!/usr/bin/env python3
"""Verify that package and README links reach the published version of the docs."""

from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
import re
import tomllib
from urllib.error import URLError
from urllib.parse import urldefrag, urlsplit
from urllib.request import Request, urlopen


DOCS_ROOT = "https://licanius.readthedocs.io/"
ROOT = Path(__file__).resolve().parents[1]


class Anchors(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        self.ids.update(
            value for name, value in attrs
            if value and (name == "id" or (tag == "a" and name == "name"))
        )


def check_published_docs(root=ROOT):
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = project["version"]
    versioned_root = f"{DOCS_ROOT}en/v{version}/"
    metadata_links = [project["urls"][name] for name in ("Documentation", "Changelog")]
    readme = (root / "README.md").read_text(encoding="utf-8")
    readme_links = re.findall(rf"\]\(({re.escape(DOCS_ROOT)}[^)\s]+)\)", readme)
    if not readme_links:
        raise ValueError("README is missing hosted documentation links")

    pages = defaultdict(set)
    for link in metadata_links + readme_links:
        if not link.startswith(versioned_root):
            raise ValueError(f"Expected a documentation link for v{version}: {link}")
        page, anchor = urldefrag(link)
        required_anchors = pages[page]
        if anchor:
            required_anchors.add(anchor)

    for page, required_anchors in sorted(pages.items()):
        request = Request(page, headers={"User-Agent": "licanius-public-docs-smoke"})
        try:
            with urlopen(request, timeout=15) as response:
                actual = urlsplit(response.geturl())
                expected = urlsplit(page)
                if (actual.scheme, actual.netloc, actual.path.rstrip("/")) != (
                    expected.scheme, expected.netloc, expected.path.rstrip("/")
                ):
                    raise ValueError(f"{page} redirected to {response.geturl()}")
                anchors = Anchors()
                anchors.feed(response.read().decode("utf-8"))
                anchors.close()
        except (URLError, TimeoutError) as error:
            raise ValueError(f"Cannot read public docs page {page}: {error}") from error
        missing = required_anchors - anchors.ids
        if missing:
            raise ValueError(f"{page} is missing anchors: {', '.join(sorted(missing))}")

    print(f"Verified {len(pages)} public documentation pages for Licanius {version}")


if __name__ == "__main__":
    try:
        check_published_docs()
    except ValueError as error:
        raise SystemExit(str(error)) from error
