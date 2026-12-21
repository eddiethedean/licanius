#!/usr/bin/env python3
"""Verify the rendered documentation site and its public release links."""

import argparse
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
import re
import tomllib
from urllib.error import URLError
from urllib.parse import urldefrag, urljoin, urlsplit
from urllib.request import Request, urlopen


if __package__:
    from .prepare_docs import documentation_version, homepage_benchmark
else:
    from prepare_docs import documentation_version, homepage_benchmark


DOCS_ROOT = "https://licanius.readthedocs.io/"
ROOT = Path(__file__).resolve().parents[1]
QUICKSTART = "docs/guide/QUICKSTART/"
ONBOARDING = {"arrow-tables", "python-records", "flat-json"}
COMPATIBILITY = "docs/guide/COMPATIBILITY/"
RELEASES = "docs/releases/"


class Anchors(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.article_links = set()
        self._in_article = False

    def handle_starttag(self, tag, attrs):
        self.ids.update(
            value for name, value in attrs
            if value and (name == "id" or (tag == "a" and name == "name"))
        )
        attributes = dict(attrs)
        if tag == "article" and "md-content__inner" in attributes.get("class", "").split():
            self._in_article = True
        if self._in_article and tag == "a" and attributes.get("href"):
            self.article_links.add(attributes["href"])

    def handle_endtag(self, tag):
        if tag == "article":
            self._in_article = False


class Homepage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.onboarding = set()
        self.benchmark_links = set()
        self.benchmark_text = []
        self.benchmark_terms = []
        self._term_tag = None
        self._term_text = []
        self.has_benchmark = False
        self._in_actions = False
        self._in_benchmark = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get("class", "").split()
        if tag == "div" and "lc-hero__actions" in classes:
            self._in_actions = True
        if tag == "section" and "lc-snapshot" in classes:
            self.has_benchmark = self._in_benchmark = True
        if self._in_benchmark and tag in {"dt", "dd"}:
            self._term_tag = tag
            self._term_text = []
        if tag == "a" and "href" in attrs:
            href = attrs["href"].removeprefix("./")
            if self._in_actions:
                self.onboarding.add(href)
            if self._in_benchmark:
                self.benchmark_links.add(href)

    def handle_endtag(self, tag):
        if tag == "div":
            self._in_actions = False
        if tag == "section":
            self._in_benchmark = False
        if self._term_tag == tag:
            value = " ".join("".join(self._term_text).split())
            self.benchmark_terms.append((tag, value))
            self._term_tag = None

    def handle_data(self, data):
        if self._in_benchmark:
            self.benchmark_text.append(data)
        if self._term_tag is not None:
            self._term_text.append(data)


def onboarding_anchors(version):
    if tuple(map(int, version.split("."))) >= (0, 14, 0):
        return ONBOARDING | {"python-columns"}
    return ONBOARDING


def verify_homepage(html, label, benchmark, *, onboarding=ONBOARDING):
    page = Homepage()
    page.feed(html)
    page.close()
    missing = {f"{QUICKSTART}#{anchor}" for anchor in onboarding} - page.onboarding
    if missing:
        raise ValueError(f"{label} missing homepage actions: {', '.join(sorted(missing))}")
    if page.has_benchmark != (benchmark is not None):
        raise ValueError(f"{label} homepage benchmark visibility differs from the release evidence")
    if benchmark is not None:
        digest = " ".join(" ".join(page.benchmark_text).split())
        expected_text = [benchmark["title"], benchmark["context"]]
        if any(value not in digest for value in expected_text):
            raise ValueError(f"{label} homepage benchmark content differs from the release evidence")
        expected_terms = [
            term
            for card in benchmark["cards"]
            for term in (("dt", card["label"]), ("dd", card["value"]))
        ]
        if page.benchmark_terms != expected_terms:
            raise ValueError(f"{label} homepage benchmark card labels or values differ from the release evidence")
        if benchmark["evidence"] not in page.benchmark_links:
            raise ValueError(f"{label} missing homepage benchmark evidence link")


def required_navigation(version, benchmark):
    pages = {
        "": set(),
        QUICKSTART: onboarding_anchors(version) | {f"start-with-licanius-{version.replace('.', '')}"},
        "docs/guide/INSTALL/": {"tested-compatibility", "build-from-source"},
        COMPATIBILITY: {"verify-release-artifacts"},
        "docs/guide/JSON_DIAGNOSTICS/": {"document-errors", "resource-limits"},
        "docs/API/": {"readers", "validate", "normalize", "check_schema", "options-and-limits"},
        RELEASES: {"releases-and-publication"},
        f"{RELEASES}{version}/": {"publication"},
    }
    if tuple(map(int, version.split("."))) >= (0, 11, 0):
        pages["docs/guide/DATASETS/"] = {"reconcile-account-events", "when-groups-close"}
        pages["docs/guide/SCHEMAS/"] = {"share-fields-with-inheritance", "combine-models-and-exclude-fields"}
        pages["docs/API/"].update({"ordered-dataset-rules", "model-inheritance"})
        pages["docs/guide/MIGRATIONS/"] = {"upgrade-from-0100"}
    if tuple(map(int, version.split("."))) >= (0, 14, 0):
        pages["docs/guide/COLUMNS/"] = {"input-shape-and-names"}
        pages["docs/guide/CONTRACTS/"] = {"reuse-a-model-across-records-and-columns"}
        pages["docs/API/"].update({"column-inputs", "portable-schemas-and-runtime-fields"})
    if benchmark is not None:
        section, anchor = urldefrag(benchmark["evidence"])
        pages.setdefault(section, set()).add(anchor)
    return pages


def verify_anchors(html, label, required):
    anchors = Anchors()
    anchors.feed(html)
    anchors.close()
    missing = required - anchors.ids
    if missing:
        raise ValueError(f"{label} missing anchors: {', '.join(sorted(missing))}")
    return anchors


def verify_navigation_page(html, anchors, base, section, version, benchmark):
    page_url = base + section
    if not section:
        verify_homepage(html, page_url, benchmark, onboarding=onboarding_anchors(version))
    elif section in {COMPATIBILITY, RELEASES}:
        target = f"{RELEASES}{version}/#publication"
        expected = {base + target, f"{DOCS_ROOT}en/v{version}/{target}"}
        links = {urljoin(page_url, href) for href in anchors.article_links}
        if expected.isdisjoint(links):
            raise ValueError(f"{page_url} missing link to the {version} publication record")


def check_local_docs(site_dir, root=ROOT):
    version = documentation_version(root)
    benchmark = homepage_benchmark(root, version)
    base = f"{DOCS_ROOT}en/v{version}/"
    pages = required_navigation(version, benchmark)
    for section, required in pages.items():
        path = site_dir / section / "index.html"
        html = path.read_text(encoding="utf-8")
        anchors = verify_anchors(html, path, required)
        verify_navigation_page(html, anchors, base, section, version, benchmark)
    print(f"Verified {len(pages)} rendered documentation pages for Licanius {version}")


def check_published_docs(root=ROOT, *, verify_navigation=False, verify_stable=False):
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

    navigation = {}
    benchmark = None
    if verify_navigation or verify_stable:
        benchmark = homepage_benchmark(root, version)
        base_urls = [versioned_root]
        if verify_stable:
            base_urls.append(f"{DOCS_ROOT}en/stable/")
        for base in base_urls:
            for section, required in required_navigation(version, benchmark).items():
                pages[base + section].update(required)
                navigation[base + section] = (base, section)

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
                html = response.read().decode("utf-8")
        except (URLError, TimeoutError) as error:
            raise ValueError(f"Cannot read public docs page {page}: {error}") from error
        anchors = verify_anchors(html, page, required_anchors)
        if page in navigation:
            base, section = navigation[page]
            verify_navigation_page(html, anchors, base, section, version, benchmark)

    print(f"Verified {len(pages)} public documentation pages for Licanius {version}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-dir", type=Path, help="Check a locally rendered MkDocs site")
    parser.add_argument("--verify-navigation", action="store_true", help="Check required tagged routes and homepage")
    parser.add_argument("--verify-stable", action="store_true", help="Also check the stable site after publication")
    args = parser.parse_args()
    try:
        if args.site_dir is not None:
            check_local_docs(args.site_dir)
        else:
            check_published_docs(verify_navigation=args.verify_navigation, verify_stable=args.verify_stable)
    except (ValueError, OSError) as error:
        raise SystemExit(str(error)) from error
