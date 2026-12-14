#!/usr/bin/env python3
"""Compare installed Licanius and prototype wheels on matched public calls."""

import argparse
import hashlib
from collections import Counter
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import random
from typing import Annotated

from run_phase_02 import command_version, cpu_model, make_rows, parent_run
from run_phase_03 import FIELDS, ROWS_FIELDS, arrow_input, check_artifact, report_verifier, require, worker
from run_phase_04 import dictionary_case, ree_case, report_case

SEED = 40624
BUDGET = 64 * 1024**2
CASES = (
    ("arrow:10000:valid:100", "flat", 1),
    ("arrow:5000000:valid:100", "flat", 1),
    ("arrow:5000000:valid:100", "flat", 4),
    ("ree:20000000:ree-valid:100", "encoded", 1),
    ("ree:20000000:ree-valid:100", "flat", 1),
    ("ree:20000000:ree-mixed:100", "encoded", 1),
    ("ree:20000000:ree-mixed:100", "flat", 1),
    ("dict:5000000:valid:100", "encoded", 1),
    ("dict:5000000:valid:100", "flat", 1),
    ("dict:5000000:sparse:100", "encoded", 1),
    ("dict:5000000:sparse:100", "flat", 1),
    ("report:1000000:dense:100", "flat", 1),
    ("report:1000000:dense:100000", "flat", 1),
    ("report:1000000:dense:100000", "flat", 4),
    ("report:5000000:isolated-late:1025", "flat", 1),
    ("rows:100000:valid:100", "rows", 1),
    ("rows:500000:valid:100", "rows", 1),
    ("rows:100000:reversed:100", "rows", 1),
    ("rows:100000:late:100", "rows", 1),
    ("rows:100000:coerce:100", "rows", 1),
)
CATCH_UP_CASES = (
    ("dict:5000000:valid:0", "encoded", 1),
    ("dict:5000000:valid:100", "encoded", 1),
    ("dict:5000000:sparse:0", "encoded", 1),
    ("dict:5000000:sparse:100", "encoded", 1),
    *(("dict:5000000:" + str(cardinality) + ":0", "encoded", 1)
      for cardinality in (63, 64, 65, 127, 128, 129, "collisions", "high")),
    ("report:1000000:dense:0", "flat", 1),
    ("report:1000000:dense:1025", "flat", 1),
    *(("report:1000000:dense:100000", "flat", workers) for workers in (1, 4, 8)),
    ("report:5000000:isolated-late:1025", "flat", 1),
    ("arrow:5000000:valid:100", "flat", 1),
    ("ree:20000000:ree-valid:100", "encoded", 1),
    ("rows:500000:valid:100", "rows", 1),
)
PHASE_08_CASES = (
    ("arrow:10000:valid:100", "flat", 1),
    ("arrow:5000000:valid:100", "flat", 1),
    ("arrow:5000000:valid:100", "flat", 4),
    ("arrow:1000000:sparse:100", "flat", 1),
    ("arrow:1000000:dense:0", "flat", 1),
    ("arrow:1000000:dense:100", "flat", 1),
    ("arrow:1000000:alternating:100", "flat", 1),
    ("report:1000000:dense:100000", "flat", 4),
    ("report:5000000:isolated-late:1025", "flat", 1),
    ("dict:5000000:valid:0", "encoded", 1),
    ("dict:5000000:sparse:100", "encoded", 1),
    ("ree:20000000:ree-mixed:100", "encoded", 1),
    ("rows:500000:valid:100", "rows", 1),
    ("rows:100000:reversed:100", "rows", 1),
    ("rows:100000:coerce:100", "rows", 1),
    ("json:500000:valid:100", "bytes", 1),
    ("json:500000:sparse:100", "bytes", 1),
    ("json:500000:coerce:100", "bytes", 1),
)
PROTOTYPE_VARIANTS = ("poc", "poc_original")
VARIANTS = ("candidate", *PROTOTYPE_VARIANTS, "baseline", "names", "dense")


GROUPS = {
    "release": CASES,
    "phase08": PHASE_08_CASES,
    "catch-up": CATCH_UP_CASES,
    "report-catch-up": tuple(case for case in CATCH_UP_CASES if case[0].startswith("report:")),
}
PROTOTYPE_CODES = {
    "lower_bound": "range",
    "upper_bound": "range",
    "null_not_allowed": "null",
    "non_finite": "nonfinite",
}


def prototype_verifier(rows, groups, prefix, cap, fields, backend):
    count = sum(groups.values())
    expected = [(row, fields[field], PROTOTYPE_CODES[code]) for row, field, code in prefix[:cap]]

    def verify(report):
        require(report.rows == rows and report.error_count == count, "prototype count differs from oracle")
        require(report.valid == (count == 0) and report.truncated == (count > cap),
                "prototype report flags differ from oracle")
        require([(issue.row, issue.field, issue.code) for issue in report.errors] == expected,
                "prototype detail prefix differs from oracle")
        return {
            "error_count": count, "samples": len(report.errors), "managed_bytes": report.managed_bytes,
            "effective_workers": None, "backends": backend,
        }
    return verify


def scalar_fields(lc):
    return {
        FIELDS[0]: Annotated[lc.UInt64, lc.Range(1, 1_000_000_000)],
        FIELDS[1]: Annotated[lc.UInt8, lc.Range(18, 120)],
        FIELDS[2]: Annotated[lc.Float64, lc.Range(0.0, 1e9)],
    }


def prepare_arrow(lc, family, pattern, rows, cap, encoded, prototype):
    import numpy as np
    import pyarrow as pa

    if family == "ree":
        columns, fields, groups, prefix, _ = ree_case(pa, np, pattern, rows, cap, encoded)
        rules = [lc.Range(-10, 10)]
        if encoded:
            rules.append(lc.Encoded("run_end") if prototype else lc.RunEndEncoded(lc.Int32))
        annotations = {fields[0]: Annotated[lc.Float64, *rules]}
    elif family == "dict":
        columns, fields, groups, prefix, physical = dictionary_case(pa, np, pattern, rows, cap, encoded)
        rules = [lc.Range(1, 8)]
        if encoded:
            key_type = {"int16": lc.Int16, "int32": lc.Int32}[physical["key_type"]]
            rules.append(lc.Encoded("dictionary") if prototype else lc.Dictionary(key_type))
        annotations = {fields[0]: Annotated[lc.Float64, *rules]}
    elif family == "report":
        columns, fields, groups, prefix, _ = report_case(pa, np, pattern, rows, cap, encoded=False)
        annotations = (dict.fromkeys(fields, Annotated[lc.UInt64, lc.Range(1, 4)])
                       if pattern == "isolated-late" else scalar_fields(lc))
    else:
        (ids, ages, salaries), mask, groups, prefix = arrow_input(rows, pattern, cap)
        columns = [pa.array(ids), pa.array(ages), pa.array(salaries, mask=mask)]
        fields, annotations = FIELDS, scalar_fields(lc)
    return pa.record_batch(columns, names=fields), fields, annotations, groups, prefix


def prepare(scenario, engine):
    import licanius as lc

    family, rows, pattern, cap = scenario.split(":")
    variant, layout, workers = engine.split("/")
    rows, cap, workers = int(rows), int(cap), int(workers)
    prototype = variant in PROTOTYPE_VARIANTS
    options = {"max_errors": cap, "memory_budget": BUDGET}
    metadata = {"rows": rows, "max_errors": cap, "requested_workers": workers,
                "layout": layout, "summarize": False}
    if family in ("rows", "json"):
        data = make_rows(rows, 100 if pattern == "coerce" else 0)
        annotations = {**scalar_fields(lc), "active": lc.Bool}
        fields = ROWS_FIELDS
        groups, prefix = Counter(), []
        if pattern == "reversed":
            data = [dict(reversed(row.items())) for row in data]
        if pattern == "late":
            data[-1]["age"] = 0
            groups[(1, "lower_bound")] = 1
            prefix = [(rows - 1, 1, "lower_bound")]
        if family == "json":
            if pattern == "sparse":
                positions = range(999, rows, 1000)
                for index in positions:
                    data[index]["age"] = 0
                groups[(1, "lower_bound")] = len(positions)
                prefix = [(index, 1, "lower_bound") for index in positions[:cap]]
            data = json.dumps(data, separators=(",", ":")).encode("utf-8")
            metadata["input_bytes"] = len(data)
            metadata["input_sha256"] = hashlib.sha256(data).hexdigest()
        else:
            options.update({"cache": False} if prototype else {"summarize": False})
        options["coerce"] = pattern == "coerce"
    else:
        data, fields, annotations, groups, prefix = prepare_arrow(
            lc, family, pattern, rows, cap, layout == "encoded", prototype,
        )
        options["workers"] = workers
        options.update({"reuse_threads": False, "copy_policy": "never"} if prototype
                       else {"summarize": False})
        metadata["producer_buffer_bytes"] = data.get_total_buffer_size()
    schema = type("PrototypeComparison", (lc.ValidationModel,), {"__annotations__": annotations}).compile()
    method = {"rows": "validate_rows", "json": "validate_json"}.get(family, "validate_many")
    call = getattr(schema, method)
    groups = {key: value for key, value in groups.items() if value}
    if prototype:
        verify = prototype_verifier(rows, groups, prefix, cap, fields, lc.simd_backend())
    else:
        verify = report_verifier(rows, groups, prefix, cap, fields, summarize=False)
    return lambda: call(data, **options), verify, metadata, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--scenario")
    parser.add_argument("--engine")
    parser.add_argument("--package-path")
    parser.add_argument("--sample-before-verification", action="store_true")
    for variant in VARIANTS:
        parser.add_argument(f"--{variant}-site", type=Path)
        parser.add_argument(f"--{variant}-wheel", type=Path)
    parser.add_argument("--group", choices=tuple(GROUPS), default="release")
    parser.add_argument("--case", action="append", help="run only the named scenario, including each configured worker count")
    parser.add_argument("--processes", type=int, default=5)
    parser.add_argument("--warmups", type=int, default=3)
    parser.add_argument("--repetitions", type=int, default=9)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.worker:
        return worker(args, prepare_case=prepare, verify_every_call=True)
    if args.output is None or min(args.processes, args.repetitions) < 1 or args.warmups < 0:
        parser.error("specify --output and valid repetition counts")
    sites, artifacts = {}, {}
    for variant in VARIANTS:
        site, wheel = getattr(args, f"{variant}_site"), getattr(args, f"{variant}_wheel")
        if variant not in ("candidate", "poc") and site is None and wheel is None:
            continue
        if site is None or wheel is None:
            parser.error(f"--{variant}-site and --{variant}-wheel are required together")
        sites[variant] = str(site.resolve())
        artifacts[variant] = check_artifact(site, wheel)
    import psutil

    results = {
        "artifacts": artifacts, "seed": SEED, "group": args.group,
        "ram_bytes": psutil.virtual_memory().total,
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "platform": platform.platform(), "cpu": cpu_model(),
        "python": platform.python_version(), "rust": command_version(["rustc", "--version"]),
        "machine": platform.machine(), "dependencies": {p: version(p) for p in ("numpy", "pyarrow", "psutil")},
        "reference_checkout": command_version(["git", "rev-parse", "HEAD"]),
        "processes_per_cell": args.processes, "warmups": args.warmups, "samples_per_process": args.repetitions,
        "memory_budget_bytes": BUDGET, "load_start": os.getloadavg(), "runs": [],
    }
    env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
    script = Path(__file__).resolve()
    cases = list(GROUPS[args.group])
    if args.case:
        unknown = set(args.case) - {case[0] for case in cases}
        if unknown:
            parser.error(f"scenarios not in the selected group: {', '.join(sorted(unknown))}")
        cases = [case for case in cases if case[0] in args.case]
    matrix = [(*case, variant) for case in cases for variant in sites]
    rng = random.Random(SEED)
    phase08 = args.group == "phase08"
    if phase08:
        results["rss_runs"] = []

    for round_index in range(args.processes):
        if phase08:
            # Measure the same workload on adjacent processes, alternating
            # the order so host drift does not systematically favor a wheel.
            rng.shuffle(cases)
            matrix = []
            for case in cases:
                variants = list(sites)
                rng.shuffle(variants)
                matrix.extend((*case, variant) for variant in variants)
        else:
            rng.shuffle(matrix)
        for scenario, layout, workers, variant in matrix:
            engine = f"{variant}/{layout}/{workers}"
            row = parent_run(script, scenario, engine, sites[variant], round_index,
                             args.warmups, args.repetitions, 1, env, measure_rss=not phase08)
            results["runs"].append(row)
            print(f"{round_index + 1}/{args.processes} {scenario} {engine} {row['median_ns'] / 1e6:.3f} ms",
                  flush=True)
        results["load_end"] = os.getloadavg()
        args.output.write_text(json.dumps(results, separators=(",", ":")) + "\n", encoding="utf-8")

    if phase08:
        rng.shuffle(matrix)
        for scenario, layout, workers, variant in matrix:
            engine = f"{variant}/{layout}/{workers}"
            row = parent_run(script, scenario, engine, sites[variant], 0, 0, 1, 1, env,
                             sample_before_verification=True)
            results["rss_runs"].append(row)
        results["load_end"] = os.getloadavg()
        args.output.write_text(json.dumps(results, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
