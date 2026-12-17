"""Render candidate benchmark figures from the retained 0.12 raw evidence."""

import argparse
import gzip
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
labels = {"records": "Python records", "json": "JSON", "arrow": "Arrow"}
colors = {"records": "#256a71", "json": "#a15525", "arrow": "#5c54a4"}


def latency(evidence, destination):
    rows = [case for case in evidence["cases"] if case["case"] == "sparse"]
    figure, axes = plt.subplots(1, len(rows), figsize=(9, 3.2), layout="constrained")
    for axis, case in zip(axes, rows, strict=True):
        route = case["route"]
        times = case["warm_medians_ns"]
        values = [times["baseline"] / 1e6, times["candidate"] / 1e6]
        bars = axis.bar(["0.11", "0.12 candidate"], values, color=["#9ca7ad", colors[route]], width=0.56)
        axis.bar_label(bars, fmt="%.3f ms", padding=3)
        axis.set_ylim(0, max(values) * 1.22)
        axis.set_title(labels[route])
        axis.set_yticks([])
        axis.spines[["top", "left", "right"]].set_visible(False)
    figure.suptitle("Warm validation • 1 million rows • Apple M4 Pro", fontweight="bold")
    figure.savefig(destination, dpi=180)
    plt.close(figure)


def workspace(evidence, destination):
    figure, axis = plt.subplots(figsize=(7.5, 4.0), layout="constrained")
    for route, label in labels.items():
        runs = [run for run in evidence["memory_sweep"] if run["route"] == route and run["engine"] == "candidate"]
        index = list(range(len(runs)))
        amounts = [run["managed_bytes"] / 1024 for run in runs]
        axis.plot(index, amounts, color=colors[route], marker="o", linewidth=2.2, label=label)
        axis.annotate(f"{label} • {amounts[-1]:,.1f} KiB", (index[-1], amounts[-1]),
                      xytext=(10, 0), textcoords="offset points", va="center", color=colors[route])
    axis.set_xticks([0, 1, 2], ["100,000", "1 million", "5 million"])
    axis.set_xlim(-0.12, 2.9)
    axis.set_ylim(22, 2300)
    axis.set_yscale("log")
    axis.set_ylabel("Managed workspace (KiB, log scale)")
    axis.set_xlabel("Rows")
    axis.set_title("0.12 candidate workspace • 100 retained findings", fontweight="bold")
    axis.grid(axis="y", alpha=0.22, which="both")
    axis.spines[["top", "right"]].set_visible(False)
    figure.savefig(destination, dpi=180)
    plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, default=ROOT / "docs/releases/0.12.0-macos-arm64-benchmarks.json.gz")
    parser.add_argument("--out", type=Path, default=ROOT / "docs/assets")
    options = parser.parse_args()
    with gzip.open(options.evidence, "rt", encoding="utf-8") as stream:
        evidence = json.load(stream)["latest_candidate"]
    options.out.mkdir(parents=True, exist_ok=True)
    latency(evidence, options.out / "0.12-primary-latency.png")
    workspace(evidence, options.out / "0.12-managed-workspace.png")


if __name__ == "__main__":
    main()
