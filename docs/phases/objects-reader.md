---
tags:
  - Planned work
search:
  boost: 0.25
---

# Future phase — objects reader

**Unscheduled proposal.** Part of the [reader API follow-ups](../../ROADMAP.md#reader-api-follow-ups). Version, implementation and release approval are pending.

**Goal.** Validate dataclass, attrs and `NamedTuple` instances by their declared fields, without converting each to a dict and without running user code during the scan.

**0.13 baseline.** `lc.records.read` reads exact dicts. `dataclasses.asdict()` deep-copies every value and runs per row in Python.

```python
from dataclasses import dataclass
import licanius as lc

@dataclass
class OrderRow:
    order_id: int
    quantity: int

class Order(lc.ValidationModel):
    order_id: int
    quantity: lc.Field = lc.Int64().where(lc.Gt(0))

report = lc.records.read_objects([OrderRow(1, 2), OrderRow(2, 0)]).validate(Order)
assert [(e.row, e.field, e.code) for e in report.errors] == [(1, "quantity", "lower_bound")]
```

## API

Apply [14E](0.14.md#installed-acceptance-matrix) to `licanius.records`. Verify `read_objects()` through both `import licanius.records as reader` and the facade with the required dependencies installed.

| Call | Behavior |
|---|---|
| `lc.records.read_objects(items, *, max_rows=None, formats=None)` | `items` is a list or tuple (reusable) or any iterable (one pass). Returns an `ObjectsReader[ObjectsSettings]`. |
| `validate`, `normalize`, `check_support`, `estimate_workspace` | The [common interface](../READERS.md#common-interface). `normalize` returns a fresh list of dicts. It never constructs instances of the source class. |
| `licanius_api.records` and `licanius.records` | Proposed public exports are `read_objects`, `ObjectsReader` and `ObjectsSettings`. Use the existing native records provider and its cell decoders. |

## Which attributes are read

- Supported source classes: standard dataclasses, attrs classes and `typing.NamedTuple`. The declared field list comes from `dataclasses.fields()`, `attrs.fields()` or `_fields`. Properties, methods, class attributes and `__getattr__` are never consulted.
- Read values from instance storage only: the instance `__dict__` or slot member descriptors, and tuple positions for `NamedTuple`. These are native lookups that run no Python code. A field that is declared but not set on the instance, for example after `del`, is missing.
- Build each class's field map once per pass and resolve it against the model with the [shared alias rules](../READERS.md#aliases-across-readers). Report those name findings once at schema scope with `row=None`, as the [columns reader](columns-reader.md#api) does. Keep at most a fixed number of distinct classes per pass and raise `LimitExceededError` above it.
- A source field the model does not declare follows the model's `extra` policy. With `extra="forbid"` it is one schema-scope `extra_field` per class.
- An item of any other type, including a plain object and a dict, gives `invalid_row`. Use `lc.records.read` for dicts.
- `row` is the zero-based position in `items`.

Nested values follow the records domains. A nested model field needs a dict or, recursively, a supported object. A pydantic model, msgspec Struct or custom `__slots__` class without field metadata is out of scope.

## Testing and gates

- **Parity.** For every records fixture, build equivalent dataclass, slotted dataclass, attrs and `NamedTuple` rows. Require identical reports and output, except for the class-level name findings.
- **No user code.** Instrument properties, `__getattr__`, `__getattribute__` and descriptors on source classes and require zero calls. Include frozen, slotted, inherited and `InitVar` fields, `field(init=False)` and deleted attributes.
- **Mixed classes.** Several classes in one source, the class limit at and one over, and a class that changes between passes.
- **Performance.** 1M dataclass instances against `lc.records.read` on `asdict()` output and on hand-built dicts.

Gates: O1 attribute rules and no user code, O2 parity, O3 lifecycle and output, O4 distribution in the records wheel, O5 performance, plus [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase).
