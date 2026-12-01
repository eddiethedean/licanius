# Licanius

**Low-allocation validation for Arrow tables and Python records.**

Licanius is a Rust-powered Python library for checking fixed-width numeric and boolean data without building a second dataset. Reuse one declarative schema to validate compatible Arrow arrays or exact Python dictionaries. Reports retain bounded diagnostic details while counting every issue.

> **Phase 0.2 is in development.** The Python-row and coercion APIs shown below are unreleased changes in this branch. PyPI 0.1.0 includes strict Arrow validation only; these features will be available in the 0.2.0 release after its gates pass.

![Phase 0.2 candidate Arrow memory evidence: 56,224 managed bytes at 100K, 1M and 5M rows](https://raw.githubusercontent.com/eddiethedean/licanius/v0.2.0/docs/benchmark-graphics/phase-0.2-candidate-arrow-memory.svg)

The 0.2 candidate validates five million fixed-width Arrow rows in **1.915 ms** with the same **56,224 bytes of managed Rust workspace** from 100,000 to five million rows. One separate process sampled the RSS increase at 0.891 MiB for Licanius, 43.750 MiB for PyArrow compute and 44.906 MiB for Polars expressions. These are local synthetic measurements with distinct output obligations and one RSS sample per engine; see [the full benchmark notes](#phase-02-candidate-performance-and-memory).

[Documentation](https://github.com/eddiethedean/licanius/blob/v0.2.0/docs/CONTRACT.md) · [Benchmarks](https://github.com/eddiethedean/licanius/blob/v0.2.0/docs/PERFORMANCE.md) · [Roadmap](https://github.com/eddiethedean/licanius/blob/v0.2.0/ROADMAP.md) · [GitHub](https://github.com/eddiethedean/licanius)

## Why Licanius?

- **Validate data where it lives.** The Arrow path reads compatible CPU Arrow values and validity buffers through Arrow's C Data and C Stream interfaces without copying or mutating those buffers. Producers may still allocate during export.
- **Validate Python rows in one native pass.** The row path accepts exact dictionaries with exact string keys, produces bounded diagnostics, and does not reconstruct input rows.
- **Keep native workspace predictable.** Set a per-call workspace budget and choose how many error details to retain. For a fixed schema and cap, managed workspace does not grow with row count.
- **Count every issue.** Error details are bounded, but the report keeps exact counts and deterministic ordering.
- **Use familiar declarations.** Define fixed-width fields, Python type aliases, nullable fields and numeric rules with annotations; compile the schema once.
- **Opt in to text conversion.** Coercion is explicit, uses a fixed ASCII grammar, and leaves the input unchanged. Normalized output is allocated only when requested.

## Installation

```bash
python -m pip install licanius
```

Requires CPython 3.11 or newer. Licanius has no Python runtime dependencies. To create or work with Arrow data, install PyArrow too:

```bash
python -m pip install pyarrow
```

The current PyPI 0.1.0 package does not yet contain the Phase 0.2 APIs described below. Install this branch or wait for the 0.2.0 release to use Python-row validation and coercion.

## Quick start: Arrow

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

The second row fails the minimum age rule. The third row's null salary is valid because the field is nullable. Row indices are zero-based.

## Validate Python records

A row schema can use fixed-width descriptors or Python aliases. `int` means `Int64`, `float` means `Float64`, and `bool` means `Bool`. Row validation is strict by default and requires exact built-in dictionaries with exact string keys.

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

print(report.valid)
print(row_report.valid)
```

`validate_rows()` also accepts iterables and consumes them one item at a time. An explicit `max_rows` bounds consumption and performs at most one unvalidated probe to detect excess. Invalid rows, missing fields, extra keys and invalid key types have distinct diagnostic codes. The input and its rows must not be mutated while validation is running.

## Optional coercion and normalized output

Coercion is never implicit. With `coerce=True`, report-only validation accepts supported exact source values and bounded ASCII numeric or boolean strings. `coerce_rows()` is the separate API for returning canonical dictionaries; it reuses the original list when nothing changes and uses copy-on-write when conversion is needed.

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

Text tokens are limited to 128 characters before trimming; only ASCII digits, signs, decimal points and exponents are accepted for numbers. Boolean strings are `true`/`false` (case-insensitive) or `0`/`1`. Unicode digits, underscores, `nan`, `inf`, textual null and embedded whitespace are rejected. Output objects are ordinary Python allocations and are not included in the native workspace budget.

## Memory budget and diagnostics

Estimate the workspace for a matching schema before validating. Arrow is the default estimate mode; Python rows have separate strict, coercing report-only and output-staging modes.

```python
arrow_estimate = schema.estimate_workspace(max_errors=100)
row_estimate = schema.estimate_workspace(max_errors=100, mode="rows")

report = schema.validate_many(
    table,
    max_errors=100,
    memory_budget=arrow_estimate.required_bytes,
)
assert report.managed_bytes == arrow_estimate.required_bytes

row_report = schema.validate_rows(
    records,
    max_errors=100,
    memory_budget=row_estimate.required_bytes,
)
assert row_report.managed_bytes == row_estimate.required_bytes

print(report.managed_bytes)
print(row_report.managed_bytes)
```

Use `mode="rows_coerce"` for coercing report-only validation or `mode="rows_output"` for `coerce_rows()`. These estimates cover native managed workspace, not Python output size or process RSS. Known insufficient budgets raise `MemoryBudgetError` before input export or iteration. The default budget is 64 MiB and the default diagnostic cap is 100. Set `max_errors=0` to count without retaining error samples.

**Managed workspace and RSS are different.** The native budget covers capacity controlled by Licanius during the call. It excludes source buffers and Python objects, producer or dependency allocations, compiled schemas, Python reports, explicit normalized output, allocator overhead and total process RSS. RSS is sampled process memory and can miss short peaks.

For finite Arrow streams, pass a `pyarrow.RecordBatchReader` to `validate_many()`. For Python iterables, use `max_rows` to limit consumption. Limits fail explicitly and never return a partial successful report.

## Types and numeric rules

| Annotation | Physical Arrow type | Exact Python value |
|---|---|---|
| `UInt8`, `UInt16`, `UInt32`, `UInt64` | Unsigned 8/16/32/64-bit integer | `int` in the declared range |
| `Int8`, `Int16`, `Int32`, `Int64` | Signed 8/16/32/64-bit integer | `int` in the declared range |
| `Float32`, `Float64` | 32/64-bit float | Finite `float`; Float32 must be exactly representable |
| `Bool` | Arrow boolean | Exact `bool` |
| `int`, `float`, `bool` | `Int64`, `Float64`, `Bool` aliases | Exact matching built-in type |

| Rule | Meaning |
|---|---|
| `Gt(x)` / `Ge(x)` | Greater than / greater than or equal to `x` |
| `Lt(x)` / `Le(x)` | Less than / less than or equal to `x` |
| `Range(lo, hi)` | Inclusive lower and upper bounds |
| `Min(x)` / `Max(x)` | Inclusive minimum / maximum |
| `Eq(x)` / `Ne(x)` | Equal to / not equal to `x` |
| `MultipleOf(x)` | Exact divisibility by a positive value |
| `T | None`, `Optional[T]`, `Nullable()` | Permit null for a present field |
| `PositiveFloat`, `NonNegativeFloat` | Finite float greater than zero / at least zero |
| `NegativeFloat`, `NonPositiveFloat` | Finite float less than zero / at most zero |

Apply rules with `Annotated`, for example `Annotated[UInt8, Range(18, 120)]`. Compatible bounds are combined; contradictory declarations fail when the schema is compiled. For floating `MultipleOf`, divisibility is exact on represented binary values: `0.5` is a multiple of `0.25`, but `0.3` is not a multiple of `0.1`. Fields are required unless declared nullable; a present null does not make a missing field valid.

## Schema checks and error reporting

`schema.check_schema(table.schema)` checks Arrow names, field order and physical types without reading values. Arrow metadata nullability does not replace model nullability; actual data is checked against the declaration.

Validation returns a frozen report with `valid`, `rows_examined`, exact `error_count`, bounded ordered `errors`, `truncated`, `managed_bytes` and itemized `capacities`. A failing cell contributes one primary code. Python-row shape issues include `invalid_row`, `missing_field`, `extra_field` and `invalid_key`; scalar rules report codes such as `type_mismatch`, `out_of_range`, `precision_loss`, `lower_bound`, `upper_bound` and `not_multiple_of`. Error details never include input values.

Schema mismatches, unsupported inputs, producer failures, invalid limits and insufficient workspace raise explicit exceptions instead of returning a partial report. Call `report.raise_for_errors()` when an exception is preferred; it raises with the existing report attached and does not rescan the input.

## Phase 0.2 candidate performance and memory

These are local release-profile measurements of the optimized Phase 0.2 candidate, not published-release certification. The candidate wheel still has package metadata version `0.1.0`; it was built from source commit `a8c24339848149eee2696e04d088997a52452b49` and has SHA-256 `4beae5bf18219328c322354735a487053ed0faccb4c585b1e0d486511d2d6260`. The physical host was an Apple M4 Pro Mac mini with 24 GiB RAM, running macOS 26.7.3 and CPython 3.11.14. Timings use three fresh processes, two warmups and five calls per process; each RSS result is one separate first-call process with external 0.5 ms sampling.

### Arrow validation

![Arrow runtime comparison for Licanius 0.1, the Phase 0.2 candidate, PyArrow compute and Polars expressions on four prepared workloads](https://raw.githubusercontent.com/eddiethedean/licanius/v0.2.0/docs/benchmark-graphics/phase-0.2-candidate-arrow-runtime.svg)

| Prepared Arrow workload | 0.1.0 | 0.2 candidate | PyArrow compute | Polars expressions |
|---|---:|---:|---:|---:|
| 100K valid rows | 1.197 ms | 0.042 ms | 0.442 ms | 0.680 ms |
| 1M valid rows | 11.256 ms | 0.385 ms | 3.885 ms | 3.493 ms |
| 1M invalid rows, 3M failed cells | 11.530 ms | 0.415 ms | 3.778 ms | 2.489 ms |
| 5M valid rows | 56.064 ms | 1.915 ms | 33.929 ms | 18.597 ms |

The optimized candidate is faster than the 0.1 wheel and both native expression baselines on these four workloads. For 5M valid rows, the measured median is **17.7× faster than PyArrow compute and 9.7× faster than Polars expressions**. Licanius retains up to 100 ordered details; PyArrow and Polars return exact counts without those samples, so diagnostic obligations differ.

![Managed workspace and separately sampled RSS for the Arrow validation workload](https://raw.githubusercontent.com/eddiethedean/licanius/v0.2.0/docs/benchmark-graphics/phase-0.2-candidate-arrow-memory.svg)

For the three-column, 100-error-cap workload, the candidate reserved 56,224 managed bytes at 100K, 1M and 5M rows. In the separate 5M valid-row RSS sample, increase was 0.891 MiB for the candidate, 1.000 MiB for 0.1, 43.750 MiB for PyArrow and 44.906 MiB for Polars. RSS is not the managed-memory budget; one sample per case can vary and may miss short peaks, and peer RSS includes temporary expression results.

### Python rows and optional coercion

![Runtime and sampled RSS comparison for strict validation of 100K Python records](https://raw.githubusercontent.com/eddiethedean/licanius/v0.2.0/docs/benchmark-graphics/phase-0.2-candidate-python-rows.svg)

For 100K valid strict rows, Licanius report-only took 4.789 ms. Pydantic took 79.901 ms when returning a list of models and 66.460 ms when constructing and discarding one model at a time. msgspec took 5.210 ms when returning a Struct list and 17.150 ms when constructing and discarding per row. These outputs differ: Licanius returns a bounded report without rebuilding rows, while batch peers return model/Struct objects. The discard comparisons check acceptance but do not benchmark equivalent invalid-error reports. Single-process RSS increases were 0.062 MiB for Licanius, 49.438 MiB for Pydantic’s model list, 6.516 MiB for msgspec’s Struct list, 0.188 MiB for Pydantic discard and 0.156 MiB for msgspec discard.

![Runtime comparison of report-only coercion and retained normalized output at three string-conversion rates](https://raw.githubusercontent.com/eddiethedean/licanius/v0.2.0/docs/benchmark-graphics/phase-0.2-candidate-coercion-runtime.svg)

At 100K rows, `report` means Licanius returns a bounded report; Pydantic and msgspec validate one row at a time and discard the returned object. `output` means normalized dictionaries, BaseModels or Structs respectively. The indicated percent of rows has all four fields represented as strings. msgspec remains faster for retained Struct output on the string-conversion cases; representations and full diagnostic obligations differ.

| String-converted rows | Licanius report | Licanius dict output | Pydantic report | Pydantic model list | msgspec report | msgspec Struct list |
|---|---:|---:|---:|---:|---:|---:|
| 0% | 5.262 ms | 5.776 ms | 67.937 ms | 79.058 ms | 16.670 ms | 5.176 ms |
| 10% | 5.765 ms | 7.025 ms | 68.157 ms | 79.402 ms | 16.949 ms | 5.567 ms |
| 100% | 9.139 ms | 15.830 ms | 72.547 ms | 86.508 ms | 19.918 ms | 8.580 ms |

![Separately sampled RSS increase for coercion report-only and retained outputs](https://raw.githubusercontent.com/eddiethedean/licanius/v0.2.0/docs/benchmark-graphics/phase-0.2-candidate-coercion-memory.svg)

Licanius managed workspace measured 32,364 bytes for report-only coercion and 32,428 bytes for output staging in all three conversion cases. That excludes Python output objects. At 100% conversion, sampled RSS increase was 0.062 MiB for report-only Licanius, 25.328 MiB for a list of canonical dictionaries, 54.562 MiB for Pydantic models, and 12.656 MiB for msgspec Structs. With 0% converted rows, `coerce_rows()` reuses the source list by identity. These are separate single-process first-call RSS samples, not allocation totals.

The [raw benchmark evidence](https://github.com/eddiethedean/licanius/blob/v0.2.0/docs/releases/phase-0.2-local-candidate.json) contains 117 timing process runs and 27 separate RSS runs. The [staged optimization follow-up](https://github.com/eddiethedean/licanius/blob/v0.2.0/docs/releases/phase-0.2-gap-followup.json), [same-ABI prototype comparison](https://github.com/eddiethedean/licanius/blob/v0.2.0/docs/releases/phase-0.2-same-abi-comparison.json), and [reproduction guide](https://github.com/eddiethedean/licanius/blob/v0.2.0/benchmarks/README.md) include additional results and build commands. These are synthetic desktop workloads, not isolated-host release certification or a general claim of superiority.

## Compatibility and scope

- Arrow input: compatible flat CPU Arrow tables, record batches and finite streams with the fixed-width types above. PyArrow tables and streams are tested on supported producers.
- Python rows: exact built-in dictionaries and string keys, validated as rows or an iterable of rows; optional bounded coercion is explicit.
- Python: CPython 3.11+ stable ABI; release wheels target Linux (glibc and musl), macOS, and Windows on x86-64 and ARM64. Windows ARM64 has package/API smoke coverage, but Arrow ingestion remains unsupported there until a conforming producer is tested.
- Phase 0.2 does not add nested models, strings as declared fields, direct Polars ingestion, parallel validation, raw JSON/CSV parsing or FastAPI integration. Those are later roadmap work.

See the [validation contract](https://github.com/eddiethedean/licanius/blob/v0.2.0/docs/CONTRACT.md) and [platform support matrix](https://github.com/eddiethedean/licanius/blob/v0.2.0/docs/RELEASING.md#python-wheel-targets) for details.

## Roadmap and contributing

The [roadmap](https://github.com/eddiethedean/licanius/blob/v0.2.0/ROADMAP.md) covers parallel numeric validation, strings and regex, nested models, native JSON/CSV ingestion and optional FastAPI integration. Planned features are not part of the supported API until implemented and documented.

To develop from source, install Rust and CPython, create a virtual environment, and run:

```bash
python -m pip install -r requirements-dev.txt
maturin develop --release --locked
python -m pytest -q
cargo test --workspace --locked
```

See [CONTRIBUTING.md](https://github.com/eddiethedean/licanius/blob/v0.2.0/CONTRIBUTING.md) for development guidelines.

## License

Licanius is licensed under the [MIT License](https://github.com/eddiethedean/licanius/blob/v0.2.0/LICENSE). Bundled Rust dependency licenses and notices are documented in the [third-party notices](https://github.com/eddiethedean/licanius/blob/v0.2.0/LICENSES/THIRD-PARTY-NOTICES.md).
