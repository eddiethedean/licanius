#!/usr/bin/env python3
"""Render the README benchmark charts from the preserved JSON measurements."""
import argparse
import json
from pathlib import Path
from statistics import median

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

NAMES = {"licanius": "Licanius", "pyarrow": "PyArrow", "polars": "Polars"}
COLORS = {"licanius": "#43e6b5", "pyarrow": "#8fa9d9", "polars": "#f2ac68"}
BG, TEXT, MUTED, GRID = "#101d30", "#f5f8ff", "#9cb1cb", "#31455f"
WORKLOADS = [("P-10K-valid", "10K valid rows"), ("P-1M-invalid", "1M invalid rows"),
             ("P-sparse-null", "1M sparse errors"), ("P-5M-valid", "5M valid rows")]


def draw(data, output):
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 12,
                         "svg.fonttype": "none", "text.color": TEXT})
    timing_runs = data["timing_runs"] if "timing_runs" in data else data["runs"]
    groups = {(scenario, tool): [r for r in timing_runs
                                 if r["scenario"] == scenario and r["competitor"] == tool]
              for scenario, _ in WORKLOADS for tool in NAMES}
    if any(not group for group in groups.values()):
        raise ValueError("all workload/competitor combinations are required")

    def measure(scenario, tool, key, divisor=1):
        return median(r[key] for r in groups[scenario, tool]) / divisor

    def base(size):
        return plt.figure(figsize=size, facecolor=BG)

    def bars(ax, vals, xlabel, formatter, *, xmax=None):
        ax.set_facecolor(BG)
        for y, (tool, val) in enumerate(zip(NAMES, vals)):
            ax.barh(y, val, color=COLORS[tool], height=.53, zorder=3)
            ax.text(val + max(vals)*.025, y, formatter(val), va="center", color=TEXT,
                    fontsize=13, fontweight="bold")
        ax.set_yticks(range(3), list(NAMES.values()), color=TEXT)
        ax.invert_yaxis()
        ax.set_xlim(0, xmax or max(vals)*1.28)
        ax.xaxis.set_major_locator(MaxNLocator(5))
        ax.tick_params(axis="both", length=0, pad=8, colors=MUTED)
        ax.set_xlabel(xlabel, color=MUTED, fontsize=10)
        ax.xaxis.grid(True, color=GRID, linewidth=.7, zorder=0)
        for spine in ax.spines.values():
            spine.set_visible(False)

    def save(fig, stem):
        output.mkdir(parents=True, exist_ok=True)
        for ext in ("svg", "png"):
            fig.savefig(output / f"{stem}.{ext}", dpi=180, facecolor=BG,
                        metadata={"Date": None} if ext == "svg" else {})
        plt.close(fig)

    managed = [r["managed_bytes"] for r in timing_runs if r["competitor"] == "licanius"]
    if len(set(managed)) != 1:
        raise ValueError("managed workspace was not constant across measured workloads")
    rss_runs = data.get("external_rss_runs")
    rss_key = "rss_external_delta_bytes" if rss_runs else "rss_sampled_delta_bytes"
    rss_groups = {(scenario, tool): [r for r in (rss_runs or timing_runs)
                                     if r["scenario"] == scenario and r["competitor"] == tool
                                     and r["rows"] == 5_000_000]
                  for scenario, _ in (("P-5M-valid", "5M valid rows"),) for tool in NAMES}
    if any(not group for group in rss_groups.values()):
        raise ValueError("5M external RSS runs for every competitor are required")
    fig = base((12, 7.5))
    fig.text(.065, .94, "LICANIUS  /  MEMORY", fontsize=12, color=COLORS["licanius"], fontweight="bold")
    fig.text(.065, .855, f"{managed[0]/1024:.0f} KiB of managed workspace", fontsize=29, fontweight="bold")
    fig.text(.065, .79, f"{managed[0]:,} bytes across every measured workload (10K to 5M rows).", fontsize=13, color=MUTED)
    fig.text(.065, .69, "5 million valid rows  •  extra sampled process memory", fontsize=17, fontweight="bold")
    ax = fig.add_axes([.18, .32, .73, .30])
    vals = [median(r[rss_key] for r in rss_groups["P-5M-valid", tool]) / 2**20 for tool in NAMES]
    bars(ax, vals, "External sampled RSS increase above input-ready baseline (MiB) · lower is better",
         lambda val: f"{val*1024:.0f} KiB" if val < 1 else f"{val:.2f} MiB", xmax=max(vals)*1.28)
    fig.text(.065, .215, "Managed capacity and sampled RSS are separate measurements.", fontsize=13, color=COLORS["licanius"], fontweight="bold")
    fig.text(.065, .15, "Local 0.1.0 release-profile benchmark • M4 Pro Mac mini • one worker • 3 primitive fields • cap 100", fontsize=11, color=MUTED)
    fig.text(.065, .095, "Median of 3 fresh workers; parent sampled RSS every 0.5 ms after input preparation.\nSampling may miss brief peaks; PyArrow and Polars do not retain ordered diagnostics.", fontsize=10, color=MUTED, linespacing=1.5)
    save(fig, "memory")

    fig = base((12, 8.6))
    fig.text(.065, .95, "LICANIUS  /  LATENCY", fontsize=12, color=COLORS["licanius"], fontweight="bold")
    fig.text(.065, .88, "How the reference implementation compares", fontsize=25, fontweight="bold")
    fig.text(.065, .83, "Full validation call · milliseconds · lower is better · independent panel scales", fontsize=12, color=MUTED)
    for i, (scenario, label) in enumerate(WORKLOADS):
        x = .15 if i % 2 == 0 else .62
        y = .49 if i < 2 else .15
        ax = fig.add_axes([x, y, .32, .22])
        vals = [measure(scenario, tool, "median_ns", 1e6) for tool in NAMES]
        bars(ax, vals, "ms", lambda val: f"{val:.3f}" if max(vals) < 1 else f"{val:.2f}")
        ax.set_title(label, loc="left", color=TEXT, fontweight="bold", fontsize=14, pad=12)
    fig.text(.065, .055, "Local 0.1.0 release-profile benchmark • M4 Pro Mac mini • 1 worker • median of 3 fresh-process medians", fontsize=10, color=MUTED)
    fig.text(.065, .026, "All counts checked against expected results; PyArrow and Polars do not retain ordered diagnostic samples.", fontsize=10, color=MUTED)
    save(fig, "runtime")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    draw(json.loads(args.input.read_text()), args.output)
