#!/usr/bin/env python3
"""Fresh-process Phase 0.4 layout, report quota and regression measurements."""

from __future__ import annotations

import argparse
from collections import Counter
import ctypes
from importlib.metadata import version
import itertools
import json
import os
from pathlib import Path
import platform
import random
import sys

from run_phase_02 import command_version, cpu_model, file_sha256, parent_run
from run_phase_03 import FIELDS, arrow_case, check_artifact, report_verifier, rows_case, worker

SEED = 41603
ROOT = Path(__file__).resolve().parents[1]


def cases(groups, uncached):
    if "ree" in groups:
        for pattern in ("ree-valid", "ree-mixed", "ree-sliced", "ree-chunked", "ree-short"):
            for workers in (1, 4):
                for layout in ("encoded", "flat"):
                    yield (f"ree:{pattern}:20000000:100", f"candidate/{workers}/{layout}/1")
        yield ("ree:ree-mixed:20000000:0", "candidate/1/export/0")
    if "dictionary" in groups:
        for pattern in ("valid", "sparse", "dense", "collisions", "high"):
            for workers in (1, 4):
                for layout in ("encoded", "flat"):
                    yield (f"dict:{pattern}:5000000:100", f"candidate/{workers}/{layout}/1")
        yield ("dict:sparse:5000000:0", "candidate/1/export/0")
        if uncached:
            for pattern in ("63", "64", "65", "collisions", "high"):
                for engine in ("candidate", "uncached"):
                    yield (f"dict:{pattern}:5000000:0", f"{engine}/1/encoded/0")
    if "report" in groups:
        for cap, workers, layout in itertools.product((0, 1, 100, 4096, 100_000, 1_000_000), (1, 4, 8), ("encoded", "flat")):
            yield (f"report:dense:1000000:{cap}", f"candidate/{workers}/{layout}/0")
        for workers in (1, 4, 8):
            yield ("report:dense:100:1000000", f"candidate/{workers}/encoded/1")
            yield ("report:late:1000000:100000", f"candidate/{workers}/encoded/1")
            yield ("report:chunked:1000000:1000000", f"candidate/{workers}/encoded/1")
        for cap in (100, 4096, 100_000):
            yield (f"report:dense:1000000:{cap}", "published/1/flat/0")
        for cap in (1024, 1025):
            yield (f"report:dense:1000000:{cap}", "candidate/4/encoded/0")
        yield ("report:dense:100:1000000", "published/1/flat/1")
        for pattern, cap, variant in itertools.product(
            ("isolated", "isolated-late"), (1024, 1025, 100_000), ("candidate", "published"),
        ):
            yield (f"report:{pattern}:5000000:{cap}", f"{variant}/1/flat/0")
    if "memory" in groups:
        for n, workers, layout, summary in itertools.product(
            (100_000, 1_000_000, 5_000_000), (1, 4, 8), ("flat", "encoded"), (0, 1),
        ):
            yield (f"memory:dense:{n}:100", f"candidate/{workers}/{layout}/{summary}")
        for workers in (1, 4, 8):
            yield ("memory:varied:1000000:100", f"candidate/{workers}/encoded/1")
    if "regression" in groups:
        for engine in ("published", "candidate"):
            for n, pattern in ((10_000, "valid"), (5_000_000, "valid"), (1_000_000, "dense"),
                               (1_000_000, "sparse"), (1_000_000, "nullable")):
                for workers, summary, cap in ((1, 0, 100), (4, 0, 0), (4, 1, 100)):
                    yield (f"arrow:{n}:{pattern}:{cap}", f"{engine}/{workers}/flat/{summary}")
            for pattern in ("valid", "missing", "null", "mixed", "coerce", "output"):
                for cap, summary in ((0, 0), (100, 1)):
                    yield (f"rows:100000:{pattern}:{cap}", f"{engine}/1/rows/{summary}")


def aggregate_interval(groups, prefix, cap, field, code, start, stop):
    if code is not None:
        groups[field, code] += stop - start
        prefix.extend((row, field, code) for row in range(start, min(stop, start + cap)))


def ree_case(pa, np, pattern, rows, cap, encoded):
    count = rows // 20 if pattern == "ree-short" else 1000
    start = 5 if pattern == "ree-sliced" else 0
    ends = np.arange(1, count + 1, dtype=np.int32) * (rows // count)
    ends[-1] = rows + (10 if start else 0)
    choices = [2.0] if pattern == "ree-valid" else [2.0, None, -20.0, 20.0, float("inf"), 3.0]
    codes = {None: "null_not_allowed", -20.0: "lower_bound", 20.0: "upper_bound", float("inf"): "non_finite"}
    values = [choices[i % len(choices)] for i in range(count)]
    source = pa.RunEndEncodedArray.from_arrays(pa.array(ends), pa.array(values, type=pa.float64())).slice(start, rows)
    groups, prefix = Counter(), []
    last = touched = 0
    for end, value in zip(ends.tolist(), values, strict=True):
        lo, hi = max(last, start), min(end, start + rows)
        code = codes.get(value)
        if lo < hi:
            touched += 1
            if code is not None:
                groups[0, code] += hi - lo
                prefix.extend((row, 0, code)
                              for row in range(lo - start, min(hi - start, lo - start + cap - len(prefix))))
        last = end
    if not encoded:
        import pyarrow.compute as pc
        source = pc.run_end_decode(source)
    return [source], ("score",), groups, prefix, {
        "supplied_runs": count, "runs_intersecting_view": touched, "logical_value_bytes": rows * 8,
    }


def dictionary_case(pa, np, pattern, rows, cap, encoded):
    cardinality = int(pattern) if pattern.isdigit() else {"high": 65536, "collisions": 4096}.get(pattern, 32)
    pos = np.arange(rows, dtype=np.int32)
    keys = (pos % (cardinality // 64) * 64) if pattern == "collisions" else pos % cardinality
    if cardinality <= 32768:
        keys = keys.astype(np.int16)
    present = pos % 4096 != 0 if pattern in ("sparse", "dense") else None
    values = np.full(cardinality, 3.0, dtype=np.float64)
    null_values = np.zeros(cardinality, dtype=bool)
    if pattern == "sparse":
        values[0], null_values[1] = 0, True
    if pattern == "dense":
        values[::2], null_values[1::4] = 0, True
    keys_array = pa.array(keys, mask=None if present is None else ~present)
    value_array = pa.array(values, mask=null_values)
    source = pa.DictionaryArray.from_arrays(keys_array, value_array)
    nulls = null_values[keys]
    if present is not None:
        nulls |= ~present
    failures = (values[keys] == 0) & ~nulls
    groups = Counter({(0, "null_not_allowed"): int(nulls.sum()), (0, "lower_bound"): int(failures.sum())})
    prefix = sorted([(int(i), 0, "null_not_allowed") for i in np.flatnonzero(nulls)[:cap]]
                    + [(int(i), 0, "lower_bound") for i in np.flatnonzero(failures)[:cap]])[:cap]
    if not encoded:
        import pyarrow.compute as pc
        source = pc.take(value_array, keys_array)
    # These cycles are deterministic with one partition, cap zero and 64 slots.
    distinct = min(rows, cardinality)
    if pattern == "collisions":
        missed = rows
    else:
        slots = np.bincount(np.arange(cardinality) % 64, minlength=64)
        missed = distinct + int(np.count_nonzero(slots[keys[distinct:] % 64] > 1))
    return [source], ("age",), groups, prefix, {
        "key_slots": rows, "dictionary_cardinality": cardinality, "logical_value_bytes": rows * 8,
        "key_type": str(keys_array.type),
        "reference_64_slot_count_pass_misses": missed if present is None else None,
        "reference_64_slot_count_pass_hits": rows - missed if present is None else None,
    }


def report_case(pa, np, pattern, rows, cap, encoded):
    if pattern in ("isolated", "isolated-late"):
        failing_row = 0 if pattern == "isolated" else rows - 1
        dirty = np.full(rows, 2, dtype=np.uint64)
        dirty[failing_row] = 0
        clean = pa.repeat(pa.scalar(2, type=pa.uint64()), rows)
        groups = Counter({(0, "lower_bound"): 1})
        prefix = [(failing_row, 0, "lower_bound")] if cap else []
        return [pa.array(dirty), clean, clean], FIELDS, groups, prefix, {"logical_value_bytes": rows * 24}
    dense = pattern != "late"
    ids = np.full(rows, int(not dense), dtype=np.uint64)
    ages = np.full(rows, 0 if dense else 35, dtype=np.uint8)
    salary = np.full(rows, -1.0 if dense else 1.0, dtype=np.float64)
    if not dense:
        ids[-1] = ages[-1] = 0
        salary[-1] = -1.0
    groups, prefix = Counter(), []
    for field in range(3):
        aggregate_interval(groups, prefix, cap, field, "lower_bound", 0 if dense else rows - 1, rows)
    columns = [pa.array(ids), pa.array(ages), pa.array(salary)]
    if encoded:
        keys = np.zeros(rows, dtype=np.int16)
        values, ends, run_values = [0], [rows], [-1.0]
        if not dense:
            keys[:-1], values, ends, run_values = 1, [0, 35], [rows - 1, rows], [1.0, -1.0]
        elif pattern == "varied":
            keys = (np.arange(rows, dtype=np.int32) % 4096).astype(np.int16)
            values = [0] * 4096
            ends = [*range(16, rows, 16), rows]
            run_values = [-1.0] * len(ends)
        columns[1] = pa.DictionaryArray.from_arrays(pa.array(keys), pa.array(values, type=pa.uint8()))
        columns[2] = pa.RunEndEncodedArray.from_arrays(pa.array(ends, type=pa.int32()), pa.array(run_values))
    return columns, FIELDS, groups, sorted(prefix)[:cap], {"logical_value_bytes": rows * 17}


def stream_export_control(data):
    from pyarrow.cffi import ffi

    capsule_pointer = ctypes.pythonapi.PyCapsule_GetPointer
    capsule_pointer.argtypes = [ctypes.py_object, ctypes.c_char_p]
    capsule_pointer.restype = ctypes.c_void_p

    def export():
        capsule = data.__arrow_c_stream__()
        stream = ffi.cast("struct ArrowArrayStream *", capsule_pointer(capsule, b"arrow_array_stream"))
        batch = ffi.new("struct ArrowArray *")
        try:
            status = stream.get_next(stream, batch)
            if status != 0 or batch.release == ffi.NULL:
                raise RuntimeError(f"expected a live Arrow batch, got callback status {status}")
            return int(batch.length)
        finally:
            if batch.release != ffi.NULL:
                batch.release(batch)
            stream.release(stream)

    def verify(rows):
        if rows != data.num_rows:
            raise RuntimeError(f"expected {data.num_rows} exported rows, got {rows}")
        return {"exported_rows": rows}

    return export, verify


def prepare(scenario, engine):
    category, pattern_or_rows, rows_or_pattern, cap = scenario.split(":")
    variant, workers, layout, summary = engine.split("/")
    workers, summary, cap = int(workers), bool(int(summary)), int(cap)
    inherited = f"candidate-{workers}" + ("-summary" if summary else "")
    if category in ("arrow", "rows"):
        fn = arrow_case if category == "arrow" else rows_case
        return fn(int(pattern_or_rows), rows_or_pattern, cap, inherited)

    from typing import Annotated
    import licanius as lc
    import licanius.arrow as lca
    import numpy as np
    import pyarrow as pa

    pattern, rows = pattern_or_rows, int(rows_or_pattern)
    encoded = layout != "flat"
    if category == "ree":
        columns, fields, groups, prefix, physical = ree_case(pa, np, pattern, rows, cap, encoded)
        scalar = lc.Float64
        annotations = {"score": Annotated[scalar, lc.Range(-10, 10), lca.RunEndEncoded(lc.Int32)] if encoded
                       else Annotated[scalar, lc.Range(-10, 10)]}
    elif category == "dict":
        columns, fields, groups, prefix, physical = dictionary_case(pa, np, pattern, rows, cap, encoded)
        width = {"int16": lc.Int16, "int32": lc.Int32}[physical["key_type"]]
        annotations = {"age": Annotated[lc.Float64, lc.Range(1, 8), lca.Dictionary(width)] if encoded
                       else Annotated[lc.Float64, lc.Range(1, 8)]}
    elif pattern in ("isolated", "isolated-late"):
        columns, fields, groups, prefix, physical = report_case(pa, np, pattern, rows, cap, encoded)
        annotations = dict.fromkeys(fields, Annotated[lc.UInt64, lc.Range(1, 4)])
    else:
        columns, fields, groups, prefix, physical = report_case(pa, np, pattern, rows, cap, encoded)
        annotations = {
            FIELDS[0]: Annotated[lc.UInt64, lc.Range(1, 1_000_000_000)],
            FIELDS[1]: Annotated[lc.UInt8, lc.Range(18, 120), lca.Dictionary(lc.Int16)]
            if encoded
            else Annotated[lc.UInt8, lc.Range(18, 120)],
            FIELDS[2]: Annotated[lc.Float64, lc.Range(0, 1e9), lca.RunEndEncoded(lc.Int32)]
            if encoded
            else Annotated[lc.Float64, lc.Range(0, 1e9)],
        }
    data = pa.record_batch(columns, names=fields)
    schema = type("Measurement", (lca.Model,), {"__annotations__": annotations}).compile()
    opts = dict(workers=workers, max_errors=cap, summarize=summary, memory_budget=1024**3)
    reported = {key: value for key, value in groups.items() if value}
    verify_report = report_verifier(rows, reported, prefix, cap, fields, summary)

    def verify(report):
        result = verify_report(report)
        # Shallow retained report shape. This excludes scalar referents and
        # transient objects built to convert native samples to Python issues.
        result["python_detail_containers_bytes"] = sys.getsizeof(report.errors) + sum(map(sys.getsizeof, report.errors))
        return result

    source = lambda: data
    if pattern == "chunked" or pattern == "ree-chunked":
        stride = 400_003 if category == "ree" else 170_003
        batches = [data.slice(start, stride) for start in range(0, rows, stride)]
        source = lambda: pa.RecordBatchReader.from_batches(data.schema, batches)
    call = lambda: lc.arrow.read(source(), workers=opts["workers"]).validate(
        schema,
        options=lc.ValidationOptions(
            max_errors=opts["max_errors"],
            summarize=opts["summarize"],
            max_workspace_bytes=opts["memory_budget"],
        ),
    )
    if layout == "export":
        call, verify = stream_export_control(data)
    metadata = {"rows": rows, "requested_workers": workers, "max_errors": cap, "summarize": summary,
                "layout": layout, "variant": variant, "producer_buffer_bytes": data.get_total_buffer_size(), **physical}
    return call, verify, metadata, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--scenario")
    parser.add_argument("--engine")
    parser.add_argument("--package-path")
    for variant in ("candidate", "published", "uncached"):
        parser.add_argument(f"--{variant}-site", type=Path)
        parser.add_argument(f"--{variant}-wheel", type=Path)
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--repetitions", type=int, default=5)
    choices = ("ree", "dictionary", "report", "memory", "regression")
    parser.add_argument("--groups", nargs="+", choices=choices, default=choices)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.worker:
        return worker(args, prepare_case=prepare, verify_every_call=True)
    if args.output is None or min(args.processes, args.repetitions) < 1 or args.warmups < 0:
        parser.error("specify --output and valid repetition counts")
    artifacts, sites = {}, {}
    for variant in ("candidate", "published", "uncached"):
        site, wheel = getattr(args, f"{variant}_site"), getattr(args, f"{variant}_wheel")
        if variant == "uncached" and site is None and wheel is None:
            continue
        if site is None or wheel is None:
            parser.error(f"--{variant}-site and --{variant}-wheel must be supplied together")
        sites[variant], artifacts[variant] = str(site.resolve()), check_artifact(site, wheel)
    from benchmark_wheels import verified_revision
    baseline = artifacts["published"]
    try:
        baseline["source_commit"] = verified_revision(args.published_wheel, baseline)
    except (OSError, KeyError, ValueError) as error:
        parser.error(str(error))
    if baseline["distributions"] == artifacts["candidate"]["distributions"]:
        parser.error("the candidate and published baseline must be different wheels")
    import psutil

    matrix = list(cases(args.groups, "uncached" in sites))
    evidence = {
        "artifacts": artifacts, "seed": SEED, "groups": args.groups, "processes": args.processes,
        "warmups": args.warmups, "repetitions": args.repetitions, "platform": platform.platform(),
        "cpu": cpu_model(), "ram_bytes": psutil.virtual_memory().total, "logical_cpus": psutil.cpu_count(),
        "python": platform.python_version(), "rustc": command_version(["rustc", "-Vv"]),
        "source_commit": command_version(["git", "rev-parse", "HEAD"]),
        "source_tree": command_version(["git", "rev-parse", "HEAD^{tree}"]),
        "cargo_lock_sha256": file_sha256(ROOT / "Cargo.lock"),
        "load_start": os.getloadavg() if hasattr(os, "getloadavg") else None,
        "dependencies": {pkg: version(pkg) for pkg in ("pyarrow", "numpy", "psutil")}, "runs": [],
    }
    env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
    rng = random.Random(SEED)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for index in range(args.processes):
        rng.shuffle(matrix)
        for scenario, engine in matrix:
            variant = engine.split("/")[0]
            record = parent_run(Path(__file__).resolve(), scenario, engine, sites[variant],
                                index, args.warmups, args.repetitions, 1, env)
            evidence["runs"].append(record)
            args.output.write_text(json.dumps(evidence, separators=(",", ":")) + "\n", encoding="utf-8")
            print(f"{index + 1}/{args.processes} {scenario} {engine}", flush=True)
    evidence["load_end"] = os.getloadavg() if hasattr(os, "getloadavg") else None
    args.output.write_text(json.dumps(evidence, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
