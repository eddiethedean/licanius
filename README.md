# Licanius

**Strict, memory-bounded Arrow validation for Python, powered by Rust.**

This is the repository README, including project and release status. The package description shown on PyPI is maintained separately in [README-PyPI.md](README-PyPI.md).

Licanius checks existing Arrow tables and streams against a compiled Python schema. Its first release focuses on fixed-width numeric columns, nullability, numeric bounds, schema compatibility, and bounded error reports. It does not coerce values or rebuild rows.

> **Release status:** Version 0.1.0 is an unpublished release candidate. The source is in this repository, and the tested candidate distributions are retained as a GitHub Actions artifact. The package has not been released to PyPI; the installation command below will work after publication.

## Install

After 0.1.0 is published:

```bash
python -m pip install licanius
```

Licanius has no PyArrow runtime dependency. Install PyArrow to create Arrow inputs and use its C Data or C Stream interface:

```bash
python -m pip install pyarrow
```

## Quick start

Declare a schema with `ValidationModel`, compile it once, then validate an Arrow table:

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

print(report.valid)       # False
print(report.error_count) # 1
print(report.errors[0])   # row 1, field "age", below its lower bound
```

`ValidationModel` declares a schema; it is not a data object and does not create Python rows. Compile the schema once and reuse it. `validate_many` checks all input rows, counts every validation error, and retains at most `max_errors` diagnostic samples. Call `report.raise_for_errors()` to raise a `ValidationError` carrying that same report.

Check metadata without scanning values with `schema.check_schema(table.schema)`. Use `schema.estimate_workspace()` to inspect Licanius-managed workspace before validation. The budget applies to Licanius-controlled native workspace; Arrow buffers, producer allocations, Python objects, dependencies, and process RSS are separate.

## Version 0.1 support

- Types: `UInt8`, `UInt64`, `Float64`, and Python `float` as an alias for `Float64`.
- Rules: inclusive and exclusive numeric bounds, inclusive ranges, and nullable fields.
- Inputs: supported Arrow tables, record batches, arrays, and streams through the Arrow C Data and C Stream interfaces.
- Behavior: strict physical types, no implicit casts, coercion, row reconstruction, or input mutation.
- Reports: exact error counts with a deterministic, user-selected cap on retained error details.
- Python: CPython 3.11 and newer through the CPython 3.11 stable ABI on the [supported wheel targets](docs/RELEASING.md#python-wheel-targets).

Windows ARM64 is a package and API smoke-test target in 0.1; Arrow producer ingestion is not supported or claimed on that platform. Other limits and release evidence are tracked in the [0.1 phase plan](docs/phases/0.1.md).

## Performance and memory

Licanius reports its managed native workspace separately from process RSS. In the current 0.1 local preflight, the measured implementation remained slower than PyArrow and Polars on the large numeric cases. Those local measurements are advisory, not a dedicated-host release benchmark. See the [raw benchmark record](docs/releases/0.1.0-local-preflight-benchmark.json) and [benchmark protocol](docs/PERFORMANCE.md). No speedup claim is made.

## Project status and roadmap

The 0.1 candidate has passed the repository CI matrix and produced a tested candidate bundle. Publication remains pending release evidence review and the required maintainer publishing setup. Follow the [release gates](docs/RELEASING.md) for current evidence and status.

The project plans 15 incremental 0.x releases. Later phases cover additional primitive types, optional coercion, strings and regex rules, nested models, native JSON/CSV paths, and optional FastAPI integration. These features are not part of 0.1. See the [roadmap](ROADMAP.md) for planned scope and gates; plans are not promises of shipped behavior or release dates.

## Development

To build from a checkout, install the development requirements and Rust toolchain, then run:

```bash
python -m pip install -r requirements-dev.txt
maturin develop --release --locked
python -m pytest -q
cargo test --workspace --locked
```

The project license is MIT. Third-party dependency licenses and notices are included in [LICENSES/THIRD-PARTY-NOTICES.md](LICENSES/THIRD-PARTY-NOTICES.md).
