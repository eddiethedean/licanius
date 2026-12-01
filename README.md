# Licanius

**Strict, memory-bounded Arrow validation for Python, powered by Rust.**

Licanius validates existing Apache Arrow tables and streams against reusable Python schemas. The Rust implementation checks fixed-width numeric data without coercing values or rebuilding rows.

## Install

```bash
python -m pip install licanius
```

Licanius has no PyArrow runtime dependency. Install PyArrow to create Arrow inputs in Python:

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

Use `schema.check_schema(metadata)` to inspect schema compatibility without scanning values. Use `schema.estimate_workspace()` to see the native workspace required for validation.

## Supported validation

- Types: `UInt8`, `UInt64`, `Float64`, and Python `float` as an alias for `Float64`.
- Rules: nullable fields, inclusive and exclusive numeric bounds, and inclusive ranges.
- Inputs: supported Arrow tables, record batches, arrays, and streams through Arrow C Data and C Stream interfaces.
- Behavior: strict types; no implicit casts, coercion, row reconstruction, or input mutation.
- Reports: exact error counts with deterministic, bounded diagnostic details.
- Python: CPython 3.11 and newer through the CPython 3.11 stable ABI.

The workspace budget covers Licanius-controlled native memory. It does not include Arrow buffers, producer and dependency allocations, Python objects, or process RSS. See the [memory and benchmark documentation](https://github.com/eddiethedean/licanius/blob/main/docs/PERFORMANCE.md) for measurement details.

Windows ARM64 is a package and API smoke-test target; Arrow producer ingestion is not supported on that platform. See the [supported wheel targets](https://github.com/eddiethedean/licanius/blob/main/docs/RELEASING.md#python-wheel-targets) for platform details.

## Development and roadmap

To build from a checkout, install the Rust toolchain and development requirements:

```bash
python -m pip install -r requirements-dev.txt
maturin develop --release --locked
python -m pytest -q
cargo test --workspace --locked
```

The [roadmap](https://github.com/eddiethedean/licanius/blob/main/ROADMAP.md) describes planned 0.x features. Planned features are not part of the supported API until implemented and documented.

Licanius-authored code is licensed under MIT. Third-party dependency licenses and notices are included in [LICENSES/THIRD-PARTY-NOTICES.md](https://github.com/eddiethedean/licanius/blob/main/LICENSES/THIRD-PARTY-NOTICES.md).
