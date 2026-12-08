"""Plot final Phase 0.7 candidate timings from competitor benchmark JSON."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator, StrMethodFormatter


COLORS = {
    "decoded_rows": "#61748D",
    "decoded_output": "#61748D",
    "licanius": "#335FBA",
    "msgspec": "#237D72",
    "polars": "#A15B33",
    "pydantic_dict": "#795A91",
    "pydantic_model": "#9A6E9F",
    "pyarrow": "#237D72",
}


def draw_panel(
    ax,
    case,
    title: str,
    subtitle: str,
    engines: list[tuple[str, str, str]],
) -> None:
    data = [
        (
            case["summary"][f"candidate/{engine}"]["median_ns"] / 1_000_000,
            label,
            COLORS[color_key],
        )
        for engine, label, color_key in engines
    ]
    data.sort(key=lambda item: item[0])
    values = [value for value, _, _ in data]
    bars = ax.barh(
        range(len(data)),
        values,
        height=0.62,
        color=[color for _, _, color in data],
        zorder=3,
    )
    ax.set_yticks(range(len(data)), [label for _, label, _ in data], fontsize=9.5)
    ax.invert_yaxis()
    ax.set_xlim(0, max(values) * 1.24)
    ax.set_xlabel("Median latency (ms)", fontsize=9)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=5))
    ax.xaxis.set_major_formatter(StrMethodFormatter("{x:g}"))
    ax.grid(axis="x", color="#DDE6EE", linewidth=0.9, zorder=0)
    ax.tick_params(axis="both", length=0)
    ax.tick_params(axis="y", pad=8)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_title(title, loc="left", fontsize=13, fontweight="bold", color="#162B41", pad=18)
    ax.text(
        0,
        1.035,
        subtitle,
        transform=ax.transAxes,
        fontsize=8.5,
        color="#40586D",
        va="bottom",
    )
    for bar, value in zip(bars, values, strict=True):
        ax.text(
            value + max(values) * 0.018,
            bar.get_y() + bar.get_height() / 2,
            f"{value:,.2f}",
            va="center",
            fontsize=9,
            fontweight="bold",
            color="#162B41",
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="phase-0.7-competitors-final.json path")
    parser.add_argument("output", type=Path, help="destination PNG path")
    args = parser.parse_args()

    results = json.loads(args.results.read_text())
    if not results.get("complete"):
        raise SystemExit("benchmark result is incomplete")
    cases = {
        (case["workload"], case["rows"], case["variant"]): case
        for case in results["cases"]
    }

    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "text.color": "#162B41",
            "axes.labelcolor": "#40586D",
            "xtick.color": "#40586D",
            "ytick.color": "#162B41",
            "savefig.facecolor": "#F6F9FC",
        }
    )
    fig, axes = plt.subplots(2, 2, figsize=(13, 9), facecolor="#F6F9FC")
    for ax in axes.flat:
        ax.set_facecolor("#F6F9FC")

    draw_panel(
        axes[0, 0],
        cases[("python_scan", 500_000, "valid")],
        "Prepared Python rows · 500K valid orders",
        "Same prebuilt dictionaries; peer outputs are discarded after validation.",
        [
            ("native_rows", "Licanius", "licanius"),
            ("pydantic_model", "Pydantic BaseModel", "pydantic_model"),
            ("pydantic_dict", "Pydantic TypedDict", "pydantic_dict"),
            ("msgspec", "msgspec", "msgspec"),
        ],
    )
    draw_panel(
        axes[0, 1],
        cases[("json_scan", 500_000, "sparse")],
        "Strict JSON report · 500K orders",
        "Same JSON bytes, compiled schema, report count, and first 100 details.",
        [
            ("native_json", "Licanius native JSON", "licanius"),
            ("decoded_rows", "stdlib decode + Licanius", "decoded_rows"),
        ],
    )
    draw_panel(
        axes[1, 0],
        cases[("arrow_predicate", 500_000, "sparse")],
        "Arrow quantity projection · 500K orders",
        "PyArrow / Polars scan quantities; Licanius also validates nested structure.",
        [
            ("native_arrow", "Licanius quantity check", "licanius"),
            ("pyarrow", "PyArrow", "pyarrow"),
            ("polars", "Polars", "polars"),
        ],
    )
    draw_panel(
        axes[1, 1],
        cases[("json_output", 10_000, "valid")],
        "Retained JSON output · 10K valid orders",
        "Licanius returns report + dicts; peers retain their native outputs.",
        [
            ("native_json", "Licanius native JSON", "licanius"),
            ("decoded_output", "stdlib decode + Licanius", "decoded_output"),
            ("pydantic_model", "Pydantic BaseModel", "pydantic_model"),
            ("pydantic_dict", "Pydantic TypedDict", "pydantic_dict"),
            ("msgspec", "msgspec", "msgspec"),
        ],
    )

    fig.suptitle(
        "Phase 0.7 final candidate · competitor benchmarks",
        x=0.055,
        y=0.985,
        ha="left",
        fontsize=20,
        fontweight="bold",
    )
    fig.text(
        0.055,
        0.944,
        "macOS ARM64 · paired medians from 3 fresh processes × 5 calls · lower is faster",
        color="#40586D",
        fontsize=10,
    )
    fig.subplots_adjust(left=0.21, right=0.97, top=0.87, bottom=0.08, wspace=0.42, hspace=0.47)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, dpi=180)


if __name__ == "__main__":
    main()
