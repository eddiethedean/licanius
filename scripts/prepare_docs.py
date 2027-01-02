#!/usr/bin/env python3
"""Stage the version's Markdown and documented assets for MkDocs.

The root README supplies the GitHub and MkDocs homepages. PyPI uses
python/README.md for the licanius package. The generated source tree preserves
repository-relative links without importing the Rust extension.
"""
from __future__ import annotations

import gzip
import json
import re
import shutil
import tomllib
from pathlib import Path
from statistics import median
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / ".docs-source"
MARKER = ".licanius-docs-source"


def documentation_version(root: Path) -> str:
    # The site can track an npm-only release while PyPI keeps its previous tag.
    readme = (root / "README.md").read_text(encoding="utf-8")
    version_link = re.search(
        r"\[Documentation\]\(https://licanius\.readthedocs\.io/en/v([0-9]+(?:\.[0-9]+)+)/\)", readme,
    )
    if version_link:
        return version_link[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    return project["version"]


def homepage_benchmark(root: Path, release_version: str) -> dict | None:
    """Read the selected release evidence. Omit the cards for unconfigured versions."""
    config_path = root / "docs" / "site-benchmarks.toml"
    if not config_path.is_file():
        return None
    selection = tomllib.loads(config_path.read_text(encoding="utf-8")).get(release_version)
    if selection is None:
        return None
    if selection["kind"] == "ordered_arrow":
        evidence = json.loads((root / selection["record"]).read_text(encoding="utf-8"))
        return ordered_arrow_benchmark(release_version, selection, evidence)
    if selection["kind"] == "arrow_predicates":
        evidence = json.loads((root / selection["record"]).read_text(encoding="utf-8"))
        return arrow_predicate_benchmark(release_version, selection, evidence)
    with gzip.open(root / selection["record"], "rt", encoding="utf-8") as handle:
        evidence = json.load(handle)
    if selection["kind"] == "nested_json":
        return nested_json_benchmark(release_version, selection, evidence)
    if selection["kind"] == "exact_ledger":
        return exact_ledger_benchmark(release_version, selection, evidence)
    if selection["kind"] == "arrow_text":
        return arrow_text_benchmark(release_version, selection, evidence)
    if selection["kind"] == "python_ledger":
        return python_ledger_benchmark(release_version, selection, evidence)
    if selection["kind"] == "reader_comparison":
        return reader_comparison_benchmark(release_version, selection, evidence)
    if selection["kind"] != "flat_json":
        raise ValueError(f"Unknown homepage benchmark kind: {selection['kind']}")
    if evidence["distribution_manifest"]["version"] != release_version:
        raise ValueError("Homepage benchmark evidence version differs from the docs version")

    primary = evidence["runs"]["primary"]
    if primary["mode"] != "strict":
        raise ValueError("The homepage flat JSON benchmark requires a strict report workload")
    native = primary["medians"]["native"]["median_ns"] / 1_000_000
    baseline = primary["medians"]["python_json_rows"]["median_ns"] / 1_000_000
    counts = {(run["error_count"], run["retained_errors"]) for run in primary["runs"]}
    if len(counts) != 1:
        raise ValueError("Homepage benchmark paths have different report counts")
    (findings, retained), = counts
    capacities = {run["managed_bytes"] for run in primary["runs"] if run["engine"] == "native"}
    if len(capacities) != 1:
        raise ValueError("Homepage benchmark native workspace differs between runs")
    capacity, = capacities
    return {
        "title": f"{release_version} flat JSON benchmark",
        "cards": [
            {"label": "Native JSON validation", "value": f"{native:.3f} ms"},
            {"label": "Python decode and row validation", "value": f"{baseline:.3f} ms"},
            {"label": "Native JSON managed workspace", "value": f"{capacity:,} bytes"},
        ],
        "context": (
            f"Optimized candidate wheel on {selection['host']} ({primary['machine']}). "
            f"Both strict paths scanned {primary['rows']:,} prepared orders, "
            f"counted {findings:,} issues, and retained {retained:,} details at cap "
            f"{primary['max_errors']:,}. Process RSS is reported separately."
        ),
        "evidence": selection["release_section"],
    }


def reader_comparison_benchmark(release_version: str, selection: dict, evidence: dict) -> dict:
    cards = []
    for route, label in (("records", "Python records"), ("json", "JSON"), ("arrow", "Arrow")):
        times = []
        for replicate in evidence["replicates"]:
            matched = replicate["matched"]
            if not any(wheel["filename"] == f"licanius-{release_version}-py3-none-any.whl"
                       for wheel in matched["candidate_wheels"]):
                raise ValueError("Homepage reader benchmark requires matching candidate wheels")
            case, = (case for case in matched["cases"] if (case["route"], case["case"]) == (route, "sparse"))
            for run in case["runs"]["candidate"]:
                if (run["rows"], run["error_count"], len(run["prefix"])) != (1_000_000, 244, 100):
                    raise ValueError("Homepage reader benchmark workload or findings differ")
            times.append(case["warm_medians_ns"]["candidate"] / 1e6)
        cards.append({"label": f"Validate 1M {label} rows", "value": f"{min(times):.3f}–{max(times):.3f} ms"})
    return {
        "title": f"{release_version} reader benchmarks",
        "cards": cards,
        "context": (
            f"An earlier 0.13.0 build on {selection['host']}. Each scan counted 244 findings "
            "and retained the first 100. Latency ranges show the two warm medians."
        ),
        "evidence": selection["release_section"],
    }


def ordered_arrow_benchmark(release_version: str, selection: dict, evidence: dict) -> dict:
    case = evidence["cases"]["ordered-100"]
    timings = case["times_ns"]
    if (
        case["configuration"] != "ordered"
        or (case["rows"], case["groups"], case["error_count"]) != (1_000_000, 1_000, 259)
        or (case["batch_size"], case["batch_count"], case["cap"]) != (4096, 246, 100)
        or (case["requested_workers"], case["effective_workers"]) != (1, 1)
        or len(timings) != 3 or any(len(run) != 5 for run in timings)
        or case["managed_bytes"] != sum(case["capacities"].values())
    ):
        raise ValueError("Homepage dataset evidence differs from the primary workload")
    elapsed_ms = median(map(median, timings)) / 1_000_000
    return {
        "title": f"{release_version} ordered Arrow benchmark",
        "cards": [
            {"label": "Sequence, count and sum checks", "value": f"{elapsed_ms:.3f} ms"},
            {"label": "Managed workspace", "value": f"{case['managed_bytes']:,} bytes"},
        ],
        "context": (
            f"Installed candidate on {selection['host']}, one worker. "
            f"The scan checked {case['rows']:,} events in {case['batch_count']} batches, "
            f"counted {case['error_count']} findings and retained the first {case['cap']}. "
            "Process RSS is reported separately."
        ),
        "evidence": selection["release_section"],
    }


def arrow_predicate_benchmark(release_version: str, selection: dict, evidence: dict) -> dict:
    workload = evidence["primary_workload"]
    candidate = [
        run for run in evidence["records"]["controls"]
        if run["artifact"] == "candidate" and run["args"] == []
    ]
    if len(candidate) != 3 or any(
        run["licanius"] != release_version
        or (run["rows"], run["cap"], run["effective_workers"]) != (workload["rows"], workload["cap"], 1)
        for run in candidate
    ):
        raise ValueError("Homepage predicate evidence differs from the primary workload")
    capacity, = {run["managed_bytes"] for run in candidate}
    elapsed_ms = median(run["median_ns_per_call"] for run in candidate) / 1_000_000
    return {
        "title": f"{release_version} typed predicate benchmark",
        "cards": [
            {"label": "Validation with typed predicates", "value": f"{elapsed_ms:.3f} ms"},
            {"label": "Managed validation workspace", "value": f"{capacity:,} bytes"},
        ],
        "context": (
            f"Installed candidate wheel on {selection['host']} with one worker. "
            f"Validated {workload['rows']:,} prepared Arrow orders with {workload['items_per_row']} items each, "
            f"counted {workload['findings']:,} findings, and retained {workload['retained']:,} details."
        ),
        "evidence": selection["release_section"],
    }


def nested_json_benchmark(release_version: str, selection: dict, evidence: dict) -> dict:
    def session_medians(workload, rows, variant):
        medians = []
        for name in ("peer-0", "peer-1"):
            session = evidence[name]
            if not session["complete"]:
                raise ValueError("Homepage benchmark session is incomplete")
            case, = (
                case for case in session["cases"]
                if (case["workload"], case["rows"], case["variant"]) == (workload, rows, variant)
            )
            medians.append(case["summary"]["candidate/native_json"]["median_ns"] / 1_000_000)
        return medians

    primary = session_medians("json_scan", 500_000, "sparse")
    output = session_medians("json_output", 10_000, "valid")
    capacities = {
        run["managed_bytes"]
        for case in evidence["workspace"]["cases"]
        if case["workload"] == "compact"
        for run in case["runs"]["candidate/native_json"]
    }
    if len(capacities) != 1:
        raise ValueError("Homepage benchmark native workspace differs between runs")
    capacity, = capacities
    return {
        "title": f"Phase {release_version.rsplit('.', 1)[0]} nested JSON benchmarks",
        "cards": [
            {"label": "Report on 500K nested JSON orders", "value": f"{min(primary):.3f}–{max(primary):.3f} ms"},
            {"label": "Normalize 10K valid nested JSON orders", "value": f"{min(output):.3f}–{max(output):.3f} ms"},
            {"label": "Nested JSON managed workspace", "value": f"{capacity:,} bytes"},
        ],
        "context": (
            f"Measured with an installed candidate on {selection['host']}. "
            "Timings span two sessions. Managed workspace excludes input, returned dictionaries, and process overhead."
        ),
        "evidence": selection["release_section"],
    }


def exact_ledger_benchmark(release_version: str, selection: dict, evidence: dict) -> dict:
    candidate = evidence["candidate"]
    primary = candidate["cases"]["ledger-1000000"]
    if not candidate["wheel"].startswith(f"licanius-{release_version}-"):
        raise ValueError("Homepage benchmark wheel differs from the docs version")
    counts = {(run["expected"][1], len(run["expected"][2])) for run in primary["runs"]}
    (findings, retained), = counts
    capacity, = {profile["managed_bytes"] for profile in evidence["memory_profile"]}
    return {
        "title": f"{release_version} Arrow ledger benchmark",
        "cards": [
            {"label": "Validate 1M ledger rows", "value": f"{primary['median_ns'] / 1e6:.3f} ms"},
            {"label": "Failed cells", "value": f"{findings:,}"},
            {"label": "Managed workspace", "value": f"{capacity:,} bytes"},
        ],
        "context": (
            f"Installed candidate on {selection['host']}. One worker scanned a prepared "
            f"Timestamp and Decimal256 batch and retained {retained:,} details."
        ),
        "evidence": selection["release_section"],
    }


def python_ledger_benchmark(release_version: str, selection: dict, evidence: dict) -> dict:
    run = evidence["qualification"]
    wheel = run["artifacts"]["candidate"]["filename"]
    if not run["complete"] or run["ledger_rows"] != 1_000_000:
        raise ValueError("Homepage Python ledger requires a complete million-row run")
    if not wheel.startswith(f"licanius-{release_version}-"):
        raise ValueError("Homepage benchmark wheel differs from the docs version")
    primary = run["cases"]["python-ledger:wide:sparse"]
    (findings, retained), = {
        (sample["expected"][1], len(sample["expected"][2]))
        for sample in primary["runs"]["candidate"]
    }
    capacity, = {sample["memory"]["managed_bytes"] for sample in primary["runs"]["candidate"]}
    return {
        "title": f"{release_version} Python ledger benchmark",
        "cards": [
            {"label": "Validate 1M ledger rows", "value": f"{primary['candidate']['median_ns'] / 1e6:.3f} ms"},
            {"label": "Failed cells", "value": f"{findings:,}"},
            {"label": "Managed workspace", "value": f"{capacity:,} bytes"},
        ],
        "context": (
            f"Installed candidate on {selection['host']}. The call checked prepared Python dictionaries "
            f"with exact timestamps and decimals and retained {retained:,} details."
        ),
        "evidence": selection["release_section"],
    }


def arrow_text_benchmark(release_version: str, selection: dict, evidence: dict) -> dict:
    if evidence["licanius"] != release_version or evidence["suite"] != "qualification":
        raise ValueError("Homepage Arrow text benchmark requires the matching candidate evidence")
    primary = "report-1000000-utf8-sparse-unique-1"
    capacity, = {process[primary]["managed_bytes"] for process in evidence["trials"]}
    milliseconds = evidence["metrics"][primary]["median_ns"] / 1_000_000
    return {
        "title": f"{release_version} Arrow text benchmark",
        "cards": [
            {"label": "Check 1M Arrow text rows", "value": f"{milliseconds:.3f} ms"},
            {"label": "Failed cells", "value": "1,000"},
            {"label": "Managed workspace", "value": f"{capacity:,} bytes"},
        ],
        "context": (
            f"Qualification wheel on {selection['host']}. One worker checked prepared "
            "Arrow UTF-8 against UInt64 and retained the first 100 findings."
        ),
        "evidence": selection["release_section"],
    }


def homepage_metadata(text: str, release_version: str, snapshot: dict | None) -> str:
    """Attach release metadata and keep the README intro available to link checking."""
    metadata = {
        "licanius_benchmark": snapshot,
        "licanius_release": release_version,
        "hide": ["navigation", "toc"],
    }
    wrapper = '<div class="lc-readme-duplicate" markdown data-search-exclude>'
    title, separator, body = text.partition("\n\n")
    intro, first_section, content = body.partition("\n## ")
    if separator and first_section:
        text = f'{title}\n\n{wrapper}\n\n{intro.strip()}\n\n</div>\n\n## {content}'
    return "---\n" + json.dumps(metadata, ensure_ascii=False) + "\n---\n" + text


def prepare(root: Path = ROOT, destination: Path = DEST) -> None:
    if destination.exists():
        if destination.is_symlink() or not (destination / MARKER).is_file():
            raise ValueError(f"Refusing to replace a non-generated directory: {destination}")
        shutil.rmtree(destination)
    destination.mkdir()
    (destination / MARKER).touch()
    for name in (
        "README.md", "ROADMAP.md", "CHANGELOG.md", "CONTRIBUTING.md", "SECURITY.md",
        "CODE_OF_CONDUCT.md", "SUPPORT.md", "LICENSE",
    ):
        shutil.copy2(root / name, destination / name)
    for name in ("docs", "LICENSES"):
        shutil.copytree(root / name, destination / name, ignore=shutil.ignore_patterns(".DS_Store", "__pycache__"))
    (destination / "benchmarks").mkdir()
    for path in (root / "benchmarks").iterdir():
        if path.name == "README.md" or path.suffix in {".py", ".cjs"}:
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

    release_version = documentation_version(root)
    version_path = re.escape(f"v{release_version}")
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
                f"docs/releases/{release_version}.md",
                "docs/guide/SCHEMAS.md", "docs/guide/COERCION.md",
                "docs/RELEASING.md", "docs/phases/0.2.md", "docs/phases/0.3.md", "ROADMAP.md",
                "CONTRIBUTING.md", "SUPPORT.md", "LICENSE",
                "LICENSES/THIRD-PARTY-NOTICES.md",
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
            benchmark = homepage_benchmark(root, release_version)
            text = homepage_metadata(text, release_version, benchmark)
        path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    prepare()
    print(f"Prepared documentation source: {DEST.relative_to(ROOT)}")
