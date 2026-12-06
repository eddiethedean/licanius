---
tags:
  - Planned work
search:
  boost: 0.25
---

# Licanius release roadmap

[Licanius 0.5.0](docs/releases/0.5.0.md) is the feature baseline for this roadmap. The 0.5.1 patch is published. Feature releases 0.6.0 through 0.24.0 are planned. Each release has a defined scope and release gates. Dependencies flow in order. See the [API reference](docs/API.md) for supported features.

Phase 0.16.0 brings the broadest verified set of shared Licanius features to the first Node.js npm release. Phase 0.17.0 extends shared feature coverage and Arrow JS interoperability. Phase 0.18.0 adds capabilities specific to TypeScript and JavaScript.

Phases 0.19.0 through 0.24.0 complete the planned Arrow type coverage. The [qualification milestone](#full-arrow-type-coverage-before-10) follows those feature releases.

## Universal gates U1–U9 (every phase)

- **U1 — scope:** all mandatory phase acceptance bullets satisfied; changed public contract, supported and unsupported layouts, dependency and platform support documented. No silent enlargement of scope.
- **U2 — correctness:** all inherited and new tests pass on the declared support matrix; independent reference oracle, negative cases and deterministic randomized seeds are recorded. Unsupported input fails explicitly.
- **U3 — ownership:** no input modification, implicit conversion, unexpected output reconstruction or escape of borrowed buffers. Strict/report-only validation preserves the source; explicit normalization may construct requested output and must document sharing, output allocation, failure atomicity and ownership. Lifetime/release-count tests pass; review unsafe Rust invariants when affected. Arrow export allocation is outside the engine's zero-copy promise and must be reported.
- **U4 — memory:** reserve explicitly accounted workspace before handing off input whenever possible; reject too-small budgets with a stable exception, no partial success. Show managed bytes on at least 100K/1M/5M rows at a fixed schema/cap/worker configuration, and sampled RSS plus baseline and peak. No dataset-proportional scratch for rules advertised as bounded. Document any exception and scope, never report managed workspace as RSS.
- **U5 — diagnostics:** exact failure count and deterministic capped order independent of supported batching/threading. Test cap 0, 1, typical 100 and a cap greater than errors; structural failures are distinct from cell/row failures. No input values in default diagnostics. Bound rendered diagnostic text as well as detail count, including hostile-length names and nested paths; require stable truncation and exact counts.
- **U6 — performance:** execute the phase benchmark suite using a release build and independent semantic oracle. Record distributions, pinned environments, raw outputs, and all regressions/unsupported comparisons. See [performance policy](docs/PERFORMANCE.md); target failures require correction or an explicitly documented, approved tradeoff, not silently lowering the gate.
- **U7 — packaging:** source build, actual installed wheels on the declared OS/arch/Python matrix, imports and public examples pass. Record hashes, dependency lock and toolchain. No host-specific flags in portable wheels. Unpublished functionality is not advertised.
- **U8 — documentation:** complete the release evidence record, root/PyPI README, refreshed benchmark graphics from measured evidence, changelog, API examples, migration notes when applicable, and known limitations. Owner approval is recorded for any accepted tradeoff.
- **U9 — publication:** authorized maintainer approves the exact release commit and artifacts; the release procedure in [RELEASING.md](docs/RELEASING.md) must be satisfied. No publication from an unreviewed development branch.

All universal gates are mandatory. A failed, missing or unknown mandatory test is not a pass. A phase may be rescheduled by explicitly revising this plan, not by marking gates passed without evidence. ADR-017 records the pre-release redistribution of earlier gate IDs; no prior gate evidence is grandfathered.

## 0.1.0 — strict primitive validation

**Outcome:** a small trustworthy validator for already-loaded Arrow-compatible data.

Implementation sequence, API baseline, protocol/ownership policy and gate evidence are specified in the [0.1 implementation plan](docs/phases/0.1.md). Work packages P01–P07 are reviewable increments of this release.

Scope:
- Define declarative Python schema compilation and native model for UInt8, UInt64, Float64; required and nullable fields, inclusive and exclusive numeric bounds (`Ge`, `Gt`, `Le`, `Lt`, inclusive `Range`), finite floats, and reusable positive/negative/nonnegative/nonpositive float aliases. Combine bounds at compilation. Use the documented 0.1 API and error-code baseline; finalize deviations in ADR-008 before release; see proposed [contract](docs/CONTRACT.md#basic-constraints-and-reusable-types).
- Normalize supported Python type annotations to canonical Licanius descriptors at schema compilation (`float` → `Float64` initially). Explicit widths remain available; aliases never cast or infer input representations. Introduce other Python aliases when their canonical types ship; see [annotation mappings](docs/CONTRACT.md#python-annotation-mappings).
- Exact ordered names and Arrow physical types; nullable metadata flags do not override declared value nullability. Never request a conversion schema or coerce. Accept conforming CPU Arrow array/stream capsules for record batches, tables and finite one-pass streams, consuming each stream to observed exhaustion. Chunked tables must be correct, with global row numbers; unsupported root struct shapes, encodings, producers and types reject. Direct Polars is a supported producer only after the conformance tests pass.
- Scalar Rust checks, deterministic ordered error prefix, checked exact counts and explicit budget (default 64 MiB, cap 100; preflight before export). No parallelism yet; keep scalar reference permanently.
- Define Python/native separation, typed immutable compiled schema, fail-safe error classes. Document copying at producer boundary vs no copying within consumer.
- Make schema mismatches actionable: explain expected and actual physical types, Python alias normalization, missing/extra/order mismatches, and valid explicit descriptor alternatives. Provide a metadata-only schema check (`check_schema`) with bounded deterministic details. Add a schema workspace estimate with an itemized native reservation and required bytes on budget failure when computable before consumption. Provide readable report summaries and `raise_for_errors()`.
- Decide project license, Python/package/platform support, Rust MSRV and ownership/publication setup; publish 0.1.0 only after those decisions.

Phase gates:
- **1A:** complete scalar oracle for all three types; boundaries (integer min/max, signedness mismatch, strict float, NaN/±inf), nullability, empty data, slices, multi-batch counts, schema mismatch, unsupported type, budget exact/one-byte-short. Prove `float` alias parity with `Float64`, including ranges, nullable annotations and physical-type rejection.
- **1B:** address identity for supported primitive buffers and validity bitmap; producer release called once on successful import, rejection, early failure and exception (including midstream failure); no retention after call. Verify the stable-buffer caller/producer contract and import behavior for shared writable backing. Native FFI invariants reviewed.
- **1C:** on three-column layouts, cap 100: bounded managed workspace target ≤ 64 KiB with single worker for 100K–5M rows; 5M valid and 1M all-invalid measured with PyArrow compute and native Polars baselines, plus sparse nullable and 10K latency on the fixed 0.1 protocol. No promised speed multiplier yet; report limitations.
- **1D:** build and install all eight CPython 3.11+ stable-ABI wheels in the [release matrix](docs/RELEASING.md#python-wheel-targets): manylinux/musllinux x86_64 and aarch64, macOS x86_64 and arm64, Windows x86_64 and arm64. Execute minimum/latest tested interpreters on each target where available (Windows ARM64 on 3.14), regular CI on CPython 3.11–3.14; test sdist build, version consistency, approved candidate bundle verification and PyPI publishing dry-run. Additional platform claims require actual execution. All U gates pass.
- **1E:** metadata-only checks identify schema mismatches without scanning rows or consuming one-pass sources; verify deterministic capped explanations and alias hints, including oversized unknown names/path rendering with exact mismatch count and budget boundaries. Estimated reservations match actual reservations for supported known configurations; test unknown estimates and budget exception details. Report summary and raising helper preserve exact counts, truncation, and default value privacy.
- **1F:** verify inclusive/exclusive lower and upper bounds, equal-to-boundary cases, integer extrema, adjacent representable floats, signed zero, nonfinite values, empty/contradictory intervals and combined rules. Prove alias/explicit-rule equivalence, deterministic primary errors and no separate full-data pass per compatible bound.

## 0.2.0 — fixed-width Python rows and basic optional coercion

Depends on 0.1.0. Outcome: a reusable validator for common numeric data and streaming sources.

The [0.2 implementation plan](docs/phases/0.2.md) resolves API signatures, exact row/coercion semantics, schema cache lifecycle, bounded serial execution, platform coverage and work packages P01–P07. Its [benchmark protocol](docs/PERFORMANCE.md#phase-02-performance-and-memory-gates) specifies evidence for 2A–2H.

Scope:
- UInt8/16/32/64, Int8/16/32/64, Float32/64, Bool; exact Arrow physical types. Require exact Float32 Python representability, finite floats, and bool-vs-int distinction.
- Enable built-in `int` → `Int64` and `bool` → `Bool` annotations, with fixed default width/signedness and exact Python value types. Explicit descriptors select other widths and unsigned types.
- Extend numeric comparison constraints to every supported width, add exact `Eq`/`Ne`, `MultipleOf` for integers and exact dyadic floating-point divisibility on represented values, plus reusable `PositiveInt`, `NonNegativeInt`, `NegativeInt` and `NonPositiveInt` aliases. Compile compatible constraints into a single validation plan.
- Exact Python dictionaries and one-pass iterable input with strict validation as the default. Missing, extra, wrong types and malformed records reported using the phase plan’s exact count and order rules; no dictionary key coercion or guaranteed free-threaded execution.
- Ship basic opt-in scalar coercion early, focused on text from user input and already-decoded JSON/CSV rows. `validate_rows(..., coerce=True)` checks converted native values and returns only a report; `coerce_rows(...)` explicitly returns normalized Python dictionaries on success, preserving the original input and reusing unchanged rows. Cover decimal integer/float strings, boolean text, integral finite float-to-integer, lossless integer-to-float, and explicit boolean 0/1; enforce existing bounds, finite values, precision, nullability and shape. Use a shared native text parser with a bounded token policy; define exact grammar, source-independent error codes and a numeric conversion oracle for raw text and decoded values in [the coercion contract](docs/CONTRACT.md#optional-coercion).
- Extend 0.1 finite one-pass stream ingestion to caller-controlled consumption limits; retain chunk offsets, global report counts and graceful exception/cleanup. Unbounded calls rely on the caller providing a terminating source. Optional `max_batches` for Arrow readers and `max_rows` for Python iterables enforce consumption limits with an explicit limit-exceeded exception and no partial success; see [the contract](docs/CONTRACT.md#02-streaming-limits).
- One immutable cached schema per model with explicit `clear_schema_cache()`; Arrow and row semantics share policy, not necessarily internal loops.
- Introduce the first portable serial optimization pass: downcast each Arrow column once per batch, borrow typed contiguous value/validity slices, and select typed bound/rule kernels outside the per-value loop. Use count reductions with a direct cap-zero route and collect bounded row-major samples only when needed. Keep the independent 0.1 row-wise scalar reference. Review avoidable schema-compatibility scratch on matching inputs; preserve the pre-export budget guarantee and full mismatch diagnostics.
- For exact Python dictionaries, iterate entries once, use verified schema-position lookup with small-schema linear and wide-schema compiled index fallbacks, and reuse schema-width missing/error scratch. Emit in schema order directly into the global bounded report; use specialized strict/report-only/output paths with no unnecessary boxing or normalization work. Bound retained compiled schema/key metadata and define cache invalidation.
- Provide `validate_row(row)` for strict-by-default one-record checks and explicit `Column("external name")` metadata for mapping Python field names to existing Arrow columns or Python dictionary keys without renaming data. Extend workspace estimates and mismatch explanations to the new type set and row path.

Phase gates:
- **2A:** independent reference tests for extrema, each width, Float32 representability and nullable/bool behavior; mixed-width 11-type schemas, 16+ fields; exact Python objects and one-pass iterator ownership. Test `int`/`bool`/`float` alias parity, Int64 overflow, bool/int non-substitution, `Annotated` constraints, optional unions, and mismatched Arrow physical types.
- **2B:** all fault/early-stop stream tests, batch partitions, empty batches, chunk/slice parity and global counts. Test zero, below/exact/over-limit finite inputs and endless sources with limits, including empty batches and producer errors on the end-of-stream probe. Verify exactly-once release and no partial success on limit failure. Budgets bound library-controlled workspace, with no unbounded queue.
- **2C:** cap 100 fixed schema workspace ≤ 64 KiB single-threaded Arrow; row path bounded by schema/report not N, documented exact capacities per mode. Run 500K Python dict comparisons to Pydantic/msgspec per-row and bulk; verify strict guard differences, GC and retained output.
- **2D:** all U gates pass, with API and support matrix updated; dependency-free row tests run on every wheel target, including Windows ARM64 (Arrow support remains separately gated). Update the sole root/PyPI README, verify all examples using installed artifacts, and regenerate and review Arrow, Python-row and coercion performance/memory graphics per the [0.2 README checklist](docs/phases/0.2.md#8-readme-and-benchmark-graphics-mandatory-release-deliverable).
- **2E:** single-row validation matches a one-row batch, including invalid shape/value cases and budgets. External-name mappings reject collisions at compile time and preserve source names, exact field policies, original data identity, and deterministic diagnostic order.
- **2F:** coercion off/on acceptance and independent-oracle parity for every supported width, boolean, signs/whitespace, empty/oversized/malformed strings, overflow, fractional/lossy conversion, nonfinite/precision and nullability; no arbitrary conversion callbacks or input mutation. Verify cap/order, budget preflight, unchanged list/row identity, partial conversion copy-on-write and no normalized output on invalid batches. Benchmark report-only vs retained output for 100K/500K correctly typed, 10% converted, all-string and repeated/unique-token rows, including applicable lax Pydantic and msgspec semantics; separate native scratch from Python output/RSS.
- **2G:** every numeric width supports comparison and equality rules, and supported divisibility rules match an independent oracle, including negative values, zero, invalid divisors, extrema and floating-point representation boundaries. Document the precise floating-point multiple-of policy and test common decimal-looking values. Verify equivalent Arrow, Python row and opt-in coercion results, alias expansion, and measured combined-rule overhead.
- **2H:** implement and measure the portable serial and dictionary execution foundations in [the optimization inventory](docs/OPTIMIZATIONS.md#02--portable-serial-and-python-row-foundations). Compare the 0.1 installed wheel, scalar oracle and optimized serial route on empty/10K/1M/5M inputs, caps 0/1/100, valid/dense/sparse failures, nulls and one/three/11+ fields. Show typed dispatch is pre-loop, exact primary codes/prefix survive, and scratch does not grow with rows. Benchmark narrow/wide, ordered/reordered dictionaries and cache lifetime; preserve ownership and budget failure behavior. Record isolated changes and any regression, with no fixed speed multiplier for this gate.

## 0.3.0 — measured native parallelism and fused numeric kernels

Depends on 0.2.0. Outcome: competitive throughput without a dataset-sized mask.

The [detailed 0.3 implementation plan](docs/phases/0.3.md) specifies additive APIs, call-owned worker lifecycle, exact summaries, portable SIMD policy, seven work packages, benchmark/README deliverables and release gates. The Phase 0.3 features are implemented in the repository build. Release acceptance is open and 0.2.0 is the frozen published baseline.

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
- **3C:** run at least 3 fresh-process repeats for 5M valid and 1M all-invalid, plus nullable/sparse/100M and 10K latency. Target 2× lower median latency than the preregistered PyArrow compute baseline on the 5M valid UInt64/UInt8/Float64 Arrow workload (P-5M-valid, one requested Licanius worker, cap 100, exact count), and ≥1.5× lower median latency than 0.2.0 scalar on the same workload with four requested workers. Report the matching Polars comparison too, under the fixed protocol in [PERFORMANCE.md](docs/PERFORMANCE.md#phase-03-performance-target). No >15% repeatable regression on established primary workloads without documented approved tradeoff; record ceiling/memory bandwidth and overhead.
- **3D:** all U gates pass; release wheels portable, SIMD backend and effective worker count reproducible.
- **3E:** estimate bounds cover supported worker configurations and explain input-dependent uncertainty. Opt-in aggregate counts match the independent oracle at every worker count and cap, including cap zero; verify deterministic presentation, checked overflow, budget boundaries, and overhead with summaries enabled and disabled.
- **3F:** additive public options/metadata and defaults work; reject invalid options and known insufficient workspace before source access, prove call-owned partitions join and producer callbacks run outside worker scans, preserve serial Python row behavior, ownership, stream/limit and exact report semantics.
- **3G:** execute the [kernel and scheduling optimization matrix](docs/OPTIMIZATIONS.md#03--specialized-kernels-parallelism-and-build-tuning), including a portable-vs-explicit-SIMD ablation, domain skips, sparse/all-valid/all-null bitmap decisions, tile sizes and prefix merges, 1/2/4/6/8/12 requested workers where hardware permits, cold/warm pools and repeated/concurrent calls. Include a matched streaming-reduction bandwidth reference and diagnostics on/off. Retain only measured optional tuning, and preserve the fixed 3C target. Rerun the published 0.2 strict Python valid/invalid/missing/null/mixed baseline and summary-on/off comparisons; refresh README, static and interactive charts with equivalent workloads and explicit fail-fast/output differences.

## 0.4.0 — encoded Arrow and large error budgets

Depends on 0.3.0. Outcome: validate physical compression directly and collect globally bounded reports.

The [0.4 implementation plan](docs/phases/0.4.md) documents the API, supported layouts, failure and ownership rules, checked reservations, and acceptance gates. Its [benchmark protocol](docs/phases/0.4.md#6-benchmark-protocol) defines the release evidence against published 0.3.0.

Scope:
- Explicit Arrow storage markers for dictionary and run-end encoding over existing fixed-width scalars, including mixed flat and encoded columns. Preserve logical nulls, exact counts and summaries across slices, batches and workers. Reject incompatible or malformed storage explicitly.
- Count by clipped run length and check dictionary values on reference. Use bounded outcome caches and schedule encoded work using physical runs and key traffic. Borrow buffers throughout the scan.
- Reserve one call-wide native sample buffer for large `max_errors`, compute exact partition quotas and fill the ordered prefix. Keep one-pass stream consumption and account for Python report construction separately.

Phase gates:
- **4A:** independent encoded-vs-flat oracle for logical counts, summaries and prefixes across declared widths, slices and chunks. Require raw C Array and C Stream preflight, exactly-once cleanup, nullability flag parity and detection of encoded child extensions. See the [required ingestion regressions](docs/phases/0.4.md#required-4a-ingestion-regressions).
- **4B:** large-report capacity scales as O(K + W + F + bounded cache). Test exact budgets and prefix at worker requests 1/4/8 for 1M all-invalid rows with cap 100K and 100 rows with cap 1M. Prove bounded scratch without logical expansion and itemize Python report allocations.
- **4C:** measure 20M logical run-end rows with 1K runs and 5M dictionary rows against prepared flat equivalents. Record physical work and bytes, slower cases and inherited regressions against 0.3.0. Repeat on two hardware families before claiming SIMD portability or cross-family performance.
- **4D:** all U gates pass; storage descriptors remain opt-in and unsupported encodings explicit.
- **4E:** verify dense/cache/collision cases and unused dictionary values, small vs large cap crossover with exact disjoint quotas, in-place reuse, and physical-work scheduling. Compare cap 0/100/4096/100K/1M, short inputs with oversized caps, sliced runs and distributions around cache capacity; prove checked counts and complete ordered prefix without expansion. See [encoded and report optimizations](docs/OPTIMIZATIONS.md#04--encoded-layouts-and-large-reports).

## 0.5.0 — strings, binary and scalar constraints

Published on December 4, 2026 (December 5 UTC). The release record includes the tagged build, installed-wheel checks, and independently verified registry artifacts. [0.5.0 release record](docs/releases/0.5.0.md#distribution-and-compatibility)

Depends on 0.4.0. Outcome: validate common text and binary fields in Arrow and Python rows with familiar declarative rules.

The [0.5 implementation plan](docs/phases/0.5.md) specifies declarations, strict input semantics, resource limits, work packages and release evidence against published 0.4.0.

- Support flat Arrow `Utf8`, `LargeUtf8`, `Binary` and `LargeBinary` with borrowed buffers. The Python aliases `str` and `bytes` select 32-bit offsets for Arrow. Both widths use exact Python `str` or `bytes` values on record paths. Variable-width encodings and views remain outside this phase.
- Add code-point, byte and binary lengths, literal text predicates, `NonEmptyStr`, `NotBlank()` and bounded `Pattern` search and full matching.
- Add exact `OneOf` membership, including sets declared from enum values, and offline `Email()`, `Url()` and `Uuid()` syntax checks. Preserve strict defaults and the existing fixed-width coercion matrix.

Phase gates:

- **5A:** verify both offset widths, alias/type parity, malformed layouts and UTF-8, nulls, slices, chunking and exactly-once ownership for C Array and C Stream.
- **5B:** prove bounded prepared rules and checked call reservations, then execute the [benchmark protocol](docs/phases/0.5.md#7-benchmark-protocol), including installed-wheel regression controls against published 0.4.0.
- **5C:** pass all U gates on the declared release matrix and publish supported representations, grammar, precedence, limits and release evidence.
- **5E:** prove length, literal, nonblank and regex semantics against an independent oracle, including Unicode, composition, error ordering and adversarial inputs.
- **5F:** prove membership, enum and format semantics against independent fixtures, including canonical values, grammar and variant boundaries, resource limits and unchanged inputs.

## 0.5.1 — faster text validation for Python records

Published on December 5, 2026. The tag workflow and public installation and documentation smoke test passed. All nine PyPI distributions and both crate archives were independently verified. [Release record](docs/releases/0.5.1.md#distribution-and-compatibility)

Ship the measured short-string Unicode reader and bounded full-string regex matcher as a compatibility-preserving patch to Phase 0.5. On Apple M4 Pro, the candidate must beat both Pydantic and published 0.5.0 on eight Python record cases covering usernames, multibyte text and wider mixed records. The shared Arrow matcher has its own full-match speed target. The plan also gates regressions in record and Arrow validation, matcher fallback, schema compilation and workspace, with selected repeats on Linux x86-64. [0.5.1 performance gates](docs/phases/0.5.md#4-pass-the-expanded-performance-gates)

## 0.6.0 — optimized coercion and native JSON/CSV ingestion

Depends on 0.5.0. Outcome: efficient text-heavy validation and explicit normalization without an intermediate Python row tree.

- Build the flat JSON reader on the released scalar descriptors with verified Python row and Arrow support. JSON strings use `Utf8` or `LargeUtf8`, booleans use `Bool`, and numbers use the declared signed or unsigned integer width or `Float32`/`Float64` under the [numeric conversion contract](docs/CONTRACT.md#numeric-conversion-conformance-matrix-02-extended-in-06-and-010). Declared keys are required, and a present JSON null requires declared nullability. The compiled schema determines the target type.
- Optimize the text coercion path using native-width integer parsing and boxing, schema-order lookup with verified fallback, changed-row construction from checked keys, and an optional adaptive bounded per-field text/immutable-value cache. Benchmark standard vs alternative correctly rounded parsers, SIMD and profile-guided optimization (PGO) only where evidence warrants them; measure cache hit-rate, bypass and budget fallback. Keep cache off by default unless evidence supports changing that default.
- Add native raw JSON and CSV flat row adapters for explicit validation/coercion and optional normalized output (`validate_json`, `coerce_json`, `validate_csv`, `coerce_csv` or equivalent). Share scalar parsers with Python rows; bound record/token/depth scratch and distinguish parser/input/output memory. JSON preserves token types and rejects duplicate/undeclared keys under a documented policy. CSV uses reusable decoded-record buffers, explicit header/dialect/empty-null policy and UTF-8 checks. Start with caller-owned bytes; define any supported streaming/batch APIs and output atomicity. Gate any additional CSV representations on their own correctness and memory evidence.
- Gate **6A:** compare each coercion optimization and final combinations against the 0.5 predecessor, with the 0.2 basic coercion reference for context, including single-row user input, 100K/500K/1M sparse/dense text conversions, repeated and high-cardinality tokens, and failure/overflow cases. Verify identical reports/normalized values, deterministic fallback, fixed cache capacity and actual budget accounting. Keep only proven optimizations with documented tradeoffs and apply U6 regression policy.
- Gate **6B:** raw JSON/CSV agree with the independent scalar oracle for supported equivalent inputs; exercise the 0.2 numeric conversion matrix, preserving raw integer lexemes and documenting source-specific representational limits. Verify JSON coverage for each required scalar descriptor, missing keys versus explicit null, and explicit rejection of unsupported field types. Cover malformed/trailing JSON, duplicate keys, escapes, UTF-8, nesting/record limits, header/shape mismatch, quotes/quoted newlines, blank/null policy, exact counts/order and budget/ownership.
- Gate **6C:** compare 100K/500K/1M text-heavy ingestion to Python parse + Licanius, PyArrow/Polars CSV and typed Pydantic/msgspec JSON where equivalent, separating report-only, streamed and retained normalized outputs. Measure native scratch/parser overhead/output, peak RSS, input bytes and bytes/s. All U gates pass.
- Gate **6D:** exercise the [specific parser, cache and materialization strategies](docs/OPTIMIZATIONS.md#06--optimized-coercion-and-raw-text) with cap/limit boundaries, escaped/borrowed tokens, cache collisions, low-hit bypass and retained immutable values, strict/no-output specialization, late failure dropping partial output, and native-width boxing. Require full-token/bit-exact semantic parity and measured benefits for retained optional optimizations; parser/cache/output allocation must be attributed separately.

## 0.7.0 — reusable nested models, lists and structs

Depends on 0.6.0. Outcome: validate nested records and collections with explicit path semantics.

- Introduce reusable nested `ValidationModel` declarations as field annotations (`address: Address`, `products: list[Product]`), including repeated references to the same model and acyclic forward annotations. Support fixed-schema nested models and TypedDict declarations as Arrow `Struct` and exact Python dict values. Map `list[T]` to standard Arrow `List<T>` with 32-bit offsets and exact Python list values. Compile each reusable descriptor once; no per-value model construction. Support multidimensional lists, lists of nullable models, nullable lists and nullable nested structs; recursively normalize descriptors, with alternative offset widths and unsupported types explicit. See the [nested model contract](docs/CONTRACT.md#nested-models-07).
- Extend min/max/exact length to each list dimension and `Annotated` constraints to individual items and nested fields; support local external names via `Column` at every struct level. Define deterministic segment-based paths, nested value/shape/container failures, exact counts/order and bounded depth, metadata and diagnostics. Keep strict/report-only source identity; explicit nested coercion normalizes supported scalar leaves with copy-on-write ancestor containers, no partial output and unchanged subtree reuse. Raw JSON support for these shapes is mandatory in 0.9; CSV remains flat unless separately specified.
- Gate **7A:** independent nested oracle, empty/sliced/chunked values, offset widths, safely allocated malformed metadata, parent/child nulls, deterministic paths, recursion depth, list length and annotation parity. Ownership and bounded diagnostics, including oversized paths.
- Gate **7B:** budgets cover depth, metadata and algorithm scratch; no expanded collection dataset or unbounded per-value allocations. Measure representative nested shapes, depths/cardinalities, valid/invalid workloads and applicable baselines in bytes/s and rows/s. Any newly supported raw text nested path must satisfy these and 6B/6C.
- Gate **7C:** all U gates pass; supported shapes, representations and limitations documented.
- Gate **7D:** implement the Order/Address/Product acceptance schema in the contract, with model and equivalent TypedDict declarations, single row, many rows and Arrow parity. Test reused submodels, resolved forward references, multidimensional lists, per-element rules, aliases/collisions at each level, missing/extra fields, null containers vs null items, structural preflight, unsupported/recursive schemas and cyclic data handling, depth/budget boundaries and exact capped nested paths across workers/chunks. Verify strict/report-only identity and nested coercion copy-on-write/atomicity; no callbacks.
- Gate **7E:** run the nested benchmark protocol against Pydantic BaseModel, Pydantic TypedDict and msgspec for equivalent Python inputs, plus applicable Arrow/Polars checks on native buffers. Measure full-call latency, logical child values/records, managed workspace invariance at fixed depth/schema/cap/workers, sampled RSS and retained normalized output. Use independent reference counts and matched semantics; no speed target assumed.

## 0.8.0 — optional FastAPI integration

Depends on 0.7.0. Outcome: declarative input and response validation for FastAPI, including large lists.

- Optional `licanius[fastapi]`: bulk request and response annotations such as `ValidatedList[OutModel]`, preserving validated Python objects in strict mode and supporting explicit coercion with canonical outputs. Define OpenAPI schemas, strict request/response error mapping, bounded diagnostics without raw payloads, supported JSON shapes and separate HTTP size/concurrency limits. Reject undeclared response fields rather than silently filtering them; disclose parsing and serialization dependencies and costs.
- Evaluate a single batch-level adapter call with precompiled schema and direct serialization of the original strict objects, avoiding per-element Pydantic model construction and validation callbacks. Keep the integration optional and test exact public request/response semantics, including sanitized error payloads.
- Adapt the 0.7 TypedDict declaration and nested ValidationModel schema for FastAPI so supported constraints, strict validation, return types, key autocomplete and OpenAPI derive from one typed declaration. Emit nested OpenAPI object/array/nullable schemas, reusable component references where supported, child constraints, external names and required keys. Define receiving-layer byte limits before buffering/decoding, including chunked requests; document that the decoded-object adapter cannot recover duplicates erased upstream.
- Gate **8D:** FastAPI integration passes end-to-end input/output correctness, OpenAPI, strict-mode no reconstruction, extra-field rejection, bounded HTTP errors, receiving-layer size limits, supported version matrix and optional dependency isolation. Run real HTTP (ASGI server over loopback sockets) POST and GET against strict Pydantic `list[BaseModel]`, Pydantic `list[TypedDict]` and msgspec typed JSON decoding / strict output validation plus encoding. Measure small/large, valid/invalid, isolated/concurrent requests, latency/throughput, required tail samples, server RSS and managed workspace. Validate equivalent response contents and rejection semantics, disclose error differences and compare opt-in coercion on matched typed/sparse/all-string inputs against applicable lax baselines. See [the HTTP benchmark protocol](docs/PERFORMANCE.md#fastapi-http-benchmarks-08). Retain raw evidence; in-process prototype timings do not satisfy the gate.
- Gate **8E:** verify TypedDict adapter input/output, declared keys and constraints, OpenAPI parity, strict-mode identity and canonical coercion, static inference using mypy or Pyright; benchmark it on the same HTTP workloads as 8D.
- Gate **8G:** all U gates pass; documented route behavior, supported shapes/versions and optional dependency isolation.
- Gate **8H:** real HTTP POST/GET with the 0.7 nested order schema and deeper multidimensional lists, including nested TypedDict static inference, shared OpenAPI references, nested constraints/nullability/aliases, invalid late child paths and nested coercion. Verify input/output acceptance and canonical JSON, no strict reconstruction and bounded response errors. Compare matching Pydantic BaseModel/TypedDict and msgspec routes using the nested HTTP workload protocol.
- Gate **8I:** demonstrate the batch adapter executes once per list (not once per row), reuses the compiled schema, preserves strict container/leaf identities and avoids unnecessary model allocation; measure its validation/serialization stages independently and under the existing HTTP gates.

## 0.9.0 — optimized FastAPI JSON input and output

Depends on 0.8.0. Outcome: reduce intermediate allocation and serialization overhead in real HTTP workloads.

- Require the 0.7 Python and Arrow type gates to pass before implementing the nested JSON reader. Its input types are fixed-schema objects and homogeneous arrays composed from the verified struct/list descriptors and the 0.6 JSON scalar types. Reuse compiled field, nullability, alias, length and item rules. Check key presence and duplicates at each object depth while reading raw JSON.
- Add direct raw JSON request handling that parses/coerces/validates before building canonical Python objects, reusing the 0.6 parser. Extend native raw validation and normalization APIs to the supported 0.7 nested shapes, including nested objects/lists, multidimensional lists and child aliases; use the same rules and depth/record/token policy.
- Add fused response validation/coercion into canonical JSON bytes for supported flat and nested shapes without a full intermediate normalized Python collection. Preserve schema/HTTP behavior and validate the complete response before sending it; account for output buffering and enforce explicit size/concurrency limits. Streaming response variants must declare partial-delivery semantics separately.
- Gate **9E:** strict and opt-in coercing paths, including raw input and fused output, produce the same canonical accepted values, schemas and bounded errors as supported reference semantics. Verify no invalid partial response data, route-specific duplicate-key/limit policies (including chunked bodies and enforcement before full buffering), source identity in applicable strict mode and output ownership.
- Gate **9F:** repeat 8D real HTTP protocol with all-string, sparse-conversion and already-typed inputs on baseline 0.8 and equivalent Pydantic/msgspec endpoints. Compare server RSS, managed workspace, output bytes and latency/throughput under concurrency; report regressions and resource tradeoffs. All U gates pass.
- Gate **9G:** prove nested raw JSON and fused output parity with 0.7 Python and 0.8 decoded HTTP paths for equivalent values. Cover duplicate keys at any object depth, malformed/trailing/deep/oversized records, escapes, exact integer lexemes, nullability, aliases, nested length and item rules, sparse/late failure and no partial output. Test bounded parser and traversal scratch (schema/depth/cap and explicit record/token limits, independent of total child count), declared record/output limits and ownership; repeat 8H benchmarks on optimized routes and separate output buffering/RSS.

## 0.10.0 — Arrow text coercion and normalization

Depends on 0.9.0. Outcome: check or normalize text columns directly using borrowed Arrow buffers.

- Opt-in Arrow UTF-8/large UTF-8 text coercibility checks against supported scalar target descriptors using existing offsets/values/null bitmaps, shared native parsers, native workers and bounded cache/partitioning where useful. Strict `validate_many` retains exact physical matching.
- Explicit normalization may create typed Arrow arrays/batches only on request; enforce exact failures, no silent null substitution, ownership and output atomicity. Distinguish conversion output from zero-copy validation. Support dictionary/repeated text only with logical-count/error-prefix parity.
- Gate **10A:** scalar oracle and 0.2 numeric conversion matrix across supported Arrow layouts; malformed tokens, offset/null/chunk/slice/parallel parity, encoded representations if supported, exact counts/order and budget/ownership.
- Gate **10B:** compare 100K/500K/1M text-heavy inputs against applicable PyArrow/Polars cast/check baselines with matched failure policy; repeated/unique tokens, valid/sparse/all-invalid, report-only vs retained normalized output. Measure scratch/output/RSS, bytes/s, workers and cache behavior. All U gates pass.

## 0.11.0 — temporal and decimal types

Depends on 0.10.0. Outcome: exact declared units, timezones, precision and scale across supported sources.

- Exact Arrow dates/timestamps/durations and Decimal128 first; units, timezones, precision/scale explicit; no implicit timezone or unit changes; overflow and unsupported conversions error.
- Record the exact date layouts, timestamp and duration units, timezone policy, and Decimal128 parameter domains shipped on each supported source. [0.20.0](#0200--complete-temporal-and-decimal-coverage) closes the remaining Arrow temporal and decimal entries.
- Enable Python `datetime.date` → Date32 when supported; parameterized temporal/decimal annotations must declare the unit, timezone or precision/scale as applicable.
- Extend explicit text coercion to supported temporal and decimal types with bounded locale-independent grammars (documented ISO 8601 subsets and direct fixed-point decimal parsing). No implicit time zone, unit, locale or precision changes; document any explicitly selectable rounding policy. Reuse parsers across Python, raw text and Arrow paths where supported. Apply comparison, membership and divisibility constraints with exact units/precision as applicable.
- Gate **11A:** oracle on timezone/offset metadata, negative epochs, leap/date edges, decimal precision/scale/extrema, null, exact membership and comparison/divisibility semantics; coordinate failures with deterministic attribution.
- Gate **11B:** benchmark temporal/decimal workloads (cardinality, mixed invalid, bounds); report compile and validation separately. Budgets and maximum rule sizes verified.
- Gate **11C:** differential text-conversion tests for temporal/decimal extrema, timezone, precision/scale, fractional/overflow and malformed/ambiguous input. Benchmark representative text-heavy workloads across supported sources with output and independent memory accounting.
- Gate **11D:** all U gates pass; unsupported calendar/locale semantics clearly stated.

## 0.12.0 — cross-field validation and compound predicates

Depends on 0.11.0. Outcome: express relationships between fields in a single row.

- Typed cross-field comparisons and combined predicates, including explicit typed references to nested struct fields (for example `shipping_address.city` or sibling product fields in the same list element where scoped binding is supported). Define path resolution, null propagation and explicit list-element scope; reject ambiguous cross-list comparisons. Distinguish cell and row failures in reports. Explicit null propagation, count semantics and deterministic ordering across scopes.
- Gate **12A:** independent oracle across batch/partition boundaries, null logic, cross-type rejection, counters/overflow and mixed-scope cap/order; no implicit reconstruction.
- Gate **12B:** document per-rule complexity and budget accounting; compare representative cross-field predicates with applicable native baselines and test fused-rule correctness.
- Gate **12C:** all U gates pass; record possible API changes and migration.
- Gate **12D:** nested reference compilation rejects invalid, ambiguous and incompatible paths; verify nested parent-null, sibling/element scope, unequal list lengths, aliased fields, exact error ordering and parity across Arrow/Python/raw JSON wherever supported. Account compiled paths and per-element traversal scratch without materializing flattened rows.

## 0.13.0 — dataset-level validation, aggregates and uniqueness

Depends on 0.12.0. Outcome: validate relationships across rows under honest declared resource bounds.

- Bounded aggregate checks, dataset failure scope, explicit null handling and count/order semantics across cell/row/dataset failures.
- Add ordered checks for monotonic values and sequence gaps, and exact grouped count and sum bounds. Carry state across batch boundaries. Start grouped checks with explicitly ordered keys and verify that ordering during the scan. Any unsorted grouping path requires checked, exact workspace or an explicit caller-controlled external storage strategy.
- Grouped sums start with the supported signed and unsigned integer types and fixed-scale decimals. Accumulate exact integers or unscaled decimal coefficients and compare against bounds in the declared type and scale. Reserve enough checked accumulator capacity for the supported row and value domains so intermediate partition totals and cancellation preserve the same result. Float32 and Float64 grouped sums require a separately specified reproducible accumulation and rounding policy before support.
- Uniqueness/global referential integrity opt-in with a bounded exact algorithm if applicable, or explicit user-controlled external storage/workspace strategy. No approximate success disguised as exact; defer unsupported global checks.
- Gate **13A:** independent oracle across batches/partitions, null logic, counters/overflow and mixed-scope deterministic caps; exact duplicate and reference semantics for supported global rules.
- Gate **13B:** each rule documents complexity and budget accounting; dataset-wide non-streamable constraints reject when unsupportable within budget. Match aggregates to applicable SQL/Polars baselines; verify adversarial cardinality, exactness and budget limits.
- Gate **13C:** all U gates pass; record API and migration implications.
- Gate **13D — ordered and grouped checks.** Compare with an independent oracle across input slices, batches, empty batches and worker settings. Verify ties, gaps, key changes, out-of-order input, null policies, exact failure scope and deterministic capped details. For sums, use an arbitrary-precision oracle to check full-width integer and decimal coefficients, cancellation across partitions, totals beyond the input width and identical overflow behavior across batch and worker settings. Demonstrate bounded managed state on ordered input as row and group counts grow. Verify exact-fit and insufficient budgets for any additional grouping state.

## 0.14.0 — schema evolution, ecosystem integration and operations

Depends on 0.13.0. Outcome: interoperable, maintainable deployment interfaces.

- Verify named producer compatibility against real versions (PyArrow, Polars, pandas only on supported Arrow paths; NumPy/PEP 3118 as separate adapter if justified). No guaranteed zero-copy for producers that allocate while exporting.
- Stream integration, documented diagnostics adapters, optional type hints, ergonomic schema/report serialization. Safe pool lifecycle and interfaces for concurrent independent calls; no global budget promise.
- **Portable contracts and CLI.** Define a versioned, round-trippable contract artifact for declarative schemas and rules. Preserve exact numeric parameters, field order, nullability, names, nested paths and Arrow layouts supported by the phase. Add a validation CLI that loads the artifact, validates documented inputs through existing adapters, and returns bounded JSON diagnostics and stable exit codes for valid data, invalid data and execution failures. See the [planned contract and CLI semantics](docs/CONTRACT.md#portable-contracts-and-cli-014).
- **Streaming failure indexes.** Add an opt-in, pull-based Arrow output for every failed cell in supported top-level scalar fields. Emit bounded batches of global row indexes and declared field indexes, with an optional stable error code. Callers can write the batches to an audit sink or identify rows to quarantine as validation proceeds. Successful exhaustion gives exact totals and a field/code summary. See the [planned streaming contract](docs/CONTRACT.md#planned-streaming-failure-indexes).
- Add schema version comparison (`OldModel.diff(NewModel)`) for canonical fields, source names, physical types, nullability, rules and nested structure. Identify demonstrably breaking changes and uncertain compatibility; report both directions where knowable.
- Gate **14A:** real producer version/OS matrix, lifetime, repeated/concurrent calls, cancellation/interrupt and report serialization parity; unsupported devices/layouts fail explicitly.
- Gate **14B:** reproduce nine-competitor matrix where applicable (PyArrow compute, Polars, Pandera, FrameLaw, Patito, Pydantic, msgspec, Great Expectations, Soda), valid/invalid, reporting differences and total/input-ready RSS. Test small and large real-shaped synthetic data.
- Gate **14C:** deterministic schema diffs recognize equivalent normalized annotations, classify known compatibility changes and label unknowns; test nested/cross-field rules.
- Gate **14D:** all U gates pass; docs/examples cover supported producers, optional dependencies isolated.
- **14E — streaming failure indexes.** Check coordinates, primary codes and final counts against an independent oracle for empty, all-valid, sparse and dense failures across Arrow slices, flat and encoded layouts, input/output batch boundaries and supported worker settings. Verify first delivery before source exhaustion, bounded workspace under a slow consumer, exact-fit and one-byte-short budgets, emitted buffer lifetime, and exactly-once release on close, producer error, structural failure and limit failure. Benchmark time to first output and end-to-end throughput at 100K, 1M and 5M rows, with summary-only validation as a reference. Report managed workspace, sampled RSS, and producer and consumer-retained memory separately.
- **14F — contract and CLI parity.** Compare compiled declarations, accepted inputs, exact counts and capped findings before and after a contract round trip. Exercise unknown versions and rules, invalid artifacts, integer and decimal precision, nested and encoded types, CLI exit statuses, and budget and input limits. Run public CLI examples from installed artifacts. Retain the unchanged shared-model contract exported by the installed 0.14 release and record its hash, exporter version and expected results for 16D. Report input-loading and validation costs separately.

## 0.15.0 — release-candidate hardening

Depends on 0.14.0. Review the candidate stability contract for the APIs covered by this phase. The [full Arrow type coverage gate](#full-arrow-type-coverage-before-10) governs when 1.0 can be considered.

- API review and migration paths, portability and reproducible builds, dependency audit, fuzz/property/sanitizer coverage for parser/FFI safe invariants, long-run stress and leak tests. Document security trust boundaries and supported interpreter/platform matrix.
- Gate **15A:** all inherited tests on declared support matrix; native scalar parity and advertised SIMD hardware; ≥10K fixed-seed generated valid batches across layouts, ≥1K repeated import/release cycles with exactly-once lifetime assertions and no measured monotonic managed growth; 100M stress and large reports if applicable.
- Gate **15B:** dedicated performance machine reruns primary matrix against previous phase and rivals; no unresolved correctness defects or release-blocking regressions; RSS method/uncertainty and managed limits reported. Revalidate public speed/memory claims on newest certified binary.
- Gate **15C:** signed-off API support, license, release process dry-run, independent review of unsafe boundary and distribution; documentation complete, no open release blockers.
- Gate **15D:** all U gates pass; publish 0.15.0. 1.0 requires a separate stability decision, not an automatic timer.

## 0.16.0 — TypeScript package for Node.js and shared validation features

Depends on 0.15.0. Ship the first npm release with a TypeScript API and a native Node-API addon backed by `licanius-core`. Include as many shared capabilities from the completed 0.15 release as the binding can support with verified semantics. The [Node.js prototype and benchmark protocol](benchmarks/README.md#native-nodejs-prototype) cover the initial Arrow paths.

- Inventory the features released through 0.15 by input, physical layout, validation rule, and output mode. Target compiled schemas, strict Arrow and object-record validation, native JSON/CSV ingestion, explicit coercion and normalization, the released scalar and nested types, field and dataset rules, failure summaries, and schema inspection and evolution. Reuse the shared Rust implementation where available and map host-specific behavior to explicit Node.js representations. Record any coverage gap, the concrete reason, and its follow-up in the phase plan.
- Start the [Arrow coverage matrix](#full-arrow-type-coverage-before-10) for Python and Node. Record public ingestion routes and distinguish producer, transport, and validator gaps.
- Include supported CPU Arrow IPC, Apache Arrow JS tables, and reusable native-owned input. Preserve full-width integers, temporal units, and decimal precision at the JavaScript boundary. Keep strict mode as the default and preserve the core's physical schema checks, exact failure counts, deterministic capped findings, and checked managed-workspace reservations.
- Specify object and value semantics, buffer borrowing and copying, prepared input lifetime, and allocation for explicit output. Document the execution model and event-loop behavior. Before implementation, record the package name, public API, supported toolchains and platforms, benchmark targets, and release procedure in the phase plan.

For phases 0.16 through 0.18, apply U1–U9 to the npm package and native artifacts, with npm tarballs, package documentation, and a reviewed npm release procedure for U7–U9.

- **16A — feature parity and ownership.** Verify the coverage inventory against the installed npm package with an independent oracle and matched Python fixtures. Exercise full-width numeric boundaries, nulls, malformed input, structural failures, cap zero, and exact-fit and one-byte-short budgets. Verify source immutability, prepared-input lifetime, and the atomicity of explicit normalization.
- **16B — performance and memory.** Benchmark prepared Arrow, existing IPC, Arrow JS tables, and each additional input path included in the release. Match valid and invalid cases and report boundary preparation, decoding and retained input, copied bytes, managed workspace at 100K, 1M, and 5M Arrow rows, and sampled process RSS separately.
- **16C — packaging and publication.** Install the exact candidate npm tarballs in clean environments and verify native addon loading, TypeScript declarations, and public examples on the declared support matrix. Record versions, hashes, and dependencies, then rehearse the release workflow before maintainer approval and publication.
- **16D — one model in Python and JavaScript.** Declare the order-validation model once in Python. Load the unchanged contract exported by the installed 0.14 release through the public APIs of both installed 0.16 packages. Validate the same Arrow datasets in Python and plain JavaScript on Node and compare results with the recorded expectations and an independent oracle. Also round-trip shared schemas and rules with the 0.16 packages. Verify exact type parameters, acceptance, failure counts, and the deterministic capped prefix of row positions, paths and codes. Publish runnable examples and fixtures. Reject unknown versions and unsupported declarations explicitly. See the [shared model acceptance example](docs/CONTRACT.md#portable-contracts-and-cli-014).

## 0.17.0 — shared feature parity and Arrow JS interoperability

Depends on 0.16.0. Extend coverage of the completed 0.15 feature set using the 0.16 gap inventory. Expand the supported Arrow JS layouts and producer versions and improve the measured table-to-native path.

- Prioritize gaps in otherwise portable features and layouts. Extend the same schema and report contract to each addition. Check known managed-workspace reservations before encoding or copying data. Establish buffer lifetimes and source stability before claiming a copy-free path.
- Verify the designated native route for layouts that Arrow JS cannot construct or export. Use independent fixtures and prove that logical types, physical layouts, and required metadata reach the validator intact. Record remaining gaps in the coverage matrix.
- **17A — feature and producer conformance.** Rerun parity checks on the expanded coverage inventory and compare reports to the independent oracle and equivalent IPC input. Test schema mismatches, slices, multiple batches, nulls, full-width UInt64 values, source immutability, and unsupported layouts.
- **17B — end-to-end performance.** Time validation from a caller-owned Arrow JS table to the returned report, including any encoding, copying, and decoding. Use matched valid, sparse-failure, and dense-failure cases against the 0.16 paths and appropriate Node peers. Measure copied bytes, managed workspace, and sampled RSS, and assess the full path against targets set in the phase plan.
- **17C — compatibility and release.** Rerun the 0.16 package regressions, verify the table API and examples on the declared Node.js, TypeScript, and Arrow JS support matrix, and complete the npm release gates for the exact artifacts.

## 0.18.0 — TypeScript and JavaScript-specific features

Depends on 0.17.0. Add APIs that fit the language and runtime while reusing the compiled schemas, Rust validation rules, and report semantics.

- Infer TypeScript types from runtime schema declarations for validated inputs and explicitly normalized outputs. Preserve the declared distinctions for `bigint`, nullable values, optional fields where supported, and nested data.
- Add asynchronous validation for supported batch sources exposed as `AsyncIterable` and `ReadableStream`. Define backpressure, in-flight batch limits, `AbortSignal` cancellation, native execution scheduling, and producer cleanup. Successful reports preserve exact counts and deterministic diagnostic order.
- **18A — type and runtime agreement.** Verify compiler inference and expected type errors for nested, nullable, and full-width numeric schemas. Check that runtime validation and normalized outputs match the corresponding inferred types.
- **18B — asynchronous correctness and resources.** Check report parity with synchronous calls, cancellation and producer failures at documented boundaries, cleanup, and bounded buffering under slow consumers. Measure event-loop responsiveness, throughput, and memory with realistic batch sizes.
- **18C — compatibility and release.** Verify the typed and asynchronous APIs and examples from the installed npm artifacts across the declared support matrix and complete the inherited release gates.

## 0.19.0 — remaining scalars and byte layouts

Depends on 0.18.0. Add `Null`, `Float16`, `FixedSizeBinary`, `BinaryView`, and `Utf8View`.

- Validate all-null arrays against the declared null policy, reuse applicable finite-value and numeric rules for Float16, and support applicable byte and text rules over fixed-stride and view buffers. Keep byte width and layout exact in strict schemas.
- **19A — correctness.** Verify Float16 extrema, signed zero, subnormals, NaN and infinities, exact binary widths, and UTF-8 rules against independent fixtures. Exercise empty and sliced inputs, inline and referenced views, multiple backing buffers, and malformed view lengths, offsets, and buffer references. Test the C Data and IPC metadata for the supported routes separately.
- **19B — release evidence.** Verify public ingestion on installed artifacts and run the matched layout benchmarks. Record producer and transport differences, bytes copied and managed scratch under the common gate.

## 0.20.0 — complete temporal and decimal coverage

Depends on 0.19.0. Complete the date, timestamp, duration and Decimal128 domains started in 0.11. Add `Time32`, `Time64`, all three interval forms, and `Decimal32`, `Decimal64`, and `Decimal256`.

- Specify applicable comparisons and membership per type. Define calendar interval component rules independently of elapsed-time ordering. Document any opt-in unit conversion or rounding in the source-specific rule matrix.
- **20A — correctness.** Test every temporal unit and permitted width, timezone metadata, whole-day Date64 values, time-of-day bounds, negative epochs, all interval forms, and decimal precision, scale, sign and extrema. Use a lossless independent oracle for Decimal256 and document host representations that cannot carry the full domain.
- **20B — release evidence.** Record strict native ingestion and rule coverage on installed artifacts. Measure applicable full-call and rule costs by width and unit. Verify checked overflow and memory accounting for every conversion mode included in this release.

## 0.21.0 — collections and tagged variants

Depends on 0.20.0. Add `LargeList`, `FixedSizeList`, `ListView`, `LargeListView`, `Map`, `SparseUnion`, and `DenseUnion`.

- Extend collection-length and per-item rules, add map key and value rules, and dispatch union rules by the declared type ID. Define map key uniqueness as an explicit constraint where supported. Specify its workspace cost separately. Reuse the [nested occurrence and path contract](docs/CONTRACT.md#planned-arrow-collections-and-encodings-021022).
- **21A — correctness.** Verify sliced offsets, empty and null parents, overlapping and out-of-order views, map non-null keys and sortedness metadata, and sparse and dense union tags, active children and offsets. Match the independent oracle on exact logical counts and paths when multiple occurrences share physical storage.
- **21B — release evidence.** Test each layout on installed artifacts. Stress large child arrays, repeated views, depth limits, and cap and budget boundaries. Measure logical occurrences and physical input size separately.

## 0.22.0 — composable dictionary and run-end encoding

Depends on 0.21.0. Extend dictionary and run-end validation from the released scalar subset to the available built-in value types and nesting combinations permitted by each covered Arrow transport. Phases 0.23 and 0.24 cover permitted combinations involving their extensions.

- Apply underlying rules at each logical occurrence. Preserve global counts and paths through null indices, referenced nulls, null runs, clipped slices, and shared nested values. Use checked counters, bounded scratch, and borrowed buffers without expanding the input.
- **22A — correctness.** Compare small fixtures with an independently expanded oracle. Cover front and tail slices, nested encodings, unused dictionary entries, repeated keys, dictionary changes across batches, and runs spanning many logical rows. Verify bounded failures for invalid metadata, count overflow, and late structural errors.
- **22B — release evidence.** Exercise each permitted composition class through a public installed route on each binding. Record C Data and IPC restrictions separately. Stress large logical-to-physical ratios and measure managed scratch, physical input size, and logical throughput independently.

## 0.23.0 — canonical extensions

Depends on 0.22.0. Add JSON, UUID, Bool8, Opaque, fixed- and variable-shape tensors, and Timestamp With Offset. Parquet Variant follows in 0.24.

- Validate extension identity, metadata and storage, and the value semantics defined by each extension. Validate JSON syntax, tensor shape and element counts, and the UTC timestamp and minute offset fields. Verify Bool8's nonzero truth semantics. Preserve Opaque's external type identity and validate its declared Arrow storage.
- **23A — correctness.** Verify all permitted storage alternatives, encoding combinations, metadata and null policies, and independent positive and negative fixtures. Exercise numeric bounds and checked shape arithmetic for tensors, and define the supported JSON parser budgets.
- **23B — release evidence.** Verify extension metadata survives each designated ingestion route on installed artifacts. Measure parser or tensor validation scratch separately from producer buffers and any explicit output allocation.

## 0.24.0 — Parquet Variant

Depends on 0.23.0. Validate Arrow's canonical `arrow.parquet.variant` extension, including unshredded, shredded, and mixed values.

- Validate the extension metadata and recursive storage schema, the encoded metadata and value bytes, and the relationship between binary and typed values. Resolve fields by name as specified. Distinguish Arrow null, a present Variant null, and an absent shredded field. Include the permitted encodings for Variant metadata. See the [canonical Variant definition](https://arrow.apache.org/docs/format/CanonicalExtensions.html#parquet-variant).
- **24A — correctness.** Use independent fixtures for binary and shredded forms, primitive mappings, mixed and nested arrays and objects, malformed offsets and payloads, and conflicting representations. Exercise deterministic paths and counts, depth and budget boundaries, and the distinction between extension conformance errors and user-defined rule failures.
- **24B — release evidence.** Verify public ingestion on installed artifacts and match benchmarks by Variant form and payload size. Account separately for decoding scratch, producer and transport memory, and any explicit output allocation.

## Full Arrow type coverage before 1.0

Licanius will consider a stable 1.0 release only after it ships and verifies strict native validation for every built-in type in [Arrow Columnar Format 1.5](https://arrow.apache.org/docs/format/Columnar.html#data-types) and every [canonical extension documented in Apache Arrow 26.0.1](https://arrow.apache.org/docs/format/CanonicalExtensions.html). The 1.0 review must reconcile this baseline with the then-current stable Arrow specification. Community and custom extensions remain separately scoped.

- Maintain a coverage matrix for null, Boolean, every integer and float width, all four decimal widths, dates, times, timestamps, durations, all three calendar intervals, binary and UTF-8 layouts including views and fixed-size binary, all five list layouts, struct, map, both union layouts, dictionary, run-end encoding, and the canonical extensions. Record parameter domains, recursive child and encoding combinations allowed by the format, and applicable null semantics.
- At each type phase, verify public native Arrow ingestion for every added matrix entry on installed artifacts for Python and Node. Record the producer and version, fixture, public route, transport, and exact layout and metadata observed in the validator. Where a producer cannot construct a layout, use a conforming independent fixture on a supported route. Document strict schema, layout and value checks, applicable rules and compile-time rejection of unsupported rules. Track host-value mappings, coercion and normalization separately.
- Require an independent oracle for exact schema matching, structural and value validation, nulls, slices, batches, and deterministic capped diagnostics. Verify checked managed workspace, source immutability, and Arrow ownership and release behavior. Canonical extension coverage includes extension identity, metadata, and applicable storage and value semantics.
- Apply U1–U9 to each feature phase, including the installed Python wheel and npm artifact gates in 0.19–0.24. Record evidence as each phase ships and assign newly discovered gaps to approved pre-1.0 work.
- **Final qualification milestone.** After 0.24, rerun cross-type and cross-binding regressions on the exact released artifacts against the final coverage matrix. Audit release evidence, API compatibility, producer and transport restrictions, and the then-current stable Arrow format and canonical extensions. Close missing coverage or evidence before the stability review. The milestone uses the feature releases' evidence and has no separate version. A passing milestone makes 1.0 eligible for a maintainer decision.

## Planned validation follow-ups

These features have scoped acceptance criteria. Assign release versions when their phase plans are approved. The full Arrow type coverage gate remains the prerequisite for the 1.0 stability review.

- **Advisory rules and rollout policies.** After 0.13, allow explicitly selected rules to emit advisory findings while strict enforcement remains the default. Record separate exact advisory and blocking counts. Define precedence when both severities apply, and reserve bounded details so advisory volume cannot crowd out blocking findings. Verify an advisory-to-enforced policy change, mixed findings at caps zero and one, and parity across batching and workers.
- **Nested and scoped streaming failure output.** Extend the 0.14 failure stream once the relevant nested, row and dataset scopes are supported. Carry typed logical paths for nested failures and explicit scope for row and dataset findings. Define deterministic ordering, end-of-input handling for dataset findings and how a caller can identify rejected rows without an input-sized bitmap. Verify exact counts and paths, bounded buffering, slow-consumer behavior and cleanup on early exit.
- **Schema-driven test fixtures.** Build on the portable artifact and cross-binding tests to generate deterministic valid boundary cases and focused invalid cases with expected codes and paths. Start with numeric extrema, nullability, nested values and physical layout mismatches. Verify reproducibility and Python/Node parity on installed artifacts. Keep independently authored fixtures and oracles in the release gates.

## Future nested-model phases

These candidates extend the 0.7 type foundation. Each requires a separately scoped phase, version assignment, and a decision on 1.0 compatibility. The initial nested JSON reader in 0.9 depends on the 0.7 types.

- Evaluate string `Literal` annotations first among new scalar aliases. Compile `Literal["pending", "paid"]` to `Utf8` with the existing exact `OneOf` membership rule. Verify that Python, Arrow and raw JSON agree on accepted values and diagnostics for the equivalent explicit schema.
- Evaluate host mappings for dynamic-key records, such as an exact Python `dict[str, T]` and a JSON object. Define key traversal, duplicate-key behavior, and parity with the explicit Arrow `Map` representation planned in 0.21.
- Consider fixed-arity heterogeneous tuples when a concrete positional schema needs them. Map `tuple[int, str, bool]` to an exact Python tuple, a fixed-arity JSON array, and an Arrow `Struct` with stable position-based child names such as `_0`, `_1`, and `_2`. Verify arity and index-based diagnostics across input modes. The planned 0.7 list length rule covers homogeneous fixed-length collections. The Arrow coverage gate separately requires the explicit `FixedSizeList` layout.
- Evaluate host discriminated unions with a required literal discriminator and one compiled variant dispatch. Verify missing and unknown discriminators, variant-specific diagnostics, and OpenAPI mappings where supported. Phase 0.21 covers both explicit Arrow union layouts.
- Retain recursive model declarations with checked cycle/depth limits and statically parameterized generic models as candidates.

Define source and physical representations, error paths and counts, managed workspace bounds, strict and opt-in coercion semantics, and applicable OpenAPI and raw JSON coverage before accepting each feature. Require independent-oracle checks and matched benchmarks. See the [future nested contract](docs/CONTRACT.md#future-nested-model-extensions).

## Explicitly deferred / research queue

Deferred topics include GPU, persistent validation attestations or trusted statistics skipping, distributed execution, implicit coercion/repair, schema inference, monitoring/dashboards, custom Python callbacks in hot native paths, and comprehensive free-threaded CPython support. New scope needs an ADR, revised phase gate and reproducible evidence.

## Next work

The next planned phase is [0.6.0](#060--optimized-coercion-and-native-jsoncsv-ingestion), covering optimized coercion and native JSON and CSV ingestion.
