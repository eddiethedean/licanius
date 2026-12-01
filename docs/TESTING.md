# Testing and verification plan

Every production behavior needs a test before release. The proof of concept's 72 tests were evidence for research, not gate credit here.

| Suite | Minimum coverage |
|---|---|
| Scalar reference | Independent straightforward oracle; no reuse of optimized kernels. Every defined boundary, finite/null, exact type and rule shape. |
| Schema errors | Missing/extra/duplicate/order/type/width, contradictory/nonrepresentable ranges, unsupported descriptors, empty schema/input policy. |
| Arrow interoperability | Table, RecordBatch, multi-chunk, slices/offsets, null bit offsets, zero rows, stream consumption; named producer/version matrix. |
| Ownership | Allocated fixtures and observable release callbacks; exactly once success, reject, exception or early stop; original buffers unchanged and readable when producer owns them; consumer does not leak. |
| Diagnostics | Caps 0,1,100, large, exact count, ordering, truncation, global rows across batches, all-invalid, sparse last row, randomized mixed. |
| Managed budget | Exact fit, one byte too small, zero/negative/overflow options, fallible reservations, fixed shape row-count invariance, concurrent-call independence. |
| Parallel/SIMD | Requested 1/2/4/8, repeatability, scalar parity, vector boundaries and tail, bitmap offset 0–63; run on actual CPU before advertising backend. |
| Encodings | Logical flat oracle, run clipping and repeated failure weight, dictionary unreferenced values, null key/value, safe malformed indices/metadata. |
| Later types | Offset ranges, parent/child nulls and paths, Unicode, decimal precision/scale, temporal types, cross-field null logic and scoped counts. |
| Packaging | Build locked source, install actual wheel into clean env, smoke all public examples, declared Python/OS/arch matrix. |
| Performance | Repeated fresh-process matched semantic comparisons and RSS; separate cold vs warmed calls, memory and diagnostics. |
| Schema preflight and helpers (0.1+) | Bounded explanatory structural mismatches, alias expected/actual details, no value scan or stream consumption, reservation estimate/execution agreement, unknown estimates, budget exception bytes, summary and raising helper. |
| Row helpers and external names (0.2) | One-row parity, explicit column/key mapping, compile-time duplicate/collision rejection, source-name error details, unchanged input identity and schema order. |
| Failure summaries (0.3) | Exact counts by field/code, count reconciliation at all caps including zero, deterministic worker reduction, bounds/overflow and enabled/disabled cost. |
| Schema evolution and typed integrations (0.8) | Directional diffs for supported rule changes and unknown cases, alias equivalence, nested/cross-field changes, TypedDict static checker and OpenAPI/runtime parity, invalid request/response, strict-mode no reconstruction and explicit coercion parity. |
| Basic coercion (0.2) | Strict/default parity, every primitive type, text grammar and length, integral/lossless numeric conversions, nonfinite/precision/overflow, null/shape rules, exact counts and no mutation, unchanged row/list identity, no returned partial output. |
| Text optimization (0.3) | Native-width vs oracle parity and error precedence, reordered/untrusted keys, no user callbacks, cache enabled/disabled/insufficient budget and repeated/unique values, output identity and measured regression coverage. |
| Raw and Arrow text (0.5) | JSON token types, escapes, duplicates, malformed/trailing/deep/oversized input; CSV dialect/header/quotes/UTF-8/ragged/empty/null; Arrow string offsets, dictionary/null/slice/chunk/parallel parity, report/normalized output and record/workspace limits. |
| Rich text conversion (0.6) | Temporal/decimal text grammar, timezone/units/precision/scale, exact and explicitly allowed rounding paths, malformed input and overflow. |
| Basic numeric constraints (0.1–0.2) | Inclusive/exclusive endpoints, equality/inequality, representable extrema and adjacent floats, signed zero, finite/nullable behavior, contradictory rules, divisor validity and exact/documented floating multiple-of policy, reusable aliases and strict/coercing oracle parity. |
| String, binary and collection constraints (0.5) | Min/max/exact lengths, Unicode code point vs UTF-8 byte counts, combining marks, empty vs blank vs null, case-sensitive substring/prefix/suffix and bounded regex, list element counts and parent/child nulls, fused-rule parity. |
| Allowed values and formats (0.6) | Exact membership/enum values, duplicate/unsupported members, offline email/URL/UUID grammar and variants, Unicode/null/invalid examples, bounded compiled rules and no unwanted normalization or network activity. |
| HTTP coercion/fused output (0.8) | Strict and optional coercion routes, raw input, canonical JSON output, no leaked or partial invalid responses, OpenAPI inputs/outputs, limits, concurrent requests, equivalent actual HTTP benchmark semantics. |

## Method

Unit tests in the Python-independent core, integration tests against installed wheels, and differential/property tests with a deliberately simple oracle not sharing hot-loop logic. Record seeds when random tests fail and retain reproductions. For streams, generate multiple partition/chunk/slice permutations of the same data. In phase 0.2, exercise no-limit finite sources and limits of zero, below, exactly at and above finite source length. Use bounded tests with endless row and batch generators (including endless empty batches). Count pulls, assert at most one probe beyond the validation limit, verify the extra item is never validated and any acquired Arrow batch is released exactly once. A successful report must represent observed exhaustion; over-limit cases raise the documented exception and return no partial report. Test producer errors during the probe and invalid limit options rejected before consumption. Test producer errors with conforming buffers and rejected metadata; do not dereference arbitrary invalid locations. Use sanitizer/Miri/fuzzing where supported by the boundary being tested; document what cannot be tested in each environment.

CI checks are not identical to publication tests: scaffold CI verifies formatting, core test/import and skeleton metadata only; each phase adds its own suites. Dedicated performance machines execute performance/stress gates; CI runner timings are advisory. Cross compiling alone is not runtime verification. All release evidence contains run URL/commit, matrix status, exact commands, seeds, hashes and unresolved failures. No passing on skipped required targets.

Support launch target: CPython 3.11/3.12 on Linux x86_64, macOS arm64, Windows x86_64. Additional Python/arch support after evidence (e.g. Linux arm64, macOS x86_64, 3.13/3.14 and free-threaded builds). Native wheels may be required; do not promise ABI3 or a platform without validating it. The owner can revise the explicit matrix before a release, recording why and documenting support accurately.
