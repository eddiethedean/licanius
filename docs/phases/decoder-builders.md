---
tags:
  - Planned work
search:
  boost: 0.25
---

# Future phase — collection builders for custom decoders

**Unscheduled proposal.** This [planned follow-up](../../ROADMAP.md#reader-api-follow-ups) has no release number or implementation approval. Revisit it after the [custom decoder interface](custom-decoders.md#custom-decoders-in-readers) and [immutable decode context](custom-decoders.md#decode-context-and-standalone-calls) have been evaluated with real decoders. The reader-first API and simple decoders can ship independently.

**User story.** A decoder author parsing a batch of packets wants each nested decoder to receive only the capacity left after earlier packets, without maintaining separate counters for every level.

Before scheduling, compare a decoder using ordinary Python collections and explicit cumulative checks with the same decoder using builders. Confirm that the added API simplifies real nested parsers, define the supported Python values and byte charges, and measure the cost of snapshots and verification. The design choices below are candidates for that review.

## Nested collection builders

**Agreed direction.** Collection builders own the output and use `DecodeBudget` to account for siblings. The decoder still receives only an immutable `DecodeContext`. A scalar decoder can keep using `context.check_size()` without creating a builder.

Start with `context.list()` or `context.dict()`. Delegate to an existing decoder with `decode` or open a nested container with `with`. Call `finish()` once on the root to get an ordinary Python collection.

```python
import licanius as lc

class PacketBatchDecoder:
    def decode(
        self, source: str, /, *, context: lc.DecodeContext = lc.DecodeContext()
    ) -> dict[str, object]:
        batch = context.dict()
        batch.add("version", 1)
        header = HexDecoder()
        with batch.list("packets") as packets:
            for token in source.split(","):
                name, separator, encoded = token.partition(":")
                if not separator:
                    raise lc.DecodeError()
                with packets.dict() as packet:
                    packet.add("name", name)
                    packet.decode("header", header, encoded)
        return batch.finish()

context = lc.DecodeContext(max_depth=3, max_items=8)
decoded = PacketBatchDecoder().decode("alpha:CAFE,beta:BABE", context=context)
assert decoded == {
    "version": 1,
    "packets": [
        {"name": "alpha", "header": b"\xca\xfe"},
        {"name": "beta", "header": b"\xba\xbe"},
    ],
}
```

The example reuses [`HexDecoder`](custom-decoders.md#custom-decoders-in-readers). For reader use, wrap `PacketBatchDecoder()` with `lc.decoder(..., source=str, max_input_bytes=...)`. Bound the input to this simple parser because splitting the string allocates Python temporaries outside the builder's accounting.

| Operation | List builder | Dictionary builder |
|---|---|---|
| Add an existing value, including `None` | `items.append(value)` | `fields.add(key, value)` |
| Decode one value | `items.decode(decoder, source)` | `fields.decode(key, decoder, source)` |
| Open a nested list | `with items.list() as child:` | `with fields.list(key) as child:` |
| Open a nested dictionary | `with items.dict() as child:` | `with fields.dict(key) as child:` |
| Inspect committed usage | `items.budget.items_used` | `fields.budget.bytes_used` |
| Finish a root | `items.finish()` returns a list | `fields.finish()` returns a dict |

### Writing values to builders

**Agreed direction.** Use `items.append(value)` for lists and `fields.add(key, value)` for dictionaries. Give each operation one spelling. Both preserve insertion order and return `None`. See the [return value of `decode`](#returning-a-decoded-value).

- **Lists** accept repeated values. Every `append` adds exactly one element and charges its slot, even for `None` or a repeated value. Passing a list appends one nested list.
- **Dictionaries** accept each exact string key once across `add`, `decode`, `list` and `dict`. Ordinary `fields[key] = value` suggests replacement, which would hide duplicates. Reject a repeated key with `DecodeError` before invoking a delegated decoder or opening a child. An earlier `None` still occupies the key. Distinct keys that resolve to one model field follow the model's alias checks.
- **Existing values** are evaluated by Python before the builder receives them. Use `fields.decode(key, decoder, source)` when the builder must check the key and remaining capacity before the decoder runs. The same timing applies to `items.decode(decoder, source)`.

During construction, expose [limited inspection](#inspecting-builders) and read-only budget counters. Leave assignment, deletion, bulk updates and replacement to the ordinary collection returned by `finish()`. Keep the default result annotations `list[object]` and `dict[str, object]`, with [optional typed construction](#typed-collection-builders). Child scopes have no `finish()`. Static checks cover key and decoder input types. Check duplicates at runtime.

**Inline or delegated nesting.** Inline scopes suit a parser that already knows the structure. Use `decode` when a reusable decoder owns the child grammar. A delegated decoder can create its own root builder using the supplied context. Either route must produce the same plain values and charges for the same subtree.

```python
items = lc.DecodeContext(max_depth=2, max_items=6).list()
with items.list() as pair:
    pair.append(1)
    pair.append(2)
with items.dict() as point:
    point.add("x", 3)
    point.add("y", 4)
assert items.budget.items_used == 6
assert items.finish() == [[1, 2], {"x": 3, "y": 4}]
```

### Inspecting builders

**Agreed direction.** Let decoder authors check how many entries are complete and whether a dictionary already contains an exact key. Keep partially constructed values private.

| Operation | List builder | Dictionary builder |
|---|---|---|
| `len(builder)` | Committed elements, including repeats | Committed keys, including entries whose value is `None` |
| `if builder:` | True when at least one element is committed | True when at least one key is committed |
| `x in builder` | Unsupported | Exact string key lookup |
| Indexing, `get()`, iteration and collection views | Available on the finished list where applicable | Available on the finished dictionary |

```python
import licanius as lc

record = lc.DecodeContext(max_items=5, max_depth=2).dict()
record.add("note", None)
assert "note" in record

with record.list("tags") as tags:
    assert not tags
    tags.append("red")
    tags.append("red")
    tag_count = len(tags)
    assert len(record) == 1 and "tags" not in record

assert len(record) == 2 and "tags" in record
assert record.budget.items_used == 4
record.add("tag_count", tag_count)
assert record.finish() == {"note": None, "tags": ["red", "red"], "tag_count": 2}
```

**Visibility.** Count immediate entries only. `builder.budget.items_used` also counts committed descendants. During an inline child scope the parent permits inspection of earlier entries. Its length, membership and committed counters change together on successful child exit. Parent writes remain blocked. A committed empty child counts as one entry. After child exit, failure or root completion, length, truth and membership checks on the closed builder raise a lifecycle error. The finished value can be inspected directly.

**Key lookup.** Check the exact stored spelling before model alias resolution. Reject non-string probes with `TypeError` before invoking user hash or equality methods. Presence checks neither reserve a key nor suppress duplicate errors. An attempted duplicate write still raises `DecodeError`. List membership would scan potentially nested values and invoke equality, so leave it out. No inspection consumes budget or runs a decoder.

**Earlier values.** Keep a local variable for a discriminator, count or flag needed later in the same parse. Exposing a nested list through a read-only dictionary would still allow mutation of that list, bypassing the builder's checks. Omit lookup of previously stored values, including scalar-only lookup, so callers can rely on the same interface for every field type.

### Returning a decoded value

**Agreed direction.** Both builder `decode` methods return the child decoder's result after the entry has been successfully committed. A decoder author can branch on a value immediately without looking it up, decoding twice or supplying a child context manually. A call that ignores the result still inserts the entry.

```python
record = lc.DecodeContext().dict()
version = record.decode("version", HexDecoder(), "02")
if version == b"\x02":
    record.add("extended", True)
assert record.finish() == {"version": b"\x02", "extended": True}
```

| Operation | Return type |
|---|---|
| `items.decode(decoder, source)` with `Decoder[S, T]` | `T` |
| `fields.decode(key, decoder, source)` with `Decoder[S, T]` | `T` |
| `items.append(value)` and `fields.add(key, value)` | `None` |

**Ownership.** Return the original result from the decoder. The builder retains its own checked snapshot, following the same [admission rules](#decodebudget-and-sibling-accounting) as `append` and `add`. Share supported immutable scalars. Recursively copy supported mutable lists and dictionaries into builder-owned storage, including nested containers. Reject cycles and unsupported objects. Avoid arbitrary copy hooks and a second copy just for the return. The caller receives the same guarantees about sharing with the decoder as for a direct call. A decoder that reuses a list can still change the caller's reference later.

For example, suppose a decoder returns `{"tags": ["red"]}`. Mutating the returned list changes the caller's value while the builder keeps the original tags.

```python
def collect_labels(decoder: lc.Decoder[str, dict[str, list[str]]]) -> list[object]:
    items = lc.DecodeContext().list()
    labels = items.decode(decoder, "red")
    labels["tags"].append("local")
    assert labels["tags"] == ["red", "local"]
    return items.finish()  # [{"tags": ["red"]}]
```

**Timing and limits.** Check the slot and key before dispatch. Call the decoder once. Check and snapshot its result within the remaining limits, then commit the entry and its charges together before returning. Charge the logical subtree once and reserve builder storage before allocation. The original and snapshot can coexist in memory. Retaining the original extends its lifetime outside the builder's accounting. No general access to the stored copy is exposed.

A decoded `None` commits a real null entry and returns `None`. Failure raises, leaves no new entry and invalidates the build. The returned value precedes model validation, coercion and projection. A later failure can invalidate the whole result even if an earlier call returned successfully. Keep earlier local values separate from any published output.

### Typed collection builders

**Agreed direction.** Supply one optional type when opening a collection. For lists it describes each element. For dictionaries it describes every value, with string keys implicit. A mixed record needs no type argument. Keep the same call syntax for root and nested builders.

| Construction | Inferred `finish()` result |
|---|---|
| `context.list()` | `list[object]` |
| `context.dict()` | `dict[str, object]` |
| `context.list(bytes)` | `list[bytes]` |
| `context.dict(int)` | `dict[str, int]` |
| `context.list(int, nullable=True)` | `list[int \| None]` |
| `context.list(dict[str, int])` | `list[dict[str, int]]` |
| `context.dict(list[str])` | `dict[str, list[str]]` |

```python
context = lc.DecodeContext()
headers = context.list(bytes)
headers.append(b"AA")
header = headers.decode(HexDecoder(), "CAFE")  # bytes
packet_headers = headers.finish()               # list[bytes]

rows = context.list(dict[str, int])
with rows.dict() as row:
    row.add("sent", 3)
    row.add("received", 2)
totals = rows.finish()  # list[dict[str, int]]
```

**Declare the type once.** When the parent specifies the nested shape, derive the child type in `with rows.dict()` or `with fields.list(key)`. Reject a conflicting child kind. When the parent is mixed, a child may supply its own type. That hint applies only within the child scope. Keep `finish()` exclusive to roots.

```python
record = context.dict()
record.add("id", 7)
with record.list("tags", str) as tags:
    tags.append("priority")
with record.dict("counts", int) as counts:
    counts.add("sent", 3)
payload = record.finish()  # dict[str, object]
```

A mixed builder stays mixed after the first write, even when all subsequent values have the same type. Empty typed collections keep the declared type. Avoid inferring a different type from each branch, a runtime first value or arbitrary string keys. A mixed dictionary has no inferred per-key schema.

**Decoder results.** Check the source against the decoder's input and its result against the collection element or value type. On a mixed builder preserve the decoder's declared return type. On a typed builder infer the declared collection type for each write, preserving `T` from a `Decoder[S, T]` even when the collection permits `T | None`. A nullable decoder requires a compatible builder. Returning the original result and storing its checked snapshot works the same in either mode.

**Nulls.** With a type argument, `nullable=True` allows `None` in that collection's immediate entries. It never propagates into descendants. For example, `context.list(list[int], nullable=True)` permits a missing row represented by `None` and requires integers inside each present row. Keep `nullable` optional and reject it on a mixed collection, which already accepts nulls. Use a keyword because the direct `context.list(int | None)` form failed to infer reliably with the tested `type[T]` signatures.

**Runtime contract.** Start with supported exact Python scalar types and recursively supported `list[T]` and `dict[str, T]`. Validate declarations before building. Reject unsupported type expressions and non-string key declarations. Check each entry during normal admission before committing it, including decoder results and externally supplied containers. Treat a decoder author writing an incompatible Python type as a `TypeError` that invalidates the build. Keep malformed source syntax on the `DecodeError` path. Keep construction strict even when a reader enables conversion. See the [boundary between builders and models](#builder-types-and-model-rules).

**Typing boundary.** Use internal overloads for the mixed, typed and nullable factories and for the child scopes. Keep mutable builders invariant. Check these signatures with both mypy and Pyright without plugins. Ordinary Python numeric subtyping can admit `bool` for `int` or `int` for `float`, and a typed builder may infer the wider numeric result type. Exact runtime checks still apply. Keep the first version free of public type wrappers, casts, literal-key inference and required builder annotations.

### Builder types and model rules

**Agreed direction.** Use ordinary Python types to describe what a decoder produces. Put Licanius types and constraints on the validation model. The same decoder can then serve models with different widths, ranges and adapter requirements. Standalone decoding checks the representation and resource limits. To apply model rules to a standalone result, pass it to a compatible reader.

| Layer | Example | Failure |
|---|---|---|
| Decoder | Read unsigned little-endian integers from pairs of bytes. | An incomplete pair raises `DecodeError`. The reader reports one `decode_error` on the encoded field. |
| Builder | `context.list(int)` accepts any exact Python integer within resource limits. | Appending a string or Boolean violates the decoder's declared output type and raises `TypeError`. |
| Model | `list[Annotated[lc.UInt8, lc.Gt(0)]]` requires each item to be in 1–255. | Report the failing item indices and preserve independent findings under the shared diagnostic cap. |

```python
from typing import Annotated
import licanius as lc

class WordDecoder:
    def decode(
        self, source: bytes, /, *, context: lc.DecodeContext = lc.DecodeContext()
    ) -> list[int]:
        if len(source) % 2:
            raise lc.DecodeError()
        words = context.list(int)
        for i in range(0, len(source), 2):
            words.append(int.from_bytes(source[i:i + 2], "little"))
        return words.finish()

class RawReadings(lc.ValidationModel):
    samples: list[lc.UInt16]

class DisplayReadings(lc.ValidationModel):
    samples: list[Annotated[lc.UInt8, lc.Gt(0)]]

payload = bytes.fromhex("00 00 2c 01")
decoder = WordDecoder()
assert decoder.decode(payload) == [0, 300]
reader = lc.records.read_one({"samples": payload}, formats={"samples": lc.decoder(decoder, source=bytes)})
assert reader.validate(RawReadings).valid
report = reader.validate(DisplayReadings)
assert report.error_count == 2
```

The display model rejects zero at `samples[0]` and the out-of-range value at `samples[1]`. Both are well-formed source words. Rejecting either during decoding would lose the distinction between malformed data and a model violation. A fixed bit width required to parse the source belongs to the decoder. The permitted range of the resulting values belongs to the model.

**What builders accept.** Apply the same type checks at every root and child factory, including inside parameterized collections. Keep `nullable=True` for representing a Python `None`. The model independently decides whether a null is valid. A decoder that preserves numeric text can build `list[str]` and leave integer conversion to `coerce=True`. That option cannot repair a string written into `context.list(int)`.

**Unsupported declarations.** Reject Licanius declaration classes and instances, adapter-specific types, `.where(...)` expressions, model classes and `Annotated` metadata when opening a builder, even for empty output. Raise a targeted `TypeError` with the declaration location and guidance such as `Use context.list(int) and declare lc.UInt8 on the model field`. Never silently unwrap a width, discard metadata or run constraints on insertion. A plain class can satisfy a `type[T]` signature while implying the wrong Python result type. Enforce the supported declaration set at runtime even if static checking succeeds.

### Python values in builders

**Proposal for review.** Use the same set of Python values for typed writes, mixed writes and results returned to `lc.decoder(...)`. A type argument narrows the allowed values. Omitting it allows different supported values in each position, including nulls. A mixed result's static `object` annotation gives no permission to store arbitrary objects.

| Builder declaration | Accepted Python values | Checks left to the model |
|---|---|---|
| `bool`, `int`, `float` | Exact built-ins. Keep large integers, signed zero and non-finite floats. | Width, signedness, finiteness and constraints. |
| `str`, `bytes` | Exact text and immutable bytes. No implicit encoding or decoding. | Unicode validity, length and content. |
| `decimal.Decimal` | Preserve sign, coefficient, exponent and special values without rounding or float conversion. | Finiteness, precision and exact scale. |
| `datetime.date`, `datetime.timedelta` | Exact date or duration. A datetime cannot fill a date slot. | Tick units, alignment and storage range. |
| `datetime.time`, `datetime.datetime` | Require `tzinfo is None` for time. For datetime also allow `tzinfo is datetime.timezone.utc`. Preserve `fold`. | Required zone, allowed fold, alignment and range. |
| `list[T]`, `dict[str, T]` | Exact lists and dictionaries with exact string keys. Check recursively and snapshot mutable containers. | List sizes, record fields, aliases and nested rules. |
| `nullable=True` | Also allow `None` at this level. | Whether a null is valid at the corresponding path. |

```python
from decimal import Decimal

prices = context.list(dict[str, Decimal])
with prices.dict() as row:
    row.add("unit", Decimal("1.230"))
result = prices.finish()  # list[dict[str, Decimal]]
```

The result retains three decimal places. A field requiring scale three can accept it. A field requiring scale two reports the mismatch at the item’s `unit` field. The decoder never needs the model's scale.

**Bounded admission.** Require exact classes at every level. Check timezone identity without calling user code. Reject unsupported zones, subclasses (including `IntEnum`), custom objects, tuples, sets, arbitrary mappings, iterators, `bytearray` and `memoryview`. The decoder can explicitly produce a supported value before writing. Reject bare containers, `Any`, `object`, `NoneType` and union expressions as type arguments. Omit the argument for mixed values. An unsupported declaration or write raises `TypeError`. A malformed source remains the decoder's responsibility.

Account for integer magnitude, decimal coefficient or NaN payload, text and keys before committing. Count a surrogate as three bytes for logical sizing only, preserving the original string for Unicode diagnostics. Avoid allocating encoded copies, digit tuples or expanded powers to measure values. Require evidence of bounded measurement for each representation before enabling it, especially `Decimal`. Apply the same limits to externally supplied trees and mixed builders.

### Shared Python representation checks

**Proposal for review.** Share a private description of exact scalar kinds, nulls and collection shapes at Python boundaries. Reuse exact type tests, safe size calculations and bounded traversal where the rules match. Keep the original Python value and the requested declaration separate. For example, `2**63` is an exact `int`. A builder can store it within budget, a plain `int` setting rejects it under Int64, and a model can accept it as `lc.UInt64`.

| Consumer | Decisions it owns |
|---|---|
| Builder and decoder wrapper | Supported output types, strict writes, snapshots and decoded limits. |
| `BaseSettings` | Option domains, optional annotations, frozen collections, concrete class references, explicit dictionary conversion and settings checks. If [application settings](application-settings.md) add custom object fields, a `Decimal` setting follows the ordinary class rule unless an explicit settings check adds restrictions. |
| `ValidationModel` | Logical types, adapter representations, conversion, constraints, projection and indexed diagnostics. |

Keep each declaration parser and error policy local. Share [native scalar checks](../READERS.md#sharing-scalar-checks-with-the-engine) for settings and models where their domains match. Preserve direct checks for simple settings and native JSON and Arrow execution. Use common conformance cases across Python and Rust. Avoid a public registry, a new annotation syntax, a second tree of wrapped values or a per-cell Python callback.

## DecodeBudget and sibling accounting

**Proposal for review.** Each builder owns a local `DecodeBudget`. Expose `bytes_used` and `items_used` as read-only properties through `builder.budget`. Keep counter updates, reservations and child-context derivation private. The earlier `context.budget(list)`, `budget.add` and `budget.decode` sketches are superseded. Users should never need to repeat a key or manually charge an entry.

1. **Open.** Check one level of depth and the container byte charge, even for an empty result. A root has no parent slot. Every list element or key-value pair costs one item, including nulls. A mapping key also costs bytes. Check arithmetic and the next slot's structural costs before growing storage or invoking a decoder.
2. **Enter a child.** Provisionally hold the slot and key charge. Derive the child limits from the parent after all committed siblings and this pending slot. Pass one less level of depth, leaving zero depth available for a scalar. An inline child checks its own container charge. A delegated decoder receives its reduced context once. While a child is active, reject parent writes, reentry and premature finishing.
3. **Commit.** On normal scope exit attach the child and its measured totals in one operation. Count the pending slot once and the child's contents once. Transfer owned inline collections without recursively measuring each completed subtree again. For `append`, `add` and externally returned values, check the actual result independently, including cycles, depth and item limits. Snapshot externally supplied mutable containers within limits. Never add a delegated decoder's private counters to the measurement of its result. Unused capacity remains available to later siblings.
4. **Abort.** On a failed entry or an exception escaping a child scope, release pending charges and propagate the original failure. Invalidate the enclosing build so catching an exception cannot turn a prefix into a successful result. Reject further writes or `finish()` on that build. Keep existing distinctions between malformed input, resource failures and programming errors. A builder creates no independent diagnostic report.
5. **Finish.** Only an open root with no active child can finish. Transfer the completed plain list or dict once. Reject a second finish, use of a closed child or reuse across concurrent calls. Discard unfinished state on abandonment. Keep independent verification of the complete decoded value at the reader or standalone wrapper boundary.

**Worked example.** The batch above has depth three. The root owns two entries (`version` and `packets`). Each packet uses one list position and two fields. With eight items, both headers decode. With seven items, the second header has no slot and its decoder never runs. With depth two, the first packet dictionary cannot open. Siblings reuse the same depth while their bytes and item counts accumulate.

**Resource boundary.** A builder measures one logical output. The enclosing reader retains aggregate workspace, normalized output limits and diagnostic ownership. A new root always starts independent local counts. Do not pool budgets across rows or share live builders. Measure temporary storage and repeated verification of delegated values. Publish deterministic charges for containers, entries, keys and scalars before adoption. Arbitrary Python allocations, recursion and CPU time remain outside these guarantees.

## Proposed acceptance checks

For [collection builders](#nested-collection-builders) and [sibling accounting](#decodebudget-and-sibling-accounting), compare inline and delegated children against hand-counted trees. Cover list and dict roots, all four parent-child combinations, empty containers, nulls, keys, repeated references, cycles and mutation of caller-owned inputs. Check the packet batch at eight and seven items and at depths three and two. Assert exact callback counts and no double charging. Exercise duplicate keys before dispatch, byte boundaries, checked arithmetic, pending-slot rollback, parent writes during a child scope, retained child handles, double finish and attempted recovery of a failed prefix. Verify wrapper checks, result types, decoder input typing and read-only counters. Publish the byte schedule and measure traversal and storage costs before adoption.

For [builder writes](#writing-values-to-builders), check that appending the same value twice retains both positions and charges each one. Appending a list creates one nested entry. Exercise repeated dictionary keys across every pair of write methods, including a first value of `None`. Verify a duplicate raises `DecodeError` before a delegated decoder runs and invalidates the build. Keep distinct aliases for model validation. Check that mypy and Pyright reject non-string keys, list `add` and builder item assignment. Confirm the finished collections support ordinary Python mutation.

For [builder inspection](#inspecting-builders), compare direct length with recursive item counts before, during and after a child scope. Include empty children, repeated elements, null-valued keys, exact alias spellings and failed children. Check truth, non-string probes, closed handles, unchanged accounting and duplicate rejection after a presence check. Verify no decoder or user equality hook runs during inspection. Type-check accepted inspection and rejected list membership, indexing, `get` and iteration on the builders.

For the [builder return value](#returning-a-decoded-value), check both builders with ignored results, scalar branching, nulls, nested lists and dictionaries. Verify the child runs once, the returned object is its original result and the stored snapshot stays independent after caller mutation, decoder reuse and mutation of finished output. Cover cycles, unsupported leaves, budget failure during snapshot, duplicate keys before dispatch and a later invalid entry. Compare charges with an equivalent `add` or `append`, verify no copy hooks run and measure peak memory with retained results. Check that mypy and Pyright infer the declared decoder output, including optional and nested types.

For [typed builders](#typed-collection-builders), check strict mypy and Pyright inference on empty, mixed, homogeneous and nullable roots, all four parent-child combinations and locally typed children of mixed parents. Check decoder source and result mismatches, nullable and non-null return inference, incompatible writes, non-string dictionary keys, wrong child kinds and child `finish()`. Exercise untyped callers, numeric subtype gaps, invalid type expressions, nested mutation and admission failures before commit. Compare ownership, charges and projected output with equivalent mixed builders.

For the [builder and model boundary](#builder-types-and-model-rules), reuse the word decoder with both models. Check one malformed field for an odd-length payload and two indexed model findings for `[0, 300]` under the display model, including caps zero and one. Compare the reports with equivalent native records and verify no partially normalized result. Require an incompatible write to raise even with `coerce=True`. Verify that a text builder can preserve input for explicit downstream conversion. Reject Licanius classes, instances, adapter types, constrained declarations and nested `Annotated` metadata before the first write, including empty collections. Confirm no builder creates a model plan.

For the proposed [builder value set](#python-values-in-builders) and [shared representation checks](#shared-python-representation-checks), compare typed, mixed, nested and direct decoder results. Cover Boolean and integer confusion, `2**63`, non-finite numbers, surrogate text, decimal scale and special values, date versus datetime, fold, naive and UTC timestamps and hostile timezone callbacks. Check oversized integer magnitudes, decimal coefficients and NaN payloads at exact and insufficient budgets without unbounded temporary copies. Verify unsupported iterators remain untouched. Compare model findings with native records and separately test settings domains, frozen snapshots and custom class references. Verify no new optional imports or Python callbacks on native data paths.
