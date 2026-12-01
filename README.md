# Licanius

**Fast data validation. Predictable memory. Native Rust performance for Python.**

Licanius validates existing Arrow data and Python records without building a second dataset. Define a schema with Python annotations, compile it once, and receive a bounded validation report with exact failure counts.

**CPython 3.11+** · **Written in Rust** · **No Python runtime dependencies** · **MIT licensed**

[PyPI](https://pypi.org/project/licanius/) · [API reference](https://github.com/eddiethedean/licanius/blob/main/docs/API.md) · [Benchmarks](https://github.com/eddiethedean/licanius/blob/main/docs/BENCHMARKS.md) · [Roadmap](https://github.com/eddiethedean/licanius/blob/main/ROADMAP.md)

## Performance and memory at a glance

| **1.814 ms** | **56,224 bytes** | **4.749 ms** |
|:---:|:---:|:---:|
| Validate 5M Arrow rows | Managed workspace for 100K–5M Arrow rows | Validate 100K Python records |

![Line graph of Arrow validation runtime at 100K, 1M and 5M rows for Licanius 0.1 and 0.2, PyArrow and Polars](https://raw.githubusercontent.com/eddiethedean/licanius/b1c36fa261eea5528b01820727eeacc0a97464e9/docs/benchmark-graphics/phase-0.2.0-lines-arrow-runtime.png)

On the measured five-million-row, three-column Arrow workload, Licanius was **20.8× faster than PyArrow compute** and **12.4× faster than native Polars expressions**. It retains up to 100 ordered error details; the expression baselines return exact counts without ordered details.

> This guide covers Licanius 0.2.0. Performance figures are local, synthetic measurements of a release-profile 0.2.0 build taken before publication; the recorded binary hashes identify what was actually measured. See [benchmark details](#benchmark-details) for the complete workloads, limitations, and raw results. If you use 0.1, refer to its [versioned documentation](https://github.com/eddiethedean/licanius/tree/v0.1.0).

## Why Licanius?

| Capability | What you get |
|---|---|
| **Zero-copy Arrow ingestion** | Read compatible CPU Arrow value and validity buffers through the C Data and C Stream interfaces. Licanius does not reconstruct arrays or mutate input; producers may allocate during export. |
| **Native Python row validation** | Validate exact dictionaries in one Rust pass with a reusable compiled schema. Accept an iterable to process rows without collecting them first. |
| **Bounded diagnostics** | Count every failure while retaining only the first `max_errors` details in deterministic order. |
| **Explicit memory budget** | Estimate and limit managed native workspace per validation call; capacity is independent of row count for a fixed schema and error cap. |
| **Strict by default** | Enforce exact physical types, numeric bounds, nullability, and shape without implicit casts. |
| **Optional coercion** | Validate numeric and boolean strings without producing copies, or explicitly request normalized dictionaries with copy-on-write output. |

Use Licanius when checking large, already-prepared datasets matters more than constructing individual model objects. It's useful for ingestion checks, data pipelines, numerical tables, streaming batches, and validating Python records before expensive downstream work.

## Install

```bash
python -m pip install "licanius>=0.2.0"
```

To work with Arrow data, install PyArrow too. It is optional and is not a Licanius runtime dependency.

```bash
python -m pip install pyarrow
```

For a source checkout, follow the [development installation instructions](#development).

## Quick start

### Validate Arrow tables

Declare a schema with fixed-width types that correspond to Arrow's physical representation. The `Annotated` rules specify constraints on each value.

```python
from typing import Annotated

import pyarrow as pa

from licanius import Ge, Le, PositiveFloat, UInt8, UInt64, ValidationModel


class Employee(ValidationModel):
    id: Annotated[UInt64, Ge(1)]
    age: Annotated[UInt8, Ge(18), Le(120)]
    salary: PositiveFloat | None


schema = Employee.compile()

table = pa.table({
    "id": pa.array([1, 2, 3], type=pa.uint64()),
    "age": pa.array([30, 17, 41], type=pa.uint8()),
    "salary": pa.array([10.0, 20.0, None], type=pa.float64()),
})

report = schema.validate_many(table, max_errors=10)

print(report.valid)         # False
print(report.rows_examined) # 3
print(report.error_count)   # 1

for error in report.errors:
    print(error.row, error.field, error.code)
# 1 age lower_bound
```

Row indices are zero-based. The second row fails the age rule; the third row's null salary is valid. The original Arrow data remains unchanged.

### Validate Python records

The same model works with exact Python dictionaries, including iterables of dictionaries. There is no need to convert them to Arrow first.

```python
from typing import Annotated

from licanius import Ge, Le, PositiveFloat, UInt8, UInt64, ValidationModel


class Employee(ValidationModel):
    id: Annotated[UInt64, Ge(1)]
    age: Annotated[UInt8, Ge(18), Le(120)]
    salary: PositiveFloat | None


schema = Employee.compile()

records = [
    {"id": 1, "age": 30, "salary": 10.0},
    {"id": 2, "age": 17, "salary": 20.0},
]
report = schema.validate_rows(records, max_errors=10)
assert report.error_count == 1
assert report.errors[0].code == "lower_bound"

row_report = schema.validate_row({"id": 3, "age": 41, "salary": None})
assert row_report.valid

print(report.valid)      # False
print(row_report.valid)  # True
```

Built-in `int`, `float`, and `bool` are aliases for `Int64`, `Float64`, and `Bool`. The explicit fixed-width types let you enforce storage domains such as `UInt8`'s 0–255 range.

### Optional coercion

Use `coerce=True` to check convertible text values without reconstructing the input. Request `coerce_rows()` only if you need normalized Python dictionaries.

Continuing with the compiled `Employee` schema:

```python
text_records = [
    {"id": "4", "age": "30", "salary": "10.0"},
    {"id": "5", "age": "41", "salary": None},
]

strict_text_report = schema.validate_rows(text_records)
coercion_report = schema.validate_rows(text_records, coerce=True)
assert not strict_text_report.valid
assert coercion_report.valid

coercion_report, normalized = schema.coerce_rows(text_records)
assert coercion_report.valid
assert normalized == [
    {"id": 4, "age": 30, "salary": 10.0},
    {"id": 5, "age": 41, "salary": None},
]
assert text_records[0]["id"] == "4"  # the source list is unchanged

print(coercion_report.valid)
print(strict_text_report.valid)
print(normalized[0]["id"] == 4)
```

`coerce_rows()` requires an exact list. It returns the original list by identity when no conversions are necessary; otherwise it creates a list that reuses unchanged rows and copies only changed dictionaries. Invalid input returns a report and `None`, never partial normalized output.

Coercion is limited to specified numeric/boolean conversions and an ASCII text grammar. Numeric-object conversions must be lossless; floating-point text is parsed to rounded binary64 before target-type checks. Text tokens are limited to 128 characters before trimming; negative/overflowing unsigned values, nonfinite numbers, Unicode digits, underscores, and invalid precision are rejected. See the [coercion guide](https://github.com/eddiethedean/licanius/blob/main/docs/guide/COERCION.md) for the complete conversion matrix.

## Control validation memory and diagnostics

Every validation call accepts `max_errors` (the number of retained details) and `memory_budget` (in bytes). Smaller caps reduce retained diagnostics without sacrificing the exact failure count. Estimate native workspace for each mode before consuming the input. Choose the example that matches your quick start.

**Arrow tables** — reuse `schema` and `table` from the Arrow quick start:

```python
arrow_estimate = schema.estimate_workspace(max_errors=100)

report = schema.validate_many(
    table,
    max_errors=100,
    memory_budget=arrow_estimate.required_bytes,
)
assert report.managed_bytes == arrow_estimate.required_bytes
print(report.managed_bytes)
```

**Python records** — reuse `schema` and `records` from the Python quick start; no PyArrow is required:

```python
row_estimate = schema.estimate_workspace(max_errors=100, mode="rows")
row_report = schema.validate_rows(
    records,
    max_errors=100,
    memory_budget=row_estimate.required_bytes,
)
assert row_report.managed_bytes == row_estimate.required_bytes

print(row_report.managed_bytes)
```

The default cap is 100 and the default budget is 64 MiB. Set `max_errors=0` for count-only validation. Known insufficient workspace fails before input export or iteration. Metadata-dependent Arrow mismatch processing may require additional capacity or fail within the supplied budget.

**Managed workspace is not total process memory.** It covers the native capacity controlled by Licanius during validation. Source data, producer allocations, compiled schemas, Python objects and reports, explicit normalized output, and allocator overhead are outside that budget. RSS is sampled process memory; it may miss brief peaks.

### API at a glance

| Method | Purpose |
|---|---|
| `Model.compile()` | Compile and cache a schema; reuse it for many calls. |
| `schema.validate_many(source)` | Strict Arrow validation; `max_batches` optionally limits stream consumption. |
| `schema.validate_row(record)` | Validate a single exact dictionary. |
| `schema.validate_rows(records, coerce=False)` | Validate Python dictionaries or an iterable; use `max_rows` to bound consumption. |
| `schema.coerce_rows(records)` | Return `(report, normalized)` for an exact list. |
| `schema.check_schema(metadata)` | Check Arrow names, order, and physical types without scanning values. |
| `schema.estimate_workspace(mode=...)` | Estimate native scratch: `arrow`, `rows`, `rows_coerce`, or `rows_output`. |
| `report.raise_for_errors()` | Raise `ValidationError` using the existing report; no rescan. |

For `max_rows` and `max_batches`, a generic iterable or stream can be pulled once beyond the limit to distinguish exact exhaustion from excess. The extra item is not validated; excess raises `LimitExceededError`, never a partial report. These limits do not bound producer runtime.

Validation returns a frozen `ValidationReport` containing `valid`, `rows_examined`, `error_count`, `errors`, `truncated`, `managed_bytes`, and itemized `capacities`. A failing cell contributes one primary code; malformed records, missing fields, and unexpected keys are counted separately. Errors identify positions and rules without including input values. Arrow structural mismatches, unsupported top-level inputs, producer failures, and exceeded limits raise explicit exceptions. See the [API reference](https://github.com/eddiethedean/licanius/blob/main/docs/API.md) for report fields, diagnostic codes, and exceptions.

## Types and constraints

| Annotation | Arrow physical type | Python value |
|---|---|---|
| `UInt8`, `UInt16`, `UInt32`, `UInt64` | Unsigned integer, 8/16/32/64-bit | Exact `int` in domain |
| `Int8`, `Int16`, `Int32`, `Int64` | Signed integer, 8/16/32/64-bit | Exact `int` in domain |
| `Float32`, `Float64` | Floating-point, 32/64-bit | Finite exact `float`; Float32 must be representable |
| `Bool` | Bit-packed Boolean | Exact `bool` |
| `int`, `float`, `bool` | Aliases for `Int64`, `Float64`, `Bool` | Exact matching built-in type |

| Constraint | Meaning |
|---|---|
| `Gt(x)`, `Ge(x)`, `Lt(x)`, `Le(x)` | Exclusive and inclusive bounds |
| `Range(lo, hi)`, `Min(x)`, `Max(x)` | Inclusive ranges and bounds |
| `Eq(x)`, `Ne(x)`, `MultipleOf(x)` | Equality, inequality, and exact divisibility |
| `T \| None`, `Optional[T]`, `Nullable()` | Permit a present null value |
| `Column("Source Name")` | Map an annotation to an external Arrow column or dictionary key |
| `PositiveInt`, `NonNegativeInt`, `NegativeInt`, `NonPositiveInt` | Common signed integer constraints |
| `PositiveFloat`, `NonNegativeFloat`, `NegativeFloat`, `NonPositiveFloat` | Common finite floating-point constraints |

Apply constraints with `Annotated`, for example `Annotated[UInt8, Range(18, 120)]`. Contradictory declarations fail at compilation. Every declared field is required; a nullable field permits `None` but may not be omitted. Floating `MultipleOf` uses exact represented binary values: `0.5` is a multiple of `0.25`, while `0.3` is not a multiple of `0.1`.

## Benchmark details

All results below come from the same local, release-profile 0.2.0 pre-publication benchmark run against the actual 0.1.0 wheel downloaded from PyPI: Apple M4 Pro Mac mini, 24 GiB RAM, macOS 26.7.3, CPython 3.11.14, one configured worker. Timings are medians of three fresh process medians, with two warmups and five calls each. Input creation and schema compilation are outside the timer. Each RSS figure is a separate first-call sample with external 0.5 ms polling. An independent [Linux VM run](https://github.com/eddiethedean/licanius/blob/2fcd9a4ece8da751ba5b94629b72af2dde7f7bbc/docs/releases/0.2.0-linux-peer-matrix.json) also measured the tested manylinux wheel; the figures below are specifically from the Mac.

The static charts connect measured row counts only, using clearly labeled logarithmic axes where the ranges differ substantially. For mouse-hover comparisons and exact values by size, [download the standalone interactive HTML](https://github.com/eddiethedean/licanius/blob/b1c36fa261eea5528b01820727eeacc0a97464e9/docs/benchmark-graphics/phase-0.2.0-lines-explorer.html) and open it in a browser. The static graphics and numerical tables work directly on GitHub and PyPI.

### Arrow: speed without proportional workspace

| Prepared Arrow workload | Licanius 0.1 | Licanius 0.2.0 build | PyArrow compute | Polars expressions |
|---|---:|---:|---:|---:|
| 100K valid rows | 1.082 ms | **0.051 ms** | 0.412 ms | 0.715 ms |
| 1M valid rows | 11.060 ms | **0.353 ms** | 3.873 ms | 2.618 ms |
| 1M invalid rows (3M failed cells) | 12.176 ms | **0.377 ms** | 4.042 ms | 2.633 ms |
| 5M valid rows | 55.659 ms | **1.814 ms** | 37.652 ms | 22.544 ms |

![Line graphs of managed Arrow workspace and separately sampled process RSS from 100K to 5M rows](https://raw.githubusercontent.com/eddiethedean/licanius/b1c36fa261eea5528b01820727eeacc0a97464e9/docs/benchmark-graphics/phase-0.2.0-lines-arrow-memory.png)

Licanius used exactly **56,224 bytes** of managed native workspace for the fixed three-column schema at 100K, 1M, and 5M rows with `max_errors=100`. The separate 5M-row RSS increases were **2.094 MiB** for Licanius 0.2.0, 1.797 MiB for 0.1.0, 43.812 MiB for PyArrow, and 44.859 MiB for Polars. The expression baselines allocate temporary results; these single process samples vary and cannot establish allocation counts or a global memory limit.

### Python records: avoid model reconstruction

![Line graphs of strict validation time and sampled RSS from 100K to 500K Python records](https://raw.githubusercontent.com/eddiethedean/licanius/b1c36fa261eea5528b01820727eeacc0a97464e9/docs/benchmark-graphics/phase-0.2.0-lines-python-rows.png)

| Valid Python records | 100K runtime | 100K RSS increase | 500K runtime | 500K RSS increase |
|---|---:|---:|---:|---:|
| Licanius: bounded report | **4.749 ms** | 0.469 MiB | **23.942 ms** | 0.484 MiB |
| Pydantic: per-row model discard | 66.908 ms | 0.297 MiB | 330.336 ms | 0.547 MiB |
| Pydantic: retained model list | 86.464 ms | 48.500 MiB | 605.178 ms | 246.797 MiB |
| msgspec: per-row Struct discard | 17.069 ms | 0.234 MiB | 84.391 ms | 0.266 MiB |
| msgspec: retained Struct list | 5.102 ms | 6.906 MiB | 25.913 ms | 34.359 MiB |

Returned representations differ. Licanius checks the existing records; the peer methods construct models or Structs. Per-row discard checks acceptance but does not recreate Licanius's complete invalid-error reporting; its sampled RSS can be lower than the bounded report path. Retained model lists incur substantially more process memory on these inputs.

### Optional coercion: choose whether to keep normalized output

![Coercion runtime line graphs from 100K to 500K rows at 0%, 10%, and 100% string conversion](https://raw.githubusercontent.com/eddiethedean/licanius/b1c36fa261eea5528b01820727eeacc0a97464e9/docs/benchmark-graphics/phase-0.2.0-lines-coercion-runtime.png)

| Rows / converted | Licanius report | Licanius dict output | Pydantic discard | Pydantic model list | msgspec discard | msgspec Struct list |
|---|---:|---:|---:|---:|---:|---:|
| 100K / 0% | 5.165 ms | 5.865 ms | 67.633 ms | 79.217 ms | 16.620 ms | 5.261 ms |
| 100K / 10% | 5.828 ms | 7.092 ms | 66.611 ms | 80.020 ms | 16.870 ms | 5.603 ms |
| 100K / 100% | 9.061 ms | 16.178 ms | 72.204 ms | 86.575 ms | 19.974 ms | 8.591 ms |
| 500K / 0% | 26.108 ms | 29.693 ms | 341.019 ms | 606.317 ms | 83.785 ms | 26.044 ms |
| 500K / 10% | 28.995 ms | 36.015 ms | 340.446 ms | 605.917 ms | 87.544 ms | 28.096 ms |
| 500K / 100% | 45.998 ms | 82.164 ms | 353.247 ms | 655.892 ms | 99.724 ms | 43.949 ms |

![Sampled RSS line graphs from 100K to 500K rows for report-only coercion and retained normalized output](https://raw.githubusercontent.com/eddiethedean/licanius/b1c36fa261eea5528b01820727eeacc0a97464e9/docs/benchmark-graphics/phase-0.2.0-lines-coercion-memory.png)

The measured 0.2.0 build reserved 32,364 managed bytes for report-only coercion and 32,428 bytes for output staging, regardless of conversion rate. Retained normalized dictionaries allocate additional Python memory. msgspec remains faster at producing retained Structs on the measured coercion workloads; the outputs and diagnostic duties differ.

**Reproduce these results:** [raw peer data](https://github.com/eddiethedean/licanius/blob/6a22318ea6d28f22f250bbb1e9b49e9ed719a7b9/docs/releases/0.2.0-local-preflight.json) (186 timing process runs, 58 RSS samples) · [staged optimization results](https://github.com/eddiethedean/licanius/blob/3a29fd07ae8c6713c94fd08f53bce8347cdab72a/docs/releases/phase-0.2-gap-followup.json) · [methodology and artifact hashes](https://github.com/eddiethedean/licanius/blob/3a29fd07ae8c6713c94fd08f53bce8347cdab72a/docs/PERFORMANCE.md) · [benchmark runner](https://github.com/eddiethedean/licanius/blob/6a22318ea6d28f22f250bbb1e9b49e9ed719a7b9/benchmarks/run_phase_02.py).

## Compatibility and scope

- CPython 3.11+ stable ABI. Wheels target Linux (glibc/musl), macOS, and Windows on x86-64 and ARM64.
- Windows ARM64 has package and Python-row smoke coverage; Arrow producer support is not yet established on that platform.
- Compatible flat CPU Arrow tables, record batches and finite streams are supported. Direct Polars input is not yet supported; the benchmark uses native Polars expressions on prepared data.
- Python records must be exact built-in dictionaries with exact string keys. Do not mutate source data during validation.
- Nested models, declared text fields, raw JSON/CSV ingestion, parallel workers, and FastAPI integration are later roadmap features.

See the [schema guide](https://github.com/eddiethedean/licanius/blob/main/docs/guide/SCHEMAS.md), [platform matrix](https://github.com/eddiethedean/licanius/blob/3a29fd07ae8c6713c94fd08f53bce8347cdab72a/docs/RELEASING.md#python-wheel-targets), and [roadmap](https://github.com/eddiethedean/licanius/blob/main/ROADMAP.md) for more detail.

## Development

From a checkout containing the desired source version, use an active virtual environment and the Rust toolchain:

```bash
python -m pip install -r requirements-dev.txt
maturin develop --release --locked
python -m pytest -q
cargo test --workspace --locked
```

[Contributing guidelines](https://github.com/eddiethedean/licanius/blob/main/CONTRIBUTING.md) · [Issue tracker](https://github.com/eddiethedean/licanius/issues)

## License

[MIT License](https://github.com/eddiethedean/licanius/blob/3a29fd07ae8c6713c94fd08f53bce8347cdab72a/LICENSE) · [Third-party notices](https://github.com/eddiethedean/licanius/blob/3a29fd07ae8c6713c94fd08f53bce8347cdab72a/LICENSES/THIRD-PARTY-NOTICES.md)
