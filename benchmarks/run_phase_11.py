"""Run installed ordered Arrow benchmarks and sample worker RSS externally."""

import argparse
import json
import os
import platform
from statistics import median
import subprocess
import sys
import time


def duckdb_validator(pa, np, records, parts, group_size, cap):
    import duckdb

    connection = duckdb.connect(config={"threads": 1})
    layout = [("group", pa.uint64()), ("sequence", pa.uint64()), ("cents", pa.int64())]
    query = """
        WITH neighbors AS MATERIALIZED (
            SELECT *, lag("group") OVER (ORDER BY pos) AS previous_key,
                      lag(sequence) OVER (ORDER BY pos) AS previous_seq
            FROM events
        ), boundary AS (
            SELECT min(pos) AS stop FROM neighbors
            WHERE "group" IS NULL OR "group" < previous_key
        ), totals AS (
            SELECT max(pos) AS pos, count(*) AS n, sum(cents::HUGEINT) AS total,
                   count(cents) = count(*) AS available
            FROM neighbors, boundary WHERE stop IS NULL OR pos < stop
            GROUP BY "group", stop HAVING stop IS NULL OR max(pos) < stop - 1
        ), findings AS MATERIALIZED (
            SELECT pos, 0 AS priority, 'null_not_allowed' AS code, NULL::VARCHAR AS rule_id
            FROM neighbors WHERE "group" IS NULL
            UNION ALL SELECT pos, 1, 'null_not_allowed', NULL FROM neighbors WHERE sequence IS NULL
            UNION ALL SELECT pos, 2, 'null_not_allowed', NULL FROM neighbors WHERE cents IS NULL
            UNION ALL SELECT pos, 3, 'sequence_step', 'step'
                FROM neighbors WHERE sequence::HUGEINT - previous_seq::HUGEINT <> 1
            UNION ALL SELECT pos, 4, 'group_key_order', 'count'
                FROM neighbors, boundary WHERE pos = stop AND "group" IS NOT NULL
            UNION ALL SELECT pos, 5, 'group_key_order', 'sum'
                FROM neighbors, boundary WHERE pos = stop AND "group" IS NOT NULL
            UNION ALL SELECT pos, 6, 'group_count_bounds', 'count' FROM totals WHERE n <> ?
            UNION ALL SELECT pos, 7, 'group_sum_bounds', 'sum' FROM totals WHERE available AND total <> ?
        )
        SELECT (SELECT count(*) FROM findings),
               (SELECT list([pos::VARCHAR, code, rule_id] ORDER BY pos, priority)
                FROM (SELECT * FROM findings ORDER BY pos, priority LIMIT ?))
    """

    def run():
        start = time.perf_counter_ns()
        if list(zip(records.schema.names, records.schema.types)) != layout:
            raise ValueError("unexpected benchmark Arrow layout")
        table = pa.Table.from_batches(parts, schema=records.schema)
        table = table.append_column("pos", pa.array(np.arange(table.num_rows, dtype=np.int64)))
        connection.register("events", table)
        try:
            count, findings = connection.execute(query, [group_size, group_size, cap]).fetchone()
            prefix = [(int(pos), code, rule) for pos, code, rule in findings or []]
        finally:
            connection.unregister("events")
        return time.perf_counter_ns() - start, count, prefix

    return run, duckdb.__version__


def measure(args):
    from decimal import Decimal
    from typing import Annotated

    import licanius as lc
    import licanius.arrow as lca
    import numpy as np
    import pyarrow as pa

    class Event(lc.ValidationModel):
        group: lc.UInt64
        sequence: lc.UInt64
        cents: int

    class EventKey(lc.ValidationModel):
        group: lc.UInt64
        sequence: lc.UInt64 | None

    class InheritedEvent(EventKey):
        cents: int
        sequence: lc.UInt64

    class NullableEvent(lc.ValidationModel):
        group: lc.UInt64
        sequence: lc.UInt64 | None
        cents: int | None

    class DecimalEvent(lca.Model):
        group: lc.UInt64
        sequence: lc.UInt64
        cents: Annotated[Decimal, lca.Decimal256(76, 2)]

    class Payload(lc.ValidationModel):
        cents: int

    class NestedEvent(lc.ValidationModel):
        group: lc.UInt64
        sequence: lc.UInt64
        payload: Payload

    ref = lc.FieldRef
    group_size = args.rows if args.variant == "one" else 1 if args.variant == "many" else 1000
    sparse = args.variant in {"ordered", "inherited", "duckdb", "plain", "nested", "predicate"}
    indices = np.arange(args.rows, dtype=np.int64)
    groups = indices // group_size
    sequence = indices + indices // 4096 if sparse else indices
    cents = np.ones(args.rows, dtype=np.int64)
    if sparse:
        cents[63_999::64_000] = 2

    nested = args.variant == "nested"
    model = NestedEvent if nested else Event
    if args.variant == "inherited":
        model = InheritedEvent
    nullable = args.variant == "nullable"
    decimal = args.variant == "decimal"
    dense = args.variant == "dense"
    sequence_mask = None
    if nullable:
        model = NullableEvent
        sequence_mask = indices % 16 == 0
    if dense:
        sequence = indices * 2
        cents.fill(2)
    if decimal:
        model = DecimalEvent
        maximum = 10**76 - 1
        pattern = b"".join(value.to_bytes(32, "little", signed=True)
                           for value in [maximum, maximum, -maximum, -maximum])
        amounts = pa.Array.from_buffers(pa.decimal256(76, 2), args.rows,
                                       [None, pa.py_buffer(pattern * (args.rows // 4))])
    else:
        amounts = pa.array(cents, mask=sequence_mask)
    records = pa.record_batch(
        [pa.array(groups, type=pa.uint64()), pa.array(sequence, type=pa.uint64(), mask=sequence_mask),
         pa.StructArray.from_arrays([amounts], names=["cents"]) if nested else amounts],
        names=["group", "sequence", "payload" if nested else "cents"],
    )
    parts = [records.slice(start, args.batch) for start in range(0, args.rows, args.batch)]
    if len(parts) > 1:
        parts.insert(1, records.slice(0, 0))

    expected = []
    peer = None
    if args.variant == "predicate":
        schema = model.compile(predicates=(
            lc.RowPredicate("irreflexive", lc.Compare(ref("group"), "!=", ref("group"))),
        ))
        expected_count = args.rows
        expected = [(row, "predicate_failed", "irreflexive") for row in range(min(args.cap, args.rows))]
    elif args.variant in {"plain", "nested"}:
        schema = model.compile()
        expected_count = 0
    else:
        key = (ref("group"),)
        if args.variant == "duckdb":
            peer, peer_version = duckdb_validator(pa, np, records, parts, group_size, args.cap)
            schema = None
        else:
            total = lc.Coefficient(0) if decimal else group_size
            policy = "fail" if nullable else "skip"
            schema = model.compile(dataset_rules=(
                lc.SequenceStep("step", ref("sequence"), on_null=policy),
                lc.GroupCount("count", by=key, lower=group_size, upper=group_size),
                lc.GroupSum("sum", ref("cents"), by=key, lower=total, upper=total, on_null=policy),
            ))
        if sparse:
            expected.extend((row, "sequence_step", "step") for row in range(4096, args.rows, 4096))
            expected.extend((row, "group_sum_bounds", "sum") for row in range(63_999, args.rows, 64_000))
        expected_count = len(expected)
        if dense:
            expected_count = args.rows - 1 + args.rows // group_size
            expected.extend((i, "sequence_step", "step") for i in range(1, min(args.rows, args.cap + 1)))
            expected.extend((i, "group_sum_bounds", "sum") for i in range(group_size - 1, min(args.rows, args.cap + 1), group_size))
        if nullable:
            expected_count = 2 * ((args.rows + 15) // 16)
            for row in range(0, min(args.rows, 16 * args.cap), 16):
                expected.extend([(row, "dataset_null", "step"), (row, "dataset_null", "sum")])
        expected.sort(key=lambda issue: (issue[0], issue[2] == "sum"))
        expected = expected[:args.cap]

    def run():
        if peer is not None:
            elapsed, count, prefix = peer()
            assert count == expected_count and prefix == expected
            return elapsed, None
        source = pa.RecordBatchReader.from_batches(records.schema, parts)
        start = time.perf_counter_ns()
        report = lc.arrow.read(source, workers=args.workers).validate(
            schema, options=lc.ValidationOptions(max_errors=args.cap)
        )
        elapsed = time.perf_counter_ns() - start
        assert report.rows_examined == args.rows and report.error_count == expected_count
        assert report.valid == (expected_count == 0)
        assert report.truncated == (expected_count > args.cap)
        assert report.execution.requested_workers == args.workers and report.failure_summary is None
        if args.variant not in {"plain", "nested", "predicate"}:
            assert report.execution.effective_workers == 1
        assert [(e.row, e.code, e.rule_id) for e in report.errors] == expected
        return elapsed, report

    for _ in range(2):
        run()
    print("ready", flush=True)
    sys.stdin.readline()
    # Keep only the final report for metadata. Retaining every timed report
    # would inflate sampled RSS in proportion to the number of repetitions.
    times = []
    for _ in range(args.calls):
        report = None
        elapsed, report = run()
        times.append(elapsed)
    print(
        json.dumps(
            {
                "times_ns": times,
                "rows": args.rows,
                "groups": (args.rows + group_size - 1) // group_size,
                "batch_count": len(parts),
                "batch_size": args.batch,
                "managed_bytes": report.workspace.managed_bytes if report is not None else None,
                "capacities": dict(report.workspace.categories) if report is not None else {},
                "retained_native_rule_bytes": schema._wire(schema._preferred_mode).plans.retained_rule_bytes()
                if schema is not None
                else None,
                "effective_workers": report.execution.effective_workers if report is not None else 1,
                "requested_workers": args.workers,
                "duckdb": peer_version if peer is not None else None,
                "prepared_arrow_bytes": records.nbytes,
                "error_count": expected_count,
                "cap": args.cap,
                "pyarrow": pa.__version__,
                "numpy": np.__version__,
            }
        ),
        flush=True,
    )


def sample(args):
    import psutil

    command = [sys.executable, __file__, *sys.argv[1:], "--worker"]
    results = []
    for _ in range(args.processes):
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as worker:
            assert worker.stdout.readline().strip() == "ready", "benchmark worker did not warm up"
            proc = psutil.Process(worker.pid)
            baseline = peak = proc.memory_info().rss
            worker.stdin.write("run\n")
            worker.stdin.flush()
            samples = 0
            while worker.poll() is None:
                try:
                    peak = max(peak, proc.memory_info().rss)
                    samples += 1
                except psutil.NoSuchProcess:
                    break
                time.sleep(0.001)
            assert worker.returncode == 0 or worker.wait() == 0
            result = json.loads(worker.stdout.readline())
            result.update(rss_baseline=baseline, rss_peak=peak, rss_delta=peak - baseline, rss_samples=samples)
            results.append(result)
    elapsed_ns = median(median(run["times_ns"]) for run in results)
    print(json.dumps({
        "configuration": args.variant, "platform": platform.platform(),
        "python": platform.python_version(), "host_cpu_count": os.cpu_count(),
        "sampler_interval_ms": 1, "runs": results,
        "median_process_medians_ms": elapsed_ns / 1e6,
        "rows_per_second": args.rows * 1e9 / elapsed_ns,
        "groups_per_second": results[0]["groups"] * 1e9 / elapsed_ns,
    }, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--batch", type=int, default=4096)
    parser.add_argument("--cap", type=int, default=100)
    parser.add_argument("--variant", choices=["ordered", "inherited", "valid", "duckdb", "one", "many", "plain", "nested", "predicate", "dense", "nullable", "decimal"], default="ordered")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--calls", type=int, default=5)
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if min(args.rows, args.batch, args.calls, args.processes) <= 0 or args.cap < 0:
        parser.error("positive row, batch and repetition counts and a nonnegative cap are required")
    if args.variant in {"ordered", "inherited", "valid", "duckdb", "dense", "nullable", "decimal"} and args.rows % 1000:
        parser.error("the ordered fixture requires a full final group")
    if not 1 <= args.workers <= 64 or args.variant == "duckdb" and args.workers != 1:
        parser.error("worker count must be 1 through 64, with one worker for DuckDB")
    if args.worker:
        measure(args)
    else:
        sample(args)


if __name__ == "__main__":
    main()
