# Licanius

**Strict, memory-bounded Arrow validation for Python, powered by Rust.**

Licanius validates existing Apache Arrow tables and streams against a reusable Python schema. The Rust implementation checks fixed-width numeric columns without coercing values or rebuilding rows.

## Install

```bash
python -m pip install licanius
```

Licanius has no PyArrow runtime dependency. Install PyArrow when creating Arrow inputs in Python:

```bash
python -m pip install pyarrow
```

## Quick start

```python
from typing import Annotated

import pyarrow as pa

from licanius import Ge, Le, PositiveFloat, UInt8, UInt64, ValidationModel


class Employee(ValidationModel):
    id: Annotated[UInt64, Ge(1), Le(1_000_000_000)]
    age: Annotated[UInt8, Ge(18), Le(120)]
    salary: PositiveFloat | None


schema = Employee.compile()
table = pa.table({
    "id": pa.array([1, 2, 3], type=pa.uint64()),
    "age": pa.array([30, 17, 41], type=pa.uint8()),
    "salary": pa.array([10.0, 20.0, None], type=pa.float64()),
})

estimate = schema.estimate_workspace(max_errors=10)
report = schema.validate_many(
    table,
    max_errors=10,
    memory_budget=estimate.required_bytes,
)

if not report.valid:
    print(f"Found {report.error_count} invalid value(s)")
    for error in report.errors:
        print(error)
```

`ValidationModel` declares a schema; it is not a row model and does not construct output objects. Compile once and reuse the resulting schema. Validation examines the full input, counts all errors, and retains at most `max_errors` diagnostic samples. `report.raise_for_errors()` raises a `ValidationError` carrying the same report without rescanning the input.

## Version 0.1 features

- `UInt8`, `UInt64`, `Float64`, and Python `float` as an alias for `Float64`.
- Nullable fields and inclusive or exclusive numeric bounds.
- Arrow tables, record batches, arrays, and streams through supported Arrow C Data and C Stream interfaces.
- Strict type and schema checks. No implicit casts, coercion, row reconstruction, or input mutation.
- Exact validation error counts and deterministic, bounded diagnostic details.
- An explicit workspace estimate and memory budget for Licanius-managed native memory.

The workspace budget does not include Arrow buffers, producer and dependency allocations, Python objects, or process RSS. Use `schema.check_schema(metadata)` to inspect schema compatibility without scanning values.

## Compatibility

Wheels target CPython 3.11 and newer through the CPython 3.11 stable ABI. See the [repository release documentation](https://github.com/eddiethedean/licanius/blob/main/docs/RELEASING.md#python-wheel-targets) for supported operating systems and architectures. On Windows ARM64, version 0.1 supports package installation and API smoke tests; Arrow producer ingestion is not supported on that platform.

Licanius-authored code is licensed under MIT. See the [bundled third-party notices](https://github.com/eddiethedean/licanius/blob/main/LICENSES/THIRD-PARTY-NOTICES.md) for dependency licenses.
