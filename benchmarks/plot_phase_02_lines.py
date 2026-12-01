#!/usr/bin/env python3
"""Render immutable size-based README charts and a self-contained hover explorer."""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
from textwrap import fill

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter

from plot_phase_02 import COLORS, LABELS, BG, INK, MUTED, GRID, grouped, median_ms, rss_mib, setup_plot

LABELS = {**LABELS, "licanius_02": "Licanius 0.2.0 candidate"}

ARROW = ("licanius_02", "licanius_01", "pyarrow", "polars")
ROWS = ("licanius_rows", "pydantic_discard", "pydantic_batch", "msgspec_discard", "msgspec_batch")
COERCE = ("licanius_report", "licanius_output", "pydantic_report", "pydantic_output", "msgspec_report", "msgspec_output")
SIZE_NAMES = {100_000: "100K", 500_000: "500K", 1_000_000: "1M", 5_000_000: "5M"}
MARKERS = {"licanius_01": "s", "licanius_02": "o", "pyarrow": "^", "polars": "D",
           "licanius_rows": "o", "pydantic_batch": "s", "pydantic_discard": "^",
           "msgspec_batch": "D", "msgspec_discard": "v", "licanius_report": "o",
           "licanius_output": "s", "pydantic_report": "^", "pydantic_output": "D",
           "msgspec_report": "v", "msgspec_output": "P"}
DASHED = {"licanius_01", "pydantic_discard", "msgspec_discard", "pydantic_report", "msgspec_report"}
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


def panel(data, title, sizes, scenarios, engines, metric, *, invalid=False):
    series = [
        {"engine": e, "label": LABELS[e], "values": [value(data, s, e, metric) for s in scenarios]}
        for e in engines
    ]
    extra = [
        {"engine": e, "label": LABELS[e], "value": value(data, "A-1M-invalid", e, metric)}
        for e in engines
    ] if invalid else []
    return {"title": title, "sizes": list(sizes), "scenarios": list(scenarios),
            "metric": metric, "series": series, "invalid": extra}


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
    return [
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


def display(v, metric):
    return f"{v:,} B" if metric == "B" else f"{v:.3f} {metric}"


def style_for(engine):
    return {"color": COLORS[engine], "linewidth": 2.7 if engine.startswith("licanius") and engine != "licanius_01" else 1.9,
            "linestyle": "--" if engine in DASHED else "-", "marker": MARKERS[engine],
            "markersize": 7.5 if engine.startswith("licanius") else 6, "markeredgecolor": "white", "markeredgewidth": 0.8}


def render_chart(chart, output, prefix, host):
    panels = chart["panels"]
    stem = f"{prefix}-{chart['id']}"
    matplotlib.rcParams["svg.hashsalt"] = stem
    fig, axes = plt.subplots(len(panels), 1, figsize=(9.4, 5.7 if len(panels) == 1 else 3.2 * len(panels) + 2.3),
                             facecolor=BG, squeeze=False)
    axes = axes[:, 0]
    fig.text(.06, .965, chart["title"], fontsize=22, fontweight="bold", color=INK, va="top")
    fig.text(.06, .90 if len(panels) == 1 else .923, chart["subtitle"], fontsize=10.5, color=MUTED, va="top")
    engines = list(dict.fromkeys(s["engine"] for p in panels for s in p["series"]))
    if len(panels) == 2 and chart["id"] == "arrow-memory":
        engines = list(ARROW)
    legend = [Line2D([0], [0], label=LABELS[e], **style_for(e)) for e in engines]
    fig.legend(handles=legend, loc="upper left", bbox_to_anchor=(.045, .858 if len(panels)==1 else .891),
               ncol=2 if len(legend) <= 4 else 3, frameon=False, fontsize=9, columnspacing=1.2,
               handlelength=2.6, handletextpad=.6)
    fig.subplots_adjust(left=.12, right=.96, top=.70 if len(panels)==1 else .80,
                        bottom=.20 if len(panels)==1 else (.18 if len(panels)==2 else .15), hspace=.49 if len(panels)>1 else 0)
    hover = []
    for index, (ax, p) in enumerate(zip(axes, panels)):
        sizes = p["sizes"]
        metric = p["metric"]
        ax.set_title(p["title"], loc="left", fontsize=12, fontweight="bold", pad=10)
        # Use actual row counts, with logarithmic spacing only for the three Arrow sizes.
        if len(sizes) > 2:
            ax.set_xscale("log")
            ax.set_xlim(sizes[0] / 1.2, sizes[-1] * 1.2)
        else:
            margin = (sizes[-1] - sizes[0]) * .12
            ax.set_xlim(sizes[0]-margin, sizes[-1]+margin)
        ax.set_xticks(sizes, [SIZE_NAMES[n] for n in sizes])
        ax.xaxis.set_minor_formatter(NullFormatter())
        ax.set_xlabel("Rows validated · log scale" if len(sizes) > 2 else "Rows validated", color=MUTED)
        vals = [v for s in p["series"] for v in s["values"]] + [s["value"] for s in p["invalid"]]
        if chart["id"].startswith("coercion-"):
            vals = [v for related in panels for series in related["series"] for v in series["values"]]
        if metric == "B":
            highest = max(64*1024, ((max(vals)+16383)//16384)*16384)
            ax.set_ylim(0, highest)
            ax.set_yticks(range(0, highest+1, 16*1024))
            ax.set_ylabel("Managed KiB")
            ax.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x/1024:.0f}"))
        elif min(vals) > 0:
            ax.set_yscale("log")
            ax.set_ylim(min(vals)/1.50, max(vals)*1.55)
            ax.yaxis.set_major_locator(LogLocator(base=10, subs=(1.,2.,5.)))
            ax.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:g}"))
            ax.yaxis.set_minor_formatter(NullFormatter())
            ax.set_ylabel(f"{'Runtime' if metric=='ms' else 'RSS increase'} ({metric}) · log")
        else:
            # Zero observations cannot be placed on a logarithmic scale.
            ax.set_ylim(0, max(vals)*1.2 if max(vals) else 1)
            ax.set_ylabel(f"{'Runtime' if metric=='ms' else 'RSS increase'} ({metric})")
        ax.grid(True, which="major", color=GRID, linewidth=.85, zorder=0)
        ax.set_axisbelow(True)
        ax.spines[["top", "right"]].set_visible(False)
        ax.spines[["left", "bottom"]].set_color(GRID)
        ax.tick_params(axis="both", which="both", length=0, colors=MUTED)
        for s in reversed(p["series"]):
            ax.plot(sizes, s["values"], **style_for(s["engine"]), zorder=3)
        for s in p["invalid"]:
            ax.scatter([1_000_000], [s["value"]], marker="D", s=85, facecolors="none",
                       edgecolors=COLORS[s["engine"]], linewidths=1.8, zorder=4)
        if chart["id"] == "arrow-runtime":
            for size, v in zip(sizes, p["series"][0]["values"]):
                ax.annotate(f"{v:.3f} ms", (size, v), xytext=(0, 13), textcoords="offset points",
                            ha="left" if size == sizes[0] else "right" if size == sizes[-1] else "center",
                            fontsize=10, fontweight="bold", color=COLORS["licanius_02"])
        if metric == "B":
            v = p["series"][0]["values"][-1]
            ax.annotate(f"{v:,} B", (sizes[-1], v), xytext=(0, 12), textcoords="offset points",
                        ha="right", fontsize=11, fontweight="bold", color=COLORS["licanius_02"])
        # Transparent regions cover each nearest measured size. SVG/HTML tooltips use all
        # exact measurements for that size, so overlapping markers remain inspectable.
        boundaries = [ax.get_xlim()[0]] + [
            (a*b)**.5 if len(sizes)>2 else (a+b)/2 for a,b in zip(sizes,sizes[1:])
        ] + [ax.get_xlim()[1]]
        for j, size in enumerate(sizes):
            key = f"{stem}-hover-{index}-{j}"
            ax.axvspan(boundaries[j], boundaries[j+1], facecolor="none", edgecolor="none",
                       alpha=0, zorder=10, gid=key)
            entries = [{"engine": s["engine"], "scenario": p["scenarios"][j], "label": s["label"], "value": s["values"][j], "text": display(s["values"][j],metric)}
                       for s in p["series"]]
            if size == 1_000_000:
                entries.extend({"engine": s["engine"], "scenario": "A-1M-invalid", "label": s["label"]+" · all-invalid", "value": s["value"],
                                "text": display(s["value"],metric)} for s in p["invalid"])
            hover.append({"id":key,"heading":f"{p['title']} · {SIZE_NAMES[size]} rows","rows":size,
                          "metric":metric,"entries":entries})
    fig.text(.06, .025, fill(chart["caption"] + " " + host + " Lines connect measured points only; no additional sizes were tested in this chart.",
                            width=112), va="bottom", fontsize=8.3, color=MUTED)
    output.mkdir(parents=True, exist_ok=True)
    fig.savefig(output/f"{stem}.png", dpi=180, facecolor=BG, bbox_inches="tight")
    svg = output/f"{stem}.svg"
    fig.savefig(svg, facecolor=BG, bbox_inches="tight", metadata={"Date":None})
    plt.close(fig)
    raw = svg.read_text(encoding="utf-8")
    for h in hover:
        tooltip = h["heading"] + "\n" + "\n".join(f"{e['label']}: {e['text']}" for e in h["entries"])
        old = f'<g id="{h["id"]}">'
        assert old in raw, f"Hover SVG region not found: {h['id']}"
        raw = raw.replace(old, f'<g id="{h["id"]}" data-hover-id="{h["id"]}" tabindex="0" role="img" '
                               f'aria-label="{html.escape(tooltip, quote=True)}"><title>{html.escape(tooltip)}</title>', 1)
    svg.write_text("\n".join(line.rstrip() for line in raw.splitlines())+"\n", encoding="utf-8")
    return raw[raw.index("<svg"):], hover


HTML_STYLE = """
*{box-sizing:border-box}body{margin:0;background:#edf2f6;color:#172536;font:16px/1.55 system-ui,sans-serif}
main{max-width:1020px;margin:auto;padding:30px 18px}header{padding:25px 28px;background:#172536;color:#fff;border-radius:17px}
header h1{font-size:clamp(1.65rem,4vw,2.6rem);margin:0 0 8px}header p{margin:6px 0;color:#dce8ef}
nav{display:flex;flex-wrap:wrap;gap:10px;padding:16px 0}nav a{background:white;color:#087f8c;border:1px solid #b3cbd0;padding:6px 12px;border-radius:20px;text-decoration:none}
section{margin:16px 0;background:#f4f7fb;border:1px solid #d8e0e9;border-radius:15px;padding:14px;box-shadow:0 5px 18px #1725360b}
section svg{display:block;width:100%;height:auto}g[data-hover-id]{cursor:crosshair;outline:none}
g[data-hover-id] path{fill:transparent!important;stroke:none!important;opacity:1!important;pointer-events:all}
g[data-hover-id]:hover path,g[data-hover-id]:focus path{fill:#087f8c12!important;stroke:#087f8c!important;stroke-width:.7!important}
#tooltip{position:fixed;z-index:20;max-width:min(390px,calc(100vw - 24px));max-height:calc(100vh - 24px);overflow:auto;pointer-events:none;background:#172536;color:white;border:1px solid #6a93a0;border-radius:10px;padding:12px 15px;box-shadow:0 8px 26px #17253644;font-size:13px}
#tooltip strong{display:block;font-size:14px;margin-bottom:8px}#tooltip div{display:flex;gap:20px;justify-content:space-between;margin:3px 0}#tooltip span:last-child{white-space:nowrap;font-weight:600;color:#bceced}
details{padding:8px 14px}summary{cursor:pointer;color:#087f8c;font-weight:650}
table{width:100%;border-collapse:collapse;font-size:14px;margin:10px 0}td,th{padding:6px;border-bottom:1px solid #d8e0e9;text-align:left}td:last-child{text-align:right}
@media(max-width:600px){main{padding:12px 6px}section{padding:4px}header{padding:18px}nav{padding:10px}}
"""
HTML_SCRIPT = """
const data=JSON.parse(document.getElementById('chart-data').textContent);
const points=new Map(data.map(p=>[p.id,p]));
const tip=document.getElementById('tooltip');
function show(el,event){
  const p=points.get(el.dataset.hoverId);
  tip.replaceChildren();
  const heading=document.createElement('strong');heading.textContent=p.heading;tip.append(heading);
  for(const item of p.entries){
    const row=document.createElement('div'),name=document.createElement('span'),value=document.createElement('span');
    name.textContent=item.label;value.textContent=item.text;row.append(name,value);tip.append(row);
  }
  tip.hidden=false;
  const r=el.getBoundingClientRect();
  const x=event?.clientX??(r.left+r.width/2),y=event?.clientY??(r.top+14);
  tip.style.left=Math.max(12,Math.min(x+15,window.innerWidth-tip.offsetWidth-12))+'px';
  tip.style.top=Math.max(12,Math.min(y+15,window.innerHeight-tip.offsetHeight-12))+'px';
}
for(const el of document.querySelectorAll('[data-hover-id]')){
  el.addEventListener('pointerenter',e=>show(el,e));
  el.addEventListener('pointermove',e=>show(el,e));
  el.addEventListener('pointerleave',()=>tip.hidden=true);
  el.addEventListener('focus',()=>show(el));
  el.addEventListener('blur',()=>tip.hidden=true);
  el.addEventListener('click',e=>show(el,e));
}
document.addEventListener('keydown',e=>{if(e.key==='Escape')tip.hidden=true});
"""


def explorer(output, prefix, charts, rendered, host):
    all_hover = [p for _, group in rendered for p in group]
    sections = []
    for chart, (svg, points) in zip(charts, rendered):
        rows = "".join(f"<tr><td>{html.escape(p['heading'])}</td><td>{html.escape(e['label'])}</td>"
                       f"<td>{html.escape(e['text'])}</td></tr>" for p in points for e in p["entries"])
        sections.append(f'<section id="{chart["id"]}">{svg}<details><summary>View exact measured values</summary>'
                        f'<table><thead><tr><th>Workload</th><th>Implementation</th><th>Value</th></tr></thead>'
                        f'<tbody>{rows}</tbody></table></details></section>')
    nav = "".join(f'<a href="#{c["id"]}">{html.escape(c["title"])}</a>' for c in charts)
    payload = json.dumps(all_hover, ensure_ascii=False, separators=(",",":")).replace("<","\\u003c")
    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Licanius · Benchmark explorer</title><style>{HTML_STYLE}</style></head>
<body><main><header><h1>Licanius · Benchmark explorer</h1>
<p>{html.escape(host)}. Local release-profile candidate; synthetic workloads, not published-wheel certification.</p>
<p>Hover or tap any measured-size region to compare all implementations. Keyboard users can tab to a region. Exact values are also available in each table.</p>
</header><nav aria-label="Charts">{nav}</nav>{''.join(sections)}</main>
<div id="tooltip" role="tooltip" hidden></div><script type="application/json" id="chart-data">{payload}</script>
<script>{HTML_SCRIPT}</script></body></html>
"""
    (output/f"{prefix}-explorer.html").write_text(doc, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--prefix", default="phase-0.2.0-lines")
    args = parser.parse_args()
    data = json.loads(args.input.read_text(encoding="utf-8"))
    host = f"{data['cpu_model']} · {data['processes_per_timing_case']} fresh timing processes per point; separate first-call RSS samples."
    setup_plot()
    charts = chart_specs(data)
    rendered = [render_chart(c, args.output, args.prefix, host) for c in charts]
    explorer(args.output, args.prefix, charts, rendered, host)


if __name__ == "__main__":
    main()
