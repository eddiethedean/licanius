# Use Licanius in production

Use a compiled schema for repeated calls over matching data. Decide what your pipeline does on a completed invalid report and on a failed validation call. A report with `valid=False` can drive a quarantine or rejection decision. Structural incompatibility, producer failures, and exceeded limits raise exceptions and yield no partial success report. [Exceptions](../API.md#exceptions)

## Choose a workspace budget

1. Pick the input path, diagnostic cap, summary setting, and Arrow worker ceiling. `max_errors=0` keeps exact counts without detailed samples. Use `summarize=True` on Python record and Arrow calls when you need counts by field and code.
2. Estimate the matching workspace with those options. Pass a per-call `memory_budget` in bytes. Check `report.managed_bytes` and `report.capacities` on representative inputs. Arrow compatibility diagnostics can require additional managed capacity after export.
3. Allow separately for compiled schemas, producer buffers and realignment, Python objects, and retained normalized output. Measure process RSS with representative source and result lifetimes.
4. Cap concurrent calls in the application. Four simultaneous calls each given a 16 MiB native budget can account for up to 64 MiB of managed workspace, plus the separate memory above. Account for concurrent worker requests on flat Arrow calls. Nested Arrow and JSON scans are serial.

For large reports, the requested cap drives the native reservation even when the input is small. Pick a detail cap based on the diagnostic sample your application will use. [Workspace options and estimate example](RESOURCES.md#workspace-options)

## Bound and recover from producer failures

Use `max_rows` for Python iterables and JSON arrays, and `max_batches` for Arrow streams. A Python iterator or Arrow stream may yield one extra item to distinguish exhaustion from excess. For a complete retry, reopen or recreate a one-pass source. An immutable JSON payload can be reused.

Set wall-clock deadlines on any reader or callback that can block. The validation limits count input items. Arrow checks signals between batches. Nested Arrow and nested JSON scans also check periodically during native traversal. With a flat JSON schema, pending signals are handled on return to Python. Python record validation checks signals on the main interpreter thread between groups of records. A blocked producer pull can delay those checks. [Arrow execution and signals](ARROW.md#native-partitions) · [Python record behavior](ROWS.md#shape-and-ordering)

## Own input buffers for the whole call

Use CPU Arrow exporters you trust. Keep values, validity buffers, and all writable aliases stable until validation returns. For shared NumPy or native storage, keep the owner alive and coordinate exclusive access or locking before handing the object to the validator. Use the same immutability rule for Python records. [Arrow ownership](ARROW.md#input-and-ownership) · [Security policy](../../SECURITY.md)

## Log report metadata

Record row and issue counts, `truncated`, duration, managed bytes, and known diagnostic codes. For grouped diagnostics, prefer declaration indices and counts when source names can contain sensitive information. Validation reports omit cell payload values. For a failed call, log the exception class in routine logs. The outer `ProducerError` message and any chained exception can contain upstream text. Reserve exception messages, tracebacks, and sensitive field names for restricted diagnostics.

For an incomplete detail sample, keep aggregate counts and treat the retained indices as examples. For quarantine by row, use [complete row classification](RESOURCES.md#identify-every-invalid-row).
