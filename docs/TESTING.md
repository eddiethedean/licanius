# Testing and verification plan

Use the focused commands in [Contributing](../CONTRIBUTING.md#local-setup-and-checks) against a built and installed extension. Current platform and artifact evidence lives in [Releases and publication](releases/index.md).

| Change | Start with |
|---|---|
| Markdown, navigation, or homepage | Strict MkDocs build and the rendered-site check. Run `tests/test_readme.py` and `tests/test_prepare_docs.py` for Python examples. |
| Python records or JSON | `tests/test_package_smoke.py`, `tests/test_phase_02_rows.py`, `tests/test_phase_06.py`, and `test_dependency_free_docs`. PyArrow is optional for this selection. |
| Arrow schema, storage, or ownership | `tests/test_arrow_schema_matching.py`, `tests/test_phase_04.py`, and `tests/test_phase_04_ffi.py` with the pinned producer. |
| Rust core or native bindings | `cargo test --workspace --locked` plus a public installed-wheel test when behavior changes. |
| Distribution or release | Follow the [release procedure](RELEASING.md) and the installed stress selection below. |

## Native Windows ARM64

Build or install the native extension with CPython and install `pytest==9.1.1` in the same environment. Run the JSON tests and the dependency-free docs check first, then run the row and package selection.

~~~powershell
python -m pytest -q tests/test_phase_06.py tests/test_prepare_docs.py::test_dependency_free_docs
python -m pytest -q tests/test_package_smoke.py tests/test_phase_02_rows.py tests/test_exception_serialization.py tests/test_refactor_compatibility.py tests/test_column_metadata.py tests/test_phase_04_rows.py tests/test_phase_05_rows.py
~~~

Tests requiring a producer may skip. The release matrix uses native CPython 3.14 on this target. See the [installed-wheel stress selection](#installed-wheel-stress-tests) for the separate row stress command.

## Coverage and historical checkpoints

The coverage table includes design targets. For shipped behavior use the release record, and for upcoming features use the phase plan linked from the [roadmap](../ROADMAP.md).

| Suite | Minimum coverage |
|---|---|
| Scalar reference | Independent straightforward oracle; no reuse of optimized kernels. Every defined boundary, finite/null, exact type and rule shape. |
| Schema errors | Missing/extra/duplicate/order/type/width, contradictory/nonrepresentable ranges, unsupported descriptors, empty schema/input policy. |
| Arrow interoperability | Table, RecordBatch, multi-chunk, slices/offsets, null bit offsets, zero rows, stream consumption; named producer/version matrix. |
| Ownership | Allocated fixtures and observable release callbacks; exactly once success, reject, exception or early stop; original buffers unchanged and readable when producer owns them; consumer does not leak; stable shared writable backing under caller synchronization, no unsupported promise of detecting all aliases. The 0.1 suite wraps valid PyArrow C Array/C Stream release callbacks and asserts exactly one invocation on success, schema rejection and stream producer failure. |
| Diagnostics | Caps 0,1,100, large, exact count, ordering, truncation, global rows across batches, all-invalid, sparse last row, randomized mixed; oversized unknown names and nested paths under exact byte/text limits, count unchanged. |
| Managed budget | Exact fit, one byte too small, zero/negative/overflow options, fallible reservations, fixed shape row-count invariance, concurrent-call independence. |
| Parallel/SIMD | Requested 1/2/4/8, repeatability, scalar parity, vector boundaries and tail, bitmap offset 0–63; run on actual CPU before advertising backend. |
| Portable serial optimization (2H) | Type/bound dispatch outside hot loop, full count and primary-code parity with 0.1 oracle, ordered bounded sample merge at every cap, zero-copy slices and exact budget preflight including schema scratch. One/three/11+ fields, empty and tiny calls, dense/sparse/null data. |
| Row execution optimization (2H) | Verified schema-order fast path, arbitrary/reordered exact keys and wide compiled index, missing/extra/hostile key behavior; reusable scratch, strict/report-only specialization, schema-cache bounds/invalidation and no input retention. |
| Kernel/pool tuning (3G) | Domain shortcuts, nullable word densities/offsets, partial words, tile sizes, cap saturation and late errors in later columns, portable-vs-SIMD ablation, overflow-safe reductions, worker plateau/cold/warm/parallel call lifecycle and fork policy. |
| Encoded/report tuning (4E) | Dense vs direct-mapped dictionary cache thresholds/collisions, all-valid and null keys, clipped runs, physical work planning; small/large cap crossover and exact disjoint quotas, oversized caps, reused memory and bounded preflight. |
| Encodings | Logical flat oracle, run clipping and repeated failure weight, dictionary unreferenced values, null key/value, safe malformed indices/metadata. |
| Later types and rules | Nesting and offset ranges (0.7), strict temporal and decimal domains (0.8), explicit text conversion (0.9), typed predicates (0.10) and ordered dataset checks (0.11). |
| Packaging | Build locked wheels and source archive on the release tag, test the installed sdist and wheels, verify MIT SPDX metadata and complete third-party notices, verify the release manifest against the distribution files, and smoke public examples across the declared Python/OS/architecture matrix. |
| Performance | Repeated fresh-process matched semantic comparisons and RSS; separate cold vs warmed calls, memory and diagnostics. |
| Schema preflight and helpers (0.1+) | Bounded explanatory structural mismatches, alias expected/actual details, no value scan or stream consumption, reservation estimate/execution agreement, unknown estimates, budget exception bytes, summary and raising helper. |
| Row helpers and external names (0.2) | One-row parity, explicit column/key mapping, compile-time duplicate/collision rejection, source-name error details, unchanged input identity and schema order. |
| Failure summaries (0.3) | Exact counts by field/code, count reconciliation at all caps including zero, deterministic worker reduction, bounds/overflow and enabled/disabled cost. |
| Typed FastAPI integration (unscheduled) | Nested TypedDict static checker, reusable OpenAPI object references and child constraints/required/null/alias parity, invalid request/response, strict-mode identity, explicit nested coercion parity, receiving-layer body limits and real HTTP evidence including nested orders. |
| Schema evolution and producer operations (0.14) | Directional diffs for supported rule changes and unknown cases, alias equivalence, nested/cross-field changes, producer version matrix, concurrency and cancellation. |
| Basic coercion (0.2) | Strict/default parity, numeric conversion source/target matrix and exact float bits, every primitive type, text grammar and length, integral/lossless numeric conversions, nonfinite/precision/overflow, null/shape rules, exact counts and no mutation, unchanged row/list identity, no returned partial output. |
| Text optimization (0.6) | Native-width parse/boxing vs oracle parity and error precedence, reordered/untrusted keys, no user callbacks, cache collisions/low-hit bypass/enabled/disabled/insufficient budget, repeated/unique values, checked token equality and float bits, output identity/late failure and measured regression coverage. |
| Raw JSON and CSV (0.6) | JSON exact integer lexemes and numeric matrix, token types, escapes, duplicates, malformed/trailing/deep/oversized input; CSV dialect/header/quotes/UTF-8/ragged/empty/null; report/normalized output and record/workspace limits. |
| [Arrow text (0.9)](phases/0.9.md#5-work-packages-and-gates) | Explicit source layouts, both offset widths, null/slice/chunk/worker parity, numeric matrix, checked workspace and output limits, and retained output/lifetime on installed artifacts. |
| [Rich text conversion (0.9)](phases/0.9.md#3-exact-rich-text-grammar) | Exact temporal and decimal grammar, timezone, unit, precision and scale, malformed and out-of-domain values, and native/host output parity within the shared domain. |
| Basic numeric constraints (0.1–0.2) | Inclusive/exclusive endpoints, equality/inequality, representable extrema and adjacent floats, signed zero, finite/nullable behavior, contradictory rules, divisor validity and exact/documented floating multiple-of policy, reusable aliases and strict/coercing oracle parity. |
| String and binary constraints (0.5) | Min/max/exact lengths, Unicode code point vs UTF-8 byte counts, combining marks, empty vs blank vs null, case-sensitive substring/prefix/suffix and bounded regex, fused-rule parity. |
| [Nested models and collections (0.7)](phases/0.7.md#4-work-packages-and-evidence) | Order/Address/Product across Python, Arrow and raw JSON, with equivalent nested TypedDict declarations. Cover independent path/count/cap oracle, offsets/slices/chunks/workers, duplicate decoded keys in skipped JSON subtrees, cycle/depth and workspace bounds, and copy-on-write normalization and atomic output. |
| Allowed values and formats (0.5) | Exact membership/enum values, duplicate/unsupported members, offline email/URL/UUID grammar and variants, Unicode/null/invalid examples, bounded compiled rules and no unwanted normalization or network activity. |
| Raw HTTP input and fused output (unscheduled) | Strict and optional coercion routes, raw nested object/list parsing and fused output, exact numeric lexemes, duplicates at any depth, malformed/deep/oversized records, decoded-vs-raw policies, receiving-layer chunked-body limit enforcement, canonical JSON, no partial response, limits/concurrency, equivalent actual HTTP nested benchmarks. |
| [Typed row predicates (0.10)](phases/0.10.md#5-work-packages-and-acceptance-gates) | Exact operand types, compound null and unavailable results, aliased paths, explicit list-item binding, scoped counts and ordered prefixes, normalization parity and atomicity, checked workspace and installed-route evidence. |

## Initial release execution

The [0.1 implementation plan](phases/0.1.md#6-verification-matrix) maps 1A–1F to concrete fixture families. The current suite includes native overflow/layout tests, a seeded independent Python oracle, all validity bitmap offsets 0–63, table/stream/array capsule paths, deterministic schema diagnostics, exact-fit and short-budget behavior, source release/non-retention checks, numeric boundary compilation and installed-wheel integration. Address identity is checked in the Arrow Rust C Data import test; exactly-once callback instrumentation covers C Array success/rejection and stream success/rejection/producer error. Main CI run [46579621943](https://github.com/eddiethedean/licanius/actions/runs/46579621943) passed 20/20 jobs on commit [bb39fbd](https://github.com/eddiethedean/licanius/commit/bb39fbd1f95e39304dd70b0fa2032651581e7710), including all eight wheel targets, CPython 3.11–3.14, and wheel license metadata checks. The release-mode 0.1.0 wheel and built sdist each passed 153 installed-artifact tests locally. The matched 36-case local benchmark is recorded in [the preflight artifact](releases/0.1.0-local-preflight-benchmark.json) but is not dedicated-host evidence. Windows ARM64 has package/API smoke coverage only; Arrow producer validation is explicitly outside the 0.1 support claim under ADR-023. Dedicated-host measurements and candidate manifest verification remain release work. See [phase status](phases/0.1.md#implementation-checkpoint).

## Phase 0.2 execution

The `feature/phase-0.2` source checkpoint passed 192 Python tests after building the release extension locally, 10 Rust core tests, one extension-crate Rust test, `cargo fmt --all -- --check`, and Clippy with warnings denied. GitHub Actions run [#56](https://github.com/eddiethedean/licanius/actions/runs/46714729535) passed all 16 jobs on commit [`b09f045`](https://github.com/eddiethedean/licanius/commit/b09f04501f4856d2bd3911651cc37090a677ae8f): all eight wheel targets were installed and tested, including full-suite Alpine-container runs for musllinux on CPython 3.11/3.14, and Windows ARM64 package smoke; Linux and Windows CI covered CPython 3.11–3.14, and macOS wheels ran the full suite on CPython 3.11–3.14. A release-mode macOS ARM64 wheel and a wheel rebuilt from the source archive each passed all 192 tests from separate target installs; both contain the root README. From source commit `8b3622dbc232b60bae702008e63046a088bf8131`, the tested wheel SHA-256 was `8e7332887956bee0e3442fde2de339b17333c5723334f9d677baf139d4b91d9b`, the sdist SHA-256 was `e017d6ce628f2c635758375bc5cdbc55e937b80236cf52e46ca5b6758c02ccac`, and the wheel built from the sdist SHA-256 was `287f28252cdbd192514cf4ebbf29271c776cf720777f98b0d2dca8c5b2f100fe`. All three local artifacts still carry package metadata version 0.1.0, so this is local packaging evidence, not a 0.2 release. At this historical source checkpoint exact tag-specific artifact and manifest verification remained open. The phase checklist is in [0.2 verification](phases/0.2.md#7-verification-and-release-checklist), and the [performance protocol](PERFORMANCE.md#phase-02-performance-and-memory-gates) records candidate coverage and gaps.

The optimized wheel from `f4834e596fcc03e22afc4bc445f0fb9695534e5c` (SHA-256 `7ea3c198366963214d685cfc91a279383a1e34dcd25f5bced5a0b01b4e27ad17`) passed 211 installed tests, including range-kernel tile and slice boundaries, combined-rule and null precedence, and compact row report prefixes and exact workspace. Rust workspace tests and Clippy passed locally. The prior 16-job platform evidence predates these optimizations; the matrix was subsequently repeated on the updated head.

The final same-ABI optimization wheel from `66ebec96f0b9a883581ea78d46ecebce5a9d5248` (SHA-256 `8b985f13f91110a7c3014eda51d70c56d2308919835acddef0e95488deea1018`) passed 242 installed Python tests, including independent cluster/fragmentation and bitmap-offset cases, scalar error precedence, reordered schema-key identity, and dense normalized output identity. Rust workspace tests, formatting and Clippy passed locally; current-head platform CI was subsequently completed.

The remaining-gap optimization wheel from `a8c24339848149eee2696e04d088997a52452b49` (SHA-256 `4beae5bf18219328c322354735a487053ed0faccb4c585b1e0d486511d2d6260`) passed 250 installed Python tests, including matching-schema extension and budget tests, alternating valid words with exact counts and primary errors, and adaptive wide-key reuse transitions with deterministic shape diagnostics. Rust workspace tests, formatting and Clippy passed locally.

Keep Python row fixtures independent of Arrow producer fixtures so row support runs on all eight wheel targets, including native Windows ARM64 CPython 3.14. Preserve the existing Arrow support limitation there until a conforming producer passes. The checked local suite includes width boundary and oracle cases, numeric rule behavior, nullable values, exact dict/key handling, limits and probe exceptions, text grammar and conversion boundaries, copy-on-write identity, workspace estimates and the README examples. The broader platform, ownership, shape, width/key-order, benchmark and artifact matrix in the phase plan remains required; a local test count alone does not close those gates.

The exact `v0.2.0` release commit `c9460bf100dbd2331497bcbb0d73571eb849f3d7` passed [17 main CI checks](https://github.com/eddiethedean/licanius/actions/runs/46769117065) and [21 required tag release jobs](https://github.com/eddiethedean/licanius/actions/runs/46770004628), covering eight platforms, Python 3.11–3.14 where supported, source-archive rebuild, documentation, bundle verification and PyPI publishing. All nine published artifacts matched the CI manifest. Independent download and installation of the published macOS ARM64 wheel passed all 295 Python tests; the local release preflight passed all 12 Rust tests, formatting and Clippy. See [release evidence](releases/0.2.0.md).

## Phase 0.3 verification

The [0.3 plan](phases/0.3.md) defines 3A–3G. The Rust fixture compares native and forced-portable UInt64 counts at all vector tails and offsets, against an independent scalar comparison. The installed wheel tests exercise deterministic partition/prefix equivalence, checked worker/summary workspace boundaries before export, release-callback ownership and worker join behavior, invalid/missing/null Python rows (serial), summary cap-zero parity, and concurrent calls with stable source buffers. Run the published 0.2 baseline on the same host; preserve exact report semantics, disclose fail-fast or retained-output peer differences, and do not treat sampled row indices as a full invalid-row list. The release gate requires real cross-platform wheels and refreshed measured benchmark documentation.

All Arrow-capable wheel jobs set `LICANIUS_TEST_REQUIRE_PARALLEL=1` to require multiple effective workers on large batches, including inside Alpine. Installed-wheel tests check AVX2 and NEON dispatch against the scalar oracle on applicable hosts. The lifecycle fixtures check worker shutdown and release of consumed Arrow owners before control returns to Python.

## Installed-wheel stress tests

The release wheel matrix runs stress tests on all eight targets. The two musllinux wheels run them inside the matching architecture's Alpine containers on CPython 3.11 and 3.14, and CI attempts both interpreters before reporting a failure. The other targets use the build interpreter. Windows ARM64 runs the dependency-free row tests. The other seven targets run both the row and Arrow suites. Each target uploads JUnit results as `stress-results-<target>`.

- The row suite checks one million streamed records with exact counts and bounded samples, a one-item limit probe, and copy-on-write normalization across 160,000 records. It also checks late normalization failure and repeated report and exception round trips through a spawned process pool.
- The Arrow suite checks serial and parallel 100-million-row streams using offset slices of one reusable backing batch. It checks exact counts, ordered diagnostics, fixed managed workspace, one-byte-short budgets, and unmodified buffers. The recovery test synchronizes the first pull of each concurrent stream and checks per-call owner releases after success, producer failures, and batch limits.

Run both suites with the release wheel installed and the pinned test dependencies available.

```sh
python -m pytest -q tests/stress/stress_rows.py tests/stress/stress_arrow.py
```

Run only `tests/stress/stress_rows.py` for the Windows ARM64 selection. The stress cases use deterministic inputs and correctness assertions. They record managed workspace through the public API. Dedicated performance runs measure throughput and sampled RSS.

## Method

Unit tests in the Python-independent core, integration tests against installed wheels, and differential/property tests with a deliberately simple oracle not sharing hot-loop logic. Record seeds when random tests fail and retain reproductions. For streams, generate multiple partition/chunk/slice permutations of the same data; in 0.1 test observed exhaustion, empty batches and failure after valid batches with exactly-once release. In phase 0.2, exercise no-limit finite sources and limits of zero, below, exactly at and above finite source length. Use bounded tests with endless row and batch generators (including endless empty batches). Count pulls, assert at most one probe beyond the validation limit, verify the extra item is never validated and any acquired Arrow batch is released exactly once. A successful report must represent observed exhaustion; over-limit cases raise the documented exception and return no partial report. Test producer errors during the probe and invalid limit options rejected before consumption. Test producer errors with conforming buffers and rejected metadata; do not dereference arbitrary invalid locations. Use sanitizer/Miri/fuzzing where supported by the boundary being tested; document what cannot be tested in each environment.

CI runs formatting, Rust unit tests, release wheel builds and installed-wheel Python integration tests. Windows ARM64 has a dedicated package smoke and Python-row conformance path because PyArrow 23.0.1 does not publish a Windows ARM64 wheel; this does not count as Arrow producer integration on that platform. Dedicated performance machines execute release performance/stress gates; CI runner timings are advisory. Cross compiling alone is not runtime verification. All release evidence contains run URL/commit, matrix status, exact commands, seeds, hashes and unresolved failures. No passing on skipped required targets.

The release matrix has eight CPython 3.11+ stable-ABI wheels matching the [release matrix](RELEASING.md#python-wheel-targets). Test actual native/Alpine wheel installations on 3.11 and 3.14 where available and ordinary CPython 3.11–3.14 CI. Windows ARM64 runs package and Python row tests, column metadata checks, refactor compatibility tests, and structured exception tests including a spawned process pool. Arrow ingestion remains outside the support claim until a conforming producer is tested on that target. Stable ABI is not evidence of every future interpreter or free-threaded compatibility.
