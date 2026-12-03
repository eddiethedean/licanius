# Licanius

![Licanius sword logo](https://raw.githubusercontent.com/eddiethedean/licanius/719054e1a0ac4d2b800b64d014ba84ed77b13e82/docs/assets/licanius-mark.png)

[![PyPI version](https://img.shields.io/pypi/v/licanius?label=PyPI&logo=pypi&logoColor=white&color=087f8c)](https://pypi.org/project/licanius/)
[![Documentation status](https://readthedocs.org/projects/licanius/badge/?version=latest)](https://licanius.readthedocs.io/en/latest/)
[![CI status](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://licanius.readthedocs.io/en/latest/docs/RELEASING/#python-wheel-targets)
[![Native Rust](https://img.shields.io/badge/Rust-native-CE412B?logo=rust&logoColor=white)](https://licanius.readthedocs.io/en/latest/docs/ARCHITECTURE/)
[![MIT license](https://img.shields.io/badge/License-MIT-087f8c)](https://github.com/eddiethedean/licanius/blob/main/LICENSE)

Licanius validates Arrow data and Python records against reusable schemas. A Rust engine counts every failure and retains an ordered prefix of diagnostics within a configurable workspace budget. Licanius 0.4.0 supports flat, dictionary-encoded, and run-end-encoded Arrow columns.

[Documentation](https://licanius.readthedocs.io/en/latest/) · [API reference](https://licanius.readthedocs.io/en/latest/docs/API/) · [Benchmarks](https://licanius.readthedocs.io/en/latest/docs/BENCHMARKS/) · [Roadmap](https://licanius.readthedocs.io/en/latest/ROADMAP/)

## Install

```bash
python -m pip install "licanius>=0.4.0"
```

Install `pyarrow` to run the Arrow examples. Python record validation has no Python runtime dependencies.

## Quick start

### Python records

```python
from typing import Annotated
from licanius import Ge, UInt64, ValidationModel

class Event(ValidationModel):
    id: Annotated[UInt64, Ge(1)]
    active: bool

schema = Event.compile()
rows = [{"id": 1, "active": True}, {"id": 0, "active": False}]

estimate = schema.estimate_workspace(max_errors=1, mode="rows")
report = schema.validate_rows(rows, max_errors=1, memory_budget=estimate.required_bytes)
assert not report.valid and report.error_count == 1
assert report.managed_bytes == estimate.required_bytes
print(report.errors[0].code)  # lower_bound

# Explicit coercion, without mutating the input
text_rows = [{"id": "42", "active": "true"}]
assert schema.validate_rows(text_rows, coerce=True).valid
report, normalized = schema.coerce_rows(text_rows)
assert report.valid and normalized == [{"id": 42, "active": True}]
assert text_rows[0]["id"] == "42"
```

### Arrow tables

```python
import pyarrow as pa
from typing import Annotated
from licanius import Ge, UInt64, ValidationModel

class Event(ValidationModel):
    id: Annotated[UInt64, Ge(1)]

schema = Event.compile()
table = pa.table({"id": pa.array([1, 2, 0], type=pa.uint64())})
assert schema.check_schema(table.schema).valid
report = schema.validate_many(table, workers=4, summarize=True)
assert report.failure_summary[0].count == 1
assert report.rows_examined == 3 and report.error_count == 1
print(report.errors[0].row)  # 2 (zero-based)
```

### Encoded Arrow columns

Declare the physical encoding alongside the scalar type and constraints. This example counts a failing run as two logical rows and retains one diagnostic.

```python
from typing import Annotated

import pyarrow as pa
from licanius import Dictionary, Int16, Int32, Range, RunEndEncoded, UInt8, ValidationModel

class Reading(ValidationModel):
    channel: Annotated[UInt8, Dictionary(Int16), Range(1, 4)]
    score: Annotated[UInt8, RunEndEncoded(Int32), Range(1, 10)]

channel = pa.DictionaryArray.from_arrays(
    pa.array([0, 1, 0, 1], type=pa.int16()), pa.array([2, 3], type=pa.uint8())
)
score = pa.RunEndEncodedArray.from_arrays(
    pa.array([2, 4], type=pa.int32()), pa.array([5, 11], type=pa.uint8())
)
batch = pa.record_batch([channel, score], names=["channel", "score"])
report = Reading.compile().validate_many(batch, max_errors=1)
assert report.error_count == 2 and report.truncated
assert report.errors[0].field == "score"
print(report.errors[0].row)  # 2 (zero-based)
```

For more examples, explore the [schema guide](https://licanius.readthedocs.io/en/latest/docs/guide/SCHEMAS/), [Python records](https://licanius.readthedocs.io/en/latest/docs/guide/ROWS/), [Arrow validation](https://licanius.readthedocs.io/en/latest/docs/guide/ARROW/), [coercion guide](https://licanius.readthedocs.io/en/latest/docs/guide/COERCION/), and [memory, limits and diagnostics](https://licanius.readthedocs.io/en/latest/docs/guide/RESOURCES/).

## Performance and memory at a glance

| **0.016 ms** | **1,600,608 bytes** | **4.876 ms** |
|:---:|:---:|:---:|
| 20M logical Arrow rows in 1,000 valid runs | Managed workspace for 100,000 Arrow error details | Validate 100K Python records |

On an Apple M4 Pro, the 20M-row run-end fixture used 12,000 bytes of producer buffers and took 0.016 ms. The equivalent prepared flat column used 160,000,000 bytes and took 7.366 ms. Dictionary encoding reduced producer memory in the measured Float64 cases. The valid 5M-row dictionary case took 10.181 ms, and its prepared flat equivalent took 1.826 ms.

For one million all-invalid flat rows, 0.4 reserved 1,600,608 bytes of managed workspace at cap 100,000. Version 0.3.0 reserved 55,600,304 bytes for the same three million failures and the same ordered prefix. The workspace budget covers engine capacity. Sampled process RSS also includes input buffers, Python reports, and runtime allocations.

![Arrow validation latency and producer buffer sizes for run-end and dictionary layouts and their prepared flat equivalents](https://raw.githubusercontent.com/eddiethedean/licanius/9283a3e0d2178dcd926496018044a1e72d6c0367/docs/benchmark-graphics/phase-0.4.0-arrow.png)

[Open the full-size benchmark chart (PNG)](https://raw.githubusercontent.com/eddiethedean/licanius/9283a3e0d2178dcd926496018044a1e72d6c0367/docs/benchmark-graphics/phase-0.4.0-arrow.png)

The Arrow layout timings use one requested worker, exact summaries, and cap 100. The Python metric measures 100K valid dictionaries with an exact summary and cap 100. [Benchmark results](https://licanius.readthedocs.io/en/latest/docs/BENCHMARKS/) · [0.4.0 release evidence](https://licanius.readthedocs.io/en/latest/docs/releases/0.4.0/) · [Historical Arrow peer benchmarks](https://licanius.readthedocs.io/en/latest/docs/BENCHMARKS/#arrow-peer-benchmarks)

## Why Licanius?

- **Borrowed Arrow buffers** support flat, dictionary, and run-end storage. Producers may allocate during export, and flat buffers can require realignment.
- **Native Python validation** checks exact dictionaries and finite iterables against a reusable compiled schema.
- **Strict defaults** enforce fixed-width types, numeric constraints, nullability, and exact shape. Common declarations use the built-in `int`, `float`, and `bool` aliases.
- **Explicit memory controls** bound native workspace and the retained error prefix. Row and batch limits can consume one extra item from generic sources to detect excess.
- **Optional Python coercion** checks numeric or Boolean text and lossless conversions. Explicit normalization allocates copy-on-write output separately.

## Compatibility

Licanius supports CPython 3.11+, compatible CPU Arrow tables, batches and streams, and exact Python dictionaries. Arrow columns use fixed-width numeric and Boolean types with flat or explicitly declared encoded storage. Arrow calls accept a worker ceiling. Exact field and code summaries are available for Arrow and Python records.

Wheels target Linux (glibc/musl), macOS and Windows on x86-64 and ARM64. Windows ARM64 supports Python records. See the [platform matrix](https://licanius.readthedocs.io/en/latest/docs/RELEASING/#python-wheel-targets) and [roadmap](https://licanius.readthedocs.io/en/latest/ROADMAP/).

## Documentation and contributing

- [Full API reference](https://licanius.readthedocs.io/en/latest/docs/API/)
- [Performance methodology](https://licanius.readthedocs.io/en/latest/docs/PERFORMANCE/)
- [Contributing guidelines](https://licanius.readthedocs.io/en/latest/CONTRIBUTING/) · [Changelog](https://licanius.readthedocs.io/en/latest/CHANGELOG/) · [Issues](https://github.com/eddiethedean/licanius/issues)

MIT licensed. See the [license](https://github.com/eddiethedean/licanius/blob/main/LICENSE) and [third-party notices](https://licanius.readthedocs.io/en/latest/LICENSES/THIRD-PARTY-NOTICES/).
