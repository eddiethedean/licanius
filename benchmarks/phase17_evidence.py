"""Validate the raw 17B trials, compact them without dropping warmups, and draw the release charts."""
import argparse
from collections import defaultdict
import gzip
import json
from pathlib import Path
from statistics import median, quantiles

ROOT = Path(__file__).resolve().parents[1]
NAME = "phase-0.17-macos-arm64.json.gz"
KEYS = ("host", "rows", "layout", "mode", "density", "values", "ignored", "buffers", "table")


def logical_bytes(case):
    """Payload bytes for the fixture, excluding validity, offsets and view descriptors."""
    n, layout = case["rows"], case["layout"]
    if layout == "Null":
        return 0
    if layout in ("Float16", "FixedSizeBinary"):
        return 2 * n
    # Each failing row replaces a 13-byte token at an odd index, except
    # for a dense scan, which replaces every token regardless of position.
    if case["density"] == "dense":
        return 3 * n
    length = {"inline": 12, "mixed": 12.5}.get(case["values"], 13)
    payload = int(length * n) - 10 * case["count"]
    return payload + (13 * n if case.get("ignored") else 0)


def collect(directory):
    trials = defaultdict(list)
    for group, count in (("run", 156), ("controls", 33), ("invalid", 108)):
        first_keys = None
        for pass_id in range(1, 4):
            path = directory / f"{group}-{pass_id}.jsonl"
            grouped = defaultdict(list)
            for line in path.read_text().splitlines():
                entry = json.loads(line)
                grouped[tuple(entry.get(k) for k in KEYS)].append(entry)
            if len(grouped) != 2 * count or (first_keys is not None and grouped.keys() != first_keys):
                raise ValueError(f"Incomplete matrix in {path}")
            first_keys = set(grouped)
            for key, samples in grouped.items():
                if [s["iteration"] for s in samples] != list(range(7)):
                    raise ValueError(f"Missing samples for {key}")
                if [s["warmup"] for s in samples] != [True] * 2 + [False] * 5:
                    raise ValueError(f"Unexpected warmup flags for {key}")
                trials[key].append(samples)
    results = []
    for key, passes in trials.items():
        if len(passes) != 3:
            raise ValueError(f"Need three independent runs of {key}")
        static = [{k: v for k, v in s.items() if k not in ("iteration", "warmup", "elapsed_ns")}
                  for samples in passes for s in samples]
        case = static[0]
        if any(s != case for s in static):
            raise ValueError(f"Fixture or result changed across calls for {key}")
        n = case["rows"]
        count = {"valid": 0, "dense": n, "sparse": n // 1000, "late": 1}[case["density"]]
        if count != case["count"] or case["output_value_bytes"] != (
            n * 8 if case["mode"] == "normalize" and not count else 0
        ):
            raise ValueError(f"Unexpected count or output for {key}")
        python = ("python", *key[1:])
        node = ("node-table" if case.get("table") else "node", *key[1:])
        if python not in trials or node not in trials:
            raise ValueError(f"Missing runtime for {key}")
        if trials[node][0][0]["ipc_sha256"] != trials[python][0][0]["ipc_sha256"]:
            raise ValueError(f"Unmatched stream for {key}")
        times = [[s["elapsed_ns"] for s in samples] for samples in passes]
        measured = [ns for batch in times for ns in batch[2:]]
        results.append(dict(case, logical_payload_bytes=logical_bytes(case), elapsed_ns=times,
                            median_ns=median(measured), min_ns=min(measured), max_ns=max(measured),
                            p90_ns=quantiles(measured, n=10, method="inclusive")[8]))
    return results


def check_evidence(evidence):
    """Keep release metadata and measurements tied to one complete review."""
    for name in ("python_rust", "npm"):
        manifest = evidence[name]["contents"]
        if any(manifest[field] != evidence[field] for field in ("version", "commit")):
            raise ValueError(f"{name} manifest does not match the candidate")
    if len(evidence["comparisons"]) != 20 or not evidence["roundtrip"]["cases"]:
        raise ValueError("Missing inherited controls or producer cases")
    expected = {(host, n, i) for host in ("python", "node")
                for n in (100_000, 1_000_000, 5_000_000) for i in range(3)}
    if {(r["host"], r["rows"], r["rep"]) for r in evidence["rss"]} != expected:
        raise ValueError("Missing RSS trials")
    for trial in evidence["rss"]:
        if trial["samples"][0] != trial["baseline"] or max(trial["samples"]) != trial["peak"]:
            raise ValueError("Inconsistent RSS measurement")
    by_size = defaultdict(dict)
    for case in evidence["cases"]:
        key = tuple(case.get(k) for k in KEYS if k != "rows")
        by_size[key][case["rows"]] = case["managed_bytes"]
    if len(by_size) != 198 or any(set(group) != {100_000, 1_000_000, 5_000_000} for group in by_size.values()):
        raise ValueError("Missing workload or size")


def chart(cases, host):
    title = "Python · Arrow table" if host == "python" else "Node.js · IPC stream"
    data = {c["layout"]: c for c in cases if c["host"] == host and c["rows"] == 1_000_000
            and c["mode"] == "strict" and c["density"] == "sparse" and not c.get("ignored")
            and not c.get("table") and c["values"] == "mixed"}
    layouts = ("Utf8", "LargeUtf8", "Utf8View", "Binary", "LargeBinary", "BinaryView")
    scale = 455 / max(data[k]["p90_ns"] for k in layouts)
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="880" height="446" viewBox="0 0 880 446" '
           'role="img" aria-labelledby="title description">',
           f'<title id="title">{title} · Licanius 0.17.0</title>',
           '<desc id="description">Median milliseconds for one million rows. A tick marks the 90th percentile.</desc>',
           '<rect width="880" height="446" rx="12" fill="#f5faf9"/>',
           '<g font-family="system-ui, sans-serif" fill="#173542">']

    def text(x, y, label, size=16, weight=400):
        svg.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}">{label}</text>')

    text(28, 36, title + "   /   0.17.0 candidate", 17, 600)
    text(28, 75, "Strict validation of one million rows", 29, 700)
    text(28, 105, "1,000 length failures · first 100 retained · one worker · 15 measured calls")
    for i, layout in enumerate(layouts):
        y = 132 + i * 38 + (14 if i >= 3 else 0)
        row = data[layout]
        color = "#00786e" if layout.endswith("View") else "#426384"
        width = row["median_ns"] * scale
        tick = 174 + row["p90_ns"] * scale
        text(28, y + 16, layout, 16, 500)
        svg.append(f'<rect x="174" y="{y}" width="{width:.2f}" height="20" fill="{color}" rx="3"/>')
        svg.append(f'<path d="M{tick:.2f} {y-2}v24" stroke="#152e3c" stroke-width="2"/>')
        text(661, y + 16, f'{row["median_ns"]/1e6:.2f} ms', 16, 600)
        text(762, y + 16, f'{row["p90_ns"]/1e6:.2f}', 16)
    text(28, 399, "Bars show median time. Ticks and the final column show p90 in milliseconds.", 15)
    text(28, 424, "Apple M4 Pro · macOS arm64 · mixed 12- and 13-byte values · lower is faster", 15)
    return "\n".join(svg + ["</g></svg>", ""])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Raw JSONL passes and evidence metadata")
    args = parser.parse_args()
    evidence = json.loads((args.directory / "metadata.json").read_text())
    evidence["cases"] = collect(args.directory)
    check_evidence(evidence)
    payload = json.dumps(evidence, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    (ROOT / "docs/benchmark-results" / NAME).write_bytes(gzip.compress(payload, mtime=0))
    for host in ("python", "node"):
        path = ROOT / f"docs/benchmark-graphics/phase-0.17-{host}.svg"
        path.write_text(chart(evidence["cases"], host), encoding="utf-8")


if __name__ == "__main__":
    main()
