---
tags:
  - Planned work
search:
  boost: 0.25
---

# Licanius release roadmap

[Licanius 0.5.1](docs/releases/0.5.1.md) is the current release. See the [API reference](docs/API.md) for supported features. Each planned release delivers one usable feature set. Include its required public APIs, supported input and output paths, diagnostics, resource and ownership rules, documentation, and installed-artifact evidence in the same phase. An approved implementation plan can divide that work into reviewable packages.

Track unscheduled proposals in [GitHub enhancement issues](https://github.com/eddiethedean/licanius/issues?q=is%3Aissue+is%3Aopen+label%3Aenhancement). [ADR-032](docs/DECISIONS.md#adr-032--2026-12-06--narrow-the-feature-release-roadmap) records which proposals moved out of the release plan. [ADR-033](docs/DECISIONS.md#adr-033--2026-12-06--ship-complete-feature-sets) records how related work is grouped. The [full Arrow qualification milestone](#full-arrow-type-coverage-before-10) governs eligibility for 1.0.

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

## 0.6.0 — native flat JSON validation

Build on 0.5.1 and the existing scalar coercion path. Validate caller-owned JSON bytes and optionally return normalized rows, without building an intermediate decoded Python tree.

- Use released scalar descriptors for flat JSON objects. JSON strings use `Utf8` or `LargeUtf8`, booleans use `Bool`, and numbers use the declared signed or unsigned integer width or `Float32`/`Float64`. Preserve raw integer lexemes and follow the [numeric conversion contract](docs/CONTRACT.md#numeric-conversion-conformance-matrix). Declared keys are required. A present JSON null requires declared nullability.
- Keep validation strict by default. Coercibility checks and normalized output require explicit requests. Validate the entire input, reject duplicate and undeclared keys, document supported JSON framing, and bound parser depth, tokens and records. Account for source bytes, managed parser scratch and normalized output separately. A failed call returns no partial output.
- **6A — correctness.** Compare strict and coercing results with the independent scalar oracle. Cover missing keys and explicit nulls, unsupported descriptors, exact counts and capped order, all scalar conversion boundaries, malformed/trailing input, duplicate keys, escapes and UTF-8, and budget and limit boundaries. Verify immutable input and normalized output ownership, including a late failure.
- **6B — performance and memory.** Compare 100K/500K/1M text-heavy inputs with Python JSON decoding plus installed Licanius and applicable typed JSON peers under matched semantics. Measure report-only and normalized output separately, including throughput, input bytes, parser scratch, returned output and sampled RSS. Use the published 0.5.1 wheel for inherited row and coercion regressions. Apply U1–U9.

## 0.7.0 — nested validation across Python, Arrow and JSON

Build on released scalar schemas and the 0.6 JSON reader. Validate and explicitly normalize supported nested records with one reusable schema. Use exact Python dicts and lists, borrowed Arrow Struct and List buffers for strict validation, and the same declarations in the raw JSON API.

- Introduce reusable nested `ValidationModel` declarations as field annotations (`address: Address`, `products: list[Product]`), including repeated references to the same model and acyclic forward annotations. Support fixed-schema nested models and TypedDict declarations as Arrow `Struct` and exact Python dict values. Map `list[T]` to standard Arrow `List<T>` with 32-bit offsets and exact Python list values. Compile each reusable descriptor once; no per-value model construction. Support multidimensional lists, lists of nullable models, nullable lists and nullable nested structs; recursively normalize descriptors, with alternative offset widths and unsupported types explicit. See the [nested model contract](docs/CONTRACT.md#nested-models-07).
- Extend min/max/exact length to each list dimension and `Annotated` constraints to individual items and nested fields; support local external names via `Column` at every struct level. Define deterministic segment-based paths, nested value/shape/container failures, exact counts/order and bounded depth, metadata and diagnostics. Keep strict/report-only source identity; explicit nested coercion normalizes supported scalar leaves with copy-on-write ancestor containers, no partial output and unchanged subtree reuse.
- Extend the 0.6 native JSON APIs to fixed-schema nested objects and homogeneous lists. Check required keys and duplicates at every object depth, preserve raw integer lexemes and scalar token kinds, and reuse aliases, nullability, list lengths and item rules. Bound parser and traversal scratch and return normalized rows only after complete successful validation. [Nested JSON scope](https://github.com/eddiethedean/licanius/issues/88)
- Gate **7A:** independent nested oracle, empty/sliced/chunked values, offset widths, safely allocated malformed metadata, parent/child nulls, deterministic paths, recursion depth, list length and annotation parity. Ownership and bounded diagnostics, including oversized paths.
- Gate **7B:** budgets cover depth, metadata and algorithm scratch; no expanded collection dataset or unbounded per-value allocations. Measure representative nested shapes, depths/cardinalities, valid/invalid workloads and applicable baselines in bytes/s and rows/s.
- Gate **7C:** all U gates pass; supported shapes, representations and limitations documented.
- Gate **7D:** implement the Order/Address/Product acceptance schema in the contract, with model and equivalent TypedDict declarations, single row, many rows and Arrow parity. Test reused submodels, resolved forward references, multidimensional lists, per-element rules, aliases/collisions at each level, missing/extra fields, null containers vs null items, structural preflight, unsupported/recursive schemas and cyclic data handling, depth/budget boundaries and exact capped nested paths across workers/chunks. Verify strict/report-only identity and nested coercion copy-on-write/atomicity; no callbacks.
- Gate **7E:** run the [nested benchmark protocol](docs/PERFORMANCE.md#nested-model-benchmarks-07) against Pydantic BaseModel, Pydantic TypedDict and msgspec for equivalent Python inputs, plus applicable Arrow/Polars checks on native buffers. Measure full-call latency, logical child values/records, managed workspace invariance at fixed depth/schema/cap/workers, sampled RSS and retained normalized output. Use independent reference counts and matched semantics; no speed target assumed.
- **7F — nested JSON.** Verify the 7D order model against equivalent strict and explicitly coercing Python and raw JSON inputs. Check nested duplicates, malformed and trailing input, required keys, aliases, escapes, exact integer lexemes, depth, token and record limits, and late failures with no normalized result. Verify bounded scratch at fixed schema/depth/cap and parser limits. Compare matched Python decoding plus validation and native JSON calls at representative sizes, separating report-only, retained output and sampled RSS.

## 0.8.0 — strict Arrow temporal and decimal validation

Validate time, date and financial data across the Arrow temporal and decimal families. Build on exact scalar type declarations and ship the applicable metadata checks, value rules and supported Python representations together.

- Cover Date32, Date64, Time32, Time64, timestamps, durations, all three calendar interval forms, and Decimal32, Decimal64, Decimal128 and Decimal256. Specify exact units, timezone metadata, precision and scale, and the acceptable parameter domains for each layout. Define calendar interval component rules independently of elapsed-time ordering.
- Apply comparison, membership and divisibility where their semantics are defined. Document exact Python representations and their supported ranges, including the Date32 mapping for `datetime.date`. Preserve the full native Arrow domains even when a Python scalar mapping covers fewer values. Reject implicit unit, timezone, precision and scale changes.
- **8A — correctness.** Verify all temporal units and widths, date and leap boundaries, whole-day Date64 values, time-of-day bounds, negative epochs, interval components and timezone metadata. Use a lossless oracle for decimal precision, scale, sign, extrema and rules through Decimal256. Cover nulls, checked overflow and deterministic primary findings. Reject unsupported rules or representations explicitly.
- **8B — release evidence.** Verify strict native ingestion and rule coverage on installed Python wheels. Measure full-call and rule costs by width and unit, mixed-invalid inputs, compilation, managed workspace and RSS. Apply U1–U9. Carry the same layout fixtures forward to Node acceptance in 13E.

## 0.9.0 — explicit Arrow text conversion

Check which Arrow text values can convert to supported scalar targets, or request typed Arrow output using the same exact conversion rules. Build on released scalar parsers and borrowed Arrow string buffers.

- Provide a report-only path over supported UTF-8 and Large UTF-8 buffers. Keep strict `validate_many` on exact physical types. Separately request typed arrays or batches under documented output limits. Treat invalid tokens as validation failures and return no partial normalized result. Verify sources stay immutable and converted output owns its allocated buffers. [Typed output scope](https://github.com/eddiethedean/licanius/issues/91)
- **9A — correctness and ownership.** Use the scalar oracle and [numeric conversion matrix](docs/CONTRACT.md#numeric-conversion-conformance-matrix) for exact values, float bits and error precedence. Cover nulls, malformed layouts and tokens, offsets, slices, chunks and workers, with deterministic capped diagnostics. Check workspace and output limits at exact-fit and insufficient capacity, and retained output after releasing the source. Reject invalid tokens without null substitution or partial output.
- **9B — performance and memory.** Measure 100K/1M/5M rows with repeated and unique tokens and valid, sparse-invalid and all-invalid inputs. Compare report-only and retained output separately with applicable PyArrow or Polars baselines. Record output buffers, managed scratch, producer memory and sampled RSS, and disclose differences in failure policy and output representation. Apply U1–U9.

## 0.10.0 — top-level row predicates

Build on compiled scalar rules. Express typed comparisons and compound predicates between supported top-level fields of the same row.

- Define compatible field types, null propagation, and cell and row failure attribution and ordering. Validate typed references at compilation. Use the same semantics for each included input route and document the supported route matrix.
- **10A — correctness.** Verify compiled references, invalid and incompatible operands, null logic, counters and overflow, and mixed-scope caps and order across batches and workers against an independent oracle.
- **10B — resources and release.** Document rule complexity and checked reservations. Compare applicable native baselines, verify fused-rule parity, and apply U1–U9.

## 0.11.0 — ordered dataset validation

Build on scoped diagnostic ordering and the relevant scalar descriptors. Carry bounded state across batches for monotonicity, integer sequence gaps, and exact grouped count and sum bounds over explicitly ordered keys.

- Verify key ordering during the scan and define null policies and failure attribution across cell, row and dataset scopes. Support exact grouped sums over supported signed and unsigned integers and fixed-scale decimal coefficients. Reserve accumulator capacity for the supported row and value domains so partition totals and cancellation preserve the result.
- **11A — correctness.** Use independent oracles across slices, batches, empty batches and worker settings. Cover ties, gaps, group boundaries, out-of-order input, nulls, exact integer and decimal sums, order of capped findings, cancellation, and totals beyond input width.
- **11B — resources and release.** Verify exact-fit and insufficient budgets, and demonstrate bounded managed state as row and group counts grow at fixed configuration. Benchmark against equivalent SQL or Polars checks where applicable. Apply U1–U9.

## 0.12.0 — portable validation contracts

Save and reuse a compiled validation schema across deployments. Build on compiled scalar and nested schemas and define a versioned, round-trippable [contract artifact](docs/CONTRACT.md#portable-contracts-012) with equivalent validation semantics and no user-code execution when loading.

- Specify exactly which released rules the artifact represents. Preserve field order, source names, nullability, nested paths, physical layouts and lossless literal parameters, including UInt64 and supported decimal parameters. Reject unsupported artifact versions, declarations and rules explicitly.
- **12A — artifact parity and loading limits.** Use installed artifacts to verify round trips of compiled declarations, exact type parameters, accepted inputs, exact counts and capped findings. Exercise the library loader directly with encoded and nested schemas in scope, malformed or unsupported artifacts, byte and depth limits, and exact-fit and one-byte-short workspace budgets. Verify checked allocation during parsing and compilation and failure without a partial schema. Report loading and validation costs separately.
- **12B — shared fixture.** Export the [shared-order-model artifact](docs/CONTRACT.md#portable-contracts-012) using the installed 0.12 release. Retain the exact bytes and hash, exporter version, Arrow fixtures and independent expected results for 13D. Apply U1–U9.

## 0.13.0 — Node.js Arrow validation

Validate an Arrow pipeline on Node with the same portable schema and Rust rules as Python. Build on 0.12 portable contracts and ship the typed npm API, native Node-API addon, CPU Arrow IPC route and supported Apache Arrow JS table route together.

- Define the synchronous API, supported runtimes and platforms, borrowing/copying, owned input lifetime and event-loop behavior in the approved phase plan. Preserve exact physical type checks, full-width numeric parameters, exact failure counts and ordered capped findings, and checked managed-workspace reservations.
- Extend the [Arrow coverage matrix](#full-arrow-type-coverage-before-10) from Python to Node. Record concrete routes for previously shipped layouts, including those introduced in 0.7 and 0.8. Where Arrow JS cannot supply a layout, verify independently generated fixtures through IPC or another supported public native route. Distinguish producer, transport and validator gaps. Include reusable native-owned input if verified lifetime and measured preparation costs justify it.
- **13A — correctness and ownership.** Verify the installed Node path against an independent oracle and matched Python fixtures. Cover full-width extrema, logical nulls, malformed/unsupported input, cap zero, and exact-fit and one-byte-short budgets. Verify source immutability and lifetime/cleanup.
- **13B — performance and memory.** Measure 100K/1M/5M Arrow rows with matched valid and invalid cases. Measure the IPC and Arrow JS routes from caller input to report, including any conversion, encoding, copying and decoding. Record copied bytes, managed workspace, retained input and sampled RSS separately. Use the [Node benchmark protocol](benchmarks/README.md#native-nodejs-prototype) where applicable.
- **13C — packaging and publication.** Install exact candidate npm tarballs in clean environments. Verify the addon, TypeScript declarations, public examples, declared support matrix, hashes and dependencies. Rehearse the reviewed npm release procedure and apply U1–U9 to the npm and native artifacts.
- **13D — one model in Python and JavaScript.** Load the unchanged contract artifact exported by the installed 0.12 package through the public APIs of both installed bindings. Validate the same Arrow IPC data in Python and plain JavaScript. Match the oracle on exact type parameters, acceptance, failure counts, and ordered capped row positions, paths and codes. Verify round trips for shared schemas and rules, publish runnable examples and fixtures, and check unknown versions and unsupported declarations.
- **13E — producer and transport conformance.** For each declared Arrow JS producer version, verify exact layout, metadata, slices, batches, nulls, full-width integers and unsupported input behavior against independent fixtures and the IPC route. Check known reservations before encoding or copying and establish buffer lifetimes before claiming a copy-free route. For the previously shipped Arrow type families, verify a public Node route and matched Python results through the coverage matrix. Record fallback routes and certify the temporal/decimal domains and inherited nested layouts with installed artifacts.

Phases 0.14–0.17 extend strict native Arrow coverage. Each newly added layout must have a verified public route on both bindings before release.

## 0.14.0 — remaining Arrow scalar and byte layouts

Build on the flat Arrow validator. Add `Null`, `Float16`, `FixedSizeBinary`, `BinaryView`, and `Utf8View`.

- Validate all-null arrays against the declared null policy, reuse applicable finite-value and numeric rules for Float16, and support applicable byte and text rules over fixed-stride and view buffers. Keep byte width and layout exact in strict schemas.
- **14A — correctness.** Verify Float16 extrema, signed zero, subnormals, NaN and infinities, exact binary widths, and UTF-8 rules against independent fixtures. Exercise empty and sliced inputs, inline and referenced views, multiple backing buffers, and malformed view lengths, offsets, and buffer references. Test the C Data and IPC metadata for the supported routes separately.
- **14B — release evidence.** Verify public ingestion on installed artifacts and run the matched layout benchmarks. Record producer and transport differences, bytes copied and managed scratch under the common gate.

## 0.15.0 — Arrow collections and unions

Build on strict nested Arrow validation. Add `LargeList`, `FixedSizeList`, `ListView`, `LargeListView`, `Map`, `SparseUnion`, and `DenseUnion`.

- Extend collection-length and per-item rules, add map key and value rules, and dispatch union rules by the declared type ID. Define map key uniqueness as an explicit constraint where supported. Specify its workspace cost separately. Reuse the [nested occurrence and path contract](docs/CONTRACT.md#planned-arrow-collections-and-encodings-015016).
- **15A — correctness.** Verify sliced offsets, empty and null parents, overlapping and out-of-order views, map non-null keys and sortedness metadata, and sparse and dense union tags, active children and offsets. Match the independent oracle on exact logical counts and paths when multiple occurrences share physical storage.
- **15B — release evidence.** Test each layout on installed artifacts. Stress large child arrays, repeated views, depth limits, and cap and budget boundaries. Measure logical occurrences and physical input size separately.

## 0.16.0 — composable dictionary and run-end encoding

Build on verified strict validation for the underlying value layouts. Extend dictionary and run-end validation from the released scalar subset to the available built-in value types and nesting combinations permitted by each covered Arrow transport. The canonical extension phase covers permitted combinations involving its extension types.

- Apply underlying rules at each logical occurrence. Preserve global counts and paths through null indices, referenced nulls, null runs, clipped slices, and shared nested values. Use checked counters, bounded scratch, and borrowed buffers without expanding the input.
- **16A — correctness.** Compare small fixtures with an independently expanded oracle. Cover front and tail slices, nested encodings, unused dictionary entries, repeated keys, dictionary changes across batches, and runs spanning many logical rows. Verify bounded failures for invalid metadata, count overflow, and late structural errors.
- **16B — release evidence.** Exercise each permitted composition class through a public installed route on each binding. Record C Data and IPC restrictions separately. Stress large logical-to-physical ratios and measure managed scratch, physical input size, and logical throughput independently.

## 0.17.0 — canonical Arrow extensions

Build on verified Arrow storage, nested and encoding validation for the layouts each extension uses. Add JSON, UUID, Bool8, Opaque, fixed- and variable-shape tensors, Timestamp With Offset, and Parquet Variant in one release.

- Validate extension identity, metadata and storage, and the value semantics defined by each extension. Validate JSON syntax, tensor shape and element counts, and the UTC timestamp and minute offset fields. Verify Bool8's nonzero truth semantics. Preserve Opaque's external type identity and validate its declared Arrow storage.
- **17A — extension correctness.** Verify all permitted storage alternatives, encoding combinations, metadata and null policies, and independent positive and negative fixtures. Exercise numeric bounds and checked shape arithmetic for tensors, and define the supported JSON parser budgets.
- **17B — extension release evidence.** Verify extension metadata survives each designated ingestion route on installed artifacts. Measure parser or tensor validation scratch separately from producer buffers and any explicit output allocation.
- For the canonical `arrow.parquet.variant` extension, cover unshredded, shredded and mixed values. Validate extension metadata and recursive storage schema, the encoded metadata and value bytes, and the relationship between binary and typed values. Resolve fields by name as specified. Distinguish Arrow null, a present Variant null, and an absent shredded field. Include the permitted encodings for Variant metadata. See the [canonical Variant definition](https://arrow.apache.org/docs/format/CanonicalExtensions.html#parquet-variant).
- **17C — Variant correctness.** Use independent fixtures for binary and shredded forms, primitive mappings, mixed and nested arrays and objects, malformed offsets and payloads, and conflicting representations. Exercise deterministic paths and counts, depth and budget boundaries, and the distinction between extension conformance errors and user-defined rule failures.
- **17D — Variant release evidence.** Verify public ingestion on installed artifacts and match benchmarks by Variant form and payload size. Account separately for decoding scratch, producer and transport memory, and any explicit output allocation.

## Full Arrow type coverage before 1.0

Licanius will consider a stable 1.0 release only after it ships and verifies strict native validation for every built-in type in [Arrow Columnar Format 1.5](https://arrow.apache.org/docs/format/Columnar.html#data-types) and every [canonical extension documented in Apache Arrow 26.0.1](https://arrow.apache.org/docs/format/CanonicalExtensions.html). The 1.0 review must reconcile this baseline with the then-current stable Arrow specification. Community and custom extensions remain separately scoped.

- Maintain a coverage matrix for null, Boolean, every integer and float width, all four decimal widths, dates, times, timestamps, durations, all three calendar intervals, binary and UTF-8 layouts including views and fixed-size binary, all five list layouts, struct, map, both union layouts, dictionary, run-end encoding, and the canonical extensions. Record parameter domains, recursive child and encoding combinations allowed by the format, and applicable null semantics.
- Before the Node release, verify new layouts on installed Python wheels and retain their conformance fixtures for gate 13E. Starting with the Node release, verify each added matrix entry through public native Arrow ingestion on installed artifacts for both bindings. Record the producer and version, fixture, public route, transport, and exact layout and metadata observed in the validator. Where a producer cannot construct a layout, use a conforming independent fixture on a supported route. Document strict schema, layout and value checks, applicable rules and compile-time rejection of unsupported rules. Track host-value mappings, coercion and normalization separately.
- Require an independent oracle for exact schema matching, structural and value validation, nulls, slices, batches, and deterministic capped diagnostics. Verify checked managed workspace, source immutability, and Arrow ownership and release behavior. Canonical extension coverage includes extension identity, metadata, and applicable storage and value semantics.
- Apply U1–U9 to each feature phase, including the installed Python wheel and npm artifact gates in 0.14–0.17. Record evidence as each phase ships and assign newly discovered gaps to approved pre-1.0 work.
- Carry parser and FFI fuzz, property and sanitizer coverage, portability and reproducible-build checks, API review, and stress and leak tests in the phases that introduce or change those paths. Record trust boundaries, release evidence and independent review of changed unsafe boundaries.
- For phases that change Python Arrow ingestion or execution, verify compatibility on installed wheels across the declared producer, version and OS matrix. Exercise PyArrow and Polars, and pandas on documented Arrow paths. Verify ownership and exactly-once cleanup across repeated and concurrent independent calls, producer failures, and supported cancellation or interruption paths. Repeat this matrix during final qualification.
- **Final qualification milestone.** After the Arrow coverage phases, rerun cross-type and cross-binding regressions on exact released artifacts. Verify native scalar parity and advertised SIMD hardware. Include at least 10,000 fixed-seed generated valid batches across layouts, 1,000 repeated import/release cycles with exactly-once lifetime assertions and no measured monotonic managed growth, and representative 100M-row stress and large reports. Audit compatibility, dependencies, licensing, reproducibility, security review, and the then-current stable Arrow format and canonical extensions. Rerun the primary performance matrix on a dedicated host, record RSS method and uncertainty, revalidate public performance claims, and rehearse the release workflow. Close any release-blocking defects, regressions, or coverage and evidence gaps. Qualification is unversioned and makes 1.0 eligible for a separate maintainer decision.

## Planned validation follow-ups

These features have scoped acceptance criteria. Assign release versions when their phase plans are approved. The full Arrow type coverage gate remains the prerequisite for the 1.0 stability review.

- **Advisory rules and rollout policies.** After scoped dataset rules, allow explicitly selected rules to emit advisory findings while strict enforcement remains the default. Record separate exact advisory and blocking counts. Define precedence when both severities apply, and reserve bounded details so advisory volume cannot crowd out blocking findings. Verify an advisory-to-enforced policy change, mixed findings at caps zero and one, and parity across batching and workers.
- **Nested and scoped streaming failure output.** Extend the [proposed failure stream](https://github.com/eddiethedean/licanius/issues/98) once the relevant nested, row and dataset scopes are supported. Carry typed logical paths for nested failures and explicit scope for row and dataset findings. Define deterministic ordering, end-of-input handling for dataset findings and how a caller can identify rejected rows without an input-sized bitmap. Verify exact counts and paths, bounded buffering, slow-consumer behavior and cleanup on early exit.
- **Schema-driven test fixtures.** Build on the portable artifact and cross-binding tests to generate deterministic valid boundary cases and focused invalid cases with expected codes and paths. Start with numeric extrema, nullability, nested values and physical layout mismatches. Verify reproducibility and Python/Node parity on installed artifacts. Keep independently authored fixtures and oracles in the release gates.

## Future nested-model phases

These candidates extend the 0.7 type foundation. Each requires a separately scoped phase, version assignment, and a decision on 1.0 compatibility.

- Evaluate string `Literal` annotations first among new scalar aliases. Compile `Literal["pending", "paid"]` to `Utf8` with the existing exact `OneOf` membership rule. Verify that Python, Arrow and raw JSON agree on accepted values and diagnostics for the equivalent explicit schema.
- Evaluate host mappings for dynamic-key records, such as an exact Python `dict[str, T]` and a JSON object. Define key traversal, duplicate-key behavior, and parity with the explicit Arrow `Map` representation planned in 0.15.
- Consider fixed-arity heterogeneous tuples when a concrete positional schema needs them. Map `tuple[int, str, bool]` to an exact Python tuple, a fixed-arity JSON array, and an Arrow `Struct` with stable position-based child names such as `_0`, `_1`, and `_2`. Verify arity and index-based diagnostics across input modes. The planned 0.7 list length rule covers homogeneous fixed-length collections. The Arrow coverage gate separately requires the explicit `FixedSizeList` layout.
- Evaluate host discriminated unions with a required literal discriminator and one compiled variant dispatch. Verify missing and unknown discriminators, variant-specific diagnostics, and OpenAPI mappings where supported. Phase 0.15 covers both explicit Arrow union layouts.
- Retain recursive model declarations with checked cycle/depth limits and statically parameterized generic models as candidates.

Define source and physical representations, error paths and counts, managed workspace bounds, strict and opt-in coercion semantics, and applicable OpenAPI and raw JSON coverage before accepting each feature. Require independent-oracle checks and matched benchmarks. See the [future nested contract](docs/CONTRACT.md#future-nested-model-extensions).

## Explicitly deferred / research queue

Deferred topics include GPU, persistent validation attestations or trusted statistics skipping, distributed execution, implicit coercion/repair, schema inference, monitoring/dashboards, custom Python callbacks in hot native paths, and comprehensive free-threaded CPython support. New scope needs an ADR, revised phase gate and reproducible evidence.

## Next work

The next planned phase is [0.6.0](#060--native-flat-json-validation), covering strict validation and explicit normalization of native flat JSON.
