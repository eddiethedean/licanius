# Architecture decision log

Accepted here means an initial design direction, not a claim of implemented behavior. Record changes as new dated ADR entries containing context, options, decision, consequences, owner and test evidence.

| ID | State | Decision / required decision |
|---|---|---|
| ADR-001 | accepted (direction) | Clean start; prior prototype is evidence only; no implementation copied or published. |
| ADR-002 | accepted (direction) | Rust core separate from thin PyO3 adapter, maturin build; Python declarative interface. |
| ADR-003 | accepted (direction), refined by ADR-015 | Strict exact physical types and validation without implicit coercion or reconstruction. |
| ADR-004 | accepted (direction) | Use Arrow C Data/Stream PyCapsules for compatible CPU inputs; zero-copy only as supported, explicit producer trust boundary. |
| ADR-005 | accepted (direction) | Exact counts, deterministic bounded prefix, managed workspace vs RSS separation. |
| ADR-006 | pending 0.1 | Owner selects project license, copyright attribution, package ownership and repository release permissions. |
| ADR-007 | pending 0.1 | Confirm initial supported Python/OS/architecture matrix, minimum Rust/Python versions and exact Arrow dependency family. |
| ADR-008 | pending 0.1 | Finalize public schema API/error codes/defaults, structural vs value semantics, memory categories. |
| ADR-009 | pending 0.3 | Choose parallel/SIMD dispatch/pool policy by scalar parity and measured threshold; fallback required. |
| ADR-010 | pending 0.4 | Large-report global quota strategy and encoded storage cache accounting. |
| ADR-011 | pending 0.5+ | Variable-width/nested type semantics and bounded algorithm choices; scoped later rule model. |
| ADR-012 | pending 0.1 | Project-scoped PyPI API token (`PYPI_API_TOKEN`), approved candidate manifest, release matrix and protected tag/maintainer approval setup. |
| ADR-013 | accepted (direction) | Normalize familiar Python annotations to deterministic canonical Licanius types at schema compilation, phased by type availability. |
| ADR-014 | accepted (direction) | Phased usability helpers for explanations, estimates, reports, individual rows, external names, schema comparison and typed FastAPI declarations. |
| ADR-015 | accepted (direction) | Strict default with explicit, memory-aware optional coercion and phased native text ingestion. |
| ADR-016 | accepted (direction) | Familiar declarative numeric, length, content, format and reusable type constraints with explicit semantics and phased gates. |

No license or publishing setup is assumed. Deferred decisions are gates only at their target phase; do useful implementation work independently.

### ADR-013 — 2026-11-30: Python annotation aliases

- Context: users should be able to write ordinary Python annotations in declarative validation schemas while retaining precise physical descriptors where required.
- Decision: use fixed canonical defaults rather than producer-dependent inference or coercing input; `float` maps to Float64, `int` to signed Int64, `bool` to Bool, and string/binary/collection/date annotations follow their respective introduction phases. See [the mapping table](CONTRACT.md#python-annotation-mappings) for exact defaults and explicit representation requirements.
- Consequence: regular annotations are convenient but remain strict; unsupported aliases, representations and ambiguous parameterized types raise schema errors. Explicit descriptors still control physical width/storage.
- Evidence: pending; each alias requires canonical-schema and validation parity, invalid-input and boundary tests in its release phase. Owner preference: support Python types as schema annotations.

### ADR-014 — 2026-11-30: validation usability helpers

- Context: users need to diagnose schema failures, estimate workspace before large calls, inspect errors, debug individual records, match source field names, compare schemas across releases and retain type hints in HTTP handlers.
- Decision: plan metadata-only explanations, workspace estimates and report helpers in 0.1; single-row validation and explicit external names in 0.2; worker-aware estimates and opt-in exact grouped error counts in 0.3; schema diffs and typed FastAPI declarations in 0.8. See the [proposed contract](CONTRACT.md#user-facing-validation-helpers) and phase acceptance gates.
- Consequence: these features reuse the canonical compiled schema, reservation planner and native validation semantics. Extra output/counters have bounded costs. Schema comparisons expose uncertainty and the TypedDict adapter must maintain a single source of field declarations.
- Evidence: pending phase-specific correctness, memory, interoperability, static typing and benchmark gates.

### ADR-015 — 2026-11-30: optional coercion and text ingestion

- Context: user input and JSON/CSV fields commonly arrive as strings. The v0.5/v0.6 experiments showed that coercibility checks can avoid rebuilding data, and direct native text ingestion can reduce intermediate allocations. The owner wants basic coercion available early.
- Decision: opt-in fixed-width Python row coercion and explicit normalized output at 0.2, measured parser/cache/copy optimizations at 0.3, native JSON/CSV and Arrow text adapters at 0.5, temporal/decimal parsing at 0.6, and direct/fused FastAPI integration at 0.8. Strict validation remains the default and source data stays immutable. Cache is opt-in pending evidence. See [coercion contract](CONTRACT.md#optional-coercion).
- Consequence: conversion semantics, native managed scratch, materialized output memory, parser limits and source-specific grammar must be explicit. The validation report and normalized output are separate public results. Evidence must compare equivalent accepted values and output representations and disclose losses or unsupported conversions.
- Evidence: pending clean-project phase gates; the [prototype research](RESEARCH.md) informs design but does not certify a release.

### ADR-016 — 2026-11-30: basic validation constraints

- Context: the public schema API should cover familiar Python/Pydantic-style field constraints as well as bulk validation.
- Decision: make inclusive/exclusive bounds and Float64 aliases explicit at 0.1; add equality/divisibility and signed integer aliases at 0.2; length, text contents, nonempty/nonblank and bounded regex rules at 0.5; membership/enum and offline common format checks at 0.6. See the [constraint catalog](CONTRACT.md#basic-constraints-and-reusable-types). Compound constraints compile together where compatible.
- Consequence: exact target values and defined Unicode units, regex semantics, format variants and numeric divisibility rules are part of the contract. Aliases expand into canonical types and constraints; unsupported rules and contradictory bounds fail explicitly. No implicit normalization or network lookups.
- Evidence: pending phase-specific oracle, edge-case, memory and performance tests in gates 1F, 2G, 5E and 6E.
