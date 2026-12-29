---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.24 — Spark DataFrames

**Planned for [0.24.0](../../ROADMAP.md#0240--spark-dataframes).** Proposed API. Implementation, qualification and release approval are pending.

Use the [same Order model](csv-reader.md#valid-row-stream-for-pandas) on a finite PySpark DataFrame. Spark evaluates supported rules on the workers. The caller gets a regular DataFrame of accepted rows and a Licanius report covering the entire input. Only aggregates and bounded diagnostics return to the driver for validation.

## First workflow

Load the [four shared orders](csv-reader.md#reuse-checks) as Spark `LongType` columns. The example assumes an application-configured reliable Spark checkpoint directory accessible to every executor. Complete downstream actions within the context.

```python
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel):
    order_id: int
    quantity: Annotated[int, lc.Ge(1)]
    price_cents: Annotated[int, lc.Ge(0)]


def check_orders(df):
    reader = lc.spark.read(df, order_by=("order_id",))
    options = lc.ValidationOptions(max_errors=1, summarize=True)
    with reader.open_valid(Order, options=options) as result:
        report = result.report
        assert (report.status, report.rows_examined, report.error_count) == ("invalid", 4, 3)
        assert result.rows_skipped == 2
        assert report.truncated and report.errors[0].row == 1
        ids = result.frame.select("order_id").distinct()
        assert ids.where(ids.order_id.isin(1, 3)).count() == 2
        assert result.frame.count() == 2
        return report
```

For summary-only validation use `lc.spark.read(df).validate(Order, options=lc.ValidationOptions(max_errors=0, summarize=True))`. This path needs neither an order nor a second action to consume output.

## Reader API

Use `lc.spark.read(source, *, order_by=None)` for a finite DataFrame. Return an `lc.spark.Reader[lc.spark.Settings]`. Export `read`, `Reader`, `Settings` and `Model` from `licanius.spark`. Follow the [shared reader API](../READERS.md#shared-reader-api-for-021-through-024), including `reader.open_valid(model, *, coerce=False, options=None)`. Access accepted data through `result.frame`. The report and skipped count are already final when the context yields. Complete actions on the frame inside the block. Both diagnostics remain available afterward.

- Use [`operation="filter"`](../READERS.md#filtered-read-preflight) on `check_support` and `estimate_workspace`. Reject all dataset rules, unsupported declarations, explicit coercion and missing required order settings before any Spark action. Use the same preparation for `open_valid`. Defer schema resolution and checkpoint configuration checks to execution.
- Keep `normalize` callable with the shared signature. In 0.24 it returns `(unsupported_report, None)` with operation `normalize` before execution. There is no separate `check_schema` method. Report-only `validate` and filtered entry share metadata checks.
- Estimate Licanius-managed driver workspace under the shared budget. Report unknown bounds explicitly. Track checkpoint storage, executor memory and Spark-owned driver buffers separately.

## Adapter-specific types

Require an exact [Spark StructField](https://spark.apache.org/docs/latest/api/python/reference/pyspark.sql/api/pyspark.sql.types.StructField.html) declaration when the input schema itself is part of the contract. Follow the [shared type rules](../READERS.md#adapter-specific-field-types).

```python
import licanius as lc

class Event(lc.spark.Model):
    event_id = lc.spark.LongType(schema_nullable=False)
    active = lc.spark.BooleanType(schema_nullable=True)
```

**24A.** Add `lc.spark.ByteType`, `ShortType`, `IntegerType`, `LongType` and `BooleanType` for the existing `Int8`, `Int16`, `Int32`, `Int64` and `Bool` domains respectively. Require the keyword-only Boolean `schema_nullable` to match the resolved field's `nullable` flag. Check both type and flag before any checkpoint or data action. The flag describes what the schema allows. Only `.nullable()` permits an actual null in a row. Retain strict mode and the flat 24A support boundary.

**24B–C.** Use two frames with the same non-null values and opposite schema flags for `event_id`. Both pass a portable integer declaration. Only the non-nullable schema passes `Event`. Repeat the schema mismatch on an empty frame and with a wrong integer width. Reject both before any data action or checkpoint. A matching schema still requires execution to establish that the frame is empty. With matching metadata, a null `active` yields `null_not_allowed` and excludes one row. Repeat with `.nullable()` and accept that row. Verify the original schema on `result.frame` and use the portable model for Node records comparisons.

## 24A — Compile native Spark expressions

- Accept the same model class, compiled schema and portable artifact as SQL. Resolve aliases and bind columns once. Check duplicate, missing and extra names, ambiguous Spark resolution and incompatible physical types at metadata time. Resolve literal dotted or quoted aliases without interpreting them as nested paths. Use the standard metadata outcome and filtered-open exception from [23A](sql-reader.md#23a--bind-and-validate-one-result).
- Start with strict, flat signed integers of matching widths, booleans, nullability, integer bounds, equality, integer membership and same-type integer row comparisons. Use typed Spark expressions and exact literals. Reject unsupported plans before a data action. Report-only validation returns `unsupported` with zero examined rows and no error count. Filtered open raises `UnsupportedOperationError` with that report. No implicit casts, Python UDFs or fallback collection.
- Compute a primary code per failing scalar in Licanius precedence order. A required null yields `null_not_allowed`. A permitted null bypasses scalar rules. Follow [predicate semantics](../guide/PREDICATES.md#understand-nulls-and-unavailable-operands) for unavailable operands, unknown comparisons and rule order. Derive a non-null acceptance flag from the absence of findings. Negating a nullable condition can lose rows under [Spark SQL null semantics](https://spark.apache.org/docs/latest/sql-ref-null-semantics.html).
- Keep nested data, ordered dataset rules, streaming DataFrames and Spark Connect outside the initial support matrix. Verify each unsupported boundary. Keep PySpark optional through `licanius.spark` and `licanius[spark]`.

## 24B — Produce a consistent DataFrame and report

**Snapshot.** Spark actions can reevaluate a lazy plan. For filtered output or multiple reporting actions, eagerly [checkpoint](https://spark.apache.org/docs/latest/api/python/reference/pyspark.sql/api/pyspark.sql.DataFrame.checkpoint.html) the evaluated rows and finding codes on reliable storage once. Require explicit application configuration and document the data retained, access, storage cost and cleanup policy. Fail before starting if the prerequisite is missing. Use the same snapshot for all aggregates, samples and downstream reads. A cache that can recompute changed input is insufficient.

**Report.** Aggregate exact row, rejected-row and issue counts plus requested groups across all partitions, including empty input. Use checked totals and a single global detail cap. Count a row once for rejection even if it contributes several issues. Avoid task-side counters that count retries twice. Construct the standard `ValidationReport` with operation `validate`. Preserve status, stage, truncation, summary order and error escalation. Omit cell values. Define an explicit external execution representation before implementation so the report never claims local SIMD or worker activity for Spark tasks. Account for driver buffers, distributed storage and executor resources separately from native managed workspace.

**Order.** For `max_errors > 0`, require explicit, unique, non-null integer ordering keys. Treat missing ordering as unsupported at preflight. Verify uniqueness and non-nullness on the snapshot and raise a clear ordering error on a tie or null, without publishing results. Rank the entire input in key order before filtering failures. Compute global zero-based positions with ordered partitions and prefix counts, then take the bounded first findings in Licanius row, predicate and field order. Never use partition IDs as row numbers. An unordered summary with cap zero skips ranking.

**Delivery.** Complete the report action before exposing `result.frame`. Project only original columns in source schema order with original values and multiplicity. Consumers can filter, join or write accepted rows. They must request their own sort for ordered output. A downstream `limit` cannot shrink the completed report. A later consumer failure leaves the completed validation report intact. If validation fails or is cancelled, release owned resources without publishing partial totals. Preserve caller-owned storage, sessions and caches. Retain the completed report and skipped count after close.

## 24C — Installed evidence

1. Pin supported Python, PySpark, JVM and cluster versions. Test real Spark locally and on multiple executors. Check plans for native expressions, bounded driver results and distributed ordering. Verify standalone `licanius.spark`, the `licanius[spark]` extra and the base installation without PySpark. Instrument analysis, actions, checkpoint writes and cleanup separately for the [failure stages](#failure-stages) below.
2. Match the independent [CSV fixture](csv-reader.md#reuse-checks) and [SQL workflow](sql-reader.md#first-workflow). Require accepted IDs 1 and 3, two skipped rows and three findings. Compare the same artifact in installed Python and Node records validation, including exact BigInt values on Node. Check acceptance per row and compare complete logical reports on the ordered corpus. PySpark is Python-specific. Apply [N1–N4](node-parity.md#required-checks-for-each-phase) and [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase).
3. Vary partition counts, input order, skew, empty partitions, retries and detail caps. Include all-valid, all-invalid, duplicate and null keys, required and nullable nulls, simultaneous predicate and field failures, and overflow boundaries. Change the upstream data after validation and prove the accepted frame still matches the report. Exercise checkpoint failure, cancellation and early consumer exit.
4. Measure 1M rows against equivalent hand-written Spark expressions on the same cluster. Time summary-only validation separately from ordered validation through the final accepted output action. Include snapshot I/O, shuffles, spill, driver transfer, peak driver and executor memory and retained output. Verify bounded driver diagnostics at 100K, 1M and 5M rows with fixed settings. Record thresholds before tuning.

### Failure stages

| Stage | Test case | Required behavior |
|---|---|---|
| Preflight | Unsupported model, coercion, normalization or missing `order_by` with a positive detail cap | Reject through the operation's unsupported outcome. No Spark analysis, actions or checkpoint writes. |
| Metadata | Wrong field width or schema nullability, including on an empty input | Allow schema resolution. Return the invalid metadata report from `validate` or raise `SchemaMismatchError` on filtered entry. No data action or checkpoint write. |
| Execution | Duplicate or null ordering keys with a positive detail cap | Check key values on the materialized snapshot. Allow checkpoint writes and actions. Raise the ordering error before yielding a frame or publishing a report or skipped count. Clean up owned resources on failure. |

Run the execution cases on frames with identical schemas and keys `[1, 2]`, `[1, 1]` and `[1, None]`. Use a nullable integer key and place the two rows in different partitions. The first frame must succeed. The others must pass preflight, fail during execution and leave the caller's session and caches usable. With `max_errors=0` and no ordering request, verify that duplicate keys alone do not cause an ordering failure.
