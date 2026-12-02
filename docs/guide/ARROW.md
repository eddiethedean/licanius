# Validate Arrow data

`validate_many` validates matching existing CPU Arrow buffers without reconstructing arrays. PyArrow is optional; installing it is only necessary if you use it as your producer.

```python
import pyarrow as pa
from typing import Annotated
from licanius import Ge, UInt64, ValidationModel

class Event(ValidationModel):
    id: Annotated[UInt64, Ge(1)]

schema = Event.compile()
table = pa.table({"id": pa.array([1, 0, 3], type=pa.uint64())})
assert schema.check_schema(table.schema).valid
report = schema.validate_many(table)
assert report.rows_examined == 3
assert report.error_count == 1
assert (report.errors[0].row, report.errors[0].code) == (1, "lower_bound")
```

## Input and ownership

- Use compatible flat CPU Arrow tables, record batches, or finite streams exporting `__arrow_c_stream__` or `__arrow_c_array__`. Stream export is preferred when both are available; no implicit fallback or conversion schema is requested.
- Physical types, column names and order must match exactly. Names are case-sensitive; missing, extra, or duplicate columns reject. A nullable metadata flag does not change the declared value-nullability rule.
- A record root must be a plain struct without null rows. An extension name marker at the root raises `UnsupportedInputError`. A child extension on a matched field reports a physical-type mismatch. Extension metadata payloads may be binary. Encoded children, nested types, GPU/device-only exports and raw pointer integers are not supported.
- Licanius consumes one batch at a time and releases its acquired ownership on return or failure. Keep all buffers stable (including writable aliases) throughout validation. The caller and producer must not mutate them concurrently. Exporters may allocate while exposing buffers; zero-copy applies to compatible buffers received by Licanius, not to arbitrary producer conversion or to all process allocations.

## Preflight and limits

Call `check_schema(table.schema)` when metadata is already available. It checks compatible names, order, and physical types without scanning values; it does not certify the data or consume a reader to obtain its metadata. Readable incompatible metadata returns a `SchemaReport`; incompatible data passed to `validate_many` raises a structural exception (typically `SchemaMismatchError`).

The default is to consume to observed exhaustion. `max_batches` counts batches, including empty ones; a C Array counts as one batch, even when empty. For a generic stream, reaching the limit can trigger one additional pull to determine exhaustion. An extra batch is released, not validated, and `LimitExceededError` is raised. No partial success report is returned. See [limits and memory](RESOURCES.md).

Arrow validation remains strict when using multiple workers. Use the [Python coercion path](COERCION.md) for already-decoded text or numeric conversion. Polars frames can use the Arrow path when they export a compatible CPU layout. The [release measurements](../releases/0.3.0.md) describe the tested Polars workload.

## Native partitions

This example requires the 0.3.0 candidate. For the published wheel, see the [stable Arrow guide](https://licanius.readthedocs.io/en/stable/docs/guide/ARROW/).

Pass `workers` to request up to 64 native partitions per Arrow batch. Each partition scans a contiguous range of logical rows. The default is one worker. Small batches, low-work layouts and detail caps above 1024 use serial execution. A request is a ceiling. `report.effective_workers` is the maximum planned partition count across the call and is zero for empty input. `report.simd_backends` identifies the kernels that actually ran, including the portable fallback.

```python
import pyarrow as pa
from typing import Annotated
from licanius import Range, UInt64, ValidationModel

class Event(ValidationModel):
    id: Annotated[UInt64, Range(1, 1000)]

schema = Event.compile()
table = pa.table({"id": pa.array([1, 0, 1001], type=pa.uint64())})
capacity = schema.estimate_workspace(workers=4, max_errors=0, summarize=True)
report = schema.validate_many(table, workers=4, max_errors=0, summarize=True,
                              memory_budget=capacity.required_bytes)
assert report.requested_workers == 4 and report.effective_workers == 1
assert tuple((group.code, group.count) for group in report.failure_summary) == (
    ("lower_bound", 1), ("upper_bound", 1),
)
```

The caller thread exports, imports and releases Arrow owners with Python attached. Native scanning can run without the GIL. Keep all backing buffers stable until the call returns, including through writable NumPy aliases. The call checks Python signals at batch boundaries after joining scans and before requesting more input. A running native scan or a producer blocked inside a pull must return before the next boundary check. Concurrent callers each get an independent workspace and worker ceiling, so choose the sum of your requests with the machine's available cores and memory bandwidth in mind.
