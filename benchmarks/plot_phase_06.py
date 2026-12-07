#!/usr/bin/env python3
"""Plot primary JSON latency and managed workspace from Phase 0.6 evidence."""

import argparse
import gzip
import json
from pathlib import Path

from plot_phase_04 import axes_style, panel, plt
from plot_phase_02_lines import GRID, MINT, MUTED, setup_plot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path, help="Archived Phase 0.6 benchmark JSON")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with gzip.open(args.evidence, "rt", encoding="utf-8") as archive:
        evidence = json.load(archive)
    primary = evidence["runs"]["primary"]
    engines = ("native", "python_json_rows")
    timing_ms = [primary["medians"][engine]["median_ns"] / 1e6 for engine in engines]
    controls = ("size-100000", "primary", "size-5000000")
    managed_mib = []
    for case in controls:
        capacity, = {run["managed_bytes"] for run in evidence["runs"][case]["runs"]
                     if run["engine"] == "native"}
        managed_mib.append(capacity / 2**20)

    setup_plot()
    fig = panel("Validate flat JSON from bytes",
                "Licanius 0.6.0 candidate  •  Ubuntu 24.04 x86-64  •  strict report, cap 100")
    timing = fig.add_axes((0.25, 0.58, 0.68, 0.20))
    axes_style(timing)
    bars = timing.barh(("Native JSON", "Python decode + rows"), timing_ms,
                       color=[MINT, "#edbc78"], height=0.55)
    timing.invert_yaxis()
    timing.bar_label(bars, fmt="%.1f ms", padding=7, fontsize=12)
    timing.set_xlim(0, max(timing_ms) * 1.2)
    timing.set_xlabel("Median wall time for 1 million orders (ms)", labelpad=5)
    timing.grid(axis="x", color=GRID)

    workspace = fig.add_axes((0.25, 0.22, 0.68, 0.18))
    axes_style(workspace)
    bars = workspace.bar(("100K rows", "1M rows", "5M rows"), managed_mib,
                         color=MINT, width=0.45)
    workspace.bar_label(bars, fmt="%.2f MiB", padding=3, fontsize=11)
    workspace.set_ylim(0, max(managed_mib) * 1.27)
    workspace.set_ylabel("Managed MiB", labelpad=8)
    workspace.grid(axis="y", color=GRID)
    fig.text(0.06, 0.05,
             "Same bytes and ordered report on both timed paths. Workspace excludes input bytes and process RSS.",
             color=MUTED, fontsize=9)
    fig.savefig(args.output, dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    main()
