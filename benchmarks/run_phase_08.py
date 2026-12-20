#!/usr/bin/env python3
"""Benchmark installed Phase 0.8 wheels with independent exact-value oracles."""

try:
    from benchmarks.benchmark_wheels import prepared_rule_bytes
except ImportError:  # Run as a script from the benchmarks directory.
    from benchmark_wheels import prepared_rule_bytes
import argparse
from datetime import datetime, time, timedelta, timezone
from dataclasses import fields, is_dataclass
from decimal import Decimal
import gc
from importlib.metadata import version
from importlib.util import find_spec
import json
import os
from pathlib import Path
import platform
import resource
import statistics
import subprocess
import sys
import tempfile
import threading
from time import perf_counter_ns
from typing import Annotated
from zipfile import BadZipFile

from benchmark_wheels import snapshot_licanius, use_verified_installation

CAP = 100
MODES = ("domain", "bounds", "membership", "combined")
ROWS = 100_000


def allocate_values(pa, values, width, valid=None):
    buffer = pa.allocate_buffer(len(values) * width)
    writable = memoryview(buffer).cast("B")
    for i, value in enumerate(values):
        writable[i * width:(i + 1) * width] = value.to_bytes(width, sys.byteorder, signed=True)
    bitmap = None
    if valid is not None:
        import numpy as np

        bitmap = pa.py_buffer(np.packbits(valid, bitorder="little"))
    return [bitmap, buffer]


def fixtures():
    yield from ("P-5M-valid", "P-1M-invalid", "nested-arrow-100K", "nested-json-500K")
    yield from ("ledger-100000", "ledger-1000000", "ledger-5000000", "ledger-sliced", "ledger-chunked",
                "ledger-dense", "ledger-valid", "ledger-null", "ledger-python", "ledger-nested",
                "interval-component", "timestamp-count-pyarrow", "compile-fresh", "compile-cached")
    for unit in ("s", "ms", "us", "ns"):
        for kind in ("time", "timestamp", "duration"):
            for mode in ("domain", "bounds"):
                yield f"{kind}-{unit}-{mode}"
    for bits in (32, 64, 128, 256):
        for mode in MODES:
            yield f"decimal{bits}-{mode}"


def require(value, context):
    if not value:
        raise RuntimeError(f"benchmark oracle mismatch for {context}")


def public_result(report):
    return report.rows_examined, report.error_count, [
        [e.row, e.field_index, e.code, list(e.path), e.component]
        for e in report.errors
    ]


def summarize(rows, findings):
    return rows, len(findings), findings[:CAP]


def oracle(codes):
    return [
        [i, column, code, ["value"], None]
        for i, row in enumerate(codes) for column, code in enumerate(row) if code is not None
    ]


def record_workspace(workspace, schema, reader, max_errors=CAP):
    import licanius as lc
    if workspace is not None:
        estimate = reader.estimate_workspace(schema, options=lc.ValidationOptions(max_errors=max_errors))
        workspace.update(
            workspace_estimate_bytes=estimate.required_bytes,
            workspace_estimate_categories=dict(estimate.categories),
        )


def case_control(name, *, workspace=None):
    import licanius as lc
    if name.startswith("P-"):
        from phase_01 import build_licanius_schema, prepare

        rows = 5_000_000 if name == "P-5M-valid" else 1_000_000
        *_inputs, data = prepare(rows, name)
        schema = build_licanius_schema(False)
        record_workspace(workspace, schema, lc.arrow.read(None))
        expected = (
            (rows, 0, [])
            if rows == 5_000_000
            else (
                rows,
                rows * 3,
                [
                    [cell // 3, cell % 3, "lower_bound", [("employee_id", "age", "salary")[cell % 3]], None]
                    for cell in range(CAP)
                ],
            )
        )
        return (
            lambda: lc.arrow.read(data, workers=1).validate(schema, options=lc.ValidationOptions(max_errors=CAP)),
            expected,
            data.nbytes,
        )

    from phase_07_models import Order
    from run_phase_07 import Case, arrow_input, expected_findings, write_payload

    arrow = name == "nested-arrow-100K"
    case = Case("arrow_full" if arrow else "json_scan", 100_000 if arrow else 500_000, "sparse")
    schema = Order.compile()
    record_workspace(workspace, schema, lc.arrow.read(None) if arrow else lc.json.read(b"[]"))
    count, prefix = expected_findings(case)
    field_indexes = {field: index for index, field in enumerate(Order.__annotations__)}
    expected = (case.rows, count, [
        [row, field_indexes[path[0]], code, list(path), None] for row, path, code in prefix
    ])
    if arrow:
        data = arrow_input(case)
        return (
            lambda: lc.arrow.read(data, workers=1).validate(schema, options=lc.ValidationOptions(max_errors=CAP)),
            expected,
            data.nbytes,
        )
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "orders.json"
        write_payload(path, case)
        data = path.read_bytes()
    return lambda: lc.json.read(data).validate(schema, options=lc.ValidationOptions(max_errors=CAP)), expected, len(data)


def ledger_case(name, lc, pa, np, *, profile=False, workspace=None):
    import licanius.arrow as lca

    class Entry(lca.Model):
        posted: Annotated[datetime, lc.Timestamp("ns", timezone="UTC"), lc.Ge(lc.Ticks(0))]
        amount: Annotated[Decimal, lca.Decimal256(76, 2), lc.MultipleOf(lc.Coefficient(5))]

    if name == "compile-fresh":
        def compile_fresh():
            Entry.clear_schema_cache()
            return Entry.compile()
        return compile_fresh, None, None
    if name == "compile-cached":
        Entry.compile()
        return Entry.compile, None, None

    numeric = name.removeprefix("ledger-")
    rows = int(numeric) if numeric.isdecimal() else ROWS
    indexes = np.arange(rows, dtype=np.int64)
    if name == "ledger-python":
        indexes *= 1000  # representable as Python datetimes
    bad = indexes % 1000 == 999 if name != "ledger-python" else indexes % 1_000_000 == 999_000
    if name == "ledger-dense":
        bad[:] = True
    if name == "ledger-valid":
        bad[:] = False
    ticks = np.where(bad, -1 if name != "ledger-python" else -1000, indexes)
    coefficient = 10**70
    amounts = [coefficient + 5 * i + int(flag) for i, flag in enumerate(bad)]
    nulls = name == "ledger-null"
    valid = indexes % 3 != 0 if nulls else None
    schema = Entry.compile()
    if nulls:
        class NullableLedger(lca.Model):
            posted: Annotated[datetime, lc.Timestamp("ns", timezone="UTC"), lc.Ge(lc.Ticks(0))] | None
            amount: Annotated[Decimal, lca.Decimal256(76, 2), lc.MultipleOf(lc.Coefficient(5))] | None

        schema = NullableLedger.compile()
    nested = name == "ledger-nested"
    findings = []
    count = 0
    for i, (tick, amount) in enumerate(zip(ticks, amounts)):
        if nulls and not valid[i]:
            continue
        for column, result, code in (
            (0, int(tick) < 0, "lower_bound"), (1, amount % 5 != 0, "not_multiple_of"),
        ):
            if result:
                count += 1
                if len(findings) < CAP:
                    path = (
                        ["entries", 0, "posted" if column == 0 else "amount"]
                        if nested
                        else ["posted" if column == 0 else "amount"]
                    )
                    findings.append([i, 0 if nested else column, code, path, None])
    expected = (rows, count, findings)
    if name == "ledger-python":
        record_workspace(workspace, schema, lc.records.read([]))
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        data = [{"posted": epoch + timedelta(microseconds=int(tick) // 1000),
                 "amount": Decimal((0, tuple(map(int, str(amount))), -2))}
                for tick, amount in zip(ticks, amounts)]
        return (
            lambda: lc.records.read(data).validate(schema, options=lc.ValidationOptions(max_errors=CAP)),
            expected,
            None,
        )
    offset = int(name == "ledger-sliced")
    if offset:
        ticks = np.insert(ticks, 0, 0)
        amounts.insert(0, 0)
    ts = pa.Array.from_buffers(pa.timestamp("ns", "UTC"), rows, [
        None if valid is None else pa.py_buffer(np.packbits(valid, bitorder="little")),
        pa.py_buffer(ticks),
    ], offset=offset)
    decimals = pa.Array.from_buffers(pa.decimal256(76, 2), rows, allocate_values(pa, amounts, 32, valid), offset=offset)
    data = pa.record_batch([ts, decimals], names=["posted", "amount"])
    if name == "ledger-chunked":
        data = pa.Table.from_batches([data.slice(0, 253), data.slice(253, 0), data.slice(253)])
    if nested:
        class Journal(lca.Model):
            entries: list[Entry]

        entries = pa.ListArray.from_arrays(pa.array(np.arange(rows + 1, dtype=np.int32)), data.to_struct_array())
        data = pa.record_batch([entries], names=["entries"])
        schema = Journal.compile()
    record_workspace(workspace, schema, lc.arrow.read(None))
    if profile:
        return memory_profile(pa, schema, data, expected)
    return (
        lambda: lc.arrow.read(data, workers=1).validate(schema, options=lc.ValidationOptions(max_errors=CAP)),
        expected,
        data.nbytes,
    )


def memory_profile(pa, schema, batch, expected):
    import licanius as lc
    def addresses(value):
        return tuple(column.buffers()[1].address for column in value.columns)

    original = addresses(batch)
    array = pa.RecordBatch._import_from_c_capsule(*batch.__arrow_c_array__())
    stream = pa.RecordBatchReader.from_stream(batch).read_next_batch()
    require(addresses(array) == addresses(stream) == original, "ledger exporter value buffers")
    report, rss = rss_sample(
        lambda: lc.arrow.read(batch, workers=1).validate(schema, options=lc.ValidationOptions(max_errors=CAP))
    )
    require(public_result(report) == expected, "profiled ledger")

    visited = set()

    def reachable_size(obj):
        if id(obj) in visited:
            return 0
        visited.add(id(obj))
        if is_dataclass(obj):
            descendants = (getattr(obj, f.name) for f in fields(obj))
        elif isinstance(obj, tuple):
            descendants = obj
        else:
            descendants = ()
        return sys.getsizeof(obj) + sum(map(reachable_size, descendants))

    return {
        "rows": batch.num_rows,
        "managed_bytes": report.workspace.managed_bytes,
        "producer_array_values_shared": addresses(array) == original,
        "producer_stream_values_shared": addresses(stream) == original,
        "logical_value_bytes": batch.nbytes,
        "retained_prepared_rule_bytes": prepared_rule_bytes(schema),
        "reachable_python_report_bytes": reachable_size(report),
        "rss": rss,
    }


def scalar_cases(name, lc, pa, np, *, workspace=None):
    import licanius.arrow as lca

    if name == "interval-component":
        class Window(lc.ValidationModel):
            value: Annotated[lc.MonthDayNanoInterval, lc.Component("days", lc.Ge(0))]

        payload = np.zeros(ROWS, dtype=[("months", "i4"), ("days", "i4"), ("ns", "i8")])
        payload["days"][999::1000] = -1
        values = pa.Array.from_buffers(pa.month_day_nano_interval(), ROWS, [None, pa.py_buffer(payload)])
        data = pa.record_batch([values], names=["value"])
        schema = Window.compile()
        record_workspace(workspace, schema, lc.arrow.read(None))
        expected = summarize(ROWS, [[i, 0, "lower_bound", ["value"], "days"] for i in range(999, ROWS, 1000)])
        return (
            lambda: lc.arrow.read(data).validate(schema, options=lc.ValidationOptions(max_errors=CAP)),
            expected,
            data.nbytes,
        )
    kind, *unit, mode = name.split("-")
    if kind.startswith("decimal"):
        bits = int(kind.removeprefix("decimal"))
        precision = {32: 9, 64: 18, 128: 38, 256: 76}[bits]
        base = 10 ** (precision - 1)
        values = [base + 5 * (i % 20) + int(i % 1000 == 999) for i in range(ROWS)]
        literal = lc.Coefficient
        rules = {
            "domain": (), "bounds": (lc.Ge(literal(base)),),
            "membership": (lc.OneOf(*(literal(base + 5 * i) for i in range(20))),),
            "combined": (lc.Ge(literal(base)), lc.Le(literal(base + 100)), lc.MultipleOf(literal(5))),
        }[mode]
        annotation = Annotated[Decimal, getattr(lca, f"Decimal{bits}")(precision, 2), *rules]
        dtype = getattr(pa, f"decimal{bits}")(precision, 2)
        buffers = allocate_values(pa, values, bits // 8)
        codes = [
            ("not_in_set" if mode == "membership" else "not_multiple_of")
            if mode in {"membership", "combined"} and value % 5 else None
            for value in values
        ]
    else:
        (unit,) = unit
        layout = {
            "timestamp": (datetime, lc.Timestamp(unit), pa.timestamp(unit), np.int64),
            "duration": (timedelta, lc.Duration(unit), pa.duration(unit), np.int64),
        }
        if kind == "time":
            marker, dtype, integer = ((lc.Time32, pa.time32, np.int32) if unit in ("s", "ms")
                                      else (lc.Time64, pa.time64, np.int64))
            layout[kind] = (time, marker(unit), dtype(unit), integer)
        host, marker, dtype, integer = layout[kind]
        rules = (lc.Ge(lc.Ticks(1)),) if mode == "bounds" else ()
        annotation = Annotated[host, marker, *rules]
        values = np.ones(ROWS, dtype=integer)
        values[999::1000] = 0
        buffers = [None, pa.py_buffer(values)]
        codes = ["lower_bound" if mode == "bounds" and value < 1 else None for value in values]
    values = pa.Array.from_buffers(dtype, ROWS, buffers)
    data = pa.record_batch([values], names=["value"])
    schema = type("ExactColumn", (lca.Model,), {"__annotations__": {"value": annotation}}).compile()
    record_workspace(workspace, schema, lc.arrow.read(None))
    return (
        lambda: lc.arrow.read(data).validate(schema, options=lc.ValidationOptions(max_errors=CAP)),
        summarize(ROWS, oracle((code,) for code in codes)),
        data.nbytes,
    )


def rss_sample(call):
    import psutil

    process = psutil.Process()
    gc.collect()
    baseline = process.memory_info().rss
    peaks = [baseline]
    stop = threading.Event()

    def sample():
        while not stop.wait(0.001):
            peaks.append(process.memory_info().rss)

    worker = threading.Thread(target=sample)
    worker.start()
    try:
        result = call()
        peaks.append(process.memory_info().rss)
    finally:
        stop.set()
        worker.join()
    highwater = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return result, {
        "rss_before_bytes": baseline,
        "rss_sampled_peak_bytes": max(peaks),
        "rss_sampled_delta_bytes": max(peaks) - baseline,
        "rss_process_highwater_bytes": highwater if sys.platform == "darwin" else highwater * 1024,
        "interval_ms": 1,
    }


def prepare_case(name, *, profile=False, workspace=None):
    import licanius as lc
    import numpy as np
    import pyarrow as pa

    pa.set_cpu_count(1)
    pa.set_io_thread_count(1)
    if profile:
        return ledger_case(name, lc, pa, np, profile=True)
    if name in ("P-5M-valid", "P-1M-invalid", "nested-arrow-100K", "nested-json-500K"):
        return case_control(name, workspace=workspace)
    if name.startswith(("ledger-", "compile-")):
        return ledger_case(name, lc, pa, np, workspace=workspace)
    if name == "timestamp-count-pyarrow":
        import pyarrow.compute as pc

        ticks = np.arange(1_000_000, dtype=np.int64)
        ticks[999::1000] = -1
        dtype = pa.timestamp("ns", "UTC")
        array = pa.Array.from_buffers(dtype, len(ticks), [None, pa.py_buffer(ticks)])
        epoch = pa.scalar(0, dtype)
        call = lambda: pc.sum(pc.cast(pc.less(array, epoch), pa.int64())).as_py()
        return call, 1000, ticks.nbytes
    return scalar_cases(name, lc, pa, np, workspace=workspace)


def worker(name, calls, *, profile=False):
    import licanius as lc

    if profile:
        return prepare_case(name, profile=True)
    call, expected, input_bytes = prepare_case(name)

    def check(result):
        if isinstance(result, lc.ValidationReport):
            result = public_result(result)
        if expected is not None:
            require(result == expected, name)
        else:
            require(isinstance(result, lc.CompiledSchema), name)

    rss_report, rss = rss_sample(call)
    check(rss_report)
    for _ in range(2):
        check(call())
    samples = []
    for _ in range(calls):
        start = perf_counter_ns()
        report = call()
        samples.append(perf_counter_ns() - start)
        check(report)
        del report
    report = rss_report if isinstance(rss_report, lc.ValidationReport) else None
    return {
        "case": name, "samples_ns": samples, "rss": rss, "expected": expected,
        "logical_input_bytes": input_bytes,
        "managed_bytes": report.workspace.managed_bytes if report else None,
        "capacity_bytes": dict(report.workspace.categories) if report else {},
        "effective_workers": report.execution.effective_workers if report else None,
        "versions": {package: version(package) for package in ("licanius", "pyarrow", "numpy", "psutil")},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--case", action="append", choices=tuple(fixtures()))
    selection.add_argument("--profile-ledger", type=int, choices=(100_000, 1_000_000, 5_000_000))
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--calls", type=int, default=5)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--revision")
    parser.add_argument("--worker", choices=tuple(fixtures()))
    parser.add_argument("--package-path", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        if args.package_path is None:
            parser.error("benchmark workers require a verified installation path")
        if args.profile_ledger and args.worker != f"ledger-{args.profile_ledger}":
            parser.error("ledger profile size must match the worker case")
        if any(name == "licanius" or name.startswith("licanius.") for name in sys.modules):
            parser.error("benchmark workers require a fresh Licanius import")
        with use_verified_installation(args.package_path):
            print(json.dumps(worker(args.worker, args.calls, profile=args.profile_ledger is not None)))
        return
    if not args.wheel:
        parser.error("provide the installed wheel with --wheel")
    if not args.profile_ledger and not (args.output and args.revision and args.processes >= 3 and args.calls >= 5):
        parser.error("provide the source revision, output, >=3 processes and >=5 calls")
    package = find_spec("licanius")
    if package is None or package.origin is None:
        parser.error("install the supplied Licanius wheel before benchmarking")
    site = Path(package.origin).absolute().parent.parent.resolve()
    with tempfile.TemporaryDirectory(prefix="licanius-phase-08-") as directory:
        snapshot = Path(directory) / "site"
        try:
            artifact = snapshot_licanius(sys.executable, args.wheel, snapshot, site=site)
        except (OSError, ValueError, BadZipFile) as error:
            parser.error(str(error))
        if args.profile_ledger:
            profile = run_worker(snapshot, f"ledger-{args.profile_ledger}", "--profile-ledger", str(args.profile_ledger))
            profile.update(wheel=artifact["filename"], wheel_sha256=artifact["sha256"], revision=args.revision)
            result = json.dumps(profile)
            if args.output:
                args.output.write_text(result + "\n", encoding="utf-8")
            print(result)
        else:
            run_cases(args, snapshot, artifact)


def run_worker(snapshot, case, *options):
    command = [sys.executable, __file__, "--worker", case, "--package-path", str(snapshot), *options]
    return json.loads(subprocess.check_output(command, text=True))


def run_cases(args, snapshot, artifact):
    record = {
        "protocol": "phase-0.8-v1", "fixture_seed": 8001, "revision": args.revision,
        "wheel": artifact["filename"], "wheel_sha256": artifact["sha256"], "platform": platform.platform(),
        "python": platform.python_version(), "cpu_count": os.cpu_count(),
        "rust": subprocess.check_output(["rustc", "--version"], text=True).strip(),
        "cases": {},
    }
    for case in args.case or tuple(fixtures()):
        results = [run_worker(snapshot, case, "--calls", str(args.calls)) for _ in range(args.processes)]
        samples = [value for result in results for value in result["samples_ns"]]
        duration = statistics.median(samples)
        logical = results[0]["logical_input_bytes"]
        expected = results[0]["expected"]
        rows = expected[0] if isinstance(expected, list) else 1_000_000 if case == "timestamp-count-pyarrow" else None
        record["cases"][case] = {
            "median_ns": duration, "min_ns": min(samples), "max_ns": max(samples),
            "p10_ns": statistics.quantiles(samples, n=10, method="inclusive")[0],
            "p90_ns": statistics.quantiles(samples, n=10, method="inclusive")[8],
            "rows_per_second": None if rows is None else rows * 1e9 / duration,
            "logical_bytes_per_second": None if logical is None else logical * 1e9 / duration,
            "runs": results,
        }
        args.output.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        print(f"{case} {duration / 1e6:.3f} ms", flush=True)


if __name__ == "__main__":
    main()
