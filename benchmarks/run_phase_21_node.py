"""Phase 0.21 Node V6. Use a fresh directory with installed licanius and
csv-parse@6.1.0 in node_modules. Prepare fixtures with run_phase_21.py DIR
prepare and copy order.json from check_phase_21.py into DIR. Run this file
with DIR and an empty results directory using Python 3.11+ with psutil.
"""

import hashlib
import json
import os
import select
import statistics
import subprocess
import sys
import time
from pathlib import Path

import psutil

WORKER = Path(__file__).with_name("run_phase_21.cjs").resolve()
PRIMARY = [
    ("validate", "plain-valid"),
    ("validate", "quoted-sparse"),
    ("normalize", "plain-valid"),
    ("normalize", "quoted-valid"),
    ("filter", "stride-1009"),
    ("filter", "stride-2"),
]
CONTROLS = [
    ("validate", "dense-invalid"),
    ("normalize", "late-invalid"),
    ("validate", "alternate"),
    ("typed", "plain-valid"),
    ("typed", "quoted-valid"),
    ("typed", "alternate"),
]
NATIVE = [
    ("typed", "quoted-sparse"),
    ("slowRows", "alternate"),
    ("slowBytes", "stride-1009"),
]
PARSING = [("parse", f) for f in ("plain-valid", "quoted-valid")]
CASES = PRIMARY + CONTROLS + NATIVE + PARSING


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def command(root, *args):
    return ["node", "--expose-gc", str(WORKER), str(root), *map(str, args)]


def invoke(root, *args):
    return json.loads(subprocess.check_output(command(root, *args)))


def memory(root, op, fixture, method):
    with subprocess.Popen(
        command(root, "rss", op, fixture, method),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as child:
        assert child.stdout.readline().strip() == "ready"
        proc = psutil.Process(child.pid)
        peak = baseline = proc.memory_info().rss
        print("run", file=child.stdin, flush=True)
        count = 0
        while not select.select([child.stdout], [], [], 0.001)[0]:
            peak = max(peak, proc.memory_info().rss)
            count += 1
        peak = max(peak, proc.memory_info().rss)
        stats = json.loads(child.stdout.readline())
        print("end", file=child.stdin, flush=True)
        assert child.wait() == 0 and count > 0
    return dict(
        stats,
        baselineBytes=baseline,
        sampledPeakBytes=peak,
        deltaBytes=peak - baseline,
        polls=count,
    )


def spread(values):
    values = sorted(values)
    return {
        "min": values[0],
        "median": statistics.median(values),
        "p90": values[(9 * len(values) - 1) // 10],
        "max": values[-1],
    }


def methods(case):
    if case in PARSING:
        return ["arrays", "objects"]
    return ["native"] if case in NATIVE else ["native", "control"]


def summarize(case, record):
    rows = [s for run in record["timings"] for s in run["samples"]]
    assert len(rows) == 15
    result = {}
    for method in methods(case):
        stats = result[method] = {
            "seconds": spread([s[method]["time"] for s in rows]),
            "memory": {
                k: statistics.median(run[method][k] for run in record["rss"])
                for k in (
                    "baselineBytes",
                    "sampledPeakBytes",
                    "deltaBytes",
                    "highWaterBytes",
                )
            },
        }
        if "first" in rows[0][method]:
            stats["firstSeconds"] = spread([s[method]["first"] for s in rows])
        if "managedBytes" in rows[0][method]:
            stats["managedBytes"] = max(s[method]["managedBytes"] for s in rows)
    if "control" in result and case[0] != "typed":
        result["paired"] = spread(
            [s["control"]["time"] / s["native"]["time"] for s in rows]
        )
    return result


def save(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def main(root, out):
    if not __debug__:
        raise RuntimeError("Python assertions required")
    out.mkdir(exist_ok=True, parents=True)
    fixtures = json.loads((root / "fixtures.json").read_text())
    for name, expected in fixtures.items():
        assert digest(root / name) == expected["sha256"], name
    modules = root / "node_modules"
    packages = {
        name: json.loads((modules / name / "package.json").read_text())["version"]
        for name in ["licanius", "csv-parse"]
    }
    assert packages["csv-parse"] == "6.1.0"
    env = {
        "fixtures": fixtures,
        "packages": packages,
        "probes": invoke(root, "probe"),
        "node": subprocess.check_output(["node", "--version"], text=True).strip(),
        "load": os.getloadavg(),
        "psutil": psutil.__version__,
        "sha256": {
            p.name: digest(p) for p in [WORKER, Path(__file__), root / "order.json"]
        },
    }
    save(out / "run.json", env)
    summary = {}
    for case in CASES:
        name = "-".join(case)
        path = out / (name + ".json")
        routes = methods(case)
        checks = {m: invoke(root, "check", *case, m) for m in routes}
        if "control" in checks:
            for key in ("report", "sha256", "delivered", "skipped", "outputBytes"):
                assert checks["native"].get(key) == checks["control"].get(key), (
                    case,
                    key,
                )
        record = {"checks": checks, "timings": [], "rss": []}
        print(time.strftime("%H:%M:%S"), name, "verified", flush=True)
        for i in range(3):
            run = invoke(root, "time", *case, ",".join(routes), i)
            record["timings"].append(run)
            save(path, record)
            print(
                time.strftime("%H:%M:%S"),
                name,
                i,
                {
                    m: round(statistics.median(s[m]["time"] for s in run["samples"]), 4)
                    for m in routes
                },
                flush=True,
            )
        for i in range(3):
            order = routes if i % 2 else routes[::-1]
            record["rss"].append({m: memory(root, *case, m) for m in order})
        save(path, record)
        summary[name] = summarize(case, record)
        save(out / "summary.json", summary)
        print(time.strftime("%H:%M:%S"), name, "done", flush=True)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
