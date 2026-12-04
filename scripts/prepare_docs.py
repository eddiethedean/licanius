#!/usr/bin/env python3
"""Stage the version's Markdown and documented assets for MkDocs.

Keep the repository root README as the sole project/PyPI description; the
generated source tree preserves repository-relative links without maintaining
copies of the documentation in Git or importing the Rust extension.
"""
from __future__ import annotations

import json
import re
import shutil
import tomllib
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / ".docs-source"
MARKER = ".licanius-docs-source"


def homepage_metadata(text: str) -> str:
    """Reuse the measured metrics table in the README for the visual homepage."""
    match = re.search(
        r'^## (?:<a name="[^"]+"></a>)?Benchmarks\n\n'
        r"\| Workload \| [^|\n]+ \| Comparison \|\n"
        r"\|[^\n]+\|\n"
        r"(?P<rows>(?:\|[^|\n]+\|[^|\n]+\|[^|\n]+\|\n)+)",
        text,
        re.M,
    )
    if not match:
        return text
    cards = []
    for row in match.group("rows").splitlines():
        label, value, _ = (cell.strip() for cell in row.strip("|").split("|"))
        cards.append({"label": label, "value": value.strip("*")})
    metadata = {"licanius_cards": cards, "hide": ["navigation", "toc"]}
    # The themed hero replaces the introduction. Keep its staged links
    # available to MkDocs' validator.
    wrapper = '<div class="lc-readme-duplicate" markdown data-search-exclude>'
    title, separator, body = text.partition("\n\n")
    intro, first_section, content = body.partition("\n## ")
    if separator and first_section:
        text = f'{title}\n\n{wrapper}\n\n{intro.strip()}\n\n</div>\n\n## {content}'
    # JSON is a YAML subset, so MkDocs can parse this front matter safely.
    return "---\n" + json.dumps(metadata, ensure_ascii=False) + "\n---\n" + text


def prepare(root: Path = ROOT, destination: Path = DEST) -> None:
    if destination.exists():
        if destination.is_symlink() or not (destination / MARKER).is_file():
            raise ValueError(f"Refusing to replace a non-generated directory: {destination}")
        shutil.rmtree(destination)
    destination.mkdir()
    (destination / MARKER).touch()
    for name in ("README.md", "ROADMAP.md", "CHANGELOG.md", "CONTRIBUTING.md", "SECURITY.md", "LICENSE"):
        shutil.copy2(root / name, destination / name)
    for name in ("docs", "LICENSES"):
        shutil.copytree(root / name, destination / name, ignore=shutil.ignore_patterns(".DS_Store", "__pycache__"))
    (destination / "benchmarks").mkdir()
    for path in (root / "benchmarks").iterdir():
        if path.name == "README.md" or path.suffix == ".py":
            shutil.copy2(path, destination / "benchmarks" / path.name)

    # Raw evidence directory links are valid on GitHub but a static site requires
    # an index to make the same assets navigable. Generate these only in staging.
    for directory in sorted((destination / "docs" / "releases").rglob("*")):
        if not directory.is_dir() or any((directory / f).exists() for f in ("index.md", "README.md")):
            continue
        rows = [f"# {directory.name.replace('-', ' ')}", "", "Retained raw benchmark and environment evidence.", ""]
        for path in sorted(directory.iterdir()):
            if path.is_file():
                rows.append(f"- [{path.name}]({path.name})")
            elif path.is_dir():
                rows.append(f"- [{path.name}]({path.name}/)")
        (directory / "index.md").write_text("\n".join(rows) + "\n", encoding="utf-8")

    # The historical inventory uses root-relative links even though it lives in
    # LICENSES/. Correct the docs copy without changing packaged notice contents.
    notices = destination / "LICENSES" / "THIRD-PARTY-NOTICES.md"
    notices.write_text(notices.read_text(encoding="utf-8").replace("](LICENSES/third_party/", "](third_party/"), encoding="utf-8")

    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    # Publication-ready README links can name the next release before the
    # package version is stamped. Stage the version selected by the README.
    readme = (destination / "README.md").read_text(encoding="utf-8")
    version_link = re.search(
        r"\[Documentation\]\(https://licanius\.readthedocs\.io/en/(v[0-9]+(?:\.[0-9]+)+)/\)", readme,
    )
    version_path = re.escape(version_link[1] if version_link else f"v{project['version']}")
    for path in destination.rglob("*.md"):
        text = path.read_text(encoding="utf-8")

        def directory_link(match: re.Match[str]) -> str:
            url = match.group(1)
            if url.startswith(("http://", "https://", "/")):
                return match.group(0)
            target = path.parent / unquote(url)
            if (target / "index.md").is_file():
                return f"]({url}index.md)"
            if (target / "README.md").is_file():
                return f"]({url}README.md)"
            return match.group(0)

        text = re.sub(r"\]\(([^\s()]+/)\)", directory_link, text)
        if path == destination / "README.md":
            # Keep ordinary documentation destinations inside the version being
            # built. Preserve immutable raw data and historical evidence URLs.
            guide_paths = {
                "docs/API.md", "docs/CONTRACT.md", "docs/BENCHMARKS.md",
                "docs/guide/SCHEMAS.md", "docs/guide/COERCION.md",
                "docs/RELEASING.md", "docs/phases/0.2.md", "docs/phases/0.3.md", "ROADMAP.md",
                "CONTRIBUTING.md", "LICENSE", "LICENSES/THIRD-PARTY-NOTICES.md",
            }

            def local_guide_link(match: re.Match[str]) -> str:
                target, fragment = match.group(1), match.group(2) or ""
                if target in guide_paths and (destination / target).is_file():
                    return f"]({target}{fragment})"
                return match.group(0)

            text = re.sub(
                r"\]\(https://github\.com/eddiethedean/licanius/blob/(?:main|v[0-9.]+|[0-9a-f]{40})/([^#)\s]+)(#[^)\s]+)?\)",
                local_guide_link, text,
            )
            # The published README links to hosted documentation. Rewrite those
            # links only in the staged homepage so tagged builds never jump
            # from their own documentation version to a different deployment.
            def local_hosted_link(match: re.Match[str]) -> str:
                slug, fragment = match.group(1), match.group(2) or ""
                if not slug:
                    candidates = ["README.md"]
                elif slug.endswith("/"):
                    candidates = [slug.rstrip("/") + ".md", slug + "README.md", slug + "index.md"]
                else:
                    candidates = [slug]
                for target in candidates:
                    if (destination / target).is_file():
                        return f"]({target}{fragment})"
                return match.group(0)

            text = re.sub(
                rf"\]\(https://licanius\.readthedocs\.io/en/(?:latest|{version_path})/([^#)\s]*)(#[^)\s]+)?\)",
                local_hosted_link, text,
            )
            # The PyPI README uses absolute immutable URLs. Serve the same
            # tracked graphics, logo assets and the local interactive explorer on the site.
            text = re.sub(
                r"https://raw\.githubusercontent\.com/eddiethedean/licanius/[0-9a-f]{40}/(docs/(?:benchmark-graphics|assets)/[^)\s]+)",
                lambda m: m.group(1) if (destination / m.group(1)).is_file() else m.group(0),
                text,
            )
            text = re.sub(
                r"https://github\.com/eddiethedean/licanius/blob/[0-9a-f]{40}/(docs/benchmark-graphics/[^)\s]+\.html)",
                lambda m: m.group(1) if (destination / m.group(1)).is_file() else m.group(0),
                text,
            )
            text = homepage_metadata(text)
        path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    prepare()
    print(f"Prepared documentation source: {DEST.relative_to(ROOT)}")
