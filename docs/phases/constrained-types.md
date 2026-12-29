---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.36 — Reusable constrained types

**Planned for [0.36.0](../../ROADMAP.md#0360--reusable-constrained-types).** Define a named type once and specialize it across models. Apply the [shared type contract](../CONTRACT.md#planned-type-families). API names and examples are proposals. Implementation and release approval are pending.

## First workflow

The proposed `lc.constrained` builder names a field declaration. It builds on existing [constrained aliases](../CONTRACT.md#basic-constraints-and-reusable-types). Use the result in a field assignment so the underlying value can remain a string.

```python
import licanius as lc

ProductCode = lc.constrained("ProductCode", lc.String(), lc.Pattern("[A-Z]{2}[0-9]{4}", mode="full"))
WarehouseCode = ProductCode.where(lc.StartsWith("WH"))

class Product(lc.ValidationModel):
    code = ProductCode

class Stock(lc.ValidationModel):
    code = WarehouseCode

assert lc.records.read_one({"code": "AB1234"}).validate(Product).valid
assert lc.records.read_one({"code": "WH1234"}).validate(Stock).valid
assert not lc.records.read_one({"code": "AB1234"}).validate(Stock).valid
assert not lc.records.read_one({"code": "WH123"}).validate(Product).valid
```

Compare `Stock` with an explicit `lc.String().where(lc.Pattern("[A-Z]{2}[0-9]{4}", mode="full"), lc.StartsWith("WH"))`. Require identical ordered findings and normalized values.

## 36A — Definition and reuse

Accept a stable name, a supported type declaration and ordered declarative constraints. Preserve exact width, unit, parameters, nullability, adapter family and reference revisions. Reuse the existing compiler's compatibility and contradiction checks. A name alone never changes value equality or introduces a runtime wrapper. Keep `Annotated`, existing built-in aliases and direct field builders valid.

Snapshot immutable definitions without global registration or import-order dependencies. Reject executable validators, cycles, ambiguous definitions of the same name in one contract and unsupported parameter combinations. Do not permit field aliases, dataset rules or source settings to leak into a shared value definition.

## 36B — Composition and exchange

- `.where(...)` returns a refinement that preserves inherited rules in order. Keep local nullability and source aliases on the chosen field. Verify sibling models, subclasses, list items and nested structs remain isolated. A refinement cannot remove the base type's restrictions.
- Keep the name on the definition and additional rules on each use. Inspecting `Stock.code` must show the shared `ProductCode` pattern and the local prefix. Inspecting `Product.code` must show only the pattern. Renaming a Python variable must leave the contract unchanged. Check compatibility by expanded semantics. Specify a versioned definition and reference encoding before implementation. Charge every expanded occurrence against existing schema limits and reject unresolved references before acquisition.
- Build the equivalent immutable declaration in JavaScript. Verify TypeScript inference and Python typing for the underlying value. Exchange contracts in both directions without importing a user's code. Preserve adapter restrictions and reject a nonportable definition on export. Never erase its checks to make it portable.

## 36C — Installed evidence

Compare named, refined and manually expanded schemas on records and Arrow, then on compatible specialized readers. Match status, paths, codes, exact summary counts, truncation, workspace and atomic output at caps zero and one. Verify that clearing one model's schema cache cannot mutate another. Check construction and expanded-size limits and show that no Python or JavaScript callback runs per value. Measure compilation and scan costs separately.

**Primary workload.** Compare cold compilation, contract loading and repeated 1M-row scans with equivalent explicit constraints. Follow the [performance policy](../PERFORMANCE.md#primary-workloads-for-remaining-phases).
