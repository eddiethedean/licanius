---
tags:
  - Archive
search:
  boost: 0.4
---

# Proposed SOLID refactor

Refactor Licanius in small pull requests so that schema compilation, source decoding, scalar conversion, validation, and report construction can change independently. Preserve the behavior and measured performance of the installed package. PR 1 pins the Phase 0.6 candidate commit `01a66827` from [PR #104](https://github.com/eddiethedean/licanius/pull/104) as the pre-refactor baseline. Use that baseline for the refactor's cumulative comparisons, including the comparison with the verified Phase 0.6 release wheel once it is available.

This proposal applies to the Python API, PyO3 binding, and Rust core. It builds on the [earlier refactor](REFACTORING.md) and keeps the public Rust and Python APIs intact. Nested schemas, new Arrow layouts, and new bindings belong to their own roadmap phases.

## Where to refactor

| SOLID principle | Current seam | Proposed boundary |
| --- | --- | --- |
| Single responsibility | The JSON scanner decodes syntax, matches fields, owns scratch and counters, and boxes Python output. The native schema constructor also prepares adapter-specific state. | Separate the byte reader, flat record validator, and optional output builder. Compile schema declarations once and prepare each adapter's views through its own constructor. |
| Open and closed | The native entry module handles schema translation, per-route option dispatch, and report dictionary rendering. JSON also imports conversions through the Python row module. | Dispatch by route once per call and move pure scalar conversions to a shared private module. Keep exhaustive source-kind and target-type matching where it affects semantics. |
| Liskov substitution | Arrow, Python records, and JSON accept different representations and have different error, coercion, and output guarantees. | Share only operations with the same contract, such as applying a prepared scalar rule. Keep source-kind checks, structural errors, and ownership inside the source adapter. |
| Interface segregation | Metadata checks, report-only validation, output construction, and storage layout checks depend on different state. | Pass narrow borrowed views for each operation. A report-only scan can borrow a schema and record findings without receiving an output builder. |
| Dependency inversion | The JSON parser depends on PyO3 and private row helpers. Arrow workspace formulas depend in part on execution struct sizes. | Make syntax and conversion independent of PyO3, and make the validation drivers depend on explicit workspace reservations. Keep Python object creation and Arrow capsule ownership at the boundary. |

Keep the two existing crates. Rust modules can use ordinary functions, enums, and borrowed structs. Keep the prepared Arrow kernels, static dispatch, and SIMD entry points. Introduce a trait only when two concrete callers need the same contract and the trait makes that contract clearer.

## Pull request sequence

| PR | Work | Evidence required before advancing |
| --- | --- | --- |
| 1. Pin the baseline | Record the commit, lockfile, toolchain, wheel hashes, Python versions, and host. Extend `test_refactor_compatibility.py` for JSON methods, estimate modes, and document exceptions. Capture public Rust paths and existing pickle fixtures. Build an installed-wheel comparison that verifies report and output parity, with independent fixture expectations for acceptance. | Run the compatibility suite on the untouched baseline. Save snapshots of exact issue order, report fields, reservation categories, and required bytes for each route. |
| 2. Separate schema compilation from dispatch | Move native declaration decoding and per-adapter preparation out of `crates/licanius-python/src/lib.rs`. Separate Arrow import schema state from Python key ownership and prepared row rules. Parse existing public options into route-specific internal requests. Keep public classes and method definitions in `python/licanius/__init__.py` and retain the private pickle shims. | Public signatures, class identities, source lookup, older pickles, weak cache behavior, and option error precedence match the baseline. Compare cold compile and cached lookup as well as small public calls. |
| 3. Extract scalar conversion | Split `rows/scalar.rs` into Python exact-type extraction and pure conversion helpers used by rows and JSON. Keep raw JSON number lexemes and decoded numeric strings distinct from Python numeric values. Reuse canonical rules and keep the prepared row fast path. | Both independent scalar oracles pass, including token-kind differences, signed zero, Float32 bits, overflow, and rule precedence. Prepared-row and coercion timings remain within the existing regression policy. |
| 4. Split the flat JSON path | Separate the byte reader and duplicate-key tracking, schema-aware field validation, and Python output/report assembly. Keep source spans borrowed only within a call. The reader handles framing, bytes, escapes, and limits. The driver owns row and field outcomes. The output builder is active only while normalization can succeed. Use the same checked layout for planning and reservation. | Phase 0.6 conformance passes on installed wheels. Check first document failure, same-byte limits, exact counts and capped prefix, no Python field objects after output is discarded, and source lifetime on success and failure. Repeat the Phase 0.6 primary workload against the baseline native JSON path. |
| 5. Align diagnostics and workspace accounting | Share checked count and bounded-prefix operations only where semantics match. Keep row, JSON, and Arrow sample strategies and buffer types. Move repeated Python report and estimate rendering into boundary helpers. Let each route's plan list the exact reservations its executor uses. Keep public category names and capability differences. | Compare estimates and actual reserved capacities at fixed schema and caps. Pass exact-fit and one-byte-short checks before export or iteration, verify dense findings at caps 0, 1, 100, and above the Arrow large-cap threshold. Record and review any architecture-dependent changes to fixed struct sizes. |
| 6. Separate Arrow execution policy from scanning | Move partition sizing, scheduling, and ordered reduction behind existing `ArrowExecution` entry points. Separate encoded layout access from dictionary caching and large-report prefix fill where they have distinct responsibilities. Keep C Data/C Stream import checks and ownership in the existing binding modules. Split into two PRs if scheduling and encoded scans require independent performance verification. | Compare flat and encoded results, sliced offsets, nullable data, large caps, and one versus multiple workers. Verify exactly-once releases, buffer identity, no hidden fallback or copies, and worker joins before owner release. |
| 7. Close out the refactor | Update the architecture map and record the accepted dependency directions, compatibility results, and benchmark distributions. Remove transition-only compatibility helpers only after checking that supported saved objects and public import paths still load. | Installed wheel CI across all eight targets, source-distribution rebuild, Rust tests and Clippy, strict docs build, and final paired runtime and memory comparisons. |

PR 1 records a provisional baseline for the open Phase 0.6 candidate. The maintainer
approved PR 2 and explicitly authorized PR 3 through PR 7 while the Phase 0.6 release
gates remain open. PR 2 through PR 7 compare against their merged parent trees or the
pinned candidate as documented in their evidence. The Phase 0.6 gates are tracked separately.
PR 4 used the merged PR 3 candidate, PR 5 used the merged
PR 4 candidate, and PR 6 uses merged PR 5 commit
`deb048695a9cc07bbbfa94590c3aa13b8d90dbd4` as their provisional comparison points under
that authorization. PR 7 is a provisional closeout against the original pinned candidate
because the Phase 0.6 release gates are still open. After release, rerun the comparison
with the verified release wheel as the candidate. See the
[baseline record](refactor-baseline/README.md).

PR 5 keeps diagnostic count and ordered-prefix operations shared only for the common
checked-add and append-if-room cases. Row, JSON, and Arrow retain their own sample buffers,
ordering algorithms, and pending-extra handling. Row and JSON workspace plans now supply
the exact vector capacities passed to their executors; Arrow continues to return its
post-reservation plan. Python-bound report summary and estimate dictionaries use shared
rendering helpers while route-specific categories and capability fields remain explicit.
These are internal changes and preserve category names and totals.
The new capacity metadata lives only in temporary plans; no managed workspace struct gained
fields, so its fixed `size_of` contribution is unchanged. Installed-wheel tests compare the
plan and realized categories on the host architecture across zero, ordinary, and large caps;
see the [PR 5 workspace record](refactor-baseline/pr5-workspace-macos-arm64.md).

PR 6 leaves the public `ArrowExecution` entry points and C Data/C Stream binding ownership
in place. Worker sizing, range assignment and pool dispatch live in the execution policy
module; ordered partition merging and large-cap quotas live in report reduction. Borrowed
Arrow layout views, dictionary caching and bounded prefix reconstruction now have
separate modules. The cache prepares its dense and keyed lookups and keeps its storage
private. The scan, cache and prefix algorithms retain their workspace formulas. The
[PR 6 record](refactor-baseline/pr6-arrow-execution-macos-arm64.md) includes installed-wheel
conformance and paired timings for dense, valid and sparse findings against merged PR 5.
Phase 0.6 release gates remain open.

PR 7 records the architecture boundaries and a provisional installed-wheel comparison
against the pinned Phase 0.6 candidate. Compatibility checks retain historical pickle
and import shims; no public shim was removed. The local comparison and its limitations are
in the [PR 7 record](refactor-baseline/pr7-closeout-macos-arm64.md). PR CI passed across
all eight wheel targets. Phase 0.6 6B, U1–U9 and designated-host release evidence remain
open.

## Compatibility and performance gates

- Preserve strict defaults, exact input rules, explicit conversion, error classes and structured attributes, byte-offset precedence, stable diagnostics and truncation, and report immutability. Keep existing Rust exports, Python import paths and signatures, stable ABI, and saved pickles.
- Preserve preflight ordering, checked counters, fallible reservation, and one-pass behavior. Check that a plan and its reserved vectors agree, including fixed overhead derived from `size_of`. If a layout change affects the reported budget, treat it as a contract change that needs its own decision. Count normalized output, producer allocations, and sampled RSS separately from managed workspace.
- Use the existing [measurement protocol](PERFORMANCE.md#measurement-protocol) with installed, portable release-profile wheels. Pair the final candidate with the original baseline and pair riskier intermediate PRs with their parent. Cover Arrow valid and sparse findings, sliced or encoded data, high caps, strict and coercing Python records, and strict and normalized JSON. Include small-call latency and fixed-schema workspace at 100K, 1M and 5M rows. Investigate repeatable median regressions over 15% per policy. Retain raw samples and explain the cause before advancing a regression.
- Keep each PR independently buildable and reversible. If a proposed shared helper changes error precedence, output identity, reservations, or performance, keep the route-specific implementation and revisit the interface in a separate PR.

PR 1 made the baseline reproducible. PRs 2 through 6 then separated schema dispatch,
conversion, JSON, workspace reporting and Arrow execution. This PR 7 record closes the
provisional refactor sequence. Keep the pre-refactor artifact pinned and pair it with the
verified Phase 0.6 release wheel when repeating the final comparison.


## Phase 0.7 follow-up

The nested implementation added dependencies from the Arrow and JSON adapters to the Python row module. The shared descriptor graph, scalar conversion and serial nested Arrow scan now live in the core. The binding prepares Python field keys and JSON matching tables separately. It retains responsibility for Arrow import, owner lifetime, interrupt translation and Python report construction. JSON drivers use typed Rust errors and the fixed byte reader. The nested output variation remains statically dispatched through its existing trait. The flat scanner sends validated values and row completion events to the optional output adapter.

Nested rows and Arrow reuse the core's checked summary counters and order summaries lexicographically by code within each declared field. The detail prefix still follows traversal order. Workspace estimates and reports use checked reservation layouts. Flat JSON charges the text reuse cache to conversion scratch only in output mode. Report-only calls reserve only the validation workspace. Fixed workspace sizes are build and architecture dependent.

The native stub describes the frozen schema and the dictionary shapes passed to the Python bridge. CI runs the strict type checker against the package and checks the native stub against an installed wheel. Direct native JSON workspace estimates reject summary requests, matching the public wrapper. Native signature introspection displays the existing 64 MiB default. The public class definitions and pickle shims stay in their original locations.

The nested JSON adapter stores a copy of each field name eligible for direct
matching in its prepared field table. The presence of the name establishes
eligibility, so ordered matching and the short-key search in reordered
objects retrieve both with one lookup. Schema compilation copies only names
that fit the JSON string token limit with both quotes. Other spellings use
the existing decoder and duplicate checks. The copies use fallible
reservations and add compiled schema storage outside per-call managed workspace.

### Local verification

The macOS ARM64 comparison used installed release-profile wheels built with Rust 1.96.0 and tested with CPython 3.11. Both wheels were built from base revision `7a7c6116` with different working-tree patches. The baseline wheel SHA-256 was `0357d6d17fd8294a847b647b5b10e8f8a9412e76c09933a0b082963e0fb277a0`. The candidate wheel SHA-256 was `de4c184988430cd5b292f2ca311d1e4ade3a6c7f017706859b37b64d5085bdb4`. The Phase 0.7 benchmark runner checked both wheels and verified counts, sampled prefixes and output against its fixture expectations. Each of two sessions used three fresh processes per side and five timed calls per process, alternating the starting side.

| Workload | Session 1 baseline → candidate | Session 2 baseline → candidate |
| --- | ---: | ---: |
| Nested JSON report, 500,000 sparse orders | 286.16 → 298.77 ms | 287.45 → 303.38 ms |
| Nested JSON normalized output, 10,000 orders | 22.45 → 21.51 ms | 21.57 → 21.36 ms |
| Prepared Python rows, 100,000 orders | 142.84 → 138.59 ms | 143.98 → 141.01 ms |
| Nested Arrow, 100,000 sparse orders | 63.64 → 59.80 ms | 63.64 → 59.96 ms |

The primary JSON report took 4.4% and 5.5% longer in the two sessions. The 100- and 100,000-row flat JSON, Python and Arrow controls varied between −5.2% and +3.7%. This single-host comparison leaves the release performance and platform gates open.

For the fixed compact nested schema at 100,000, 1 million and 5 million rows, managed workspace stayed at 1,512,681 bytes for JSON, 67,392 for Python rows and 81,928 for Arrow. The externally sampled RSS increases ranged from 163,840 to 196,608 bytes for JSON, 98,304 to 114,688 for Python rows and 638,976 to 671,744 for Arrow. These RSS samples came from one warm-up call per fixture with the input already prepared. JSON input bytes and Arrow producer buffers grew with the fixture size. Normalized output was measured separately.

The JSON report-only layout reserves 128 fewer managed bytes in the flat control. Nested Python and Arrow report headers each reserve eight fewer bytes on this build. The workspace tests use the reported estimate for exact-fit and one-byte-short checks.

Rust tests, Clippy, strict mypy, the installed native stub check, the wheel and source-distribution checks, and the strict documentation build passed. The installed CPython 3.11 wheel passed 1,165 integration tests and eight stress tests. One deferred-annotation integration test requires CPython 3.14. A separate installed CPython 3.14 smoke check verified its deferred-annotation scenario and nested Python and JSON validation.

### Nested JSON field lookup

The single-lookup wheel (SHA-256 `5f40f49cfd0c476a741f712c9f60ce47d818f2d199137dbc82d56e1341eadf78`) was compared with both wheels above on macOS ARM64. Each session used three fresh processes and five timed calls per build. All builds reported 500 findings with the expected first 100 paths on the 500,000-order fixture. Each reserved 1,512,809 managed bytes.

| Build | Session 1 median | Session 2 median | Pooled median |
| --- | ---: | ---: | ---: |
| Before the refactor | 285.06 ms | 286.12 ms | 285.28 ms |
| Before the lookup change | 300.40 ms | 301.94 ms | 301.11 ms |
| Single lookup | 286.58 ms | 287.04 ms | 286.81 ms |

The pooled median fell by 4.75% from the refactored wheel and was 0.53% above the pre-refactor wheel. Pooled medians for the reordered and escaped JSON report controls fell by 2.85% and 4.54%. The valid and escaped normalized output controls were within 0.3% of the refactored wheel. On the compact nested JSON control, both builds reserved 1,512,681 managed bytes at 100,000, 1 million and 5 million rows. Sampled RSS increases were 163,840–196,608 bytes before the lookup change and 180,224–212,992 bytes after it. The benchmark excludes schema compilation and does not quantify the extra compiled name storage. The results are local to this host.
