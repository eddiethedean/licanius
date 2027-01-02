import re
import tomllib
from pathlib import Path

import pytest

from scripts.prepare_docs import documentation_version


def documented_python_version(root):
    """Keep Python pins on their own release for npm-only updates."""
    import json

    site = documentation_version(root)
    npm = json.loads((root / "npm/licanius/package.json").read_text(encoding="utf-8"))
    if site != npm["version"]:
        # The documentation staging test checks that this is a pending coordinated release.
        return site
    return tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def test_readme_python_examples(capsys):
    readme = Path(__file__).resolve().parents[1] / "README.md"
    examples = re.findall(r"```python\n(.*?)\n```", readme.read_text(encoding="utf-8"), re.S)
    expected = (
        ("3 1", False),  # Native CSV filter
        ("1 type_mismatch\n[{'order_id': 1, 'quantity': 2}, {'order_id': 2, 'quantity': 3}]", False),  # Readers
        ("1 1 quantity", False),  # Custom records reader
        (
            "\n".join(
                [
                    "invalid 3 3 True",
                    "0 quantity lower_bound Value must be at least 1.",
                    "1 order_id type_mismatch Value has the wrong type.",
                    "order_id type_mismatch 1",
                    "quantity lower_bound 2",
                    "True",
                ]
            ),
            False,
        ),  # Reports
        ("\n".join(["products[1].quantity lower_bound"] * 3), True),  # Nested records, JSON and Arrow
        ("2 1 ('qty', 1)", True),  # Dictionary of lists
        ("[9007199254740993]", True),  # UTF-8 view to UInt64
    )
    for number, (example, (output, uses_arrow)) in enumerate(zip(examples, expected, strict=True), start=1):
        namespace = {"__name__": "__main__"}
        exec(compile(example, f"README.md example {number}", "exec"), namespace)
        assert capsys.readouterr().out.strip() == output
        assert ("pa" in namespace) == uses_arrow


def test_python_package_readme_examples(capsys):
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["readme"] == "python/README.md"
    readme = root / project["readme"]
    examples = re.findall(r"```python\n(.*?)\n```", readme.read_text(encoding="utf-8"), re.S)
    namespace = {"__name__": "__main__"}
    for example in examples:
        exec(compile(example, str(readme), "exec"), namespace)
    assert capsys.readouterr().out.splitlines() == [
        "1 quantity type_mismatch",
        "{'order_id': 102, 'quantity': 3}",
        "2 1 True",
        "quantity lower_bound 2",
    ]


@pytest.mark.parametrize("adapter", ("records", "columns", "json", "arrow", "csv"))
def test_adapter_readme_example(adapter, tmp_path):
    root = Path(__file__).resolve().parents[1]
    readme = root / "crates" / f"licanius-{adapter}" / "README.md"
    examples = re.findall(r"```python\n(.*?)\n```", readme.read_text(encoding="utf-8"), re.S)
    assert examples
    namespace = {"__name__": "__main__"}
    for number, example in enumerate(examples, start=1):
        exec(compile(example, f"{readme} example {number}", "exec"), namespace)

    if adapter == "csv":
        # The standalone install runs this test without the facade or other adapters.
        home = (root / "README.md").read_text(encoding="utf-8")
        section = home.split('name="filter-a-csv-file"', 1)[1].split("\n## ", 1)[0]
        example, = re.findall(r"```python\n(.*?)\n```", section, re.S)
        exec(compile(example, "README.md CSV example", "exec"), {"__name__": "__main__"})

        source = tmp_path / "orders.csv"
        destination = tmp_path / "accepted.csv"
        source.write_bytes(namespace["data"])
        assert namespace["filter_orders"](source, destination) == 2
        assert destination.read_bytes() == namespace["accepted"]

        # A malformed final record must leave the previous export intact.
        source.write_bytes(namespace["data"] + b'\r\n5,2,100\r\n6,"unfinished')
        with pytest.raises(namespace["lc"].CsvDocumentError):
            namespace["filter_orders"](source, destination)
        assert destination.read_bytes() == namespace["accepted"]


def test_csv_benchmark_overview_matches_reference_host_samples():
    import gzip
    import json
    from statistics import median
    from xml.etree import ElementTree

    docs = Path(__file__).resolve().parents[1] / "docs"
    with gzip.open(docs / "benchmark-results/phase-0.21-reference.json.gz", "rt") as source:
        evidence = json.load(source)
    overview = (docs / "BENCHMARKS.md").read_text(encoding="utf-8").split("## CSV validation and filtering\n")[1]
    overview = overview.split("\n## ", 1)[0]
    python = evidence["python"]["raw"]
    node = evidence["node"]["raw"]
    cases = ["validate-plain-valid", "validate-quoted-sparse", "normalize-plain-valid", "normalize-quoted-valid"]

    def python_samples(case):
        return [row for i in range(3) for row in python[f"{case}-{i}"]["samples"]]

    for language, workflows in (("python", cases), ("node", [*cases, "filter-stride-1009", "filter-stride-2"])):
        for case in workflows:
            if language == "python":
                pairs = [(r["native"], r["records"]) for r in python_samples(case)]
            else:
                pairs = [
                    (r["native"]["time"], r["control"]["time"])
                    for run in node[case]["timings"] for r in run["samples"]
                ]
            assert len(pairs) == 15
            native, control = map(median, zip(*pairs))
            ratio = median(b / a for a, b in pairs)
            assert f"| {native:.3f} | {control:.3f} | {ratio:.2f}× |" in overview
            assert evidence["primary"][f"{language}-{case}"]["observed"] == ratio

    chart = ElementTree.parse(docs / "benchmark-graphics/phase-021-pandas.svg")
    labels = [n.text for n in chart.findall(".//{*}text[@class='measurement']")]
    expected = []
    for case in ("pandas-stride-1009", "pandas-stride-2"):
        samples = python_samples(case)
        assert len(samples) == 15
        ratio = median(r["native"] / r["arrow"] for r in samples)
        memory = python[f"rss-{case}"]
        assert len(memory) == 3
        peaks = {m: median(r[m]["sampled_peak_bytes"] for r in memory) for m in ("native", "arrow")}
        for method, peak in peaks.items():
            expected.extend([f"{1000 * median(r[method] for r in samples):.0f}", f"{peak / 2**20:.1f}"])
        assert f"**{ratio:.3f}**" in overview
        assert f"**{1 - peaks['native'] / peaks['arrow']:.1%}**" in overview
    assert labels == expected


def test_python_reader_comparison_matches_installed_wheel_samples():
    import gzip
    import json
    from statistics import median
    from xml.etree import ElementTree

    root = Path(__file__).resolve().parents[1]
    docs = root / "docs"
    with gzip.open(docs / "benchmark-results/phase-0.15-python-readers-macos-arm64.json.gz", "rt") as source:
        evidence = json.load(source)
    baseline = json.loads((docs / "releases/0.14.0-release-manifest.json").read_text(encoding="utf-8"))
    for wheel, digest in evidence["builds"]["0.14.0"]["wheels"].items():
        assert digest == baseline["files"][wheel]["sha256"]

    overview = (docs / "BENCHMARKS.md").read_text(encoding="utf-8")
    readme = (root / "README.md").read_text(encoding="utf-8")
    chart = ElementTree.parse(docs / "benchmark-graphics/phase-0.15-python-readers.svg")
    labels = [node.text for node in chart.findall(".//{*}text") if node.text.endswith(" ms")]
    expected_labels = []
    for route in ("records", "json"):
        for shape in ("valid", "sparse", "dense", "ascii", "distinct", "unicode", "array"):
            case = f"500000/{route}/{shape}"
            times = []
            for version in ("0.14.0", "0.15.0"):
                samples = [run["cases"][case]["samples_ns"] for run in evidence["runs"] if run["version"] == version]
                assert len(samples) == 3 and all(len(group) == 9 for group in samples)
                times.append(median(map(median, samples)) / 1e6)
            before, after = times
            assert f"{before:.3f} → {after:.3f}" in overview
            if shape == "sparse" or (route == "json" and shape == "unicode"):
                expected_labels.extend(f"{value:.3f} ms" for value in times)
                assert f"{abs(after / before - 1):.1%}" in readme
    assert labels == expected_labels


def test_node_benchmark_overview_matches_archived_process_medians():
    import gzip
    import json
    from statistics import median
    from xml.etree import ElementTree

    docs = Path(__file__).resolve().parents[1] / "docs"
    overview = (docs / "BENCHMARKS.md").read_text(encoding="utf-8")

    def timings(study, case, route, engines):
        path = docs / f"benchmark-results/phase-0.15-node-{study}-macos-arm64.json.gz"
        with gzip.open(path, "rt", encoding="utf-8") as source:
            evidence = json.load(source)
        values = []
        for engine in engines:
            samples = [
                median(run["timings_ns"]) for run in evidence["runs"]
                if run["case"] == case and run["route"] == route and run["engine"] == engine
            ]
            assert len(samples) == evidence["configuration"]["processes"]
            values.append(median(samples) / 1e6)
        return values

    peers = ["ajv", "typia", "zod"]
    for study, label in [("four-unicode", "Matched"), ("four-original", "Original peer rules")]:
        values = timings(
            study, "strings:100000:valid:100", "records", ["node-licanius-rows", "node-licanius-trusted", *peers],
        )
        assert f"| {label} | " + " | ".join(f"{value:.3f}" for value in values) + " |" in overview

    values = timings("records-optimized", "rows:1000000:sparse:100", "json", ["node-licanius-rows", *peers])
    chart = ElementTree.parse(docs / "benchmark-graphics/phase-0.15-json.svg")
    labels = [node.text for node in chart.findall(".//{*}text") if node.text.endswith(" ms")]
    assert labels == [f"{value:.2f} ms" for value in values]


def test_arrow_text_benchmark_matches_qualification_evidence():
    import gzip
    import json

    root = Path(__file__).resolve().parents[1]
    benchmarks = (root / "docs/BENCHMARKS.md").read_text(encoding="utf-8")
    config = tomllib.loads((root / "docs/site-benchmarks.toml").read_text(encoding="utf-8"))
    with gzip.open(root / config["0.9.0"]["record"], "rt") as handle:
        evidence = json.load(handle)
    report = "report-1000000-utf8-sparse-unique-1"
    output = "output-1000000-utf8-valid-unique-1"
    for key in (report, output):
        milliseconds = evidence["metrics"][key]["median_ns"] / 1e6
        assert f"**{milliseconds:.3f} ms**" in benchmarks
    capacity, = {trial[report]["managed_bytes"] for trial in evidence["trials"]}
    assert f"**{capacity:,} managed bytes**" in benchmarks


def test_nested_json_candidate_evidence():
    import gzip
    import json

    root = Path(__file__).resolve().parents[1]
    config = tomllib.loads((root / "docs/site-benchmarks.toml").read_text(encoding="utf-8"))
    evidence_path = root / config["0.7.0"]["record"]
    with gzip.open(evidence_path, "rt") as handle:
        evidence = json.load(handle)
    sessions = [evidence[f"peer-{index}"] for index in (0, 1)]
    primary = [
        next(case for case in session["cases"] if case["workload"] == "json_scan" and case["rows"] == 500_000)
        for session in sessions
    ]
    repeated = [
        next(case for case in session["cases"] if case["workload"] == "json_output" and case["variant"] == "valid")
        for session in sessions
    ]
    runs = [run for case in primary for run in case["runs"]["candidate/native_json"]]
    assert {(run["findings"], len(run["retained_findings"])) for run in runs} == {(500, 100)}
    cases = evidence["workspace"]["cases"]
    compact = [case for case in cases if case["workload"] == "compact"]
    assert {case["rows"] for case in compact} == {100_000, 1_000_000, 5_000_000}
    capacity, = {run["managed_bytes"] for case in compact for run in case["runs"]["candidate/native_json"]}
    reference = evidence["published_flat_reference"]["results"]["published"]["managed_bytes"]
    assert capacity <= reference
    default_output = {run["managed_bytes"] for case in repeated for run in case["runs"]["candidate/native_json"]}
    cache_case, = evidence["cache-opt-in"]["cases"]
    assert cache_case["fixture"] == repeated[0]["fixture"] == repeated[1]["fixture"]
    assert evidence["cache-opt-in"]["candidate"] == sessions[0]["candidate"]
    cache_runs = cache_case["runs"]["candidate/native_json"]
    assert all(run["large_string_cache"] and run["output_rows"] == 10_000 for run in cache_runs)
    expanded_output = {run["managed_bytes"] for run in cache_runs}
    assert max(default_output) <= reference < min(expanded_output)


def test_candidate_evidence_matches_ci_manifest_and_primary_oracle():
    import gzip
    import hashlib
    import json

    releases = Path(__file__).resolve().parents[1] / "docs/releases"
    raw = (releases / "0.7.0-macos-arm64.json.gz").read_bytes()
    assert hashlib.sha256(raw).hexdigest() in (releases / "0.7.0.md").read_text(encoding="utf-8")
    evidence = json.loads(gzip.decompress(raw))
    manifest = json.loads((releases / "0.7.0-ci-manifest.json").read_bytes())
    wheel = evidence["peer-1"]["candidate"]
    assert manifest["version"] == "0.7.0" and len(manifest["files"]) == 9
    assert manifest["commit"] == wheel["source_revision"]
    assert manifest["files"][wheel["filename"]] == wheel["sha256"]
    expected = [[row, ["products", 9, "quantity"], "lower_bound"] for row in range(999, 100_000, 1_000)]
    for key in ("peer-0", "peer-1"):
        session = evidence[key]
        assert session["complete"]
        primary, = (case for case in session["cases"]
                    if case["workload"] == "json_scan" and case["rows"] == 500_000)
        for route in ("candidate/native_json", "candidate/decoded_rows"):
            runs = primary["runs"][route]
            assert len(runs) == 3
            for run in runs:
                assert len(run["samples_ns"]) == 5
                assert run["findings"] == 500 and run["retained_findings"] == expected


def test_readme_badges_and_hosted_guide_links():
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    readme = (root / "README.md").read_text(encoding="utf-8")
    docs_version = documentation_version(root)
    docs_url = f"https://licanius.readthedocs.io/en/v{docs_version}/"
    from packaging.version import Version

    candidate = Version(project["version"])
    package_docs_url = docs_url if candidate.is_devrelease else f"https://licanius.readthedocs.io/en/v{candidate}/"
    assert project["urls"]["Documentation"] == package_docs_url
    assert project["urls"]["Changelog"] == package_docs_url + "CHANGELOG/"
    assert (root / f"docs/releases/{docs_version}.md").is_file()
    intro = readme.partition("\n## ")[0]
    badges = re.findall(r"\[!\[([^\]]+)\]\((https://[^)]+)\)\]\((https://[^)]+)\)", intro)
    assert {name for name, _, _ in badges} == {
        "PyPI version", "npm version", "Documentation status", "CI status", "MIT license",
    }
    assert next(url for name, _, url in badges if name == "npm version") == "https://www.npmjs.com/package/licanius"
    assert f"[Documentation]({docs_url})" in intro
    assert next(url for name, _, url in badges if name == "Documentation status") == docs_url
    assert next(image for name, image, _ in badges if name == "Documentation status").endswith(
        f"?version=v{docs_version}"
    )
    for path in ("docs/BENCHMARKS/", "docs/API/", "docs/guide/RESOURCES/"):
        assert docs_url + path in readme
    for link in re.findall(r"\]\((https://licanius\.readthedocs\.io/[^)\s]+)\)", readme):
        assert link.startswith(docs_url)
    assert not re.search(r"\]\((?:\./)?docs/", readme)


@pytest.mark.parametrize("path, project", [
    ("README.md", "licanius"),
    ("python/README.md", "licanius"),
    ("api/README.md", "licanius.api"),
    *((f"crates/licanius-{adapter}/README.md", f"licanius.{adapter}")
      for adapter in ("records", "columns", "json", "arrow", "csv")),
])
def test_public_readme_install_uses_package_index(path, project):
    root = Path(__file__).resolve().parents[1]
    version = documented_python_version(root)
    readme = (root / path).read_text(encoding="utf-8")
    command, = re.findall(r"^python -m pip install .+$", readme, re.MULTILINE)
    assert "--no-index" not in command and "--find-links" not in command
    assert f'"{project}=={version}"' in command


def test_install_pins_match_documented_release():
    root = Path(__file__).resolve().parents[1]
    version = documentation_version(root)
    for path in ("README.md", "npm/licanius/README.md", "docs/guide/INSTALL.md", "docs/guide/NODE.md"):
        content = (root / path).read_text(encoding="utf-8")
        assert re.findall(r"^npm install licanius@([\d.]+)$", content, re.M) == [version]
        assert "npm install ./" not in content
    version = documented_python_version(root)
    for path in ("README.md", "python/README.md", "docs/guide/INSTALL.md"):
        content = (root / path).read_text(encoding="utf-8")
        assert set(re.findall(r'"licanius==([0-9]+(?:\.[0-9]+)+)"', content)) == {version}
        assert re.search(
            rf'python -m pip install [^\n]*--only-binary=:all: "licanius=={re.escape(version)}"', content,
        )
    package_readme = (root / "python/README.md").read_text(encoding="utf-8")
    pins = re.findall(r"licanius\[([\w,.-]+)\]==([\w.+-]+)", package_readme)
    assert set(pins) == {(extras, version) for extras in ("json", "arrow", "csv", "arrow,json,csv")}
    rust = (root / "docs/guide/RUST.md").read_text(encoding="utf-8")
    assert f'licanius-core = "={version}"' in rust
    assert f"https://docs.rs/licanius-core/{version}/" in rust
    assert f"/blob/v{version}/crates/licanius-core/examples/validate_batch.rs" in rust


def test_offline_install_includes_the_conditional_backport():
    import shlex

    from packaging.requirements import Requirement

    root = Path(__file__).resolve().parents[1]
    guide = (root / "docs/guide/INSTALL.md").read_text(encoding="utf-8")
    project = tomllib.loads((root / "api/pyproject.toml").read_text(encoding="utf-8"))
    dependency, = map(Requirement, project["project"]["dependencies"])
    download, = (line for line in guide.splitlines() if line.startswith("python -m pip download"))
    download_args = shlex.split(download)
    assert download_args[download_args.index("--dest") + 1] == "wheelhouse"
    pinned = Requirement(download_args[-1])
    line, = (line for line in guide.splitlines() if line.startswith("typing_extensions=="))
    requirement, digest = line.split(" --hash=sha256:")
    assert Requirement(requirement) == pinned
    assert digest == "<verified-typing-extensions-digest>"
    assert pinned.name == dependency.name and pinned.marker == dependency.marker
    assert str(pinned.specifier).startswith("==")
    assert dependency.specifier.contains(str(pinned.specifier)[2:])


def test_readme_benchmark_claims_match_versioned_evidence():
    import gzip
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

    release = json.loads((root / "docs/releases/0.3.0-macos-arm64.json").read_text(encoding="utf-8"))
    runs = {
        (r["scenario"], r["engine"], r["fresh_process_index"]): r
        for r in release["timing_runs"]
    }
    primary = "arrow:5000000:valid:100"
    rounds = range(release["configuration"]["processes"])

    def samples(scenario, engine):
        return [runs[scenario, engine, i]["median_ns"] for i in rounds]

    release_notes = (root / "docs/releases/0.3.0.md").read_text(encoding="utf-8")
    for baseline, current in (("pyarrow", "candidate-1"), ("published", "candidate-4")):
        ratio = statistics.median(a / b for a, b in zip(samples(primary, baseline), samples(primary, current)))
        assert f"**{ratio:.2f}×**" in release_notes

    for engine in ("polars-1", "candidate-1-frame"):
        assert f"{statistics.median(samples(primary, engine)) / 1e6:.3f} ms" in release_notes

    peer_runs = json.loads((root / "docs/releases/0.3.0-arrow-peer-workers.json").read_text(encoding="utf-8"))["runs"]

    def peer_ms(engine, pattern, workers):
        return statistics.median(
            statistics.median(r["wall_ns"]) for r in peer_runs
            if (r["engine"], r["pattern"], r["workers"]) == (engine, pattern, workers)
        ) / 1e6

    for label, engine in (
        ("Licanius 0.3.0", "licanius-direct"),
        ("Pandera 0.36.0 with Polars, whole table", "pandera-polars"),
        ("Pandera 0.36.0 with Polars, four slices", "pandera-polars-slices"),
        ("ProofFrame 0.7.2, partition API", "proofframe-partitions"),
        ("ProofFrame 0.7.2, separate slice checks", "proofframe-external"),
        ("PyArrow 23.0.1, Acero", "pyarrow-acero"),
        ("Polars 1.39.3, native expressions", "polars-direct"),
    ):
        cells = [f"{peer_ms(engine, pattern, workers):.3f}" for pattern in ("valid", "sparse") for workers in (1, 4)]
        assert "| " + " | ".join((label, *cells)) + " |" in benchmarks

    bulk_path = root / "docs/releases/0.3.0-pydantic-bulk-macos-arm64.json"
    bulk_runs = json.loads(bulk_path.read_text(encoding="utf-8"))["runs"]
    for label, engine in (
        ("Licanius bounded report", "licanius"),
        ("Pydantic list of BaseModel instances", "pydantic-model"),
        ("Pydantic list of TypedDict dictionaries", "pydantic-typed-dict"),
        ("Pydantic list of TypedDict dictionaries with FailFast", "pydantic-typed-dict-fail-fast"),
    ):
        cells = [label]
        for scenario in ("valid", "sparse", "last-row"):
            samples_ns = [
                statistics.median(r["wall_ns"]) for r in bulk_runs
                if r["engine"] == engine and r["scenario"] == scenario
            ]
            assert len(samples_ns) == 3
            value = f"{statistics.median(samples_ns) / 1e6:.3f}"
            cells.append(value)
        assert "| " + " | ".join(cells) + " |" in benchmarks

    archive_04 = (root / "docs/releases/0.4.0.md").read_text(encoding="utf-8")
    wheel_evidence = root / "docs/releases/0.4.0-wheel-benchmarks-macos-arm64.json.gz"
    with gzip.open(wheel_evidence, "rt", encoding="utf-8") as evidence_file:
        current = json.load(evidence_file)
    assert current["artifacts"]["candidate"]["filename"].startswith("licanius-0.4.0-")
    assert len(current["runs"]) == 624

    def wheel_runs(scenario, engine):
        records = [
            r for r in current["runs"] if (r["scenario"], r["engine"]) == (scenario, engine)
        ]
        assert len(records) == 3
        return records

    for scenario in ("ree:ree-valid:20000000:100", "dict:valid:5000000:100"):
        for layout in ("flat", "encoded"):
            records = wheel_runs(scenario, f"candidate/1/{layout}/1")
            latency = statistics.median(r["median_ns"] for r in records) / 1e6
            assert f"{latency:.3f} ms" in archive_04
            assert f"{latency:.3f} ms" in benchmarks

    for layout in ("flat", "encoded"):
        records = wheel_runs("ree:ree-mixed:20000000:100", f"candidate/1/{layout}/1")
        latency = statistics.median(r["median_ns"] for r in records) / 1e6
        assert f"{latency:.3f} ms" in archive_04

    for build in ("published", "candidate"):
        flat = wheel_runs("arrow:5000000:valid:100", f"{build}/1/flat/0")
        assert f"{statistics.median(r['median_ns'] for r in flat) / 1e6:.3f} ms" in archive_04

        records = wheel_runs("report:dense:1000000:100000", f"{build}/1/flat/0")
        latency = statistics.median(r["median_ns"] for r in records) / 1e6
        assert f"{latency:.3f} ms" in archive_04
        assert f"{latency:.3f} ms" in benchmarks
        assert {(r["verification"]["error_count"], r["verification"]["samples"]) for r in records} == {
            (3_000_000, 100_000),
        }
        reserved, = {r["verification"]["managed_bytes"] for r in records}
        assert f"{reserved:,}" in archive_04
        assert f"{reserved:,} bytes" in benchmarks

    for workers in (1, 4, 8):
        capacities = {
            r["verification"]["managed_bytes"]
            for rows in (100_000, 1_000_000, 5_000_000)
            for r in wheel_runs(f"memory:dense:{rows}:100", f"candidate/{workers}/encoded/1")
        }
        reserved, = capacities
        assert f"{reserved:,}" in archive_04

    with gzip.open(root / "docs/releases/phase-0.4-poc-prepared-issues-macos-arm64.json.gz", "rt") as evidence_file:
        optimized = json.load(evidence_file)
    samples_ns = [
        r["median_ns"] for r in optimized["runs"]
        if (r["scenario"], r["engine"], r["summarize"]) == ("rows:500000:valid:100", "candidate/rows/1", False)
    ]
    assert len(samples_ns) == 3
    assert f"{statistics.median(samples_ns) / 1e6:.3f}" in archive_04

    with gzip.open(root / "docs/releases/phase-0.5-release-candidate-macos-arm64.json.gz", "rt") as archive:
        phase_05_runs = json.load(archive)["runs"]

    def phase_05_latency(scenario, engine):
        records = [
            run["median_ns"] for run in phase_05_runs
            if (run["scenario"], run["engine"], run["kind"]) == (scenario, engine, "timing")
        ]
        assert len(records) == 3
        return f"{statistics.median(records) / 1e6:.3f} ms"

    numeric = "arrow:5000000:valid:100"
    ready_05 = (root / "docs/releases/phase-0.5-candidate.md").read_text(encoding="utf-8")
    previous, candidate = (
        phase_05_latency(numeric, engine).removesuffix(" ms")
        for engine in ("published", "candidate")
    )
    assert f"| 5M valid Arrow rows | {previous} | {candidate} |" in ready_05
    released_05 = (root / "docs/releases/0.5.0.md").read_text(encoding="utf-8")
    for workers in (1, 4):
        scenario = f"text:1000000:unicode:sparse:32:100:{workers}:combined"
        assert phase_05_latency(scenario, "candidate") in released_05
    capacities = {
        run["verification"]["managed_bytes"]
        for run in phase_05_runs if run["kind"] == "first_call_rss" and run["engine"] == "candidate"
        and run["scenario"] in {
            f"text:{rows}:unicode:sparse:32:100:1:combined" for rows in (100_000, 1_000_000, 5_000_000)
        }
    }
    reserved, = capacities
    assert f"{reserved:,} bytes" in released_05

    prefix = "https://raw.githubusercontent.com/eddiethedean/licanius/"
    images = re.findall(r"!\[([^\]]+)\]\(" + re.escape(prefix) + r"([0-9a-f]{40})/([^\)]+)\)", readme)
    logo, = [image for image in images if image[2] == "docs/assets/licanius-mark.png"]
    assert logo[0] == "Licanius sword logo"
    assert (root / logo[2]).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert "sword validation mark" in (root / "docs/assets/licanius-mark.svg").read_text(encoding="utf-8")
    chart = "benchmark-graphics/phase-0.5.0-variable-width.png"
    assert f"]({chart})" in benchmarks
    assert (root / "docs" / chart).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

    # The historical comparison retains its original PNG and SVG charts.
    peers, history = benchmarks.split("## Historical 0.2.0 comparisons", 1)
    peer_chart = "benchmark-graphics/phase-0.3.0-arrow-peer-workers.png"
    assert f"]({peer_chart})" in peers
    assert (root / "docs" / peer_chart).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    guide_charts = re.findall(r"!\[([^\]]+)\]\((benchmark-graphics/[^)]+\.png)\)", history)
    assert len(guide_charts) == 9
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
    assert len(points) == 55
    assert len({p["id"] for p in points}) == len(points)
    expected = {}
    for case, engine in {(r["scenario"], r["engine"]) for r in raw["timing_runs"]}:
        if engine == "licanius_01":
            continue
        records = [r for r in raw["timing_runs"] if (r["scenario"], r["engine"]) == (case, engine)]
        expected["ms", case, engine] = statistics.median(r["median_ns"] for r in records) / 1e6
        if engine == "licanius_02" and case in ("A-100K-valid", "A-1M-valid", "A-5M-valid"):
            expected["B", case, engine] = records[0]["managed_bytes"]
    for r in raw["rss_runs"]:
        if r["engine"] == "licanius_01":
            continue
        expected["MiB", r["scenario"], r["engine"]] = r["rss_external_delta_bytes"] / 2**20
    expanded = json.loads((root / "docs/releases/0.2.0-expanded-peer-matrix.json").read_text(encoding="utf-8"))
    guide = (root / "docs/BENCHMARKS.md").read_text(encoding="utf-8")
    names = {"pandera": "Pandera", "patito": "Patito", "framelaw": "FrameLaw", "gx": "Great Expectations", "soda": "Soda"}
    groups = (("polars", "pandera", "licanius_polars"), ("patito", "patito", "licanius_polars"),
              ("polars", "framelaw", "licanius_wide"), ("gx", "gx", "licanius_signed"),
              ("soda", "soda", "licanius_signed"))
    sizes = {100_000: "100K", 1_000_000: "1M", 5_000_000: "5M"}
    for suite, peer, baseline in groups:
        evidence = expanded[suite]
        assert evidence["metadata"]["processes"] == 3
        assert {m["passed"] for m in evidence["smoke"]} == {13}
        for method in (peer, baseline):
            label = "licanius_expanded" if method == baseline else peer
            for rows, scenario in ((100_000, "valid"), (1_000_000, "valid"),
                                   (5_000_000, "valid"), (1_000_000, "sparse_invalid")):
                case = f"E-{peer}-{sizes[rows]}-{scenario}"
                times = [r for r in evidence["timing_runs"] if (r["method"], r["rows"], r["scenario"]) == (method, rows, scenario)]
                rss = [r for r in evidence["rss_runs"] if (r["method"], r["rows"], r["scenario"]) == (method, rows, scenario)]
                assert len(times) == 3 and len(rss) == 1
                for record in times + rss:
                    assert record["status"] == "ok" and record["valid"] == (scenario == "valid")
                    if record["error_cells"] is not None:
                        assert record["error_cells"] == (30_000 if scenario == "sparse_invalid" else 0)
                expected["ms", case, label] = statistics.median(round(r["median_seconds"] * 1e9) for r in times) / 1e6
                expected["MiB", case, label] = rss[0]["sampled_extra_rss_bytes"] / 2**20
        def formatted(label, rows, scenario):
            case = f"E-{peer}-{sizes[rows]}-{scenario}"
            return f"{expected['ms', case, label]:.3f} ms / {expected['MiB', case, label]:.3f} MiB"

        values = [names[peer], *(formatted(label, rows, scenario)
                               for rows, scenario in ((5_000_000, "valid"), (1_000_000, "sparse_invalid"))
                               for label in ("licanius_expanded", peer))]
        assert "| " + " | ".join(values) + " |" in guide
    actual = {}
    for point in points:
        assert f'data-hover-id="{point["id"]}"' in explorer
        for entry in point["entries"]:
            key = point["metric"], entry["scenario"], entry["engine"]
            assert key not in actual
            actual[key] = entry["value"]
    assert actual == expected
    assert len(actual) == 196
    assert '<script src=' not in explorer


def test_branded_benchmark_charts_expose_measured_highlights_and_controls():
    import json
    import statistics
    import xml.etree.ElementTree as ET

    root = Path(__file__).resolve().parents[1]
    graphics = root / "docs/benchmark-graphics"
    evidence = json.loads((root / "docs/releases/0.2.0-final-peer-matrix.json").read_text(encoding="utf-8"))
    arrow = [r for r in evidence["timing_runs"] if r["scenario"] == "A-5M-valid"]
    timing = lambda engine: statistics.median(r["median_ns"] for r in arrow if r["engine"] == engine) / 1e6
    runtime = (graphics / "phase-0.2.0-branded-lines-arrow-runtime.svg").read_text(encoding="utf-8")
    assert f"{timing('licanius_02'):.3f} ms" in runtime
    for engine in ("pyarrow", "polars"):
        assert f"{timing(engine) / timing('licanius_02'):.1f}×" in runtime
    memory = (graphics / "phase-0.2.0-branded-lines-arrow-memory.svg").read_text(encoding="utf-8")
    managed = {r["managed_bytes"] for r in arrow if r["engine"] == "licanius_02"}
    assert len(managed) == 1 and f"{managed.pop():,} B" in memory
    rss = next(r for r in evidence["rss_runs"] if r["scenario"] == "A-5M-valid" and r["engine"] == "licanius_02")
    assert f"{rss['rss_external_delta_bytes'] / 2**20:.3f} MiB" in memory
    charts = list(graphics.glob("phase-0.2.0-branded-lines-*.svg"))
    assert len(charts) == 9
    ids = set()
    for chart in charts:
        nodes = list(ET.parse(chart).iter())
        assert any("data-engine" in node.attrib for node in nodes)
        for node in nodes:
            if "id" in node.attrib:
                assert node.attrib["id"] not in ids
                ids.add(node.attrib["id"])
    explorer = (graphics / "phase-0.2.0-branded-lines-explorer.html").read_text(encoding="utf-8")
    assert "Licanius 0.2.0" in runtime
    assert "candidate" not in runtime.lower()
    assert "candidate" not in memory.lower()
    assert "candidate" not in explorer.lower()
    assert "Licanius 0.1.0" not in explorer
    assert 'data-engine="licanius_01"' not in explorer
    for family in ("all", "licanius", "arrow-peers", "pydantic", "msgspec", "dataframe", "quality"):
        assert f'data-focus="{family}"' in explorer
    assert explorer.count('data-export="') == 9
    assert explorer.count("<details>") == 9


def test_phase_03_release_explorer_matches_raw_timings():
    import csv
    import json
    import statistics

    root = Path(__file__).resolve().parents[1]
    raw = json.loads((root / "docs/releases/0.3.0-macos-arm64.json").read_text(encoding="utf-8"))
    groups = {}
    for run in raw["timing_runs"]:
        groups.setdefault((run["scenario"], run["engine"]), []).append(run)

    graphics = root / "docs/benchmark-graphics"
    with (graphics / "phase-0.3.0.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == len(groups)
    assert {(row["workload"], row["engine"]) for row in rows} == set(groups)
    for row in rows:
        runs = groups[row["workload"], row["engine"]]
        assert float(row["median_ms"]) == statistics.median(r["median_ns"] for r in runs) / 1e6
        managed = runs[0]["verification"].get("managed_bytes")
        assert row["managed_bytes"] == ("" if managed is None else str(managed))
    explorer = (graphics / "phase-0.3.0-explorer.html").read_text(encoding="utf-8")
    assert 'href="phase-0.3.0.csv" download' in explorer
    assert explorer.count("<tr title=") == len(rows)


@pytest.mark.parametrize("adapter", ("records", "json", "arrow"))
def test_adapter_readme_benchmarks_match_evidence(adapter):
    import json

    root = Path(__file__).resolve().parents[1]
    readme = (root / "crates" / f"licanius-{adapter}" / "README.md").read_text(encoding="utf-8")
    evidence = json.loads((root / "docs/benchmark-results/adapter-competitors-linux-x86_64.json").read_text())
    assert f"docs/benchmark-graphics/adapter-competitors-{adapter}.png" in readme
    assert (root / f"docs/benchmark-graphics/adapter-competitors-{adapter}.png").is_file()
    results = [r for r in evidence["results"] if r["adapter"] == adapter]
    assert {r["engine"] for r in results} >= {"licanius"}
    for result in results:
        assert result["failed_cells"] == (0 if result["scenario"] == "valid" else result["rows"] // 100)
        assert f"{result['median_ns'] / 1e6:.1f}" in readme
    assert f"published {evidence['versions']['licanius']} wheels" in readme
