#!/usr/bin/env python3
"""Render the Phase 0.8 ledger figure from recorded installed-wheel measurements."""

import argparse
import gzip
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    read = gzip.open if args.evidence.suffix == ".gz" else open
    with read(args.evidence, "rt", encoding="utf-8") as handle:
        record = json.load(handle)
    cases = record["candidate"]["cases"]
    labels = ("100K", "1M", "5M")
    data = [cases[f"ledger-{rows}"] for rows in (100_000, 1_000_000, 5_000_000)]
    medians = [case["median_ns"] / 1e6 for case in data]
    spread = [[abs(case[bound] - case["median_ns"]) / 1e6 for case in data]
              for bound in ("p10_ns", "p90_ns")]
    managed = [case["runs"][0]["managed_bytes"] for case in data]

    fig, (left, right) = plt.subplots(1, 2, figsize=(8.4, 3.7), layout="constrained")
    fig.suptitle("Phase 0.8 ledger validation", fontweight="bold", fontsize=14)
    left.set_title("Full-call latency (ms)", fontsize=11, loc="left")
    left.bar(labels, medians, yerr=spread, color="#14786d", width=0.58, capsize=4)
    left.set_ylim(0, max(medians) * 1.33)
    left.bar_label(left.containers[1], labels=[f"{x:.2f}" for x in medians], padding=3)
    right.set_title("Managed workspace (bytes)", fontsize=11, loc="left")
    right.bar(labels, managed, color="#365c96", width=0.58)
    right.set_ylim(0, max(managed) * 1.35)
    right.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    right.bar_label(right.containers[0], labels=[f"{x:,}" for x in managed], padding=3)

    for axis in (left, right):
        axis.set_xlabel("Prepared record batch (rows)", fontsize=9)
        axis.spines[["top", "right", "left"]].set_visible(False)
        axis.set_axisbelow(True)
        axis.grid(axis="y", color="#dbe2ec", linewidth=0.7)
        axis.tick_params(axis="both", labelsize=9, length=0)
    fig.supxlabel("macOS ARM64 · CPython 3.11 · one worker · cap 100 · p10–p90 latency",
                  fontsize=8, color="#475569")
    fig.savefig(args.output, dpi=160, facecolor="white")


if __name__ == "__main__":
    main()
