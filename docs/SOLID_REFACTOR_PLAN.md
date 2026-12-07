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
