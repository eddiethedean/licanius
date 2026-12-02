# Licanius

![Licanius sword logo](https://raw.githubusercontent.com/eddiethedean/licanius/719054e1a0ac4d2b800b64d014ba84ed77b13e82/docs/assets/licanius-mark.png)

[![PyPI version](https://img.shields.io/pypi/v/licanius?label=PyPI&logo=pypi&logoColor=white&color=087f8c)](https://pypi.org/project/licanius/)
[![Documentation status](https://readthedocs.org/projects/licanius/badge/?version=stable)](https://licanius.readthedocs.io/en/stable/)
[![CI status](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://licanius.readthedocs.io/en/latest/docs/RELEASING/#python-wheel-targets)
[![Native Rust](https://img.shields.io/badge/Rust-native-CE412B?logo=rust&logoColor=white)](https://licanius.readthedocs.io/en/latest/docs/ARCHITECTURE/)
[![MIT license](https://img.shields.io/badge/License-MIT-087f8c)](https://github.com/eddiethedean/licanius/blob/main/LICENSE)

**Validate more. Allocate less.**

Licanius is a Rust-powered Python validation library for existing Arrow data and Python records. Define a schema, compile it once, and validate large datasets with exact failure counts, bounded diagnostics, and no implicit reconstruction.

[Documentation](https://licanius.readthedocs.io/en/stable/) · [API reference](https://licanius.readthedocs.io/en/stable/docs/API/) · [Benchmarks](https://licanius.readthedocs.io/en/latest/docs/BENCHMARKS/) · [Roadmap](https://licanius.readthedocs.io/en/latest/ROADMAP/)

## Install

```bash
python -m pip install licanius
```

The quick start works with the published 0.2.0 wheel and the 0.3.0 candidate. Install the optional producer with `python -m pip install pyarrow` to run the Arrow example.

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
report = schema.validate_many(table)
assert report.rows_examined == 3 and report.error_count == 1
print(report.errors[0].row)  # 2 (zero-based)
```

Find more examples in the published [schema guide](https://licanius.readthedocs.io/en/stable/docs/guide/SCHEMAS/), [Python records guide](https://licanius.readthedocs.io/en/stable/docs/guide/ROWS/), [Arrow guide](https://licanius.readthedocs.io/en/stable/docs/guide/ARROW/), [coercion guide](https://licanius.readthedocs.io/en/stable/docs/guide/COERCION/), and [memory and diagnostics guide](https://licanius.readthedocs.io/en/stable/docs/guide/RESOURCES/).

## Try the 0.3.0 candidate

To try native Arrow workers and exact failure summaries before publication, build and install the pre-tag candidate in a separate Python 3.11+ environment with Git and Rust installed. The source pins Rust 1.96.0 through `rust-toolchain.toml`.

```bash
python -m pip install "licanius @ git+https://github.com/eddiethedean/licanius.git@6e744894c463f0c845302fc4a986e06ff355fada"
```

See the candidate examples for [Arrow workers](https://licanius.readthedocs.io/en/latest/docs/guide/ARROW/#native-partitions) and [failure summaries](https://licanius.readthedocs.io/en/latest/docs/guide/RESOURCES/#exact-failure-summaries).

## Performance and memory at a glance

| **0.803 ms** | **62,752 bytes** | **4.856 ms** |
|:---:|:---:|:---:|
| Validate 5M Arrow rows with four workers | Managed Arrow workspace at cap 100, four workers | Validate 100K Python records |

![Arrow validation latency, worker scaling, managed workspace, and sampled process RSS](https://raw.githubusercontent.com/eddiethedean/licanius/1f99f811eb45f1b710b9990a55c2fb0c728cd3ac/docs/benchmark-graphics/phase-0.3.0-arrow.png)

On the prepared five-million-row Arrow workload, the paired latency ratio was **19.16×** against single-thread PyArrow compute with one Licanius worker and **2.38×** against the published 0.2.0 wheel with four workers. Matching Polars expressions took 20.652 ms with one thread, and Licanius took 1.921 ms on the same frame layout with one worker. The peer comparators return exact counts. Licanius also retains up to 100 ordered error details.

![Python record validation, summary overhead, and optional coercion latency](https://raw.githubusercontent.com/eddiethedean/licanius/1f99f811eb45f1b710b9990a55c2fb0c728cd3ac/docs/benchmark-graphics/phase-0.3.0-rows.png)

Measurements use 0.3.0 candidate wheels built in release mode on an Apple M4 Pro. Managed workspace covers reserved engine capacity. Process RSS includes producer and runtime allocations, and normalization allocates requested output separately. See the [full benchmark results](https://licanius.readthedocs.io/en/latest/docs/BENCHMARKS/), [release evidence](https://licanius.readthedocs.io/en/latest/docs/releases/0.3.0/), and [interactive explorer](https://licanius.readthedocs.io/en/latest/docs/benchmark-graphics/phase-0.3.0-explorer.html).

## Why Licanius?

- **Zero-copy Arrow ingestion:** Validate compatible CPU Arrow buffers without rebuilding arrays. Producers may allocate during export.
- **Native Python validation:** Validate exact dictionaries and finite iterables without creating model objects; reuse the same compiled schema.
- **Strict by default:** Fixed-width types, built-in `int`, `float`, and `bool` aliases, numeric constraints, nullability, and exact shape.
- **Explicit memory control:** Set a managed workspace budget and deterministic error-detail cap without losing exact counts. Bound validated rows or batches, with at most one extra pull for generic sources to detect excess.
- **Optional coercion:** Check numeric/boolean text and lossless scalar conversions, or explicitly request copy-on-write normalized dictionaries. Normalized Python output can allocate proportionally to the input.
- **No Python runtime dependencies.** CPython 3.11+ with Rust-powered wheels.

## Compatibility

Licanius supports flat fixed-width numeric and Boolean schemas, compatible CPU Arrow tables, batches and streams, and exact Python dictionaries. The 0.3.0 candidate adds an Arrow worker ceiling and opt-in field and code summaries for Arrow and Python records. Defaults use one worker with summaries disabled.

Wheels target Linux (glibc/musl), macOS and Windows on x86-64 and ARM64. Windows ARM64 supports Python records. See the [platform matrix](https://licanius.readthedocs.io/en/latest/docs/RELEASING/#python-wheel-targets) and [roadmap](https://licanius.readthedocs.io/en/latest/ROADMAP/).

## Documentation and contributing

- [Published API reference](https://licanius.readthedocs.io/en/stable/docs/API/) · [0.3.0 candidate API reference](https://licanius.readthedocs.io/en/latest/docs/API/)
- [Performance methodology](https://licanius.readthedocs.io/en/latest/docs/PERFORMANCE/)
- [Contributing guidelines](https://licanius.readthedocs.io/en/latest/CONTRIBUTING/) · [Changelog](https://licanius.readthedocs.io/en/latest/CHANGELOG/) · [Issues](https://github.com/eddiethedean/licanius/issues)

MIT licensed. See the [license](https://github.com/eddiethedean/licanius/blob/main/LICENSE) and [third-party notices](https://licanius.readthedocs.io/en/latest/LICENSES/THIRD-PARTY-NOTICES/).
