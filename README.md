# Licanius

![Licanius sword logo](https://raw.githubusercontent.com/eddiethedean/licanius/719054e1a0ac4d2b800b64d014ba84ed77b13e82/docs/assets/licanius-mark.png)

[![PyPI version](https://img.shields.io/pypi/v/licanius?label=PyPI&logo=pypi&logoColor=white&color=087f8c)](https://pypi.org/project/licanius/)
[![Documentation status](https://readthedocs.org/projects/licanius/badge/?version=latest)](https://licanius.readthedocs.io/en/latest/)
[![CI status](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/License-MIT-087f8c)](https://github.com/eddiethedean/licanius/blob/main/LICENSE)

**Validate Arrow data and Python records with exact counts and bounded diagnostics.**

Compile a schema once and reuse it across batches and record iterables. The Rust engine checks your existing input. A completed scan returns the exact issue count and a capped sample ordered by row and field. Licanius 0.4.0 also validates directly over Arrow dictionary keys and run ends.

[Documentation](https://licanius.readthedocs.io/en/latest/) · [API reference](https://licanius.readthedocs.io/en/latest/docs/API/) · [Benchmarks](https://licanius.readthedocs.io/en/latest/docs/BENCHMARKS/) · [Roadmap](https://licanius.readthedocs.io/en/latest/ROADMAP/)

## Install

```bash
python -m pip install "licanius>=0.4.0"
```

Licanius runs on CPython 3.11+ and has no Python runtime dependencies. Install `pyarrow` to run the Arrow examples.

## <a name="quick-start"></a>Python records

Declare field types and constraints, compile the schema, then pass a finite iterable of dictionaries to `validate_rows`. Here both bad readings are counted even though the report keeps only the first detail.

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

Validation is strict by default. Use `validate_rows(..., coerce=True)` to check whether values such as numeric strings can be converted in a finite iterable of dictionaries. To get normalized records, pass an exact `list` of dictionaries to `coerce_rows(...)`. It returns `(report, normalized_rows)`. If any record is invalid, `normalized_rows` is `None`. Both calls preserve the original records. [Python records](https://licanius.readthedocs.io/en/latest/docs/guide/ROWS/) · [Coercion guide](https://licanius.readthedocs.io/en/latest/docs/guide/COERCION/)

## <a name="arrow-tables"></a>Arrow tables, batches, and streams

Use `validate_many` with a compatible CPU Arrow producer. Column names, order, and physical types must match the schema. Use `check_schema` to check metadata before scanning values.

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

report = schema.validate_many(table, workers=4)
print(report.rows_examined, report.error_count)  # 3 1
```

`workers` sets a ceiling on native parallelism. A stream is processed one batch at a time, and reported row indices are zero-based across the whole stream. [Arrow validation](https://licanius.readthedocs.io/en/latest/docs/guide/ARROW/)

### Encoded Arrow columns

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

Flat and encoded columns can share a schema. A null key, a referenced null dictionary value, and a null run all follow the field's declared nullability. Compatible buffers are borrowed during the scan. Export or flat-buffer realignment can allocate separately. [Encoded Arrow guide](https://licanius.readthedocs.io/en/latest/docs/guide/ARROW/#encoded-columns) · [Schema guide](https://licanius.readthedocs.io/en/latest/docs/guide/SCHEMAS/)

## <a name="why-licanius"></a>Reports and memory

- **Choose the amount of detail.** `max_errors` is the number of diagnostics to keep. Set it to zero for counts without details. Add `summarize=True` for exact counts by field and error code at any cap.
- **Use report indices with care.** One row can contribute several issues. When `report.truncated` is true, the retained indices can omit invalid rows. Call `report.raise_for_errors()` if your pipeline should raise on invalid data.
- **Set a native workspace budget.** `memory_budget` defaults to 64 MiB. Use `estimate_workspace` with the same mode, cap, summary setting, and Arrow worker ceiling as validation. Input buffers, Python report objects, normalized output, and runtime allocations contribute separately to process memory.
- **Bound input consumption.** Use `max_rows` for a record iterable or `max_batches` for Arrow. A generic source can yield one extra item as a limit probe.

Arrow calls with caps above 1,024 use one native sample buffer for the whole call. Schema mismatches, unsupported inputs, and exceeded limits raise exceptions. [Memory, limits and diagnostics](https://licanius.readthedocs.io/en/latest/docs/guide/RESOURCES/) · [API reference](https://licanius.readthedocs.io/en/latest/docs/API/)

## <a name="performance-and-memory-at-a-glance"></a>Benchmarks

| Workload | 0.4 build | Comparison |
| --- | ---: | ---: |
| 20M valid Arrow rows in 1,000 runs | **0.016 ms** | 7.366 ms, prepared flat |
| Native workspace for 100K retained Arrow details | **1,600,608 bytes** | 55,600,304 bytes, 0.3.0 |
| 100K valid Python records | **4.876 ms** | 4.924 ms, 0.3.0 |

Measured with release-profile wheels on an Apple M4 Pro. Timings are medians of fresh-process medians with prepared inputs and one requested worker. The layout and Python timings use summaries and cap 100. The workspace comparison uses one million invalid flat rows, three million failed cells, and cap 100,000.

Encoding affects both storage and scan work. The 5M-row valid dictionary input occupied about 10 MB in producer buffers and validated in 10.181 ms. The prepared flat input occupied 40 MB and validated in 1.826 ms.

![Latency and producer buffer sizes for run-end and dictionary Arrow layouts and their prepared flat equivalents](https://raw.githubusercontent.com/eddiethedean/licanius/9283a3e0d2178dcd926496018044a1e72d6c0367/docs/benchmark-graphics/phase-0.4.0-arrow.png)

[Full-size chart (PNG)](https://raw.githubusercontent.com/eddiethedean/licanius/9283a3e0d2178dcd926496018044a1e72d6c0367/docs/benchmark-graphics/phase-0.4.0-arrow.png) · [Full benchmark results](https://licanius.readthedocs.io/en/latest/docs/BENCHMARKS/) · [0.4.0 release evidence](https://licanius.readthedocs.io/en/latest/docs/releases/0.4.0/) · [Reproduction commands](https://licanius.readthedocs.io/en/latest/benchmarks/#phase-04-encoded-arrow-and-report-quotas)

## Compatibility

Licanius 0.4.0 supports fixed-width integers, Float32, Float64, and Boolean fields. Use the built-in `int`, `float`, and `bool` aliases for Int64, Float64, and Bool. Wheels target x86-64 and ARM64 on Linux, macOS, and Windows. Windows ARM64 covers Python records. [Platform matrix](https://licanius.readthedocs.io/en/latest/docs/RELEASING/#python-wheel-targets) · [Roadmap](https://licanius.readthedocs.io/en/latest/ROADMAP/)

<a name="documentation-and-contributing"></a>[Contributing](https://licanius.readthedocs.io/en/latest/CONTRIBUTING/) · [Changelog](https://licanius.readthedocs.io/en/latest/CHANGELOG/) · [Issues](https://github.com/eddiethedean/licanius/issues) · [MIT license](https://github.com/eddiethedean/licanius/blob/main/LICENSE) · [Third-party notices](https://licanius.readthedocs.io/en/latest/LICENSES/THIRD-PARTY-NOTICES/)
