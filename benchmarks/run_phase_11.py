"""Run installed ordered Arrow benchmarks and sample worker RSS externally."""

import argparse
import json
import os
import platform
from statistics import median
import subprocess
import sys
import time


def measure(args):
    import licanius as lc
    import numpy as np
    import pyarrow as pa

    class Event(lc.ValidationModel):
        group: lc.UInt64
        sequence: lc.UInt64
        cents: int

    class Payload(lc.ValidationModel):
        cents: int

    class NestedEvent(lc.ValidationModel):
        group: lc.UInt64
        sequence: lc.UInt64
        payload: Payload

    ref = lc.FieldRef
    group_size = args.rows if args.variant == "one" else 1 if args.variant == "many" else 1000
    sparse = args.variant in {"ordered", "plain", "nested", "predicate"}
    indices = np.arange(args.rows, dtype=np.int64)
    groups = indices // group_size
    sequence = indices + indices // 4096 if sparse else indices
    cents = np.ones(args.rows, dtype=np.int64)
    if sparse:
        cents[63_999::64_000] = 2

    nested = args.variant == "nested"
    model = NestedEvent if nested else Event
    amounts = pa.array(cents)
    records = pa.record_batch(
        [pa.array(groups, type=pa.uint64()), pa.array(sequence, type=pa.uint64()),
         pa.StructArray.from_arrays([amounts], names=["cents"]) if nested else amounts],
        names=["group", "sequence", "payload" if nested else "cents"],
    )
    parts = [records.slice(start, args.batch) for start in range(0, args.rows, args.batch)]
    if len(parts) > 1:
        parts.insert(1, records.slice(0, 0))

    expected = []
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
        schema = model.compile(dataset_rules=(
            lc.SequenceStep("step", ref("sequence")),
            lc.GroupCount("count", by=key, lower=group_size, upper=group_size),
            lc.GroupSum("sum", ref("cents"), by=key, lower=group_size, upper=group_size),
        ))
        if sparse:
            expected.extend((row, "sequence_step", "step") for row in range(4096, args.rows, 4096))
            expected.extend((row, "group_sum_bounds", "sum") for row in range(63_999, args.rows, 64_000))
        expected_count = len(expected)
        expected.sort()
        expected = expected[:args.cap]

    def run():
        source = pa.RecordBatchReader.from_batches(records.schema, parts)
        start = time.perf_counter_ns()
        report = schema.validate_many(source, max_errors=args.cap)
        elapsed = time.perf_counter_ns() - start
        assert report.rows_examined == args.rows and report.error_count == expected_count
        assert [(e.row, e.code, e.rule_id) for e in report.errors] == expected
        return elapsed, report

    for _ in range(2):
        run()
    print("ready", flush=True)
    sys.stdin.readline()
    samples = [run() for _ in range(args.calls)]
    report = samples[-1][1]
    print(json.dumps({
        "times_ns": [elapsed for elapsed, _ in samples],
        "rows": args.rows, "groups": (args.rows + group_size - 1) // group_size,
        "batch_count": len(parts), "batch_size": args.batch,
        "managed_bytes": report.managed_bytes, "capacities": dict(report.capacities),
        "dataset_plan_bytes": getattr(schema._native_schema, "prepared_dataset_bytes", 0),
        "effective_workers": report.effective_workers,
        "prepared_arrow_bytes": records.nbytes, "error_count": expected_count,
        "cap": args.cap, "pyarrow": pa.__version__, "numpy": np.__version__,
    }), flush=True)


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
    print(json.dumps({
        "configuration": args.variant, "platform": platform.platform(),
        "python": platform.python_version(), "host_cpu_count": os.cpu_count(),
        "sampler_interval_ms": 1, "runs": results,
        "median_process_medians_ms": median(median(run["times_ns"]) for run in results) / 1e6,
    }, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--batch", type=int, default=4096)
    parser.add_argument("--cap", type=int, default=100)
    parser.add_argument("--variant", choices=["ordered", "one", "many", "plain", "nested", "predicate"], default="ordered")
    parser.add_argument("--calls", type=int, default=5)
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if min(args.rows, args.batch, args.calls, args.processes) <= 0 or args.cap < 0:
        parser.error("positive row, batch and repetition counts and a nonnegative cap are required")
    if args.variant == "ordered" and args.rows % 1000:
        parser.error("the ordered fixture requires a full final group")
    if args.worker:
        measure(args)
    else:
        sample(args)


if __name__ == "__main__":
    main()
