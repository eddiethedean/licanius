#!/usr/bin/env python3
"""Paired fresh-process benchmarks for Phase 0.3 release-shaped wheels."""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import gc
from importlib.machinery import EXTENSION_SUFFIXES
from importlib.metadata import version
from importlib.util import source_from_cache
import json
import os
from pathlib import Path
import platform
import random
import statistics
import sys
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile, ZipInfo

from run_phase_02 import (
    build_licanius_model, command_version, cpu_model, file_sha256, make_rows,
    parent_run, polars_count, pyarrow_count,
)

SEED = 371114
WORKERS = (1, 2, 4, 6, 8, 12)
FIELDS = ("employee_id", "age", "salary")
ROWS_FIELDS = (*FIELDS, "active")
KEY_LAYOUTS = ("runtime", "shuffled", "runtime-shuffled")
ROW_PATTERNS = ("valid", "range", "missing", "null", "mixed", "coerce", "output")
ARROW_PATTERNS = (
    "valid", "full-domain", "dense", "sparse", "late", "interleaved",
    "nullable", "nonfinite", "clustered", "alternating", "all-null",
)
NATIVE_MODULE_FILES = tuple(f"_native{suffix}" for suffix in EXTENSION_SUFFIXES)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def row_case_options(case):
    iterable = case.endswith("+iterable")
    pattern, separator, key_layout = case.removesuffix("+iterable").partition("+")
    if pattern not in ROW_PATTERNS:
        raise ValueError(f"unknown Python record pattern: {pattern}")
    if separator and key_layout not in KEY_LAYOUTS:
        raise ValueError(f"unknown Python record key layout: {key_layout}")
    if iterable and pattern == "output":
        raise ValueError("iterable scenarios require a report-only call")
    return pattern, key_layout, iterable


def parse_scenario(scenario):
    category, size, shape, option = scenario.split(":")
    size = int(size)
    if size < 0:
        raise ValueError("row count must be nonnegative")
    if category == "width":
        width = int(shape)
        if width < 1 or option not in ("range", "eqne", "multiple", "combined"):
            raise ValueError("width cases require a positive field count and a known rule set")
        return category, size, width, option
    if category == "arrow":
        if shape not in ARROW_PATTERNS:
            raise ValueError(f"unknown Arrow pattern: {shape}")
    elif category == "rows":
        row_case_options(shape)
    else:
        raise ValueError(f"unknown scenario category: {category}")
    cap = int(option)
    if not 0 <= cap <= 2**32 - 1:
        raise ValueError("error cap must be a nonnegative u32")
    return category, size, shape, cap


def matrix(groups, portable):
    cells = []

    def add(group, scenario, *engines):
        if group in groups:
            cells.extend((group, scenario, engine) for engine in engines)

    for n in (0, 10_000, 100_000, 1_000_000, 5_000_000):
        add("arrow", f"arrow:{n}:valid:100", "published", "candidate-1", "candidate-4", "candidate-8")
    for cap in (0, 1, 100, 2048):
        for pattern in ("dense", "sparse", "nullable", "nonfinite"):
            add("arrow", f"arrow:1000000:{pattern}:{cap}", "published", "candidate-1", "candidate-4")
    for pattern in ("dense", "sparse", "nullable", "nonfinite"):
        add("arrow", f"arrow:1000000:{pattern}:100", "pyarrow", "polars-1",
            "candidate-4-summary")
    for n in (10_000, 100_000, 5_000_000):
        add("arrow", f"arrow:{n}:valid:100", "pyarrow", "polars-1", "candidate-1-frame")
    add("arrow", "arrow:5000000:valid:100", "polars-4", "candidate-4-frame", "candidate-4-summary")
    if portable:
        add("arrow", "arrow:5000000:valid:100", "portable-1", "portable-4")

    if portable:
        for rows, pattern in ((5_000_000, "valid"), (1_000_000, "sparse")):
            for cap in (0, 100):
                add("simd", f"arrow:{rows}:{pattern}:{cap}",
                    "candidate-1", "portable-1", "candidate-4", "portable-4")
        add("simd", "arrow:5000000:valid:100", "published", "pyarrow",
            "polars-1", "candidate-1-frame", "polars-4", "candidate-4-frame")

    add("scheduling", "arrow:5000000:valid:100",
        *(f"candidate-{w}" for w in WORKERS), *(f"read-{w}" for w in WORKERS),
        "candidate-4-chunked", "candidate-4-concurrent")
    for n in (10_000, 100_000, 1_000_000):
        add("scheduling", f"arrow:{n}:valid:100", "candidate-2", "candidate-4-chunked")
    for pattern in ("clustered", "alternating", "all-null"):
        add("scheduling", f"arrow:1000000:{pattern}:100", "published", "candidate-1", "candidate-4")
    add("stress", "arrow:100000000:valid:100", "candidate-8", "candidate-8-summary", "read-8")
    for n in (10_000, 100_000, 1_000_000, 5_000_000):
        add("stress", f"arrow:{n}:valid:100", "candidate-8-summary")
    add("scheduling", "arrow:5000000:valid:100", "candidate-4-large-chunked")

    for n in (100_000, 500_000):
        for pattern in ROW_PATTERNS:
            add("rows", f"rows:{n}:{pattern}:100", "published", "candidate-1", "candidate-1-summary")
        for cap in (0, 1):
            add("rows", f"rows:{n}:mixed:{cap}", "published", "candidate-1", "candidate-1-summary")
        for pattern in ("valid", "mixed", "coerce", "output"):
            for layout in KEY_LAYOUTS:
                add("row-key-layouts", f"rows:{n}:{pattern}+{layout}:100",
                    "published", "candidate-1", "candidate-1-summary")
    for pattern in ("valid", "missing", "mixed"):
        add("peers", f"rows:500000:{pattern}:100", "pydantic-discard", "pydantic-batch",
            "msgspec-discard", "msgspec-batch")
    add("peers", "rows:100000:coerce:100", "pydantic-coerce", "msgspec-coerce")
    for width in (1, 3, 11, 16):
        for rules in ("range", "combined"):
            add("widths", f"width:100000:{width}:{rules}", "published", "candidate-1", "candidate-4")
    # Each scenario/engine combination is sampled once per randomized round.
    return list({(scenario, engine): group for group, scenario, engine in cells}.items())


def arrow_input(n, pattern, cap):
    import numpy as np

    ids = np.arange(1, n + 1, dtype=np.uint64)
    ages = np.full(n, 35, dtype=np.uint8)
    salaries = np.full(n, 1000.0, dtype=np.float64)
    mask = None
    groups = Counter()
    defects = []
    if n == 0:
        return (ids, ages, salaries), mask, groups, defects

    def channel(field, code, rows):
        if rows:
            groups[field, code] = len(rows)
            defects.extend((row, field, code) for row in rows[:cap])

    if pattern == "dense":
        ids.fill(0)
        ages.fill(0)
        salaries.fill(-1.0)
        for field in range(3):
            channel(field, "lower_bound", range(n))
    elif pattern == "sparse":
        ids[99::100] = 0
        channel(0, "lower_bound", range(99, n, 100))
        if (n - 1) % 100 != 99:
            ids[-1] = 0
            groups[0, "lower_bound"] += 1
            defects.append((n - 1, 0, "lower_bound"))
    elif pattern == "late":
        ages[-1] = 0
        channel(1, "lower_bound", range(n - 1, n))
    elif pattern == "interleaved":
        # Early later-column failures displace retained failures in the first column.
        ids[n // 2::3] = 0
        ages[1::5] = 121
        salaries[2::7] = np.nan
        channel(0, "lower_bound", range(n // 2, n, 3))
        channel(1, "upper_bound", range(1, n, 5))
        channel(2, "non_finite", range(2, n, 7))
    elif pattern == "nullable":
        mask = np.zeros(n, dtype=bool)
        mask[::997] = True
        salaries[-1] = -1.0
        mask[-1] = False
        channel(2, "null_not_allowed", range(0, n - 1, 997))
        channel(2, "lower_bound", range(n - 1, n))
    elif pattern == "nonfinite":
        salaries[::211] = np.inf
        salaries[1::211] = np.nan
        for offset in (0, 1):
            indices = range(offset, n, 211)
            groups[2, "non_finite"] += len(indices)
            defects.extend((row, 2, "non_finite") for row in indices[:cap])
    elif pattern in ("clustered", "alternating", "all-null"):
        mask = np.zeros(n, dtype=bool)
        affected = {
            "clustered": range(n // 4, (3 * n) // 4),
            "alternating": range(0, n, 2),
            "all-null": range(n),
        }[pattern]
        mask[affected.start:affected.stop:affected.step] = True
        channel(2, "null_not_allowed", affected)
    return (ids, ages, salaries), mask, groups, sorted(defects)


def read_reduction(arrays, workers):
    def reduce_chunk(chunk):
        # Sum in each physical type. Integer wrap is intentional here.
        return tuple(a.sum(dtype=a.dtype).item() for a in chunk)

    if workers == 1:
        return lambda: reduce_chunk(arrays), None
    executor = ThreadPoolExecutor(workers)
    rows = len(arrays[0])
    chunks = [
        tuple(a[rows*i//workers:rows*(i+1)//workers] for a in arrays)
        for i in range(workers)
    ]
    return lambda: tuple(executor.map(reduce_chunk, chunks)), executor


def report_verifier(n, groups, prefix, cap, fields, summarize):
    count = sum(groups.values())
    expected_prefix = [(r, f, fields[f], code) for r, f, code in prefix[:cap]]
    expected_summary = [(f, fields[f], code, total) for (f, code), total in sorted(groups.items())]

    def verify(report):
        require(report.rows_examined == n and report.error_count == count,
                f"expected {n} rows and {count} errors, got {report.rows_examined} and {report.error_count}")
        require(report.valid == (count == 0) and report.truncated == (count > cap),
                "validation report flags differ from the oracle")
        details = [(e.row, e.field_index, e.field, e.code) for e in report.errors]
        require(details == expected_prefix, "validation report detail prefix differs from the oracle")
        summary = getattr(report, "failure_summary", None)
        if summarize:
            require(summary is not None, "validation report omitted the requested summary")
            entries = [(g.field_index, g.field, g.code, g.count) for g in summary]
            require(entries == expected_summary, "validation report summary differs from the oracle")
        else:
            require(summary is None, "validation report returned an unrequested summary")
        capacities = dict(report.capacities)
        require(report.managed_bytes == sum(capacities.values()), "managed bytes differ from workspace categories")
        return {
            "error_count": report.error_count, "samples": len(report.errors), "managed_bytes": report.managed_bytes,
            "capacities": capacities, "effective_workers": getattr(report, "effective_workers", 1 if n else 0),
            "backends": getattr(report, "simd_backends", None),
        }

    return verify


def arrow_case(n, pattern, cap, engine):
    import licanius
    import pyarrow as pa

    arrays, mask, groups, prefix = arrow_input(n, pattern, cap)
    batch = pa.RecordBatch.from_arrays(
        [pa.array(arrays[0]), pa.array(arrays[1]), pa.array(arrays[2], mask=mask)], FIELDS,
    )
    requested = int(engine.split("-")[1]) if "-" in engine and engine != "pyarrow" and engine != "published" else 1
    summarize = engine.endswith("-summary")
    metadata = {"rows": n, "requested_workers": requested, "max_errors": cap,
                "summarize": summarize, "input_logical_bytes": batch.nbytes,
                "layout": "one CPU Arrow record batch", "contract": "full count and bounded ordered details"}
    if engine.startswith("read-"):
        call, executor = read_reduction(arrays, requested)
        expected = call()

        def verify_read(result):
            require(result == expected, "read reduction differs from the reference result")
            return {"read_reduction": result}

        metadata.update(contract="physical-width NumPy sums, no validation", layout="prepared NumPy views")
        # Bound method captured in the closure retains the executor for the case.
        return call, verify_read, metadata, executor

    frame = None
    if engine.startswith("polars") or engine.endswith("-frame"):
        import polars as pl

        require(pl.thread_pool_size() == requested, "Polars thread pool size differs from the requested worker count")
        frame = pl.DataFrame({name: array for name, array in zip(FIELDS, arrays)})
        if mask is not None:
            frame = frame.with_columns(pl.when(pl.Series(mask)).then(None).otherwise(pl.col("salary")).alias("salary"))
        metadata["layout"] = "independently prepared native Polars frame"

    if engine == "pyarrow" or engine.startswith("polars"):
        pa.set_cpu_count(1)
        table = pa.Table.from_batches([batch])
        call = (lambda: pyarrow_count(table)) if engine == "pyarrow" else (lambda: polars_count(frame))

        def verify_count(count):
            require(count == sum(groups.values()), "peer Arrow error count differs from the oracle")
            return {"error_count": count}

        metadata["contract"] = "schema guard and full invalid cell counts"
        return call, verify_count, metadata, None

    if pattern == "full-domain":
        declarations = dict(zip(FIELDS, (licanius.UInt64, licanius.UInt8, licanius.Float64)))
        model = type("FullDomain", (licanius.ValidationModel,), {"__annotations__": declarations})
        schema = model.compile()
    else:
        schema = build_licanius_model(licanius, with_active=False)
    options = {"max_errors": cap}
    if engine != "published":
        options.update(workers=requested, summarize=summarize)
    executor = None
    verify = report_verifier(n, groups, prefix, cap, FIELDS, summarize)
    if engine.endswith("-chunked"):
        if engine.endswith("-large-chunked"):
            stride = 1_100_003
        else:
            stride = 5_000 if n < 1_000_000 else 350_003
        chunks = [batch.slice(0, 0), *(batch.slice(i, stride) for i in range(0, n, stride))]
        metadata["layout"] = f"{len(chunks)} streamed batches including an empty batch"
        call = lambda: schema.validate_many(pa.RecordBatchReader.from_batches(batch.schema, chunks), **options)
    elif engine.endswith("-concurrent"):
        executor = ThreadPoolExecutor(2)
        verify_report = verify

        def validate(_):
            started = time.perf_counter_ns()
            report = schema.validate_many(batch, **options)
            return report, time.perf_counter_ns() - started

        def verify_pair(pair):
            return {**verify_report(pair[0][0]), "second_call": verify_report(pair[1][0]),
                    "individual_ns": [pair[0][1], pair[1][1]]}

        metadata["layout"] += ", shared by two concurrent calls"
        call = lambda: tuple(executor.map(validate, range(2)))
        verify = verify_pair
    elif frame is not None:
        if hasattr(frame, "__arrow_c_stream__") or hasattr(frame, "__arrow_c_array__"):
            call = lambda: schema.validate_many(frame, **options)
        else:
            metadata["layout"] += ", to_arrow export inside timer"
            call = lambda: schema.validate_many(frame.to_arrow(), **options)
    else:
        call = lambda: schema.validate_many(batch, **options)
    return call, verify, metadata, executor


def rows_case(n, case, cap, engine):
    pattern, key_layout, iterable = row_case_options(case)
    if iterable and engine.startswith(("pydantic", "msgspec")):
        raise ValueError("iterable scenarios require a Licanius report-only call")

    import licanius

    input_rows = make_rows(n, 100 if pattern in ("coerce", "output") else 0)
    groups = Counter()
    prefix = []
    if pattern in ("range", "missing", "null", "mixed"):
        step = 10 if pattern == "mixed" else 100
        for index, row in enumerate(range(step - 1, n, step)):
            defect = ("range", "missing", "null")[index % 3] if pattern == "mixed" else pattern
            if defect == "range":
                input_rows[row]["age"] = 0
                field, code = 1, "lower_bound"
            elif defect == "missing":
                del input_rows[row]["age"]
                field, code = 1, "missing_field"
            else:
                input_rows[row]["salary"] = None
                field, code = 2, "null_not_allowed"
            groups[field, code] += 1
            if len(prefix) < cap:
                prefix.append((row, field, code))
    if key_layout:
        order = list(ROWS_FIELDS)
        if "shuffled" in key_layout:
            random.Random(SEED).shuffle(order)
            require(tuple(order) != ROWS_FIELDS, "shuffled key layout retained the original field order")
        runtime = key_layout.startswith("runtime")
        for index, row in enumerate(input_rows):
            input_rows[index] = {
                (" " + name)[1:] if runtime else name: row[name]
                for name in order if name in row
            }
        if input_rows:
            first_keys = tuple(input_rows[0])
            require(first_keys == tuple(order), "prepared record uses the wrong field order")
            require(all((key is name) != runtime for key, name in zip(first_keys, order)),
                    "prepared record uses the wrong key identities")
    summarize = engine.endswith("-summary")
    metadata = {"rows": n, "requested_workers": 1, "max_errors": cap, "summarize": summarize,
                "layout": "prepared Python dictionaries", "key_layout": key_layout or "reused",
                "source": "one-pass iterator" if iterable else "exact list",
                "contract": "full bounded report"}
    if engine.startswith(("pydantic", "msgspec")):
        return rows_peer(input_rows, engine, sum(groups.values()), prefix, metadata)

    schema = build_licanius_model(licanius, with_active=True)
    options = {"max_errors": cap}
    if engine != "published":
        options["summarize"] = summarize
    verify_report = report_verifier(n, groups, prefix, cap, ROWS_FIELDS, summarize)
    if pattern == "output":
        metadata["contract"] += "; retained normalized dictionaries"
        call = lambda: schema.coerce_rows(input_rows, **options)

        def verify(result):
            report, output = result
            require(output is not None and len(output) == n, "normalized output length differs from input")
            require((output is input_rows) == (n == 0), "normalized output uses the wrong list identity")
            if not n:
                return verify_report(report)
            for index in {0, n // 2, n - 1}:
                expected = {"employee_id": index + 1, "age": 35, "salary": 1000.0, "active": True}
                require(output[index] == expected, "normalized record differs from the oracle")
                require(input_rows[index]["age"] == "35", "normalization mutated the source record")
                require(all(a is b for a, b in zip(output[index], input_rows[index], strict=True)),
                        "normalization changed original key identities")
            return verify_report(report)
    else:
        call = lambda: schema.validate_rows(
            iter(input_rows) if iterable else input_rows, coerce=pattern == "coerce", **options,
        )
        verify = verify_report
    return call, verify, metadata, None


def rows_peer(rows, engine, expected, prefix, metadata):
    import msgspec
    import pydantic

    from run_phase_02 import build_peers

    peers = build_peers()
    count = len(rows)
    is_pydantic = engine.startswith("pydantic")
    exc_type = pydantic.ValidationError if is_pydantic else msgspec.ValidationError
    if engine.endswith("-discard"):
        one = (peers["pydantic_strict_row"].model_validate if is_pydantic else
               lambda row: msgspec.convert(row, type=peers["msgspec_row"], strict=True))

        def call():
            bad = 0
            for row in rows:
                try:
                    one(row)
                except exc_type:
                    bad += 1
            return bad

        def verify(result):
            require(result == expected, "peer invalid record count differs from the oracle")
            return {"invalid_records": result}

        metadata["contract"] = "full scan; constructs and discards each valid object; counts invalid records"
    else:
        coerce = engine.endswith("-coerce")
        if is_pydantic:
            adapter = peers["pydantic_lax_adapter" if coerce else "pydantic_strict_adapter"]
            convert = lambda: adapter.validate_python(rows, strict=not coerce)
        else:
            convert = lambda: msgspec.convert(rows, type=peers["msgspec_type"], strict=not coerce)

        def call():
            try:
                return convert()
            except exc_type as caught:
                return caught

        def verify(result):
            if not expected:
                require(not isinstance(result, exc_type) and len(result) == count,
                        "peer returned the wrong number of valid records")
                return {"rows_returned": len(result)}
            require(isinstance(result, exc_type), "peer accepted invalid records")
            if is_pydantic:
                require(result.error_count() == expected, "peer record error count differs from the oracle")
                return {"error_count": result.error_count()}
            require(f"$[{prefix[0][0]}]" in str(result), "peer failed at a different record than expected")
            return {"failed_fast_at_row": prefix[0][0]}

        metadata["contract"] = ("retained models or full error collection" if is_pydantic else
                                 "retained Structs or fail-fast on the first invalid record")
    return call, verify, metadata, None


def prepare(scenario, engine):
    category, size, shape, option = parse_scenario(scenario)
    if category == "arrow":
        return arrow_case(size, shape, option, engine)
    if category == "rows":
        return rows_case(size, shape, option, engine)

    import licanius
    import numpy as np
    import pyarrow as pa
    from phase02_release_matrix import WIDTHS, model, wide_declarations

    rows, width, rules = size, shape, option
    declarations = wide_declarations(licanius, width, rules)
    columns = []
    for i in range(width):
        kind = WIDTHS[i % len(WIDTHS)]
        dtype = np.bool_ if kind == "Bool" else getattr(np, kind.lower())
        columns.append(pa.array(np.full(rows + 7, True if kind == "Bool" else 4, dtype=dtype)).slice(7))
    names = list(declarations)
    batch = pa.RecordBatch.from_arrays(columns, names)
    schema = model(licanius, declarations).compile()
    requested = 1 if engine == "published" else int(engine.split("-")[1])
    options = {} if engine == "published" else {"workers": requested}
    return (lambda: schema.validate_many(batch, **options),
            report_verifier(rows, {}, [], 100, names, False),
            {"rows": rows, "width": width, "rules": rules, "requested_workers": requested,
             "input_logical_bytes": batch.nbytes, "contract": "full bounded report on a sliced batch"}, None)


def worker(args, prepare_case=None, *, verify_every_call=False):
    if not args.package_path:
        return _run_worker(args, prepare_case, verify_every_call)
    with use_verified_installation(Path(args.package_path)):
        return _run_worker(args, prepare_case, verify_every_call)


@contextmanager
def use_verified_installation(site: Path):
    """Select a wheel-checked installation before importing its Python and native modules."""
    expected = site.resolve() / "licanius"
    # Measure the verified sources even if a reused installation has stale bytecode.
    with TemporaryDirectory(prefix="licanius-benchmark-") as cache:
        previous_cache = sys.pycache_prefix
        previous_write = sys.dont_write_bytecode
        sys.pycache_prefix = cache
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(expected.parent))
        try:
            import licanius
            from licanius import _native

            require_loaded_package(licanius, _native, site)
            yield
        finally:
            sys.path.remove(str(expected.parent))
            sys.pycache_prefix = previous_cache
            sys.dont_write_bytecode = previous_write


def require_loaded_package(package, native, site: Path):
    """Check that imports came from the wheel snapshot before measuring."""
    expected = site.resolve() / package.__name__
    native_name = native.__name__.rsplit(".", 1)[-1]
    native_files = tuple(f"{native_name}{suffix}" for suffix in EXTENSION_SUFFIXES)
    # Startup hooks can import another installation before the worker sets its path.
    for module, names in ((package, ("__init__.py",)), (native, native_files)):
        loaded_from = getattr(module, "__file__", None)
        if loaded_from is None or Path(loaded_from).resolve() not in {expected / name for name in names}:
            raise RuntimeError(
                f"expected {module.__name__} in {expected}, loaded from {loaded_from}"
            )


def _rss_hwm():
    import psutil

    try:
        import resource
    except ImportError:
        return getattr(psutil.Process().memory_info(), "peak_wset", None)
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)


def _run_worker(args, prepare_case, verify_every_call):
    call, verify, metadata, executor = (prepare_case or prepare)(args.scenario, args.engine)
    sample_before_verification = getattr(args, "sample_before_verification", False)
    try:
        if sample_before_verification:
            require(args.warmups == 0 and args.repetitions == 1,
                    "sampling before verification requires one first call")
            _rss_hwm()  # Load the RSS dependencies before reporting readiness.
        measured_hwm = None
        for _ in range(args.warmups):
            verify(call())
        gc.collect()
        # Calibrate the tiny public calls while keeping first-call RSS separate.
        tiny = args.scenario.startswith("arrow:") and metadata["rows"] <= 10_000
        calls_per_sample = metadata.get("timing_batch_size", 64 if tiny else 1) if args.warmups else 1
        retain_results = verify_every_call and calls_per_sample > 1
        if verify_every_call:
            metadata["verified_calls_per_sample"] = calls_per_sample
        print(json.dumps({"phase": "ready", "scenario": args.scenario, "engine": args.engine,
                          "calls_per_sample": calls_per_sample, **metadata}), flush=True)
        require(sys.stdin.readline().strip() == "START", "parent did not release benchmark worker")
        timings = []
        individual = []
        for _ in range(args.repetitions):
            if metadata.get("collect_before_sample") and not sample_before_verification:
                gc.collect()
            if retain_results:
                start = time.perf_counter_ns()
                results = [call() for _ in range(calls_per_sample)]
                timings.append((time.perf_counter_ns() - start) / calls_per_sample)
                for value in results:
                    verified = verify(value)
                del results
            else:
                start = time.perf_counter_ns()
                for _ in range(calls_per_sample):
                    value = call()
                timings.append((time.perf_counter_ns() - start) / calls_per_sample)
                if sample_before_verification:
                    measured_hwm = _rss_hwm()
                    print("MEASURED", flush=True)
                    require(sys.stdin.readline().strip() == "VERIFY", "parent did not finish RSS sampling")
                verified = verify(value)
            individual_ns = verified.pop("individual_ns", None)
            if individual_ns is not None:
                individual.append(individual_ns)
            del value
        hwm = measured_hwm if sample_before_verification else _rss_hwm()
        print(json.dumps({"phase": "result", "timings_ns": timings, "median_ns": statistics.median(timings),
                          "verification": verified, "rss_hwm_bytes": hwm, "concurrent_individual_ns": individual}),
              flush=True)
    finally:
        if executor is not None:
            executor.shutdown()


def _matches_wheel_member(archive: ZipFile, member: ZipInfo, path: Path) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as installed, archive.open(member) as packaged:
        if os.fstat(installed.fileno()).st_size != member.file_size:
            return False
        while chunk := packaged.read(64 * 1024):
            if installed.read(len(chunk)) != chunk:
                return False
        return not installed.read(1)


def _check_package_paths(site_root: Path, wheel: Path, files: set[str], package: str) -> None:
    package_root = site_root / package
    if package_root.is_symlink():
        raise ValueError(f"{package_root} must be a package directory inside the installation")
    directories = [package_root]
    while directories:
        for path in directories.pop().iterdir():
            relative = path.relative_to(site_root)
            if path.is_dir() and not path.is_symlink():
                directories.append(path)
                continue
            if relative.as_posix() in files:
                continue
            # Pip creates bytecode caches for Python sources during installation.
            if path.suffix == ".pyc" and path.is_file() and not path.is_symlink():
                try:
                    source = source_from_cache(str(relative))
                except ValueError:
                    pass
                else:
                    if Path(source).as_posix() in files:
                        continue
            raise ValueError(f"{site_root} contains a package path absent from {wheel}: {relative.as_posix()!r}")


def check_artifact(site, wheel, *, package="licanius"):
    site_root = site.resolve()
    files = set()
    with ZipFile(wheel) as archive:
        for member in archive.infolist():
            if member.is_dir():
                continue
            name = member.orig_filename
            parts = name.split("/")
            if any(part in ("", ".", "..") for part in parts) or any(c in name for c in "\\:\0"):
                raise ValueError(f"invalid wheel member path: {name!r}")
            scheme = None
            if parts[0].endswith(".data"):
                if len(parts) < 3:
                    raise ValueError(f"invalid wheel relocation path: {name!r}")
                scheme = parts[1]
                parts = parts[2:]
            if len(parts) < 2 or parts[0] != package:
                continue
            # The supplied site covers the wheel root and both library schemes.
            if scheme not in (None, "purelib", "platlib"):
                raise ValueError(f"wheel member uses an installation scheme outside the supplied site: {name!r}")
            destination = "/".join(parts)
            if destination in files:
                raise ValueError(f"duplicate installed wheel member path: {destination!r}")
            installed = site_root.joinpath(*parts).resolve()
            if not installed.is_relative_to(site_root):
                raise ValueError(f"wheel member resolves outside the installation: {name!r}")
            if not _matches_wheel_member(archive, member, installed):
                raise ValueError(f"{site} differs from {wheel}: {name!r}")
            files.add(destination)
        if not files:
            raise ValueError(f"{site} differs from {wheel}")
    _check_package_paths(site_root, wheel, files, package)
    return {"filename": wheel.name, "sha256": file_sha256(wheel)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--scenario")
    parser.add_argument("--engine")
    parser.add_argument("--package-path")
    for variant in ("candidate", "published", "portable"):
        parser.add_argument(f"--{variant}-site", type=Path)
        parser.add_argument(f"--{variant}-wheel", type=Path)
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--groups", nargs="+",
                        choices=("arrow", "rows", "row-key-layouts", "scheduling", "stress", "peers", "widths", "simd"),
                        default=("arrow", "rows", "row-key-layouts", "scheduling", "peers", "widths"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.warmups < 0 or args.repetitions < 1 or args.processes < 1:
        parser.error("invalid repetition counts")
    if args.worker:
        return worker(args)
    artifacts = {}
    for variant in ("candidate", "published", "portable"):
        site, wheel = getattr(args, f"{variant}_site"), getattr(args, f"{variant}_wheel")
        if variant == "portable" and site is None and wheel is None:
            continue
        if site is None or wheel is None:
            parser.error(f"--{variant}-site and --{variant}-wheel must be supplied together")
        artifacts[variant] = check_artifact(site, wheel)
    published_manifest = Path(__file__).resolve().parents[1] / "docs/releases/0.2.0-pypi-verification.json"
    verified_hashes = json.loads(published_manifest.read_text(encoding="utf-8"))["published_artifact_hashes"]
    baseline = artifacts["published"]
    if verified_hashes.get(baseline["filename"]) != baseline["sha256"]:
        parser.error("the baseline does not match an independently verified 0.2.0 release wheel")
    if args.output is None:
        parser.error("--output is required")
    import psutil

    configuration = {"processes": args.processes, "warmups": args.warmups, "repetitions": args.repetitions,
                     "shuffle_seed": SEED, "rss_interval_ms": 1, "groups": args.groups}
    evidence = {"configuration": configuration, "artifacts": artifacts, "platform": platform.platform(),
                "cpu": cpu_model(), "ram_bytes": psutil.virtual_memory().total, "logical_cpus": psutil.cpu_count(),
                "python": platform.python_version(), "rustc": command_version(["rustc", "-Vv"]),
                "checkout_base": command_version(["git", "rev-parse", "HEAD"]),
                "dependencies": {pkg: version(pkg) for pkg in ("pyarrow", "numpy", "polars", "psutil", "pydantic", "msgspec")},
                "load_start": os.getloadavg() if hasattr(os, "getloadavg") else None,
                "timing_runs": [], "cold_runs": []}
    cases = matrix(args.groups, "portable" in artifacts)
    rng = random.Random(SEED)
    if not cases:
        parser.error("no benchmark cases selected")
    args.output.parent.mkdir(parents=True, exist_ok=True)

    def save():
        args.output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")

    for index in range(args.processes):
        rng.shuffle(cases)
        for (scenario, engine), group in cases:
            variant = engine.split("-")[0] if engine.startswith(("published", "portable")) else "candidate"
            site = getattr(args, f"{variant}_site")
            polars_threads = engine.split("-")[1] if engine.startswith("polars") or engine.endswith("-frame") else "1"
            env = {**os.environ, "POLARS_MAX_THREADS": polars_threads, "OMP_NUM_THREADS": "1",
                   "OPENBLAS_NUM_THREADS": "1"}
            record = parent_run(Path(__file__).resolve(), scenario, engine, str(site), index, args.warmups,
                                args.repetitions, 1, env)
            evidence["timing_runs"].append({**record, "group": group})
            if index == 0 and scenario.split(":")[-1] == "100" and engine in ("published", "candidate-1", "candidate-4", "candidate-8"):
                cold = parent_run(Path(__file__).resolve(), scenario, engine, str(site), index, 0, 1, 1, env)
                evidence["cold_runs"].append({**cold, "group": group})
            save()
            print(f"{index + 1}/{args.processes} {scenario} {engine}", flush=True)
    evidence["load_end"] = os.getloadavg() if hasattr(os, "getloadavg") else None
    save()


if __name__ == "__main__":
    main()
