"""Plot the eight measured peer cases from a 0.5.1 performance run."""

import argparse
import gzip
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with gzip.open(args.evidence, "rt", encoding="utf-8") as source:
        evidence = json.load(source)
    if not evidence["complete"]:
        parser.error("use completed benchmark evidence")

    layouts = {"repeated": "Repeated usernames", "distinct": "Distinct usernames",
               "multibyte": "Multibyte text", "wide": "Eight-field records"}
    engines = {"published": ("Licanius 0.5.0", "#6b7280"), "candidate": ("Licanius 0.5.1 candidate", "#087f8c"),
               "pydantic": ("Pydantic 2.13.4", "#9e4e00")}
    stats = evidence["summary"]
    max_ms = max(stats[f"{layout}:{variant}"][engine]["median_ms"] for layout in layouts
                 for variant in ("valid", "sparse") for engine in engines)
    fig, axes = plt.subplots(1, 2, sharex=True, sharey=True, figsize=(11, 4.8), layout="constrained")
    for axis, (variant, title) in zip(axes, (("valid", "All valid"), ("sparse", "1% invalid")), strict=True):
        for offset, (engine, (label, color)) in zip((-0.23, 0, 0.23), engines.items(), strict=True):
            times = [stats[f"{layout}:{variant}"][engine]["median_ms"] for layout in layouts]
            bars = axis.barh([i + offset for i in range(len(layouts))], times, 0.2, label=label, color=color)
            axis.bar_label(bars, labels=[f"{time:.1f}" for time in times], padding=3, fontsize=9)
        axis.set_title(title, loc="left", fontweight="bold")
        axis.set_yticks(range(len(layouts)), list(layouts.values()))
        axis.set_xlim(0, max_ms * 1.15)
        axis.set_xlabel("Median wall time (ms)")
        axis.set_axisbelow(True)
        axis.grid(axis="x", color="#e5e7eb")
        axis.spines[["top", "right", "left"]].set_visible(False)
        axis.tick_params(axis="y", length=0)
    axes[0].invert_yaxis()
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, ncols=3, loc="outside lower center", frameon=False)
    fig.suptitle("100,000 prepared Python records", fontweight="bold")
    fig.savefig(args.output, dpi=180)


if __name__ == "__main__":
    main()
