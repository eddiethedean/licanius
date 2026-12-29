---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.26 — Unordered groups and aggregates

**Planned for [0.26.0](../../ROADMAP.md#0260--unordered-groups-and-aggregates).** Proposed API and acceptance criteria. Implementation, qualification and release approval are pending.

Reconcile interleaved customer transactions without changing the [ordered group rules](../guide/DATASETS.md#when-groups-close). Apply the [shared constraint contract](dataset-fundamentals.md#shared-constraint-contract) and [issue #94](https://github.com/eddiethedean/licanius/issues/94).

## First workflow

```python
import licanius as lc

class Charge(lc.ValidationModel):
    account: int
    currency: str
    cents: int

account = (lc.FieldRef("account"),)
schema = Charge.compile(dataset_rules=(
    lc.FunctionalDependency("one_currency", by=account, value=lc.FieldRef("currency")),
    lc.GroupSum("balanced", lc.FieldRef("cents"), by=account,
                lower=0, upper=0, ordered=False),
))

rows = [
    {"account": 1, "currency": "USD", "cents": 30},
    {"account": 2, "currency": "EUR", "cents": 5},
    {"account": 1, "currency": "CAD", "cents": -30},
]
report = lc.records.read(rows).validate(schema)
assert report.error_count == 2
assert [issue.row for issue in report.errors] == [1, 2]
```

Account 2 closes out of balance at its last occurrence, row 1. Account 1 changes currency at row 2. At cap one retain row 1 even though the currency conflict can be detected earlier. Change CAD to USD and append a balancing EUR charge of −5 for account 2 to pass.

## 26A — Interleaved keys

- Add explicit `ordered=False` to `GroupCount` and `GroupSum`. Preserve existing ordered defaults, inversion findings, memory guarantees and artifact bytes. Use one state per observed non-null key in unordered mode. Finalize after clean exhaustion. Attribute each failed group bound to the last row with that group key and merge by row and rule order, independent of table iteration or worker completion.
- `Frequency` bounds the number of occurrences of each observed key. `UniqueWithin` checks the composite of a group key and a local key using the 0.25 duplicate policy. Test equal local IDs in separate groups and a distant repeat in the same group.
- `GroupDistinctCount` bounds distinct eligible values in each group. `GroupUnique` requires exactly one row satisfying a typed predicate in each observed group, such as one active address per customer. Track groups with zero matches. Only true matches count.
- `FunctionalDependency` stores the first eligible dependent value for each key. Report each later conflicting row without replacing that baseline. Skip null dependent values by default. Test A, B, B for the same key and expect two conflicts. Reuse exact equality and key limits from 0.25.

## 26B — Numeric aggregates

Use `Sum`, `Mean`, `Minimum` and `Maximum` with inclusive bounds over the full input or an explicit `by` tuple. Share the unordered sum accumulator with `GroupSum`. Require integer or fixed-scale decimal inputs. Ignore permitted nulls. For zero eligible values use a sum of zero and fail each requested mean or extremum once. No rows means no observed groups.

Compare means using exact sums and counts. Retain sufficient signed width for the full supported row limit, decimal coefficients and bound comparisons. Check overflow and reject unsupported domains explicitly. Allow later negative terms to cancel a temporary excess. Defer floating aggregates until reproducible rounding is specified.

## 26C — Installed evidence

Compare a simple independent grouping pass with arbitrary-precision arithmetic. Exercise interleaved keys across batches, one hot key, distinct keys per row, skew, negative totals, scale boundaries and all-null groups. Verify the capped prefix against a full stable sort of oracle findings. Charge both group state and distinct values per group. On sorted fixtures compare shared totals with the existing ordered path and retain a separate inversion test.
