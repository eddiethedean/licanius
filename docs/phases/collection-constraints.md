---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.28 — Collection constraints

**Planned for [0.28.0](../../ROADMAP.md#0280--collection-constraints).** Proposed API and acceptance criteria. Implementation, qualification and release approval are pending.

Check lists within a row using the [shared comparison and resource rules](dataset-fundamentals.md#shared-constraint-contract). Collection rules can finish before the reader releases the row. Keep Arrow map-key uniqueness separate.

## First workflow

```python
from typing import Annotated
import licanius as lc

class Order(lc.ValidationModel):
    products: Annotated[list[int], lc.UniqueItems()]
    tags: Annotated[list[str], lc.ContainsAll("paid", "packed")]

rows = [
    {"products": [4, 7], "tags": ["paid", "packed"]},
    {"products": [4, 7, 4], "tags": ["paid"]},
]
report = lc.records.read(rows).validate(Order)
assert report.error_count == 2
assert [issue.path for issue in report.errors] == [("products", 2), ("tags",)]
```

The first order passes. The second has a repeated product and a missing tag. Remove the last product and add the packed tag to pass. Reusing a product in another order is valid.

## 28A — Constraints on one list

- `UniqueItems` reports each repeat after the first at its logical item index. Support scalar items and an explicit key projection for lists of structs. Reuse the [0.25 null policy](dataset-fundamentals.md#25a--exact-keys) and equality rules. Reset state between lists.
- `SortedItems` checks nondecreasing adjacent values, with a strict option for ties. Start with integers and fixed-scale decimals. Report the later index. A permitted null or unavailable item breaks adjacency.
- `ContainsAll` requires every requested literal. `ContainsAny` requires at least one. Require a nonempty, typed, distinct set of literals. Ignore repeated matches. Report one list finding per failed rule. An empty list fails both membership rules and passes uniqueness and ordering.

## 28B — Relationships and conditional counts

- `DisjointItems` is a row rule comparing two sibling lists with matching scalar types. Report each overlapping occurrence at its right-hand item index, even if the left list contains several copies. Interchanging operands changes attribution. Ignore permitted null items and skip comparison if a nullable parent list is null.
- `ItemCountWhere` counts items satisfying a [typed predicate](../guide/PREDICATES.md) in a list of structs. Resolve fields from the item. Count only true results, preserve independent field findings and apply inclusive bounds to the count. Require exactly one qualifying item by setting both bounds to one. Report one list finding for a failed count.
- A nullable null list skips its constraints. Missing required fields and invalid elements retain their ordinary diagnostics. Freeze the ordering of list-level, cross-list and child findings with independent examples before implementation. Preserve existing predicate and descendant ordering.

## 28C — Installed evidence

Exercise records, JSON arrays and supported Arrow lists on both bindings, including slices, empty lists, repeated ListView child ranges and alias paths. Use independent per-row expectations, exact item counts and the existing logical visit limits. Compare per-list scratch with a large-list case and many short lists. Release state between rows.

For a reader supporting lists and filtered output, drain the two orders above at cap zero. Expect one forwarded row, one skipped row, two findings and no retained details. Test embedded JSON only where the decoder is supported. Reject unsupported combinations before input access, including nested lists on the initial flat Spark reader and any filtered pass with a dataset rule.
