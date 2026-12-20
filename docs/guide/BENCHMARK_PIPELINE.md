# Benchmark your pipeline

Measure the inputs and reporting behavior your application uses. Start with a small known fixture to check correctness, then repeat with representative layouts, row counts, null patterns, and failure densities. Record the Licanius and producer versions, Python, hardware, input shape, and worker ceiling. [Published benchmarks](../BENCHMARKS.md) · [Repository benchmark protocol](../PERFORMANCE.md#measurement-protocol)

## Measure preparation and validation separately

Save the example as `benchmark_arrow.py`. It times construction of a prepared Arrow table separately from public validation. The validation timer includes the call and construction of its report. Each report is checked and released before the next timed call. Replace the fixture with a representative prepared batch and set the expected report from a trusted reference before using the result.

```python
from importlib.metadata import version
import json
import platform
from statistics import median
import sys
from time import perf_counter_ns
from typing import Annotated

import licanius as lc
import pyarrow as pa


class Reading(lc.ValidationModel):
    value: Annotated[lc.UInt64, lc.Ge(1)]


options = lc.ValidationOptions(max_errors=100, summarize=True)
started = perf_counter_ns()
values = pa.array([2] * 99_999 + [0], type=pa.uint64())
table = pa.table({"value": values})
reader = lc.arrow.read(table, workers=1)
prepare_ns = perf_counter_ns() - started


def check_result(report):
    assert report.rows_examined == table.num_rows and report.error_count == 1
    assert report.errors[0].row == 99_999
    assert report.failure_summary[0].count == 1


def main():
    if sys.argv[1:] == ["--rss"]:
        print("ready", flush=True)
        if input() != "start":
            raise SystemExit("Expected the sampler to release the ready process")
        report = reader.validate(Reading, options=options)
        check_result(report)
        print(json.dumps({"managed_bytes": report.workspace.managed_bytes}), flush=True)
        return

    for _ in range(2):
        check_result(reader.validate(Reading, options=options))
    samples_ns = []
    for _ in range(5):
        started = perf_counter_ns()
        report = reader.validate(Reading, options=options)
        samples_ns.append(perf_counter_ns() - started)
        check_result(report)
        managed_bytes = report.workspace.managed_bytes
        effective_workers = report.execution.effective_workers
        del report

    print(json.dumps({
        "licanius": version("licanius"),
        "pyarrow": pa.__version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "rows": table.num_rows,
        "schema": str(table.schema),
        "options": {"max_errors": 100, "workers": 1, "summarize": True},
        "producer_buffer_bytes": table.get_total_buffer_size(),
        "prepare_ns": prepare_ns,
        "validation_ns": samples_ns,
        "median_validation_ns": median(samples_ns),
        "managed_bytes": managed_bytes,
        "effective_workers": effective_workers,
    }))


main()
```

Run this in three fresh processes and keep each output. Report the median of the process medians alongside the options. For streams, construct a fresh reader for each call. Measure file reading, decoding or conversion, and any downstream decision explicitly when reporting an end-to-end pipeline time.

```bash
for trial in 1 2 3; do
  python benchmark_arrow.py
done
```

## Sample process memory separately

The report's `managed_bytes` measures reserved native workspace. To measure process RSS, install `psutil` from the [benchmark requirements](../../benchmarks/README.md#phase-04-encoded-arrow-and-report-quotas) or run `python -m pip install "psutil==7.2.2"`. Save the observer as `sample_rss.py` beside the timing script. Run it separately with `python sample_rss.py` to keep RSS sampling outside the timing run.

```python
import json
from pathlib import Path
import subprocess
import sys
from time import sleep

import psutil


script = Path(__file__).with_name("benchmark_arrow.py")
interval_seconds = 0.001
with subprocess.Popen(
    [sys.executable, str(script), "--rss"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    text=True,
) as child:
    if child.stdout.readline().strip() != "ready":
        raise SystemExit("Benchmark did not reach the input-ready checkpoint")
    process = psutil.Process(child.pid)
    baseline = peak = process.memory_info().rss
    samples = 1
    child.stdin.write("start\n")
    child.stdin.flush()
    while child.poll() is None:
        try:
            peak = max(peak, process.memory_info().rss)
        except psutil.NoSuchProcess:
            break
        samples += 1
        sleep(interval_seconds)
    if child.wait() != 0:
        raise SystemExit("Benchmark process failed")
    result = json.loads(child.stdout.read())

result.update(
    rss_baseline_bytes=baseline,
    rss_sampled_peak_bytes=peak,
    rss_samples=samples,
    rss_nominal_interval_ms=interval_seconds * 1_000,
)
print(json.dumps(result))
```

The input-ready baseline includes the producer input and initialized runtime. Sampled RSS can miss short peaks. Record baseline, peak, sample count, and nominal interval alongside managed workspace and producer buffer sizes. Keep report and producer lifetimes consistent across comparisons. When comparing validation paths, match accepted inputs, complete versus early-exit scans, and the report or output each path constructs.
