import html
import json
import re
import statistics

import pytest

from scripts.prepare_docs import MARKER, ROOT, homepage_metadata, prepare


def test_documentation_staging_preserves_sources_and_versioned_assets(tmp_path):
    destination = tmp_path / "docs-source"
    original_readme = (ROOT / "README.md").read_bytes()
    prepare(ROOT, destination)
    assert (destination / MARKER).is_file()
    assert (ROOT / "README.md").read_bytes() == original_readme
    home = (destination / "README.md").read_text(encoding="utf-8")
    assert "[API contract](docs/CONTRACT.md)" in home
    frontmatter = json.loads(home.split("---", 2)[1])
    raw = json.loads((ROOT / "docs/releases/0.2.0-local-preflight.json").read_text(encoding="utf-8"))

    def median_ms(scenario, engine):
        return statistics.median(r["median_ns"] for r in raw["timing_runs"]
                                 if r["scenario"] == scenario and r["engine"] == engine) / 1e6

    managed = next(r["managed_bytes"] for r in raw["timing_runs"]
                   if r["scenario"] == "A-5M-valid" and r["engine"] == "licanius_02")
    assert [c["value"] for c in frontmatter["licanius_cards"]] == [
        f"{median_ms('A-5M-valid', 'licanius_02'):.3f} ms",
        f"{managed:,} bytes",
        f"{median_ms('R-100K-valid', 'licanius_rows'):.3f} ms",
    ]
    assert (destination / "docs/assets/licanius.css").is_file()
    assert (destination / "docs/assets/licanius-mark.svg").is_file()
    assert "](docs/benchmark-graphics/phase-0.2.0-lines-arrow-runtime.png)" in home
    for path in ("ROADMAP.md", "CHANGELOG.md", "docs/CONTRACT.md",
                 "docs/benchmark-graphics/phase-0.2.0-lines-explorer.html",
                 "docs/releases/0.2.0-local-preflight.json", "benchmarks/README.md"):
        assert (destination / path).is_file()
    assert (destination / "docs/releases/0.2.0-linux-environment/index.md").is_file()
    evidence = (destination / "docs/releases/0.2.0.md").read_text(encoding="utf-8")
    assert "0.2.0-linux-environment/index.md" in evidence
    notices = (destination / "LICENSES/THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
    assert "](third_party/" in notices
    assert "](LICENSES/third_party/" not in notices

    stale = destination / "stale.md"
    stale.write_text("generated", encoding="utf-8")
    prepare(ROOT, destination)
    assert not stale.exists()


def test_documentation_staging_refuses_to_replace_unowned_directory(tmp_path):
    destination = tmp_path / "unowned"
    destination.mkdir()
    keep = destination / "keep.txt"
    keep.write_text("keep", encoding="utf-8")
    with pytest.raises(ValueError, match="non-generated directory"):
        prepare(ROOT, destination)
    assert keep.read_text(encoding="utf-8") == "keep"


def test_homepage_without_metrics_leaves_markdown_unchanged():
    source = "# Documentation\n\nNo benchmark data.\n"
    assert homepage_metadata(source) == source


def test_homepage_code_example_is_executable(capsys):
    template = (ROOT / "docs_theme/main.html").read_text(encoding="utf-8")
    example = re.search(r"<pre><code>(.*?)</code></pre>", template, re.S)
    assert example is not None
    code = html.unescape(re.sub(r"<[^>]+>", "", example.group(1)))
    exec(compile(code, "documentation homepage example", "exec"), {})
    assert capsys.readouterr().out == "True\n"
