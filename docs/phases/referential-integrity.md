---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.27 — Referential integrity

**Planned for [0.27.0](../../ROADMAP.md#0270--referential-integrity).** Proposed API and acceptance criteria. Implementation, qualification and release approval are pending.

Check an order extract against named reference data. This completes the proposed scope of [issue #95](https://github.com/eddiethedean/licanius/issues/95). Follow the [shared constraint contract](dataset-fundamentals.md#shared-constraint-contract).

## First workflow

```python
import licanius as lc

class Order(lc.ValidationModel):
    customer_id: int

class Customer(lc.ValidationModel):
    id: int
    region_id: int

schema = Order.compile(dataset_rules=(
    lc.ForeignKey("known_customer", by=(lc.FieldRef("customer_id"),),
                  reference="customers", target=(lc.FieldRef("id"),)),
))
customers = lc.records.read([{"id": 3, "region_id": 3}, {"id": 5, "region_id": 7}])
snapshot = customers.snapshot(Customer, by=(lc.FieldRef("id"),))
bound = schema.bind_references(customers=snapshot)
rows = [{"customer_id": 3}, {"customer_id": 7}, {"customer_id": 7}]
report = lc.records.read(rows).validate(bound)
assert report.error_count == 2
assert [issue.row for issue in report.errors] == [1, 2]
```

Build a fresh snapshot that includes customer ID 7 and expect a valid result on the same orders. The old snapshot must still produce the original report.

## 27A — Build and bind references

1. Export the symbolic reference name and its required capabilities. For keyed checks, include the ordered target field paths, canonical types and parameters, target null policy and equality semantics. Never embed reference rows, credentials, connections or executable lookup functions. Require the same portable contract to work with separately prepared local snapshots.
2. Make snapshot creation an explicit consuming operation. Validate the reference once and freeze owned keys and an exact row count. Store the ordered key paths and their type, null and comparison metadata with the keys. Require unique non-null target keys for foreign keys. Reject an invalid reference with diagnostics before reading the source. Support count-only snapshots for count comparisons. Preserve caller-owned files, connections and transactions.
3. At `bind_references`, match each snapshot to the requirement for its name. For `ForeignKey` and `Disjoint`, compare each snapshot `by` path with the rule's **target** path at the same position. Use exact tuples of model field names, preserving literal dots and ignoring external aliases. Require matching arity, canonical types and parameters, target null policy and equality semantics. Source paths can differ from the target, as `customer_id` and `id` do above. A count-only requirement needs only an exact row count.
4. Reject missing names, unknown bindings, mismatched keys or insufficient capabilities before acquiring the source. Inspection never fetches a reference. Binding returns a new plan that retains its snapshots without mutating the class cache. Export the unbound schema only.

## 27B — Compare inputs

| Rule | Acceptance and reporting |
|---|---|
| `ForeignKey` | Require each eligible source tuple in the named target key set. Report every unmatched occurrence at its source row. |
| `Disjoint` | Forbid each eligible source tuple found in the named set. Repeated target keys confer membership once. |
| `RowCountMatch` | Compare all examined source rows with the frozen reference count. On inequality emit one final finding with no row. Two empty inputs pass. |

Require identical canonical domains in matching tuple order. Skip nullable source tuples containing a null by default. Use nonnullable declarations for mandatory references. Retain ordinary source findings. Do not issue per-row queries or reopen a reference during validation. A snapshot does not imply that two separate queries shared a database transaction.

## 27C — Installed evidence

- **Wrong field, same type.** In the [first workflow](#first-workflow), build a second snapshot with `by=(lc.FieldRef("region_id"),)` on a fresh pass. Both fields are unique, non-null integers. The region keys include 7, which would silently admit two orphaned orders. Require `schema.bind_references(customers=wrong_snapshot)` to fail with zero source reads. Rebind the correct snapshot and verify failures at rows 1 and 2.
- Repeat with two integer components in reversed target order and with changed null or equality policies. Check both directly compiled and reloaded schemas. Changing only an external alias must preserve binding. Exercise `Disjoint` with the wrong key and `RowCountMatch` with a count-only snapshot.
- Compare against independent set membership and count oracles. Include empty targets, repeated source keys, null targets, composite keys, a missing last reference and simultaneous missing and forbidden key checks on different fields. Compare counts when source rows have other findings.
- Charge construction scratch and owned snapshot storage separately. Enforce explicit limits for both. Repeated passes account for retained memory once per live snapshot. Test cancellation during construction and probing, failed binding, concurrent reuse and release after the last owner. No partially built snapshot may escape.
- Replay the same contract with reference rows permuted and split across batches. Compare cold construction plus validation and warm reuse. Check that unbound plans and any reference rule passed to filtered entry fail before consuming input.
