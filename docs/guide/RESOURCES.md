# Memory, limits, and diagnostics

Licanius reserves managed workspace for each validation call, separately from the caller's input and any normalized output. The schema, error cap and worker setting determine the initial reservation. Binary and UTF-8 views can require additional space for backing buffer handles. Embedded JSON in records, columns or CSV also needs temporary storage that depends on the encoded values and decoded structure.

<!-- typecheck -->
```python
import licanius as lc
from licanius import MemoryBudgetError, UInt8, ValidationModel

class Reading(ValidationModel):
    percent: UInt8

schema = Reading.compile()
rows = [{"percent": 256}, {"percent": 1}, {"percent": -1}]
estimate = lc.records.read([]).estimate_workspace(schema, options=lc.ValidationOptions(max_errors=1))
assert isinstance(estimate, lc.WorkspaceEstimate) and estimate.required_bytes is not None
report = lc.records.read(rows).validate(schema, options=lc.ValidationOptions(max_errors=1, max_workspace_bytes=estimate.required_bytes))
assert report.workspace.managed_bytes == estimate.required_bytes
assert report.error_count == 2 and report.truncated and len(report.errors) == 1

try:
    lc.records.read(rows).validate(schema, options=lc.ValidationOptions(max_errors=1, max_workspace_bytes=estimate.required_bytes - 1))
except MemoryBudgetError as exc:
    assert exc.required_bytes == estimate.required_bytes
else:
    raise AssertionError("budget should be rejected")
```

## Workspace options

Pass a `ValidationOptions` to any reader method:

- `max_errors=100`: the maximum retained diagnostic details (a count, not bytes). Set it to zero for exact counts only. Reports still scan the full permitted input after the cap is filled.
- `max_workspace_bytes=64 * 1024**2` sets the managed workspace budget in bytes. Known insufficient reservations fail before export or iteration. Map uniqueness, binary and UTF-8 views, metadata mismatches and embedded JSON decoding can require more workspace during execution.
- Set `summarize=True` for exact grouped counts in `failure_summary` on Arrow and standalone JSON calls and on records, columns or CSV without an embedded decoder.

Estimate with the reader and the same `operation`, `coerce` and options as the call. For example, `reader.estimate_workspace(Model, operation="normalize", coerce=True, options=options)` matches `reader.normalize(Model, coerce=True, options=options)`. An Arrow reader's `text_sources` and worker ceiling are part of the reader, so the estimate already uses them. [JSON limits](JSON_DIAGNOSTICS.md#resource-limits)

Matching-input estimates use the checked reservation planner. Inspect `required_bytes`, `categories`, and `estimate`. Set `operation="check_schema"` to estimate the metadata-only capacity. It includes the schema report, its capped samples, and any scratch for the selected layout.

A scan of `Utf8View` or `BinaryView` returns an unknown workspace estimate, including nested fields and explicit conversion from `Utf8View`. The number of backing buffers can change from batch to batch even when the schema matches. Schema-only checks still have a known estimate. A scan checks its fixed reservation before export and the additional buffer handles before importing each batch. Check `report.workspace.managed_bytes` for the observed peak reservation.

With an embedded JSON decoder, `estimate_workspace()` returns `estimate="unknown"`, `required_bytes=None` and empty `categories`. Set an explicit budget or use the default. Use `report.workspace.managed_bytes` from representative inputs to observe peak reservations, and allow for larger payloads. If the budget runs out during decoding, the call raises `MemoryBudgetError`. Retrying a started one-pass input requires a fresh pass.

The native matcher compares Arrow field names directly from the live export and copies only the bounded names retained in diagnostics. For visible PyArrow sources and schemas, PyArrow also exports and compares metadata in native code to detect names that change in C Data. Those PyArrow allocations sit outside managed workspace. Arrow name rebinding compares borrowed full spellings and carries field positions and bounded diagnostic spellings into Python. After reading source metadata, rebinding checks the reservation for its native index against the workspace limit. It reports `arrow_name_binding` when the index is the peak reservation. The estimate for a matching schema does not include this source-width-dependent index. Export capsules and temporary Python binding data are accounted for separately. When field names or order differ, the matcher reserves a name index sized by the supplied and declared field counts. Mismatch reports include this capacity as `schema_name_lookup`. Matching ordered names, including a type-only mismatch, require no name index.

The `text_scratch` category includes reusable regex search state and, on Python record paths, bounded UTF-8 staging for regex or format checks. Compiled patterns and membership tables are part of the schema snapshot. [Scalar workspace accounting](../phases/0.5.md#5-diagnostics-execution-and-workspace)

At caps through 1,024, flat Arrow partitions can retain local samples. Above 1,024, Licanius reserves one native buffer for cell findings for the entire call. Flat strict Arrow validation without dataset rules can count with multiple partitions before filling the global prefix. Coercing Arrow calls scan serially at those caps and fill the prefix directly. Matching-input estimates cover the whole requested cell capacity even for a short source. A wide or incompatible source may need more budget after export to retain structural issue details. Python objects are created only for retained details. Exact fields reserve capacity for coefficient and tick arithmetic. Flat Arrow calls can reserve it for the global accumulator and requested partitions. Nested and Python record calls reserve it once. The component tag is included in the retained sample layout. Arrow metadata preflight is included in `schema_compatibility`.

The `predicates` category accounts for bounded evaluation scratch when the compiled schema has rules. Every route includes its operand slots. Flat Arrow also reserves a separate predicate sample buffer sized to the detail cap. Nested paths share the existing capped report buffer with ordinary findings. Use the actual compiled schema for the estimate and the validation call. [Predicate workspace and routes](../phases/0.10.md#4-supported-routes-and-workspace)

With [ordered dataset rules](DATASETS.md), estimate on the Arrow reader. A BinaryView or Utf8View field anywhere in the scan makes the estimate unknown, with no categories, even if the rule only uses [another field](DATASETS.md#check-float16-values-in-order). For known scan estimates, the `dataset_rules` category covers previous values, active keys, counts, exact totals and temporary state. The extra capped dataset buffer contributes to `sample_records`. When enabled, `failure_summary` includes counters for group findings even without row predicates. State stays bounded as the number of rows and groups grows. Every worker ceiling reserves one serial scan.

Nested Arrow calls reserve for one serial scan at any requested worker ceiling. When known, the matching estimate covers both traversal and schema compatibility. Nested Arrow and JSON reports itemize retained path space under `nested_path`. The JSON category `json_member_spans` covers ordering state and temporary detail prefixes for fields with alternative spellings. A late conflict can replace a field’s findings without displacing sibling details. The reader reuses scratch across rows. At cap zero it still counts failures but stores no details.

Pass `large_string_cache=True` to `lc.json.read` and normalize a nested schema to
use 64 entries instead of eight for short strings. The reader's estimate uses
the same setting. The cache is part of `conversion_values` and the workspace
budget. Raising `max_workspace_bytes` alone keeps the default cache size. [Nested JSON normalization](JSON.md#validate-nested-order-items)

!!! warning "Managed bytes are not process RAM"
    The budget includes the embedded JSON parser, encoding reservations and temporary decoded containers. It excludes compiled schemas, original source data, producer/export allocations, Arrow import realignment, Python report objects, other temporary Python data created during source preparation, normalized output, and allocator/runtime overhead. RSS measures process memory and sampled peaks can miss short-lived allocations.

Columns reserve space for source bindings, metadata findings and any row scratch. During the scan, reports itemize the binding as `column_binding` and row scratch as `column_row_scratch`. When metadata preparation needs the larger reservation, reports itemize that peak as `column_metadata`. Flat scalar scans use a fixed cursor. For nested fields, predicates or embedded JSON, the binding and ordered row scale with the number of active fields. Metadata findings also depend on the diagnostic cap and summary setting. [Measured workspace](../BENCHMARKS.md#0140-contract-and-columns-benchmarks)

## Map uniqueness

For `unique_keys=True` in Python or `uniqueKeys: true` in Node, the largest map encountered affects peak managed workspace. Each active map with at least two entries needs four bytes per entry. A 100-entry map needs 400 additional bytes. If its value contains a 20-entry map checked for uniqueness, both reservations can be live together, for 480 bytes. Siblings reuse space.

Python validation returns `estimate="unknown"` and `required_bytes=None` from `estimate_workspace` for this option. Inspect `report.workspace.managed_bytes` on representative inputs. ListView and LargeListView alone have a known nested traversal estimate. BinaryView and Utf8View require input-dependent buffer handles.

## IPC dictionary workspace

For Node IPC, allow for retained dictionaries and overlapping storage during replacements or deltas. The decoder may need a private message body copy for masked text or dictionary view payloads. That copy counts toward `memoryBudgetBytes` and the decoder peak estimate. The transport snapshot and Arrow JS serialization are separate. [Node limits](../NODE_API.md#options-and-limits)

## Logical visits

Strict Arrow validation defaults to **16,777,216 visits** when the selected schema includes LargeList, FixedSizeList, ListView, LargeListView, Map, SparseUnion or DenseUnion. The same default applies to new encoding compositions with a list, map or union, including a run of standard lists and lists of dictionary items. Plain standard lists alone retain no default ceiling. In **0.20**, selecting any canonical extension activates the 16,777,216 default for the whole scan. Adding a scalar Bool8 can therefore cause a previously valid sibling list with 16,777,217 items to exceed the limit. Encoding layers spend no visits. For example, a two-item list repeated by a run of ten rows spends twenty visits. Set `max_logical_visits` on `lc.arrow.read` or `maxLogicalVisits` on Node validation calls to an integer from 0 through 9,007,199,254,740,991. An explicit limit also covers ordinary lists. Omit the option to use the default. Explicit `None` and `null` are invalid.

For a variable tensor, add the data length and the number of dimensions for each present row. For example, 1,000,000 rows with 16 data items, two dimensions and a three-item sibling list need `1,000,000 × (16 + 2 + 3) = 21,000,000` visits across all batches. Use `lc.arrow.read(source, max_logical_visits=21_000_000)` or `plan.validateIpc(input, { maxLogicalVisits: 21_000_000 })`. Raising the workspace budget leaves this limit unchanged.

Count one visit per list position, map entry (key and value together) or active union selection. Count null items and repeated references each time. Null containers have no child visits. Nested visits add up across all fields, batches and workers. Schema checks and ignored columns spend no visits. Two overlapping two-item lists cost four visits even if they use three physical slots. With a limit of three the scan raises `LimitExceededError` in Python or `limit_exceeded` in Node and returns no report, even at detail cap zero.

## Stream and row limits

`max_rows` and `max_batches` are separate from workspace and error caps. Where these limits are optional, pass a nonnegative exact integer or `None`. With `None`, validation has no row or batch ceiling. The [logical visit limit](#logical-visits) applies separately. Normalization defaults to 1,000,000 rows for batch records, columns, CSV and JSON or 65,536 batches for Arrow. An explicit limit applies to validation and normalization, and to filtering for CSV. A complete report requires observed exhaustion. On a record iterator or Arrow stream, an extra probe may be needed once the limit is reached, including limit zero. If it produces another item, Licanius skips validation of that item and raises `LimitExceededError`. For Arrow, the acquired probe batch and stream are released. A producer error on the probe remains a producer error. Exact Python lists may be checked by length first. The columns reader checks the common length before cell access. The JSON reader applies `max_rows` to array elements and raises when another element begins beyond the limit. For CSV, a chunk iterator receives `close()` when available. Caller-owned binary handles remain open.

## CSV streams

A [CSV reader](CSV_RECORDS.md#dialect-and-limits) counts logical data records, including rejected ones. A required header is checked even at zero rows. Quoted newlines stay within the current record. At the limit, any buffered byte starting another record proves excess. Otherwise the reader probes for a byte, skipping empty chunks until it finds data, a producer failure or EOF. A chunk producer may be called several times and may supply a large block. An owned file probe requests one byte.

Use `operation="filter"` with `estimate_workspace` or `operation: 'filter'` with `estimateWorkspace` to include forwarding buffers. Use `invalid_csv` for rejected bytes, `invalid_rows` for rejected records, `events` for routing and `batches` for grouped output. Match `max_row_errors` / `maxRowErrors` for streams with local details. Use `filter_rows` for the typed iterator. Its `max_row_output_bytes` / `maxRowOutputBytes` ceiling defaults to 256 MiB per accepted object. Retaining objects in the application can grow memory across the whole scan. The reservation covers scanner windows, field offsets, conversion and diagnostic scratch. Embedded JSON can make the estimate unknown. Account separately for producer chunks, retained output, consumer queues and process RSS. An unbounded Python `read()` or accumulating all Node chunks can materialize the entire accepted file.

## Output limits

`normalize` takes `max_output_bytes`, 256 MiB by default. Arrow output charges the whole returned table: the table and batch nodes, every array node, field names, and every buffer the result keeps alive, including shared source buffers and validity bitmaps. Strict normalization charges each batch before retaining it, and text conversion also checks converted values as it goes. Records, columns, CSV and JSON output count the accounted size of the returned Python values. Strict records normalization charges each record as it arrives. Coercing records normalization from a one-pass source charges each record's least possible output before the next pull, then charges the converted result exactly. JSON normalization checks the output it builds against the limit as it goes. Columns charge the output dict and names, one list per column, list slots and each normalized cell. A list or in-memory Arrow table is validated in full, so a validation finding takes precedence over the output limit. A one-pass source can stop at the record or batch that crosses the limit. CSV checks each record before charging its output, even for in-memory bytes. An invalid record discards provisional rows and the scan continues for the report. If an earlier valid row exceeds the budget, the call raises immediately and later records are never checked. If the threshold is exceeded, the call raises `LimitExceededError` and returns no partial output. Account for the result separately from managed workspace. [Output charge formula](../READERS.md#default-budgets-and-output-accounting)

```python
import licanius as lc
import pyarrow as pa


class Order(lc.ValidationModel):
    order_id: lc.UInt64


source = pa.table({"order_id": pa.array(["42", "43"], type=pa.string())})
reader = lc.arrow.read(source, max_batches=1, text_sources={"order_id": lc.Utf8})
options = lc.ValidationOptions(max_errors=1)
estimate = reader.estimate_workspace(Order, operation="normalize", coerce=True, options=options)
assert isinstance(estimate, lc.WorkspaceEstimate) and estimate.required_bytes is not None
options = lc.ValidationOptions(max_errors=1, max_workspace_bytes=estimate.required_bytes)
report, table = reader.normalize(Order, coerce=True, options=options, max_output_bytes=4096)
assert report.valid and report.workspace.managed_bytes == estimate.required_bytes
assert table is not None and table.to_pylist() == [{"order_id": 42}, {"order_id": 43}]
```

## Working with a report

Ordinary invalid records or values return `ValidationReport`. Check `valid`, `rows_examined`, `error_count`, `errors`, `truncated`, and `workspace.managed_bytes`. Error rows are global zero-based indices and field indices refer to declaration order. The retained prefix is deterministic. `report.raise_for_errors()` raises `ValidationError` with the same report, without rescanning.

For nested issues, `path` contains Python field names and zero-based list indices. Arrow maps add a zero-based entry index followed by `key` or `value`. Unions add the active variant name. `render_path()` escapes field names and fits the display in 256 UTF-8 bytes, including the ellipsis for shortened paths. Unexpected keys use a separate `source_name` with its own byte limit. If a key cannot be represented as UTF-8 at all, the report omits its spelling and marks the location incomplete. Treat shortened paths and source names as diagnostic context and skip direct lookup with them. `report.truncated` separately indicates that the report omitted some findings.

Check `issue.code` even when `issue.path_truncated` is false. A `missing_field` at `("shipping_address", "postal_code")` means the declared field is missing and its `source_name` is `None`. An `invalid_key` at `("shipping_address",)` identifies the dictionary containing an invalid key. An untruncated empty path can identify a root shape issue or a row predicate. Check `rule_id` to identify the failed predicate. Item predicate findings point to the list item.

Arrow schema mismatches, CSV header mismatches and column name failures return an invalid report at the `metadata` stage. A capability gap returns an `unsupported` report. Invalid arguments, resource exhaustion and producer errors are exceptions. The [API reference](../API.md) lists all fields, codes and exceptions.

## Exact failure summaries

Pass `lc.ValidationOptions(summarize=True)` to validation or normalization, including with conversion enabled. Arrow, records, columns, CSV and standalone JSON arrays support grouped counts. Embedded JSON decoders return an unsupported report for this option. Nested findings group by top-level field. Unexpected and invalid keys group under `None`. For JSON, use the same summary setting when estimating workspace so the estimate includes counters for tentative alias matches.

```python
import licanius as lc
from licanius import FailureCount, UInt8, ValidationModel

class Reading(ValidationModel):
    percent: UInt8

schema = Reading.compile()
report = lc.records.read([{}, {"percent": 278}, {"percent": 2, "extra": True}]).validate(schema, options=lc.ValidationOptions(max_errors=0, summarize=True))
assert report.error_count == 3 and report.truncated and report.errors == ()
assert report.failure_summary == (
    FailureCount(0, "percent", "missing_field", 1),
    FailureCount(0, "percent", "out_of_range", 1),
    FailureCount(None, None, "extra_field", 1),
)
```

Before using the sample indices to classify records, check `report.truncated`. A truncated report can omit affected rows, and a single row can contribute several issues. Use [complete row classification](#identify-every-invalid-row) when every row must be classified.

Pass the same `options=lc.ValidationOptions(summarize=True)` to the workspace estimate and the matching validation call. For Arrow, use the same reader so the worker ceiling matches. Reservations include fixed counter slots and applicable worker bookkeeping. Thread stacks, scheduler runtime allocations, producer memory, and returned Python objects are outside managed capacity.

## Identify every invalid row

For CSV, use [`open_invalid_rows` or `openInvalidCsvRows`](CSV_RECORDS.md#route-accepted-and-rejected-orders) to get each rejection with its source index and exact finding count. Set the per-rejection detail cap independently of the report cap. Use [the rejected byte stream](CSV_RECORDS.md#save-the-rejected-records) to save the original records.

For Python records, check each record's `valid` flag. An error cap of zero preserves the decision and keeps no detail objects. Reuse the compiled schema.

```python
import licanius as lc
from licanius import UInt8, ValidationModel


class Reading(ValidationModel):
    percent: UInt8


schema = Reading.compile()
records = [{"percent": 10}, {"percent": 256}, {"percent": 20}]
invalid = [
    position
    for position, row in enumerate(records)
    if not lc.records.read_one(row).validate(schema, options=lc.ValidationOptions(max_errors=0)).valid
]
assert invalid == [1]
```

For [ordered datasets](DATASETS.md), keep all batches in a single call. Splitting the scan can hide a sequence gap or close a group early. A bounds finding identifies the final row of a group. It cannot tell you which member caused a discrepancy. Use a separate schema without dataset rules if you also need to isolate individual field failures.

For flat Arrow schemas without dataset rules, you can validate bounded batches with room for every cell and row predicate finding. A cell contributes at most one primary finding and each row predicate contributes at most one finding per row. Reserve for `batch.num_rows * (len(schema.fields) + len(row_predicates))` details, using the tuple passed at compilation. With no predicates, use an empty tuple. Confirm the report reached the data stage, check `truncated`, and deduplicate the retained row indices. If the reservation exceeds your budget, retry with smaller batches of the same source. When scanning batches independently, add the preceding row count to each index.

```python
import licanius as lc
import pyarrow as pa

from licanius import Compare, FieldRef, PositiveInt, RowPredicate, ValidationModel


class Reading(ValidationModel):
    value: PositiveInt
    limit: int


row_predicates = (
    RowPredicate("within_limit", Compare(FieldRef("value"), "<=", FieldRef("limit"))),
)
schema = Reading.compile(predicates=row_predicates)
batches = [
    pa.record_batch([pa.array([1, 0]), pa.array([2, -1])], names=["value", "limit"]),
    pa.record_batch([pa.array([3, 3]), pa.array([2, 4])], names=["value", "limit"]),
]
offset = 0
invalid = []
for batch in batches:
    cap = batch.num_rows * (len(schema.fields) + len(row_predicates))
    report = lc.arrow.read(batch).validate(schema, options=lc.ValidationOptions(max_errors=cap))
    if report.stage != "data":
        report.raise_for_errors()
    if report.truncated:
        raise RuntimeError("Need complete diagnostic details for this batch")
    invalid.extend(offset + row for row in sorted({issue.row for issue in report.errors}))
    offset += batch.num_rows
assert invalid == [1, 2]
```

For nested Arrow, a single top-level field can have several descendant and item predicate findings in one row. Use a cap large enough for the possible nested issues and check `report.truncated` before using the retained row indices.

For JSON, validate an independently framed document with a cap sized for the complete diagnostics you intend to use. Check `truncated` before collecting unique `issue.row` values. Extra keys, nested descendants and predicates can all add findings beyond a cap based only on the number of declared fields. If needed, use smaller complete arrays from the producer or retry the same bounded bytes with a larger cap and budget. A document or resource exception leaves no row classification. [JSON error handling](JSON_DIAGNOSTICS.md)

A structural or producer exception ends the current call. If your application requires an all-or-nothing decision across multiple calls, stage the results and apply the decision after every batch succeeds.

## Try an Arrow workspace budget

Reuse the cap, worker ceiling, and summary setting for both the estimate and the validation call. This example uses a matching schema and one requested worker, so the serial reservation is exact.

```python
from dataclasses import replace

import licanius as lc
import pyarrow as pa

from licanius import MemoryBudgetError, UInt64, ValidationModel


class Reading(ValidationModel):
    value: UInt64


table = pa.table({"value": pa.array([2, 3], type=pa.uint64())})
reader = lc.arrow.read(table, workers=1)
options = lc.ValidationOptions(max_errors=8, summarize=True)
estimate = reader.estimate_workspace(Reading, options=options)
assert isinstance(estimate, lc.WorkspaceEstimate) and estimate.required_bytes is not None
assert estimate.estimate == "exact_for_matching_declared_schemas"

exact = replace(options, max_workspace_bytes=estimate.required_bytes)
report = reader.validate(Reading, options=exact)
assert report.valid and report.workspace.managed_bytes == estimate.required_bytes

try:
    reader.validate(Reading, options=replace(exact, max_workspace_bytes=estimate.required_bytes - 1))
except MemoryBudgetError as exc:
    assert exc.required_bytes == estimate.required_bytes
else:
    raise AssertionError("Expected a budget failure")
```

For flat Arrow, a larger worker request can produce a conservative estimate. Nested Arrow estimates use one effective worker. Check the observed capacity in `report.workspace.managed_bytes`. [Estimate statuses](../API.md#workspace-estimate-statuses)
