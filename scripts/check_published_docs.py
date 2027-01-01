#!/usr/bin/env python3
"""Verify the rendered documentation site and its public release links."""

import argparse
import json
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
    if tuple(map(int, version.split("."))) >= (0, 21, 0):
        return ONBOARDING | {"python-columns", "javascript-and-typescript", "csv"}
    if tuple(map(int, version.split("."))) >= (0, 15, 0):
        return ONBOARDING | {"python-columns", "javascript-and-typescript"}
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
    if tuple(map(int, version.split("."))) >= (0, 15, 0):
        pages["docs/guide/NODE/"] = {"javascript", "typescript", "json", "arrow-tables-and-ipc"}
        pages["docs/NODE_API/"] = {"validation-methods", "reports", "arrow", "trusted-records", "options-and-limits"}
        pages["docs/guide/INSTALL/"].add("nodejs")
        pages["docs/guide/TROUBLESHOOTING/"] = {"nodejs"}
        pages["docs/guide/CONTRACTS/"].add("load-in-nodejs")
        pages["docs/BENCHMARKS/"] = {"nodejs-records-and-json"}
    if tuple(map(int, version.split("."))) >= (0, 17, 0):
        pages["docs/guide/ARROW/"] = {"text-and-binary-columns", "explicit-arrow-text-conversion"}
        pages["docs/guide/NODE/"].add("convert-arrow-text-views")
        pages["docs/guide/MIGRATIONS/"].update({"upgrade-to-017", "check-ignored-arrow-columns"})
    if tuple(map(int, version.split("."))) >= (0, 18, 0):
        pages["docs/guide/MIGRATIONS/"].add("upgrade-to-018")
        pages["docs/guide/ARROW/"].add("collections-and-unions")
        pages["docs/guide/RESOURCES/"] = {"logical-visits", "map-uniqueness"}
        pages["docs/API/"].add("arrow-collections")
        pages["docs/NODE_API/"].add("arrow-collections")
    if tuple(map(int, version.split("."))) >= (0, 19, 0):
        pages["docs/guide/MIGRATIONS/"].add("upgrade-to-019")
        pages["docs/releases/0.19.0/"] = {"publication", "layout-support", "install"}
        pages["docs/guide/RESOURCES/"].add("ipc-dictionary-workspace")
        pages["docs/guide/ARROW/"].update({"composed-storage", "encoding-depth"})
        pages["docs/NODE_API/"].add("mixed-dictionary-schemas")
        pages["docs/guide/NODE/"].add("encoded-lists")
        pages["docs/guide/SCHEMAS/"].add("arrow-storage")
        pages["docs/guide/INPUTS/"] = {"supported-inputs-and-types"}
    if tuple(map(int, version.split("."))) >= (0, 20, 0):
        pages["docs/releases/0.20.0/"] = {"install", "layout-support", "limitations", "publication"}
        pages[QUICKSTART].add("start-with-licanius-0190")
        pages["docs/guide/MIGRATIONS/"].update({"prepare-for-020", "upgrade-to-020"})
        pages["docs/guide/ARROW/"].update({"canonical-extensions", "preflight-and-limits"})
        pages["docs/NODE_API/"].update({"canonical-extensions-020", "direct-buffers-020"})
        pages["docs/phases/0.20/"] = {"source-metadata-parser-limits", "local-verification"}
    if tuple(map(int, version.split("."))) >= (0, 21, 0):
        pages[QUICKSTART].add("start-with-licanius-0200")
        pages["docs/guide/INSTALL/"].add("native-csv")
        pages["docs/guide/MIGRATIONS/"].update({"upgrade-to-021", "switch-csv-parsers"})
        csv_examples = {"import-a-vendor-export", "poll-progress-and-stop-early", "budget-for-rejection-details"}
        pages["docs/guide/CSV_RECORDS/"] = {
            *csv_examples, "choose-the-output", "inspect-a-file", "scalar-spellings",
            "stream-typed-orders", "route-accepted-and-rejected-orders", "save-the-rejected-records",
            "check-four-orders", "dialect-and-limits", "types-and-conversion", "handle-failures",
            "use-the-accepted-records", "read-with-pandas", "stream-batches-with-pyarrow",
            "read-with-polars", "query-with-duckdb", "copy-into-postgresql-with-psycopg",
        }
        pages["docs/guide/RESOURCES/"].add("csv-streams")
        pages["docs/API/"].add("csv-reader")
        pages["docs/guide/NODE/"].update(csv_examples | {"inspect-a-csv-prefix", "send-csv-to-a-slow-destination"})
        pages["docs/NODE_API/"].add("inspect-csv-without-a-model")
        for page in ("docs/guide/NODE/", "docs/NODE_API/", "docs/guide/TROUBLESHOOTING/"):
            pages[page].add("csv")
        pages["docs/releases/0.21.0/"] = {"install", "csv-support", "limitations", "publication"}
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
    for url, anchors in public_pages(root, local=True).items():
        if url.startswith(base):
            pages.setdefault(url.removeprefix(base), set()).update(anchors)
    for section, required in pages.items():
        path = site_dir / section
        if path.is_dir():
            path = path / "index.html"
        html = path.read_text(encoding="utf-8")
        anchors = verify_anchors(html, path, required)
        verify_navigation_page(html, anchors, base, section, version, benchmark)
    print(f"Verified {len(pages)} rendered documentation pages for Licanius {version}")


def public_links(root, *, local=False):
    """Check each distribution against its own tagged site, including npm README anchors."""
    def readme_links(path):
        links = re.findall(rf"\]\(({re.escape(DOCS_ROOT)}[^)\s]+)\)", path.read_text(encoding="utf-8"))
        if not links:
            raise ValueError(f"{path} is missing hosted documentation links")
        return links

    python = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    yield python["version"], [python["urls"][name] for name in ("Documentation", "Changelog")]
    site = documentation_version(root)
    yield site, readme_links(root / "README.md")
    python_site = python["version"]
    npm = root / "npm" / "licanius"
    if (npm / "package.json").is_file():
        package = json.loads((npm / "package.json").read_text(encoding="utf-8"))
        yield package["version"], [package["homepage"]]
        # Staged READMEs can target the next site before the coordinated version bump.
        # Published npm documentation must still match the actual tarball version.
        yield site if local else package["version"], readme_links(npm / "README.md")
        if local and site != package["version"]:
            python_site = site
    yield python_site, readme_links(root / python["readme"])
    if local:
        for path in [root / "api/README.md", *sorted(root.glob("crates/licanius-*/README.md"))]:
            if path.is_file():
                yield python_site, readme_links(path)


def public_pages(root, *, local=False):
    pages = defaultdict(set)
    for release, links in public_links(root, local=local):
        for link in links:
            if not link.startswith(f"{DOCS_ROOT}en/v{release}/"):
                raise ValueError(f"Expected a documentation link for v{release}: {link}")
            page, anchor = urldefrag(link)
            required_anchors = pages[page]
            if anchor:
                required_anchors.add(anchor)
    return pages


def check_published_docs(root=ROOT, *, verify_navigation=False, verify_stable=False):
    version = documentation_version(root)
    versioned_root = f"{DOCS_ROOT}en/v{version}/"
    pages = public_pages(root)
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
