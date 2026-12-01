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
- A record root must not have null rows. Encoded children, extension types, nested types, GPU/device-only exports and raw pointer integers are not supported. Direct Polars input is not supported in 0.2.0.
- Licanius consumes one batch at a time and releases its acquired ownership on return or failure. Keep all buffers stable (including writable aliases) throughout validation. The caller and producer must not mutate them concurrently. Exporters may allocate while exposing buffers; zero-copy applies to compatible buffers received by Licanius, not to arbitrary producer conversion or to all process allocations.

## Preflight and limits

Call `check_schema(table.schema)` when metadata is already available. It checks compatible names, order, and physical types without scanning values; it does not certify the data or consume a reader to obtain its metadata. Readable incompatible metadata returns a `SchemaReport`; incompatible data passed to `validate_many` raises a structural exception (typically `SchemaMismatchError`).

The default is to consume to observed exhaustion. `max_batches` counts batches, including empty ones; a C Array counts as one batch, even when empty. For a generic stream, reaching the limit can trigger one additional pull to determine exhaustion. An extra batch is released, not validated, and `LimitExceededError` is raised. No partial success report is returned. See [limits and memory](RESOURCES.md).

Arrow validation is serial and strict in 0.2.0. For already-decoded text/numeric conversion, use the separate [Python coercion path](COERCION.md).
