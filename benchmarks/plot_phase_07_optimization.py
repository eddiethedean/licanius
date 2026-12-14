"""Plot paired Phase 0.7 candidate latency changes from raw benchmark JSON."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="phase-0.7-final.json path")
    parser.add_argument("output", type=Path, help="destination PNG path")
    args = parser.parse_args()

    results = json.loads(args.results.read_text())
    if not results.get("complete"):
        raise SystemExit("benchmark result is incomplete")

    cases = {
        (case["workload"], case["rows"], case["variant"]): case
        for case in results["cases"]
    }
    specifications = [
        (("json_scan", 500_000, "sparse"), "500K JSON strict report"),
        (("python_scan", 500_000, "valid"), "500K prepared Python rows"),
        (("python_output", 10_000, "valid"), "10K Python retained dictionaries"),
        (("json_output", 10_000, "valid"), "10K JSON retained dictionaries"),
        (("python_scan", 10_000, "text_64"), "Python rows · 64-code-point text"),
        (("python_scan", 10_000, "text_128"), "Python rows · 128-code-point text"),
        (("json_scan", 10_000, "reversed"), "JSON rows · reversed keys"),
        (("json_scan", 10_000, "shuffled"), "JSON rows · shuffled keys"),
        (("json_siblings", 10_000, "valid"), "JSON siblings · 100K children / width 10"),
        (("json_siblings", 1_000, "valid"), "JSON siblings · 100K children / width 100"),
        (("json_siblings", 100, "valid"), "JSON siblings · 100K children / width 1,000"),
        (("arrow_full", 500_000, "sparse"), "500K complete Arrow orders"),
        (("arrow_predicate", 500_000, "sparse"), "500K Arrow quantity projection"),
        (("flat", 100_000, "sparse"), "100K flat JSON control"),
    ]

    labels: list[str] = []
    changes: list[float] = []
    engines = {
        "arrow_full": "native_arrow",
        "arrow_predicate": "native_arrow",
        "flat": "native_json",
        "json_output": "native_json",
        "json_scan": "native_json",
        "json_siblings": "native_json",
        "python_output": "native_rows",
        "python_scan": "native_rows",
    }
    for key, label in specifications:
        case = cases[key]
        engine = engines[case["workload"]]
        candidate_key = f"candidate/{engine}"
        previous_key = f"previous_phase_0_7_candidate/{engine}"
        candidate = case["summary"][candidate_key]["median_ns"]
        previous = case["summary"][previous_key]["median_ns"]
        if case["workload"] == "flat":
            previous = case["summary"]["published_0_6_0/native_json"]["median_ns"]
            label = "100K flat JSON control vs published 0.6.0"

        labels.append(label)
        changes.append(candidate / previous - 1)

    ink = "#162B41"
    subtle = "#40586D"
    grid = "#DDE6EE"
    background = "#F6F9FC"
    colors = ["#335FBA" if change <= 0 else "#BA6133" for change in changes]

    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "text.color": ink,
            "axes.labelcolor": subtle,
            "xtick.color": subtle,
            "ytick.color": ink,
            "savefig.facecolor": background,
        }
    )
    fig, ax = plt.subplots(figsize=(11, 8.4), facecolor=background)
    ax.set_facecolor(background)
    positions = list(range(len(labels)))
    bars = ax.barh(positions, changes, height=0.68, color=colors, zorder=3)
    ax.axvline(0, color="#72869A", linewidth=1.1, zorder=2)
    ax.axvline(0.15, color="#BA6133", linestyle=(0, (3, 3)), linewidth=1.2, zorder=2)
    ax.set_yticks(positions, labels, fontsize=10)
    ax.invert_yaxis()
    ax.set_xlim(-0.9, 0.42)
    ax.set_xlabel("Candidate latency change (negative is faster)", labelpad=10)
    ax.xaxis.set_major_formatter(PercentFormatter(xmax=1))
    ax.grid(axis="x", color=grid, linewidth=0.9, zorder=0)
    ax.tick_params(axis="both", length=0)
    ax.tick_params(axis="y", pad=9)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.text(
        0.155,
        -0.55,
        "15% threshold",
        color=subtle,
        fontsize=8.5,
        va="bottom",
    )
    for bar, change in zip(bars, changes, strict=True):
        inside_bar = change > 0.06 or change < -0.62
        if inside_bar and change > 0:
            offset = 0.015
        elif inside_bar:
            offset = abs(change) / 2
        else:
            offset = 0.012 if change >= 0 else -0.012
        ax.text(
            change - offset if change > 0 else change + offset,
            bar.get_y() + bar.get_height() / 2,
            f"{change:+.1%}",
            ha="right" if change > 0 and inside_bar else (
                "left" if change < 0 and inside_bar else (
                    "left" if change >= 0 else "right"
                )
            ),
            va="center",
            fontsize=9,
            fontweight="bold",
            color="white" if inside_bar else ink,
        )

    fig.suptitle(
        "Phase 0.7 candidate latency changes",
        x=0.055,
        y=0.975,
        ha="left",
        fontsize=21,
        fontweight="bold",
        color=ink,
    )
    fig.text(
        0.055,
        0.93,
        "Paired medians · three fresh processes · five measured calls per process",
        fontsize=10.5,
        color=subtle,
    )
    fig.subplots_adjust(left=0.39, right=0.94, top=0.88, bottom=0.1)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, dpi=190)


if __name__ == "__main__":
    main()
