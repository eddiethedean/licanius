#!/usr/bin/env python3
"""Plot one-worker text and binary latency from the archived 0.5 candidate."""

import gzip
import json
from statistics import median

from plot_phase_04 import OUTPUT, ROOT, axes_style, panel, plt
from plot_phase_02_lines import GRID, MINT, MUTED, setup_plot

EVIDENCE = ROOT / "docs/releases/phase-0.5-release-candidate-macos-arm64.json.gz"


def main():
    with gzip.open(EVIDENCE, "rt", encoding="utf-8") as archive:
        runs = json.load(archive)["runs"]

    workloads = (
        ("Short ASCII", "ascii"),
        ("Mixed Unicode", "unicode"),
        ("Skewed lengths", "skew"),
    )
    timings = [
        median(
            run["median_ns"]
            for run in runs
            if run["kind"] == "timing"
            and run["engine"] == "candidate"
            and run["scenario"] == f"text:1000000:{distribution}:sparse:32:100:1:combined"
        ) / 1_000_000
        for _, distribution in workloads
    ]

    setup_plot()
    fig = panel("Text and binary Arrow validation", "1M prepared rows  •  1% invalid rows  •  one requested worker")
    ax = fig.add_axes((0.24, 0.25, 0.68, 0.48))
    axes_style(ax)
    bars = ax.barh([label for label, _ in workloads], timings, color=MINT, height=0.52)
    ax.invert_yaxis()
    ax.bar_label(bars, fmt="%.1f ms", padding=7, fontsize=13)
    ax.set_xlim(0, 170)
    ax.set_xlabel("Median validation time (ms)", fontsize=15, labelpad=10)
    ax.grid(axis="x", color=GRID)
    fig.text(0.06, 0.055, "Licanius 0.5 release candidate  •  Apple M4 Pro  •  exact summaries  •  detail cap 100",
             color=MUTED, fontsize=10)
    fig.savefig(OUTPUT / "phase-0.5.0-variable-width.png", dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    main()
