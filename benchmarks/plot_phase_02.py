#!/usr/bin/env python3
"""Render phase 0.2 candidate charts from the retained raw JSON evidence."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import median
from textwrap import fill

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator


COLORS = {
    "licanius_01": "#7b8aa2",
    "licanius_02": "#087f8c",
    "pyarrow": "#4666b0",
    "polars": "#e18b2e",
    "licanius_rows": "#087f8c",
    "pydantic_batch": "#4666b0",
    "pydantic_discard": "#7891c2",
    "msgspec_batch": "#e18b2e",
    "msgspec_discard": "#f0b252",
    "licanius_report": "#087f8c",
    "licanius_output": "#39a5aa",
    "pydantic_report": "#4666b0",
    "pydantic_output": "#7891c2",
    "msgspec_report": "#e18b2e",
    "msgspec_output": "#f0b252",
}
LABELS = {
    "licanius_01": "Licanius 0.1.0",
    "licanius_02": "Phase 0.2 candidate",
    "pyarrow": "PyArrow compute",
    "polars": "Polars expressions",
    "licanius_rows": "Licanius report",
    "pydantic_batch": "Pydantic model list",
    "pydantic_discard": "Pydantic, per-row discard",
    "msgspec_batch": "msgspec Struct list",
    "msgspec_discard": "msgspec, per-row discard",
    "licanius_report": "Licanius report-only",
    "licanius_output": "Licanius dict output",
    "pydantic_report": "Pydantic per-row discard",
    "pydantic_output": "Pydantic model list",
    "msgspec_report": "msgspec per-row discard",
    "msgspec_output": "msgspec Struct list",
}
BG = "#f4f7fb"
INK = "#172536"
MUTED = "#546477"
GRID = "#d8e0e9"


def grouped(data: dict, group: str, scenario: str, engine: str):
    return [
        record
        for record in data[group]
        if record["scenario"] == scenario and record["engine"] == engine
    ]


def median_ms(data: dict, scenario: str, engine: str) -> float:
    records = grouped(data, "timing_runs", scenario, engine)
    if not records:
        raise ValueError(f"missing timing records: {scenario}/{engine}")
    return median(record["median_ns"] for record in records) / 1_000_000


def rss_mib(data: dict, scenario: str, engine: str) -> float:
    records = grouped(data, "rss_runs", scenario, engine)
    if len(records) != 1:
        raise ValueError(f"expected one separate RSS record: {scenario}/{engine}")
    return records[0]["rss_external_delta_bytes"] / 2**20


def setup_plot():
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 10,
            "axes.labelcolor": MUTED,
            "axes.titlecolor": INK,
            "text.color": INK,
            "svg.fonttype": "none",
            "axes.facecolor": "white",
            "figure.facecolor": BG,
        }
    )


def style_axis(axis, *, x_label: str, max_ticks: int = 5):
    axis.set_xlabel(x_label, color=MUTED)
    axis.xaxis.set_major_locator(MaxNLocator(max_ticks))
    axis.grid(axis="x", color=GRID, linewidth=0.8, zorder=0)
    axis.set_axisbelow(True)
    axis.spines["top"].set_visible(False)
    axis.spines["right"].set_visible(False)
    axis.spines["left"].set_color(GRID)
    axis.spines["bottom"].set_color(GRID)
    axis.tick_params(axis="both", colors=MUTED, length=0, pad=5)


def save_figure(fig, output: Path, stem: str):
    output.mkdir(parents=True, exist_ok=True)
    # Manual wrapping also makes the footer readable in the GitHub/PyPI viewport.
    for label in fig.texts:
        if label.get_position()[1] < 0.16:
            label.set_text(fill(label.get_text(), width=110 if fig.get_figwidth() >= 10 else 95))
            label.set_wrap(False)
    for extension in ("svg", "png"):
        destination = output / f"{stem}.{extension}"
        fig.savefig(
            destination,
            dpi=180,
            bbox_inches="tight",
            facecolor=BG,
            metadata={"Date": None} if extension == "svg" else {},
        )
        if extension == "svg":
            lines = destination.read_text(encoding="utf-8").splitlines()
            destination.write_text("\n".join(line.rstrip() for line in lines) + "\n", encoding="utf-8")
    plt.close(fig)


def bar_panel(axis, engines, values, *, xlabel: str, unit: str, minimum=0.0):
    positions = list(range(len(engines)))
    bars = axis.barh(
        positions,
        values,
        color=[COLORS[engine] for engine in engines],
        height=0.62,
        zorder=3,
    )
    axis.set_yticks(positions, [LABELS[engine] for engine in engines])
    axis.invert_yaxis()
    axis.set_xlim(minimum, max(values) * 1.5 if max(values) else 1)
    for bar, value in zip(bars, values):
        axis.text(
            value + max(max(values) * 0.025, 0.002),
            bar.get_y() + bar.get_height() / 2,
            f"{value:.3f} {unit}" if unit == "ms" else f"{value:.2f} {unit}",
            va="center",
            ha="left",
            color=INK,
            fontsize=9,
            fontweight="bold",
        )
    style_axis(axis, x_label=xlabel)


def arrow_runtime(data: dict, output: Path, prefix: str):
    scenarios = (
        ("A-100K-valid", "100K valid rows"),
        ("A-1M-valid", "1M valid rows"),
        ("A-1M-invalid", "1M invalid rows · 3M failed cells"),
        ("A-5M-valid", "5M valid rows"),
    )
    engines = ("licanius_01", "licanius_02", "pyarrow", "polars")
    fig, axes = plt.subplots(2, 2, figsize=(12, 8.6), facecolor=BG)
    fig.suptitle("Arrow validation runtime", x=0.06, y=0.98, ha="left", fontsize=22, fontweight="bold")
    fig.text(
        0.06,
        0.91,
        "Prepared Arrow tables · full public call · median per-process time · lower is faster",
        color=MUTED,
        fontsize=11,
    )
    for axis, (scenario, title) in zip(axes.flat, scenarios):
        values = [median_ms(data, scenario, engine) for engine in engines]
        bar_panel(axis, engines, values, xlabel="Milliseconds", unit="ms")
        axis.set_title(title, loc="left", pad=10, fontsize=12, fontweight="bold")
    fig.subplots_adjust(left=0.22, right=0.98, bottom=0.18, top=0.80, wspace=0.77, hspace=0.55)
    fig.text(
        0.06,
        0.015,
        "0.1 and candidate use cap 100 and retain ordered details; PyArrow and Polars return exact counts without those samples. "
        f"{data['cpu_model']}; {data['toolchain']['rustc']}; "
        f"{data['processes_per_timing_case']} fresh processes × {data['warmups_per_timing_process']} warmups × "
        f"{data['timed_repetitions_per_process']} calls.",
        color=MUTED,
        fontsize=8.5,
        wrap=True,
    )
    save_figure(fig, output, f"{prefix}-arrow-runtime")


def arrow_memory(data: dict, output: Path, prefix: str):
    rows = (100_000, 1_000_000, 5_000_000)
    managed = []
    for count in rows:
        scenario = f"A-{count // 1_000_000}M-valid" if count >= 1_000_000 else "A-100K-valid"
        records = grouped(data, "timing_runs", scenario, "licanius_02")
        if not records:
            raise ValueError(f"missing managed-memory records for {scenario}")
        values = {record["managed_bytes"] for record in records}
        if len(values) != 1:
            raise ValueError(f"managed bytes varied across processes for {scenario}: {values}")
        managed.append(values.pop())

    engines = ("licanius_01", "licanius_02", "pyarrow", "polars")
    rss_values = [rss_mib(data, "A-5M-valid", engine) for engine in engines]
    fig, axes = plt.subplots(1, 2, figsize=(10, 7.8), facecolor=BG, gridspec_kw={"width_ratios": [1.0, 1.25]})
    fig.suptitle("Arrow memory: managed workspace and sampled RSS", x=0.06, y=0.99, ha="left", fontsize=21, fontweight="bold")
    positions = list(range(len(rows)))
    y_values = [value / 1024 for value in managed]
    axes[0].plot(positions, y_values, color=COLORS["licanius_02"], marker="o", linewidth=3)
    for x, y, value in zip(positions, y_values, managed):
        axes[0].annotate(f"{value:,} B", (x, y), xytext=(0, 12), textcoords="offset points", ha="center", fontsize=9, fontweight="bold")
    axes[0].set_xticks(positions, ["100K", "1M", "5M"])
    axes[0].set_xlim(-0.35, 2.35)
    axes[0].set_ylim(0, max(value / 1024 for value in managed) * 1.45)
    axes[0].set_title("Candidate reserved workspace", loc="left", fontweight="bold")
    axes[0].set_xlabel("Rows validated", color=MUTED)
    axes[0].grid(axis="y", color=GRID, linewidth=0.8, zorder=0)
    axes[0].set_axisbelow(True)
    axes[0].spines["top"].set_visible(False)
    axes[0].spines["right"].set_visible(False)
    axes[0].spines["left"].set_color(GRID)
    axes[0].spines["bottom"].set_color(GRID)
    axes[0].tick_params(axis="both", colors=MUTED, length=0, pad=5)
    axes[0].set_ylabel("KiB · managed Rust capacity")
    bar_panel(axes[1], engines, rss_values, xlabel="RSS increase over input-ready baseline · MiB", unit="MiB")
    axes[1].set_title("5M valid rows · external 0.5 ms sampling", loc="left", fontweight="bold")
    fig.subplots_adjust(left=0.11, right=0.98, bottom=0.20, top=0.82, wspace=0.85)
    fig.text(
        0.06,
        0.02,
        "Managed capacity is not RSS. RSS is a process measurement and can miss short peaks; near-zero change does not mean no allocation. "
        "Peer RSS includes temporary expression results; competitor reports do not retain Licanius diagnostics.",
        color=MUTED,
        fontsize=8.5,
    )
    save_figure(fig, output, f"{prefix}-arrow-memory")


def python_rows(data: dict, output: Path, prefix: str):
    engines = ("licanius_rows", "pydantic_batch", "pydantic_discard", "msgspec_batch", "msgspec_discard")
    timing = [median_ms(data, "R-100K-valid", engine) for engine in engines]
    memory = [rss_mib(data, "R-100K-valid", engine) for engine in engines]
    fig, axes = plt.subplots(2, 1, figsize=(9, 8.8), facecolor=BG)
    fig.suptitle("Strict Python rows · 100K valid records", x=0.06, y=0.99, ha="left", fontsize=21, fontweight="bold")
    bar_panel(axes[0], engines, timing, xlabel="Milliseconds · lower is faster", unit="ms")
    axes[0].set_title("Full validation call", loc="left", fontweight="bold")
    bar_panel(axes[1], engines, memory, xlabel="Sampled RSS increase · MiB", unit="MiB")
    axes[1].set_title("Separate first-call process sample", loc="left", fontweight="bold")
    fig.subplots_adjust(left=0.34, right=0.96, bottom=0.17, top=0.87, hspace=0.48)
    fig.text(
        0.06,
        0.02,
        "Licanius returns a bounded report without rebuilding rows. Pydantic/msgspec batch modes return model/Struct lists; discard modes "
        "construct and immediately drop one object per row. All cases are valid and check acceptance, not equivalent invalid-error reporting. "
        "3 fresh timing processes × 2 warmups × 5 calls; RSS sampled externally at 0.5 ms.",
        color=MUTED,
        fontsize=8.5,
        wrap=True,
    )
    save_figure(fig, output, f"{prefix}-python-rows")


def coercion_runtime(data: dict, output: Path, prefix: str):
    engines = (
        "licanius_report", "licanius_output", "pydantic_report", "pydantic_output", "msgspec_report", "msgspec_output"
    )
    scenarios = (("C-100K-0", "0% rows converted"), ("C-100K-10", "10% rows converted"), ("C-100K-100", "100% rows converted"))
    fig, axes = plt.subplots(3, 1, figsize=(9, 11), facecolor=BG)
    fig.suptitle("Optional coercion runtime · 100K rows", x=0.04, y=0.99, ha="left", fontsize=21, fontweight="bold")
    for axis, (scenario, title) in zip(axes, scenarios):
        values = [median_ms(data, scenario, engine) for engine in engines]
        bar_panel(axis, engines, values, xlabel="Milliseconds", unit="ms")
        axis.set_title(title, loc="left", fontweight="bold")
    fig.subplots_adjust(left=0.30, right=0.96, bottom=0.14, top=0.91, hspace=0.56)
    fig.text(
        0.04,
        0.02,
        "Report-only means Licanius returns a bounded report; Pydantic/msgspec validate one row at a time and discard each model/Struct. "
        "Output modes retain dictionaries, BaseModels or Structs respectively. Inputs have four numeric/boolean fields; the stated percent "
        "of rows has all four fields as strings. 3 fresh processes × 2 warmups × 5 calls.",
        color=MUTED,
        fontsize=8.5,
        wrap=True,
    )
    save_figure(fig, output, f"{prefix}-coercion-runtime")


def coercion_memory(data: dict, output: Path, prefix: str):
    engines = (
        "licanius_report", "licanius_output", "pydantic_report", "pydantic_output", "msgspec_report", "msgspec_output"
    )
    scenarios = (("C-100K-0", "0%"), ("C-100K-10", "10%"), ("C-100K-100", "100%"))
    fig, axes = plt.subplots(3, 1, figsize=(9, 11), facecolor=BG)
    fig.suptitle("Optional coercion memory · sampled RSS increase", x=0.04, y=0.99, ha="left", fontsize=21, fontweight="bold")
    for axis, (scenario, title) in zip(axes, scenarios):
        values = [rss_mib(data, scenario, engine) for engine in engines]
        bar_panel(axis, engines, values, xlabel="MiB over input-ready baseline", unit="MiB")
        axis.set_title(f"{title} converted", loc="left", fontweight="bold")
    fig.subplots_adjust(left=0.30, right=0.96, bottom=0.20, top=0.90, hspace=0.56)
    managed = {}
    for engine in ("licanius_report", "licanius_output"):
        values = {r["managed_bytes"] for r in data["timing_runs"]
                  if r["engine"] == engine and r["scenario"] in {case for case, _ in scenarios}}
        if len(values) != 1:
            raise ValueError(f"unexpected workspace capacities for {engine}: {values}")
        managed[engine] = values.pop()
    fig.text(
        0.04,
        0.095,
        f"Candidate managed workspace: {managed['licanius_report']:,} B report-only and "
        f"{managed['licanius_output']:,} B with output slots in all three cases. Those bytes exclude Python "
        "output and RSS. The explicit output is a list of canonical dictionaries; Pydantic and msgspec retain lists of their own objects.",
        color=INK,
        fontsize=9,
        fontweight="bold",
        wrap=True,
    )
    fig.text(
        0.04,
        0.02,
        "One fresh process per RSS measurement, zero warmups, one call, external 0.5 ms polling. The sampler can miss brief peaks; "
        "baseline includes the prepared 100K-row input and imported runtime.",
        color=MUTED,
        fontsize=8.5,
    )
    save_figure(fig, output, f"{prefix}-coercion-memory")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--prefix", default="phase-0.2-candidate")
    args = parser.parse_args()
    data = json.loads(args.input.read_text(encoding="utf-8"))
    if "timing_runs" not in data or "rss_runs" not in data:
        raise ValueError("input must be a phase 0.2 timing and RSS evidence file")
    setup_plot()
    arrow_runtime(data, args.output, args.prefix)
    arrow_memory(data, args.output, args.prefix)
    python_rows(data, args.output, args.prefix)
    coercion_runtime(data, args.output, args.prefix)
    coercion_memory(data, args.output, args.prefix)


if __name__ == "__main__":
    main()
