#!/usr/bin/env python3
"""Rerun the supplemental published-0.4.0 comparisons from the 0.5 checkout."""

import argparse
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import random
import shlex
import sys
from typing import Annotated

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / "benchmarks"))

from run_phase_02 import command_version, cpu_model, file_sha256, parent_run
from run_phase_03 import check_artifact, report_verifier, require, worker
from run_phase_04 import prepare as prepare_layout
from run_phase_05 import cases as phase_cases, prepare as prepare_default


EXTRA = {
    "rows:100000:mixed:100/1/rows/1": ("rows:100000:mixed:100", "1/rows/1"),
    "rows:100000:valid+runtime-shuffled:100/1/rows/0": (
        "rows:100000:valid+runtime-shuffled:100", "1/rows/0",
    ),
    "rows:100000:valid+iterable:100/1/rows/0": ("rows:100000:valid+iterable:100", "1/rows/0"),
    "arrow:5000000:valid:100/4/flat/0": ("arrow:5000000:valid:100", "4/flat/0"),
    "arrow:1000000:nullable:100/4/flat/1": ("arrow:1000000:nullable:100", "4/flat/1"),
    "dict:sparse:5000000:100/1/encoded/0": ("dict:sparse:5000000:100", "1/encoded/0"),
    "dict:sparse:5000000:100/1/flat/0": ("dict:sparse:5000000:100", "1/flat/0"),
    "ree:ree-sliced:20000000:100/1/encoded/1": ("ree:ree-sliced:20000000:100", "1/encoded/1"),
    "uint8:32:valid:100/1/flat/0": ("uint8:32:valid:100", "1/flat/0"),
}
AVAILABLE = {**EXTRA, **{s: (s, "") for s, _ in phase_cases(("regression",))}}


def prepare(scenario, engine):
    if scenario == "uint8:32:valid:100":
        import licanius as lc
        import numpy as np
        import pyarrow as pa

        n = 5_000_000
        mask = np.arange(n, dtype=np.int32) % 32 == 0
        values = np.full(n, 3, dtype=np.uint8)
        annotation = Annotated[lc.UInt8, lc.Range(1, 8)] | None
        model = type("Example", (lc.ValidationModel,), {"__annotations__": {"value": annotation}})
        schema = model.compile()
        batch = pa.record_batch([pa.array(values, mask=mask, type=pa.uint8())], names=["value"])
        return (
            lambda: schema.validate_many(batch, max_errors=100),
            report_verifier(n, {}, [], 100, ("value",), summarize=False),
            {"rows": n, "max_errors": 100, "requested_workers": 1, "layout": "flat",
             "summarize": False, "producer_buffer_bytes": batch.get_total_buffer_size()},
            None,
        )
    if "/" in engine:
        return prepare_layout(scenario, engine)
    return prepare_default(scenario, engine)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    for name in ("scenario", "engine", "package-path"):
        parser.add_argument(f"--{name}")
    for engine in ("published", "candidate"):
        parser.add_argument(f"--{engine}-site", type=Path)
        parser.add_argument(f"--{engine}-wheel", type=Path)
    parser.add_argument("--case", action="append", choices=AVAILABLE)
    parser.add_argument("--processes", type=int, default=6)
    parser.add_argument("--warmups", type=int, default=3)
    parser.add_argument("--repetitions", type=int, default=9)
    parser.add_argument("--seed", type=int, default=504203)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.worker:
        worker(args, prepare_case=prepare, verify_every_call=True)
        return
    if args.output is None or min(args.processes, args.repetitions) < 1 or args.warmups < 0:
        parser.error("specify --output and valid repetition counts")
    sites, artifacts = {}, {}
    for engine in ("published", "candidate"):
        site, wheel = getattr(args, f"{engine}_site"), getattr(args, f"{engine}_wheel")
        if site is None or wheel is None:
            parser.error(f"--{engine}-site and --{engine}-wheel are required")
        sites[engine] = str(site.resolve())
        artifacts[engine] = check_artifact(site, wheel)

    manifest = json.loads((ROOT / "docs/releases/0.4.0-release-manifest.json").read_text())
    published = artifacts["published"]
    require(manifest["files"].get(published["filename"]) == published["sha256"],
            "baseline must match the published 0.4.0 manifest")
    require(published["sha256"] != artifacts["candidate"]["sha256"], "wheel hashes must differ")
    import psutil

    keys = list(dict.fromkeys(args.case or EXTRA))
    evidence = dict(
        artifacts=artifacts, seed=args.seed, timing_processes=args.processes, cases=keys.copy(),
        warmups=args.warmups, repetitions=args.repetitions,
        command=shlex.join([sys.executable, *sys.argv]), cwd=str(ROOT),
        source_commit=command_version(["git", "rev-parse", "HEAD"]),
        cargo_lock_sha256=file_sha256(ROOT / "Cargo.lock"), platform=platform.platform(),
        cpu=cpu_model(), python=platform.python_version(), ram_bytes=psutil.virtual_memory().total,
        rustc=command_version(["rustc", "-Vv"]),
        dependencies={name: version(name) for name in ("numpy", "pyarrow", "psutil")}, runs=[],
    )
    env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
    rng = random.Random(args.seed)
    first = {key: rng.randrange(2) for key in keys}
    for index in range(args.processes):
        rng.shuffle(keys)
        for key in keys:
            scenario, layout = AVAILABLE[key]
            order = ["published", "candidate"]
            if (index + first[key]) % 2:
                order.reverse()
            pair = []
            for label in order:
                engine = f"{label}/{layout}" if layout else label
                run = parent_run(Path(__file__).resolve(), scenario, engine, sites[label], index,
                                 args.warmups, args.repetitions, 0.5, env)
                pair.append({"kind": "timing", "fixture": key, **run})
            evidence["runs"].extend(pair)
            args.output.write_text(json.dumps(evidence, separators=(",", ":")) + "\n")
            print(index + 1, key, {run["engine"]: run["median_ns"] for run in pair}, flush=True)


if __name__ == "__main__":
    main()
