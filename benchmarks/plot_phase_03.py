#!/usr/bin/env python3
"""Build release charts and a self-contained evidence table from one matrix."""

import argparse
import csv
import html
import json
from pathlib import Path
from statistics import median

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from plot_phase_02_lines import GRID, INK, MINT, MUTED, PANEL, setup_plot

PREFIX = "phase-0.3.0"
LABELS = {
    "published": "Published 0.2.0", "candidate-1": "Licanius 0.3.0, 1 requested",
    "candidate-4": "Licanius 0.3.0, 4 requested", "candidate-8": "Licanius 0.3.0, 8 requested",
    "candidate-1-summary": "Licanius 0.3.0 with summary", "candidate-8-summary": "Licanius 0.3.0, 8 requested, summary",
    "pyarrow": "PyArrow compute, 1 thread",
    "polars-1": "Polars expressions, 1 thread", "pydantic-discard": "Pydantic discard",
    "msgspec-discard": "msgspec discard", "pydantic-batch": "Pydantic batch",
    "msgspec-batch": "msgspec batch (fail-fast on invalid input)",
}
COLORS = (MINT, "#8faaff", "#ffb86b", "#e49dce", "#b5c6d7", "#61abc5")


def aggregate(evidence):
    groups = {}
    for run in evidence["timing_runs"]:
        groups.setdefault((run["scenario"], run["engine"]), []).append(run)
    rows = {}
    for key, runs in sorted(groups.items()):
        first = runs[0]
        verify = first["verification"]
        rows[key] = {
            "workload": key[0], "engine": key[1], "rows": first["rows"],
            "median_ms": median(run["median_ns"] for run in runs) / 1e6,
            "min_ms": min(min(run["timings_ns"]) for run in runs) / 1e6,
            "max_ms": max(max(run["timings_ns"]) for run in runs) / 1e6,
            "processes": len(runs), "requested": first.get("requested_workers"),
            "effective": verify.get("effective_workers"), "managed_bytes": verify.get("managed_bytes"),
            "sampled_peak_rss_bytes": int(median(run["rss_external_peak_bytes"] for run in runs)),
            "sampled_initial_rss_bytes": int(median(run["rss_external_baseline_bytes"] for run in runs)),
            "sampled_rss_increase_bytes": int(median(run["rss_external_delta_bytes"] for run in runs)),
            "backends": ", ".join(verify.get("backends") or ()),
            "layout": first.get("layout", ""), "contract": first.get("contract", ""),
        }
    return rows


def axis(ax, title, ylabel):
    ax.set_title(title, loc="left", pad=12, weight="bold")
    ax.set_ylabel(ylabel)
    ax.tick_params(which="both", colors=MUTED)
    ax.grid(axis="y", color=GRID, alpha=0.7)
    ax.set_axisbelow(True)
    for spine in ax.spines.values():
        spine.set_color(GRID)


def lines(ax, table, xs, scenarios, engines, field, scale=1):
    for color, engine in zip(COLORS, engines):
        points = [(x, table[case, engine][field] / scale) for x, case in zip(xs, scenarios) if (case, engine) in table]
        if points:
            ax.plot(*zip(*points), "o-", color=color, label=LABELS.get(engine, engine), linewidth=2)
    ax.legend(fontsize=8, frameon=True, framealpha=0.94, facecolor=PANEL,
              edgecolor=GRID, labelcolor=INK)


def save(fig, directory, name):
    for suffix in ("svg", "png"):
        path = directory / f"{PREFIX}-{name}.{suffix}"
        fig.savefig(path, dpi=160)
        if suffix == "svg":
            lines = path.read_text(encoding="utf-8").splitlines()
            path.write_text("\n".join(line.rstrip() for line in lines) + "\n", encoding="utf-8")
    plt.close(fig)


def charts(table, directory):
    setup_plot()
    fig, axes = plt.subplots(2, 2, figsize=(12, 7), layout="constrained")
    fig.suptitle("Licanius 0.3.0 · Fixed-width Arrow on macOS ARM64", weight="bold")
    xs = ["10K", "100K", "1M", "5M"]
    cases = [f"arrow:{n}:valid:100" for n in (10_000, 100_000, 1_000_000, 5_000_000)]
    axis(axes[0, 0], "Single-worker validation", "Median latency (ms)")
    axes[0, 0].set_yscale("log")
    lines(axes[0, 0], table, xs, cases, ("candidate-1", "pyarrow"), "median_ms")
    axis(axes[0, 1], "5M rows by requested workers", "Median latency (ms)")
    workers = (1, 2, 4, 6, 8, 12)
    primary = cases[-1]
    for key, color, label in (("candidate", MINT, "Licanius 0.3.0"), ("read", "#8faaff", "Read reduction")):
        results = [(w, table[primary, f"{key}-{w}"]["median_ms"]) for w in workers if (primary, f"{key}-{w}") in table]
        if results:
            axes[0, 1].plot(*zip(*results), "o-", color=color, label=label)
    axes[0, 1].axhline(table[primary, "published"]["median_ms"], color="#ffb86b", linestyle="--",
                       label=LABELS["published"])
    axes[0, 1].set(xticks=workers, xlabel="Requested workers")
    axes[0, 1].legend(frameon=False, fontsize=8)
    lengths = ["10K", "100K", "1M", "5M", "100M"]
    memory_cases = cases + ["arrow:100000000:valid:100"]
    axis(axes[1, 0], "Managed native reservation", "KiB")
    lines(axes[1, 0], table, lengths, memory_cases,
          ("candidate-1", "candidate-4", "candidate-8", "candidate-8-summary"), "managed_bytes", 1024)
    axis(axes[1, 1], "Externally sampled peak process RSS", "MiB")
    axes[1, 1].set_yscale("log")
    lines(axes[1, 1], table, lengths, memory_cases,
          ("candidate-1", "candidate-4", "candidate-8"), "sampled_peak_rss_bytes", 2**20)
    save(fig, directory, "arrow")

    fig, axes = plt.subplots(1, 2, figsize=(12, 4.2), layout="constrained")
    fig.suptitle("Licanius 0.3.0 · Prepared Python records on macOS ARM64", weight="bold")
    axis(axes[0], "500K strict Python records", "Median latency (ms)")
    axes[0].set_yscale("log")
    axes[0].set_yticks([25, 50, 100, 200, 300], labels=["25", "50", "100", "200", "300"])
    axes[0].minorticks_off()
    cases = [f"rows:500000:{k}:100" for k in ("valid", "range", "missing", "null", "mixed")]
    lines(axes[0], table, ["Valid", "Range", "Missing", "Null", "Mixed"], cases,
          ("candidate-1", "candidate-1-summary", "pydantic-discard", "msgspec-discard"), "median_ms")
    axis(axes[1], "500K records with numeric and Boolean text", "Median latency (ms)")
    lines(axes[1], table, ["Report only", "Normalized output"], ["rows:500000:coerce:100", "rows:500000:output:100"],
          ("candidate-1", "candidate-1-summary", "published"), "median_ms")
    save(fig, directory, "rows")


def explorer(table, directory):
    csv_path = directory / f"{PREFIX}.csv"
    first = next(iter(table.values()))
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=first.keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(table.values())
    page = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Licanius Licanius 0.3.0 measurements</title>
<style>
:root{color-scheme:light dark}body{font:1rem system-ui;max-width:85rem;margin:2rem auto;padding:0 1rem}
input{font:inherit;max-width:95%;padding:.4rem}main{overflow:auto}td,th{text-align:left;padding:.5rem;border-bottom:1px solid #8886}
th{white-space:nowrap}td:nth-child(n+3):nth-child(-n+9){font-variant-numeric:tabular-nums}
</style>
<h1>Licanius 0.3.0 measurements</h1>
<p>macOS ARM64 · Median of fresh-process medians. See the release record for artifact provenance and platform limits.</p>
<p><a href="phase-0.3.0.csv" download>Download exact CSV</a></p>
<label>Filter by workload or engine <input id="filter" type="search"></label>
<main><table><thead><tr><th>Workload</th><th>Engine</th><th>Median (ms)</th>
<th>Min (ms)</th><th>Max (ms)</th><th>Requested</th><th>Effective</th>
<th>Managed (bytes)</th><th>Sampled peak RSS (bytes)</th><th>Contract</th></tr></thead><tbody>
"""
    for row in table.values():
        keys = ("workload", "engine", "median_ms", "min_ms", "max_ms", "requested",
                "effective", "managed_bytes", "sampled_peak_rss_bytes", "contract")
        title = f"{row['layout']} · {row['backends']} · {row['processes']} process runs"
        page += "<tr title=\"" + html.escape(title, quote=True) + "\">"
        for key in keys:
            value = row[key]
            page += "<td>" + html.escape("—" if value is None else str(value)) + "</td>"
        page += "</tr>\n"
    page += """</tbody></table></main>
<script>
const filter = document.querySelector('#filter');
filter.addEventListener('input', () => {
  const query = filter.value.toLowerCase().trim();
  for (const row of document.querySelectorAll('tbody tr')) {
    row.hidden = !row.textContent.toLowerCase().includes(query);
  }
});
</script></html>
"""
    (directory / f"{PREFIX}-explorer.html").write_text(page, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    table = aggregate(json.loads(args.evidence.read_text(encoding="utf-8")))
    args.output.mkdir(parents=True, exist_ok=True)
    charts(table, args.output)
    explorer(table, args.output)


if __name__ == "__main__":
    main()
