---
tags:
  - Planned work
search:
  boost: 0.25
---

# Future phase — custom decoders

**Unscheduled proposal.** Part of the [reader API follow-ups](../../ROADMAP.md#reader-api-follow-ups). Version, implementation and release approval are pending.

Define the shared context for [standalone decoders](standalone-formats.md) and evaluate explicit integration with the [reader binding](../READERS.md#reader-format-binding). Use ordinary Python results. Neither application settings nor collection builders are prerequisites.

## Custom decoders in readers

**Agreed direction.** Accept an explicit `lc.decoder(...)` wrapper in reader `formats`. It adapts a trusted structural `Decoder` to a field. No subclass, plugin registration, report builder or native callback API is required. The proposed first integration uses a Python preparation step for `record` and `records` on the calling thread. Keep Python callbacks outside [native worker scans](../../ROADMAP.md#explicitly-deferred--research-queue). This exploration adds no implementation requirement to 0.13.

**Reader integration.** A standalone protocol describes a call signature. It cannot establish that an implementation obeys limits, preserves raw tokens or attaches diagnostics to the right input path. For example, an ordinary JSON parser might collapse duplicate keys before the reader can reject them. Keep the prepared decoder binding separate.

| Caller | What it requires |
|---|---|
| Standalone helper | The matching `Encoder` or `Decoder` signature, including its keyword options. No registration or subclassing. |
| Custom reader using an existing adapter | The adapter's source contract and `open_source()`. Reuse its prepared format. |
| `formats=` and model `.format()` | A supported adapter description with a binding for the model, source representation, budgets and diagnostics. Encoding is optional. |

Reject a bare standalone object supplied as a field format before automatic acquisition. Never discover reader compatibility by calling `decode()`, checking a method name or running an `isinstance` check against a runtime protocol. A recognized format with an unsupported target layout follows normal [preparation rules](../CONTRACT.md#reader-first-python-api-013). Keep the binding private. The [custom decoder wrapper](#custom-decoders-in-readers) gives users a way to request a supported binding explicitly.

```python
from binascii import unhexlify
from typing import Annotated
import licanius as lc

class HexDecoder:
    def decode(
        self, source: str, /, *, context: lc.DecodeContext = lc.DecodeContext()
    ) -> bytes:
        if len(source) % 2:
            raise lc.DecodeError()
        context.check_size(len(source) // 2)
        try:
            return unhexlify(source)
        except ValueError:
            raise lc.DecodeError() from None

class Packet(lc.ValidationModel):
    header: Annotated[bytes, lc.ExactLength(2)]

header_format = lc.decoder(
    HexDecoder(), source=str, max_input_bytes=64, max_decoded_bytes=32
)
reader = lc.records.read_one({"header": "CAFE"}, formats={"header": header_format})
report, packet = reader.normalize(Packet)
assert report.valid and packet == {"header": bytes.fromhex("CAFE")}
```

**Declaration.** The wrapper declares the exact input type (`str` or `bytes`) and finite per-value ceilings. Give the limits finite defaults. Tie `source: type[SourceT]` to `Decoder[SourceT, ResultT]` using a type variable constrained to `str` and `bytes`. A type checker can reject `source=bytes` for `HexDecoder` or a missing `context` keyword. Users never specify the type variables. A string field path still requires runtime validation against the target model. Use existing Python paths and format override rules. Keep the decoder on the reader, outside model defaults, compiled snapshots and portable artifacts. Require deterministic, reusable implementations. Any retained state and thread safety across independent readers belong to the author.

**Execution.**

1. Resolve paths, option types, source support and known workspace requirements before automatic acquisition. Never run a sample decode to determine support or estimate memory. A well-formed wrapper on an unsupported route returns the usual unsupported result before a pass. Invalid declarations raise.
2. Once per record, resolve aliases and field presence before calling the decoder. Skip missing, ambiguous, forbidden, excluded and ignored fields. Apply ordinary nullability to source nulls. Wrong source types produce a type finding without a callback. Visit eligible values once in logical field and list order, even if several rules reference the field. Call outside reader locks and native worker loops.
3. Enforce `max_input_bytes` in octets or UTF-8 bytes before dispatch, without allocating an unbounded encoded copy. Pass the [effective limits](#decode-context-and-standalone-calls) as `decode(..., context=context)`. Check the returned value independently before validation. Specify the supported exact Python values for each route before adoption. For dicts and lists, account for containers, keys and children, enforce shared depth and item limits, and reject cycles or lazy iterators. Specify a deterministic size schedule before adoption. Count bytes payloads by length.
4. Pass the decoded value to the normal field checks in the original row. Keep strict validation by default. Apply `coerce=True` only after decoding. Preserve nested aliases, projection, predicates, dataset rules and recursive output naming. Discard transient values as soon as their last consumer finishes. Avoid a second pass, a per-field report or a full decoded copy of the dataset.

**Diagnostics.** The reader supplies the row, Python field path and list indices. Only `lc.DecodeError` declares malformed input. Keep exception messages, tracebacks and payloads out of report details. The decoder cannot append arbitrary findings or change the outer error cap.

| Event | Reader outcome |
|---|---|
| `"ZZ"` raises `lc.DecodeError` | One `decode_error` at `header`. Skip its descendants and dependent checks. Continue independent checks. |
| `"FF"` returns one byte | Ordinary `ExactLength` failure at `header`. A decoded child that violates a rule gets its full nested path. |
| Input or decoded ceiling exceeded, even if the decoder ignored its allowance | Raise `LimitExceededError`. Discard provisional output. |
| Unexpected exception, including an unhandled `ValueError` | Propagate the programming or operational failure. Run normal cleanup. No partial report or output. |

Merge all findings in logical order using the outer count and detail cap. In one batch containing `"CAFE"`, `"ZZ"` and `"FF"`, `max_errors=1` retains only the failure at row 1, counts two failures and returns no normalized output.

**Resource boundary.** Per-value limits only tighten admission. Never grant a new workspace, depth allowance or normalized output budget to a child. Reserve framework-owned staging and traversal scratch before allocation. Before each dispatch, cap the allowance by the remaining shared staging capacity and reject unsatisfiable reservations. Hold charges for live results across fields and release reservations on every exit. Never report a workspace shortfall as malformed input. Charge retained normalized values under `normalize(max_output_bytes=...)`. A returned object has already been allocated by Python when the reader can measure it. The callback's own allocations, retained references, CPU time and side effects remain outside managed workspace accounting. This is a trusted extension. Use a built-in bounded decoder or an isolated producer when hard execution limits are required.

**Fidelity.** The model checks the representation the decoder returns. If a decoder collapses duplicate keys or changes a number's precision, the original facts are lost. Keep the built-in JSON format for strict JSON syntax, duplicate keys and token rules. Reject routes requiring unavailable source checks during preparation.

## Decode context and standalone calls

**Agreed direction.** Give every `Decoder.decode` the same keyword-only `context` with a finite, immutable default. A decoder can use a single integer for fixed-size binary output, but a parser for nested records also needs depth and item ceilings. A small `DecodeContext` lets both implementations use the same signature. Keep `Encoder.encode(max_output_bytes=...)` and `normalize(max_output_bytes=...)` independent.

```python
decoder = HexDecoder()
assert decoder.decode("CAFE") == b"\xca\xfe"

small = lc.DecodeContext(max_decoded_bytes=2)
assert decoder.decode("CAFE", context=small) == b"\xca\xfe"
# decoder.decode("CAFE00", context=small) raises lc.LimitExceededError

# The wrapper can enforce the same checks outside a reader.
assert header_format.decode("CAFE", context=small) == b"\xca\xfe"
```

**One value per context.** Treat the context as an immutable description of the limits for a single invocation. A default instance is safe to share. It contains no counters, source values, reader references, diagnostic sinks or mutable reservations. A reader may reuse an equal context across calls. It remains responsible for all live accounting.

| Member | Meaning |
|---|---|
| `max_decoded_bytes` | Maximum accounted size of one decoded value, including nested contents. |
| `max_depth` | Maximum additional container nesting allowed from this field. A scalar has depth zero. |
| `max_items` | Total container entries allowed across the decoded tree. Count a mapping entry once and each list element once, including nested collections. |
| `check_size(total_bytes)` | Check the proposed cumulative decoded size before allocating. Equality passes. Excess raises `LimitExceededError`. The check consumes no budget. |

Use exact nonnegative integers and finite defaults. Reject invalid configuration before processing. Incremental decoders [check cumulative usage](#resource-checks-and-nested-decoding) before growing the result. The reader still checks the complete returned value. A context never authorizes a fresh budget for a nested parse.

| Entry point | Who supplies and checks limits? |
|---|---|
| `HexDecoder().decode(value)` | The implementation uses its default context. A direct call executes ordinary Python with no automatic checks around it. |
| `decoder.decode(value, context=small)` | The caller supplies explicit limits. The implementation checks them and raises directly. |
| `header_format.decode(value)` | The wrapper checks input type and input bytes, supplies its configured defaults and verifies the result. An explicit context can only tighten each limit. |
| `reader.validate(...)` or `reader.normalize(...)` | The wrapper also caps each allowance by the remaining operation limits. The reader attaches paths, merges findings and holds reservations. No extra context argument on reader methods. |

**Failures.** In standalone use, propagate `DecodeError` for malformed input and `LimitExceededError` for a decoded ceiling. During reader execution, only `DecodeError` becomes a field finding. Keep workspace exhaustion distinct from per-value ceilings. If staging capacity is the tighter limit, the binding retains that reason and reports a workspace failure on overflow. A smaller `normalize(max_output_bytes=...)` constrains the final result separately. It cannot change which values pass validation.

**Alternatives.** A required context would force manual construction on every standalone call. A nullable context would require a fallback branch in every decoder. A single immutable default avoids both. Do not add a second `max_output_bytes` keyword to `decode()` or inspect signatures to choose a calling convention.

## Is DecodeContext a settings class?

**Agreed direction.** Make `lc.DecodeContext` a separate public value type. Use a frozen, slotted, keyword-only dataclass and mark it `@final` for static checking. Users can construct it directly. Keep the same type and constructor for standalone and reader calls.

| Question | Owner |
|---|---|
| What limits did the application configure? | Application or adapter settings, passed to `lc.decoder()` |
| What can this invocation use? | `DecodeContext` with effective byte, depth and item ceilings |
| What has been reserved, and which limit caused a failure? | The wrapper or reader executing the call |

For example, a wrapper allows 32 decoded bytes per value. If only 12 bytes of staging capacity remain, the current decoder receives `max_decoded_bytes=12`. The next call can receive 32 after earlier values are released. The configured ceiling stays at 32 and the earlier context stays at 12. Retaining a context never reserves capacity.

**Why separate types?** Inheriting `BaseSettings` would reuse frozen construction and validation, but would couple an effective runtime value to settings inheritance and any future configuration APIs. An adapter that required extra context fields could no longer accept the ordinary context every reader supplies. Put decoder-specific options on the decoder or its settings. Keep one shared `DecodeContext` across adapters.

```python
from dataclasses import replace
from typing import Annotated
import licanius as lc

class ImportSettings(lc.BaseSettings):
    header_bytes: Annotated[int, lc.Ge(0)] = 32

config = ImportSettings(header_bytes=16)
standalone = lc.DecodeContext(max_decoded_bytes=config.header_bytes)
smaller = replace(standalone, max_decoded_bytes=2)
assert standalone.max_decoded_bytes == 16
assert HexDecoder().decode("CAFE", context=smaller) == bytes.fromhex("CAFE")

# The reader derives the effective context for each field.
header_format = lc.decoder(
    HexDecoder(), source=str, max_decoded_bytes=config.header_bytes
)
```

**Construction.** Share the private integer and capacity checks with settings and operation limits where their domains agree. Validate construction and `dataclasses.replace()` with the same checks. Reject Booleans, negative values, implicit conversion and out-of-range limits with `InvalidOptionError`. Standard dataclass equality compares the three limits. Replacing a context creates an independent value and cannot change an active wrapper or increase its allowance. If [application settings](application-settings.md#runtime-types-for-settings) add custom object fields, accept a preconstructed context under their ordinary object rules.

## Resource checks and nested decoding

**Agreed direction.** Keep `DecodeContext` immutable. A decoder can return ordinary Python values and track cumulative usage locally. Simple decoders such as [`HexDecoder`](#custom-decoders-in-readers) need only a size check.

**Proposed helpers.** The three checks return `None` on success. Equality passes. Reject negative values, Booleans and non-integers with `InvalidOptionError`. Raise `LimitExceededError` for a valid count above its ceiling. Check arithmetic before native conversion or allocation.

| Method | Purpose |
|---|---|
| `context.check_size(total_bytes)` | Check the cumulative decoded byte count before growing a value. |
| `context.check_items(total_items)` | Check the cumulative entry count across the tree. |
| `context.check_depth(depth)` | Check nesting relative to this invocation. Scalars have depth zero, and an empty list or dict has depth one. |
| `context.restrict(...)` | Tighten any of `max_decoded_bytes`, `max_items` and `max_depth` for the same logical value. Omitted limits stay unchanged. Larger requests cannot widen a limit. |

When delegating the same logical value, forward the context or call `restrict()`. For nested values, subtract the parent container, pending entry and committed siblings from the available capacity before delegation. Only an actual container adds depth. Verify each result before counting it toward the total. A [separate future phase](decoder-builders.md) explores optional collection builders to automate this accounting.

## Proposed acceptance checks

Use the [packet example](#custom-decoders-in-readers) to check the typed wrapper, exact call counts, nulls, skipped fields, mixed decoder and rule failures, nested paths, diagnostic caps of zero and one, and unchanged input. Include callback exceptions, oversized results despite the supplied limit, cyclic returns, concurrent readers, exact workspace and output boundaries, one-pass cleanup and zero calls during inspection. For the immutable [decode context](#decode-context-and-standalone-calls), check omitted and explicit contexts, frozen defaults, zero and exact fits, cumulative size, nested depth and item allowances, attempts to widen wrapper limits, workspace precedence and matching standalone and reader exception behavior. Verify protocol signatures with both type checkers. For the [separate runtime value](#is-decodecontext-a-settings-class), check keyword-only construction, frozen fields, equality and replacement, invalid limits and a common type across adapters. Retain an earlier context across calls with different available capacity. Verify the snapshot remains unchanged, retains no reservations and cannot widen reader limits. Measure callback memory separately from framework reservations. Require an explicit decision on supported adapters and the staging cost before adding this to a release gate.
