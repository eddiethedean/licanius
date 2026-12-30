---
tags:
  - Planned work
search:
  boost: 0.1
---

# Roadmap archive · 0.1–0.19

These are the original phase goals, acceptance criteria and benchmark handoffs. For confirmed results and known limitations, consult the [release records](../releases/index.md). The [current roadmap](../../ROADMAP.md) tracks remaining work and the [universal gates](../../ROADMAP.md#universal-gates-u1u9-every-phase) that still apply.

[Early validation engine](#010--strict-primitive-validation) · [Reader API](#0130--reader-first-python-api) · [Portable contracts](#0140--portable-validation-contracts) · [Node.js](#0150--nodejs-arrow-validation) · [Portable parity](#0160--full-portable-parity) · [Arrow encodings](#0190--composable-dictionary-and-run-end-encoding)

## Scope after 0.13

The [0.12.2 release record](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/releases/0.12.2.md) and [0.12.2 API](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/API.md) provide the baseline for the breaking 0.13.0 redesign.

[ADR-032](../DECISIONS.md#adr-032--2026-12-06--narrow-the-feature-release-roadmap) records which proposals moved out of the release plan. [ADR-033](../DECISIONS.md#adr-033--2026-12-06--ship-complete-feature-sets) records how related work is grouped. [ADR-034](../DECISIONS.md#adr-034--2026-12-06--assign-matching-enhancements-to-existing-phases) records additions from the enhancement backlog.

The [0.13 reader API](../READERS.md) is the baseline for 0.14. For later phases, build on the [portable contracts and columns reader](../releases/0.14.0.md). [ADR-044](../DECISIONS.md#adr-044--2026-12-18--reader-first-python-api) recorded the earlier sequence through 0.19. [ADR-047](../DECISIONS.md#adr-047--2026-12-19--ship-the-columns-reader-in-014) adds columns to 0.14 and [ADR-048](../DECISIONS.md#adr-048--2026-12-21--separate-parquet-variant-qualification) originally placed Variant in 0.21. [ADR-059](../DECISIONS.md#adr-059--2026-12-24--dedicate-016-to-portable-parity) moved it to 0.22. [ADR-064](../DECISIONS.md#adr-064--2026-12-30--ndjson-after-csv) moves it to 0.23.

| Release and gates | What ships together | Depends on | Outside this release |
|---|---|---|---|
| [0.14 · 14A–E](#0140--portable-validation-contracts) | Python contract export and loading, scalar runtime compiler, required columns reader and standalone dotted Python imports | 0.13 resolved models and readers | Node, schema evolution tools, new validation rules |
| [0.15 · 15A–G](#0150--nodejs-arrow-validation) | Immutable JavaScript and TypeScript builders and strict Arrow IPC, Arrow JS table, JavaScript records and JSON validation, plus Python records and JSON reader optimizations | Original 14B artifact and existing Python fixtures | Node contract export, normalization, new Arrow layouts |

## Earlier workflows and benchmarks

| Phase | Installed workflow | Fixture handoff | Primary benchmark case |
|---|---|---|---|
| 0.6 | Validate flat JSON orders in strict mode and normalize explicitly. | Exact integer, string coercion and late failure cases for 0.7. | 1M flat orders from raw bytes to report. |
| 0.7 | Validate an order with nested products through Python, Arrow and JSON. | Equivalent sources with aliases, nulls and a capped late child failure for predicates and portable contracts. | 500K nested JSON orders from bytes to report. |
| 0.8 | Validate a typed Arrow batch containing timestamps and fixed-scale decimals. | Exact temporal and decimal domains and boundary fixtures for conversion and Node. | Full validation of a timestamp and Decimal256 workload. |
| 0.9 | Check a borrowed text column and explicitly build typed output. | Shared exact outputs and host precision limits for view conversion. | Offset-based Arrow text from caller input to report on sparse invalid data. |
| 0.10 | Apply a predicate to sibling fields of each product in an order. | Mixed item and leaf findings with exact paths and prefix for portable rules. | Nested item predicates over Arrow with sparse violations. |
| 0.11 | Detect a sequence gap and reconcile account counts and totals across Arrow batches. Repeat with a subclass (planned). | Ordered batches with group closures, wraparound, exact integer and decimal totals and an equivalent inherited schema. | 1M streamed events with sparse sequence and group-sum findings. |
| 0.12 | Compile an order model and check capabilities before validating records, Arrow and JSON. | Internal schema examples, adapter conformance cases, migration guide and installation matrix. | First and repeated reports for the same 1M orders on each route against 0.11. |
| 0.13 | Pass an order model to multiple readers and reuse a locked source for validation and normalization. | Lifecycle traces, independent cross-format reports, projected output, typed examples and migration cases. | First and repeated reports for 1M orders against 0.12.2, with reopening and normalization timed separately. |
| 0.14 | Export and reload an order contract, then validate records and equivalent columns. | Original installed export, hash, adapter matrix, Arrow IPC fixtures and independent expectations for 15D. | Artifact bytes to first report, separating load and preparation. Also measure columns against caller transposition under C6. |
| 0.15 | Validate the same orders using a Python contract, the same fluent schema in JavaScript and TypeScript. | Verified native route inventory and matched reports for later Arrow layouts. | Caller-owned Arrow JS table to report, including preparation and copies. |
| 0.16 | Author and exchange one order model, then validate and normalize equivalent records, columns, JSON and Arrow. | Frozen 0.15 fixtures, matched reports and typed offset-based outputs for 0.17. | Separate report-only scans, [normalization with explicit limits](../phases/0.16.md#benchmark-limits) and default-limit failures. Use 0.15 controls for existing routes. |
| 0.17 | Validate all five layouts and explicitly convert text views. | [Six-row order fixture](../phases/0.17.md#first-workflow), offset controls, scalar boundaries and malformed references. | [1M text views](../phases/0.17.md#measurements-and-handoff) from original input to report with 1,000 length failures. |
| 0.18 | Validate overlapping list ranges and report failures at each logical occurrence. | Shared-child and active-variant fixtures for encoded nesting. | [1M overlapping ListView rows](../phases/0.18.md#measurements-and-handoff) with 2M logical visits. Record physical slots and bytes separately. |
| 0.19 | Validate compressed nested data in its declared dictionary and run-end layouts. | Encoded and equivalent expanded fixtures for extension storage. | [1M orders in 1,000 runs](../phases/0.19.md#measurements-and-handoff) with 2M item visits and 100,000 findings. |

## 0.1.0 — strict primitive validation

**Outcome:** a small trustworthy validator for already-loaded Arrow-compatible data.

Implementation sequence, API baseline, protocol/ownership policy and gate evidence are specified in the [0.1 implementation plan](../phases/0.1.md). Work packages P01–P07 are reviewable increments of this release.

Scope:
- Define declarative Python schema compilation and native model for UInt8, UInt64, Float64; required and nullable fields, inclusive and exclusive numeric bounds (`Ge`, `Gt`, `Le`, `Lt`, inclusive `Range`), finite floats, and reusable positive/negative/nonnegative/nonpositive float aliases. Combine bounds at compilation. Use the documented 0.1 API and error-code baseline; finalize deviations in ADR-008 before release; see proposed [contract](../CONTRACT.md#basic-constraints-and-reusable-types).
- Normalize supported Python type annotations to canonical Licanius descriptors at schema compilation (`float` → `Float64` initially). Explicit widths remain available; aliases never cast or infer input representations. Introduce other Python aliases when their canonical types ship; see [annotation mappings](../CONTRACT.md#python-annotation-mappings).
- Exact ordered names and Arrow physical types; nullable metadata flags do not override declared value nullability. Never request a conversion schema or coerce. Accept conforming CPU Arrow array/stream capsules for record batches, tables and finite one-pass streams, consuming each stream to observed exhaustion. Chunked tables must be correct, with global row numbers; unsupported root struct shapes, encodings, producers and types reject. Direct Polars is a supported producer only after the conformance tests pass.
- Scalar Rust checks, deterministic ordered error prefix, checked exact counts and explicit budget (default 64 MiB, cap 100; preflight before export). No parallelism yet; keep scalar reference permanently.
- Define Python/native separation, typed immutable compiled schema, fail-safe error classes. Document copying at producer boundary vs no copying within consumer.
- Make schema mismatches actionable: explain expected and actual physical types, Python alias normalization, missing/extra/order mismatches, and valid explicit descriptor alternatives. Provide a metadata-only schema check (`check_schema`) with bounded deterministic details. Add a schema workspace estimate with an itemized native reservation and required bytes on budget failure when computable before consumption. Provide readable report summaries and `raise_for_errors()`.
- Decide project license, Python/package/platform support, Rust MSRV and ownership/publication setup; publish 0.1.0 only after those decisions.

Phase gates:
- **1A:** complete scalar oracle for all three types; boundaries (integer min/max, signedness mismatch, strict float, NaN/±inf), nullability, empty data, slices, multi-batch counts, schema mismatch, unsupported type, budget exact/one-byte-short. Prove `float` alias parity with `Float64`, including ranges, nullable annotations and physical-type rejection.
- **1B:** address identity for supported primitive buffers and validity bitmap; producer release called once on successful import, rejection, early failure and exception (including midstream failure); no retention after call. Verify the stable-buffer caller/producer contract and import behavior for shared writable backing. Native FFI invariants reviewed.
- **1C:** on three-column layouts, cap 100: bounded managed workspace target ≤ 64 KiB with single worker for 100K–5M rows; 5M valid and 1M all-invalid measured with PyArrow compute and native Polars baselines, plus sparse nullable and 10K latency on the fixed 0.1 protocol. No promised speed multiplier yet; report limitations.
- **1D:** build and install all eight CPython 3.11+ stable-ABI wheels in the [release matrix](../RELEASING.md#python-wheel-targets): manylinux/musllinux x86_64 and aarch64, macOS x86_64 and arm64, Windows x86_64 and arm64. Execute minimum/latest tested interpreters on each target where available (Windows ARM64 on 3.14), regular CI on CPython 3.11–3.14; test sdist build, version consistency, approved candidate bundle verification and PyPI publishing dry-run. Additional platform claims require actual execution. All U gates pass.
- **1E:** metadata-only checks identify schema mismatches without scanning rows or consuming one-pass sources; verify deterministic capped explanations and alias hints, including oversized unknown names/path rendering with exact mismatch count and budget boundaries. Estimated reservations match actual reservations for supported known configurations; test unknown estimates and budget exception details. Report summary and raising helper preserve exact counts, truncation, and default value privacy.
- **1F:** verify inclusive/exclusive lower and upper bounds, equal-to-boundary cases, integer extrema, adjacent representable floats, signed zero, nonfinite values, empty/contradictory intervals and combined rules. Prove alias/explicit-rule equivalence, deterministic primary errors and no separate full-data pass per compatible bound.

## 0.2.0 — fixed-width Python rows and basic optional coercion

Depends on 0.1.0. Outcome: a reusable validator for common numeric data and streaming sources.

The [0.2 implementation plan](../phases/0.2.md) resolves API signatures, exact row/coercion semantics, schema cache lifecycle, bounded serial execution, platform coverage and work packages P01–P07. Its [benchmark protocol](../PERFORMANCE.md#phase-02-performance-and-memory-gates) specifies evidence for 2A–2H.

Scope:
- UInt8/16/32/64, Int8/16/32/64, Float32/64, Bool; exact Arrow physical types. Require exact Float32 Python representability, finite floats, and bool-vs-int distinction.
- Enable built-in `int` → `Int64` and `bool` → `Bool` annotations, with fixed default width/signedness and exact Python value types. Explicit descriptors select other widths and unsigned types.
- Extend numeric comparison constraints to every supported width, add exact `Eq`/`Ne`, `MultipleOf` for integers and exact dyadic floating-point divisibility on represented values, plus reusable `PositiveInt`, `NonNegativeInt`, `NegativeInt` and `NonPositiveInt` aliases. Compile compatible constraints into a single validation plan.
- Exact Python dictionaries and one-pass iterable input with strict validation as the default. Missing, extra, wrong types and malformed records reported using the phase plan’s exact count and order rules; no dictionary key coercion or guaranteed free-threaded execution.
- Ship basic opt-in scalar coercion early, focused on text from user input and already-decoded JSON/CSV rows. `validate_rows(..., coerce=True)` checks converted native values and returns only a report; `coerce_rows(...)` explicitly returns normalized Python dictionaries on success, preserving the original input and reusing unchanged rows. Cover decimal integer/float strings, boolean text, integral finite float-to-integer, lossless integer-to-float, and explicit boolean 0/1; enforce existing bounds, finite values, precision, nullability and shape. Use a shared native text parser with a bounded token policy; define exact grammar, source-independent error codes and a numeric conversion oracle for raw text and decoded values in [the coercion contract](../CONTRACT.md#optional-coercion).
- Extend 0.1 finite one-pass stream ingestion to caller-controlled consumption limits; retain chunk offsets, global report counts and graceful exception/cleanup. Unbounded calls rely on the caller providing a terminating source. Optional `max_batches` for Arrow readers and `max_rows` for Python iterables enforce consumption limits with an explicit limit-exceeded exception and no partial success; see [the contract](../CONTRACT.md#02-streaming-limits).
- One immutable cached schema per model with explicit `clear_schema_cache()`; Arrow and row semantics share policy, not necessarily internal loops.
- Introduce the first portable serial optimization pass: downcast each Arrow column once per batch, borrow typed contiguous value/validity slices, and select typed bound/rule kernels outside the per-value loop. Use count reductions with a direct cap-zero route and collect bounded row-major samples only when needed. Keep the independent 0.1 row-wise scalar reference. Review avoidable schema-compatibility scratch on matching inputs; preserve the pre-export budget guarantee and full mismatch diagnostics.
- For exact Python dictionaries, iterate entries once, use verified schema-position lookup with small-schema linear and wide-schema compiled index fallbacks, and reuse schema-width missing/error scratch. Emit in schema order directly into the global bounded report; use specialized strict/report-only/output paths with no unnecessary boxing or normalization work. Bound retained compiled schema/key metadata and define cache invalidation.
- Provide `validate_row(row)` for strict-by-default one-record checks and explicit `Column("external name")` metadata for mapping Python field names to existing Arrow columns or Python dictionary keys without renaming data. Extend workspace estimates and mismatch explanations to the new type set and row path.

Phase gates:
- **2A:** independent reference tests for extrema, each width, Float32 representability and nullable/bool behavior; mixed-width 11-type schemas, 16+ fields; exact Python objects and one-pass iterator ownership. Test `int`/`bool`/`float` alias parity, Int64 overflow, bool/int non-substitution, `Annotated` constraints, optional unions, and mismatched Arrow physical types.
- **2B:** all fault/early-stop stream tests, batch partitions, empty batches, chunk/slice parity and global counts. Test zero, below/exact/over-limit finite inputs and endless sources with limits, including empty batches and producer errors on the end-of-stream probe. Verify exactly-once release and no partial success on limit failure. Budgets bound library-controlled workspace, with no unbounded queue.
- **2C:** cap 100 fixed schema workspace ≤ 64 KiB single-threaded Arrow; row path bounded by schema/report not N, documented exact capacities per mode. Run 500K Python dict comparisons to Pydantic/msgspec per-row and bulk; verify strict guard differences, GC and retained output.
- **2D:** all U gates pass, with API and support matrix updated; dependency-free row tests run on every wheel target, including Windows ARM64 (Arrow support remains separately gated). Update the sole root/PyPI README, verify all examples using installed artifacts, and regenerate and review Arrow, Python-row and coercion performance/memory graphics per the [0.2 README checklist](../phases/0.2.md#8-readme-and-benchmark-graphics-mandatory-release-deliverable).
- **2E:** single-row validation matches a one-row batch, including invalid shape/value cases and budgets. External-name mappings reject collisions at compile time and preserve source names, exact field policies, original data identity, and deterministic diagnostic order.
- **2F:** coercion off/on acceptance and independent-oracle parity for every supported width, boolean, signs/whitespace, empty/oversized/malformed strings, overflow, fractional/lossy conversion, nonfinite/precision and nullability; no arbitrary conversion callbacks or input mutation. Verify cap/order, budget preflight, unchanged list/row identity, partial conversion copy-on-write and no normalized output on invalid batches. Benchmark report-only vs retained output for 100K/500K correctly typed, 10% converted, all-string and repeated/unique-token rows, including applicable lax Pydantic and msgspec semantics; separate native scratch from Python output/RSS.
- **2G:** every numeric width supports comparison and equality rules, and supported divisibility rules match an independent oracle, including negative values, zero, invalid divisors, extrema and floating-point representation boundaries. Document the precise floating-point multiple-of policy and test common decimal-looking values. Verify equivalent Arrow, Python row and opt-in coercion results, alias expansion, and measured combined-rule overhead.
- **2H:** implement and measure the portable serial and dictionary execution foundations in [the optimization inventory](../OPTIMIZATIONS.md#02--portable-serial-and-python-row-foundations). Compare the 0.1 installed wheel, scalar oracle and optimized serial route on empty/10K/1M/5M inputs, caps 0/1/100, valid/dense/sparse failures, nulls and one/three/11+ fields. Show typed dispatch is pre-loop, exact primary codes/prefix survive, and scratch does not grow with rows. Benchmark narrow/wide, ordered/reordered dictionaries and cache lifetime; preserve ownership and budget failure behavior. Record isolated changes and any regression, with no fixed speed multiplier for this gate.

## 0.3.0 — measured native parallelism and fused numeric kernels

Depends on 0.2.0. Outcome: competitive throughput without a dataset-sized mask.

The [detailed 0.3 implementation plan](../phases/0.3.md) specifies additive APIs, call-owned worker lifecycle, exact summaries, portable SIMD policy, seven work packages, benchmark/README deliverables and release gates. The Phase 0.3 features are implemented in the repository build. Release acceptance is open and 0.2.0 is the frozen published baseline.

Scope:
- Fused type-specialized null/range/finite checks; native parallel partitioning, adaptive work estimates and serial threshold.
- Build on the 0.2 typed column engine, which already implements portable full-domain integer/Bool shortcuts, one-sided and inclusive/exclusive two-sided bounds, finite ordered float comparisons, count reductions and bounded tile sampling. Tune specialized variants, validity-density handling, SIMD and checked worker partition totals. Full-domain floats still require finite checks.
- Offset-aware bitmap words, all-valid/all-null/sparse/mixed paths and tile-based diagnostic collection; avoid allocating expanded masks. Integer bound specialization and wrapping-safe comparisons with independently proven equivalent edge behavior.
- Count by tiles, inspect only failing tiles that can improve a bounded row/field prefix, then count the rest without detail work. Use reusable preallocated partition samples and in-place ordered merge for small caps. Consider bounded register/stack failure masks and narrow-lane counters only after parity and measured benefit.
- Portable scalar fallback; runtime-selected SIMD only on proven supported instruction sets. ARM NEON and x86 AVX2 are targets, AVX-512 optional only with hardware parity and measured benefit. Never require the developer's host CPU flags in a public wheel.
- Add `workers=1` to Arrow validation (ceiling 1–64), report effective workers and actual SIMD backends; GIL released only while safely owned native buffers are scanned. Python rows remain serial; workers are call-owned by default. Persistent reuse is research until separately evidenced and approved.
- Estimate touched bytes by predicate, physical width, validity and actual layout, not solely row count. Create workers lazily, reuse scratch within a call and join before releasing input. Measure small/chunked inputs, cold/warm execution, concurrent calls and bandwidth saturation; avoid oversubscription. Reserve an explicit bound before export; use a documented serial fallback for large detail caps.
- Extend workspace estimation to requested/effective workers and scheduling assumptions. Offer opt-in `summarize=True` exact grouped failure counts on Arrow and Python record/coercion paths, independent of the sampled detail cap. Keep sampled row indices bounded; no complete invalid-row mask/list or implicit partitioning.

Phase gates:
- **3A:** byte-for-byte diagnostic/count parity against scalar across 1/2/4/8 requested workers, repeated runs, partition changes, bitmap offsets 0–63, sparse/dense/null/NaN cases, SIMD vector boundaries and tails. Test fallback and every advertised backend on real hardware.
- **3B:** no N-proportional scratch on ordinary numeric path; cap 100 and ≤8 workers, three columns target ≤ 128 KiB managed. 100M rows stress test (or documented dedicated suitable runner) and large/small workspaces; exact budget boundaries.
- **3C:** run at least 3 fresh-process repeats for 5M valid and 1M all-invalid, plus nullable/sparse/100M and 10K latency. Target 2× lower median latency than the preregistered PyArrow compute baseline on the 5M valid UInt64/UInt8/Float64 Arrow workload (P-5M-valid, one requested Licanius worker, cap 100, exact count), and ≥1.5× lower median latency than 0.2.0 scalar on the same workload with four requested workers. Report the matching Polars comparison too, under the fixed protocol in [PERFORMANCE.md](../PERFORMANCE.md#phase-03-performance-target). No >15% repeatable regression on established primary workloads without documented approved tradeoff; record ceiling/memory bandwidth and overhead.
- **3D:** all U gates pass; release wheels portable, SIMD backend and effective worker count reproducible.
- **3E:** estimate bounds cover supported worker configurations and explain input-dependent uncertainty. Opt-in aggregate counts match the independent oracle at every worker count and cap, including cap zero; verify deterministic presentation, checked overflow, budget boundaries, and overhead with summaries enabled and disabled.
- **3F:** additive public options/metadata and defaults work; reject invalid options and known insufficient workspace before source access, prove call-owned partitions join and producer callbacks run outside worker scans, preserve serial Python row behavior, ownership, stream/limit and exact report semantics.
- **3G:** execute the [kernel and scheduling optimization matrix](../OPTIMIZATIONS.md#03--specialized-kernels-parallelism-and-build-tuning), including a portable-vs-explicit-SIMD ablation, domain skips, sparse/all-valid/all-null bitmap decisions, tile sizes and prefix merges, 1/2/4/6/8/12 requested workers where hardware permits, cold/warm pools and repeated/concurrent calls. Include a matched streaming-reduction bandwidth reference and diagnostics on/off. Retain only measured optional tuning, and preserve the fixed 3C target. Rerun the published 0.2 strict Python valid/invalid/missing/null/mixed baseline and summary-on/off comparisons; refresh README, static and interactive charts with equivalent workloads and explicit fail-fast/output differences.

## 0.4.0 — encoded Arrow and large error budgets

Depends on 0.3.0. Outcome: validate physical compression directly and collect globally bounded reports.

The [0.4 implementation plan](../phases/0.4.md) documents the API, supported layouts, failure and ownership rules, checked reservations, and acceptance gates. Its [benchmark protocol](../phases/0.4.md#6-benchmark-protocol) defines the release evidence against published 0.3.0.

Scope:
- Explicit Arrow storage markers for dictionary and run-end encoding over existing fixed-width scalars, including mixed flat and encoded columns. Preserve logical nulls, exact counts and summaries across slices, batches and workers. Reject incompatible or malformed storage explicitly.
- Count by clipped run length and check dictionary values on reference. Use bounded outcome caches and schedule encoded work using physical runs and key traffic. Borrow buffers throughout the scan.
- Reserve one call-wide native sample buffer for large `max_errors`, compute exact partition quotas and fill the ordered prefix. Keep one-pass stream consumption and account for Python report construction separately.

Phase gates:
- **4A:** independent encoded-vs-flat oracle for logical counts, summaries and prefixes across declared widths, slices and chunks. Require raw C Array and C Stream preflight, exactly-once cleanup, nullability flag parity and detection of encoded child extensions. See the [required ingestion regressions](../phases/0.4.md#required-4a-ingestion-regressions).
- **4B:** large-report capacity scales as O(K + W + F + bounded cache). Test exact budgets and prefix at worker requests 1/4/8 for 1M all-invalid rows with cap 100K and 100 rows with cap 1M. Prove bounded scratch without logical expansion and itemize Python report allocations.
- **4C:** measure 20M logical run-end rows with 1K runs and 5M dictionary rows against prepared flat equivalents. Record physical work and bytes, slower cases and inherited regressions against 0.3.0. Repeat on two hardware families before claiming SIMD portability or cross-family performance.
- **4D:** all U gates pass; storage descriptors remain opt-in and unsupported encodings explicit.
- **4E:** verify dense/cache/collision cases and unused dictionary values, small vs large cap crossover with exact disjoint quotas, in-place reuse, and physical-work scheduling. Compare cap 0/100/4096/100K/1M, short inputs with oversized caps, sliced runs and distributions around cache capacity; prove checked counts and complete ordered prefix without expansion. See [encoded and report optimizations](../OPTIMIZATIONS.md#04--encoded-layouts-and-large-reports).

## 0.5.0 — strings, binary and scalar constraints

Published on December 4, 2026 (December 5 UTC). The release record includes the tagged build, installed-wheel checks, and independently verified registry artifacts. [0.5.0 release record](../releases/0.5.0.md#distribution-and-compatibility)

Depends on 0.4.0. Outcome: validate common text and binary fields in Arrow and Python rows with familiar declarative rules.

The [0.5 implementation plan](../phases/0.5.md) specifies declarations, strict input semantics, resource limits, work packages and release evidence against published 0.4.0.

- Support flat Arrow `Utf8`, `LargeUtf8`, `Binary` and `LargeBinary` with borrowed buffers. The Python aliases `str` and `bytes` select 32-bit offsets for Arrow. Both widths use exact Python `str` or `bytes` values on record paths. Variable-width encodings and views remain outside this phase.
- Add code-point, byte and binary lengths, literal text predicates, `NonEmptyStr`, `NotBlank()` and bounded `Pattern` search and full matching.
- Add exact `OneOf` membership, including sets declared from enum values, and offline `Email()`, `Url()` and `Uuid()` syntax checks. Preserve strict defaults and the existing fixed-width coercion matrix.

Phase gates:

- **5A:** verify both offset widths, alias/type parity, malformed layouts and UTF-8, nulls, slices, chunking and exactly-once ownership for C Array and C Stream.
- **5B:** prove bounded prepared rules and checked call reservations, then execute the [benchmark protocol](../phases/0.5.md#7-benchmark-protocol), including installed-wheel regression controls against published 0.4.0.
- **5C:** pass all U gates on the declared release matrix and publish supported representations, grammar, precedence, limits and release evidence.
- **5E:** prove length, literal, nonblank and regex semantics against an independent oracle, including Unicode, composition, error ordering and adversarial inputs.
- **5F:** prove membership, enum and format semantics against independent fixtures, including canonical values, grammar and variant boundaries, resource limits and unchanged inputs.

## 0.5.1 — faster text validation for Python records

Published on December 5, 2026. The tag workflow and public installation and documentation smoke test passed. All nine PyPI distributions and both crate archives were independently verified. [Release record](../releases/0.5.1.md#distribution-and-compatibility)

Ship the measured short-string Unicode reader and bounded full-string regex matcher as a compatibility-preserving patch to Phase 0.5. On Apple M4 Pro, the candidate must beat both Pydantic and published 0.5.0 on eight Python record cases covering usernames, multibyte text and wider mixed records. The shared Arrow matcher has its own full-match speed target. The plan also gates regressions in record and Arrow validation, matcher fallback, schema compilation and workspace, with selected repeats on Linux x86-64. [0.5.1 performance gates](../phases/0.5.md#4-pass-the-expanded-performance-gates)

## 0.6.0 — native flat JSON validation

Published on December 7, 2026. [Release verification and artifact evidence](../releases/0.6.0.md#publication)

> **User story** As a pipeline engineer ingesting JSON orders, I want to validate an array of records directly and request normalized rows when I need them so I can catch bad records before loading data and preserve exact order IDs.

Build on 0.5.1 and the existing scalar coercion path. Validate a single JSON array against a flat record schema. An explicit normalization call can return canonical rows. The [0.6 phase plan](../phases/0.6.md) documents the candidate API contract, framing and resource limits, and records the installed workflow, work packages and 6B benchmark protocol.

- Use released text, Boolean and numeric descriptors for flat JSON objects. Preserve raw integer lexemes and follow the [numeric conversion contract](../CONTRACT.md#numeric-conversion-conformance-matrix). Declared external keys are required. A present JSON null requires declared nullability.
- Keep validation strict by default. Coercibility checks and normalized output require explicit requests. Report undeclared keys as ordered findings and raise document errors for duplicate keys, including inside ignored values. Bound parser depth, tokens, records and per-record duplicate tracking. Account for source bytes, managed parser scratch and normalized output separately. Return normalized rows only after the entire document passes.
- **6A — correctness.** Compare strict and coercing results with the independent scalar oracle. Cover strict numeric token mismatches, non-object array elements, missing keys and explicit nulls, unsupported descriptors and all scalar conversion boundaries. Verify ordered findings for unpaired surrogate escapes in declared text values and for undeclared keys. Confirm that later rows are examined and that unpaired surrogate escapes in keys raise a document error. Exercise paired escapes, malformed escapes, invalid UTF-8, duplicate keys and trailing input. Check exact counts and capped order, exact and one-over `max_rows` in both modes, and immutable input and output ownership, including cleanup on late validation and limit failures.
- **6B — performance and memory.** Use the [1M-order strict report-only primary case](../phases/0.6.md#4-primary-benchmark-and-controls). Compare 100K/500K/1M text-heavy inputs with Python JSON decoding plus installed Licanius and applicable typed JSON peers under matched semantics. Measure normalization separately. Record throughput, input bytes, parser scratch, returned output and sampled RSS. Use the published 0.5.1 wheel for inherited row and coercion regressions and run U4's workspace cases. Apply U1–U9.

## 0.7.0 — nested validation across Python, Arrow and JSON

> **User story** As an engineer processing nested orders, I want to reuse one schema across Python records, Arrow batches and JSON so I can apply the same rules and locate a failing product by its path.

Build on released scalar schemas and the 0.6 JSON reader. Validate supported nested records with one reusable schema and provide explicit normalization for Python and JSON. The [0.7 phase plan](../phases/0.7.md) specifies the source matrix, finding order, installed workflow, work packages and primary benchmark.

- Introduce reusable nested `ValidationModel` declarations as field annotations (`address: Address`, `products: list[Product]`), including repeated references to the same model and acyclic forward annotations. Support fixed-schema nested models and TypedDict declarations as Arrow `Struct` and exact Python dict values. Map `list[T]` to standard Arrow `List<T>` with 32-bit offsets and exact Python list values. Compile each reusable descriptor once; no per-value model construction. Support multidimensional lists, lists of nullable models, nullable lists and nullable nested structs; recursively normalize descriptors, with alternative offset widths and unsupported types explicit. See the [nested model contract](../CONTRACT.md#nested-models-07).
- Extend min/max/exact length to each list dimension and `Annotated` constraints to individual items and nested fields; support local external names via `Column` at every struct level. Define deterministic segment-based paths, nested value/shape/container failures, exact counts/order and bounded depth, metadata and diagnostics. Keep strict/report-only source identity; explicit nested coercion normalizes supported scalar leaves with copy-on-write ancestor containers, no partial output and unchanged subtree reuse.
- Extend the 0.6 native JSON APIs to fixed-schema nested objects and homogeneous lists. Check required keys and duplicates at every object depth, preserve raw integer lexemes and scalar token kinds, and reuse aliases, nullability, list lengths and item rules. Bound parser and traversal scratch and return normalized rows only after complete successful validation. [Nested JSON scope](https://github.com/eddiethedean/licanius/issues/88)
- Gate **7A:** independent nested oracle, empty/sliced/chunked values, 32-bit offsets and explicit rejection of other list layouts, safely allocated malformed metadata, parent/child nulls, deterministic paths, recursion depth, list length and annotation parity. Ownership and bounded diagnostics, including oversized paths.
- Gate **7B:** budgets cover depth, metadata and algorithm scratch; no expanded collection dataset or unbounded per-value allocations. Measure representative nested shapes, depths/cardinalities, valid/invalid workloads and applicable baselines in bytes/s and rows/s.
- Gate **7C:** all U gates pass; supported shapes, representations and limitations documented.
- Gate **7D:** run the [installed order workflow](../phases/0.7.md#3-installed-order-workflow), with model and equivalent nested TypedDict declarations, single row, many rows and Arrow parity. Test reused submodels, resolved forward references, multidimensional lists, per-element rules, aliases/collisions at each level, missing/extra fields, null containers vs null items, structural preflight, unsupported/recursive schemas and cyclic data handling, depth/budget boundaries and exact capped nested paths across workers/chunks. Verify strict/report-only identity and nested coercion copy-on-write/atomicity; no callbacks.
- Gate **7E:** run the [nested benchmark protocol](../PERFORMANCE.md#nested-model-benchmarks-07) against Pydantic BaseModel, Pydantic TypedDict and msgspec for equivalent Python inputs, plus applicable Arrow/Polars checks on native buffers. Measure full-call latency, logical child values/records, managed workspace invariance at fixed depth/schema/cap/workers, sampled RSS and retained normalized output. Use independent reference counts and matched semantics; no speed target assumed.
- **7F — nested JSON.** Verify the 7D order model against equivalent strict and explicitly coercing Python and raw JSON inputs. Check nested duplicates, malformed and trailing input, required keys, aliases, escapes, exact integer lexemes, depth, token and record limits, and late failures with no normalized result. Verify bounded scratch at fixed schema/depth/cap and parser limits. Run the [500K-order primary comparison](../phases/0.7.md#5-primary-benchmark-and-regression-controls) against matched Python decoding plus validation, with separate report-only, retained-output and RSS measurements.

## 0.8.0 — strict Arrow temporal and decimal validation

> **User story** As a financial data engineer, I want to check Arrow temporal and decimal columns against their declared units, timezones, precision and scale so I can enforce ledger rules on exact amounts and timestamps.

The [0.8 plan](../phases/0.8.md) pairs a timestamp and Decimal256 ledger workflow with the native and Python support tables, error policy, and acceptance gates. The [0.8.0 release record](../releases/0.8.0.md) tracks installed-artifact verification and release evidence.

Review date, time, timestamp and duration metadata and value domains first, then calendar intervals and their component rules, then decimal widths and exact rules. Assemble the published support table and rerun the full type family on the installed wheels in 8B.

- Cover Date32, Date64, Time32, Time64, timestamps, durations, all three calendar interval forms, and Decimal32, Decimal64, Decimal128 and Decimal256. Specify exact units, timezone metadata, precision and scale, and the acceptable parameter domains for each layout. Define calendar interval component rules independently of elapsed-time ordering.
- Apply comparison, membership and divisibility where their semantics are defined. Document exact Python representations and their supported ranges, including the Date32 mapping for `datetime.date`. Preserve the full native Arrow domains even when a Python scalar mapping covers fewer values. Reject implicit unit, timezone, precision and scale changes.
- **8A — correctness.** Verify all temporal units and widths, date and leap boundaries, whole-day Date64 values, time-of-day bounds, negative epochs, interval components and timezone metadata. Use a lossless oracle for decimal precision, scale, sign, extrema and rules through Decimal256. Cover nulls, checked overflow and deterministic primary findings. Reject unsupported rules or representations explicitly.
- **8B — release evidence.** Verify strict native ingestion and rule coverage on installed Python wheels. Run the [1M-row ledger benchmark and controls](../phases/0.8.md#5-primary-benchmark-and-controls). Measure full-call and rule costs by width and unit, mixed-invalid inputs, compilation, managed workspace and RSS. Apply U1–U9. Carry the same layout fixtures forward to Node acceptance in 14E.

**0.8.1 patch.** The release speeds up exact Python decimal validation for domain-only fields, standalone nonnegative bounds and steps of five coefficient units. See the [release evidence](../releases/0.8.1.md) and [qualification gates](../phases/0.8.1.md#acceptance-gates).

## 0.9.0 — explicit Arrow text conversion

> **User story** As a data engineer receiving Arrow columns as text, I want to check whether values convert exactly and request typed output when needed so I can identify invalid tokens before loading the batch.

Check which Arrow text values can convert to supported scalar targets, or request typed Arrow output using the same exact conversion rules. Build on released scalar parsers and borrowed Arrow string buffers.

The [Phase 0.9 plan](../phases/0.9.md) describes public routes, the installed order example and the supported conversion matrix. Its boundary fixtures and evidence requirements form part of 9A–9C.

- Provide a report-only path over supported UTF-8 and Large UTF-8 buffers. Keep strict `validate_many` on exact physical types. Separately request a typed Arrow table under documented output limits. Treat invalid tokens as validation failures and return no partial normalized result. Verify sources stay immutable and converted output owns its allocated buffers. [Typed output scope](https://github.com/eddiethedean/licanius/issues/91)
- Add locale-independent text conversion for a documented subset of dates, timestamps and fixed-scale decimals. Use the same grammars for these targets in the explicit Python, JSON string and Arrow text paths. Declare the accepted date and timestamp forms, exact unit and timezone requirements, and exact decimal precision and scale. [Temporal and decimal text conversion](https://github.com/eddiethedean/licanius/issues/92)
- **9A — correctness and ownership.** Verify both calls via C Array and C Stream against the scalar oracle and [numeric matrix](../CONTRACT.md#numeric-conversion-conformance-matrix). Check mixed strict and converted fields, nulls, malformed layouts and tokens, exact values and float bits, error precedence, summaries and capped order across slices, chunks and workers. Require atomic failure, checked workspace and cumulative output limits, and exactly-once release through the last shared view. [Required boundary tests](../phases/0.9.md#required-boundary-tests-for-9a)
- **9B — performance and memory.** Run the [primary benchmark and regression controls](../phases/0.9.md#6-primary-benchmark-and-controls) and 100K/1M/5M repeated and unique tokens with valid, sparse-invalid and all-invalid inputs. Compare report-only and retained output separately with applicable PyArrow or Polars baselines. Distinguish converted buffers, pinned source storage, managed scratch, producer memory and sampled RSS. Disclose failure policy and representation differences. Apply U1–U9.
- **9C — exact temporal and decimal parsing.** Use an independent oracle for [grammar and boundary fixtures](../phases/0.9.md#3-exact-rich-text-grammar), including leap dates, signed epochs, offsets, precision, scale and overflow. Verify strict and unsupported route preflight, nested Python and JSON behavior, and exact values across shared domains. Arrow preserves nanoseconds. Python `datetime` routes reject out-of-domain values atomically. Require report and normalization parity for each output domain and measure their costs separately.

## 0.10.0 — typed row predicates

> **User story** As an engineer validating orders, I want to compare fields within a row or within the same product item so I can flag the exact item where the shipped quantity exceeds the ordered quantity.

Build on compiled scalar and nested schemas. Express typed comparisons and compound predicates between fields of the same row, including nested struct fields and sibling fields of the same list item.

The [Phase 0.10 plan](../phases/0.10.md) defines the public declarations, installed order workflow, exact operand matrix, route support and release evidence.

- Resolve typed field paths and external aliases at compilation. Define compound outcomes for nullable and unavailable operands, with one bounded finding per failed declaration at the row or item path. Preserve independent leaf findings and existing explicit conversion semantics.
- Bind each list rule to a single explicitly declared list of structs. Evaluate each present item at its logical position and reject ambiguous or cross-list references at compilation. [Nested field and list-item predicates](https://github.com/eddiethedean/licanius/issues/93)
- **10A — correctness.** Verify operand compatibility, compiler limits, null and invalid-operand semantics, exact counts, overflow, summaries and mixed-scope ordering against an independent oracle. [Compilation and evaluation cases](../phases/0.10.md#3-evaluation-and-report-order)
- **10B — resources and release.** Verify checked workspace and ownership on the supported routes, compare fused and scalar results, and run the [primary benchmark and regression controls](../phases/0.10.md#6-primary-benchmark-and-regression-controls) and U1–U9.
- **10C — nested scope.** Verify aliases, null parents and items, empty and unequal-length lists, rejected scope crossings, and logical binding across slices, chunks and workers. Preserve the [mixed item and leaf prefix](../CONTRACT.md#list-item-predicate-findings-010) across supported input and explicit normalization routes. Account for compiled paths and bounded per-item scratch without flattening input.

## 0.11.0 — ordered dataset validation

> **User story** As a data engineer processing an ordered event stream, I want to check sequence continuity and exact group totals across Arrow batches so I can detect gaps and reconcile groups that span batch boundaries.

Carry bounded state across strict CPU Arrow batches for monotonicity, exact integer steps, and exact grouped count and sum bounds over verified ordered keys. The [Phase 0.11 plan](../phases/0.11.md) specifies the declarations, input routes, installed event workflow and evidence.

- Support nondecreasing and strictly increasing checks and mathematical sequence steps across batch boundaries. Attribute failures to the later logical row. Verify lexicographic key order and check sums over fixed-width integers and decimal coefficients. Attribute group bounds to the last row of a verified group. Reserve accumulator capacity for the full supported row and value domains. [Sortedness and sequence continuity](https://github.com/eddiethedean/licanius/issues/85)
- **11A — correctness.** Match an independent oracle across slices, batches, empty batches and worker settings. Cover ties, nulls, gaps, signed and unsigned wraparound, key reversals, exact sums beyond input width, cancellation and mixed-scope capped findings. [Required cases](../phases/0.11.md#5-acceptance-gates)
- **11B — resources and release.** Verify exact-fit and insufficient budgets, bounded state as row and group counts grow, and prompt batch release. Run the [primary workload and regression controls](../phases/0.11.md#6-primary-benchmark-and-regression-controls) with equivalent SQL or Polars comparisons where applicable. Apply U1–U9.

### Model inheritance

> **User story** As a schema author, I want to subclass a shared event model, keep its aliases and constraints, and override or add fields without repeating the whole schema.

- **11C — model inheritance.** 0.11.0 supports root and nested subclasses. Follow the [verification plan](../phases/0.11.md#implementation-sequence-after-approval) to verify [field precedence](../phases/0.11.md#multiple-inheritance-fixtures), independent snapshots and equivalent validation against direct declarations. Test a [base and child together](../phases/0.11.md#nested-envelope) on Python, JSON and Arrow. See the [published artifact verification](../releases/0.11.0.md#publication).

## 0.12.0 — validation engine and Python adapters

The complete Phase 0.12 distribution set shipped in [0.12.1](../releases/0.12.1.md#publication) after the [partial 0.12.0 publication](../releases/0.12.0.md#publication). [0.12.2](../releases/0.12.2.md#publication) is the baseline for Phase 0.13.

> **User story** As a Python developer, I want to install only the formats I use, check whether each can run my rules and handle their reports with the same code.

The [0.12 implementation plan](../phases/0.12.md) breaks the [architecture redesign](../ADAPTERS.md) into [16 work packages](../phases/0.12.md#3-work-packages) with dependencies, acceptance criteria and release evidence. Define the internal schema description and adapter protocol first. Extract the format-independent Rust engine, then split the Python interface and native adapters. Keep public runtime schema compilation, contract serialization and loading in 0.14. No new input formats or Arrow layouts are required for 0.12.

- **12A — architecture and portability.** Verify the [SOLID design checks](../ADAPTERS.md#solid-design-checks). Build a Rust engine consumer without Arrow or Python. Compile schemas independently of format support, isolate native ownership and demonstrate that replacing one provider leaves the others unchanged.
- **12B — adapter conformance.** Exercise typed records, Arrow and JSON operations against the shared independent oracle. Verify capability checks, deterministic reports, explicit unsupported outcomes without source access, strict defaults, opt-in normalization, atomic failure and existing ownership and limit rules.
- **12C — performance and resources.** Compare first and repeated scans with installed 0.11 artifacts. Record preparation costs, managed reservations, retained plans, sampled RSS and combined installation footprint. Verify exact-fit and insufficient budgets and exactly-once Arrow cleanup.
- **12D — distribution and migration.** Verify the pure Python interface, required records adapter, optional extras and shared crates. Rehearse coordinated releases, dependency failures and upgrades. Demonstrate a benefit and tested migration for each breaking change. Apply the [migration and acceptance gates](../ADAPTERS.md#migration-and-acceptance-gates) and U1–U9.

## 0.13.0 — reader-first Python API

> **User story** As a Python developer, I want to pass one model to any compatible reader, wrap my own source with a context manager and request normalized output explicitly.

**Published December 21, 2026 UTC.** All 34 distribution files were independently verified against the release manifest. [Publication record](../releases/0.13.0.md#publication)

The [implementation baseline](../phases/0.13.md#implementation-decisions) defines the [breaking API](../READERS.md). [ADR-045](../DECISIONS.md#adr-045--2026-12-18--phase-013-implementation-baseline) records the design decisions. The [0.13.0 release notes](../releases/0.13.0.md) cover the reader API and its known limitations. The phase record tracks [gate evidence](../phases/0.13.md#completion-evidence). Make the reader the public adapter. Accept a model class or an optional compiled snapshot. Support base models everywhere and expose adapter-specific types in the typed reader modules. Remove the old execution entry points without a compatibility period.

- **13A — declarations and typing.** Verify mixed declarations, parameterized constraints, adapter boundaries, inheritance, exclusions and per-model extra policies against independent schema expectations and plugin-free typing examples. Check [reader settings](../READERS.md#reader-settings) for frozen construction, scalar constraints, inherited validation and replacement.
- **13B — lifecycle.** Prove exactly-once cleanup, lazy instance state and repeated operation semantics for all four reusable and reopenable combinations, including custom readers.
- **13C — cross-format behavior.** Verify strict base rules across records, JSON and Arrow. Keep [ordered dataset rules and summaries](../phases/0.13.md#p02--ordered-rule-and-summary-boundaries) where 0.12.2 supports them and reject the rest before acquisition. Check opt-in conversion, projection, atomic normalization and embedded JSON in Python records with exact bounded reports.
- **13D — ownership and cost.** Measure cold and repeated calls against installed 0.12.2 routes. Verify preflight reservations, failure cleanup, source immutability and output ownership.
- **13E — distribution and migration.** Verify custom reader settings in a base install, direct imports, extras, typed examples, clean builds, the removal of legacy routes and an upgrade guide on installed artifacts.

See the [reader API follow-ups](../../ROADMAP.md#reader-api-follow-ups) for work outside these gates.

## 0.14.0 — portable validation contracts

> **User story** As a pipeline maintainer, I want to export a versioned validation contract and load it in another job so I can deploy the same field definitions and rules across environments.

Save and reuse a compiled validation schema across deployments. The [portable contract guide](../guide/CONTRACTS.md) covers the Python API. The phase plan records the [version 1 format](../phases/0.14.md#portable-artifact-version-1), [limits](../phases/0.14.md#limits-and-failure-behavior) and [work packages](../phases/0.14.md#work-packages).

- Specify exactly which released rules the artifact represents. Preserve effective field order, field identities and all input and output names defined by 0.13, extra and exclusion policies, supported format declarations, nullability, nested paths, physical layouts and lossless literal parameters, including UInt64 and supported decimal parameters. Reject unsupported artifact versions, declarations and rules explicitly.
- Add an explicit runtime schema compiler for ordered scalar descriptors with source names, physical types, nullability and supported constraints. Use the same immutable validation plans as class declarations and artifact loading for equivalent schemas. [Runtime descriptors](https://github.com/eddiethedean/licanius/issues/74)
- **14A — artifact parity and loading limits.** Use installed artifacts to verify round trips of compiled declarations, model names, exact type parameters, accepted inputs, exact counts and capped findings. Exercise the library loader directly with encoded and nested schemas in scope, malformed or unsupported artifacts, byte and depth limits, and exact-fit and one-byte-short workspace budgets. Verify export rejects declarations that exceed the compiler ceilings after expansion. Verify checked allocation during parsing and compilation and failure without a partial schema. Load the same supported artifact in records-only and full installations. Distinguish unknown declarations at load time from an installed adapter lacking a capability at execution. Report loading and validation costs separately.
- **14B — shared fixture.** Export the [shared-order-model artifact](../CONTRACT.md#portable-contracts-014) using the installed 0.14 release. Retain the exact bytes and hash, exporter version, Arrow fixtures and independent expected results for 15D. Apply U1–U9.
- **14C — runtime compiler parity and limits.** Verify the runtime model name survives export and load. Verify equivalent class, runtime and loaded scalar declarations agree on acceptance, exact counts, capped order and managed validation reservations. Exercise checked compile-time allocation through the direct compiler with exact-fit and one-byte-short workspace budgets, as in 14A for artifact loading. Verify that budget failure returns no partial plan and that a retry with sufficient workspace succeeds. Check repeated plan reuse and rejection of duplicate names, invalid or unsupported descriptors and oversized metadata before source access.
- **14D — columns reader.** Ship `lc.columns.read()` for one mapping of column names to equal-length sequences as the native `licanius.columns` adapter, required by the `licanius` facade. Meet gates C1–C6 of the [columns reader plan](../phases/columns-reader.md), including transposition parity with records and a columns-only install. [ADR-047](../DECISIONS.md#adr-047--2026-12-19--ship-the-columns-reader-in-014)
- **14E — Python packaging.** Ship `licanius.api`, `licanius.records`, `licanius.columns`, `licanius.json` and `licanius.arrow` with matching standalone imports. Verify the [installation and migration matrix](../phases/0.14.md#installed-acceptance-matrix), including existing requirement spellings, shared identities and facade removal.

## 0.15.0 — Node.js Arrow validation

> **User story** As a Node.js developer, I want to define models in JavaScript or TypeScript, or reuse a Python contract, and validate Arrow IPC data, supported Arrow JS tables, JavaScript records and JSON.

Validate an Arrow pipeline on Node with the same portable schema and Rust rules as Python. Build on 0.14 portable contracts and ship the typed npm API, native Node-API addon, CPU Arrow IPC, supported Apache Arrow JS tables, plain JavaScript records and UTF-8 JSON together.

[Published December 24, 2026 UTC](../releases/0.15.0.md#publication). The [0.15 phase plan](../phases/0.15.md) records the synchronous API, ownership contract, Node support matrix and release criteria. The [public verification](../releases/0.15.0.md#public-verification) includes the unchanged 14B fixture and clean installs.

The six Python distributions and three Rust crates shipped at 0.15.0 with the npm package, as recorded in [ADR-056](../DECISIONS.md#adr-056--2026-12-23--coordinated-0150-release). The Python packages include records and JSON reader optimizations and keep the 0.14 reader API and contract format.

- Accept uncompressed Arrow IPC streams and a declared subset of Arrow JS tables. Preserve exact physical type checks and numeric parameters, checked workspace reservations, counts and ordered capped findings. Use BigInt for exact report counts and row positions.
- Extend the [Arrow coverage matrix](../../ROADMAP.md#full-arrow-type-coverage-before-10) from Python to Node. Require independently verified IPC coverage for every inherited strict Arrow layout. Verify declared table layouts separately and record producer, transport and validator limitations.
- **15A — correctness and ownership.** Verify the installed Node path against an independent oracle and matched Python fixtures. Cover full-width extrema, logical nulls, malformed/unsupported input, cap zero, and exact-fit and one-byte-short budgets. Verify source immutability and lifetime/cleanup.
- **15B — performance and memory.** Measure 100K/1M/5M Arrow rows with matched valid and invalid cases. Measure the IPC and Arrow JS routes from caller input to report, including any conversion, encoding, copying and decoding. Record copied bytes, managed workspace, retained input and sampled RSS separately. Use the [installed Node benchmark protocol](../phases/0.15.md#performance-and-resource-evidence).
- **15C — packaging and publication.** Apply U1–U6 and the [npm equivalents of U7–U9](../RELEASING.md#planned-npm-release-gates). Apply U1–U9 to the Python distributions and Rust crates under the [coordinated release checks](../RELEASING.md#dotted-python-packages-from-014), including upgrades from 0.14.0. Install the exact candidate npm tarball and verify the addon, TypeScript declarations and public examples across the declared matrix. Record hashes and dependencies, complete versioned npm documentation, and rehearse the approved tag-to-npm publication and clean-install verification.
- **15D — one model in Python and JavaScript.** Exercise the standalone `licanius.arrow` import and the facade on the Python side. Load the unchanged contract artifact exported by the installed 0.14 package through the public APIs of both installed bindings. Validate the same Arrow IPC data in Python and plain JavaScript. Match the oracle on exact type parameters, acceptance, failure counts, and ordered capped row positions, paths and codes. Verify round trips for shared schemas and rules, publish runnable examples and fixtures, and check unknown versions and unsupported declarations.
- **15E — producer and transport conformance.** For each declared Arrow JS producer version, verify exact layout, metadata, slices, batches, nulls, full-width integers and unsupported input behavior against independent fixtures and the IPC route. Check known reservations before encoding or copying and establish buffer lifetimes before claiming a copy-free route. For the previously shipped Arrow type families, verify a public Node route and matched Python results through the coverage matrix. Record fallback routes and certify the temporal/decimal domains and inherited nested layouts with installed artifacts.
- **15F — JavaScript and TypeScript model authoring.** Ship [immutable `lc` builders and `lc.Infer`](../phases/0.15.md#authoring-models-in-node). Compile strict schema declarations without Python. Check immutable reuse, nested type inference, exact literals, invalid schemas, independent compilation limits and both installed Arrow routes against independent 14B expectations. Cover the logical row type portion of [#100](https://github.com/eddiethedean/licanius/issues/100). Normalized output remains a follow-up.
- **15G — JavaScript records and JSON.** Validate prepared JavaScript records and raw JSON through the installed Node package using the shared scalar rules. Verify trusted access for numbers, BigInt, strings, Booleans, nested objects and lists against default checked reports. Verify strict types, exact 64-bit values, nested paths, malformed JSON and duplicates, ownership, caps, limits, and unsupported contracts. Benchmark prepared records and UTF-8 JSON independently against pinned Ajv, Typia and Zod with exact counts and matched diagnostic prefixes.

## 0.16.0 — full portable parity

[Published December 27, 2026 UTC](../releases/0.16.0.md#publication). See the [qualification results](../releases/0.16.0.md#qualification-matrix) for the criteria below.

> **User story** As a developer sharing a validation model between a Node service and a Python job, I want the same rules, exact findings and requested output regardless of where I author it.

Follow the [dedicated phase plan](../phases/0.16.md). Cover the union of the portable behavior in both 0.15 packages. Require independent fixtures and installed evidence for every row. Keep host-specific interfaces local and defer new layouts and optional integrations to later phases.

- **16A — authoring and inspection.** Add [ordered entries](../phases/node-parity.md#field-order) alongside immutable object builders. Verify TypeScript types, [v1 round trips and independent declarations](../phases/node-parity.md#contract-comparisons), inspection, support checks and [workspace guarantees](../phases/node-parity.md#workspace-estimates). Preserve the 14B artifact.
- **16B — records, columns and JSON.** Add JavaScript columns, [one-pass records](../phases/0.16.md#one-pass-records), explicit conversion and atomic normalization. Match Python on nullable binary JSON fields. Check [numeric inputs](../phases/node-parity.md#numeric-inputs) by host type and JSON token, and preserve logical output order.
- **16C — Arrow.** Match schema checks, strict execution, text conversion and typed output for all released portable layouts and supported combinations. Verify [timestamp and decimal precision](../phases/0.16.md#exact-temporal-and-decimal-output) across readers.
- **16D — rules and reports.** Cover predicates, ordered Arrow rules, embedded JSON in records and columns, summaries, escalation and statistics. Add Python opt-in JSON summaries and verify [late alias conflicts](../phases/0.16.md#alias-conflicts-and-json-summaries). Retain explicit unsupported combinations.
- **16E — release evidence.** Require zero unresolved portable differences, independent oracles, installed packages, compatibility tests and per-runtime regression measurements. Hand the verified fixtures to 0.17.

## 0.17.0 — remaining Arrow scalar and byte layouts

[Published release](https://github.com/eddiethedean/licanius/releases/tag/v0.17.0) · [Installed verification](https://github.com/eddiethedean/licanius/actions/runs/52373075687)

> **User story** As an Arrow pipeline engineer, I want to validate Float16, fixed-size binary and view-backed text or bytes in the producer's declared layouts so I can work directly with those buffers and request typed output from text views when needed.

Extend the 15E route inventory for `Null`, `Float16`, `FixedSizeBinary`, `BinaryView` and `Utf8View`. Check these leaves directly and inside existing Struct and List layouts. Complete [strict validation](../phases/0.17.md#17a--strict-layout-checks) before [view conversion](../phases/0.17.md#17c--text-conversion-and-output), then qualify both under [17B](../phases/0.17.md#17b--installed-evidence). Collection layouts follow in 0.18.

- Validate all-null arrays against the declared null policy, reuse applicable finite-value and numeric rules for Float16, and support applicable byte and text rules over fixed-stride and view buffers. Keep byte width and layout exact in strict schemas.
- Validate `Utf8View` and `BinaryView` directly from inline and referenced buffers with the same logical rules as flat inputs. Extend the released Arrow text conversion API to explicitly declared `Utf8View` sources through the same checked view access, without repacking into an offset-based column. [Strict Arrow views](https://github.com/eddiethedean/licanius/issues/78) · [Utf8View conversion](https://github.com/eddiethedean/licanius/issues/81)
- **Node.js acceptance.** Extend builders, exports, schema checks and estimates to the five layouts. Verify explicit Arrow conversion and atomic normalized output on both installed bindings under 17C.
- **17A — correctness.** Verify Float16 extrema, signed zero, subnormals, NaN and infinities, exact binary widths, and UTF-8 rules against independent fixtures. Exercise empty and sliced inputs, inline and referenced views, multiple backing buffers, and malformed view lengths, offsets, and buffer references. Test the C Data and IPC metadata for the supported routes separately.
- **17B — release evidence.** Verify public ingestion on installed artifacts and run the matched layout benchmarks. Record producer and transport differences, bytes copied and managed scratch under the common gate.
- **17C — view parity and conversion.** Check the inline boundary, shared references, nulls and malformed view buffers. Compare strict view findings and explicit `Utf8View` conversion against paired offset-based fixtures, including invalid text, overflow, slices and late failure. Verify exactly-once input release, output atomicity and separate accounting for producer copies, scratch and retained normalized output. Benchmark from the caller's original input.

## 0.18.0 — Arrow collections and unions

> **User story** As a developer validating Arrow collections, I want rules to follow list ranges, map entries and the active union member so I can locate every failing logical item even when items share physical storage.

Follow the [0.18 phase plan](../phases/0.18.md) and its [declarations and exchange rules](../phases/0.18.md#declarations-and-exchange). Build on strict nested Arrow validation with the leaf types verified through 0.17. Add `LargeList`, `FixedSizeList`, `ListView`, `LargeListView`, `Map`, `SparseUnion`, and `DenseUnion`. Host-language maps and discriminated unions remain [separate proposals](../../ROADMAP.md#future-nested-model-phases).

- Extend collection-length and per-item rules, add map key and value rules, and dispatch union rules by the declared type ID. Check [explicit map uniqueness](../phases/0.18.md#map-uniqueness-and-limits) with separately budgeted state. Reject unsupported domains at compilation. Reuse the [nested occurrence and path contract](../CONTRACT.md#arrow-collections-and-planned-encodings-018019).
- Traverse `ListView` and `LargeListView` child ranges directly. Visit shared children once per logical occurrence under a [call-wide visit limit](../phases/0.18.md#logical-visit-limit). Check offsets and sizes and the applicable null-slot invariants before traversal. Keep child buffers borrowed. [Direct ListView validation](https://github.com/eddiethedean/licanius/issues/82)
- **Node.js acceptance.** Declare collection widths, child rules, map policies and union type IDs in JavaScript and TypeScript. Compare builder and loaded-plan paths in the occurrence example below.
- **[18A — correctness](../phases/0.18.md#18a--strict-validation).** Verify sliced offsets, empty and null parents, overlapping and out-of-order views, map non-null keys and sortedness metadata, and sparse and dense union tags, active children and offsets. Match the independent oracle on exact logical counts and paths when multiple occurrences share physical storage.
- **Occurrence example.** For list ranges `[0, 2)` and `[1, 3)` over child values `[2, 0, 3]` with an item rule `Gt(0)`, count two failures. At cap one retain row 0, item 1. The second failure is row 1, item 0.
- **[18B — release evidence](../phases/0.18.md#18b--installed-evidence).** Test each layout on installed artifacts. Stress large child arrays, repeated views, depth limits, and cap and budget boundaries. Measure logical occurrences and physical input size separately.

## 0.19.0 — composable dictionary and run-end encoding

> **User story** As a data engineer handling dictionary- and run-end-encoded Arrow data, I want to validate each logical occurrence directly from the encoded buffers so I can get exact counts and paths while keeping the data compressed.

Start with the [shared quantity lists](../phases/0.19.md#first-workflow) and [proposed declarations](../phases/0.19.md#declarations-and-exchange). Extend dictionary and run-end validation from the released scalar subset to the available built-in value types and nesting combinations permitted by each covered Arrow transport. Phases 0.20 and 0.23 cover permitted combinations involving their respective extension types. Decoded output is outside 0.19.

- Apply underlying rules at each logical occurrence. Preserve global counts and paths through null indices, referenced nulls, null runs, clipped slices, and shared nested values. Use checked counters, bounded scratch, and borrowed buffers without expanding the input.
- **Node.js acceptance.** Compose encodings with supported child builders and retain exact index and run-end widths through export. Exercise predicates, summaries and group closure across eligible IPC batches.
- **[19A — correctness](../phases/0.19.md#19a--strict-validation).** Compare small fixtures with an independently expanded oracle. Cover front and tail slices, nested encodings, unused dictionary entries, repeated keys, dictionary changes across batches, and runs spanning many logical rows. Prove [runs with zero logical visits](../phases/0.19.md#runs-with-zero-logical-visits) take bounded work as run length grows. Verify bounded failures for invalid metadata, count overflow, and late structural errors.
- **Encoding example.** A dictionary with values `[2, 0]` and indices `[0, 1, 1]` and runs ending at `[1, 3]` with values `[2, 0]` both represent `[2, 0, 0]`. With `Gt(0)` each must report rows 1 and 2 in that order. At cap zero both still count two failures.
- **[19B — release evidence](../phases/0.19.md#19b--installed-evidence).** Exercise each permitted composition class through a public installed route on each binding. Record C Data and IPC restrictions separately. Stress large logical-to-physical ratios and measure managed scratch, physical input size, and logical throughput independently.
- **[19C — dictionary text](../phases/0.19.md#19c--dictionary-text).** Verify strict validation of declared UTF-8 dictionaries against a flat-text oracle. Cover unreachable entries, invalid indexes, null keys and values, and dictionary replacement across batches. Benchmark low and high cardinalities with exact ordered findings, borrowed buffers and checked cache capacity where a cache is used. [Dictionary-encoded text](https://github.com/eddiethedean/licanius/issues/77)
