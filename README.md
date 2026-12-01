# Licanius

**Strict Arrow validation with predictable memory usage.**

Licanius is a Rust-powered Python library for validating large Apache Arrow datasets in place. Define your rules using familiar Python type annotations, compile the schema once, and validate existing data without rebuilding rows, casting values, or materializing a second dataset.

It is designed for data pipelines, batch ingestion, and quality checks where the cost of allocating another copy of the input matters.

[Documentation](https://github.com/eddiethedean/licanius/blob/main/docs/CONTRACT.md) · [Benchmarks](https://github.com/eddiethedean/licanius/blob/main/docs/PERFORMANCE.md) · [Roadmap](https://github.com/eddiethedean/licanius/blob/main/ROADMAP.md) · [GitHub](https://github.com/eddiethedean/licanius)

## Why Licanius?

- **Validate existing data.** Read compatible CPU Arrow value and validity buffers directly through the Arrow C Data and C Stream interfaces. Licanius does not copy or mutate those buffers; producers may still allocate during export.
- **Control memory.** Set a native workspace budget before validation and choose how many error details to retain. Managed workspace for a fixed, matching schema and error cap is independent of the number of rows.
- **Count every error.** Get exact invalid-cell counts even after the detail limit is reached, with deterministic row and field ordering.
- **Reuse your schema.** Declare checks with Python annotations and `Annotated`, compile once, and reuse the compiled model across datasets.
- **Stream large datasets.** Validate finite Arrow streams one record batch at a time, with global row indices and no retained input buffers in the report.

## Installation

```bash
python -m pip install licanius
```

Requires CPython 3.11 or newer. Licanius has no Python runtime dependencies. To create and work with Arrow data in Python, install PyArrow as well:

```bash
python -m pip install pyarrow
```

## Quick start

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

`ValidationModel` classes declare schemas; `compile()` produces a reusable immutable validator. The original Arrow data remains available to your application after validation. To raise an exception if validation fails, call `report.raise_for_errors()`; the existing report is attached to the exception without a second scan.

## Validate with a memory budget

Choose a diagnostic cap and inspect the managed capacity needed for a matching schema before consuming any input:

```python
estimate = schema.estimate_workspace(max_errors=100)
print(estimate.required_bytes)

report = schema.validate_many(
    table,
    max_errors=100,
    memory_budget=estimate.required_bytes,
)
print(report.managed_bytes)
```

The estimate includes the managed report, retained samples, field views, and schema compatibility workspace. Known insufficient budgets raise `MemoryBudgetError` before input export. The default budget is 64 MiB; the default error detail cap is 100.

For exact counts without retained diagnostic samples, use `max_errors=0`. For finite streams, pass a `pyarrow.RecordBatchReader` in place of the table; validation consumes it to exhaustion.

**Managed memory and process memory are different.** The budget covers capacity controlled by Licanius during a call. It excludes input buffers, producer and dependency allocations, compiled schema storage, Python objects, allocator overhead, and total process RSS.

## Supported types and constraints

| Annotation | Arrow physical type |
|---|---|
| `UInt8` | `uint8` |
| `UInt64` | `uint64` |
| `Float64` or `float` | `float64` |

| Constraint | Meaning |
|---|---|
| `Gt(x)` / `Ge(x)` | Greater than / greater than or equal to `x` |
| `Lt(x)` / `Le(x)` | Less than / less than or equal to `x` |
| `Range(lo, hi)` | Inclusive lower and upper bounds |
| `Min(x)` / `Max(x)` | Inclusive minimum / maximum |
| `T \| None`, `Optional[T]`, `Nullable()` | Permit null values in a declared field |
| `PositiveFloat`, `NonNegativeFloat` | Finite float greater than zero / greater than or equal to zero |
| `NegativeFloat`, `NonPositiveFloat` | Finite float less than zero / less than or equal to zero |

Apply constraints with `Annotated`, for example `Annotated[UInt8, Range(18, 120)]`. Compatible bounds can be combined and contradictory bounds are rejected during compilation. Present floating-point values must be finite, and fields are required unless declared nullable.

## Schema checks and error reporting

Inspect Arrow schema compatibility without reading values:

```python
compatibility = schema.check_schema(table.schema)
print(compatibility.valid)
```

Names, field order, and physical types must match the model exactly. Missing, extra, duplicate, or reordered fields are structural mismatches. Arrow's metadata nullable flag does not replace model nullability; the actual data is checked against the declared rules.

`validate_many()` returns an immutable report for compatible input:

| Report field | Description |
|---|---|
| `valid` | Whether all cells passed validation |
| `rows_examined` | Number of input rows examined |
| `error_count` | Exact number of invalid cells |
| `errors` | Ordered tuple of retained error details |
| `truncated` | Whether additional errors were omitted from the details |
| `managed_bytes` | Native managed workspace used |
| `capacities` | Itemized managed capacity accounting |

Each retained issue contains a row index, field index, field name, and stable error code (`null_not_allowed`, `non_finite`, `lower_bound`, or `upper_bound`). A failing cell contributes one primary error. Raw input values are not included in the details.

Schema mismatches, unsupported inputs, producer failures, and insufficient memory budgets raise explicit exceptions rather than returning a partial validation report.

## Performance and memory

The 0.1 reference implementation uses a single native scalar scan. The following are measured local release-profile results on macOS ARM64, with one worker, three primitive fields, and a Licanius error cap of 100. Times are medians of three fresh-process medians; smaller is better.

| Workload | Licanius | PyArrow compute | Polars expressions |
|---|---:|---:|---:|
| 10,000 valid rows | 0.106 ms | 0.099 ms | 0.126 ms |
| 1 million invalid rows | 11.158 ms | 3.624 ms | 2.399 ms |
| 1 million rows, sparse nullable errors | 10.768 ms | 3.730 ms | 2.879 ms |
| 5 million valid rows | 54.378 ms | 37.035 ms | 20.294 ms |

Licanius reported **56,224 bytes (about 55 KiB) of managed native workspace** on these workloads. That is not a total process-memory figure. The PyArrow and Polars baselines count failures without retaining Licanius's ordered error details, so the reporting work differs. These advisory measurements do not establish a general speed advantage; optimization and parallel execution are roadmap work.

See the [benchmark methodology](https://github.com/eddiethedean/licanius/blob/main/docs/PERFORMANCE.md) and [raw 0.1.0 measurements](https://github.com/eddiethedean/licanius/blob/main/docs/releases/0.1.0-local-preflight-benchmark.json) for configuration, artifact hashes, sampled RSS and limitations.

## Compatibility and scope

- Supported data: flat CPU Arrow records and finite streams with the declared primitive physical types. PyArrow tables, record batches and record batch readers are covered by the interoperability suite.
- Python: CPython 3.11+ stable ABI; wheel targets include Linux (glibc and musl), macOS, and Windows on x86-64 and ARM64. Windows ARM64 is a package/API smoke-test target only; Arrow ingestion there is unsupported.
- The 0.1 API does not support Python object validation, coercion, strings, nested models, direct Polars ingestion, or parallel validation. These are covered by future roadmap phases where applicable.

See the [validation contract](https://github.com/eddiethedean/licanius/blob/main/docs/CONTRACT.md) and [platform support matrix](https://github.com/eddiethedean/licanius/blob/main/docs/RELEASING.md#python-wheel-targets) for details.

## Roadmap and contributing

The [roadmap](https://github.com/eddiethedean/licanius/blob/main/ROADMAP.md) covers additional fixed-width types, optional coercion, parallel numeric validation, strings and regex, nested models, native JSON/CSV ingestion, and optional FastAPI integration. Planned features are not part of the supported API until implemented and documented.

To develop from source, install Rust and CPython, create a virtual environment, and run:

```bash
python -m pip install -r requirements-dev.txt
maturin develop --release --locked
python -m pytest -q
cargo test --workspace --locked
```

See [CONTRIBUTING.md](https://github.com/eddiethedean/licanius/blob/main/CONTRIBUTING.md) for development guidelines.

## License

Licanius is licensed under the [MIT License](https://github.com/eddiethedean/licanius/blob/main/LICENSE). Bundled Rust dependency licenses and notices are documented in the [third-party notices](https://github.com/eddiethedean/licanius/blob/main/LICENSES/THIRD-PARTY-NOTICES.md).
