---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.30 — Portable collections and unions

**Planned for [0.30.0](../../ROADMAP.md#0300--portable-collections-and-unions).** Describe categorical, structured and alternative values across readers. Apply the [shared type contract](../CONTRACT.md#planned-type-families). API names and examples are proposals. Implementation and release approval are pending.

## First workflow

```python
from typing import Literal
import licanius as lc

class Shipment(lc.ValidationModel):
    state: Literal["pending", "paid"]
    dimensions: tuple[int, int, int]
    labels: dict[str, str]

row = {"state": "paid", "dimensions": (2, 3, 4), "labels": {"unit": "cm"}}
assert lc.records.read_one(row).validate(Shipment).valid
bad = dict(row, dimensions=(2, "3", 4))
report = lc.records.read_one(bad).validate(Shipment)
assert report.error_count == 1 and report.errors[0].path == ("dimensions", 1)
```

Replay as JSON with the tuple encoded as an array. Verify the same position, strict failure and explicitly converted success where supported.

## 30A — Categories and containers

- Compile string `Literal` annotations and named `Enum` domains to typed membership. Preserve the existing `OneOf` and `OneOf.from_enum` rules. Compare stored values and reject ambiguous labels. Do not instantiate user classes during validation.
- Start portable `Map[K, V]` with exact string keys for dictionaries and JSON objects. Specify duplicate handling before conversion, collisions afterward, traversal order across runtimes and safe paths for dynamic keys. Reject lossy conversions from an [Arrow map](../API.md#arrow-collections) with repeated keys.
- Define fixed heterogeneous `Tuple` positions for exact Python tuples, JSON arrays and matching Arrow structs with stable positional child names such as `_0` and `_1`. Preserve arity and index paths. Define `Set[T]` membership through [item uniqueness](collection-constraints.md#28a--constraints-on-one-list). Check duplicates before building a set from a sequence. Require a deterministic diagnostic order for native unordered inputs.

## 30B — Alternatives and JSON

Compile a plain `Union` only when branches can be distinguished unambiguously under the requested operation. Reject overlapping conversions without relying on declaration order. For a `DiscriminatedUnion`, bind a required literal tag to one compiled variant. Verify missing, unknown and duplicated tags and descendant paths. Compare TypeScript narrowing and any supported OpenAPI descriptions.

Accept a bounded JSON tree for `JsonValue` and require an object root for `JsonObject`. Specify exact number handling and the representation of JSON null versus a nullable source field. Enforce depth, token and expanded visit limits. Keep recursive user-defined schemas outside this phase.

## 30C — Installed evidence

Use independent fixtures for dynamic key order, malformed documents, ambiguous branches and output ownership. Check Python and Node inference, direct and loaded schemas and multi-batch Arrow producers. Keep explicit physical Arrow map and union declarations intact. Reject any mapping that would discard branch identity or precision. Follow the [nested contract](../CONTRACT.md#future-nested-model-extensions).

**Primary workload.** 1M messages with variable fan-out. Compare explicit models and tagged dispatch at fixed logical visits. Follow the [performance policy](../PERFORMANCE.md#primary-workloads-for-remaining-phases).
