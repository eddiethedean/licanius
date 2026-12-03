# Licanius

![Licanius sword logo](https://raw.githubusercontent.com/eddiethedean/licanius/719054e1a0ac4d2b800b64d014ba84ed77b13e82/docs/assets/licanius-mark.png)

[![PyPI version](https://img.shields.io/pypi/v/licanius?label=PyPI&logo=pypi&logoColor=white&color=087f8c)](https://pypi.org/project/licanius/)
[![Documentation status](https://readthedocs.org/projects/licanius/badge/?version=v0.4.0)](https://licanius.readthedocs.io/en/v0.4.0/)
[![CI status](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/License-MIT-087f8c)](https://github.com/eddiethedean/licanius/blob/main/LICENSE)

**Fast bulk validation for Arrow pipelines, with a native workspace budget.**

Validate fixed-width integers, floats, and Booleans in existing Arrow tables, batches, streams, and Python dictionaries. Compile a schema once and reuse it to get exact failure counts and an ordered sample of diagnostics. Arrow validation reads compatible flat, dictionary, and run-end buffers directly. String, temporal, and nested fields are planned.

[Start with Arrow](https://licanius.readthedocs.io/en/v0.4.0/docs/guide/QUICKSTART/#arrow-tables) · [Start with Python records](https://licanius.readthedocs.io/en/v0.4.0/docs/guide/QUICKSTART/#python-records) · [Documentation](https://licanius.readthedocs.io/en/v0.4.0/) · [API reference](https://licanius.readthedocs.io/en/v0.4.0/docs/API/)

On an Apple M4 Pro, Licanius validated five million prepared flat Arrow rows in **1.80 ms** with one requested worker. A separate fixed-shape mixed Arrow scan reserved **55.7 KiB** of managed workspace across 100K to 5M rows. [Benchmarks](https://licanius.readthedocs.io/en/v0.4.0/docs/BENCHMARKS/)

## Install

```bash
python -m pip install --only-binary=:all: "licanius==0.4.0"
```

Use CPython 3.11+. Python records need only Licanius, including on native Windows ARM64. The Arrow examples use the pinned PyArrow wheel on CPython 3.11–3.14. Check its platform requirements before installing. [Install and compatibility](https://licanius.readthedocs.io/en/v0.4.0/docs/guide/INSTALL/#tested-compatibility)

```bash
python -m pip install --only-binary=:all: "pyarrow==23.0.1"
```

[Python records quickstart](https://licanius.readthedocs.io/en/v0.4.0/docs/guide/QUICKSTART/#python-records)

## <a name="arrow-tables"></a>Arrow tables, batches, and streams

Compile the schema once and pass a CPU Arrow table, batch, or stream to `validate_many`. Column names, order, and physical types must match the schema. Use `check_schema` to check metadata before scanning values.

```python
from typing import Annotated

import licanius as lc
import pyarrow as pa

class Reading(lc.ValidationModel):
    sensor_id: lc.UInt32
    reading: Annotated[lc.Float64, lc.Ge(0.0)]

schema = Reading.compile()
table = pa.table({
    "sensor_id": pa.array([10, 11, 12], type=pa.uint32()),
    "reading": pa.array([2.5, -3.0, 1.0], type=pa.float64()),
})
assert schema.check_schema(table.schema).valid

report = schema.validate_many(table, workers=4, max_errors=1, summarize=True)
print(report.rows_examined, report.error_count)  # 3 1
assert report.failure_summary[0].count == 1
```

`error_count` is the exact issue total. `errors` is a capped sample, and `truncated` marks omitted details. With `summarize=True`, `failure_summary` gives exact counts by field and code. For Arrow streams, row indices are zero-based across all batches, and `workers` sets a ceiling on native parallelism. [Arrow validation](https://licanius.readthedocs.io/en/v0.4.0/docs/guide/ARROW/)

## <a name="quick-start"></a>Python records

Use `validate_rows` to check a finite iterable of existing dictionaries and get one report for the batch. Here the scan counts both bad readings and keeps the first detail.

```python
from typing import Annotated

import licanius as lc

class Reading(lc.ValidationModel):
    sensor_id: lc.UInt32
    reading: Annotated[lc.Float64, lc.Ge(0.0)]

schema = Reading.compile()
rows = [
    {"sensor_id": 10, "reading": 2.5},
    {"sensor_id": 11, "reading": -3.0},
    {"sensor_id": 12, "reading": -1.0},
]
report = schema.validate_rows(rows, max_errors=1, summarize=True)

print(report.error_count, report.truncated)  # 2 True
first, = report.errors
print(first.row, first.field, first.code)    # 1 reading lower_bound
assert report.failure_summary[0].count == 2
```

A separate optimized 0.4 build checked **500,000 valid Python dictionaries in 23.8 ms** on the same Apple M4 Pro, with cap 100 and summaries off. [Python record measurements](https://licanius.readthedocs.io/en/v0.4.0/docs/releases/0.4.0/#prepared-float64-and-issue-materialization)

Validation is strict by default. Use `validate_rows(..., coerce=True)` to check whether values such as numeric strings can be converted in a finite iterable of dictionaries. To get normalized records, pass an exact `list` of dictionaries to `coerce_rows(...)`. It returns `(report, normalized_rows)`. If any record is invalid, `normalized_rows` is `None`. Both calls preserve the original records. [Python records](https://licanius.readthedocs.io/en/v0.4.0/docs/guide/ROWS/) · [Coercion guide](https://licanius.readthedocs.io/en/v0.4.0/docs/guide/COERCION/)

## Encoded Arrow columns

Declare the encoding and its exact key or run-end type alongside the logical scalar. Below, the second run covers logical rows 2 and 3. Licanius counts both failures directly from the encoded buffers.

```python
from typing import Annotated

import licanius as lc
import pyarrow as pa

class Reading(lc.ValidationModel):
    zone: Annotated[lc.UInt8, lc.Dictionary(lc.Int16)]
    reading: Annotated[lc.Float64, lc.RunEndEncoded(lc.Int32), lc.Ge(0.0)]

zone = pa.DictionaryArray.from_arrays(
    pa.array([0, 1, 0, 1], type=pa.int16()),
    pa.array([2, 3], type=pa.uint8()),
)
reading = pa.RunEndEncodedArray.from_arrays(
    pa.array([2, 4], type=pa.int32()),
    pa.array([5.0, -1.0], type=pa.float64()),
)
batch = pa.record_batch([zone, reading], names=["zone", "reading"])
report = Reading.compile().validate_many(batch, max_errors=1)

print(report.error_count, report.errors[0].row)  # 2 2
assert report.truncated
```

Flat and encoded columns can share a schema. A null key, a referenced null dictionary value, and a null run all follow the field's declared nullability. Compatible buffers are borrowed during the scan. Export or flat-buffer realignment can allocate separately. [Encoded Arrow guide](https://licanius.readthedocs.io/en/v0.4.0/docs/guide/ARROW/#encoded-columns) · [Schema guide](https://licanius.readthedocs.io/en/v0.4.0/docs/guide/SCHEMAS/)

## <a name="performance-and-memory-at-a-glance"></a>Benchmarks

| Workload | 0.4.0 wheel | Comparison |
| --- | ---: | --- |
| 5M valid flat Arrow rows | **1.80 ms** | 1.85 ms in published 0.3.0 |
| 20M valid Arrow rows in 1,000 runs | **0.014 ms** | 7.281 ms over equivalent prepared flat data |
| Managed workspace for 100K retained Arrow details | **1.53 MiB** | 53.0 MiB in published 0.3.0 |

On one million all-invalid flat Arrow rows, 0.4.0 took **29.85 ms** and published 0.3.0 took **971.67 ms**. Both counted all three million failed cells and retained the same first 100,000 details.

At a fixed schema and validation configuration, managed workspace stayed at **55.7 KiB** across 100K, 1M, and 5M mixed-layout Arrow rows. Producer buffers and Python report objects use separate memory.

Timings are medians of fresh-process medians on an Apple M4 Pro, with prepared inputs and one requested worker. The 5M flat comparison uses cap 100 with summaries off. The run-end comparison and workspace scaling measurements use cap 100 with summaries on. [0.4.0 release evidence and raw measurements](https://licanius.readthedocs.io/en/v0.4.0/docs/releases/0.4.0/#versioned-wheel-benchmarks)

[![Arrow scan times over 20 million logical rows. Run-end storage took 0.014 ms for valid input and 0.033 ms with mixed failures. Prepared flat storage took 7.281 ms and 66.265 ms.](https://raw.githubusercontent.com/eddiethedean/licanius/611625f6de11ee987bed2f93c2f6456b568265ef/docs/benchmark-graphics/phase-0.4.0-layout-latency.png)](https://raw.githubusercontent.com/eddiethedean/licanius/611625f6de11ee987bed2f93c2f6456b568265ef/docs/benchmark-graphics/phase-0.4.0-layout-latency.png)

## <a name="why-licanius"></a>Reports and memory

- **Choose the amount of detail.** `max_errors` is the number of diagnostics to keep. Set it to zero for counts without details. Add `summarize=True` for exact counts by field and error code at any cap.
- **Use report indices with care.** One row can contribute several issues. When `report.truncated` is true, the retained indices can omit invalid rows. Call `report.raise_for_errors()` if your pipeline should raise on invalid data.
- **Set a native workspace budget.** `memory_budget` defaults to 64 MiB. Use `estimate_workspace` with the same mode, cap, summary setting, and Arrow worker ceiling as validation. Input buffers, Python report objects, normalized output, and runtime allocations contribute separately to process memory.
- **Bound input consumption.** Use `max_rows` for a record iterable or `max_batches` for Arrow. A generic source can yield one extra item as a limit probe.

Arrow calls with caps above 1,024 use one native sample buffer for the whole call. Schema mismatches, unsupported inputs, and exceeded limits raise exceptions. [Memory, limits and diagnostics](https://licanius.readthedocs.io/en/v0.4.0/docs/guide/RESOURCES/) · [API reference](https://licanius.readthedocs.io/en/v0.4.0/docs/API/)

[![At each of 100K, 1M, and 5M mixed Arrow rows, managed workspace stayed at 55.7 KiB with one requested worker, 66.3 KiB with four, and 77.0 KiB with eight.](https://raw.githubusercontent.com/eddiethedean/licanius/611625f6de11ee987bed2f93c2f6456b568265ef/docs/benchmark-graphics/phase-0.4.0-managed-workspace.png)](https://raw.githubusercontent.com/eddiethedean/licanius/611625f6de11ee987bed2f93c2f6456b568265ef/docs/benchmark-graphics/phase-0.4.0-managed-workspace.png)

## Benchmark details

Run-end validation evaluates run values and weights failures by the number of logical rows each run covers. Dictionary validation checks keys and referenced values. On the 0.4.0 wheel, the 5M-row valid input with 32 dictionary values used about **10 MB** of producer buffers and validated in **1.18 ms**. Its prepared flat equivalent used **40 MB** and validated in **1.81 ms**. Both used one requested worker, cap 100, and summaries enabled. [Dictionary measurements](https://licanius.readthedocs.io/en/v0.4.0/docs/releases/0.4.0/#versioned-wheel-benchmarks)

[Encoded layout and producer buffer measurements](https://licanius.readthedocs.io/en/v0.4.0/docs/releases/0.4.0/#encoded-layout-measurements) · [Full benchmark results](https://licanius.readthedocs.io/en/v0.4.0/docs/BENCHMARKS/) · [Reproduction commands](https://licanius.readthedocs.io/en/v0.4.0/benchmarks/#phase-04-encoded-arrow-and-report-quotas)

### Peer benchmarks

The published 0.3.0 wheel was measured against Arrow validation tools and Pydantic on matched, prepared inputs. The Arrow panel uses one requested worker. Each path returns its own result format, including capped diagnostics, counts, or newly constructed records.

[![Published Licanius 0.3.0 benchmark comparisons with Pandera, PyArrow Acero, Polars, and ProofFrame on 5M valid flat Arrow rows, and with Pydantic TypedDict and BaseModel on 500K valid Python records.](https://raw.githubusercontent.com/eddiethedean/licanius/8bb2e2b0b07d1b35799145d30294c297bf3ce49e/docs/benchmark-graphics/phase-0.3.0-peer-comparison.png)](https://raw.githubusercontent.com/eddiethedean/licanius/8bb2e2b0b07d1b35799145d30294c297bf3ce49e/docs/benchmark-graphics/phase-0.3.0-peer-comparison.png)

[Arrow peer workloads and reporting differences](https://licanius.readthedocs.io/en/v0.4.0/docs/BENCHMARKS/#arrow-peer-benchmarks) · [Pydantic bulk-record comparison](https://licanius.readthedocs.io/en/v0.4.0/docs/BENCHMARKS/#bulk-python-records-with-pydantic)

## Compatibility

Licanius 0.4.0 supports fixed-width integers, Float32, Float64, and Boolean fields. Use the built-in `int`, `float`, and `bool` aliases for Int64, Float64, and Bool. Wheels target x86-64 and ARM64 on Linux, macOS, and Windows. Windows ARM64 covers Python records. [Platform matrix](https://licanius.readthedocs.io/en/v0.4.0/docs/guide/INSTALL/#tested-compatibility) · [Roadmap](https://licanius.readthedocs.io/en/v0.4.0/ROADMAP/)

<a name="documentation-and-contributing"></a>[Contributing](https://licanius.readthedocs.io/en/v0.4.0/CONTRIBUTING/) · [Changelog](https://licanius.readthedocs.io/en/v0.4.0/CHANGELOG/) · [Issues](https://github.com/eddiethedean/licanius/issues) · [MIT license](https://github.com/eddiethedean/licanius/blob/main/LICENSE) · [Third-party notices](https://licanius.readthedocs.io/en/v0.4.0/LICENSES/THIRD-PARTY-NOTICES/)
