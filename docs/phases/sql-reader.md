---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.23 — SQLAlchemy reader

**Planned for [0.23.0](../../ROADMAP.md#0230--sqlalchemy-reader).** Proposed API. Implementation, qualification and release approval are pending.

A pipeline can read accepted rows from a SQLAlchemy Core query while Licanius accounts for every row the query returns. In 0.23 the database executes the caller's statement and Licanius validates driver values in bounded batches. Every result row crosses the driver boundary, including rejected rows.

## First workflow

Use the [four orders from CSV](csv-reader.md#reuse-checks) in a table named `orders` with unique IDs. The caller supplies a SQLAlchemy `Table` and open `Connection`.

```python
from typing import Annotated

import licanius as lc
from sqlalchemy import select


class Order(lc.ValidationModel):
    order_id: int
    quantity: Annotated[int, lc.Ge(1)]
    price_cents: Annotated[int, lc.Ge(0)]


def read_orders(conn, orders):
    stmt = select(orders.c.order_id, orders.c.quantity, orders.c.price_cents)
    reader = lc.sql.read(stmt.order_by(orders.c.order_id), connection=conn, batch_size=2)
    options = lc.ValidationOptions(max_errors=1, summarize=True)
    with reader.open_valid(Order, options=options) as result:
        assert result.report is None
        ids = [row["order_id"] for row in result.mappings()]
        report = result.report
        assert result.rows_skipped == 2
    assert ids == [1, 3]
    assert (report.status, report.rows_examined, report.error_count) == ("invalid", 4, 3)
    assert report.truncated and report.errors[0].row == 1
    return report
```

## Reader API

Use `lc.sql.read(source, *, connection, batch_size=DEFAULT, max_rows=None)` with a Core statement. Return an `lc.sql.Reader[lc.sql.Settings]`. Export `read`, `Reader`, `Settings` and `Model` from `licanius.sql`. Follow the [shared reader API](../READERS.md#shared-reader-api-for-021-through-024). Successful normalization returns a list of dictionaries with the requested names. Query metadata is checked during execution. There is no separate `check_schema` method. Pin the default fetch size and supported drivers before implementation.

## 23A — Bind and validate one result

- Accept a synchronous Core SELECT and caller-owned connection. Support a model class, compiled schema or loaded portable contract. Follow the [common reader interface](../READERS.md#common-interface) for support checks, workspace estimates, validation and atomic normalization. For `open_valid`, use [filtered read preflight](../READERS.md#filtered-read-preflight) with `operation="filter"`. Reject all dataset rules and reserve known scratch before executing SQL.
- Execute once per pass. Request [server-side streaming](https://docs.sqlalchemy.org/en/20/core/connections.html#using-server-side-cursors-a-k-a-stream-results) where supported. Bound the adapter fetch size even if the driver buffers the result. Inspect result keys before yielding rows. Bind SQLAlchemy string labels such as `quoted_name` once as plain strings for internal lookup, preserving spelling and case. Check aliases, duplicate and missing names and the extra-field policy by position before projecting any mappings. Test quoted and dotted names and verify the caller still receives original SQLAlchemy keys and values. For invalid metadata return the metadata report from `validate` and raise `SchemaMismatchError` with that report on filtered open. Test empty results with both valid and invalid keys.
- Supply positional access to driver values through the [shared Rust validation state](csv-reader.md#shared-streaming-validation). Keep strict defaults. Document the exact supported driver types. With `coerce=True`, test the converted value and forward the original row. Only `normalize` produces typed output and any invalid finding discards that output.
- A row index is the zero-based position in the original result after the caller's filters and limits. Document that callers need a unique ordering for reproducibility across executions. Never rerun a query to obtain the report.

## 23B — Consume accepted rows

`reader.open_valid(model, *, coerce=False, options=None)` returns a forward-only context manager. Provide the following subset of the [SQLAlchemy Result interface](https://docs.sqlalchemy.org/en/20/core/connections.html#sqlalchemy.engine.Result). All views share one cursor and one position. Read the report and skipped count from the original context result after draining any view.

| Consumer | Required behavior |
|---|---|
| Iteration, `keys()`, `mappings()`, `scalars()` | Validate the complete original row before projecting. Preserve labels, values and order. |
| `fetchone()`, `fetchmany(n)`, `partitions(n)` | Count accepted rows toward the requested size. Continue through fully rejected batches until full or exhausted. |
| `all()`, `fetchall()` | Drain the remaining accepted rows. Account for caller-requested materialization separately. |
| `report`, `rows_skipped` | Both stay `None` until clean exhaustion. Retain both after successful close. Count a row with several findings once. |

Match [CSV completion](csv-reader.md#valid-row-stream-for-pandas). Count rejected rows toward input limits. On early exit close the owned result without draining. Propagate a failed fetch, including a failure after accepted rows were delivered. Neither case publishes a final report. Leave the connection and transaction open for the caller. Test exactly-once cleanup and no further fetches after close.

## 23C — Installed evidence and handoff

- Verify standalone `licanius.sql`, `licanius[sql]` and the base install without SQLAlchemy. Freeze supported SQLAlchemy 2.x and driver versions before implementation. Exercise SQLite and a PostgreSQL server-side cursor. Keep ORM entities, wrapping existing results, async Python and predicate pushdown for later decisions. Any future pushdown must preserve diagnostics for excluded rows.
- Run the shared preflight checks with a statement counter. Verify no executions on inspection, rejected dataset rules or a known budget shortfall, and one execution on a supported pass. Include staging at the configured fetch size in the filter estimate.
- Compare accepted positions, skipped counts and the standard `ValidationReport` against independent expectations and a separate validation run on fixed data. Replay V2/V7 with varied fetch and output sizes, empty and fully rejected batches, a long rejected tail, caps of zero and one, aliases and equal values in distinct rows. Pass the same ordered corpus and portable model to [Spark](spark-reader.md).
- On Node, feed ordered [PostgreSQL cursor](node-integrations.md#postgresql) batches through an async iterable that yields original accepted records. Verify full diagnostics, cancellation, BigInt precision and cursor ownership. Keep the driver optional. Apply [N1–N4](node-parity.md#required-checks-for-each-phase) and [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase).
- Measure 1M ordered rows from statement execution to drained output and final counts. Compare against the same query and driver with explicit batched records validation and equivalent filtering. Record first accepted row latency, fetch counts, sparse and dense failures, slow consumption, managed scratch, driver buffering, retained output and RSS separately. Verify fixed scratch at 100K, 1M and 5M rows. Pin controls and thresholds before tuning.
