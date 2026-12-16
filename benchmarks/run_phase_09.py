"""Measure installed Phase 0.9 text routes and the inherited release controls."""
import argparse
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
import gc
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
from threading import Event, Thread
from time import perf_counter_ns
from typing import Annotated

import licanius as lc
import numpy as np
import psutil
import pyarrow as pa
import pyarrow.compute as pc


class Order(lc.ValidationModel):
    order_id: lc.UInt64


class Ledger(lc.ValidationModel):
    posted: Annotated[datetime, lc.Timestamp("ns", timezone="UTC"), lc.Ge(lc.Ticks(0))]
    amount: Annotated[Decimal, lc.Decimal256(76, 2), lc.MultipleOf(lc.Coefficient(5))]
    day: date


@dataclass(frozen=True)
class Case:
    route: str
    rows: int
    layout: str = "utf8"
    density: str = "valid"
    cardinality: str = "unique"
    workers: int = 1

    @property
    def id(self):
        return "-".join(str(value) for value in vars(self).values())


def matrix(suite):
    if suite == "controls":
        return [Case(mode, 100_000) for mode in ("strict-arrow", "python", "json")]
    if suite in ("qualification", "smoke"):
        sizes = [100_000, 1_000_000, 5_000_000] if suite == "qualification" else [100_000]
        return [
            Case(mode, size, layout, density, cardinality,
                 4 if layout == "large-utf8" else 1)
            for size in sizes for layout in ("utf8", "large-utf8")
            for density in ("valid", "sparse", "dense")
            for cardinality in ("unique", "repeated")
            for mode in ("report", "output")
        ] + [
            Case("output", 1_000_000, density="late"),
            Case("peer-output", 1_000_000),
            Case("count", 1_000_000, density="sparse"),
            Case("peer-count", 1_000_000, density="sparse"),
        ] + [
            Case(mode, 100_000, density=density)
            for density in ("valid", "submicro")
            for mode in ("rich-report", "rich-output", "json-rich-report", "json-rich-output")
        ]
    raise ValueError(suite)


def arrow_case(case):
    dtype = pa.large_string() if case.layout == "large-utf8" else pa.string()
    indices = np.arange(case.rows, dtype=np.uint64)
    magnitude = indices if case.cardinality == "unique" else indices % 4
    data = pc.cast(pa.array(magnitude + 1_000_000), dtype)
    bad = {"valid": lambda i: i < 0, "sparse": lambda i: i % 1000 == 999,
           "dense": lambda i: i >= 0, "late": lambda i: i == case.rows - 1}[case.density](indices)
    bad_rows = np.flatnonzero(bad)
    if len(bad_rows):
        invalid = pc.binary_join_element_wise(pa.scalar("x", type=dtype),
                                               pc.utf8_slice_codeunits(data, 1), pa.scalar("", type=dtype))
        data = pc.if_else(pa.array(bad), invalid, data)
    # Preserve the contiguous primary path. Exercise sliced, multibatch input
    # for the second layout without introducing producer preparation in timing.
    if case.layout == "large-utf8":
        split = case.rows // 3
        column = pa.chunked_array([data.slice(0, split), data.slice(split)])
    else:
        column = data
    table = pa.table({"order_id": column})
    physical_hash = hashlib.sha256()
    for buffer in data.buffers():
        if buffer is not None:
            physical_hash.update(memoryview(buffer))
    schema = Order.compile()
    mapping = {"order_id": lc.LargeUtf8 if case.layout == "large-utf8" else lc.Utf8}
    cap = 0 if case.route in ("count", "peer-count") else 100

    def report_check(report):
        assert report.rows_examined == case.rows and report.error_count == len(bad_rows)
        assert [(e.row, e.field_index, e.code) for e in report.errors] == [
            (int(row), 0, "invalid_token") for row in bad_rows[:cap]
        ]
        return report.managed_bytes, 0, report.effective_workers

    def check_output(result):
        report, output = result if case.route == "output" else (None, result)
        managed, _, workers = report_check(report) if report is not None else (None, 0, None)
        if len(bad_rows):
            assert output is None
            return managed, 0, workers
        assert output.column(0).equals(pa.chunked_array([pa.array(magnitude + 1_000_000)]))
        return managed, output.nbytes, workers

    if case.route in ("report", "count"):
        operation = lambda: schema.validate_arrow_text(table, text_sources=mapping, workers=case.workers, max_errors=cap)
        checker = report_check
    elif case.route == "output":
        operation = lambda: schema.coerce_arrow_text(
            table, text_sources=mapping, workers=case.workers,
            max_batches=table.column(0).num_chunks, max_output_bytes=8 * case.rows,
        )
        checker = check_output
    elif case.route == "peer-count":
        # Seven ASCII digits are sufficient only for this fixture. Compare
        # exact count against a separate cap-zero licanius call, not cap 100.
        baseline = schema.validate_arrow_text(table, text_sources=mapping, max_errors=0)
        report_check(baseline)
        operation = lambda: pc.sum(pc.invert(pc.match_substring_regex(column, "^[0-9]{7}$"))).as_py()
        def checker(count):
            assert count == len(bad_rows)
            return None, 0, None
    else:
        target = pa.schema([pa.field("order_id", pa.uint64(), nullable=False)])
        operation = lambda: pa.Table.from_arrays([pc.cast(column, pa.uint64(), safe=True)], schema=target)
        checker = check_output
    return operation, checker, table.nbytes, physical_hash.hexdigest()


def ledger_case(case):
    schema = Ledger.compile()
    submicro = case.density == "submicro"
    if case.route == "strict-arrow":
        ticks = np.arange(case.rows) * 1000
        data = pa.table({
            "posted": pa.array(ticks, type=pa.timestamp("ns", tz="UTC")),
            "amount": pa.array([Decimal("1.25")] * case.rows, type=pa.decimal256(76, 2)),
            "day": pa.array([date(2000, 2, 29)] * case.rows, type=pa.date32()),
        })
        def checker(result):
            assert result.valid and result.rows_examined == case.rows
            return result.managed_bytes, 0, result.effective_workers
        return lambda: schema.validate_many(data), checker, data.nbytes, None

    token = "1970-01-01T00:00:00.000000001Z" if submicro else "1970-01-01T00:00:00.000001Z"
    row = {"posted": token, "amount": "1.250", "day": "2000-02-29"}
    if case.route.startswith("json-rich"):
        data = json.dumps([row] * case.rows).encode()
        output_bytes = 0
        if case.route.endswith("output"):
            operation = lambda: schema.coerce_json(data)
        else:
            operation = lambda: schema.validate_json(data, coerce=True)
    else:
        mapping = {key: lc.Utf8 for key in row}
        data = pa.table({key: [value] * case.rows for key, value in row.items()})
        output_bytes = case.rows * 44
        if case.route.endswith("output"):
            operation = lambda: schema.coerce_arrow_text(data, text_sources=mapping, max_batches=1,
                                                         max_output_bytes=output_bytes)
        else:
            operation = lambda: schema.validate_arrow_text(data, text_sources=mapping)
    host = case.route.startswith("json")
    def checker(result):
        report, output = result if isinstance(result, tuple) else (result, None)
        assert report.rows_examined == case.rows
        assert report.error_count == (case.rows if submicro and host else 0)
        if submicro and host:
            assert all(e.code == "precision_loss" for e in report.errors)
        if case.route.endswith("output") and report.valid:
            if host:
                assert len(output) == case.rows
                assert output[-1] == {
                    "posted": datetime(1970, 1, 1, microsecond=1, tzinfo=timezone.utc),
                    "amount": Decimal("1.25"), "day": date(2000, 2, 29),
                }
            else:
                assert output.nbytes == output_bytes and output.column(0).cast(pa.int64())[-1].as_py() == (1 if submicro else 1000)
        return report.managed_bytes, output.nbytes if isinstance(output, pa.Table) else None, report.effective_workers
    return operation, checker, len(data) if host else data.nbytes, None


def control_case(case):
    schema = Order.compile()
    if case.route == "python":
        rows = [{"order_id": str(i)} for i in range(case.rows)]
        operation = lambda: schema.validate_rows(rows, coerce=True)
        size = None
    else:
        payload = ("[" + ",".join('{"order_id":%d}' % i for i in range(case.rows)) + "]").encode()
        operation = lambda: schema.validate_json(payload)
        size = len(payload)
    def checker(report):
        assert report.valid and report.rows_examined == case.rows
        return report.managed_bytes, 0, report.effective_workers
    return operation, checker, size, None


def sample_rss(operation, checker):
    process = psutil.Process()
    start = process.memory_info().rss
    done = Event()
    samples = [start]

    def sample():
        while not done.wait(.001):
            samples.append(process.memory_info().rss)

    sampler = Thread(target=sample)
    sampler.start()
    try:
        output = operation()
        samples.append(process.memory_info().rss)
        checker(output)
    finally:
        done.set()
        sampler.join()
    return {"baseline": start, "peak": max(samples), "sample_count": len(samples),
            "delta": max(samples) - start}


def measure(case, repeats, rss):
    if case.route in {"report", "count", "output", "peer-count", "peer-output"}:
        operation, checker, input_bytes, digest = arrow_case(case)
    elif case.route in {"python", "json"}:
        operation, checker, input_bytes, digest = control_case(case)
    else:
        operation, checker, input_bytes, digest = ledger_case(case)
    checker(operation())
    gc.collect()
    times = []
    for _ in range(repeats):
        start = perf_counter_ns()
        result = operation()
        times.append(perf_counter_ns() - start)
        managed, output_bytes, workers = checker(result)
        del result
    row = {"case": vars(case), "elapsed_ns": times, "input_bytes": input_bytes,
           "fixture_sha256": digest, "managed_bytes": managed, "retained_arrow_bytes": output_bytes,
           "effective_workers": workers}
    if rss:
        row["sampled_rss_bytes"] = sample_rss(operation, checker)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("qualification", "smoke", "controls"), default="qualification")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--wheel-sha256")
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--child", type=int)
    args = parser.parse_args()
    cases = matrix(args.suite)
    if args.child is not None:
        # Rotate the order across fresh processes. Sample memory separately
        # from the timed repetitions to keep the sampler out of timing.
        rotation = args.child * (len(cases) // 3)
        cases = cases[rotation:] + cases[:rotation]
        print(json.dumps({case.id: measure(case, args.repeats, args.child == 0) for case in cases}))
        return
    if not args.output or args.processes < 1 or args.repeats < 1:
        parser.error("provide --output and positive process and repetition counts")
    trials = [
        json.loads(subprocess.check_output([sys.executable, __file__, "--suite", args.suite,
                                           "--repeats", str(args.repeats), "--child", str(i)]))
        for i in range(args.processes)
    ]
    metrics = {}
    for case in cases:
        samples = [trial[case.id] for trial in trials]
        latency = median(median(sample["elapsed_ns"]) for sample in samples)
        byte_count = samples[0]["input_bytes"]
        metrics[case.id] = {"median_ns": latency, "rows_per_second": case.rows * 1e9 / latency,
                            "input_bytes_per_second": byte_count * 1e9 / latency if byte_count else None}
    args.output.write_text(json.dumps({
        "platform": platform.platform(), "python": sys.version, "pyarrow": pa.__version__,
        "licanius": version("licanius"), "wheel_sha256": args.wheel_sha256,
        "suite": args.suite, "metrics": metrics, "trials": trials,
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
