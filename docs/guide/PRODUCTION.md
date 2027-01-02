# Use Licanius in production

For Node.js, compile once per worker, check [report status and resource limits](../NODE_API.md#reports) and keep descriptor checks enabled for untrusted data. The following guidance covers Python readers.

Use a compiled schema for repeated calls over matching data. Check `report.status` before classifying a batch. An invalid data report can drive a quarantine decision. An invalid metadata report identifies an Arrow schema mismatch, a CSV header mismatch or a columns name mismatch, and an unsupported report identifies a request the adapter could not run. Malformed sources, producer failures, and exceeded limits raise exceptions and yield no partial report. [Reports and issues](../API.md#reports-and-issues) · [Exceptions](../API.md#exceptions)

## Choose a workspace budget

1. Pick the input path, diagnostic cap, summary setting, and Arrow worker ceiling. `max_errors=0` keeps exact counts without detailed samples. Use `summarize=True` on Arrow and standalone JSON calls and on records, columns or CSV without an embedded decoder when you need counts by field and code.
2. Estimate the matching workspace with those options. Pass a per-call `max_workspace_bytes` in bytes. Check `report.workspace.managed_bytes` and `report.workspace.categories` on representative inputs. Arrow compatibility diagnostics can require additional managed capacity after export.
3. Allow separately for compiled schemas, producer buffers and realignment, Python objects, and retained normalized output. Measure process RSS with representative source and result lifetimes.
4. Cap concurrent calls in the application. Four simultaneous calls each given a 16 MiB native budget can account for up to 64 MiB of managed workspace, plus the separate memory above. Account for concurrent worker requests on flat Arrow calls. Nested Arrow, ordered dataset and JSON scans are serial.

For large reports, the requested cap drives the native reservation even when the input is small. Pick a detail cap based on the diagnostic sample your application will use. [Workspace options and estimate example](RESOURCES.md#workspace-options)

## Bound and recover from producer failures

Use `max_rows` for Python iterables, columns, CSV and JSON arrays, and `max_batches` for Arrow streams. A Python record iterator or Arrow stream may yield one extra item to distinguish exhaustion from excess. For a complete retry, reopen or recreate a one-pass source. For [ordered dataset rules](DATASETS.md), restart from the beginning of the dataset to recover the preceding value and any open group. An immutable JSON payload can be reused.

For [CSV](RESOURCES.md#csv-streams), count logical records, including rejected records. A limit probe can cross multiple empty chunks. A filter can deliver bytes before a late error. Keep them in a temporary file until clean exhaustion if partial delivery would cause problems. In Node, wait for the destination to finish as well as the source. Close a Python filter on early exit.

Set wall-clock deadlines on any reader or callback that can block. The validation limits count input items. Arrow checks signals between batches. Nested Arrow and nested JSON scans also check periodically during native traversal. With a flat JSON schema, pending signals are handled on return to Python. Python record validation checks signals on the main interpreter thread between groups of records. A blocked producer pull can delay those checks. [Arrow execution and signals](ARROW.md#native-partitions) · [Python record behavior](ROWS.md#shape-and-ordering)

## Route CSV rejections

Use [`open_invalid_rows`](CSV_RECORDS.md#route-accepted-and-rejected-orders) to inspect every rejected record, even when the final report keeps no details. To process accepted and rejected records from the same upload, use `open_csv_events` and branch on `event.kind`. In Node use [`openInvalidCsvRows` or `openCsvEvents`](../NODE_API.md#csv). Record the source row index and issue count for each rejection. Read through the rejected tail before reconciling totals.

[Byte filters](CSV_RECORDS.md#use-the-accepted-records) preserve every original column, including ignored fields. Treat quarantine files and raw event bytes as sensitive input. When the destination should receive only selected fields, serialize them from accepted typed rows.

## Own input buffers for the whole call

Use CPU Arrow exporters you trust. Keep values, offsets, validity buffers, and writable aliases stable throughout validation. Keep Python records and columns stable for the full call. [Arrow ownership](ARROW.md#input-and-ownership) · [Security policy](../../SECURITY.md)

Strict Arrow normalization can share the source storage, as can unmapped columns during Arrow text conversion. Keep that storage and all writable aliases stable until every sharing output view is released, including chunks or slices that outlive the result table. Keep the owner alive and coordinate access to shared NumPy or native storage over that lifetime. A small view can pin a larger source allocation. Include pinned bytes in the pipeline's memory budget alongside converted output and managed workspace. [Arrow output limits](RESOURCES.md#output-limits)

## Log report metadata

Record row and issue counts, `truncated`, duration, managed bytes, and known diagnostic codes. For grouped diagnostics, prefer declaration indices and counts when source names can contain sensitive information. Validation reports omit cell payload values. For a failed call, log the exception class in routine logs. The outer `ProducerError` message and any chained exception can contain upstream text. Reserve exception messages, tracebacks, and sensitive field names for restricted diagnostics.

For an incomplete detail sample, keep aggregate counts and treat the retained indices as examples. Treat a group bounds failure as a group-level decision. Its row number marks the group's end. For CSV, [route rejections during the scan](#route-csv-rejections). For other inputs, use [complete row classification](RESOURCES.md#identify-every-invalid-row).

## Validate a bounded JSON file

Install the [JSON extra](INSTALL.md#raw-json) before running this example.

For a valid byte limit, this example reads at most `max_input_bytes + 1` bytes, then validates one document. It accepts clean files, quarantines complete invalid documents or malformed documents, and handles application and parser limits without retrying the same bytes. Replace the returned decisions with your pipeline's file handling. Reports may contain source-derived field names, so emit counts and stable codes to routine logs.

~~~python
from pathlib import Path
from sys import maxsize
from tempfile import TemporaryDirectory
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel):
    quantity: Annotated[lc.UInt16, lc.Ge(1)]


schema = Order.compile()
max_errors = 2
workspace = lc.json.read(b'[]').estimate_workspace(schema, options=lc.ValidationOptions(max_errors=max_errors))
assert isinstance(workspace, lc.WorkspaceEstimate) and workspace.required_bytes is not None


def validate_file(path, *, max_input_bytes=1024, max_rows=100,
                  memory_budget=workspace.required_bytes):
    if type(max_input_bytes) is not int or not 0 <= max_input_bytes < maxsize:
        return "configuration_error", {"reason": "max_input_bytes"}
    try:
        with path.open("rb") as source:
            payload = source.read(max_input_bytes + 1)
    except OSError:
        return "retry_source", {"reason": "read_failure"}
    if len(payload) > max_input_bytes:
        return "reject", {"reason": "input_bytes"}
    try:
        report = lc.json.read(payload, max_rows=max_rows).validate(schema, options=lc.ValidationOptions(max_errors=max_errors, max_workspace_bytes=memory_budget))
    except lc.JsonDocumentError as exc:
        return "quarantine", {"reason": exc.code, "offset": exc.byte_offset}
    except lc.LimitExceededError as exc:
        return "reject", {"reason": exc.limit_name, "limit": exc.limit}
    except lc.MemoryBudgetError as exc:
        return "configuration_error", {"required_bytes": exc.required_bytes}

    metrics = {
        "rows": report.rows_examined,
        "issues": report.error_count,
        "truncated": report.truncated,
        "managed_bytes": report.workspace.managed_bytes,
    }
    return ("accept" if report.valid else "quarantine"), metrics


with TemporaryDirectory() as directory:
    path = Path(directory) / "orders.json"
    path.write_bytes(b'[{"quantity":2}]')
    assert validate_file(path)[0] == "accept"
    path.write_bytes(b'[{"quantity":0},{"quantity":0},{"quantity":0}]')
    decision, metrics = validate_file(path)
    assert decision == "quarantine" and metrics["issues"] == 3 and metrics["truncated"]
    assert validate_file(path, max_rows=1) == ("reject", {"reason": "max_rows", "limit": 1})
    assert validate_file(path, max_input_bytes=10) == ("reject", {"reason": "input_bytes"})
    assert validate_file(path.with_name("missing.json"), max_input_bytes=-2) == (
        "configuration_error", {"reason": "max_input_bytes"},
    )
    assert validate_file(path, memory_budget=1)[0] == "configuration_error"
    path.write_bytes(b'[{"quantity":2,"quantity":3}]')
    decision, metrics = validate_file(path)
    assert decision == "quarantine" and metrics["reason"] == "duplicate_key"
~~~

| Outcome | Pipeline action |
|---|---|
| Complete valid report | Accept the batch. Request normalization only when downstream needs it. |
| Complete invalid report | Reject or quarantine. A truncated report is suitable for sampling. Use the [complete classification recipe](RESOURCES.md#identify-every-invalid-row) before making row-level decisions. |
| Unsupported report | Review `report.unsupported` and adjust the reader, model or options before retrying. |
| Document or schema mismatch | Correct the source framing, input layout, or declaration before retrying. Preserve bounded diagnostic metadata. |
| Producer or file read failure | Apply your I/O retry policy. Reopen or recreate the reader for a complete retry. |
| Row, batch, token, or input-size limit | Split or correct the source and verify the new batches. Change a caller limit only within the application's policy. |
| Budget or option failure | Fix the configuration. Input size, concurrent work, and output allocations require their own limits. |
