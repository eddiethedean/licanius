# Validate Python records

Use `lc.records.read_one(row).validate` for one record or `lc.records.read(rows).validate` for a list or finite iterable. You do not need PyArrow, a model object for each row, or a list conversion for an iterator.

```python
import licanius as lc
from typing import Annotated
from licanius import Ge, UInt64, ValidationModel

class Event(ValidationModel):
    id: Annotated[UInt64, Ge(1)]
    active: bool

schema = Event.compile()
assert lc.records.read_one({"id": 1, "active": True}).validate(schema).valid
records = iter([{"id": 1, "active": True}, {"id": 0, "active": False}])
report = lc.records.read(records).validate(schema)
assert report.rows_examined == 2
assert report.error_count == 1
assert report.errors[0].code == "lower_bound"
```

## Nested records

Nested object fields accept exact built-in dictionaries. Declared lists accept exact built-in lists. Licanius visits declared object fields in schema order and list items in index order. A missing, null, or wrong-shaped container stops traversal below that container. A list length failure is reported before any item failures.

Cycle detection runs when entering a declared dictionary or list. Reentering the same object on the current path raises `UnsupportedInputError` even at `max_errors=0`. A self-referencing list checked against `list[list[int]]` raises when validation enters the inner list. Against `list[int]` it produces a `type_mismatch` at item zero. Shared containers without a cycle are checked at each occurrence.

A nested issue's `path` contains Python field names and zero-based list indices, even when a field has an alias. For example, `("line_items", 1, "quantity")` renders as `line_items[1].quantity`. When summaries are enabled, declared descendant issues are grouped by their top-level field. Extra keys and invalid keys are grouped under `None` by code at every depth.

Use [nested model or TypedDict declarations](SCHEMAS.md#nested-models-and-lists) for reusable object shapes. Report-only calls preserve the original dictionaries and lists. [Normalize nested records](COERCION.md#output-and-memory) when you need converted values.

Reuse a predicate-enabled schema with `lc.records.read_one(row).validate`, `lc.records.read(rows).validate`, or `lc.records.read(rows).normalize`. A row or item predicate finding precedes findings for its scope’s fields. [Typed predicates](PREDICATES.md)

## JSON embedded in a field

Some sources store a nested value as a JSON string inside a record. Pass `lc.json.JsonFormat()` in `formats` to decode that field before validation. The base installation supports embedded JSON. Install the [JSON extra](INSTALL.md#raw-json) for standalone documents read with `lc.json.read()`. Key `formats` by Python field name. Embedded payloads use the [JSON parser limits](JSON.md#framing-and-resource-limits) and count temporary decoded values against the reader’s workspace budget. `summarize=True` is unsupported on a call with an embedded format.

```python
import licanius as lc


class Item(lc.ValidationModel):
    sku: str
    quantity: int


class Order(lc.ValidationModel):
    order_id: int
    items: list[Item]


rows = [{"order_id": 1, "items": '[{"sku": "bolt", "quantity": 2}]'}]
reader = lc.records.read(rows, formats={"items": lc.json.JsonFormat()})
report, normalized = reader.normalize(Order)
assert report.valid
assert normalized == [{"order_id": 1, "items": [{"sku": "bolt", "quantity": 2}]}]
```

## Shape and ordering

Only exact built-in dictionaries with exact built-in `str` keys are accepted as records. Every declared key is required, including nullable keys. Extra keys are errors by default. Set `extra="ignore"` on the model to skip them. Declared keys can arrive in any order. Non-dictionaries in an iterable are reported as malformed rows. Top-level dictionaries, strings, bytes (including their subclasses) and non-iterables are rejected as row collections. Use an iterable of records rather than a mapping or text object.

Within each object, declared fields are checked in schema order and unexpected keys follow in dictionary insertion order. A malformed row gets one `invalid_row` issue. A missing key, an invalid key, or an extra key has its own issue. A failing scalar gets at most one primary code. [See the complete diagnostic reference](../API.md#diagnostic-codes).

A finite iterator is consumed one item at a time; Licanius leaves the caller's iterator open. Normalization builds fresh output containers, and naming or projection can require temporary dictionaries during validation. Keep the input unchanged during the call. If `max_rows` is set, at most that many records are validated; a generic iterable can yield one extra item to distinguish exhaustion from excess. That extra item is not validated, and excess raises `LimitExceededError` without a partial report. Exact lists can be checked by length first. No limit bounds time spent inside a producer pull.

On the main thread of the main interpreter, Licanius checks for Python signals between groups of records. Flat scans also check before building the final report. Nested scans can build the report before Python handles a signal pending at the end of the scan. A producer pull or the current record must finish before the next check. `KeyboardInterrupt` exits without returning a partial report or normalized output. A scan on a worker thread can finish before the main thread handles a pending signal.

Text and binary fields require exact `str` and `bytes` values. Python strings containing surrogate code points yield `invalid_unicode`. The two Arrow offset widths share the same Python-record rules. [Text and binary constraints](SCHEMAS.md#text-binary-and-membership)

Strict mode is the default. Use [optional coercion](COERCION.md) when existing dictionaries contain numeric or boolean text, including already-decoded JSON or CSV rows. For raw CSV, use the [native reader](CSV_RECORDS.md). For a raw UTF-8 array, see [flat JSON](JSON.md).

Use `summarize=True` for strict validation, coercibility checks, and normalization on calls without an embedded decoder. See [grouped failure counts and examples](RESOURCES.md#exact-failure-summaries).
