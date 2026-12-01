import pytest

from scripts.prepare_docs import MARKER, ROOT, prepare


def test_documentation_staging_preserves_sources_and_versioned_assets(tmp_path):
    destination = tmp_path / "docs-source"
    original_readme = (ROOT / "README.md").read_bytes()
    prepare(ROOT, destination)
    assert (destination / MARKER).is_file()
    assert (ROOT / "README.md").read_bytes() == original_readme
    home = (destination / "README.md").read_text(encoding="utf-8")
    assert "[API contract](docs/CONTRACT.md)" in home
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
