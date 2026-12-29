import licanius as lc
import ast
import hashlib
import html
import inspect
import json
import re
import sys
import tomllib
import weakref
from io import StringIO
from types import ModuleType

import pytest

from scripts.prepare_docs import MARKER, ROOT, documentation_version, homepage_benchmark, homepage_metadata, prepare


def test_contributor_build_examples_use_the_coordinated_distributions():
    guide = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert len(re.findall(r"^python scripts/build_adapter_wheels.py --out dist$", guide, re.M)) == 3
    assert "python scripts/build_adapter_wheels.py --sdist --out dist" in guide
    assert not re.search(r"^maturin (develop|build|sdist)\b", guide, re.M)
    for extra in ("json", "arrow,json"):
        assert (
            'version=$(python scripts/release_artifacts.py version)\n'
            f'python -m pip install --no-index --find-links dist "licanius[{extra}]==${{version}}"'
        ) in guide
    assert (
        """version=$(node -p "require('./npm/licanius/package.json').version")\n"""
        'npm install --offline --ignore-scripts --no-save --no-audit --prefix tests/node '
        '"./node-dist/licanius-${version}.tgz"'
    ) in guide


@pytest.mark.parametrize("source", ["csv", "parquet", "sql", "spark"])
def test_planned_reader_examples_share_the_filtered_api(source):
    """Check proposed calls statically and run the documented model with today's records reader."""
    path = ROOT / "docs/phases" / f"{source}-reader.md"
    markdown = path.read_text(encoding="utf-8")
    assert f"lc.{source}.Reader[lc.{source}.Settings]" in markdown
    examples = re.findall(r"```python\n(.*?)\n```", markdown, re.S)
    example, = (code for code in examples if ".open_valid(" in code)
    tree = ast.parse(example, filename=str(path))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    assert any(ast.unparse(call.func) == f"lc.{source}.read" for call in calls)
    opening, = (call for call in calls if ast.unparse(call.func) == "reader.open_valid")
    assert [ast.unparse(arg) for arg in opening.args] == ["Order"]
    expected = {"options": "options"}
    if source == "csv":
        expected["coerce"] = "True"
    assert {kw.arg: ast.unparse(kw.value) for kw in opening.keywords} == expected
    assert "result.report" in example and "result.rows_skipped" in example
    assert "reader.open_valid(model, *, coerce=False, options=None)" in markdown

    model, = (node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Order")
    namespace = {}
    exec("from typing import Annotated\nimport licanius as lc\n" + ast.unparse(model), namespace)
    rows = [
        dict(order_id=i, quantity=qty, price_cents=price)
        for i, qty, price in [(1, 2, 100), (2, 0, -1), (3, 1, 0), (4, 0, 25)]
    ]
    if source == "csv":
        rows = [{key: str(value) for key, value in row.items()} for row in rows]
    reader = lc.records.read(rows)
    report = reader.validate(namespace["Order"], coerce=source == "csv")
    assert [(e.row, e.field, e.code) for e in report.errors] == [
        (1, "quantity", "lower_bound"),
        (1, "price_cents", "lower_bound"),
        (3, "quantity", "lower_bound"),
    ]
    options, = (call for call in calls if ast.unparse(call.func) == "lc.ValidationOptions")
    settings = lc.ValidationOptions(**{kw.arg: ast.literal_eval(kw.value) for kw in options.keywords})
    capped = reader.validate(namespace["Order"], coerce=source == "csv", options=settings)
    assert (capped.status, capped.rows_examined, capped.error_count) == ("invalid", 4, 3)
    assert capped.truncated and capped.errors == report.errors[:1]
    assert [(group.field, group.count) for group in capped.failure_summary] == [("quantity", 2), ("price_cents", 1)]


@pytest.mark.parametrize(
    ("source", "declarations"),
    [
        ("csv", {"QuotedString", "UnquotedString"}),
        ("parquet", {"Decimal"}),
        ("sql", {"VarChar", "Numeric", "postgresql.CIText"}),
        ("spark", {"LongType", "BooleanType"}),
    ],
)
def test_planned_field_examples_use_their_own_model_family(source, declarations):
    """Cross-check proposed types without importing unreleased adapters."""
    path = ROOT / "docs/phases" / f"{source}-reader.md"
    section = path.read_text(encoding="utf-8").split("## Adapter-specific types\n", 1)[1].split("\n## ", 1)[0]
    code, = re.findall(r"```python\n(.*?)\n```", section, re.S)
    tree = ast.parse(code, filename=str(path))
    prefix = f"lc.{source}."
    models = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    assert models
    for model in models:
        assert [ast.unparse(base) for base in model.bases] == [prefix + "Model"]
    calls = {ast.unparse(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    assert {prefix + name for name in declarations} <= calls
    shared = (ROOT / "docs/READERS.md").read_text(encoding="utf-8")
    row, = (line for line in shared.splitlines() if f"(phases/{source}-reader.md#adapter-specific-types)" in line)
    assert all(f"`{name}`" in row for name in declarations)


def test_documentation_staging_preserves_sources_and_versioned_assets(tmp_path):
    destination = tmp_path / "docs-source"
    original_readme = (ROOT / "README.md").read_bytes()
    prepare(ROOT, destination)
    assert (destination / MARKER).is_file()
    assert (ROOT / "README.md").read_bytes() == original_readme
    home = (destination / "README.md").read_text(encoding="utf-8")
    assert "[API reference](docs/API.md)" in home
    assert "[Benchmarks](docs/BENCHMARKS.md)" in home
    assert "[Roadmap](ROADMAP.md)" in home
    assert "[Platform matrix](docs/guide/INSTALL.md#tested-compatibility)" in home
    assert "[Coercion guide](docs/guide/COERCION.md)" in home
    assert "[Schema guide](docs/guide/SCHEMAS.md)" in home
    assert "(docs/guide/SCHEMAS.md#share-fields-with-inheritance)" in home
    assert "[Contributing](CONTRIBUTING.md)" in home
    assert "[Python records](docs/guide/ROWS.md)" in home
    assert "[Arrow validation](docs/guide/ARROW.md)" in home
    assert "[Memory, limits and diagnostics](docs/guide/RESOURCES.md)" in home
    assert "[Documentation](README.md)" in home
    assert "https://licanius.readthedocs.io/en/" not in home
    package_version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    version = documentation_version(ROOT)
    npm = json.loads((ROOT / "npm/licanius/package.json").read_text(encoding="utf-8"))
    if version != npm["version"]:
        # The release docs can be reviewed before the package versions advance.
        from packaging.version import Version

        assert Version(version) > Version(npm["version"])
        assert npm["version"] == package_version
        assert "**Publication pending.**" in (ROOT / f"docs/releases/{version}.md").read_text(encoding="utf-8")
    assert "[Node API](docs/NODE_API.md)" in home
    assert "[Start with Node.js](docs/guide/NODE.md)" in home
    versioned_docs = f"https://licanius.readthedocs.io/en/v{version}/"
    readme_links = re.findall(r"\]\((https://licanius\.readthedocs\.io/[^)\s]+)\)", original_readme.decode())
    assert readme_links and all(link.startswith(versioned_docs) for link in readme_links)
    assert f"[Release notes](docs/releases/{version}.md)" in home
    python_pin = package_version if version == npm["version"] else version
    assert f'"licanius=={python_pin}"' in home
    # The C6 measurements belong to the release that produced them.
    assert "[Known performance differences](docs/releases/0.14.0.md#known-performance-differences)" in home
    assert "[Python-list comparison](docs/benchmark-results/phase-0.14-columns-peers.md)" in home
    assert "[Optimized C6 results](docs/releases/0.14.0.md#rerun-after-the-columns-optimizations)" in home
    assert "[Reproduce the Python-list benchmark](benchmarks/README.md#phase-014-python-list-competitor-benchmarks)" in home
    assert "[Nested models and lists](docs/API.md#nested-models-and-lists)" in home
    assert "[JSON guide and limits](docs/guide/JSON.md)" in home
    assert "[Validate timestamps and decimals](docs/guide/ARROW.md#validate-timestamps-and-decimals)" in home
    assert "(docs/guide/DATASETS.md)" in home and "(docs/guide/PREDICATES.md)" in home
    assert "(docs/guide/SCHEMAS.md#text-binary-and-membership)" in home
    assert "[Support](SUPPORT.md)" in home
    frontmatter = json.loads(home.split("---", 2)[1])
    assert frontmatter["hide"] == ["navigation", "toc"]
    assert frontmatter["licanius_release"] == documentation_version(ROOT) == version
    node_notes = (destination / f"docs/releases/{version}.md").read_text(encoding="utf-8")
    assert f"npm install licanius@{version}" in node_notes
    assert "## Publication" in node_notes and "manifest.json" in node_notes
    # Check the next coordinated release before its package metadata advances.
    for release in {package_version, python_pin}:
        record = (destination / f"docs/releases/{release}.md").read_text(encoding="utf-8")
        publication = record.split("\n## Publication\n", 1)[1]
        github = "https://github.com/eddiethedean/licanius"
        assert "`manifest.json`" in publication and "`digests.sha256`" in publication
        assert f"{github}/releases/tag/v{release}" in publication
        for project in ("licanius", "licanius.api", "licanius.records", "licanius.columns", "licanius.json", "licanius.arrow"):
            assert f"https://pypi.org/project/{project}/{release}/#files" in publication
        if release in {"0.17.0", "0.18.0"}:
            assert f"{github}/blob/main/docs/releases/{release}.md#publication" in publication
            for asset in ("manifest.json", "npm-manifest.json", "digests.sha256", "public-files.sha256"):
                assert f"{github}/releases/download/v{release}/{asset}" in publication
            assert f"https://www.npmjs.com/package/licanius/v/{release}" in publication
            for crate in ("licanius-core", "licanius-engine", "licanius-pyo3"):
                assert f"https://crates.io/crates/{crate}/{release}" in publication
    assert home.index("## Install") < home.index('<a name="performance-and-memory-at-a-glance"></a>Benchmarks')
    # Earlier README anchors stay valid on the sections that replaced them.
    for heading, previous_slug in (
        ("Read a source", "quick-start"),
        ('<a name="flat-json"></a>One model, three formats', "arrow-tables"),
        ("More in the guides", "why-licanius"),
        ("Benchmarks", "performance-and-memory-at-a-glance"),
    ):
        assert f'## <a name="{previous_slug}"></a>{heading}' in home
    assert '<a name="documentation-and-contributing"></a>[Contributing](CONTRIBUTING.md)' in home
    assert home.count('<div class="lc-readme-duplicate" markdown data-search-exclude>') == 1
    assert "[Start with Arrow](docs/guide/QUICKSTART.md#arrow-tables)" in home
    assert "[Start with Python records](docs/guide/QUICKSTART.md#python-records)" in home
    assert home.index('<a name="quick-start"></a>') < home.index('<a name="arrow-tables"></a>')
    install = home.split("## Install", 1)[1].split("## ", 1)[0]
    assert "native Windows ARM64" in install
    assert "[Python records quickstart](docs/guide/QUICKSTART.md#python-records)" in install
    assert frontmatter["licanius_benchmark"] == homepage_benchmark(ROOT, version)
    assert (destination / "docs/assets/licanius.css").is_file()
    assert (destination / "docs/assets/licanius-mark.svg").is_file()
    assert "![Licanius sword logo](docs/assets/licanius-mark.png)" in home
    for asset in ("licanius-mark.png", "licanius-logo-dark.svg", "licanius-logo-light.svg",
                  "licanius-logo-dark.png", "licanius-logo-light.png"):
        assert (destination / "docs/assets" / asset).is_file()
    bench = (destination / "docs/BENCHMARKS.md").read_text(encoding="utf-8")
    assert "](benchmark-graphics/phase-0.5.0-variable-width.png)" in bench
    assert "](benchmark-graphics/phase-0.6.0-optimized-flat-json.png)" in bench
    for chart in ("phase-0.6.0-optimized-flat-json.png", "phase-0.5.0-variable-width.png", "phase-0.4.0-layout-latency.png",
                  "phase-0.4.0-managed-workspace.png", "phase-0.3.0-peer-comparison.png"):
        assert (destination / "docs/benchmark-graphics" / chart).is_file()
    for path in ("ROADMAP.md", "CHANGELOG.md", "docs/CONTRACT.md",
                 "docs/API.md", "docs/guide/SCHEMAS.md", "docs/guide/ARROW.md",
                 "docs/guide/ROWS.md", "docs/guide/COERCION.md", "docs/guide/RESOURCES.md",
                 "docs/benchmark-graphics/phase-0.2.0-branded-lines-explorer.html",
                 "docs/releases/0.2.0-final-peer-matrix.json",
                 "docs/releases/0.3.0.md", "docs/releases/0.3.0-macos-arm64.json",
                 "docs/releases/0.3.0-pre-tag-manifest.json",
                 "docs/releases/0.5.0.md", "docs/releases/phase-0.5-candidate.md",
                 "docs/releases/phase-0.5-candidate-macos-arm64.json.gz",
                 "docs/releases/phase-0.5-release-candidate-macos-arm64.json.gz",
                 "docs/releases/0.4.0.md", "docs/releases/phase-0.4-macos-arm64.json.gz",
                 "docs/releases/0.4.0-wheel-benchmarks-macos-arm64.json.gz",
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
    notices = "LICENSES/THIRD-PARTY-NOTICES.md"
    assert (destination / notices).read_text(encoding="utf-8") == (ROOT / notices).read_text(encoding="utf-8")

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


def test_homepage_benchmark_is_versioned_and_matches_the_release_record():
    benchmark = homepage_benchmark(ROOT, "0.6.0")
    assert benchmark["title"] == "0.6.0 flat JSON benchmark"
    assert benchmark["evidence"] == "docs/releases/0.6.0/#linux-x86-64-performance"
    assert "Ubuntu 24.04" in benchmark["context"] and "x86_64" in benchmark["context"]
    assert "1,000,000 prepared orders" in benchmark["context"]
    assert "counted 1,000 issues, and retained 100 details at cap 100" in benchmark["context"]
    assert [card["value"] for card in benchmark["cards"]] == [
        "86.992 ms", "552.791 ms", "1,497,292 bytes",
    ]
    assert homepage_benchmark(ROOT, "0.6.99") is None
    staged = homepage_metadata("# Documentation\n\nIntro.\n", "0.6.99", None)
    assert json.loads(staged.split("---", 2)[1])["licanius_benchmark"] is None


def test_homepage_predicate_benchmark_matches_candidate_evidence():
    benchmark = homepage_benchmark(ROOT, "0.10.0")
    assert benchmark["evidence"] == "docs/releases/0.10.0/#benchmark-evidence"
    assert "counted 244 findings, and retained 100 details" in benchmark["context"]
    assert [card["value"] for card in benchmark["cards"]] == ["276.725 ms", "91,048 bytes"]


def test_ordered_dataset_docs_match_measured_sweep():
    from statistics import median

    benchmark = homepage_benchmark(ROOT, "0.11.0")
    assert benchmark["evidence"] == "docs/releases/0.11.0/#benchmark-evidence"
    assert "counted 259 findings and retained the first 100" in benchmark["context"]
    selection = tomllib.loads((ROOT / "docs/site-benchmarks.toml").read_text(encoding="utf-8"))["0.11.0"]
    evidence = json.loads((ROOT / selection["record"]).read_text(encoding="utf-8"))
    assert evidence["artifact_version"] == "0.11.0"
    cases = evidence["cases"]
    primary = cases["ordered-100"]
    elapsed = f"{median(map(median, primary['times_ns'])) / 1e6:.3f} ms"
    workspace = f"{primary['managed_bytes']:,}"
    assert [card["value"] for card in benchmark["cards"]] == [elapsed, f"{workspace} bytes"]
    for filename in ("docs/BENCHMARKS.md", "docs/releases/0.11.0.md"):
        text = (ROOT / filename).read_text(encoding="utf-8")
        assert elapsed in text and workspace in text
    chart = (ROOT / "docs/benchmark-graphics/phase-0.11.0-workspace.svg").read_text(encoding="utf-8")
    for key in ("ordered-100000", "ordered-100", "ordered-5000000"):
        case = cases[key]
        assert f"{median(map(median, case['times_ns'])) / 1e6:.3f} ms" in chart
        assert f"{case['managed_bytes']:,} bytes" in chart


def test_reader_homepage_benchmark_matches_both_candidate_runs():
    import gzip

    record = ROOT / "docs/releases/0.13.0-pr150-linux-x86_64.json.gz"
    evidence = json.loads(gzip.decompress(record.read_bytes()))
    benchmark = homepage_benchmark(ROOT, "0.13.0")
    assert benchmark["evidence"] == "docs/releases/0.13.0/#linux-x86_64-benchmarks"
    assert len(evidence["replicates"]) == 2
    for route, card in zip(("records", "json", "arrow"), benchmark["cards"], strict=True):
        samples = [
            case["warm_medians_ns"]["candidate"] / 1e6
            for replicate in evidence["replicates"]
            for case in replicate["matched"]["cases"]
            if case["case"] == "sparse" and case["route"] == route
        ]
        assert card["value"] == f"{min(samples):.3f}–{max(samples):.3f} ms"


def test_homepage_code_example_is_executable(capsys):
    template = (ROOT / "docs_theme/main.html").read_text(encoding="utf-8")
    example = re.search(r"<pre><code>(.*?)</code></pre>", template, re.S)
    assert example is not None
    code = html.unescape(re.sub(r"<[^>]+>", "", example.group(1)))
    exec(compile(code, "documentation homepage example", "exec"), {})
    assert capsys.readouterr().out == "products[1].quantity\n"


@pytest.mark.parametrize("path", [
    "README.md",
    "docs/guide/QUICKSTART.md",
    "docs/guide/PREDICATES.md",
    "docs/guide/DATASETS.md",
    "docs/guide/PARQUET.md",
    "docs/guide/CSV_RECORDS.md",
    "docs/guide/SCHEMAS.md",
    "docs/guide/ARROW.md",
    "docs/guide/ROWS.md",
    "docs/guide/COERCION.md",
    "docs/guide/RESOURCES.md",
])
def test_user_guide_examples_work_in_isolation(path, capsys, monkeypatch):
    markdown = (ROOT / path).read_text(encoding="utf-8")
    examples = re.findall(
        r"```python\n(.*?)\n```(?:\n\n<!-- continue-example -->\n```python\n(.*?)\n```)?"
        r"(?:\n\nExpected output:?\n\n```text\n(.*?)\n```)?",
        markdown,
        re.S,
    )
    assert examples
    for index, (example, continuation, expected) in enumerate(examples, start=1):
        module = ModuleType(f"_licanius_docs_example_{index}")
        with monkeypatch.context() as context:
            context.setitem(sys.modules, module.__name__, module)
            exec(compile(example + "\n" + continuation, f"{path} example {index}", "exec"), vars(module))
        actual = capsys.readouterr().out.strip()
        if expected:
            assert actual == expected.strip()


def test_flat_json_guide():
    path = ROOT / "docs/guide/JSON.md"
    examples = re.findall(r"~~~python\n(.*?)\n~~~", path.read_text(encoding="utf-8"), re.S)
    assert len(examples) == 4
    namespace = {"__name__": "__main__"}
    for index, example in enumerate(examples, start=1):
        exec(compile(example, f"{path} example {index}", "exec"), namespace)


def test_dependency_free_docs(capsys):
    def run(path, content):
        main = {"__name__": "__main__"}
        examples = re.findall(r"^([`~]{3})python\n(.*?)^\1$", content, re.M | re.S)
        assert examples
        for _, example in examples:
            exec(compile(example, str(path), "exec"), main)

    quickstart = ROOT / "docs/guide/QUICKSTART.md"
    sections = re.split(r"^## ", quickstart.read_text(encoding="utf-8"), flags=re.M)
    for route in ("Python records", "Flat JSON"):
        section, = [section for section in sections if section.startswith(f"{route}\n")]
        run(quickstart, section)
        assert capsys.readouterr().out == "2 1 False\n1 lower_bound\n"

    for name in ("JSON", "MIGRATIONS", "PRODUCTION"):
        guide = ROOT / f"docs/guide/{name}.md"
        markdown = guide.read_text(encoding="utf-8")
        run(guide, re.sub(r"^### Declare Arrow-specific types\n.*?(?=^## )", "", markdown, flags=re.M | re.S))


def test_arrow_migration_example():
    guide = ROOT / "docs/guide/MIGRATIONS.md"
    markdown = guide.read_text(encoding="utf-8")
    section = markdown.split("### Declare Arrow-specific types\n", 1)[1].split("\n## ", 1)[0]
    example, = re.findall(r"```python\n(.*?)\n```", section, re.S)
    exec(compile(example, str(guide), "exec"), {"__name__": "__main__"})


def test_polars_producer_example():
    pytest.importorskip("polars")
    guide = ROOT / "docs/guide/ARROW.md"
    section = guide.read_text(encoding="utf-8").split("## Validate a Polars DataFrame", 1)[1]
    example, = re.findall(r"~~~python\n(.*?)\n~~~", section, re.S)
    exec(compile(example, str(guide), "exec"), {"__name__": "__main__"})


def test_api_reference_examples():
    reference = (ROOT / "docs/API.md").read_text(encoding="utf-8")
    setup, *examples = re.findall(r"```python\n(.*?)\n```", reference, re.S)
    assert examples
    for index, example in enumerate(examples, start=1):
        namespace = {"__name__": "__main__"}
        exec(compile(setup, "Python API example setup", "exec"), namespace)
        exec(compile(example, f"Python API reference example {index}", "exec"), namespace)


def test_benchmark_guide_releases_reports_between_samples(monkeypatch, capsys):
    import licanius_api

    path = ROOT / "docs/guide/BENCHMARK_PIPELINE.md"
    example, _ = re.findall(r"```python\n(.*?)\n```", path.read_text(encoding="utf-8"), re.S)
    validate = licanius_api.arrow.Reader.validate
    previous_report = None

    class TrackedReport:
        def __init__(self, report):
            self.report = report

        def __getattr__(self, name):
            return getattr(self.report, name)

    def track_report(reader, *args, **options):
        nonlocal previous_report
        assert previous_report is None or previous_report() is None
        report = TrackedReport(validate(reader, *args, **options))
        previous_report = weakref.ref(report)
        return report

    monkeypatch.setattr(licanius_api.arrow.Reader, "validate", track_report)
    monkeypatch.setattr(sys, "argv", ["benchmark_arrow.py"])
    exec(compile(example, str(path), "exec"), {"__name__": "__main__"})
    result = json.loads(capsys.readouterr().out)
    assert len(result["validation_ns"]) == 5
    assert result["managed_bytes"] > 0 and result["effective_workers"] == 1


@pytest.mark.parametrize(("csv_text", "message"), [
    ("percent,percent,active\n999,25,true\n", "CSV header"),
    ("unexpected\n", "CSV header"),
    ("", "CSV header"),
    ("percent,active\n25,true\n40\n", "record ending at line 3"),
    ("percent,active\n25,true,false\n", "record ending at line 2"),
])
def test_csv_recipe_rejects_malformed_input(csv_text, message):

    class Reading(lc.ValidationModel):
        percent: lc.UInt8
        active: bool | None

    guide = ROOT / "docs/guide/CSV_RECORDS.md"
    example = guide.read_text(encoding="utf-8").split("```python\n", 1)[1].split("```", 1)[0]
    recipe = {"__name__": "__main__"}
    exec(compile(example, str(guide), "exec"), recipe)
    records = recipe["csv_records"](StringIO(csv_text), ("percent", "active"))
    with pytest.raises(lc.ProducerError) as error:
        lc.records.read(records).validate(Reading.compile(), coerce=True)
    cause = error.value.__cause__
    assert isinstance(cause, ValueError)
    assert message in str(cause)


def test_reference_documents_all_public_names_and_report_fields():
    from dataclasses import fields

    import licanius
    import licanius_api

    reference = (ROOT / "docs/API.md").read_text(encoding="utf-8")
    for name in licanius_api.__all__:
        assert name in reference, f"Public name missing from API reference: {name}"
    diagnostic_reference = reference.split("## Diagnostic codes\n", 1)[1].split("\n## ", 1)[0]
    for code in licanius.DiagnosticCode:
        assert f"`{code.value}`" in diagnostic_reference, f"Undocumented diagnostic code: {code.value}"
    for cls in (licanius.WorkspaceEstimate, licanius.FailureCount, licanius.ExecutionStats,
                licanius.WorkspaceUsage):
        for field in fields(cls):
            assert f"`{field.name}:" in reference, f"Missing field: {cls.__name__}.{field.name}"
    for cls in (licanius.ValidationReport, licanius.ValidationIssue):
        for name in cls.__slots__:
            if not name.startswith("_"):
                assert f"`{name}:" in reference, f"Missing field: {cls.__name__}.{name}"
    for name, owner in (("validate", "reader"), ("normalize", "reader"), ("check_support", "reader"),
                        ("estimate_workspace", "reader"), ("check_schema", "arrow_reader")):
        method = getattr(licanius.arrow.Reader, name)
        assert f"### {name}\n" in reference
        section = reference.split(f"### {name}\n", 1)[1].split("\n##", 1)[0]
        blocks = re.findall(r"```text\n(.*?)```", section, re.S)
        assert len(blocks) == 1, name
        block = blocks[0].strip()
        assert block.startswith(f"{owner}.{name}("), name
        signature = block.removeprefix(f"{owner}.").rsplit(" -> ", 1)[0]
        declared = vars(licanius).copy()
        exec(compile(f"def {signature}:\n    pass", f"API signature for {name}", "exec"), declared)
        documented = inspect.signature(declared[name])
        installed = inspect.signature(method)
        public_parameters = [
            parameter.replace(annotation=inspect.Parameter.empty)
            for parameter in installed.parameters.values() if parameter.name != "self"
        ]
        assert tuple(documented.parameters.values()) == tuple(public_parameters), name


@pytest.mark.parametrize("version", ["0.16.0", "0.17.0", "0.18.0"])
def test_release_navigation(version):
    release = ROOT / f"docs/releases/{version}.md"
    assert "## Publication" in release.read_text(encoding="utf-8")
    assert f"docs/releases/{version}.md" in (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    for path, target in (
        ("docs/releases/index.md", f"{version}.md#publication"),
        ("docs/guide/COMPATIBILITY.md", f"../releases/{version}.md#publication"),
    ):
        assert f"]({target})" in (ROOT / path).read_text(encoding="utf-8")
    quickstart = (ROOT / "docs/guide/QUICKSTART.md").read_text(encoding="utf-8")
    anchor = version.replace(".", "")
    assert f"# Start with Licanius {version}" in quickstart or f'name="start-with-licanius-{anchor}"' in quickstart
