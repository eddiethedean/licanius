import re
from pathlib import Path


def test_readme_python_examples(capsys):
    readme = Path(__file__).resolve().parents[1] / "README.md"
    examples = re.findall(r"```python\n(.*?)\n```", readme.read_text(encoding="utf-8"), re.S)
    assert len(examples) == 2

    # Each quickstart works independently, including the Python-only budget
    # and explicit coercion example.
    for number, expected in enumerate(("lower_bound", "2")):
        namespace = {"__name__": "__main__"}
        exec(compile(examples[number], f"README.md example {number + 1}", "exec"), namespace)
        assert capsys.readouterr().out.strip() == expected
        assert ("pa" in namespace) == (number == 1)


def test_readme_badges_and_hosted_guide_links():
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    badges = re.findall(r"\[!\[([^\]]+)\]\((https://[^)]+)\)\]\((https://[^)]+)\)", readme)
    assert {name for name, _, _ in badges} == {
        "PyPI version", "Documentation status", "CI status", "Python 3.11+",
        "Native Rust", "MIT license",
    }
    assert "https://licanius.readthedocs.io/en/latest/docs/BENCHMARKS/" in readme
    assert "https://licanius.readthedocs.io/en/latest/docs/API/" in readme
    assert "https://licanius.readthedocs.io/en/latest/docs/guide/RESOURCES/" in readme


def test_readme_benchmark_claims_match_versioned_evidence():
    import json
    import statistics

    root = Path(__file__).resolve().parents[1]
    readme = (root / "README.md").read_text(encoding="utf-8")
    benchmarks = (root / "docs/BENCHMARKS.md").read_text(encoding="utf-8")
    evidence = json.loads((root / "docs/releases/0.2.0-final-peer-matrix.json").read_text(encoding="utf-8"))

    def timing(case, engine):
        return statistics.median(
            r["median_ns"] for r in evidence["timing_runs"]
            if r["scenario"] == case and r["engine"] == engine
        ) / 1e6

    def rss(case, engine):
        records = [r for r in evidence["rss_runs"] if r["scenario"] == case and r["engine"] == engine]
        assert len(records) == 1
        return records[0]["rss_external_delta_bytes"] / 2**20

    arrow_engines = ("licanius_01", "licanius_02", "pyarrow", "polars")
    for label, case in (
        ("100K valid rows", "A-100K-valid"), ("1M valid rows", "A-1M-valid"),
        ("1M invalid rows (3M failed cells)", "A-1M-invalid"), ("5M valid rows", "A-5M-valid")
    ):
        cells = [f"{timing(case, engine):.3f} ms" for engine in arrow_engines]
        cells[1] = f"**{cells[1]}**"
        assert "| " + " | ".join((label, *cells)) + " |" in benchmarks

    row_engines = (
        ("Licanius: bounded report", "licanius_rows"),
        ("Pydantic: per-row model discard", "pydantic_discard"),
        ("Pydantic: retained model list", "pydantic_batch"),
        ("msgspec: per-row Struct discard", "msgspec_discard"),
        ("msgspec: retained Struct list", "msgspec_batch"),
    )
    for label, engine in row_engines:
        cells = [label]
        for size in ("100K", "500K"):
            case = f"R-{size}-valid"
            elapsed = f"{timing(case, engine):.3f} ms"
            cells.extend([f"**{elapsed}**" if engine == "licanius_rows" else elapsed,
                          f"{rss(case, engine):.3f} MiB"])
        assert "| " + " | ".join(cells) + " |" in benchmarks

    for size in ("100K", "500K"):
        for rate in (0, 10, 100):
            case = f"C-{size}-{rate}"
            engines = ("licanius_report", "licanius_output", "pydantic_report",
                       "pydantic_output", "msgspec_report", "msgspec_output")
            cells = [f"{size} / {rate}%", *(f"{timing(case, e):.3f} ms" for e in engines)]
            assert "| " + " | ".join(cells) + " |" in benchmarks

    for engine in ("licanius_rows", "pydantic_batch", "msgspec_batch"):
        assert f"{timing('R-100K-valid', engine):.3f} ms" in readme
        assert f"{rss('R-100K-valid', engine):.3f} MiB" in readme

    for engine in ("pyarrow", "polars"):
        ratio = timing("A-5M-valid", engine) / timing("A-5M-valid", "licanius_02")
        assert f"**{ratio:.1f}× faster" in readme

    prefix = "https://raw.githubusercontent.com/eddiethedean/licanius/"
    images = re.findall(r"!\[([^\]]+)\]\(" + re.escape(prefix) + r"([0-9a-f]{40})/([^\)]+)\)", readme)
    assert len(images) == 2
    for alt, sha, asset in images:
        assert alt and len(sha) == 40 and asset.startswith("docs/benchmark-graphics/phase-0.2.0-branded-lines-")
        png = root / asset
        assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        assert png.with_suffix(".svg").is_file()

    # The complete guide retains all five charts even though the README
    # highlights only the two Arrow charts.
    guide_charts = re.findall(r"!\[([^\]]+)\]\((benchmark-graphics/[^)]+\.png)\)", benchmarks)
    assert len(guide_charts) == 5
    for alt, asset in guide_charts:
        assert alt
        path = root / "docs" / asset
        assert path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        assert path.with_suffix(".svg").is_file()

    coercion_svg = (root / "docs/benchmark-graphics/phase-0.2.0-branded-lines-coercion-memory.svg").read_text(encoding="utf-8")
    values = {
        r["engine"]: r["managed_bytes"] for r in evidence["timing_runs"]
        if r["scenario"] == "C-100K-0" and r["engine"] in ("licanius_report", "licanius_output")
    }
    for value in values.values():
        assert f"{value:,} B" in coercion_svg

def test_interactive_chart_values_cover_every_measured_peer_case():
    import json
    import statistics

    root = Path(__file__).resolve().parents[1]
    raw = json.loads((root / "docs/releases/0.2.0-final-peer-matrix.json").read_text(encoding="utf-8"))
    explorer = (root / "docs/benchmark-graphics/phase-0.2.0-branded-lines-explorer.html").read_text(encoding="utf-8")
    payload = re.search(r'<script type="application/json" id="chart-data">(.*?)</script>', explorer, re.S)
    assert payload is not None
    points = json.loads(payload.group(1))
    assert len(points) == 25
    assert len({p["id"] for p in points}) == len(points)
    expected = {}
    for case, engine in {(r["scenario"], r["engine"]) for r in raw["timing_runs"]}:
        records = [r for r in raw["timing_runs"] if (r["scenario"], r["engine"]) == (case, engine)]
        expected["ms", case, engine] = statistics.median(r["median_ns"] for r in records) / 1e6
        if engine == "licanius_02" and case in ("A-100K-valid", "A-1M-valid", "A-5M-valid"):
            expected["B", case, engine] = records[0]["managed_bytes"]
    for r in raw["rss_runs"]:
        expected["MiB", r["scenario"], r["engine"]] = r["rss_external_delta_bytes"] / 2**20
    actual = {}
    for point in points:
        assert f'data-hover-id="{point["id"]}"' in explorer
        for entry in point["entries"]:
            key = point["metric"], entry["scenario"], entry["engine"]
            assert key not in actual
            actual[key] = entry["value"]
    assert actual == expected
    assert len(actual) == 123
    assert '<script src=' not in explorer


def test_branded_benchmark_charts_expose_measured_highlights_and_controls():
    import json
    import statistics
    import xml.etree.ElementTree as ET

    root = Path(__file__).resolve().parents[1]
    graphics = root / "docs/benchmark-graphics"
    evidence = json.loads((root / "docs/releases/0.2.0-final-peer-matrix.json").read_text())
    arrow = [r for r in evidence["timing_runs"] if r["scenario"] == "A-5M-valid"]
    timing = lambda engine: statistics.median(r["median_ns"] for r in arrow if r["engine"] == engine) / 1e6
    runtime = (graphics / "phase-0.2.0-branded-lines-arrow-runtime.svg").read_text()
    assert f"{timing('licanius_02'):.3f} ms" in runtime
    for engine in ("pyarrow", "polars"):
        assert f"{timing(engine) / timing('licanius_02'):.1f}×" in runtime
    memory = (graphics / "phase-0.2.0-branded-lines-arrow-memory.svg").read_text()
    managed = {r["managed_bytes"] for r in arrow if r["engine"] == "licanius_02"}
    assert len(managed) == 1 and f"{managed.pop():,} B" in memory
    rss = next(r for r in evidence["rss_runs"] if r["scenario"] == "A-5M-valid" and r["engine"] == "licanius_02")
    assert f"{rss['rss_external_delta_bytes'] / 2**20:.3f} MiB" in memory
    charts = list(graphics.glob("phase-0.2.0-branded-lines-*.svg"))
    assert len(charts) == 5
    ids = set()
    for chart in charts:
        nodes = list(ET.parse(chart).iter())
        assert any("data-engine" in node.attrib for node in nodes)
        for node in nodes:
            if "id" in node.attrib:
                assert node.attrib["id"] not in ids
                ids.add(node.attrib["id"])
    explorer = (graphics / "phase-0.2.0-branded-lines-explorer.html").read_text()
    assert "Licanius 0.2.0" in runtime
    assert "candidate" not in runtime.lower()
    assert "candidate" not in memory.lower()
    assert "candidate" not in explorer.lower()
    for family in ("all", "licanius", "arrow-peers", "pydantic", "msgspec"):
        assert f'data-focus="{family}"' in explorer
    assert explorer.count('data-export="') == 5
    assert explorer.count("<details>") == 5
