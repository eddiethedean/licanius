# Licanius release roadmap

State: **unreleased**. This plan starts at 0.1.0, not the prototype's version number. A phase is a deliverable with an explicit release gate, not a sprint, estimate, or unconditional promise. Dependencies flow in order. Parallel research is fine, but new public behavior must pass its own release gate before publication.

## Universal gates U1–U9 (every phase)

- **U1 — scope:** all mandatory phase acceptance bullets satisfied; changed public contract, supported and unsupported layouts, dependency and platform support documented. No silent enlargement of scope.
- **U2 — correctness:** all inherited and new tests pass on the declared support matrix; independent reference oracle, negative cases and deterministic randomized seeds are recorded. Unsupported input fails explicitly.
- **U3 — ownership:** no input modification, implicit conversion, unexpected output reconstruction or escape of borrowed buffers. Strict/report-only validation preserves the source; explicit normalization may construct requested output and must document sharing, output allocation, failure atomicity and ownership. Lifetime/release-count tests pass; review unsafe Rust invariants when affected. Arrow export allocation is outside the engine's zero-copy promise and must be reported.
- **U4 — memory:** reserve explicitly accounted workspace before handing off input whenever possible; reject too-small budgets with a stable exception, no partial success. Show managed bytes on at least 100K/1M/5M rows at a fixed schema/cap/worker configuration, and sampled RSS plus baseline and peak. No dataset-proportional scratch for rules advertised as bounded. Document any exception and scope, never report managed workspace as RSS.
- **U5 — diagnostics:** exact failure count and deterministic capped order independent of supported batching/threading. Test cap 0, 1, typical 100 and a cap greater than errors; structural failures are distinct from cell/row failures. No input values in default diagnostics.
- **U6 — performance:** execute the phase benchmark suite using a release build and independent semantic oracle. Record distributions, pinned environments, raw outputs, and all regressions/unsupported comparisons. See [performance policy](docs/PERFORMANCE.md); target failures require correction or an explicitly documented, approved tradeoff, not silently lowering the gate.
- **U7 — packaging:** source build, actual installed wheels on the declared OS/arch/Python matrix, imports and public examples pass. Record hashes, dependency lock and toolchain. No host-specific flags in portable wheels. Unpublished functionality is not advertised.
- **U8 — documentation:** complete the release evidence record, changelog, API examples, migration notes when applicable, and known limitations. Owner approval is recorded for any accepted tradeoff.
- **U9 — publication:** authorized maintainer approves the exact release commit and artifacts; the release procedure in [RELEASING.md](docs/RELEASING.md) must be satisfied. No publication from an unreviewed development branch.

All universal gates are mandatory. A failed, missing or unknown mandatory test is not a pass. A phase may be rescheduled by explicitly revising this plan, not by marking gates passed without evidence.

## 0.1.0 — strict primitive validation

**Outcome:** a small trustworthy validator for already-loaded Arrow-compatible data.

Scope:
- Define declarative Python schema compilation and native model for UInt8, UInt64, Float64; required and nullable fields, inclusive and exclusive numeric bounds (`Ge`, `Gt`, `Le`, `Lt`, inclusive `Range`), finite floats, and reusable positive/negative/nonnegative/nonpositive float aliases. Combine bounds at compilation. Choose public API and error codes before implementation; see proposed [contract](docs/CONTRACT.md#basic-constraints-and-reusable-types).
- Normalize supported Python type annotations to canonical Licanius descriptors at schema compilation (`float` → `Float64` initially). Explicit widths remain available; aliases never cast or infer input representations. Introduce other Python aliases when their canonical types ship; see [annotation mappings](docs/CONTRACT.md#python-annotation-mappings).
- Exact ordered names and Arrow physical types; never coerce. Accept conforming CPU Arrow array/stream capsules for record batches and tables. Chunked tables must be correct, with global row numbers; unsupported root struct shapes, encodings, producers and types reject. Direct Polars is a supported producer only after the conformance tests pass.
- Scalar Rust checks, deterministic ordered error prefix, exact count and explicit budget. No parallelism yet; keep scalar reference permanently.
- Define Python/native separation, typed immutable compiled schema, fail-safe error classes. Document copying at producer boundary vs no copying within consumer.
- Make schema mismatches actionable: explain expected and actual physical types, Python alias normalization, missing/extra/order mismatches, and valid explicit descriptor alternatives. Provide a metadata-only schema check (`check_schema`) with bounded deterministic details. Add a schema workspace estimate with an itemized native reservation and required bytes on budget failure when computable before consumption. Provide readable report summaries and `raise_for_errors()`.
- Decide project license, Python/package/platform support, Rust MSRV and ownership/publication setup; publish 0.1.0 only after those decisions.

Phase gates:
- **1A:** complete scalar oracle for all three types; boundaries (integer min/max, signedness mismatch, strict float, NaN/±inf), nullability, empty data, slices, multi-batch counts, schema mismatch, unsupported type, budget exact/one-byte-short. Prove `float` alias parity with `Float64`, including ranges, nullable annotations and physical-type rejection.
- **1B:** address identity for supported primitive buffers and validity bitmap; producer release called once on successful import, rejection, early failure and exception; no retention after call. Native FFI invariants reviewed.
- **1C:** on three-column layouts, cap 100: bounded managed workspace target ≤ 64 KiB with single worker for 100K–5M rows; 5M valid and 1M invalid measured with PyArrow compute and native Polars baselines. No promised speed multiplier yet; report limitations.
- **1D:** install wheels on Linux x86_64, macOS arm64, Windows x86_64 with CPython 3.11 and 3.12; test sdist build, version consistency and PyPI publishing dry-run. Additional platform claims require actual execution. All U gates pass.
- **1E:** metadata-only checks identify schema mismatches without scanning rows or consuming one-pass sources; verify deterministic capped explanations and alias hints. Estimated reservations match actual reservations for supported known configurations; test unknown estimates and budget exception details. Report summary and raising helper preserve exact counts, truncation, and default value privacy.
- **1F:** verify inclusive/exclusive lower and upper bounds, equal-to-boundary cases, integer extrema, adjacent representable floats, signed zero, nonfinite values, empty/contradictory intervals and combined rules. Prove alias/explicit-rule equivalence, deterministic primary errors and no separate full-data pass per compatible bound.

## 0.2.0 — fixed-width Python rows and basic optional coercion

Depends on 0.1.0. Outcome: a reusable validator for common numeric data and streaming sources.

Scope:
- UInt8/16/32/64, Int8/16/32/64, Float32/64, Bool; exact Arrow physical types. Define Float32 Python representability and bounds, bool-vs-int distinction and finite semantics.
- Enable built-in `int` → `Int64` and `bool` → `Bool` annotations, with fixed default width/signedness and exact Python value types. Explicit descriptors select other widths and unsigned types.
- Extend numeric comparison constraints to every supported width, add exact `Eq`/`Ne`, `MultipleOf` for integers and documented finite floating-point divisibility semantics, plus reusable `PositiveInt`, `NonNegativeInt`, `NegativeInt` and `NonPositiveInt` aliases. Compile compatible constraints into a single validation plan.
- Exact Python dictionaries and one-pass iterable input with strict validation as the default. Missing, extra and wrong types reported under explicit row rules; no dictionary key coercion or guaranteed free-threaded execution.
- Ship basic opt-in scalar coercion early, focused on text from user input and already-decoded JSON/CSV rows. `validate_rows(..., coerce=True)` checks converted native values and returns only a report; `coerce_rows(...)` explicitly returns normalized Python dictionaries on success, preserving the original input and reusing unchanged rows. Cover decimal integer/float strings, boolean text, integral finite float-to-integer, lossless integer-to-float, and explicit boolean 0/1; enforce existing bounds, finite values, precision, nullability and shape. Use a shared native text parser with a bounded token policy; define exact grammar and source-independent error codes in [the coercion contract](docs/CONTRACT.md#optional-coercion).
- RecordBatchReader and one-pass stream ingestion, chunk offsets, global report counts, graceful exception/cleanup. Unbounded calls rely on the caller providing a terminating source. Optional `max_batches` for Arrow readers and `max_rows` for Python iterables enforce consumption limits with an explicit limit-exceeded exception and no partial success; see [the contract](docs/CONTRACT.md#02-streaming-limits).
- Cached compiled schemas; Arrow and row semantics share policy, not necessarily internal loops.
- Provide `validate_row(row)` for strict one-record checks and explicit `Column("external name")` metadata for mapping Python field names to existing Arrow columns or Python dictionary keys without renaming data. Extend workspace estimates and mismatch explanations to the new type set and row path.

Phase gates:
- **2A:** independent reference tests for extrema, each width, Float32 representability and nullable/bool behavior; mixed-width 11-type schemas, 16+ fields; exact Python objects and one-pass iterator ownership. Test `int`/`bool`/`float` alias parity, Int64 overflow, bool/int non-substitution, `Annotated` constraints, optional unions, and mismatched Arrow physical types.
- **2B:** all fault/early-stop stream tests, batch partitions, empty batches, chunk/slice parity and global counts. Test zero, below/exact/over-limit finite inputs and endless sources with limits, including empty batches and producer errors on the end-of-stream probe. Verify exactly-once release and no partial success on limit failure. Budgets bound library-controlled workspace, with no unbounded queue.
- **2C:** cap 100 fixed schema workspace ≤ 64 KiB single-threaded Arrow; row path bounded by schema/report not N, documented exact capacities. Run 500K Python dict comparisons to Pydantic/msgspec per-row and bulk; verify strict guard differences, GC and retained output.
- **2D:** all U gates pass, with API and support matrix updated.
- **2E:** single-row validation matches a one-row batch, including invalid shape/value cases and budgets. External-name mappings reject collisions at compile time and preserve source names, exact field policies, original data identity, and deterministic diagnostic order.
- **2F:** coercion off/on acceptance and independent-oracle parity for every supported width, boolean, signs/whitespace, empty/oversized/malformed strings, overflow, fractional/lossy conversion, nonfinite/precision and nullability; no arbitrary conversion callbacks or input mutation. Verify cap/order, budget preflight, unchanged list/row identity, partial conversion copy-on-write and no normalized output on invalid batches. Benchmark report-only vs retained output for 100K/500K correctly typed, 10% converted, all-string and repeated/unique-token rows, including applicable lax Pydantic and msgspec semantics; separate native scratch from Python output/RSS.
- **2G:** every numeric width supports comparison and equality rules, and supported divisibility rules match an independent oracle, including negative values, zero, invalid divisors, extrema and floating-point representation boundaries. Document the precise floating-point multiple-of policy and test common decimal-looking values. Verify equivalent Arrow, Python row and opt-in coercion results, alias expansion, and measured combined-rule overhead.

## 0.3.0 — measured native parallelism and fused numeric kernels

Depends on 0.2.0. Outcome: competitive throughput without a dataset-sized mask.

Scope:
- Fused type-specialized null/range/finite checks; native parallel partitioning, adaptive work estimates and serial threshold.
- Offset-aware bitmap words, all-valid/all-null/sparse/mixed paths and tile-based diagnostic collection; avoid allocating expanded masks. Integer bound specialization and wrapping-safe comparisons with independently proven equivalent edge behavior.
- Portable scalar fallback; runtime-selected SIMD only on proven supported instruction sets. ARM NEON and x86 AVX2 are targets, AVX-512 optional only with hardware parity and measured benefit. Never require the developer's host CPU flags in a public wheel.
- Explicit requested worker maximum and effective worker reporting; GIL released only on safely owned native buffers. Persistent pool reuse is opt-in, with bounded retention/fork documentation if evidence supports it.
- Extend workspace estimation to requested/effective workers and scheduling assumptions. Offer opt-in exact failure-count breakdowns by field and error code independent of the sampled detail cap, with explicit schema/rule/worker-sized memory accounting.
- Optimize the text coercion path using native-width integer parsing and boxing, schema-order lookup with verified fallback, changed-row construction from checked keys, and an optional adaptive bounded per-field text/immutable-value cache. Benchmark standard vs alternative correctly rounded parsers, SIMD and profile-guided optimization (PGO) only where evidence warrants them; measure cache hit-rate, bypass and budget fallback. Keep cache off by default unless evidence supports changing that default.

Phase gates:
- **3A:** byte-for-byte diagnostic/count parity against scalar across 1/2/4/8 requested workers, repeated runs, partition changes, bitmap offsets 0–63, sparse/dense/null/NaN cases, SIMD vector boundaries and tails. Test fallback and every advertised backend on real hardware.
- **3B:** no N-proportional scratch on ordinary numeric path; cap 100 and ≤8 workers, three columns target ≤ 128 KiB managed. 100M rows stress test (or documented dedicated suitable runner) and large/small workspaces; exact budget boundaries.
- **3C:** run at least 3 fresh-process repeats for 5M valid and 1M all-invalid, plus nullable/sparse/100M and 10K latency. Target 2× faster than matching PyArrow compute or Polars expression baseline on selected 5M valid representative workload and ≥1.5× improvement against 0.2.0 scalar on at least one parallel target. No >15% repeatable regression on established primary workloads without documented approved tradeoff; record ceiling/memory bandwidth and overhead.
- **3D:** all U gates pass; release wheels portable, SIMD backend and effective worker count reproducible.
- **3E:** estimate bounds cover supported worker configurations and explain input-dependent uncertainty. Opt-in aggregate counts match the independent oracle at every worker count and cap, including cap zero; verify deterministic presentation, checked overflow, budget boundaries, and overhead with summaries enabled and disabled.
- **3F:** compare each coercion optimization and final combinations against 0.2 release, including single-row user input, 100K/500K/1M sparse/dense text conversions, repeated and high-cardinality tokens, and failure/overflow cases. Verify identical reports/normalized values, deterministic fallback, fixed cache capacity and actual budget accounting. Keep only proven optimizations with documented tradeoffs and apply U6 regression policy.

## 0.4.0 — encoded Arrow and large error budgets

Depends on 0.3.0. Outcome: validate physical compression directly and collect globally bounded reports.

Scope:
- Explicit storage descriptors for run-end and dictionary encodings, logical rows preserved. Run-end weighted counts, slice clipping; dictionary checks referenced values only, null keys and null values separately, malformed indices rejected safely. No decode or silent storage interchange.
- Use bounded cache for dictionary outcomes; measure cost vs flat path, no assumed speed advantage.
- Global report quota/prefix allocation for large max_errors. Exact count then deterministic bounded fill or equivalent safe algorithm; small-cap strategy selected from evidence. Account output-construction costs separately.

Phase gates:
- **4A:** encoded-vs-flat oracle for logical count and prefix, multiple index widths, nonzero slices, unreferenced invalid dictionary entries, nulls, empty/run-boundary and malformed safe fixtures.
- **4B:** report capacity scales O(K + W + F + bounded cache) for adaptive large-cap strategy, not O(K×W). 1M all-invalid / 100K cap and 100 rows / 1M cap test budget boundaries and exact prefix at 1/4/8 workers. No expansion proportional to logical rows. Document Python report allocations separately.
- **4C:** 20M logical run-end rows with 1K runs, flat equivalent; show algorithmic skip and physical bytes; 5M dictionary/flat measured even if slower. Repeat on two hardware families before claiming SIMD portability.
- **4D:** all U gates pass; storage descriptors remain opt-in and unsupported encodings explicit.

## 0.5.0 — variable-width and nested foundations

Depends on 0.4.0.
- Arrow UTF-8 / LargeUTF-8, binary / large binary, and explicit `MinLength`, `MaxLength`, `ExactLength` constraints. String length counts Unicode code points by default, binary length counts bytes, collection length counts elements; expose explicit byte-length checks for strings. Add `StartsWith`, `EndsWith`, `Contains`, `NonEmptyStr` and an explicit nonblank rule. No copying value payloads internally. Only bounded per-value algorithms; avoid unchecked offsets.
- Enable `str` → UTF-8 and `bytes` → binary annotations; larger physical offset widths remain explicit. Support typed `list[T]` annotations only for the supported list shapes, recursively normalizing supported element types.
- Introduce explicitly supported list/struct shapes with child nullability, path/order and parent-null semantics; support min/max/exact list length. Keep recursion and diagnostic path memory bounded. Add a compiled `Pattern` regex constraint with explicit match/search semantics, supported syntax and bounded complexity; reject unsupported regex constructs, excessive patterns or limits at compilation.
- Add native raw JSON and CSV primitive row adapters for explicit validation/coercion and optional normalized output (`validate_json`, `coerce_json`, `validate_csv`, `coerce_csv` or equivalent). Share scalar parsers with Python rows and avoid intermediate Python string/row trees; bound record/token/depth scratch and distinguish parser/input/output memory. JSON preserves token types and rejects duplicate/undeclared keys under a documented policy. CSV uses reusable decoded-record buffers, explicit header/dialect/empty-null policy and UTF-8 checks. Start with caller-owned bytes; define separately supported streaming/batch APIs and output atomicity.
- Add opt-in Arrow UTF-8/large UTF-8 text coercibility checks against supported scalar target descriptors using borrowed string buffers and native workers, with bounded cache/partitioning where useful. Explicit normalization may create typed Arrow arrays/batches only on request; enforce exact failures and distinguish conversion output from zero-copy validation. Extend raw text adapters to newly supported nested or variable-width shapes only after their own correctness and memory gates.
- Gate **5A:** empty, zero-length, malformed conforming-offset fixtures, sliced/chunked buffers, null parents, nested paths, offset widths, depth constraints; differential oracle and ownership tests. Prove canonical descriptor parity for `str`, `bytes` and supported `list[T]` annotations, including rejection of unsupported generic shapes and large-offset substitutions.
- Gate **5B:** budgets account path depth/metadata and algorithm scratch; no expanded string/list dataset or unbounded per-value allocation. At least three string length distributions and nested shapes measured vs applicable baselines with bytes and rows/s.
- Gate **5C:** all U gates pass, document exact supported rules and reject others.
- Gate **5D:** raw JSON/CSV and Arrow text paths agree with the independent scalar oracle for supported equivalent inputs. Cover malformed/trailing JSON, duplicate keys, escapes, UTF-8, nesting/record limits, header/shape mismatch, quotes/quoted newlines, blank/null policy, Arrow offset/null/chunk/slice/parallel parity, exact counts/order and budget/ownership. Compare 100K/500K/1M text-heavy ingestion to Python parse + Licanius, PyArrow/Polars CSV and typed Pydantic/msgspec JSON where equivalent, separating report-only, streamed and retained normalized outputs. Measure native scratch/parser overhead/output, peak RSS, input bytes and bytes/s.
- Gate **5E:** length/content/pattern constraints match independent reference checks on Unicode code points vs bytes, combining marks, empty/blank/null strings, prefix/suffix/substring, exact boundaries, supported regex syntax and adversarial long inputs; verify list-length and parent/child null rules. Test byte-length aliases, nonempty aliases, invalid/contradictory rule compilation, bounded regex workspace and fused compatible rules.

## 0.6.0 — temporal, decimal and richer scalar constraints

Depends on 0.5.0.
- Exact Arrow dates/timestamps/durations and Decimal128 first; units, timezones, precision/scale are explicit; no implicit timezone or unit changes; overflow and unsupported conversions error.
- Enable Python `datetime.date` → Date32 when supported; parameterized temporal/decimal annotations must declare the unit, timezone, or precision/scale as applicable rather than guessing from input.
- Extend explicit text coercion to supported temporal and decimal types with bounded, locale-independent grammars (e.g. documented ISO 8601 subsets and direct fixed-point decimal parsing). No implicit time zone, unit, locale or precision changes; document any explicitly selectable rounding policy. Reuse the parsers across Python, raw text and Arrow paths where supported.
- Add explicit allowed-value membership (`OneOf`), enum constraints and common string-format validators (`Email`, `Url`, `Uuid` or equivalent), using defined offline syntax/format semantics and bounded algorithms. Extend regex/constraint composition where supported; immutable prepared rule storage and separate accounting for compile-time size. Apply comparison and divisibility constraints to supported temporal/decimal types with exact units/precision semantics as applicable.
- Gate **6A:** oracle on timezone/offset metadata, negative epochs, leap/date edges, decimal precision/scale/extrema, null and exact membership behavior; coordinate multiple failures under deterministic rule attribution.
- Gate **6B:** benchmark temporal/decimal/membership workloads (cardinality, mixed invalid, bounds); report compile and validation separately. Budgets and maximum rule sizes verified.
- Gate **6C:** all U gates pass; unsupported calendar/locale semantics clearly stated.
- Gate **6D:** differential text-conversion tests for temporal/decimal extrema, timezone and precision/scale, fractional/overflow and malformed/ambiguous input. Benchmark representative text-heavy workloads across supported sources with normalized outputs and independent memory accounting.
- Gate **6E:** membership/enum and format syntax match documented independent references, including invalid/empty/null/Unicode and boundary cases. Verify duplicate and unsupported allowed-values handling, explicit format variants, no network access or normalization, bounded compile/runtime resources, and applicable decimal/temporal constraint semantics.

## 0.7.0 — cross-field and dataset-level rules

Depends on 0.6.0.
- Typed cross-field comparisons, combined predicates and bounded aggregate checks; distinguish cell, row and dataset failures in report. Explicit null propagation, count semantics and deterministic ordering.
- Uniqueness/global referential integrity are opt-in only with honest memory behavior: a bounded exact algorithm if applicable, or explicit user-controlled external storage/workspace strategy. No approximate success disguised as exact; defer unsupported global checks.
- Gate **7A:** independent oracle across batch/partition boundaries, null logic, cross-type rejection, counters and overflow; cap/order for mixed scopes; no implicit reconstruction.
- Gate **7B:** each rule documented with complexity and budget accounting, dataset-wide non-streamable constraints reject when not supportable within budget. Match aggregates to applicable SQL/Polars baselines.
- Gate **7C:** all U gates pass; record potential API changes and migration.

## 0.8.0 — ecosystem and operations

Depends on 0.7.0.
- Verify named producer compatibility against real versions (PyArrow, Polars, pandas only on explicit supported Arrow paths; NumPy/PEP 3118 as a separate adapter if justified). No guaranteed zero-copy for producers that allocate while exporting.
- Stream integration, documented diagnostics adapters, optional type hints, ergonomic schema and report serialization. Safe pool lifecycle and interfaces for concurrent independent calls; no global budget promise.
- Optional FastAPI integration (proposed `licanius[fastapi]`): declarative bulk request and response annotations such as `ValidatedList[OutModel]`, preserving validated Python objects in strict mode and supporting explicitly enabled coercion with canonical outputs. Define OpenAPI schemas, strict request/response error mapping, bounded diagnostics without raw payloads, supported JSON shapes and separate HTTP size/concurrency limits. Reject undeclared response fields rather than silently filtering them; disclose parsing and serialization dependencies and costs.
- Add direct raw JSON request handling that parses/coerces/validates before building canonical Python objects, and a fused response path that validates/coerces native scalars directly into canonical JSON bytes without a full intermediate normalized Python collection. Preserve schema/HTTP behavior and validate the complete response before sending it; account for output buffering and enforce explicit size/concurrency limits. Streaming response variants must declare partial-delivery semantics separately.
- Add schema version comparison (`OldModel.diff(NewModel)`) for changes in canonical fields, source names, physical types, nullability, rules and nested structure. Identify demonstrably breaking changes and uncertain compatibility; report both directions where knowable. Provide a TypedDict-based FastAPI schema adapter so supported constraints, strict validation, return types, key autocomplete and OpenAPI derive from one typed declaration.
- Gate **8A:** real producer version/OS matrix, consumer lifetime, repeated/concurrent calls, cancellation/interrupt and report serialization parity; unsupported devices or layouts fail explicitly.
- Gate **8B:** reproduce nine-competitor matrix where applicable (PyArrow compute, Polars, Pandera, FrameLaw, Patito, Pydantic, msgspec, Great Expectations, Soda), both valid and invalid, reporting differences and total/input-ready RSS. Test small and large real-shaped synthetic data.
- Gate **8C:** all U gates pass. Docs and examples cover supported producers; optional dependencies isolated.
- Gate **8D:** FastAPI integration passes end-to-end request and response correctness, OpenAPI, strict-mode no reconstruction, extra-field rejection, bounded HTTP errors, supported version matrix, and optional dependency isolation. Run real HTTP (ASGI server over loopback sockets) POST and GET benchmarks against strict Pydantic `list[BaseModel]`, Pydantic `list[TypedDict]`, and msgspec typed JSON decoding / strict output validation plus encoding. Measure small and large datasets, valid and invalid cases, isolated and concurrent requests, latency/throughput, server RSS and managed workspace; validate equivalent response contents and rejection semantics and disclose error-reporting differences. See [the HTTP benchmark protocol](docs/PERFORMANCE.md#fastapi-http-benchmarks-08). Retain raw evidence; in-process ASGI prototype timings are not a substitute and no speedup is assumed.
- Gate **8E:** schema diffs are deterministic, recognize normalized equivalent annotations, classify known compatibility changes correctly and label unproven cases unknown; test nested and cross-field rules. Verify TypedDict adapter input/output, declared keys and constraints, OpenAPI parity, strict-mode identity and canonical coercion, static inference of field/key types using mypy or Pyright, and benchmark the typed adapter on the same HTTP workloads as 8D.
- Gate **8F:** strict and opt-in coercing FastAPI request/response paths, including raw input and fused output, produce the same canonical accepted values, schemas and bounded errors as supported reference semantics. Verify invalid responses do not expose partial data, duplicate-key/limit policies, source identity in strict mode and output ownership. Repeat the 8D real HTTP protocol with all-string, sparse-conversion and already-typed inputs against equivalent lax Pydantic and msgspec endpoints and compare RSS/output bytes and latency under concurrency.

## 0.9.0 — release-candidate hardening

Depends on 0.8.0. Freeze candidate 1.0 contract, not a promise to stabilize all scope.
- API review and migration paths, portability and reproducible builds, dependency audit, fuzz/property/sanitizer coverage for parser/FFI safe invariants, long-run stress and leak tests. Document security trust boundaries and supported interpreter/platform matrix.
- Gate **9A:** all inherited tests on declared support matrix; native scalar parity and advertised SIMD hardware; ≥10K fixed-seed generated valid batches across layouts, ≥1K repeated import/release cycles with exactly-once lifetime assertions and no measured monotonic managed growth; 100M stress and large reports if applicable.
- Gate **9B:** dedicated performance machine reruns primary matrix against previous phase and rivals; no unresolved correctness defects or release-blocking regressions; RSS method/uncertainty and managed limits reported. Revalidate public speed/memory claims on newest certified binary.
- Gate **9C:** signed-off API support, license, release process dry-run, independent review of unsafe boundary and distribution; documentation complete, no open release blockers.
- Gate **9D:** all U gates pass; publish 0.9.0. 1.0 requires a separate stability decision, not an automatic timer.

## Explicitly deferred / research queue

GPU, persistent validation attestations or trusted statistics skipping, distributed execution, implicit coercion/repair, schema inference, monitoring/dashboards, custom Python callbacks in hot native paths, comprehensive free-threaded CPython support, and every Arrow type/encoding are not implicit commitments. New scope needs an ADR, revised phase gate and reproducible evidence.

## Next work

0.1 first: finalize contract and decisions; independent reference oracle; primitive scalar tests; owned FFI import; compiled schema; report/budget accounting; package CI and publication evidence. Do not port the proof of concept wholesale or mark any gate complete based on past measurements.
