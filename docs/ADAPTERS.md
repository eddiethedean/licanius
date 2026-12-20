---
tags:
  - Archive
search:
  boost: 0.25
---

# Phase 0.12 architecture redesign

**Historical 0.12 design.** One format-independent validation engine defines rule semantics. A pure Python interface coordinates independently packaged adapters. Every adapter uses the same public report contract. [Phase 0.12](../ROADMAP.md#0120--validation-engine-and-python-adapters) covers this redesign and migration of the existing formats. See the [tagged 0.12.2 API](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/API.md) for shipped behavior. The [0.13 design](READERS.md) replaces the schema-first interface.

Define an internal, immutable schema description now. [Phase 0.14](../ROADMAP.md#0140--portable-validation-contracts) adds the runtime descriptor compiler and portable artifact format. [Phase 0.15](../ROADMAP.md#0150--nodejs-arrow-validation) adds Node.js. Keep new formats, new Arrow layouts and public plugin discovery outside 0.12.

## Compatibility decisions

Use the [0.11.0 API](https://github.com/eddiethedean/licanius/blob/v0.11.0/docs/API.md) as the baseline. Under [ADR-042](DECISIONS.md#adr-042--2026-12-17--compatibility-decisions-for-012), propose a breaking change only when a concrete improvement to design, portability or SOLID principles warrants the migration cost. Keep the compatible design when it delivers the same benefit.

| Proposed break | Compatible alternative | Benefit to demonstrate |
|---|---|---|
| Move Arrow and JSON out of the default install | Require all adapters in the base distribution | Records applications can install and run without either optional adapter or its dependencies. Verify in isolated environments and compare dependency trees. |
| Return `unsupported` for capability gaps | Retain route-specific exceptions and add an opt-in report mode | One caller can handle all adapters without format-specific exception branches. Run the same consumer over valid, invalid and unsupported cases, including zero detail capacity. |
| Require a workspace mode | Keep the implicit Arrow default | Callers choose the planner that matches their operation. Verify an omitted mode fails before optional imports and explicit estimates agree with execution in base and full installs. |

Retain the 0.11 methods as thin delegates to the typed API. Preserve completed report construction and reading of saved 0.11 reports. Test existing positional calls and trusted 0.11 fixtures, deriving the completed status from the stored validity flag.

## What changes for users

| Proposed installation | Available routes |
|---|---|
| `pip install licanius` | `licanius-records` supplies `validate_row`, `validate_rows` and `coerce_rows`. |
| `pip install 'licanius[arrow]'` | Adds **both `licanius-arrow` and `pyarrow`** for `validate_many`, `check_schema`, `validate_arrow_text` and typed table output through `coerce_arrow_text`. |
| `pip install 'licanius[json]'` | Adds `licanius-json` for `validate_json` and `coerce_json` over raw JSON bytes. |
| `pip install 'licanius[arrow,json]'` | Installs all three adapters and PyArrow. Use this when migrating applications that rely on all existing routes. |

The `licanius` wheel would contain only Python and typing files. **A default installation still needs a compatible native records wheel or a source build.** Each adapter owns a distinct import namespace such as `licanius_records` and its own private extension. Applications continue to import `licanius`. Adapters have no reverse dependency on the interface or on one another.

### Dependency ownership

Group the packages needed for a complete workflow in the interface's extras. This sketch omits version constraints until the compatibility matrix is approved.

```toml
[project]
name = "licanius"
dependencies = ["licanius-records"]

[project.optional-dependencies]
arrow = ["licanius-arrow", "pyarrow"]
json = ["licanius-json"]
```

Adapters can declare additional Python dependencies in their own package metadata. Place a library there when the adapter needs it for every operation. Keep PyArrow in the interface's Arrow extra because direct C Data and C Stream validation can run without it. An application using another conforming producer can install matching versions of `licanius` and `licanius-arrow` directly. If PyArrow is absent, typed table output raises `ImportError` before export and recommends `licanius[arrow]`. Never install dependencies dynamically.

### Typed adapters and capability checks

Expose typed accessors on a compiled schema. Their signatures expose only the options relevant to each route. Resolve the selected adapter lazily. Type annotations, model compilation and records use must work without optional packages.

| Planned 0.12 calls | 0.11 delegates retained |
|---|---|
| `schema.records.validate_one(row)`, `schema.records.validate(rows)`, `schema.records.coerce(rows)` | `validate_row`, `validate_rows`, `coerce_rows` |
| `schema.arrow.validate(table)`, `schema.arrow.check_schema(metadata)` | `validate_many`, `check_schema` |
| `schema.arrow.validate_text(table, text_sources=...)`, `schema.arrow.coerce_text(table, ...)` | `validate_arrow_text`, `coerce_arrow_text` |
| `schema.json.validate(raw)`, `schema.json.coerce(raw)` | `validate_json`, `coerce_json` |

Use `schema.check_support(adapter="json")` to query strict validation by default. For another operation, pass its name and relevant options, for example `schema.check_support(adapter="records", operation="validate", coerce=True)`. Return an immutable result with `supported` and a bounded `reason` shared with the unsupported report. A positive answer covers schema, operation and options only. It cannot certify physical buffers, source values or an available workspace budget.

Use the same preparation logic for inspection and execution. Validation always checks support even if the caller omitted the query. A missing package raises an installation error during preparation, including missing PyArrow when inspecting support for typed Arrow output. Never probe an iterator to pick a format, parse through another adapter, or silently change modes. Require an explicit `mode` for `estimate_workspace` so a bare estimate cannot silently select an optional package.

## One validation report

Every completed scan returns the same frozen `licanius.ValidationReport` class. Run this migration fixture against installed 0.11 and 0.12 packages with all three formats and PyArrow available.

```python
from typing import Annotated
import licanius as lc
import pyarrow as pa


class Order(lc.ValidationModel):
    qty: Annotated[lc.Int64, lc.Ge(1)]


schema = Order.compile()
rows = [{"qty": 3}, {"qty": 0}, {"qty": -1}]
table = pa.table({"qty": pa.array([3, 0, -1], type=pa.int64())})
raw = b'[{"qty":3},{"qty":0},{"qty":-1}]'
for report in (
    lc.records.read(rows).validate(schema, options=lc.ValidationOptions(max_errors=1)),
    lc.arrow.read(table).validate(schema, options=lc.ValidationOptions(max_errors=1)),
    lc.json.read(raw).validate(schema, options=lc.ValidationOptions(max_errors=1)),
):
    assert type(report) is lc.ValidationReport
    assert (report.rows_examined, report.error_count) == (3, 2)
    assert not report.valid and report.truncated
    assert [(e.row, e.field, e.code) for e in report.errors] == [(1, "qty", "lower_bound")]
```

For equivalent logical inputs, rules and options in the shared domain, compare exact counts, validity, truncation and the ordered issue prefix, including global row, field index and name, typed path, path truncation, component, rule ID and primary code. Compare grouped counts when enabled on both routes. Keep `failure_summary=None` when disabled. Verify managed bytes, capacities, worker counts and SIMD backends against each adapter's own execution. Those fields can differ, so whole-object equality is a poor parity test.

### When a feature is unsupported

A valid schema can ask for something a particular adapter cannot do. In 0.12, validation and normalization would return an **unsupported report by default** before reading the source. Skip the entire scan. Never skip just the unsupported rule.

| Proposed `report.status` | `valid` | `error_count` | Meaning |
|---|---|---|---|
| `valid` | `True` | 0 | Complete scan, including an empty input |
| `invalid` | `False` | Exact positive integer | Complete scan with data findings |
| `unsupported` | `False` | `None` | The adapter could not run the requested checks |

For `unsupported`, set `rows_examined=0`, `errors=()`, `truncated=False` and `failure_summary=None`. Report zero scan workers and zero reserved scan bytes. Carry one bounded, value-free reason in `report.unsupported` with adapter, operation, stable feature code and optional schema path or rule ID. A long schema path is clipped to a prefix within the 256-byte escaped display budget. Check operation-wide restrictions first, including ordered rules in declaration order. Check field restrictions in schema order, visiting nested leaves depth first. The first blocker is independent of `max_errors`. A capability gap never consumes a data finding slot. `raise_for_errors()` raises a dedicated subclass of `UnsupportedInputError` carrying this report. Normalization returns `(report, None)`.

Run the planned 0.12 workflow below with the model above. Check a successful record, the same invalid orders on each adapter and an unsupported request with a zero detail cap.

```python
ordered = Order.compile(dataset_rules=(lc.Monotonic("in_order", lc.FieldRef("qty")),))
assert schema.records.validate(rows[:1]).status == "valid"
for report in (
    schema.records.validate(rows, max_errors=1),
    schema.arrow.validate(table, max_errors=1),
    schema.json.validate(raw, max_errors=1),
):
    assert report.status == "invalid" and report.error_count == 2
    assert [(e.row, e.code) for e in report.errors] == [(1, "lower_bound")]

assert ordered.check_support(adapter="arrow").supported
support = ordered.check_support(adapter="records")
assert not support.supported
report = ordered.records.validate(rows, max_errors=0)
assert report.status == "unsupported"
assert report.unsupported == support.reason
assert report.unsupported.feature == "ordered_dataset"
assert not report.valid and report.error_count is None and report.rows_examined == 0
```

Strict Arrow validation can execute this rule. Records and JSON cannot. Likewise, strict JSON can reject a date declaration even when explicit JSON conversion supports it. Only a capability rejection from an installed adapter during preparation qualifies for this outcome.

| Other condition | Proposed 0.12 behavior |
|---|---|
| Missing optional package | Raise `ImportError` naming the package and the matching extra. A missing required records package indicates a broken install. |
| Incompatible protocol, broken extension or missing internal dependency | Identify the incompatible versions or preserve the original import failure and cause. |
| Invalid declaration or malformed option | Keep `SchemaError` or `InvalidOptionError`. |
| Metadata mismatch, malformed JSON, invalid buffers, producer failure, limit, overflow or budget failure | Preserve the specific exception and cleanup. Never translate a caught exception wholesale into `unsupported`. |

Keep metadata checks and estimates on their own result types. They raise an explicit exception for an unsupported operation. For completed validations, `report.unsupported` is `None`. Derive `valid` from `status == "valid"` and document `error_count` as `int | None`.

### Migrating from 0.11

| Existing usage | Proposed change for 0.12 |
|---|---|
| A single `licanius` requirement for all formats | Select extras in project metadata, regenerate the lockfile and verify installed adapter versions. |
| `schema.estimate_workspace()` for Arrow | In 0.12, pass `mode="arrow"` explicitly. In 0.13, call `reader.estimate_workspace(Model)` on the reader you will use. |
| Catching an exception for an unsupported rule | Inspect `report.status` or call `report.raise_for_errors()` to require a valid, completed scan. Handle execution exceptions separately. |
| Testing `if not report.error_count` or `if not report.errors` for success | Use `if report.valid`. An unsupported request has no count and a capped invalid report can have no retained details. |

## SOLID design checks

| Principle | Design and acceptance check |
|---|---|
| Single responsibility | The interface owns public objects and routing, the engine owns rule semantics, and each adapter owns traversal and lifetime of its format. Change a JSON parser limit in a test fixture without changing records or Arrow behavior. |
| Open/closed | Keep adapter selection in one registration table. Register a test adapter for an existing operation and run it without modifying the compiler, validator dispatch logic or report builder. |
| Liskov substitution | Every adapter must honor the same preconditions and results for the operations it declares. Run shared fixtures against the independent oracle. A declared capability that silently skips a rule or returns `unsupported` for an advertised combination fails conformance. |
| Interface segregation | Separate validation, normalization, metadata checking and workspace estimation. Exercise a validation-only test adapter that implements no unrelated methods. A missing capability must be explicit before source access. |
| Dependency inversion | Define the required Python protocols in the interface. Only the registration code selects concrete providers. The diagnostic service can be replaced independently of format adapters and has a Python implementation for substitute providers. Substitute a test schema checker and adapter without importing optional modules or passing native objects between packages. |

Use structural protocols so adapters satisfy the contracts without importing `licanius`. Keep registration internal for 0.12. The test adapter exercises these boundaries without adding a public plugin API.

## How a call crosses the package boundary

1. **Compile once in Python.** Keep declarations, inheritance, aliases, option validation, immutable schema snapshots and public classes in `licanius`. Replace the single `_native.NativeSchema` in `CompiledSchema` with ordered, lossless descriptors. Preserve physical layout parameters, literal precision, nesting, nullability, rule order and IDs. A schema can describe Arrow data without importing Arrow.
2. **Keep declaration errors at compile time.** The compiler calls a `SchemaChecker` protocol with descriptors and receives plain diagnostics. Implement format-independent checks such as regex compilation in the engine. Keep the binding separate from the records validator. Initially distribute that binding in the required records wheel. Only the registration module knows its location. Verify a legal Arrow-only rule compiles with records traversal disabled. Consider a dedicated engine wheel only if isolated builds demonstrate a portability or footprint benefit that warrants another native distribution.
3. **Resolve the selected adapter lazily.** Start with an explicit mapping from operation to module. Check adapter identity and protocol version. Pass the immutable descriptor, operation and validated options to a source-free preparation step. It returns a private prepared plan or a typed capability rejection. Evaluate the entire combination of type, storage, rule, mode, requested output and options. A list of supported scalar types alone is insufficient.
4. **Reserve and run.** Use the same checked planner for estimates and execution. Reserve before iteration or export wherever computable. Pass the original source directly to the selected adapter once. Preserve strict defaults, explicit coercibility checks, atomic opt-in output, source identity and bounded limit probes. Keep prepared plans local to their adapter and schema snapshot. Bound caching, clear it with the schema and keep per-call scratch and source owners out of it.
5. **Build the public result in Python.** Adapters return versioned plain data for counts, bounded issue tuples, optional summaries and resource metadata, plus requested output or a typed failure. The native adapters pack the same positional report tuple directly through the shared PyO3 helper. The interface checks its shape, count, cap, requested worker count and summary availability before constructing public objects. Escaped paths must fit the diagnostic budget, including the marker for a truncated path. For clipped missing fields and extras in nested records and JSON, the wire tuple also carries the exact field or container location as bounded integer segments. Nonnegative values denote list indices. A field at declaration position `n` is encoded as `-1 - n`. The interface uses the location to replace canonicalized findings in the native prefix and to keep container segments when an extra key cannot be displayed. Reject malformed results. Never exchange Rust pointers, native schema objects or borrowed memory handles between extension modules.

### Handoff to portable contracts

In 0.12, retain schema examples, exact literal and layout parameters, capability decisions and independent expected reports. The internal description can evolve without promising a serialized layout. No artifact exporter, loader or public runtime descriptor compiler ships in this phase.

In [0.13](READERS.md), retain the resolved reader-first model examples and projection semantics. In [0.14](CONTRACT.md#portable-contracts-014), lower equivalent class, runtime and loaded declarations to the same description. Version the artifact independently of the adapter protocol. Exclude prepared plans, package lists and native handles. Gate 14B retains the installed export and hash for the unchanged Python and Node.js fixture in 15D.

## Publishable Rust libraries

The [existing Rust API](guide/RUST.md) exposes Arrow execution through `licanius-core`. Extract reusable code underneath that API so a records build can omit Arrow. Keep one Cargo workspace. The new crate names are proposals pending registry and ownership checks.

| crates.io package | Responsibility | Direct Licanius dependencies |
|---|---|---|
| `licanius-engine` (proposed) | Logical schemas, scalar and predicate evaluation, exact conversions, diagnostic ordering and codes, checked counts, summaries and workspace primitives. Usable by a Rust application without Python or Arrow. | None |
| `licanius-core` (existing) | Preserve the public Rust Arrow API and example. Re-export shared types where compatible. Own Arrow layouts, kernels, encoding, batch execution and scheduling. | `licanius-engine` |
| `licanius-pyo3` (proposed) | Common PyO3 descriptor decoding, option and error translation, and packing of result data. Usable by multiple extension crates. | `licanius-engine` |

Each adapter wheel builds its own extension against `licanius-pyo3` and the engine. Only the Arrow extension adds `licanius-core` and Arrow C Data and Stream ownership. Keep exact dictionary traversal and copy-on-write in records, and byte parsing, duplicate keys and JSON output in JSON. Extract further crates when there is a reusable API with a consumer. Each wheel links its own copy of shared Rust code. Measure wheel size and combined process memory.

Publish shared libraries with documented public APIs, examples, licenses, minimum Rust versions and versioned registry dependencies alongside workspace paths. Keep adapter extension crates private by default. The existing `licanius-python` crate builds the combined extension. Document its last supported version and migration before changing the release workflow that publishes it. Preserve older published artifacts.

## Migration and acceptance gates

The [0.12 implementation plan](phases/0.12.md) turns these six steps into [16 work packages](phases/0.12.md#3-work-packages). It includes an [installed workflow](phases/0.12.md#1-installed-workflow), a [verification matrix](phases/0.12.md#4-verification-matrix) and [benchmark fixtures and evidence requirements](phases/0.12.md#5-measurement-and-release-evidence).

Apply [12A–12D](../ROADMAP.md#0120--validation-engine-and-python-adapters) and the [universal gates](../ROADMAP.md#universal-gates-u1u9-every-phase). Preserve inherited validation semantics and Arrow qualification requirements. Update tests for documented contract changes and retain regression cases for unchanged behavior.

| Step | Evidence required before moving on |
|---|---|
| 1. Define the protocol (12A) | Inventory the installed 0.11 routes, options, rules and failures. Specify schema descriptors, provider interfaces, capability results and error handling. Run the SOLID checks with test providers before splitting packages. Capture independent expected results for the order examples, nested predicates, ordered Arrow streams and explicit conversions. |
| 2. Extract libraries (12A) | Run Rust tests and the existing Arrow consumer example. Build standalone consumers of the packaged engine and PyO3 helper outside the workspace using a local registry rehearsal. Verify the engine dependency tree excludes Python, PyO3, Arrow and format parsers. Review changed unsafe boundaries. |
| 3. Split the wheels (12B, 12D) | Build the interface and records first, followed by Arrow and JSON. Verify each installation above in a clean environment. Check optional dependency isolation, direct Arrow use without PyArrow, mismatched versions, upgrades and removal of optional adapters. |
| 4. Run one conformance suite per adapter (12B) | Verify typed calls and delegates against the independent oracle at caps 0, 1, 100 and above total. Vary chunks, workers and slices. Verify support inspection agrees with execution. Unsupported requests must make zero pulls and exports. Check reason, absent count, raising helper and absent normalized output. Exercise valid output, late failure, atomicity and exactly-once Arrow release. |
| 5. Measure costs (12C) | Use exact-fit and one-byte-short budgets. Compare first and repeated calls against installed 0.11 on matching inputs. Record managed scratch, retained plans, output, producer allocations, sampled RSS and base and full installation sizes separately. Follow the [performance protocol](PERFORMANCE.md#primary-workloads-for-remaining-phases). |
| 6. Qualify distribution (12D) | Test each wheel and source distribution on its declared matrix. Verify the interface wheel contains no extension. Document the benefit and tested migration for each break. Automate and rehearse coordinated publication, interrupted uploads and clean registry installs. Record hashes, dependency ranges and migration instructions. Update the [release procedure](RELEASING.md) before any authorized release. |

For the first split, use one coordinated version with exact pins between Licanius packages. Check protocol compatibility at runtime as well, since users can install optional adapters directly. Test adapter-owned dependencies at supported bounds and together in a single environment. Revisit independent releases once compatibility tests cover mixed versions. With eight native targets per adapter, budget for 24 adapter wheels and one pure Python wheel, plus source distributions and Rust crates. Confirm the actual matrix before release.

After release approval, publish the engine first, then its dependent libraries once indexed. Verify clean Rust consumers against the registry. Publish and verify adapter distributions before the interface that requires them. If a dependency fails verification, hold dependent uploads and follow the partial-release procedure. Keep the previous combined release available for rollback.
