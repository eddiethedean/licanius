"""Paired V6 validation runs against two installed development builds.

python benchmarks/run_phase_21_dense.py BEFORE AFTER results.json

Each directory has env/bin/python and bench/ with its installed npm package,
csv-parse, order.json and the original V6 files. No input files are changed.
"""

import csv
import json
import subprocess
import sys
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from run_phase_21_node import digest, memory, spread

HERE = Path(__file__).resolve().parent
CASES = ("dense-invalid", "dense-varied", "plain-valid", "quoted-sparse", "alternate")
VARIED = "fd22996872e189348837432759df30f5109ff28e4bfe0965b2b902412c65989e"


def changing_tokens(path):
    # Same widths, types, findings and caps as dense-invalid. None of
    # the three offending tokens repeats on two adjacent records.
    with path.open("w", newline="", encoding="ascii") as f:
        writer = csv.writer(f)
        writer.writerow(("quantity", "order_id", "price", "paid", "memo", "comment"))
        for i in range(1, 1_000_001):
            writer.writerow(
                (256 + i % 700, i, f"-0.{1 + i % 99:02d}", f"x{i % 10}", "shipment", "")
            )
    assert digest(path) == VARIED


def worker(builds, roots, runtime, name, label, mode, i=0):
    root = roots[label]
    if runtime == "python":
        py = builds[label] / "env/bin/python"
        if mode == "rss":
            args = [py, Path(__file__), "rss", root, name]
        else:
            args = [
                py,
                HERE / "run_phase_21.py",
                root,
                "verify" if mode == "check" else mode,
                "validate",
                name,
            ]
            if mode == "time":
                args.extend(["native", str(i)])
    elif mode == "rss":
        return memory(root, "validate", name, "native")
    else:
        args = [
            "node",
            "--expose-gc",
            HERE / "run_phase_21.cjs",
            root,
            mode,
            "validate",
            name,
            "native",
            str(i),
        ]
    return json.loads(subprocess.check_output(args))


def run(builds, work, output):
    contract = digest(builds["before"] / "bench/order.json")
    fixtures = json.loads((builds["before"] / "bench/fixtures.json").read_bytes())
    data = {"contract": contract, "fixtures": {}, "results": {}}
    varied = work / "dense-invalid.csv"
    changing_tokens(varied)
    for case in CASES:
        # Reuse the unchanged dense oracle in both worker programs.
        name = "dense-invalid" if case == "dense-varied" else case
        filename = name + ".csv"
        roots = {}
        for label, build in builds.items():
            original = build / "bench"
            assert digest(original / "order.json") == contract
            root = original
            if case == "dense-varied":
                root = work / label
                root.mkdir()
                (root / "node_modules").symlink_to(
                    original / "node_modules", target_is_directory=True
                )
                (root / "order.json").write_bytes(
                    (original / "order.json").read_bytes()
                )
                (root / filename).symlink_to(varied)
                (root / "fixtures.json").write_text(
                    json.dumps(
                        {filename: {"sha256": VARIED, "bytes": varied.stat().st_size}}
                    )
                )
            actual = {
                "sha256": digest(root / filename),
                "bytes": (root / filename).stat().st_size,
            }
            assert actual["bytes"] == fixtures[filename]["bytes"]
            assert actual["sha256"] == (
                VARIED if case == "dense-varied" else fixtures[filename]["sha256"]
            )
            data["fixtures"][case] = actual
            roots[label] = root

        for runtime in ("python", "node"):
            call = partial(worker, builds, roots, runtime, name)
            checks = {b: call(b, "check") for b in builds}
            # The Node correctness worker also reports its own elapsed time.
            for check in checks.values():
                check.pop("time", None)
            assert checks["before"] == checks["after"]
            trials = []
            for i in range(4):
                order = list(builds) if i % 2 == 0 else list(reversed(builds))
                trials.append({b: call(b, "time", i) for b in order})
            rss = [
                {
                    b: call(b, "rss")
                    for b in (list(builds) if i % 2 == 0 else list(reversed(builds)))
                }
                for i in range(3)
            ]
            samples = {
                b: [
                    s["native"] if runtime == "python" else s["native"]["time"]
                    for r in trials
                    for s in r[b]["samples"]
                ]
                for b in builds
            }
            assert all(len(v) == 20 and min(v) > 0 for v in samples.values())
            stats = {b: spread(v) for b, v in samples.items()}
            paired = spread(
                [b / a for b, a in zip(samples["before"], samples["after"])]
            )
            key = f"{runtime}-{case}"
            data["results"][key] = {
                "check": checks["after"],
                "trials": trials,
                "rss": rss,
                "seconds": stats,
                "before_over_after": paired,
            }
            output.write_text(json.dumps(data, indent=2) + "\n")
            print(
                key,
                *(round(v["median"], 6) for v in stats.values()),
                round(paired["median"], 4),
                flush=True,
            )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    if sys.argv[1] == "rss":
        from run_phase_21 import memory as python_memory

        print(
            json.dumps(
                python_memory(Path(sys.argv[2]), "validate", sys.argv[3], "native")
            )
        )
    else:
        before, after, results = map(Path, sys.argv[1:])
        with TemporaryDirectory() as scratch:
            run(
                {"before": before.resolve(), "after": after.resolve()},
                Path(scratch),
                results,
            )
