# Licanius

![Licanius sword logo](https://raw.githubusercontent.com/eddiethedean/licanius/719054e1a0ac4d2b800b64d014ba84ed77b13e82/docs/assets/licanius-mark.png)

[![PyPI version](https://img.shields.io/pypi/v/licanius?label=PyPI&logo=pypi&logoColor=white&color=087f8c)](https://pypi.org/project/licanius/)
[![Documentation status](https://readthedocs.org/projects/licanius/badge/?version=latest)](https://licanius.readthedocs.io/en/latest/)
[![CI status](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://licanius.readthedocs.io/en/latest/docs/RELEASING/#python-wheel-targets)
[![Native Rust](https://img.shields.io/badge/Rust-native-CE412B?logo=rust&logoColor=white)](https://licanius.readthedocs.io/en/latest/docs/ARCHITECTURE/)
[![MIT license](https://img.shields.io/badge/License-MIT-087f8c)](https://github.com/eddiethedean/licanius/blob/main/LICENSE)

**Validate more. Allocate less.**

Licanius is a Rust-powered Python validation library for existing Arrow data and Python records. Define a schema, compile it once, and validate large datasets with exact failure counts, bounded diagnostics, and no implicit reconstruction.

[Documentation](https://licanius.readthedocs.io/en/latest/) · [API reference](https://licanius.readthedocs.io/en/latest/docs/API/) · [Benchmarks](https://licanius.readthedocs.io/en/latest/docs/BENCHMARKS/) · [Roadmap](https://licanius.readthedocs.io/en/latest/ROADMAP/)

## Install

```bash
python -m pip install "licanius>=0.3.0"
```

For Arrow examples, also install the optional producer `pyarrow`. Licanius does not require it for Python record validation.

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

For more examples, explore the [schema guide](https://licanius.readthedocs.io/en/latest/docs/guide/SCHEMAS/), [Python records](https://licanius.readthedocs.io/en/latest/docs/guide/ROWS/), [Arrow validation](https://licanius.readthedocs.io/en/latest/docs/guide/ARROW/), [coercion guide](https://licanius.readthedocs.io/en/latest/docs/guide/COERCION/), and [memory, limits and diagnostics](https://licanius.readthedocs.io/en/latest/docs/guide/RESOURCES/).

## Performance and memory at a glance

| **0.874 ms** | **62,752 bytes** | **4.856 ms** |
|:---:|:---:|:---:|
| Validate 5M Arrow rows, four workers (peer study) | Managed Arrow workspace at cap 100, four workers | Validate 100K Python records |

On a prepared table of five million valid Arrow rows, the published 0.3.0 wheel took **1.761 ms** with one worker and **0.874 ms** with four on an Apple M4 Pro. With four workers, ProofFrame took 5.768 ms through its partition API, PyArrow Acero took 7.321 ms, and Polars expressions took 9.006 ms. Pandera took 3.664 ms with one worker through its Polars backend. The [Arrow peer benchmarks](https://licanius.readthedocs.io/en/latest/docs/BENCHMARKS/#arrow-peer-benchmarks) describe how each tool was configured and what it returns.

On 500K prepared Python dictionaries, a reused Pydantic `TypeAdapter` took **115.663 ms** with `TypedDict` and **333.637 ms** with `BaseModel`. Licanius returned its bounded report in **26.305 ms**. The [bulk Python-record benchmarks](https://licanius.readthedocs.io/en/latest/docs/BENCHMARKS/#bulk-python-records-with-pydantic) include early and late failures and describe the outputs each path produces.

The release-profile charts below come from the separate [0.3.0 release measurements](https://licanius.readthedocs.io/en/latest/docs/releases/0.3.0/), where four-worker Arrow validation took 0.803 ms.

![Arrow validation latency, worker scaling, managed workspace, and sampled process RSS](https://raw.githubusercontent.com/eddiethedean/licanius/1f99f811eb45f1b710b9990a55c2fb0c728cd3ac/docs/benchmark-graphics/phase-0.3.0-arrow.png)

![Python record validation, summary overhead, and optional coercion latency](https://raw.githubusercontent.com/eddiethedean/licanius/1f99f811eb45f1b710b9990a55c2fb0c728cd3ac/docs/benchmark-graphics/phase-0.3.0-rows.png)

Managed workspace covers reserved engine capacity. Process RSS includes producer and runtime allocations, and normalization allocates requested output separately. See the [full benchmark results](https://licanius.readthedocs.io/en/latest/docs/BENCHMARKS/), [release evidence](https://licanius.readthedocs.io/en/latest/docs/releases/0.3.0/), and [interactive explorer](https://licanius.readthedocs.io/en/latest/docs/benchmark-graphics/phase-0.3.0-explorer.html).

## Why Licanius?

- **Zero-copy Arrow ingestion:** Validate compatible CPU Arrow buffers without rebuilding arrays. Producers may allocate during export.
- **Native Python validation:** Validate exact dictionaries and finite iterables without creating model objects; reuse the same compiled schema.
- **Strict by default:** Fixed-width types, built-in `int`, `float`, and `bool` aliases, numeric constraints, nullability, and exact shape.
- **Explicit memory control:** Set a managed workspace budget and deterministic error-detail cap without losing exact counts. Bound validated rows or batches, with at most one extra pull for generic sources to detect excess.
- **Optional coercion:** Check numeric/boolean text and lossless scalar conversions, or explicitly request copy-on-write normalized dictionaries. Normalized Python output can allocate proportionally to the input.
- **No Python runtime dependencies.** CPython 3.11+ with Rust-powered wheels.

## Compatibility

0.3.0 supports flat fixed-width numeric and Boolean schemas, compatible CPU Arrow tables, batches and streams, and exact Python dictionaries. Arrow calls accept a native worker ceiling. Exact field and code summaries are opt-in on Arrow and Python record calls. Defaults use one worker with summaries disabled.

Wheels target Linux (glibc/musl), macOS and Windows on x86-64 and ARM64. Windows ARM64 supports Python records. See the [platform matrix](https://licanius.readthedocs.io/en/latest/docs/RELEASING/#python-wheel-targets) and [roadmap](https://licanius.readthedocs.io/en/latest/ROADMAP/).

## Documentation and contributing

- [Full API reference](https://licanius.readthedocs.io/en/latest/docs/API/)
- [Performance methodology](https://licanius.readthedocs.io/en/latest/docs/PERFORMANCE/)
- [Contributing guidelines](https://licanius.readthedocs.io/en/latest/CONTRIBUTING/) · [Changelog](https://licanius.readthedocs.io/en/latest/CHANGELOG/) · [Issues](https://github.com/eddiethedean/licanius/issues)

MIT licensed. See the [license](https://github.com/eddiethedean/licanius/blob/main/LICENSE) and [third-party notices](https://licanius.readthedocs.io/en/latest/LICENSES/THIRD-PARTY-NOTICES/).
