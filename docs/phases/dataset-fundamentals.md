---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.25 — Dataset fundamentals

**Planned for [0.25.0](../../ROADMAP.md#0250--dataset-fundamentals).** Proposed API and acceptance criteria. Implementation, qualification and release approval are pending.

Detect a repeated order ID without sorting the input and check whether a delivery covers the expected regions. This phase addresses the uniqueness part of [issue #95](https://github.com/eddiethedean/licanius/issues/95). [Reference checks](referential-integrity.md) follow in 0.27.

## First workflow

```python
import licanius as lc

class Order(lc.ValidationModel):
    order_id: int
    region: str

key = (lc.FieldRef("order_id"),)
schema = Order.compile(dataset_rules=(
    lc.PrimaryKey("order_pk", by=key),
    lc.RowCount("delivery_size", lower=3),
    lc.RequiredValues("markets", lc.FieldRef("region"), values=("US", "CA")),
))

rows = [
    {"order_id": 7, "region": "US"},
    {"order_id": 9, "region": "US"},
    {"order_id": 7, "region": "US"},
]
report = lc.records.read(rows).validate(schema)
assert report.error_count == 2
assert [issue.row for issue in report.errors] == [2, None]
```

Split before the last row. The repeated key fails at row 2, and the absent CA region fails on completion. Replace the last row with order 11 in CA and expect a valid report. With no rows, the size and coverage checks both fail without a row coordinate.

## Shared constraint contract

For dataset rules in 0.25–0.27, use the input matrix below. Apply the common gates through [0.28](../../ROADMAP.md#constraint-phases-from-025-through-028).

| Input | Required evidence |
|---|---|
| Batch records and unencoded Arrow | Author and execute the examples independently in Python and Node, including Arrow IPC. |
| CSV, Parquet and SQL | Replay compatible datasets across chunks, row groups and fetches, including explicit CSV conversion. Compare Node streams and cursors on the portable subset. |
| Spark | Keep the 0.24 support boundary until a distributed plan passes the same oracle. Check unsupported rules before any action. Never collect the input as a fallback. |
| Other routes | Publish an operation matrix. For each unsupported plan, check inspection and rejection before acquisition. |

- **Operations.** Compile whole-input rules through `dataset_rules`. Run on `validate` and supported atomic `normalize` paths. Discard provisional output on any finding. Reject every dataset rule on [filtered reads](../READERS.md#filtered-read-preflight), including with a zero detail cap. The [collection phase](collection-constraints.md) uses field and row rules.
- **Equality.** Start with one to eight top-level Boolean, integer, text or fixed-scale decimal key fields. Require matching canonical types and compare complete tuples after successful explicit conversion. Preserve case and exact text. Compare decimal coefficients at the same scale. Reject incompatible domains. Verify full equality on hash collisions. An unavailable operand keeps its original finding and skips only dependent evaluations. Independent field failures do not remove an otherwise usable key.
- **Diagnostics.** Carry state and zero-based positions across every batch. Keep inherited findings first at each row, followed by new row-attributed dataset findings in rule order. Append whole-input failures in rule order at clean exhaustion with dataset scope and `row=None`, including on empty input. Keep the data stage and rule ID for these findings. Register new codes, coordinates and summary owners in both bindings. Keep exact counts and a single capped prefix without values in the report. Abort on cancellation or producer failure without publishing partial totals.
- **Resources.** Count retained keys, comparison data and all live tables against managed workspace. Reserve known costs before access and check growth before allocation. Report unknown bounds when cardinality is unknown. Raise `MemoryBudgetError` on exhaustion. Never approximate, evict keys or spill implicitly. Release owned state on every exit.
- **Evidence.** Apply [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase) and [N1–N4](node-parity.md#required-checks-for-each-phase). Freeze signatures, supported modes, diagnostics and wire compatibility before implementation. Test aliases, independent builders, old artifacts, two-way exchange, unknown tags and installed typing. Match an independent oracle at caps 0, 1 and above the total, with summaries on and off, varied partitions, exact budgets and one-byte shortfalls. Run the [phase workload](../../ROADMAP.md#planning-and-evidence-for-remaining-phases) through finalization.

## 25A — Exact keys

- `Unique` reports each occurrence after the first, even if the first row has an unrelated finding. Default to skipping tuples containing null. Offer an explicit equal-null policy. A later duplicate never changes a previous finding.
- `PrimaryKey` requires nonnullable key declarations and enforces uniqueness. A null receives the existing required-field finding without a duplicate finding.
- `NoDuplicates` compares every included model field with equal nulls. Require the complete projection to fit the supported key domain and width. Reject an unsupported field rather than ignoring it.

## 25B — Coverage and rates

| Rule | Measurement over the selected input |
|---|---|
| `RowCount` | Every examined row, including rows with findings. A reader safety limit still raises on overflow. |
| `DistinctCount` | Number of distinct eligible keys under the same null policy as `Unique`. |
| `NullCount` | Explicit nulls for the field. Missing and malformed cells retain their own findings. |
| `Completeness` | Present, non-null, successfully typed cells divided by examined rows. A separate business-rule failure leaves the cell present. |
| `RequiredValues` | Every declared value must occur. Emit one finding if any are absent. Extra values are permitted. |
| `DuplicateRate` | Occurrences after the first divided by eligible key occurrences. For `[7, 9, 7, 7]` the rate is exactly 2/4. |

Use inclusive lower and upper bounds with at least one supplied on counts and rates. Encode rate bounds as exact numerator and positive denominator pairs in [0, 1]. Compare by checked cross multiplication. An empty denominator fails a requested rate check once. Count rules still compare zero.

## 25C — Installed evidence

Test a duplicate spanning distant batches, repeated nulls under both policies, one distinct key, all distinct keys, composite keys containing separators, long shared prefixes and converted versus strict representations. Split immediately before the first repeat. Compare exact boundary rates and empty denominators. Verify state resets on a fresh pass and bounded counter memory independently of distinct-key storage.
