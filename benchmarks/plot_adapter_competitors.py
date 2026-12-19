"""Plot one chart per adapter from run_adapter_competitors.py JSON."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

LICANIUS = "#087f8c"
PEER = "#a3a3a3"
TEXT = "#191919"
MUTED = "#666666"
LABELS = {
    "licanius": "Licanius",
    "pydantic": "Pydantic",
    "msgspec": "msgspec",
    "fastjsonschema": "fastjsonschema",
    "pyarrow": "PyArrow compute",
    "polars": "Polars expressions",
    "duckdb": "DuckDB SQL",
    "pandera": "Pandera (Polars)",
}
TITLES = {
    "records": "Python records: {rows} dictionaries",
    "json": "JSON: one {rows}-record UTF-8 document",
    "arrow": "Arrow: {rows}-row table, 5 columns",
}
SCENARIO_TITLES = {"valid": "All rows valid", "sparse": "1% of rows invalid"}


def plot(record: dict, adapter: str, out: Path) -> None:
    results = [r for r in record["results"] if r["adapter"] == adapter]
    rows = results[0]["rows"]
    scenarios = [s for s in ("valid", "sparse") if any(r["scenario"] == s for r in results)]
    order = sorted({r["engine"] for r in results},
                   key=lambda e: next(r["median_ns"] for r in results if r["engine"] == e and r["scenario"] == "valid"))
    top = max(r["median_ns"] for r in results) / 1e6

    fig, axes = plt.subplots(1, len(scenarios), figsize=(10, 0.55 * len(order) + 1.9), sharey=True)
    for ax, scenario in zip(axes, scenarios):
        by_engine = {r["engine"]: r for r in results if r["scenario"] == scenario}
        ys = range(len(order))
        values = [by_engine[e]["median_ns"] / 1e6 for e in order]
        colors = [LICANIUS if e == "licanius" else PEER for e in order]
        ax.barh(list(ys), values, height=0.62, color=colors)
        for y, v, e in zip(ys, values, order):
            ax.text(v + top * 0.015, y, f"{v:,.1f} ms", va="center", fontsize=9,
                    color=TEXT, fontweight="bold" if e == "licanius" else "normal")
        ax.set_xlim(0, top * 1.22)
        ax.set_title(SCENARIO_TITLES[scenario], fontsize=10.5, color=TEXT, loc="left")
        ax.set_yticks(list(ys), [LABELS[e] for e in order], fontsize=10, color=TEXT)
        ax.tick_params(axis="y", length=0)
        ax.tick_params(axis="x", colors=MUTED, labelsize=8.5)
        ax.set_xlabel("Median time per call (ms, lower is better)", fontsize=9, color=MUTED)
        ax.grid(axis="x", color="#e6e6e6", linewidth=0.8)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color("#cccccc")

    axes[0].invert_yaxis()
    versions = record["versions"]
    host = record["host"]
    proto = record["protocol"]
    fig.suptitle(TITLES[adapter].format(rows=f"{rows:,}"), x=0.01, ha="left", fontsize=13,
                 fontweight="bold", color=TEXT)
    fig.text(0.01, 0.005,
             f"Count every failed cell, one thread. Licanius {versions['licanius']}, {host['system']} "
             f"{host['machine']}, Python {host['python']}. Median of {proto['processes']} processes x "
             f"{proto['repetitions']} calls after {proto['warmups']} warm-ups.",
             fontsize=8, color=MUTED, ha="left", va="bottom")
    fig.tight_layout(rect=(0, 0.04, 1, 0.97))
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=160, facecolor="white")
    plt.close(fig)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("output_dir", type=Path)
    args = p.parse_args()
    record = json.loads(args.input.read_text())
    for adapter in sorted({r["adapter"] for r in record["results"]}):
        out = args.output_dir / f"adapter-competitors-{adapter}.png"
        plot(record, adapter, out)
        print(out)


if __name__ == "__main__":
    main()
