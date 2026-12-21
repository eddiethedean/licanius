"""Compare streamed CSV filtering with pandas-first Licanius pipelines."""

import argparse
import csv
import gc
import json
import platform
import resource
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

import licanius as lc
import numpy as np
import pandas as pd
import psutil
import pyarrow as pa
from benchmark import ARTIFACTS, artifact_hashes, command, source_hashes
from licanius_arrow import _arrow_native
from licanius_csv_prototype import CsvValidator
from workloads import Order

METHODS = ("streaming", "pandas_arrow", "pandas_records")
CASES = {"sparse": 1009, "half": 2}
FIELDS = ("quantity", "order_id", "price", "paid", "memo", "comment")
TEXT_SOURCES = dict.fromkeys(("quantity", "order_id", "price", "paid"), lc.Utf8)
CSV_OPTIONS = {"dtype": pd.ArrowDtype(pa.string()), "na_filter": False, "engine": "c"}
BATCH_ROWS = 8192
BATCH_OPTIONS = lc.ValidationOptions(
    max_errors=BATCH_ROWS * len(FIELDS), summarize=True
)
FILTER_OPTIONS = lc.ValidationOptions(max_errors=100, summarize=True)
SCRIPT = Path(__file__).resolve()
SAMPLE_INTERVAL = 0.001
MIB = 1024**2


def write_fixtures(path, golden_path, rows, stride):
    """Write both the full CSV and an independent ordinal-based reference file."""
    with (
        path.open("w", encoding="utf-8", newline="") as source,
        golden_path.open("w", encoding="utf-8", newline="") as reference,
    ):
        all_rows, accepted = csv.writer(source), csv.writer(reference)
        all_rows.writerow(FIELDS)
        accepted.writerow(FIELDS)
        for index in range(1, rows + 1):
            bad = index % stride == 0
            row = (
                "oops" if bad else index % 20 + 1,
                index,
                f"{index % 491}.{index % 100:02}",
                ("true" if index % 3 else "false"),
                'priority, "west"\r\n東京' if index % 7 == 0 else "shipment",
                "" if index % 5 else f"batch-{index % 13}",
            )
            all_rows.writerow(row)
            if not bad:
                accepted.writerow(row)


class Pipeline:
    def __init__(self, method):
        self.method = method
        self.schema = Order.compile()
        self.validator = CsvValidator(self.schema, coerce=True, options=FILTER_OPTIONS)

    def read(self, path):
        if self.method == "streaming":
            with self.validator.open_valid_csv(path) as source:
                frame = pd.read_csv(source, **CSV_OPTIONS)
                report = source.report
                if report is None:
                    raise AssertionError("pandas did not exhaust the source")
                return frame, {
                    "seen": report.rows_examined,
                    "rejected": source.rows_skipped,
                    "findings": report.error_count,
                    "managed_bytes": report.workspace.managed_bytes,
                }

        frame = pd.read_csv(path, **CSV_OPTIONS)
        keep = np.ones(len(frame), dtype=np.bool_)
        offset = findings = managed = 0
        for size, report in self.reports(frame):
            if (
                report.stage is not lc.ValidationStage.DATA
                or report.rows_examined != size
            ):
                raise AssertionError(f"batch did not validate the input rows: {report}")
            if report.truncated:
                raise AssertionError(
                    "rejected rows cannot be recovered from a truncated report"
                )
            window = keep[offset : offset + size]
            window[
                np.fromiter((issue.row for issue in report.errors), dtype=np.intp)
            ] = False
            offset += size
            findings += report.error_count
            managed = max(managed, report.workspace.managed_bytes)
        filtered = frame.loc[keep]
        filtered.index = pd.RangeIndex(len(filtered))
        return filtered, {
            "seen": offset,
            "rejected": len(frame) - len(filtered),
            "findings": findings,
            "managed_bytes": managed,
        }

    def reports(self, frame):
        if self.method == "pandas_arrow":
            # Both pandas paths use Arrow-backed strings. This view reuses those
            # buffers and projects them into the declared Arrow schema order.
            table = pa.Table.from_pandas(frame, preserve_index=False).select(
                self.schema.fields
            )
            for batch in table.to_batches(max_chunksize=BATCH_ROWS):
                report = lc.arrow.read(batch, text_sources=TEXT_SOURCES).validate(
                    self.schema, coerce=True, options=BATCH_OPTIONS
                )
                yield batch.num_rows, report
        else:
            for offset in range(0, len(frame), BATCH_ROWS):
                batch = frame.iloc[offset : offset + BATCH_ROWS]
                columns = batch.to_dict("list")
                keys = tuple(columns)
                rows = (
                    dict(zip(keys, values, strict=True))
                    for values in zip(*columns.values(), strict=True)
                )
                report = lc.records.read(rows).validate(
                    self.schema, coerce=True, options=BATCH_OPTIONS
                )
                yield len(batch), report


def check_counts(frame, stats, rows, rejected):
    if (
        len(frame) != rows - rejected
        or stats["seen"] != rows
        or stats["rejected"] != rejected
        or stats["findings"] != rejected
    ):
        raise AssertionError(f"unexpected accepted or rejected counts: {stats}")


def high_water_bytes():
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


def worker(args):
    method, kind, path, rows, rejected = args.worker
    path, rows, rejected = Path(path), int(rows), int(rejected)
    pipeline = Pipeline(method)
    if kind == "verify":
        expected = pd.read_csv(args.golden, **CSV_OPTIONS)
        actual, stats = pipeline.read(path)
        check_counts(actual, stats, rows, rejected)
        pd.testing.assert_frame_equal(actual, expected, check_exact=True)
        print(
            json.dumps(
                {
                    "stats": stats,
                    "dataframe_bytes": int(
                        actual.memory_usage(index=True, deep=True).sum()
                    ),
                    "dtypes": {key: str(dtype) for key, dtype in actual.dtypes.items()},
                }
            )
        )
        return
    if kind == "memory":
        gc.collect()
        before_peak = high_water_bytes()
        print("ready", flush=True)
        if sys.stdin.readline().strip() != "start":
            raise RuntimeError("RSS observer did not start the worker")
        frame, stats = pipeline.read(path)
        peak = high_water_bytes()
        check_counts(frame, stats, rows, rejected)
        print(
            json.dumps(
                {
                    "hwm_before_bytes": before_peak,
                    "hwm_peak_bytes": peak,
                    "stats": stats,
                }
            ),
            flush=True,
        )
        sys.stdin.readline()  # Keep the result live through the observer's end sample.
        return

    samples = []
    for index in range(args.warmups + args.samples):
        gc.collect()
        started = time.perf_counter_ns()
        frame, stats = pipeline.read(path)
        elapsed = time.perf_counter_ns() - started
        check_counts(frame, stats, rows, rejected)
        if index >= args.warmups:
            samples.append(elapsed)
        del frame, stats
    print(json.dumps(samples))


def sample_peak(arguments):
    with subprocess.Popen(
        arguments, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as child:
        if child.stdout.readline().strip() != "ready":
            raise RuntimeError("RSS worker exited before initialization")
        process = psutil.Process(child.pid)
        baseline = process.memory_info().rss
        peak = baseline
        samples = 1
        stop = threading.Event()

        def observe():
            nonlocal peak, samples
            while not stop.wait(SAMPLE_INTERVAL):
                try:
                    peak = max(peak, process.memory_info().rss)
                    samples += 1
                except psutil.NoSuchProcess:
                    return

        sampler = threading.Thread(target=observe)
        sampler.start()
        try:
            child.stdin.write("start\n")
            child.stdin.flush()
            line = child.stdout.readline()
            if not line:
                raise RuntimeError(
                    "RSS worker exited before producing its memory result"
                )
            result = json.loads(line)
            end = process.memory_info().rss
        finally:
            stop.set()
            sampler.join()
            child.stdin.close()
        if child.wait() != 0:
            raise RuntimeError("RSS worker failed")
    return {
        **result,
        "rss_before_bytes": baseline,
        "rss_end_bytes": end,
        "rss_sampled_peak_bytes": max(peak, end),
        "rss_samples": samples + 1,
    }


def arguments(args, method, mode, path, rows, rejected):
    return [
        sys.executable,
        str(SCRIPT),
        "--worker",
        method,
        mode,
        str(path),
        str(rows),
        str(rejected),
        "--samples",
        str(args.samples),
        "--warmups",
        str(args.warmups),
    ]


def measure_case(args, name, rows, root):
    stride = CASES[name]
    rejected = rows // stride
    path, golden = root / "source.csv", root / "golden.csv"
    write_fixtures(path, golden, rows, stride)
    results = {}
    for method in METHODS:
        result = json.loads(
            command(
                *arguments(args, method, "verify", path, rows, rejected),
                "--golden",
                str(golden),
            )
        )
        results[method] = {**result, "samples_ns": [], "memory": []}
    for trial in range(args.processes):
        for method in METHODS[trial % len(METHODS) :] + METHODS[: trial % len(METHODS)]:
            results[method]["samples_ns"].append(
                json.loads(
                    command(*arguments(args, method, "time", path, rows, rejected))
                )
            )
    for trial in range(args.memory_processes):
        for method in METHODS[trial % len(METHODS) :] + METHODS[: trial % len(METHODS)]:
            results[method]["memory"].append(
                sample_peak(arguments(args, method, "memory", path, rows, rejected))
            )
    for method, result in results.items():
        timing, memory = result["samples_ns"], result["memory"]
        for index in memory:
            if index["stats"] != result["stats"]:
                raise AssertionError("memory worker validation results changed")
        result["median_ms"] = median(median(run) for run in timing) / 1e6
        result["median_peak_rss_bytes"] = median(
            run["hwm_peak_bytes"] for run in memory
        )
        result["median_peak_above_baseline_bytes"] = median(
            max(0, run["hwm_peak_bytes"] - run["rss_before_bytes"]) for run in memory
        )
        print(
            f"{name:6} {rows:>9,} rows  {method:15} "
            f"{result['median_ms']:8.2f} ms  "
            f"{result['median_peak_rss_bytes'] / MIB:6.1f} MiB peak  {rejected:,} rejected",
            flush=True,
        )
    return {
        "case": name,
        "input_rows": rows,
        "output_rows": rows - rejected,
        "rejected_rows": rejected,
        "source_bytes": path.stat().st_size,
        "methods": results,
    }


def run(args):
    artifact_set = (
        *ARTIFACTS,
        ("licanius-arrow", _arrow_native.__file__, "licanius_arrow"),
    )
    evidence = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "repo_head": command("git", "rev-parse", "HEAD"),
        "prototype_source_sha256": source_hashes(),
        "artifacts": artifact_hashes(args.wheel_dir, artifact_set),
        "environment": {
            "platform": platform.platform(),
            "python": sys.version,
            "pandas": version("pandas"),
            "pyarrow": version("pyarrow"),
            "numpy": version("numpy"),
            "psutil": version("psutil"),
        },
        "protocol": {
            "timing_processes": args.processes,
            "warmups_per_process": args.warmups,
            "samples_per_process": args.samples,
            "memory_processes": args.memory_processes,
            "rss_poll_interval_ms": SAMPLE_INTERVAL * 1000,
            "peak_rss": "kernel process high-water mark after one end-to-end call, before any frame comparison",
            "timing": "warm filesystem and parser/model plans, from open to returned DataFrame and counts",
            "validation_batch_rows": BATCH_ROWS,
            "baseline_max_errors": BATCH_OPTIONS.max_errors,
            "streaming_max_errors": FILTER_OPTIONS.max_errors,
            "dataframe": "pandas C engine, explicit Arrow-backed UTF-8 text, NA inference disabled",
            "oracle": "independently written accepted CSV, exact pandas frame equality including dtypes and order",
        },
        "cases": [],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="licanius-pandas-csv-") as directory:
        for name in args.case or CASES:
            for rows in args.rows:
                evidence["cases"].append(
                    measure_case(args, name, rows, Path(directory))
                )
    args.out.write_text(json.dumps(evidence, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel-dir", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--rows", nargs="+", type=int, default=[100_000, 1_000_000])
    parser.add_argument("--case", action="append", choices=tuple(CASES))
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--memory-processes", type=int, default=3)
    parser.add_argument("--worker", nargs=5, help=argparse.SUPPRESS)
    parser.add_argument("--golden", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        worker(args)
    else:
        if not args.wheel_dir or not args.out:
            parser.error("--wheel-dir and --out are required")
        if (
            min(*args.rows, args.processes, args.samples, args.memory_processes) < 1
            or args.warmups < 0
        ):
            parser.error(
                "rows, processes and samples must be positive; warmups must be nonnegative"
            )
        run(args)


if __name__ == "__main__":
    main()
