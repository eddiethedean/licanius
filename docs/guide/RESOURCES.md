# Memory, limits, and diagnostics

Licanius reserves a managed native workspace for each validation call, separate from the caller's input and any explicit normalized output. At a fixed schema, error cap, and worker setting, matching-input workspace is independent of row count and nested list lengths.

```python
from licanius import MemoryBudgetError, UInt8, ValidationModel

class Reading(ValidationModel):
    percent: UInt8

schema = Reading.compile()
rows = [{"percent": 256}, {"percent": 1}, {"percent": -1}]
estimate = schema.estimate_workspace(max_errors=1, mode="rows")
report = schema.validate_rows(rows, max_errors=1, memory_budget=estimate.required_bytes)
assert report.managed_bytes == estimate.required_bytes
assert report.error_count == 2 and report.truncated and len(report.errors) == 1

try:
    schema.validate_rows(rows, max_errors=1, memory_budget=estimate.required_bytes - 1)
except MemoryBudgetError as exc:
    assert exc.required_bytes == estimate.required_bytes
else:
    raise AssertionError("budget should be rejected")
```

## Workspace options

- `max_errors=100`: the maximum retained diagnostic details (a count, not bytes). Set it to zero for exact counts only. Reports still scan the full permitted input after the cap is filled.
- `memory_budget=64 * 1024**2`: native capacity in bytes, default 64 MiB. Known insufficient reservations fail before export or iteration; metadata-dependent Arrow mismatch processing may need additional capacity or fail within the supplied budget.
- Choose the `estimate_workspace` mode by route. Use `arrow` for `validate_many`, `arrow_text` for `validate_arrow_text`, and `arrow_text_output` for `coerce_arrow_text`. For either text mode, pass the same `text_sources` mapping, cap, worker ceiling, and summary option as the call.
- Use `rows`, `rows_coerce`, or `rows_output` for strict records, coercibility reports, or normalized dictionaries. The corresponding JSON modes are `json`, `json_coerce`, and `json_output`. JSON estimates require `workers=1` and `summarize=False`. [JSON limits](JSON_DIAGNOSTICS.md#resource-limits)

Matching-input estimates use the checked reservation planner. Inspect `required_bytes`, `categories`, and `estimate`. Metadata-only `check_schema` uses its own report capacity.

Licanius compares Arrow field names directly from the live export and copies only the bounded names retained in diagnostics. When field names or order differ, it reserves a name index sized by the supplied and declared field counts. Mismatch reports include this capacity as `schema_name_lookup`. Matching ordered names, including a type-only mismatch, require no name index.

The `text_scratch` category includes reusable regex search state and, on Python record paths, bounded UTF-8 staging for regex or format checks. Compiled patterns and membership tables are part of the schema snapshot. [Scalar workspace accounting](../phases/0.5.md#5-diagnostics-execution-and-workspace)

At caps through 1,024, flat Arrow partitions can retain local samples. Above 1,024, Licanius reserves one native buffer for cell findings for the entire call. Flat `validate_many` without dataset rules can count with multiple partitions before filling the global prefix. The Arrow text methods scan serially at those caps and fill the prefix directly. Matching-input estimates cover the whole requested cell capacity even for a short source. A wide or incompatible source may need more budget after export to retain structural issue details. Python objects are created only for retained details. Exact fields reserve capacity for coefficient and tick arithmetic. Flat Arrow calls can reserve it for the global accumulator and requested partitions. Nested and Python record calls reserve it once. The component tag is included in the retained sample layout. Arrow metadata preflight is included in `schema_compatibility`.

The `predicates` category accounts for bounded evaluation scratch when the compiled schema has rules. Every route includes its operand slots. Flat Arrow also reserves a separate predicate sample buffer sized to the detail cap. Nested paths share the existing capped report buffer with ordinary findings. Use the actual compiled schema for the estimate and the validation call. [Predicate workspace and routes](../phases/0.10.md#4-supported-routes-and-workspace)

With [ordered dataset rules](DATASETS.md), use `mode="arrow"`. The `dataset_rules` category covers previous values, active keys, counts, exact totals and temporary state. The extra capped dataset buffer contributes to `sample_records`. When enabled, `failure_summary` includes counters for group findings even without row predicates. State stays bounded as the number of rows and groups grows. Every worker ceiling reserves one serial scan.

Nested Arrow calls reserve for one serial scan at any requested worker ceiling. The matching estimate covers both traversal and schema compatibility. Nested Arrow and JSON reports itemize retained path space under `nested_path`. Nested JSON also itemizes the object member spans it uses to revisit fields in schema order under `json_member_spans`.

Pass `large_string_cache=True` to both `coerce_json` and
`estimate_workspace(mode="json_output")` on a nested schema to use 64 entries
instead of eight for short strings. The cache is part of `conversion_values`
and the workspace budget. Raising `memory_budget` alone keeps the default
cache size. [Nested JSON normalization](JSON.md#validate-nested-order-items)

!!! warning "Managed bytes are not process RAM"
    The budget excludes compiled schemas, original source data, producer/export allocations, Arrow import realignment, Python report objects, normalized output, and allocator/runtime overhead. RSS measures process memory and sampled peaks can miss short-lived allocations. A workspace estimate is not an RSS prediction or a hard process RAM limit.

## Stream and row limits

`max_rows` and `max_batches` are separate from workspace and error caps. Where these limits are optional, pass a nonnegative exact integer or `None`. `coerce_arrow_text` requires an integer batch limit. A complete report requires observed exhaustion. On a generic iterator or stream, an extra probe may be needed once the limit is reached, including limit zero. If it produces another item, Licanius skips validation of that item and raises `LimitExceededError`. For Arrow, the acquired probe batch and stream are released. A producer error on the probe remains a producer error. Exact Python lists may be checked by length first. The JSON reader applies `max_rows` to array elements and raises when another element begins beyond the limit. Limits count input items and leave caller-owned Python iterators open.

## Arrow text output limits

Pass exact nonnegative integers for both `max_batches` and `max_output_bytes` to `coerce_arrow_text`. The byte limit counts converted value buffers across all admitted batches, plus a validity bitmap for each nullable converted column. Boolean values use a bitmap. The charge excludes shared source buffers, metadata, allocator padding, and bitmaps repacked for interchange. If the threshold is exceeded, the call raises `LimitExceededError`. Account for converted buffers and [any source storage pinned by output views](ARROW.md#input-and-ownership) separately from managed workspace. [Output charge formula](../phases/0.9.md#4-ownership-diagnostics-and-limits)

```python
import pyarrow as pa

from licanius import UInt64, Utf8, ValidationModel


class Order(ValidationModel):
    order_id: UInt64


schema = Order.compile()
source = pa.table({"order_id": pa.array(["42", "43"], type=pa.string())})
options = {"text_sources": {"order_id": Utf8}, "max_errors": 1, "workers": 1}
estimate = schema.estimate_workspace(mode="arrow_text_output", **options)
report, table = schema.coerce_arrow_text(
    source, memory_budget=estimate.required_bytes, max_batches=1, max_output_bytes=16,
    **options,
)
assert report.valid and report.managed_bytes == estimate.required_bytes
assert table.to_pydict() == {"order_id": [42, 43]}
```

## Working with a report

Ordinary invalid records or values return `ValidationReport`. Check `valid`, `rows_examined`, `error_count`, `errors`, `truncated`, and `managed_bytes`. Error rows are global zero-based indices and field indices refer to declaration order. The retained prefix is deterministic. `report.raise_for_errors()` raises `ValidationError` with the same report, without rescanning.

For nested issues, `path` contains typed field names and zero-based list indices. `render_path()` escapes field names and fits the display in 256 UTF-8 bytes, including the ellipsis for shortened paths. If `issue.path_truncated` is true, the tuple may also contain a shortened field name or omit trailing segments. For example, an unexpected key made up of 300 ASCII letters can appear in the tuple as a shorter string. Treat that path as diagnostic context and skip direct lookup in the input. `report.truncated` separately indicates that the report omitted some findings.

Check `issue.code` even when `issue.path_truncated` is false. A `missing_field` at `("shipping_address", "postalCode")` means `postalCode` is absent. An `invalid_key` at `("shipping_address",)` identifies the dictionary containing an invalid key. An untruncated empty path can identify a root shape issue or a row predicate. Check `rule_id` to identify the failed predicate. Item predicate findings point to the list item.

Arrow schema incompatibility, unsupported inputs, invalid arguments, resource exhaustion and producer errors are exceptions, not ordinary invalid-data reports. The [API reference](../API.md) lists all fields, codes and exceptions.

## Exact failure summaries

`summarize=True` counts each primary code by declared field for Arrow and Python record calls, including Python coercibility checks and normalized output. Nested declared failures group by top-level field. Extra keys and invalid keys group under `None` at every depth.

```python
from licanius import FailureCount, UInt8, ValidationModel

class Reading(ValidationModel):
    percent: UInt8

schema = Reading.compile()
report = schema.validate_rows([{}, {"percent": 278}, {"percent": 2, "extra": True}],
                              max_errors=0, summarize=True)
assert report.error_count == 3 and report.truncated and report.errors == ()
assert report.failure_summary == (
    FailureCount(0, "percent", "missing_field", 1),
    FailureCount(0, "percent", "out_of_range", 1),
    FailureCount(None, None, "extra_field", 1),
)
```

Before using the sample indices to classify records, check `report.truncated`. A truncated report can omit affected rows, and a single row can contribute several issues. Use [complete row classification](#identify-every-invalid-row) when every row must be classified.

Pass `summarize=True` to both the workspace estimate and the matching validation call. For Arrow, also pass the same `workers` ceiling. Reservations include fixed counter slots and applicable worker bookkeeping. Thread stacks, scheduler runtime allocations, producer memory, and returned Python objects are outside managed capacity.

## Identify every invalid row

For Python records, check each record's `valid` flag. An error cap of zero preserves the decision and keeps no detail objects. Reuse the compiled schema.

```python
from licanius import UInt8, ValidationModel


class Reading(ValidationModel):
    percent: UInt8


schema = Reading.compile()
records = [{"percent": 10}, {"percent": 256}, {"percent": 20}]
invalid = [
    position
    for position, row in enumerate(records)
    if not schema.validate_row(row, max_errors=0).valid
]
assert invalid == [1]
```

For [ordered datasets](DATASETS.md), keep all batches in a single call. Splitting the scan can hide a sequence gap or close a group early. A bounds finding identifies the final row of a group. It cannot tell you which member caused a discrepancy. Use a separate schema without dataset rules if you also need to isolate individual field failures.

For flat Arrow schemas without dataset rules, you can validate bounded batches with room for every cell and row predicate finding. A cell contributes at most one primary finding and each row predicate contributes at most one finding per row. Reserve for `batch.num_rows * (len(schema.fields) + len(row_predicates))` details, using the tuple passed at compilation. With no predicates, use an empty tuple. Check `truncated` and deduplicate the retained row indices. If the reservation exceeds your budget, retry with smaller batches of the same source. When scanning batches independently, add the preceding row count to each index.

```python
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
    report = schema.validate_many(batch, max_errors=cap)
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
import pyarrow as pa

from licanius import MemoryBudgetError, UInt64, ValidationModel


class Reading(ValidationModel):
    value: UInt64


schema = Reading.compile()
table = pa.table({"value": pa.array([2, 3], type=pa.uint64())})
options = {"max_errors": 8, "workers": 1, "summarize": True}
estimate = schema.estimate_workspace(mode="arrow", **options)
assert estimate.estimate == "exact_for_matching_declared_schemas"

report = schema.validate_many(table, memory_budget=estimate.required_bytes, **options)
assert report.valid and report.managed_bytes == estimate.required_bytes

try:
    schema.validate_many(table, memory_budget=estimate.required_bytes - 1, **options)
except MemoryBudgetError as exc:
    assert exc.required_bytes == estimate.required_bytes
else:
    raise AssertionError("Expected a budget failure")
```

For flat Arrow, a larger worker request can produce a conservative estimate. Nested Arrow estimates use one effective worker. Check the observed capacity in `report.managed_bytes`. [Estimate statuses](../API.md#workspace-estimate-statuses)
