from io import BytesIO
import json
from urllib.error import HTTPError
from urllib.parse import urlsplit

import pytest

from scripts import check_published_docs as checker


DOCS_BASE = "https://licanius.readthedocs.io/en/v0.4.0/"


@pytest.fixture
def project(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nversion = "0.4.0"\nreadme = "python/README.md"\n[project.urls]\n'
        f'Documentation = "{DOCS_BASE}"\nChangelog = "{DOCS_BASE}CHANGELOG/"\n',
        encoding="utf-8",
    )
    (tmp_path / "README.md").write_text(
        f"[Start]({DOCS_BASE}docs/guide/QUICKSTART/#arrow-tables)\n"
        f"[Rows]({DOCS_BASE}docs/guide/QUICKSTART/#python-records)\n",
        encoding="utf-8",
    )
    (tmp_path / "python").mkdir()
    (tmp_path / "python/README.md").write_text(f"[Guide]({DOCS_BASE})", encoding="utf-8")
    return tmp_path


class Response(BytesIO):
    def __init__(self, url, html):
        super().__init__(html.encode("utf-8"))
        self.url = url

    def geturl(self):
        return self.url


def test_checks_each_page_and_all_anchors(project, monkeypatch):
    fetched = []

    def open_page(request, *, timeout):
        fetched.append(request.full_url)
        return Response(request.full_url, '<h2 id="arrow-tables">Arrow</h2><a name="python-records"></a>')

    monkeypatch.setattr(checker, "urlopen", open_page)
    checker.check_published_docs(project)
    assert fetched == [DOCS_BASE, f"{DOCS_BASE}CHANGELOG/", f"{DOCS_BASE}docs/guide/QUICKSTART/"]


def test_checks_python_package_readme_links(project):
    readme = project / "python/README.md"
    readme.write_text(f"[API]({DOCS_BASE}docs/API/#reports-and-issues)", encoding="utf-8")
    assert checker.public_pages(project)[DOCS_BASE + "docs/API/"] == {"reports-and-issues"}


def test_npm_only_release_keeps_python_metadata_on_its_own_site(project):
    site = "https://licanius.readthedocs.io/en/v0.15.0/"
    (project / "README.md").write_text(f"[Documentation]({site})", encoding="utf-8")
    npm = project / "npm/licanius"
    npm.mkdir(parents=True)
    (npm / "package.json").write_text(
        json.dumps({"version": "0.15.0", "homepage": site + "docs/guide/NODE/"}), encoding="utf-8",
    )
    readme = npm / "README.md"
    readme.write_text(f"[Reports]({site}docs/NODE_API/#reports)", encoding="utf-8")
    pages = checker.public_pages(project)
    assert {DOCS_BASE, DOCS_BASE + "CHANGELOG/", site, site + "docs/guide/NODE/"} <= pages.keys()
    assert pages[site + "docs/NODE_API/"] == {"reports"}
    readme.write_text(f"[Stale link]({DOCS_BASE}docs/)", encoding="utf-8")
    with pytest.raises(ValueError, match="Expected a documentation link for v0.15.0"):
        checker.public_pages(project)


@pytest.mark.parametrize("scenario, message", [
    ("missing", "missing anchors: arrow-tables, python-records"),
    ("redirect", "redirected to .*latest"),
    ("inactive", r"Cannot read public docs page .*v0\.4\.0/.*404"),
])
def test_public_docs_reject_unavailable_targets(project, monkeypatch, scenario, message):
    def open_page(request, *, timeout):
        url = request.full_url
        if scenario == "inactive":
            raise HTTPError(url, 404, "Not Found", None, None)
        if scenario == "redirect":
            url = url.replace("v0.4.0", "latest")
        return Response(url, "")

    monkeypatch.setattr(checker, "urlopen", open_page)
    with pytest.raises(ValueError, match=message):
        checker.check_published_docs(project)


def test_homepage_checks_visible_routes_and_benchmark_context():
    benchmark = {
        "title": "0.6.0 flat JSON benchmark",
        "context": "Strict on Ubuntu x86_64",
        "cards": [
            {"label": "Native JSON", "value": "86.992 ms"},
            {"label": "Python decoding", "value": "552.791 ms"},
        ],
        "evidence": "docs/releases/0.6.0/#linux-x86-64-performance",
    }
    actions = "".join(
        f'<a href="{checker.QUICKSTART}#{anchor}">{anchor}</a>'
        for anchor in checker.ONBOARDING
    )
    section = f"""<section class="lc-snapshot">
    <h2>{benchmark['title']}</h2>
    <a href="{benchmark['evidence']}">Workload</a>
    <dl>
      <dt>Native JSON</dt><dd>86.992 ms</dd>
      <dt>Python decoding</dt><dd>552.791 ms</dd>
    </dl>
    <p>{benchmark['context']}</p></section>"""
    homepage = f'<div class="lc-hero__actions">{actions}</div>{section}'
    checker.verify_homepage(homepage, "/", benchmark)
    swapped = homepage.replace("<dd>86.992 ms</dd>", "<dd>swap</dd>").replace(
        "<dd>552.791 ms</dd>", "<dd>86.992 ms</dd>"
    ).replace("<dd>swap</dd>", "<dd>552.791 ms</dd>")
    with pytest.raises(ValueError, match="benchmark card labels or values"):
        checker.verify_homepage(swapped, "/", benchmark)
    with pytest.raises(ValueError, match="different|differs"):
        checker.verify_homepage(homepage.replace("Ubuntu", "Apple M4 Pro"), "/", benchmark)
    with pytest.raises(ValueError, match="missing homepage actions"):
        checker.verify_homepage(f'<div>{actions}</div>{section}', "/", benchmark)
    with pytest.raises(ValueError, match="visibility differs"):
        checker.verify_homepage(homepage, "/", None)


@pytest.mark.parametrize(
    ("stale_page", "stale_alias"),
    [
        (None, None),
        (checker.RELEASES, "stable"),
        (checker.COMPATIBILITY, "v0.4.0"),
    ],
)
def test_public_navigation_links_to_the_checked_release(project, monkeypatch, stale_page, stale_alias):
    version = "0.4.0"
    pages = checker.required_navigation(version, None)
    current_link = f"{DOCS_BASE}{checker.RELEASES}{version}/#publication"
    actions = "".join(
        f'<a href="{checker.QUICKSTART}#{anchor}">{anchor}</a>'
        for anchor in checker.ONBOARDING
    )

    def open_page(request, *, timeout):
        _, _, alias, section = urlsplit(request.full_url).path.split("/", 3)
        html = "".join(f'<h2 id="{anchor}"></h2>' for anchor in pages.get(section, ()))
        if not section:
            html += f'<div class="lc-hero__actions">{actions}</div>'
        if section in {checker.RELEASES, checker.COMPATIBILITY}:
            article_link = {
                checker.RELEASES: f"{version}/#publication",
                checker.COMPATIBILITY: f"../../releases/{version}/#publication",
            }[section]
            if (section, alias) == (stale_page, stale_alias):
                article_link = article_link.replace(version, "0.3.0")
            elif alias == "stable" and section == checker.COMPATIBILITY:
                article_link = current_link
            html += (
                f'<nav><a href="{current_link}">Current release</a></nav>'
                f'<article class="md-content__inner"><a href="{article_link}">Publication</a></article>'
            )
        return Response(request.full_url, html)

    monkeypatch.setattr(checker, "urlopen", open_page)
    if stale_page is None:
        checker.check_published_docs(project, verify_stable=True)
    else:
        prefix = f"/en/{stale_alias}/{stale_page}"
        with pytest.raises(ValueError, match=rf"{prefix} missing link to the 0\.4\.0 publication record"):
            checker.check_published_docs(project, verify_stable=True)


def test_staged_npm_readme_does_not_change_public_package_checks(project):
    site = "https://licanius.readthedocs.io/en/v0.17.0/"
    (project / "README.md").write_text(f"[Documentation]({site})", encoding="utf-8")
    npm = project / "npm/licanius"
    npm.mkdir(parents=True)
    (npm / "package.json").write_text(
        json.dumps({"version": "0.4.0", "homepage": DOCS_BASE}), encoding="utf-8",
    )
    readme = npm / "README.md"
    readme.write_text(f"[Arrow]({site}docs/NODE_API/#arrow)", encoding="utf-8")
    (project / "python/README.md").write_text(f"[API]({site}docs/API/)", encoding="utf-8")
    assert checker.public_pages(project, local=True)[site + "docs/NODE_API/"] == {"arrow"}
    with pytest.raises(ValueError, match="Expected a documentation link for v0.4.0"):
        checker.public_pages(project)
    readme.write_text(f"[Stale]({DOCS_BASE}docs/NODE_API/)", encoding="utf-8")
    with pytest.raises(ValueError, match="Expected a documentation link for v0.17.0"):
        checker.public_pages(project, local=True)
