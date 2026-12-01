#!/usr/bin/env python3
"""Render immutable size-based README charts and a self-contained hover explorer."""
from __future__ import annotations

import argparse
import html
import json
import math
import re
from pathlib import Path
from textwrap import fill

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import FancyBboxPatch
from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter

from plot_phase_02 import LABELS, grouped, median_ms, rss_mib

LABELS = {**LABELS, "licanius_02": "Licanius 0.2.0", "licanius_expanded": "Licanius 0.2.0",
          "pandera": "Pandera", "patito": "Patito", "framelaw": "FrameLaw",
          "gx": "Great Expectations", "soda": "Soda"}

# The benchmark presentation is intentionally independent of the older
# light-background research charts. It also matches the documentation hero.
BG = "#0b1726"
PANEL = "#112337"
CARD = "#142a3c"
BORDER = "#2c425a"
INK = "#f2f8fc"
MUTED = "#b5c6d7"
GRID = "#31465b"
MINT = "#4ee5d2"
COLORS = {
    "licanius_02": MINT, "licanius_expanded": MINT,
    "pandera": "#8faaff", "patito": "#ffb86b", "framelaw": "#e49dce",
    "gx": "#8faaff", "soda": "#ffb86b",
    "pyarrow": "#8faaff", "polars": "#ffb86b",
    "licanius_rows": MINT, "pydantic_batch": "#8faaff",
    "pydantic_discard": "#b3c2ed", "msgspec_batch": "#ffb86b",
    "msgspec_discard": "#e8caa8", "licanius_report": MINT,
    "licanius_output": "#61abc5", "pydantic_report": "#b3c2ed",
    "pydantic_output": "#8faaff", "msgspec_report": "#e8caa8",
    "msgspec_output": "#ffb86b",
}


def setup_plot():
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 10,
        "text.color": INK, "axes.labelcolor": MUTED, "axes.titlecolor": INK,
        "axes.facecolor": PANEL, "figure.facecolor": BG,
        "svg.fonttype": "none", "savefig.facecolor": BG,
    })

ARROW = ("licanius_02", "pyarrow", "polars")
ROWS = ("licanius_rows", "pydantic_discard", "pydantic_batch", "msgspec_discard", "msgspec_batch")
COERCE = ("licanius_report", "licanius_output", "pydantic_report", "pydantic_output", "msgspec_report", "msgspec_output")
SIZE_NAMES = {100_000: "100K", 500_000: "500K", 1_000_000: "1M", 5_000_000: "5M"}
MARKERS = {"licanius_02": "o", "licanius_expanded": "o", "pandera": "s", "patito": "D", "framelaw": "^", "gx": "s", "soda": "D", "pyarrow": "^", "polars": "D",
           "licanius_rows": "o", "pydantic_batch": "s", "pydantic_discard": "^",
           "msgspec_batch": "D", "msgspec_discard": "v", "licanius_report": "o",
           "licanius_output": "s", "pydantic_report": "^", "pydantic_output": "D",
           "msgspec_report": "v", "msgspec_output": "P"}
DASHED = { "licanius_output", "pydantic_discard", "msgspec_discard", "pydantic_report", "msgspec_report"}
ARROW_SIZES = (100_000, 1_000_000, 5_000_000)
ROW_SIZES = (100_000, 500_000)


def value(data, scenario, engine, metric):
    if metric == "ms":
        return median_ms(data, scenario, engine)
    if metric == "MiB":
        return rss_mib(data, scenario, engine)
    records = grouped(data, "timing_runs", scenario, engine)
    capacities = {r["managed_bytes"] for r in records}
    if len(capacities) != 1:
        raise ValueError(f"Inconsistent managed workspace for {scenario}/{engine}")
    return capacities.pop()


def panel(data, title, sizes, scenarios, engines, metric, *, invalid=False, invalid_scenario="A-1M-invalid", invalid_label="all-invalid"):
    series = [
        {"engine": e, "label": LABELS[e], "values": [value(data, s, e, metric) for s in scenarios]}
        for e in engines
    ]
    extra = [
        {"engine": e, "label": LABELS[e], "value": value(data, invalid_scenario, e, metric)}
        for e in engines
    ] if invalid else []
    return {"title": title, "sizes": list(sizes), "scenarios": list(scenarios),
            "metric": metric, "series": series, "invalid": extra,
            "invalid_scenario": invalid_scenario, "invalid_label": invalid_label}


def chart_specs(data):
    a = tuple(f"A-{SIZE_NAMES[n]}-valid" for n in ARROW_SIZES)
    r = tuple(f"R-{SIZE_NAMES[n]}-valid" for n in ROW_SIZES)
    reports = value(data, "C-100K-0", "licanius_report", "B")
    outputs = value(data, "C-100K-0", "licanius_output", "B")
    for n in ROW_SIZES:
        for rate in (0, 10, 100):
            c = f"C-{SIZE_NAMES[n]}-{rate}"
            assert value(data, c, "licanius_report", "B") == reports
            assert value(data, c, "licanius_output", "B") == outputs
    def metric(scenario, engine, unit):
        return display(value(data, scenario, engine, unit), unit)

    arrow_time = value(data, "A-5M-valid", "licanius_02", "ms")
    highlights = {
        "arrow-runtime": [
            (metric("A-5M-valid", "licanius_02", "ms"), "Licanius · 5M valid rows"),
            (f"{value(data, 'A-5M-valid', 'pyarrow', 'ms') / arrow_time:.1f}×", "PyArrow / Licanius runtime · 5M"),
            (f"{value(data, 'A-5M-valid', 'polars', 'ms') / arrow_time:.1f}×", "Polars / Licanius runtime · 5M"),
        ],
        "arrow-memory": [
            (metric("A-5M-valid", "licanius_02", "B"), "Managed workspace · fixed schema"),
            (metric("A-5M-valid", "licanius_02", "MiB"), "Licanius sampled RSS · 5M"),
            (f"{value(data, 'A-5M-valid', 'pyarrow', 'MiB'):.3f} / {value(data, 'A-5M-valid', 'polars', 'MiB'):.3f}", "PyArrow / Polars · MiB RSS · 5M"),
        ],
        "python-rows": [
            (metric("R-500K-valid", "licanius_rows", "ms"), "Licanius report · 500K"),
            (metric("R-500K-valid", "licanius_rows", "MiB"), "Licanius sampled RSS · 500K"),
            (metric("R-500K-valid", "pydantic_batch", "MiB"), "Pydantic retained models · RSS · 500K"),
        ],
        "coercion-runtime": [
            (metric("C-500K-100", "licanius_report", "ms"), "Licanius report · 500K / 100%"),
            (metric("C-500K-100", "licanius_output", "ms"), "Licanius dict output · 500K / 100%"),
            (metric("C-500K-100", "msgspec_output", "ms"), "msgspec Struct list · 500K / 100%"),
        ],
        "coercion-memory": [
            (f"{reports:,} B", "Report-only managed workspace"),
            (f"{outputs:,} B", "Output staging managed workspace"),
            (metric("C-500K-100", "licanius_output", "MiB"), "Dict output sampled RSS · 500K / 100%"),
        ],
    }
    charts = [
        {"id": "arrow-runtime", "title": "Arrow validation runtime",
         "subtitle": "Prepared Arrow tables · full validation call · lower is faster",
         "caption": "Solid points = valid rows. Hollow diamonds = one measured all-invalid case at 1M rows (3M failed cells). "
                    "Licanius retains up to 100 ordered details; PyArrow and Polars count failures without those details.",
         "panels": [panel(data, "Runtime by row count", ARROW_SIZES, a, ARROW, "ms", invalid=True)]},
        {"id": "arrow-memory", "title": "Arrow memory as data grows",
         "subtitle": "Managed native capacity and sampled process RSS are different measurements",
         "caption": "Fixed three-field schema, cap 100. RSS is a separate first-call process sample; it can miss brief peaks. "
                    "Producer, input and Python allocations are outside managed native capacity.",
         "panels": [
             panel(data, "Licanius reserved workspace", ARROW_SIZES, a, ("licanius_02",), "B"),
             panel(data, "Sampled process RSS increase", ARROW_SIZES, a, ARROW, "MiB")]},
        {"id": "python-rows", "title": "Strict Python row validation",
         "subtitle": "100K → 500K prepared exact dictionaries · lower is better",
         "caption": "Licanius returns a bounded report. Peers construct models/Structs, either retained or discarded per row. "
                    "Valid input acceptance is measured; invalid-error obligations and returned representations differ.",
         "panels": [
             panel(data, "Validation runtime", ROW_SIZES, r, ROWS, "ms"),
             panel(data, "Sampled process RSS increase", ROW_SIZES, r, ROWS, "MiB")]},
        *[
            {"id": f"coercion-{kind}", "title": f"Optional coercion {kind}",
             "subtitle": "100K → 500K rows · matched string-conversion rates",
             "caption": ("Report-only and retained outputs are different operations. Percentages refer to rows with all four fields converted to strings."
                         if kind == "runtime" else
                         f"Managed native workspace: {reports:,} B report-only and {outputs:,} B output staging at every measured size/rate. "
                         "The chart shows separately sampled process RSS, including requested retained output; it is not the managed budget."),
             "panels": [panel(data, f"{rate}% of rows string-converted", ROW_SIZES,
                              tuple(f"C-{SIZE_NAMES[n]}-{rate}" for n in ROW_SIZES), COERCE, metric)
                        for rate in (0, 10, 100)]}
            for kind, metric in (("runtime", "ms"), ("memory", "MiB"))
        ],
    ]
    for chart in charts:
        chart["highlights"] = highlights[chart["id"]]
    return charts



EXPANDED_GROUPS = (
    ("polars", "pandera", "licanius_polars", "Pandera · UInt64 / UInt8 / Float64 · Polars"),
    ("patito", "patito", "licanius_polars", "Patito · UInt64 / UInt8 / Float64 · Polars"),
    ("polars", "framelaw", "licanius_wide", "FrameLaw · UInt64 / UInt64 / Float64 · Polars"),
    ("gx", "gx", "licanius_signed", "Great Expectations · Int64 / Int16 / Float64 · pandas vs Arrow"),
    ("soda", "soda", "licanius_signed", "Soda · Int64 / Int16 / Float64 · DuckDB vs Arrow"),
)


def expanded_specs(suites):
    # Each paired run retains its own Licanius observations and input layout.
    data = {"timing_runs": [], "rss_runs": []}
    for suite, peer, baseline, _ in EXPANDED_GROUPS:
        for group in data:
            for record in suites[suite][group]:
                if record["method"] not in (peer, baseline):
                    continue
                scenario = f"E-{peer}-{SIZE_NAMES[record['rows']]}-{record['scenario']}"
                data[group].append({"scenario": scenario,
                                    "engine": "licanius_expanded" if record["method"] == baseline else peer,
                                    "median_ns": round(record["median_seconds"]*1e9),
                                    "rss_external_delta_bytes": record["sampled_extra_rss_bytes"]})
    charts = []
    for title, slug, groups in (("DataFrame validation", "dataframe", EXPANDED_GROUPS[:3]),
                               ("Data-quality checks", "quality", EXPANDED_GROUPS[3:])):
        for kind, unit in (("runtime", "ms"), ("memory", "MiB")):
            panels = []
            highlights = []
            for _, peer, _, label in groups:
                scenarios = tuple(f"E-{peer}-{SIZE_NAMES[n]}-valid" for n in ARROW_SIZES)
                invalid_scenario = f"E-{peer}-1M-sparse_invalid"
                panels.append(panel(data, label, ARROW_SIZES, scenarios, ("licanius_expanded", peer), unit,
                                    invalid=True, invalid_scenario=invalid_scenario,
                                    invalid_label="1% rows invalid"))
                our = value(data, scenarios[-1], "licanius_expanded", unit)
                their = value(data, scenarios[-1], peer, unit)
                if unit == "ms" and slug == "dataframe":
                    highlights.append((f"{their/our:.1f}×", f"{LABELS[peer]} / Licanius runtime · 5M"))
                elif unit == "ms":
                    highlights.append((f"{their:.3f} ms", f"{LABELS[peer]} workflow · 5M"))
                else:
                    highlights.append((f"{our:.3f} / {their:.3f}", f"Licanius / {LABELS[peer]} · MiB · 5M"))
            if len(highlights) == 2:
                highlights.insert(0, ("1 worker", "Configured when backend supports it"))
            caption = ("Same prepared numeric values/ranges. Hollow diamonds: 1M rows with 1% invalid across all three fields. "
                       if unit == "ms" else "Hollow diamonds: 1M rows with 1% invalid. Sampled RSS increase can miss short peaks. ")
            caption += ("Frameworks use their own validation reports; Licanius returns bounded details. FrameLaw uses a wider age type."
                        if slug == "dataframe" else "pandas GX and DuckDB Soda perform broader check/report workflows; no equivalent ordered details. These are different native representations.")
            charts.append({"id": f"{slug}-{kind}", "title": f"{title} {kind}",
                           "subtitle": "100K → 5M varied prepared rows · separately paired by backend",
                           "caption": caption, "panels": panels, "highlights": highlights})
    return charts

def display(v, metric):
    return f"{v:,} B" if metric == "B" else f"{v:.3f} {metric}"


def style_for(engine):
    current = engine.startswith("licanius")
    return {"color": COLORS[engine], "linewidth": 3.0 if current else 1.9,
            "linestyle": "--" if engine in DASHED else "-", "marker": MARKERS[engine],
            "markersize": 7.5 if current else 6, "markeredgecolor": PANEL,
            "markeredgewidth": 1.0, "solid_capstyle": "round", "dash_capstyle": "round"}


def highlights_cards(fig, chart, height):
    left, width, gap = .048, .904, .012
    card_width = (width - 2 * gap) / 3
    bottom, card_height = 1 - 1.98 / height, .69 / height
    for index, (number, label) in enumerate(chart["highlights"]):
        x = left + index * (card_width + gap)
        card = FancyBboxPatch((x, bottom), card_width, card_height,
                              boxstyle="round,pad=0.003,rounding_size=0.012",
                              transform=fig.transFigure, facecolor=CARD,
                              edgecolor=BORDER, linewidth=.8, zorder=0)
        fig.add_artist(card)
        fig.text(x + .014, bottom + .43 / height, number, fontweight="bold",
                 fontsize=17 if len(number) > 14 else 20, color=MINT if index == 0 else INK,
                 va="center", ha="left")
        fig.text(x + .014, bottom + .16 / height, label, fontsize=8.8, color=MUTED,
                 va="center", ha="left")


def render_chart(chart, output, prefix, host):
    panels = chart["panels"]
    stem = f"{prefix}-{chart['id']}"
    matplotlib.rcParams["svg.hashsalt"] = stem
    # All positions are derived from a dimensional header/card and panel grid,
    # so the visual hierarchy is identical across one-, two- and three-panel graphics.
    panel_height = 2.18 if len(panels) > 1 else 2.52
    gap = .78
    header, footer = 2.93, 1.25
    height = header + len(panels) * panel_height + (len(panels) - 1) * gap + footer
    fig = plt.figure(figsize=(10.2, height), facecolor=BG)
    fig.text(.048, 1-.24/height, "●  LICANIUS  /  PERFORMANCE LAB", fontsize=8.5,
             color=MINT, fontweight="bold", va="center")
    fig.text(.948, 1-.24/height, "0.2.0  •  MEASURED EVIDENCE", fontsize=8.3,
             color=MUTED, ha="right", va="center", fontweight="bold")
    fig.text(.048, 1-.46/height, chart["title"], fontsize=22, fontweight="bold", color=INK, va="top")
    fig.text(.048, 1-1.03/height, chart["subtitle"], fontsize=10, color=MUTED, va="top")
    highlights_cards(fig, chart, height)
    engines = list(dict.fromkeys(s["engine"] for p in panels for s in p["series"]))
    if chart["id"] == "arrow-memory":
        engines = list(ARROW)
    legend = [Line2D([0], [0], label=LABELS[e], **style_for(e)) for e in engines]
    leg = fig.legend(handles=legend, loc="upper left", bbox_to_anchor=(.045, 1-2.10/height),
                     ncol=2 if len(legend) <= 4 else 3, frameon=False, fontsize=9.1,
                     columnspacing=1.35, handlelength=2.5, handletextpad=.55,
                     borderaxespad=0)
    for text in leg.get_texts():
        text.set_color(INK)
    hover = []
    series_ids = {}
    for index, p in enumerate(panels):
        top = height - header - index * (panel_height + gap)
        ax = fig.add_axes([.12, (top-panel_height)/height, .82, panel_height/height], facecolor=PANEL)
        sizes, metric = p["sizes"], p["metric"]
        ax.set_title(p["title"], loc="left", fontsize=11.5, fontweight="bold", pad=10, color=INK)
        if len(sizes) > 2:
            ax.set_xscale("log")
            ax.set_xlim(sizes[0] / 1.24, sizes[-1] * 1.24)
        else:
            margin = (sizes[-1] - sizes[0]) * .13
            ax.set_xlim(sizes[0]-margin, sizes[-1]+margin)
        ax.set_xticks(sizes, [SIZE_NAMES[n] for n in sizes])
        ax.xaxis.set_minor_formatter(NullFormatter())
        ax.set_xlabel("Rows validated · log scale" if len(sizes) > 2 else "Rows validated", color=MUTED, labelpad=7)
        vals = [v for s in p["series"] for v in s["values"]] + [s["value"] for s in p["invalid"]]
        if chart["id"].startswith("coercion-"):
            # Common y-domain for all conversion rates makes visual comparisons meaningful.
            vals = [v for related in panels for series in related["series"] for v in series["values"]]
        if metric == "B":
            highest = max(64*1024, ((max(vals)+16383)//16384)*16384)
            ax.set_ylim(0, highest)
            ax.set_yticks(range(0, highest+1, 16*1024))
            ax.set_ylabel("Managed KiB")
            ax.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x/1024:.0f}"))
        elif min(vals) > 0:
            span = math.log10(max(vals) / min(vals))
            ax.set_yscale("log")
            ax.set_ylim(min(vals)/1.65, max(vals)*1.60)
            ax.yaxis.set_major_locator(LogLocator(base=10, subs=(1.,) if span > 2.7 else (1., 2., 5.)))
            ax.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:g}"))
            ax.yaxis.set_minor_formatter(NullFormatter())
            ax.set_ylabel(f"{'Runtime' if metric == 'ms' else 'RSS increase'} ({metric}) · log")
        else:
            # Never replace a measured zero with an arbitrary positive epsilon.
            ax.set_ylim(0, max(vals)*1.2 if max(vals) else 1)
            ax.set_ylabel(f"{'Runtime' if metric == 'ms' else 'RSS increase'} ({metric})")
        ax.grid(True, axis="y", which="major", color=GRID, linewidth=.75, zorder=0)
        ax.grid(True, axis="x", which="major", color=GRID, linewidth=.55, alpha=.65, zorder=0)
        ax.set_axisbelow(True)
        for spine in ax.spines.values():
            spine.set_color(BORDER)
            spine.set_linewidth(.8)
        ax.tick_params(axis="both", which="both", length=0, colors=MUTED, pad=6, labelsize=9.5)
        for series in reversed(p["series"]):
            engine = series["engine"]
            gid = f"{stem}-series-{index}-{engine}"
            series_ids[gid] = engine
            ax.plot(sizes, series["values"], **style_for(engine), zorder=3, gid=gid)
        for series in p["invalid"]:
            engine = series["engine"]
            gid = f"{stem}-invalid-{index}-{engine}"
            series_ids[gid] = engine
            ax.scatter([1_000_000], [series["value"]], marker="D", s=90, facecolors="none",
                       edgecolors=COLORS[engine], linewidths=1.7, zorder=4, gid=gid)
        if chart["id"] == "arrow-runtime":
            for size, v in zip(sizes, p["series"][0]["values"]):
                ax.annotate(f"{v:.3f} ms", (size, v), xytext=(0, 10), textcoords="offset points",
                            ha="left" if size == sizes[0] else "right" if size == sizes[-1] else "center",
                            fontsize=10, fontweight="bold", color=MINT)
        if metric == "B":
            v = p["series"][0]["values"][-1]
            ax.annotate(f"{v:,} B", (sizes[-1], v), xytext=(0, 10), textcoords="offset points",
                        ha="right", fontsize=11, fontweight="bold", color=MINT)
        # Transparent regions cover each nearest measured size. They preserve all
        # exact points, including overlapping markers and unplotted shape details.
        boundaries = [ax.get_xlim()[0]] + [
            (a*b)**.5 if len(sizes)>2 else (a+b)/2 for a,b in zip(sizes,sizes[1:])
        ] + [ax.get_xlim()[1]]
        for j, size in enumerate(sizes):
            key = f"{stem}-hover-{index}-{j}"
            ax.axvspan(boundaries[j], boundaries[j+1], facecolor="none", edgecolor="none",
                       alpha=0, zorder=10, gid=key)
            entries = [{"engine": s["engine"], "scenario": p["scenarios"][j], "label": s["label"],
                        "value": s["values"][j], "text": display(s["values"][j], metric), "color": COLORS[s["engine"]]}
                       for s in p["series"]]
            if size == 1_000_000:
                entries.extend({"engine": s["engine"], "scenario": p["invalid_scenario"], "label": s["label"]+" · "+p["invalid_label"],
                                "value": s["value"], "text": display(s["value"], metric), "color": COLORS[s["engine"]]}
                               for s in p["invalid"])
            hover.append({"id": key, "chart": chart["id"], "heading": f"{p['title']} · {SIZE_NAMES[size]} rows",
                          "rows": size, "metric": metric, "entries": entries})
    # A footer stays separate from axes and encodes every qualification.
    fig.text(.048, .15/height, fill(chart["caption"] + " " + host +
             " Lines connect measured points only; no additional sizes were tested in this chart.", width=128),
             va="bottom", fontsize=8.1, color=MUTED, linespacing=1.35)
    output.mkdir(parents=True, exist_ok=True)
    fig.savefig(output / f"{stem}.png", dpi=180, facecolor=BG)
    svg = output / f"{stem}.svg"
    fig.savefig(svg, facecolor=BG, metadata={"Date": None})
    plt.close(fig)
    raw = svg.read_text(encoding="utf-8")
    # Preserve a sans-serif fallback on platforms without DejaVu installed.
    raw = raw.replace("font-family: 'DejaVu Sans';", "font-family: 'DejaVu Sans', Arial, sans-serif;")
    for gid, engine in series_ids.items():
        old = f'<g id="{gid}">'
        assert old in raw, f"SVG series not found: {gid}"
        raw = raw.replace(old, f'<g id="{gid}" data-engine="{engine}">', 1)
    for h in hover:
        tooltip = h["heading"] + "\n" + "\n".join(f"{e['label']}: {e['text']}" for e in h["entries"])
        old = f'<g id="{h["id"]}">'
        assert old in raw, f"Hover SVG region not found: {h['id']}"
        raw = raw.replace(old, f'<g id="{h["id"]}" data-hover-id="{h["id"]}" tabindex="0" role="img" '
                               f'aria-label="{html.escape(tooltip, quote=True)}"><title>{html.escape(tooltip)}</title>', 1)
    # Inline SVGs share the explorer's DOM. Namespace Matplotlib's generic IDs
    # (figure_1, axes_1, clip paths, markers) and their references across charts.
    local_ids = {i: f"{stem}-{i}" for i in re.findall(r' id="([^"]+)"', raw) if not i.startswith(stem)}
    raw = re.sub(r'(?P<prefix> id="|(?:xlink:)?href="#|url\(#)(?P<id>[^"\)]+)',
                 lambda m: m['prefix'] + local_ids.get(m['id'], m['id']), raw)
    raw = "\n".join(line.rstrip() for line in raw.splitlines()) + "\n"
    svg.write_text(raw, encoding="utf-8")
    return raw[raw.index("<svg"):], hover


HTML_STYLE = """
:root{color-scheme:dark;--bg:#091321;--surface:#0e1d2d;--card:#142a3c;--line:#2c425a;--ink:#f2f8fc;--muted:#b5c6d7;--mint:#4ee5d2}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:120px}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,-apple-system,BlinkMacSystemFont,sans-serif}
a{color:var(--mint)}button{font:inherit}button:focus-visible,a:focus-visible,summary:focus-visible{outline:3px solid var(--mint);outline-offset:3px}
main{max-width:1180px;margin:auto;padding:34px 24px 60px}header{position:relative;padding:32px 34px 28px;background:radial-gradient(ellipse at 95% 0%,#16484c 0%,transparent 47%),linear-gradient(115deg,#101d30,#122e41);border:1px solid var(--line);border-radius:22px}
.eyebrow{font-size:12px;letter-spacing:.16em;font-weight:750;color:var(--mint)}header h1{font-size:clamp(2rem,5vw,3.25rem);line-height:1.04;letter-spacing:-.055em;margin:12px 0 10px}header p{margin:6px 0;color:var(--muted);max-width:830px}.context{font-size:14px}
.hero-metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:22px 0 4px}.hero-metric{padding:13px 15px;background:#0b1c2ccc;border:1px solid #365263;border-radius:12px}.hero-metric strong{display:block;color:var(--mint);font-size:clamp(1.3rem,3vw,2rem);font-weight:760;line-height:1.14;letter-spacing:-.045em;font-variant-numeric:tabular-nums}.hero-metric span{display:block;color:var(--muted);font-size:12px;margin-top:6px}
.toolbar{position:sticky;top:0;z-index:15;background:#091321f5;border-bottom:1px solid var(--line);padding:13px 0 12px;backdrop-filter:blur(12px)}nav{display:flex;gap:7px;overflow-x:auto;padding:2px 3px 8px;scrollbar-width:thin;white-space:nowrap}nav a{color:var(--ink);border:1px solid #31495f;background:#112337;padding:6px 12px;border-radius:8px;text-decoration:none;font-size:14px;font-weight:620}nav a:hover{border-color:var(--mint);color:var(--mint)}
.focus-controls{display:flex;gap:6px;align-items:center;flex-wrap:wrap;padding:0 3px}.focus-label{font-size:12px;color:var(--muted);font-weight:650;margin-right:4px}.focus-controls button{font-size:12px;border:1px solid #344d65;border-radius:999px;background:transparent;color:var(--muted);padding:4px 10px;cursor:pointer}.focus-controls button[aria-pressed=true]{background:var(--mint);color:#09202a;border-color:var(--mint);font-weight:700}.focus-controls button:hover{border-color:var(--mint);color:var(--ink)}.focus-controls button[aria-pressed=true]:hover{color:#09202a}
section{margin:22px 0 26px;background:var(--surface);border:1px solid var(--line);border-radius:18px;padding:11px;box-shadow:0 10px 34px #0002}section svg{display:block;width:100%;height:auto;border-radius:11px}g[data-engine]{transition:opacity .16s ease}g[data-engine].dimmed{opacity:.13}
g[data-hover-id]{cursor:crosshair;outline:none}g[data-hover-id] path{fill:transparent!important;stroke:none!important;opacity:1!important;pointer-events:all}g[data-hover-id]:hover path,g[data-hover-id]:focus path{fill:#4ee5d213!important;stroke:#4ee5d2!important;stroke-width:.8!important}
#tooltip{position:fixed;z-index:30;max-width:min(480px,calc(100vw - 24px));max-height:calc(100vh - 24px);overflow:auto;pointer-events:none;background:#0a1928;color:var(--ink);border:1px solid #4c7085;border-radius:12px;padding:13px 16px;box-shadow:0 12px 30px #0007;font-size:13px}#tooltip strong{display:block;font-size:15px;margin-bottom:8px;color:var(--mint)}#tooltip .tip-row{display:grid;grid-template-columns:12px minmax(0,1fr) auto;gap:9px;align-items:center;margin:5px 0}#tooltip .tip-value{white-space:nowrap;font-weight:700;font-variant-numeric:tabular-nums}.swatch{display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--dot)}
.chart-actions{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;padding:9px 11px 4px}.chart-actions button{color:var(--mint);background:#11283a;border:1px solid #34576a;padding:7px 11px;border-radius:8px;font-size:13px;font-weight:650;cursor:pointer}.chart-actions button:hover{border-color:var(--mint)}.chart-actions .hint{font-size:12px;color:var(--muted)}
details{margin:5px 10px 8px;border:1px solid var(--line);border-radius:10px;background:#0c1b2a}summary{cursor:pointer;color:var(--ink);font-weight:650;padding:10px 13px}summary:hover{color:var(--mint)}.table-wrap{overflow:auto;max-height:480px}table{width:100%;border-collapse:collapse;font-size:13px;min-width:420px}td,th{padding:9px 12px;border-top:1px solid #263c50;text-align:left}thead th{position:sticky;top:0;background:#14283a;color:var(--muted);font-size:12px;letter-spacing:.02em}td:last-child,th:last-child{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}td .swatch{margin-right:7px}tbody tr:hover{background:#152a3c}.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
footer{color:var(--muted);text-align:center;font-size:13px;padding:8px 0}
@media(max-width:700px){main{padding:14px 10px 36px}header{padding:22px 18px;border-radius:15px}section{padding:4px;border-radius:12px;margin:16px 0}nav{gap:5px}.hero-metrics{gap:6px}.hero-metric{padding:10px}.hero-metric span{font-size:11px}.focus-controls{gap:5px}.focus-controls button{font-size:11px;padding:4px 7px}.chart-actions{padding:6px}.chart-actions .hint{font-size:11px}details{margin:5px 6px 7px}}
@media(max-width:450px){.hero-metrics{grid-template-columns:1fr}.hero-metric{display:flex;align-items:center;justify-content:space-between;gap:16px}.hero-metric span{margin:0;text-align:right}.toolbar{padding-top:8px}.focus-label{display:none}}
@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}g[data-engine]{transition:none}}
"""
HTML_SCRIPT = r"""
const data=JSON.parse(document.getElementById('chart-data').textContent);
const points=new Map(data.map(p=>[p.id,p]));
const tip=document.getElementById('tooltip');let active=null;
function show(el,event){
  const p=points.get(el.dataset.hoverId);
  if(active!==p.id){
    tip.replaceChildren();const heading=document.createElement('strong');heading.textContent=p.heading;tip.append(heading);
    for(const item of p.entries){
      const row=document.createElement('div'),dot=document.createElement('span'),name=document.createElement('span'),value=document.createElement('span');
      row.className='tip-row';dot.className='swatch';dot.style.setProperty('--dot',item.color);dot.setAttribute('aria-hidden','true');name.textContent=item.label;value.className='tip-value';value.textContent=item.text;row.append(dot,name,value);tip.append(row);
    }active=p.id;
  }
  tip.hidden=false;
  const r=el.getBoundingClientRect();const x=event?.clientX??(r.left+r.width/2),y=event?.clientY??(r.top+14);
  tip.style.left=Math.max(12,Math.min(x+15,window.innerWidth-tip.offsetWidth-12))+'px';
  tip.style.top=Math.max(12,Math.min(y+15,window.innerHeight-tip.offsetHeight-12))+'px';
}
function hide(){tip.hidden=true;active=null}
for(const el of document.querySelectorAll('[data-hover-id]')){
  el.addEventListener('pointerenter',e=>show(el,e));el.addEventListener('pointermove',e=>show(el,e));el.addEventListener('pointerleave',hide);
  el.addEventListener('focus',()=>show(el));el.addEventListener('blur',hide);el.addEventListener('click',e=>show(el,e));
}
document.addEventListener('keydown',e=>{if(e.key==='Escape')hide()});
const belongs=(engine,focus)=>focus==='all'||(focus==='arrow-peers'&&['pyarrow','polars'].includes(engine))||(focus==='dataframe'&&['pandera','patito','framelaw'].includes(engine))||(focus==='quality'&&['gx','soda'].includes(engine))||engine.startsWith(focus);
for(const button of document.querySelectorAll('[data-focus]'))button.addEventListener('click',()=>{
  hide();const focus=button.dataset.focus;
  for(const b of document.querySelectorAll('[data-focus]'))b.setAttribute('aria-pressed',String(b===button));
  for(const section of document.querySelectorAll('section[data-chart]')){
    const series=[...section.querySelectorAll('[data-engine]')];
    const applicable=series.some(el=>belongs(el.dataset.engine,focus));
    for(const el of series)el.classList.toggle('dimmed',applicable&&!belongs(el.dataset.engine,focus));
  }
});
function csvField(value){return '"'+String(value).replaceAll('"','""')+'"'}
for(const button of document.querySelectorAll('[data-export]'))button.addEventListener('click',()=>{
  const chart=button.dataset.export;
  const rows=[['workload','scenario','engine','implementation','value','unit']];
  for(const p of data.filter(point=>point.chart===chart))for(const e of p.entries)rows.push([p.heading,e.scenario,e.engine,e.label,e.value,p.metric]);
  const url=URL.createObjectURL(new Blob([rows.map(row=>row.map(csvField).join(',')).join('\n')+'\n'],{type:'text/csv;charset=utf-8'}));
  const a=document.createElement('a');a.href=url;a.download='licanius-'+chart+'.csv';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
});
"""


def explorer(output, prefix, charts, rendered, host):
    all_hover = [p for _, group in rendered for p in group]
    sections = []
    for chart, (svg, points) in zip(charts, rendered):
        rows = "".join(f"<tr><td>{html.escape(p['heading'])}</td><td><span class='swatch' style='--dot:{e['color']}' aria-hidden='true'></span>{html.escape(e['label'])}</td>"
                       f"<td>{html.escape(e['text'])}</td></tr>" for p in points for e in p["entries"])
        chart_id = chart["id"]
        title = html.escape(chart["title"])
        sections.append(f'<section id="{chart_id}" data-chart="{chart_id}" aria-labelledby="{chart_id}-title">'
                        f'<h2 id="{chart_id}-title" class="sr-only">{title}</h2>{svg}'
                        f'<div class="chart-actions"><span class="hint">Hover, tap, or use Tab to inspect a measured point.</span>'
                        f'<button type="button" data-export="{chart_id}">Download exact values (CSV)</button></div>'
                        '<details><summary>View exact measured values</summary><div class="table-wrap">'
                        '<table><thead><tr><th scope="col">Workload</th><th scope="col">Implementation</th><th scope="col">Value</th></tr></thead>'
                        f'<tbody>{rows}</tbody></table></div></details></section>')
    nav = "".join(f'<a href="#{c["id"]}">{html.escape(c["title"])}</a>' for c in charts)
    filters = "".join(f'<button type="button" data-focus="{key}" aria-pressed="{str(key == "all").lower()}">{label}</button>'
                      for key, label in (("all", "All series"), ("licanius", "Licanius"),
                                         ("arrow-peers", "Arrow peers"), ("pydantic", "Pydantic"), ("msgspec", "msgspec"),
                                         ("dataframe", "DataFrame peers"), ("quality", "Quality peers")))
    hero_metrics = [charts[0]["highlights"][0], charts[1]["highlights"][0], charts[2]["highlights"][0]]
    cards = "".join(f'<div class="hero-metric"><strong>{html.escape(number)}</strong><span>{html.escape(label)}</span></div>'
                    for number, label in hero_metrics)
    payload = json.dumps(all_hover, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Licanius · Benchmark explorer</title><style>{HTML_STYLE}</style></head>
<body><main><header><div class="eyebrow">LICANIUS  /  PERFORMANCE LAB</div><h1>Measured performance.</h1>
<p>Compare validation speed, managed workspace and sampled process memory across the tested dataset sizes and conversion rates.</p>
<p class="context">{html.escape(host)} Local release-profile build measured before publication; synthetic workloads. Output and error-reporting semantics differ.</p>
<div class="hero-metrics">{cards}</div></header>
<div class="toolbar"><nav aria-label="Benchmark charts">{nav}</nav><div class="focus-controls" role="group" aria-label="Highlight implementation"><span class="focus-label">Highlight:</span>{filters}</div></div>
{''.join(sections)}<footer>Only measured points are shown. Managed workspace is not process RAM; sampled RSS may miss brief peaks.</footer></main>
<div id="tooltip" role="tooltip" hidden></div><script type="application/json" id="chart-data">{payload}</script>
<script>{HTML_SCRIPT}</script></body></html>
"""
    (output / f"{prefix}-explorer.html").write_text(doc, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--prefix", default="phase-0.2.0-lines")
    parser.add_argument("--expanded", type=Path, help="Expanded paired benchmark JSON")
    args = parser.parse_args()
    data = json.loads(args.input.read_text(encoding="utf-8"))
    host = f"{data['cpu_model']} · {data['processes_per_timing_case']} fresh timing processes per point; separate first-call RSS samples."
    setup_plot()
    charts = chart_specs(data)
    if args.expanded:
        charts.extend(expanded_specs(json.loads(args.expanded.read_text(encoding="utf-8"))))
    rendered = [render_chart(c, args.output, args.prefix, host) for c in charts]
    explorer(args.output, args.prefix, charts, rendered, host)


if __name__ == "__main__":
    main()
