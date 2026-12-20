"""Measure the refined Phase 0.10 Arrow workload from a prepared batch to a report."""

try:
    from benchmarks.benchmark_wheels import prepared_predicate_bytes
except ImportError:  # Run as a script from the benchmarks directory.
    from benchmark_wheels import prepared_predicate_bytes
import argparse
import json
import platform
import statistics
import threading
from importlib.metadata import version
from time import perf_counter_ns
from typing import Annotated

import licanius as lc
import numpy as np
import psutil
import pyarrow as pa
import pyarrow.compute as pc


class Approval(lc.ValidationModel):
    requested: int
    limit: int


class Product(lc.ValidationModel):
    ordered: Annotated[int, lc.Alias("qty.ordered")]
    shipped: int
    price: Annotated[int, lc.Ge(0)]


class Order(lc.ValidationModel):
    approval: Approval
    products: list[Product]


def fixture(rows, shape):
    approvals = pa.StructArray.from_arrays(
        [pa.array(np.full(rows, 4, dtype=np.int64)) for _ in range(2)],
        names=["requested", "limit"],
    )
    ordered = np.full(rows * 4, 4, dtype=np.int64)
    shipped = np.full(rows * 4, 4, dtype=np.int64)
    if shape == "sparse":
        shipped[4095 * 4 + 3 :: 4096 * 4] = 5
        expected = range(4095, rows, 4096)
    elif shape == "dense":
        shipped[3::4] = 5
        expected = range(rows)
    else:
        expected = range(0)
    products = pa.StructArray.from_arrays(
        [pa.array(ordered), pa.array(shipped), pa.array(np.full(rows * 4, 10, dtype=np.int64))],
        names=["qty.ordered", "shipped", "price"],
    )
    lists = pa.ListArray.from_arrays(np.arange(0, rows * 4 + 1, 4, dtype=np.int32), products)
    return pa.record_batch([approvals, lists], names=["approval", "products"]), expected


def compile_predicates():
    def compare(left, right):
        return lc.Compare(lc.FieldRef(*left), "<=", lc.FieldRef(*right))

    return Order.compile(predicates=(
        lc.RowPredicate("approval_limit", compare(("approval", "requested"), ("approval", "limit"))),
        lc.ItemPredicate("shipped_within_order", lc.FieldRef("products"),
                         compare(("shipped",), ("ordered",))),
    ))


def measure_memory(call):
    process = psutil.Process()
    baseline = process.memory_info().rss
    peak = [baseline]
    stop = threading.Event()

    def sample():
        while not stop.wait(0.002):
            peak[0] = max(peak[0], process.memory_info().rss)

    thread = threading.Thread(target=sample)
    thread.start()
    try:
        call()
    finally:
        peak[0] = max(peak[0], process.memory_info().rss)
        stop.set()
        thread.join()
    return {"baseline_bytes": baseline, "peak_bytes": peak[0], "delta_bytes": peak[0] - baseline}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--cap", type=int, default=100)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--workload", choices=("sparse", "dense", "valid"), default="sparse")
    parser.add_argument("--route", choices=("arrow", "rows", "json", "arrow-text"), default="arrow")
    parser.add_argument("--engine", choices=("predicates", "control", "pyarrow-count"), default="predicates")
    args = parser.parse_args()
    if args.route != "arrow" and args.engine != "control":
        parser.error("select --engine control for inherited Python, JSON and Arrow-text controls")
    batch, expected = fixture(args.rows, args.workload) if args.route == "arrow" else (None, range(0))
    source_bytes = batch.get_total_buffer_size() if batch is not None else None
    if args.engine == "pyarrow-count":
        # This component includes flattening inside the measured call. It
        # omits Licanius's structural guards, other rules and ordered samples.
        def call():
            items = pc.list_flatten(batch.column(1))
            return pc.sum(pc.cast(pc.greater(items.field("shipped"), items.field("qty.ordered")), pa.int64())).as_py()

        def verify(count):
            assert count == len(expected)

    else:
        if args.route == "arrow":
            schema = compile_predicates() if args.engine == "predicates" else Order.compile()

            def call():
                return lc.arrow.read(batch, workers=args.workers).validate(
                    schema, options=lc.ValidationOptions(max_errors=args.cap)
                )
        else:
            class FlatOrder(lc.ValidationModel):
                ordered: int
                shipped: int

            schema = FlatOrder.compile()
            if args.route == "rows":
                records = [{"ordered": 4, "shipped": index % 5} for index in range(args.rows)]

                def call():
                    return lc.records.read(records).validate(schema, options=lc.ValidationOptions(max_errors=args.cap))
            elif args.route == "json":
                records = json.dumps([
                    {"ordered": 4, "shipped": index % 5} for index in range(args.rows)
                ]).encode()
                source_bytes = len(records)

                def call():
                    return lc.json.read(records).validate(schema, options=lc.ValidationOptions(max_errors=args.cap))
            else:
                batch = pa.record_batch([
                    pa.array(np.full(args.rows, 4, dtype=np.int64)),
                    pa.array([str(index % 5) for index in range(args.rows)]),
                ], names=["ordered", "shipped"])
                source_bytes = batch.get_total_buffer_size()
                text_sources = {"shipped": lc.Utf8}

                def call():
                    return lc.arrow.read(batch, text_sources=text_sources, workers=args.workers).validate(
                        schema, coerce=True, options=lc.ValidationOptions(max_errors=args.cap)
                    )

        def verify(report):
            expected_rows = expected if args.engine == "predicates" else range(0)
            assert report.rows_examined == args.rows
            assert report.error_count == len(expected_rows)
            assert [(e.row, e.path, e.code, e.rule_id) for e in report.errors] == [
                (row, ("products", 3), "predicate_failed", "shipped_within_order")
                for row in expected_rows[: args.cap]
            ]

    for _ in range(2):
        verify(call())
    result = {
        "engine": args.engine,
        "route": args.route,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "licanius": version("licanius"),
        "pyarrow": pa.__version__,
        "rows": args.rows,
        "logical_items": args.rows * 4 if args.route == "arrow" else None,
        "source_bytes": source_bytes,
        "cap": args.cap,
        "workload": args.workload if args.route == "arrow" else "valid",
        "requested_workers": args.workers,
        "rss": measure_memory(call),
    }
    samples = []
    for _ in range(args.samples):
        start = perf_counter_ns()
        report = call()
        samples.append(perf_counter_ns() - start)
        verify(report)
    result["samples_ns"] = samples
    result["median_rows_per_second"] = args.rows * 1e9 / statistics.median(samples)
    if args.engine != "pyarrow-count":
        result["effective_workers"] = report.execution.effective_workers
        result["managed_bytes"] = report.workspace.managed_bytes
        result["compiled_predicate_bytes"] = prepared_predicate_bytes(schema)
        result["reservations"] = dict(report.workspace.categories)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
