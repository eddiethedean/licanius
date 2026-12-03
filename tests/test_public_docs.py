from io import BytesIO
from urllib.error import HTTPError

import pytest

from scripts import check_published_docs as checker


DOCS_BASE = "https://licanius.readthedocs.io/en/v0.4.0/"


@pytest.fixture
def project(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nversion = "0.4.0"\n[project.urls]\n'
        f'Documentation = "{DOCS_BASE}"\nChangelog = "{DOCS_BASE}CHANGELOG/"\n',
        encoding="utf-8",
    )
    (tmp_path / "README.md").write_text(
        f"[Start]({DOCS_BASE}docs/guide/QUICKSTART/#arrow-tables)\n"
        f"[Rows]({DOCS_BASE}docs/guide/QUICKSTART/#python-records)\n",
        encoding="utf-8",
    )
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


def test_rejects_missing_anchor(project, monkeypatch):
    monkeypatch.setattr(checker, "urlopen", lambda request, **_: Response(request.full_url, ""))
    with pytest.raises(ValueError, match="missing anchors: arrow-tables, python-records"):
        checker.check_published_docs(project)


def test_rejects_redirect_to_other_version(project, monkeypatch):
    monkeypatch.setattr(
        checker, "urlopen",
        lambda request, **_: Response(request.full_url.replace("v0.4.0", "latest"), ""),
    )
    with pytest.raises(ValueError, match="redirected to .*latest"):
        checker.check_published_docs(project)


def test_reports_inactive_version_url_and_status(project, monkeypatch):
    def open_page(request, *, timeout):
        raise HTTPError(request.full_url, 404, "Not Found", None, None)

    monkeypatch.setattr(checker, "urlopen", open_page)
    with pytest.raises(ValueError, match="Cannot read public docs page .*v0\\.4\\.0/.*404"):
        checker.check_published_docs(project)
