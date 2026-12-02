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
python -m pip install "licanius>=0.2.0"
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
report = schema.validate_many(table)
assert report.rows_examined == 3 and report.error_count == 1
print(report.errors[0].row)  # 2 (zero-based)
```

For more examples, explore the [schema guide](https://licanius.readthedocs.io/en/latest/docs/guide/SCHEMAS/), [Python records](https://licanius.readthedocs.io/en/latest/docs/guide/ROWS/), [Arrow validation](https://licanius.readthedocs.io/en/latest/docs/guide/ARROW/), [coercion guide](https://licanius.readthedocs.io/en/latest/docs/guide/COERCION/), and [memory, limits and diagnostics](https://licanius.readthedocs.io/en/latest/docs/guide/RESOURCES/).

## Performance and memory at a glance

| **1.728 ms** | **56,224 bytes** | **4.525 ms** |
|:---:|:---:|:---:|
| Validate 5M Arrow rows | Managed workspace for 100K–5M Arrow rows | Validate 100K Python records |

![Line graph of Arrow validation runtime at 100K, 1M and 5M rows for Licanius 0.2.0, PyArrow and Polars](https://raw.githubusercontent.com/eddiethedean/licanius/2b83dd89d498009abf9a722d345687d0eb00c30d/docs/benchmark-graphics/phase-0.2.0-branded-lines-arrow-runtime.png)

On the measured five-million-row Arrow workload, Licanius was **20.8× faster than PyArrow compute** and **11.8× faster than native Polars expressions**. It retains up to 100 ordered error details; the baselines return exact counts without ordered details.

![Line graphs of managed Arrow workspace and separately sampled process RSS from 100K to 5M rows](https://raw.githubusercontent.com/eddiethedean/licanius/2b83dd89d498009abf9a722d345687d0eb00c30d/docs/benchmark-graphics/phase-0.2.0-branded-lines-arrow-memory.png)

The three-column Arrow schema used 56,224 bytes of managed workspace at all three measured sizes with `max_errors=100`. **Managed workspace is not total process RAM:** source data, producer allocations, Python objects, normalized output and allocator overhead are outside that budget.

On 100K strict Python records, report-only Licanius took **4.525 ms** and **0.078 MiB** sampled RSS increase. Retained Pydantic models took 75.499 ms / 48.438 MiB; retained msgspec Structs took 4.856 ms / 6.828 MiB. The output representations and reporting obligations differ.

Additional matched-layout comparisons against **Pandera, Patito, FrameLaw, Great Expectations and Soda** include varied data and 1% invalid inputs: [see the expanded benchmark charts](https://licanius.readthedocs.io/en/latest/docs/BENCHMARKS/#expanded-comparisons-dataframe-and-data-quality-frameworks).

These are synthetic, single-worker measurements of the hardened release-profile 0.2.0 build before publication, on an Apple M4 Pro. They are not universal speedup or RAM guarantees. See the [full benchmark results](https://licanius.readthedocs.io/en/latest/docs/BENCHMARKS/) for timing and RSS tables, Pydantic, msgspec, Pandera, Patito, FrameLaw, Great Expectations and Soda comparisons, coercion results, raw data and the [interactive explorer](https://licanius.readthedocs.io/en/latest/docs/benchmark-graphics/phase-0.2.0-branded-lines-explorer.html).

## Why Licanius?

- **Zero-copy Arrow ingestion:** Validate compatible CPU Arrow buffers without rebuilding arrays. Producers may allocate during export.
- **Native Python validation:** Validate exact dictionaries and finite iterables without creating model objects; reuse the same compiled schema.
- **Strict by default:** Fixed-width types, built-in `int`, `float`, and `bool` aliases, numeric constraints, nullability, and exact shape.
- **Explicit memory control:** Set a managed workspace budget and deterministic error-detail cap without losing exact counts. Bound validated rows or batches, with at most one extra pull for generic sources to detect excess.
- **Optional coercion:** Check numeric/boolean text and lossless scalar conversions, or explicitly request copy-on-write normalized dictionaries. Normalized Python output can allocate proportionally to the input.
- **No Python runtime dependencies.** CPython 3.11+ with Rust-powered wheels.

## Compatibility

0.2.0 supports flat fixed-width numeric and Boolean schemas, compatible CPU Arrow tables/batches/streams, and exact Python dictionaries. Wheels target Linux (glibc/musl), macOS and Windows on x86-64 and ARM64; Windows ARM64 Arrow producer support is not yet established. Direct Polars ingestion, string fields, nested models, raw JSON/CSV, parallel workers and FastAPI are later roadmap features. See the [platform matrix](https://licanius.readthedocs.io/en/latest/docs/RELEASING/#python-wheel-targets) and [roadmap](https://licanius.readthedocs.io/en/latest/ROADMAP/) for details.

### Phase 0.3 development build

The repository build adds native Arrow worker requests and exact field/code summaries for Arrow and Python records. Existing calls use one worker and keep summaries disabled by default. The published install command above selects the released interface. The [Phase 0.3 release candidate](https://github.com/eddiethedean/licanius/pull/3) passed the eight-target CI matrix. SIMD throughput review and release approval remain open. See the [Phase 0.3 plan](https://licanius.readthedocs.io/en/latest/docs/phases/0.3/), [candidate API](https://licanius.readthedocs.io/en/latest/docs/API/), and [benchmark evidence](https://licanius.readthedocs.io/en/latest/docs/releases/phase-0.3-candidate/).

## Documentation and contributing

- [Full API reference](https://licanius.readthedocs.io/en/latest/docs/API/)
- [Performance methodology](https://licanius.readthedocs.io/en/latest/docs/PERFORMANCE/)
- [Contributing guidelines](https://licanius.readthedocs.io/en/latest/CONTRIBUTING/) · [Changelog](https://licanius.readthedocs.io/en/latest/CHANGELOG/) · [Issues](https://github.com/eddiethedean/licanius/issues)

MIT licensed. See the [license](https://github.com/eddiethedean/licanius/blob/main/LICENSE) and [third-party notices](https://licanius.readthedocs.io/en/latest/LICENSES/THIRD-PARTY-NOTICES/).
