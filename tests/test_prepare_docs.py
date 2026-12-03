import gzip
import hashlib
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
    assert "[API reference](docs/API.md)" in home
    assert "[Benchmarks](docs/BENCHMARKS.md)" in home
    assert "[Reproduction commands](benchmarks/README.md#phase-04-encoded-arrow-and-report-quotas)" in home
    assert "[0.4.0 release evidence](docs/releases/0.4.0.md)" in home
    assert "[Roadmap](ROADMAP.md)" in home
    assert "[Platform matrix](docs/RELEASING.md#python-wheel-targets)" in home
    assert "[Coercion guide](docs/guide/COERCION.md)" in home
    assert "[Schema guide](docs/guide/SCHEMAS.md)" in home
    assert "[Contributing](CONTRIBUTING.md)" in home
    assert "[Python records](docs/guide/ROWS.md)" in home
    assert "[Arrow validation](docs/guide/ARROW.md)" in home
    assert "[Memory, limits and diagnostics](docs/guide/RESOURCES.md)" in home
    assert "[Documentation](README.md)" in home
    assert "https://licanius.readthedocs.io/en/latest/" not in home
    frontmatter = json.loads(home.split("---", 2)[1])
    assert frontmatter["hide"] == ["navigation", "toc"]
    assert home.index("## Install") < home.index('<a name="performance-and-memory-at-a-glance"></a>Benchmarks')
    for heading, previous_slug in (
        ("Python records", "quick-start"),
        ("Arrow tables, batches, and streams", "arrow-tables"),
        ("Reports and memory", "why-licanius"),
        ("Benchmarks", "performance-and-memory-at-a-glance"),
    ):
        assert f'## <a name="{previous_slug}"></a>{heading}' in home
    assert '<a name="documentation-and-contributing"></a>[Contributing](CONTRIBUTING.md)' in home
    assert home.count('<div class="lc-readme-duplicate" markdown data-search-exclude>') == 1
    assert "| 7.366 ms, prepared flat |" in home
    raw = json.loads(gzip.decompress((ROOT / "docs/releases/phase-0.4-macos-arm64.json.gz").read_bytes()))

    def median_ms(scenario, engine):
        return statistics.median(r["median_ns"] for r in raw["runs"]
                                 if r["scenario"] == scenario and r["engine"] == engine) / 1e6

    managed = next(r["verification"]["managed_bytes"] for r in raw["runs"]
                   if r["scenario"] == "report:dense:1000000:100000" and r["engine"] == "candidate/1/flat/0")
    assert [c["value"] for c in frontmatter["licanius_cards"]] == [
        f"{median_ms('ree:ree-valid:20000000:100', 'candidate/1/encoded/1'):.3f} ms",
        f"{managed:,} bytes",
        f"{median_ms('rows:100000:valid:100', 'candidate/1/rows/1'):.3f} ms",
    ]
    assert (destination / "docs/assets/licanius.css").is_file()
    assert (destination / "docs/assets/licanius-mark.svg").is_file()
    assert "![Licanius sword logo](docs/assets/licanius-mark.png)" in home
    for asset in ("licanius-mark.png", "licanius-logo-dark.svg", "licanius-logo-light.svg",
                  "licanius-logo-dark.png", "licanius-logo-light.png"):
        assert (destination / "docs/assets" / asset).is_file()
    assert "](docs/benchmark-graphics/phase-0.4.0-arrow.png)" in home
    for path in ("ROADMAP.md", "CHANGELOG.md", "docs/CONTRACT.md",
                 "docs/API.md", "docs/guide/SCHEMAS.md", "docs/guide/ARROW.md",
                 "docs/guide/ROWS.md", "docs/guide/COERCION.md", "docs/guide/RESOURCES.md",
                 "docs/benchmark-graphics/phase-0.2.0-branded-lines-explorer.html",
                 "docs/releases/0.2.0-final-peer-matrix.json",
                 "docs/releases/0.3.0.md", "docs/releases/0.3.0-macos-arm64.json",
                 "docs/releases/0.3.0-pre-tag-manifest.json",
                 "docs/releases/0.4.0.md", "docs/releases/phase-0.4-macos-arm64.json.gz",
                 "docs/benchmark-graphics/phase-0.4.0-arrow.png",
                 "docs/benchmark-graphics/phase-0.4.0-arrow.svg",
                 "docs/benchmark-graphics/phase-0.3.0-explorer.html",
                 "docs/benchmark-graphics/phase-0.3.0-arrow-peer-workers.png",
                 "docs/releases/0.3.0-arrow-peer-workers.json",
                 "docs/releases/0.3.0-arrow-peer-workers-repeat.json",
                 "benchmarks/phase03_arrow_peers.py", "benchmarks/phase03_pydantic_bulk.py",
                 "docs/releases/0.3.0-pydantic-bulk-macos-arm64.json",
                 "docs/releases/0.2.0-release-manifest.json",
                 "docs/releases/0.2.0-pypi-verification.json",
                 "docs/releases/0.2.0-published-invalid-rows.json", "docs/phases/0.3.md",
                 "benchmarks/run_invalid_rows.py", "benchmarks/README.md"):
        assert (destination / path).is_file()
    assert (destination / "docs/releases/0.2.0-linux-environment/index.md").is_file()
    evidence = (destination / "docs/releases/0.2.0.md").read_text(encoding="utf-8")
    assert "0.2.0-linux-environment/index.md" in evidence
    assert "published and independently verified" in evidence
    manifest = json.loads((destination / "docs/releases/0.2.0-release-manifest.json").read_text(encoding="utf-8"))
    verification = json.loads((destination / "docs/releases/0.2.0-pypi-verification.json").read_text(encoding="utf-8"))
    assert len(manifest["files"]) == 9 and manifest["version"] == verification["version"] == "0.2.0"
    assert manifest["commit"] == verification["commit"]
    assert manifest["files"] == verification["published_artifact_hashes"]
    assert verification["all_hashes_match_ci_manifest"]
    assert verification["required_ci_jobs_passed"] == 21
    assert verification["independently_retrieved_wheel"]["python_tests_passed"] == 295
    rehearsal_manifest = (destination / "docs/releases/0.3.0-pre-tag-manifest.json").read_bytes()
    release_record = (destination / "docs/releases/0.3.0.md").read_text(encoding="utf-8")
    assert hashlib.sha256(rehearsal_manifest).hexdigest() in release_record
    assert len(json.loads(rehearsal_manifest)["files"]) == 9
    row_baseline = json.loads((destination / "docs/releases/0.2.0-published-invalid-rows.json").read_text(encoding="utf-8"))
    assert manifest["files"][row_baseline["wheel"]] == row_baseline["wheel_sha256"]
    assert len(row_baseline["timing_runs"]) == 75 and len(row_baseline["rss_runs"]) == 25
    for run in row_baseline["timing_runs"] + row_baseline["rss_runs"]:
        if run["engine"] == "licanius":
            assert run["managed_bytes"] == 32_364
            assert run["verification"]["error_count"] == run["expected_errors"]
            assert run["verification"]["rows_examined"] == 500_000
            assert run["verification"]["sampled_errors"] == min(100, run["expected_errors"])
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
    assert capsys.readouterr().out == "1\n"


@pytest.mark.parametrize("path", [
    "docs/guide/SCHEMAS.md",
    "docs/guide/ARROW.md",
    "docs/guide/ROWS.md",
    "docs/guide/COERCION.md",
    "docs/guide/RESOURCES.md",
])
def test_user_guide_examples_work_in_isolation(path):
    markdown = (ROOT / path).read_text(encoding="utf-8")
    examples = re.findall(r"```python\n(.*?)\n```", markdown, re.S)
    assert examples
    for index, example in enumerate(examples):
        exec(compile(example, f"{path} example {index + 1}", "exec"), {"__name__": "__main__"})


def test_reference_documents_all_public_names_and_report_fields():
    from dataclasses import fields

    import licanius

    reference = (ROOT / "docs/API.md").read_text(encoding="utf-8")
    for name in licanius.__all__:
        assert name in reference, f"Public name missing from API reference: {name}"
    for cls in (licanius.ValidationReport, licanius.ValidationIssue, licanius.SchemaReport,
                licanius.SchemaIssue, licanius.WorkspaceEstimate):
        for field in fields(cls):
            assert f"`{field.name}:" in reference, f"Missing field: {cls.__name__}.{field.name}"
    for name in ("validate_many", "validate_row", "validate_rows", "coerce_rows",
                 "check_schema", "estimate_workspace"):
        import inspect

        method = getattr(licanius.CompiledSchema, name)
        assert f"### {name}\n" in reference
        section = reference.split(f"### {name}\n", 1)[1].split("\n##", 1)[0]
        blocks = re.findall(r"```text\n(.*?)```", section, re.S)
        if name == "check_schema":
            assert len(blocks) == 1
        else:
            assert re.findall(r'^=== "(.*?)"$', section, re.M) == ["0.4.0 / 0.3.0", "0.2.0"]
            assert len(blocks) == 2
            assert "workers=" not in blocks[1]
            assert "summarize=" not in blocks[1]
        block = blocks[0]
        for parameter in inspect.signature(method).parameters.values():
            if parameter.name != "self":
                assert parameter.name in block, f"Missing parameter: {name}.{parameter.name}"
