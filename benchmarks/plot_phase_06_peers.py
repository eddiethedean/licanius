#!/usr/bin/env python3
"""Render the principal Phase 0.6 competitor comparisons from the raw samples."""

import argparse
import gzip
import json
from pathlib import Path
from statistics import median

from plot_phase_04 import axes_style, plt
from plot_phase_02_lines import GRID, MINT, MUTED, setup_plot


LABELS = {
    "native": "Licanius native JSON",
    "baseline-native": "Licanius 0.6.0",
    "msgspec": "msgspec typed structs",
    "stdlib-rows": "stdlib JSON + Licanius",
    "orjson-rows": "orjson + Licanius",
    "polars": "Polars JSON + checks",
    "pyarrow": "orjson + PyArrow checks",
    "pandera": "Polars JSON + Pandera",
    "proofframe": "orjson + Arrow + ProofFrame",
    "pydantic": "Pydantic TypedDict",
    "msgspec-dicts": "msgspec + UInt64 guard + dicts",
}


def latency_ms(case, engine):
    return median(run["median_ns"] for run in case["engines"][engine]["timing"]) / 1e6


def bars(ax, case, engines, heading, subtitle):
    axes_style(ax)
    entries = sorted((latency_ms(case, engine), engine) for engine in engines)
    plots = ax.barh([LABELS[engine] for _, engine in entries], [value for value, _ in entries],
                    color=[MINT if engine == "native" else "#91a9c6" for _, engine in entries],
                    height=0.53)
    ax.invert_yaxis()
    ax.set_xlim(0, max(value for value, _ in entries) * 1.22)
    ax.bar_label(plots, fmt="%.1f ms", padding=5, fontsize=11)
    ax.tick_params(axis="y", labelsize=10)
    ax.tick_params(axis="x", labelsize=10)
    ax.set_xlabel("Median call latency (ms)", fontsize=11, labelpad=9)
    ax.grid(axis="x", color=GRID)
    ax.text(0, 1.16, heading, transform=ax.transAxes, weight="bold", fontsize=17)
    ax.text(0, 1.06, subtitle, transform=ax.transAxes, color=MUTED, fontsize=11)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    opener = gzip.open if args.evidence.suffix == ".gz" else open
    with opener(args.evidence, "rt", encoding="utf-8") as stream:
        evidence = json.load(stream)
    evidence = evidence.get("paired_wheels", evidence)
    cases = evidence["cases"]
    setup_plot()
    fig = plt.figure(figsize=(15, 6.3))
    fig.text(0.045, 0.925, "Flat JSON validation and normalization", fontsize=28, weight="bold")
    fig.text(0.045, 0.866, f"100,000 text-heavy orders  •  {evidence['cpu']}  •  identical source bytes per workload",
             color=MUTED, fontsize=14)
    if "baseline" in evidence:
        bars(fig.add_axes((0.225, 0.22, 0.25, 0.46)), cases["strict-text"],
             ("native", "baseline-native", "msgspec", "orjson-rows", "pydantic", "polars"),
             "Strict validation", "Licanius returns an exact report")
        bars(fig.add_axes((0.70, 0.22, 0.25, 0.46)), cases["output-sparse-text"],
             ("native", "baseline-native", "orjson-rows", "pydantic", "msgspec-dicts"),
             "Retained dictionaries", "One quantity in ten arrives as text")
        footnote = "The typed and columnar comparison paths have different validation and error contracts."
    else:
        bars(fig.add_axes((0.225, 0.22, 0.25, 0.46)), cases["strict-text"],
             ("native", "stdlib-rows", "orjson-rows", "polars", "pyarrow", "pandera", "proofframe"),
             "Strict validation", "Report routes and columnar pipelines")
        bars(fig.add_axes((0.70, 0.22, 0.25, 0.46)), cases["output-sparse-text"],
             ("native", "stdlib-rows", "orjson-rows", "pydantic", "msgspec-dicts"),
             "Retained dictionaries", "One quantity in ten arrives as text")
        footnote = "The columnar paths use typed materialization. The output peers differ on some coercion and duplicate-key probes."
    fig.text(0.045, 0.055, footnote, color=MUTED, fontsize=10)
    fig.savefig(args.output, dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    main()
