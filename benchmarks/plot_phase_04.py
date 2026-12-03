#!/usr/bin/env python3
"""Regenerate the README charts from the archived Phase 0.4 matrix."""

import argparse
import gzip
import json
from pathlib import Path
from statistics import median

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import NullLocator

from plot_phase_02_lines import BG, GRID, INK, MINT, MUTED, PANEL, setup_plot

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs/releases/phase-0.4-macos-arm64.json.gz"
OUTPUT = ROOT / "docs/benchmark-graphics"
SIZES = (100_000, 1_000_000, 5_000_000)
WORKERS = (1, 4, 8)
BLUE = "#a6baff"
AMBER = "#ffc278"


def panel(title, subtitle):
    fig = plt.figure(figsize=(10, 5.35))
    fig.text(0.06, 0.89, title, weight="bold", fontsize=31)
    fig.text(0.06, 0.82, subtitle, color=MUTED, fontsize=15)
    return fig


def axes_style(ax):
    ax.tick_params(axis="both", colors=INK, labelsize=14, length=0, pad=10)
    ax.set_axisbelow(True)
    for spine in ax.spines.values():
        spine.set_color(GRID)


def arrow_latency(runs, directory):
    fig = panel("Arrow scan time by layout", "20M logical rows • 1,000 runs in the encoded layout")
    ax = fig.add_axes((0.25, 0.29, 0.68, 0.38))
    axes_style(ax)
    rows = (1, 0)
    cases = ("ree:ree-valid:20000000:100", "ree:ree-mixed:20000000:100")
    timings = {
        layout: [
            median(run["median_ns"] for run in runs if (run["scenario"], run["engine"]) == (case, engine)) / 1e6
            for case in cases
        ]
        for layout, engine in (("Run-end", "candidate/1/encoded/1"), ("Prepared flat", "candidate/1/flat/1"))
    }

    ax.set_xscale("log")
    ax.set_xlim(0.01, 120)
    ax.set_ylim(-0.48, 1.53)
    ax.set_xticks((0.01, 0.1, 1, 10, 100), ("0.01", "0.1", "1", "10", "100"))
    ax.xaxis.set_minor_locator(NullLocator())
    ax.set_yticks(rows, ("All valid", "Mixed failures"))
    ax.set_xlabel("Median validation time (ms, log scale)", fontsize=15, labelpad=11)
    ax.grid(axis="x", color=GRID)
    for y, encoded, flat in zip(rows, timings["Run-end"], timings["Prepared flat"], strict=True):
        ax.hlines(y, encoded, flat, color=MUTED, alpha=0.45, lw=2)
    for label, marker, color in (("Run-end", "o", MINT), ("Prepared flat", "s", BLUE)):
        x = timings[label]
        ax.scatter(x, rows, s=122, marker=marker, color=color, edgecolors=PANEL, linewidths=1.6,
                   label=label, zorder=3)
        for time_ms, y in zip(x, rows, strict=True):
            ax.annotate(f"{time_ms:.3f} ms", (time_ms, y), xytext=(0, 14), textcoords="offset points",
                        ha="center", color=color, weight="bold", fontsize=15)
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.12), borderaxespad=0, ncols=2,
              frameon=False, fontsize=14, labelcolor=INK)
    fig.text(0.06, 0.085, "Phase 0.4 • Apple M4 Pro • Prepared inputs • Three fresh processes per case",
             fontsize=13, color=MUTED)
    fig.text(0.06, 0.039, "One requested worker, cap 100, exact summaries enabled", fontsize=13, color=MUTED)
    fig.savefig(directory / "phase-0.4.0-layout-latency.png", dpi=180, facecolor=BG)
    plt.close(fig)


def managed_workspace(runs, directory):
    fig = panel("Workspace at 100K to 5M rows", "Three mixed-layout Arrow fields • Cap 100 • Exact summaries")
    ax = fig.add_axes((0.15, 0.29, 0.59, 0.46))
    axes_style(ax)
    ax.set_xscale("log")
    ax.set_xlim(80_000, 6_250_000)
    ax.set_ylim(0, 100)
    ax.set_xticks(SIZES, ("100K", "1M", "5M"))
    ax.xaxis.set_minor_locator(NullLocator())
    ax.set_yticks((0, 25, 50, 75, 100))
    ax.set_ylabel("Managed workspace (KiB)", fontsize=15, labelpad=12)
    ax.set_xlabel("Logical Arrow rows (log scale)", fontsize=15, labelpad=12)
    ax.grid(axis="y", color=GRID)

    for workers, color, marker in zip(WORKERS, (MINT, BLUE, AMBER), ("o", "s", "D"), strict=True):
        capacities = []
        for rows in SIZES:
            measured, = {
                run["verification"]["managed_bytes"] for run in runs
                if (run["scenario"], run["engine"]) == (f"memory:dense:{rows}:100", f"candidate/{workers}/encoded/1")
            }
            capacities.append(measured / 1024)
        ax.plot(SIZES, capacities, color=color, marker=marker, linewidth=2.4, markersize=8)
        ax.annotate(f"{capacities[-1]:.1f} KiB", (SIZES[-1], capacities[-1]), xytext=(23, 5),
                    textcoords="offset points", va="center", fontsize=15, color=color, weight="bold")
        worker_label = "worker" if workers == 1 else "workers"
        ax.annotate(f"{workers} {worker_label}", (SIZES[-1], capacities[-1]), xytext=(111, 5),
                    textcoords="offset points", va="center", fontsize=13, color=INK)

    fig.text(0.06, 0.085, "Worker counts are requested ceilings. Measurements use an Apple M4 Pro.",
             fontsize=13, color=MUTED)
    fig.text(0.06, 0.039, "Producer buffers and Python report objects are outside this workspace.",
             fontsize=13, color=MUTED)
    fig.savefig(directory / "phase-0.4.0-managed-workspace.png", dpi=180, facecolor=BG)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with gzip.open(EVIDENCE, "rt", encoding="utf-8") as source:
        runs = json.load(source)["runs"]
    setup_plot()
    arrow_latency(runs, args.output_dir)
    managed_workspace(runs, args.output_dir)


if __name__ == "__main__":
    main()
