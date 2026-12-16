#!/usr/bin/env python3
"""Plot installed-wheel latency for the four Python ledger workloads."""
import argparse
import gzip
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    read = gzip.open if args.evidence.suffix == ".gz" else open
    with read(args.evidence, "rt", encoding="utf-8") as handle:
        evidence = json.load(handle)
    record = evidence.get("qualification", evidence)
    if not record["complete"] or record["ledger_rows"] != 1_000_000:
        parser.error("provide a complete one-million-row run")

    cases = [
        record["cases"][f"python-ledger:{magnitude}:{density}"]
        for magnitude in ("everyday", "wide") for density in ("valid", "sparse")
    ]
    fig, axis = plt.subplots(figsize=(8.4, 4.4), layout="constrained")
    axis.set_title("Python ledger validation on installed wheels", loc="left", fontweight="bold")
    axis.set_ylabel("Median full-call latency (ms)")
    axis.set_xticks(range(4), ("Everyday\nvalid", "Everyday\nsparse", "Wide\nvalid", "Wide\nsparse"))
    axis.spines[["top", "right", "left"]].set_visible(False)
    axis.set_axisbelow(True)
    axis.grid(axis="y", color="#dbe2ec", linewidth=0.7)
    for build, label, color, offset in (
        ("published", "Published 0.8.0", "#365c96", -0.19),
        ("candidate", "0.8.1 candidate", "#14786d", 0.19),
    ):
        times = [case[build]["median_ns"] / 1e6 for case in cases]
        bars = axis.bar([i + offset for i in range(4)], times, width=0.36, label=label, color=color)
        axis.bar_label(bars, labels=[f"{time:,.0f}" for time in times], padding=4, fontsize=9)
    axis.set_ylim(0, max(case[build]["median_ns"] / 1e6
                         for case in cases for build in ("published", "candidate")) * 1.22)
    axis.legend(frameon=False, ncol=2, loc="upper left")
    fig.supxlabel("1 million prepared dictionaries per case · cap 100 · 33,458 managed bytes",
                  fontsize=9, color="#475569")
    fig.savefig(args.output, dpi=160, facecolor="white")


if __name__ == "__main__":
    main()
