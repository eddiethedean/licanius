# Phase 0.7 optimization results

These are engineering results from successive Phase 0.7 candidates. The forward scanner is documented in the [JSON implementation record](../phases/0.7.md#9-nested-json-implementation-plan). Release gates and owner review remain pending.

## Work by requested output

The candidate uses one bounded diagnostic path stack when details can still enter the prefix. At cap zero it allocates no diagnostic path storage. Prepared Python validation defers extra-key names until after declared fields and stops constructing normalized descendants once a finding rules out the output. Nested JSON normalization reuses short immutable strings and repeated float values within a call. Each cache falls back to direct allocation when it detects few hits. Exact float bits distinguish positive and negative zero. The builder drops its cache references with the output on failure. [Implementation plan](../phases/0.7.md#10-minimize-work-by-requested-output)

The comparisons pair the installed candidate with the previous forward-scanner wheel from `78e6513fa56bb24939010e7287c1eb9e217399dd` on one macOS ARM64 host with CPython 3.11.14 and msgspec 0.20.0. Each table entry gives the median of three fresh-process medians in each of two counterbalanced sessions. Each process ran one warm-up and five timed calls. The same-wheel control varied by at most 1.7% on the tested report and retained-output cases. The runner checks identical fixture hashes and verifies the expected public result outside the timers. [Raw samples and artifact hashes](phase-0.7-output-work-macos-arm64.json.gz) · [Reproduction commands](../../benchmarks/README.md#work-by-requested-output)

| Workload | Previous Licanius, ms | Candidate Licanius, ms | msgspec route, ms |
| --- | ---: | ---: | ---: |
| 10K valid JSON, Boolean decision | 12.90 / 13.49 | 11.83 / 12.43 | 29.41 / 30.26 TypedDict and discard |
| 10K JSON, middle order fails, Boolean decision | 13.16 / 13.63 | 11.66 / 12.32 | 12.52 / 13.45 TypedDict and discard |
| 10K JSON, all orders fail, exact report, cap 0 | 13.01 / 13.40 | 11.74 / 12.27 | — |
| 10K JSON, all orders fail, exact report, cap 100 | 13.37 / 13.48 | 11.86 / 12.39 | 42.16 / 45.96 untyped decode plus Licanius rows |
| 500K JSON orders, 500 findings, cap 100 | 658.82 / 666.17 | 599.70 / 600.65 | — |
| 10K valid JSON, retained dictionaries | 36.92 / 37.69 | 32.78 / 31.92 | 26.01 / 26.07 direct TypedDict |
| 10K valid JSON, unique product names | 33.96 / 38.03 | 32.01 / 35.32 | 23.63 / 26.79 direct TypedDict |
| 10K valid JSON, unique prices | 34.87 / 38.01 | 31.61 / 33.55 | 25.30 / 27.22 direct TypedDict |
| 10K prepared Python orders, normalized dictionaries | 14.10 / 14.71 | 13.45 / 13.78 | — |
| 500K valid prepared Python orders, exact report | 726.50 / 732.64 | 681.83 / 700.30 | — |

Valid retained JSON output improved by 11–15%. Direct msgspec still returns those same dictionaries faster on the shared valid fixture. The verifier checks nested values, exact types and key order. Licanius also returns a report and enforces the native document rules. On dense errors, each report-producing route counted all 10,000 findings and kept the same first 100 details at cap 100. On the 500K fixture, Python `json` decoding followed by Licanius row validation returned the same report details in 4,431.50 / 4,561.43 ms. Direct msgspec exposes first-error rejection. See the semantic audit for policy differences outside the shared fixture. [Matched-result method and audit](#matched-result-msgspec-benchmarks)

Instrumented builds confirm where the report work went. On 50 invalid nested orders at cap zero, path segment writes went from 2,800 to zero and prepared findings from 50 to zero. At cap one the same fixture used 50 path writes and prepared one finding. A nested-list fixture still prepared an enclosing length finding after the prefix filled because the length finding outranks its children. For 250 repeated-value orders, 4,000 text fields required 512 Python string creations and 2,500 prices required one Python float creation. A unique-prices probe created all 2,500 floats. Instrumented counts describe operations and the timing table uses uninstrumented wheels.

At cap 100 the prepared-order workspace dropped from 912,048 to 67,528 bytes. The extra-key reservation fell from 857,600 to 12,800 bytes. At 100K, 1M and 5M compact fixed-shape rows, managed capacity stayed at 1,512,361 bytes for JSON, 67,400 bytes for Python rows and 81,936 bytes for Arrow. Nested JSON reports add one 256-byte path stack at positive caps and JSON normalization adds 3,096 bytes of fixed cache scratch. Retained Python objects are accounted outside managed scratch. For the 10K valid JSON output case, the median sampled first-call RSS increase was 31.31 MiB in each candidate session and 42.94 MiB in each predecessor session. Prepared-row RSS varied across workers. Raw results retain input sizes, process HWM and RSS baselines separately.

A Boolean prototype switched later records to generic JSON validation once a schema error made rejection certain. It still checked document syntax, duplicate keys and limits. Early rejection took 14.19 / 14.60 ms with the switch and 12.13 / 12.03 ms with the full schema scan. The generic reader decodes and tracks keys even on ordered objects. The middle-failure prototype also lost in both sessions. Native success-report rendering took a few microseconds in the probe, and the separate Python report conversion had a 1.46-µs median. Those report costs were too small to justify a separate values-only API for the 10K workload. The existing report calls keep their full-scan semantics. msgspec's roughly 2-µs early rejection is a different workload because it stops consuming the document.

The native builds agreed on 15,027 strict, coercibility, and normalization outcomes from 5,009 JSON documents and on 3,600 prepared-row outcomes with grouped summaries. The installed-wheel Python suite passed with 1,104 tests and one skip. The flat 100K JSON control was 9.9–11.3% slower than published 0.6.0, below the 15% investigation threshold. The paired flat Python and Arrow controls remained below the threshold. Release gates remain pending.

## Matched-result msgspec benchmarks

Two serial sessions ran the forward-scanner wheel built from `78e6513fa56bb24939010e7287c1eb9e217399dd` and msgspec 0.20.0 on the same macOS ARM64 host with CPython 3.11.14. Each fixture contains 10,000 orders. The sessions rotated engine order and used three fresh processes per route with one warm-up and five timed calls. Each value below is the median of the three process medians for one session. Fixture loading, schema setup, and result checks were outside the timers. The runner checked the installed native module against the wheel before each session and verified the input hash in every worker. [Raw timing samples, artifact hashes, and semantic audit](phase-0.7-msgspec-matched-macos-arm64.json.gz) · [Reproduction commands](../../benchmarks/README.md#comparing-results-with-msgspec)

### Boolean acceptance

Both routes return the same Boolean on the three fixtures. Licanius reads `.valid` from strict validation with `max_errors=0` and scans the entire input. msgspec uses typed-dictionary decoding for JSON and bulk typed-dictionary conversion for prepared Python records. It discards any output inside the timed call and stops at the first validation error. The invalid fixtures have one zero quantity in either the first or last order.

| 10K orders | Licanius, ms | msgspec, ms |
| --- | ---: | ---: |
| JSON, valid | 12.63 / 12.82 | 29.63 / 29.33 |
| JSON, first order invalid | 12.93 / 12.83 | 0.0020 / 0.0020 |
| JSON, last order invalid | 12.63 / 12.81 | 29.31 / 29.35 |
| Prepared Python, valid | 14.01 / 13.99 | 28.77 / 29.54 |
| Prepared Python, first order invalid | 13.93 / 14.81 | 0.0080 / 0.0093 |
| Prepared Python, last order invalid | 14.04 / 14.32 | 28.59 / 31.95 |

These are times per decision. A first-order rejection can leave almost the entire input unread. The previous prepared-Python chart measured per-row Struct conversion and discard against a complete Licanius report.

### Retained JSON dictionaries

On the valid fixture, Licanius `coerce_json` took **33.50 / 33.67 ms** and direct msgspec TypedDict decoding took **23.23 / 24.10 ms**. The runner verified all 10,000 returned dictionaries, including nested values, exact types, and key order, without projecting either output. Licanius also produces a report and enforces its document and schema rules. The measured difference is the latency to obtain the same dictionaries through the two public routes on this fixture. The timing alone cannot attribute the difference to any specific check.

### Exact JSON reports

The three routes returned the same number of findings and the same ordered prefix of row indices, nested paths, and finding codes. Both decode-first routes decoded to plain Python values before applying Licanius row validation inside the timer.

| 10K orders | Licanius native JSON, ms | msgspec decode + Licanius rows, ms | Python `json` decode + Licanius rows, ms |
| --- | ---: | ---: | ---: |
| Sparse failures, 10 findings and 10 details | 12.74 / 13.07 | 42.37 / 42.36 | 56.20 / 56.66 |
| Every order fails, 10,000 findings and 100 details | 12.81 / 12.83 | 43.61 / 43.21 | 56.99 / 56.78 |

msgspec has no direct mode that returns an exact finding count and an ordered capped prefix. The decode-first comparison covers well-formed JSON with unique keys. Both decode-first routes accept the audited duplicate-key documents because the decoder has already collapsed the keys. The typed msgspec route also accepts unknown keys and an integer token in a float field on the audit fixtures. The full native JSON contract includes duplicate rejection and document limits. These are single-host workload results. Release gates remain pending.

## Build and method

The candidate was built with `maturin build --release --locked` on macOS ARM64 using CPython 3.11.14 and PyArrow 23.0.1. The source revision was `373e237e0da37457a402eb0dba1fee134e60f6dc`, with source patch SHA-256 `a15b183e46d896a594b7ed8df8a19b0b72c0e625f6ee0809eece9868d7a592d1`.

| Artifact | SHA-256 |
| --- | --- |
| Candidate wheel | `9f984436fefc66ad06123933890d653a96db197d58fd544b33922ca357dbeda7` |
| Candidate native module | `d9f7a7d71a2abeba9e4243d401fa4d18a929c4a8c5d8fe5b29f8d7b5c45b7f48` |
| Immediate predecessor wheel | `387e8280b76f87ac71ba35b92e44df957a9d3132216161f1bcd8e8cfa240a5b7` |
| Published 0.6.0 wheel | `fceca2106a9d84fe8bead21ce8962be5d87a79c7d6f24e9f985ff7180c9c5925` |
| Benchmark runner | `e0bc9d4aa3cb336de29c7c4142a9fea5de4aee1f34f2aca79600399cc46e7708` |

Each paired case used three fresh processes, one warm-up and five measured calls per process. Input generation and schema setup were outside timed calls. The verifier checked exact results and fixture hashes. The table reports the pooled median across 15 calls. The [raw result](phase-0.7-final.json) retains the command, process samples, fixture hashes, workspace breakdowns and sampled RSS fields.

## Candidate versus the previous Phase 0.7 candidate

| Workload | Candidate | Previous candidate | Change |
| --- | ---: | ---: | ---: |
| 500K nested JSON strict report, sparse failures | 2,296.46 ms | 2,984.01 ms | −23.0% |
| 500K prepared Python rows, valid | 721.66 ms | 968.95 ms | −25.5% |
| 10K Python retained dictionaries, valid | 14.24 ms | 18.78 ms | −24.2% |
| 10K JSON retained dictionaries, valid | 70.49 ms | 95.88 ms | −26.5% |
| 10K Python rows, 64-code-point text | 17.97 ms | 32.19 ms | −44.2% |
| 10K Python rows, 128-code-point text | 23.41 ms | 43.93 ms | −46.7% |
| 10K JSON rows, reversed keys | 51.06 ms | 60.70 ms | −15.9% |
| 10K JSON rows, shuffled keys | 52.34 ms | 65.05 ms | −19.5% |
| 100K JSON children, width 10 | 13.03 ms | 15.39 ms | −15.3% |
| 100K JSON children, width 100 | 11.92 ms | 19.29 ms | −38.2% |
| 100K JSON children, width 1,000 | 11.64 ms | 60.38 ms | −80.7% |
| 500K complete Arrow orders, sparse failures | 307.63 ms | 307.51 ms | +0.0% |
| 500K Arrow quantity projection, sparse failures | 72.61 ms | 73.73 ms | −1.5% |

![Latency change for the final candidate relative to the previous Phase 0.7 candidate](../benchmark-graphics/phase-0.7-optimization-results.png)

The flat 100K JSON control was 4.75 ms on the final candidate, 4.74 ms on the previous candidate and 4.30 ms on the published 0.6.0 wheel. That is a 0.3% change against the previous Phase 0.7 candidate and 10.5% slower than the published wheel, below the documented 15% repeatable-investigation threshold. This control has a separate flat dispatch path; the run did not rebuild published 0.6.0 source locally to isolate the difference.

The selected results and flat control were measured in [phase-0.7-final.json](phase-0.7-final.json). Earlier baseline attribution remains in [phase-0.7-optimization.json](phase-0.7-optimization.json). The fixed-shape workspace run is in [phase-0.7-capacity.json](phase-0.7-capacity.json): managed Arrow workspace remained exactly 81,936 bytes at 100K, 1M and 5M rows for both builds.

![Managed Arrow workspace at fixed schema and worker count from 100K through 5M rows](../benchmark-graphics/phase-0.7-workspace-capacity.png)

Managed bytes are reported separately from producer buffers and sampled process RSS.

## Measured implementation decisions

- The JSON reader scopes duplicate-key entries and their byte storage to the current open objects, while preserving ancestor keys and cumulative member limits.
- Nested schema fields cache interpreter-owned Python key objects for JSON output. Python row scanning checks the expected exact-string key first and keeps the fallback lookup.
- Python row text validation uses a bounded inline UCS-4 buffer through 128 code points. Its scratch is included in managed workspace accounting, and invalid Unicode and validation precedence remain covered by tests.
- This candidate streamed nested struct members in schema order and collected the remaining object at the first mismatch. Root objects used the validated collection pass. The paired run reduced the 500K strict report latency by 23.0%. Ordered, reversed and shuffled inputs and retained output were also measured.
- Python row traversal moves an owned dictionary entry into the recursive scan and restores it after scanning, avoiding one redundant reference clone while keeping the owner alive through recursion. The isolated 500K valid-row probe improved 6.5%; the retained-output probe changed by 0.8%, within variation. The integrated final run improved the 500K case by 25.5% against the previous Phase 0.7 candidate.
- Direct streaming of unconstrained list arrays was measured and removed: the 500K report was only 0.8% faster, while retained output was unchanged within measurement noise. See [the array stream probe](phase-0.7-array-stream-probe.json). The isolated ownership and nested-object stream probes are [here](phase-0.7-python-ownership-probe.json) and [here](phase-0.7-nested-object-stream-probe.json).
- The benchmark runner records installed wheel and native-module hashes, source revisions, build flags and fixtures. It supports paired predecessor builds, selected workloads, sibling-width probes and flat-versus-nested path smoke checks.

The remaining larger release matrix, owner review and universal Phase 0.7 acceptance gates are still required before release.

## Arrow optimization decision

The per-schema bound-view prototype was slower in two paired 500K runs. The full Arrow case regressed by 14.8% and 15.4%; the quantity projection regressed by 13.9% and 15.5%. It was removed. A contiguous-child block-scan prototype was also removed after its 16-row version measured 2.3% slower on the projected case, within observed variation, and did not improve the full order case. The projected prototype data is in [phase-0.7-arrow-block-prototype.json](phase-0.7-arrow-block-prototype.json); the repeated bound-view comparison is in [phase-0.7-arrow-bound-run1.json](phase-0.7-arrow-bound-run1.json) and [phase-0.7-arrow-bound-run2.json](phase-0.7-arrow-bound-run2.json).

The final candidate keeps the existing general Arrow traversal. No Arrow fast path or extra Arrow view reservation remains in source.

## Verification and release status

The candidate was rebuilt and installed before the final full suite. The verification wheel SHA-256 was `ee5fd2d1df778e4aabbef92d543770d2672892dc9b96edbcfbdd6f3cb771c6e1`; its native module hash matched the measured candidate above. Rust formatting, Clippy with warnings denied, and all 10 Rust library tests passed. The full installed-wheel Python suite passed with **1,072 passed, 1 skipped**. Mypy reported no issues in the 10 checked Python source files, and Ruff passed on all changed Python files.

The repository-wide `ruff check .` still reports 82 diagnostics in files outside this change; the changed Python files pass. This local implementation evidence does not satisfy the broader Phase 0.7 acceptance matrix. The release gates and owner review remain pending.

## Follow-up experiments against the optimized candidate

Three isolated prototypes were built on macOS ARM64 from `2b8f5088e3d3f6b312fea5b42f56f9b0461ad41d`. Each comparison used installed wheels, the same benchmark fixtures and verifier, and three fresh processes with one warm-up and five timed calls each. Table values are pooled medians. Negative percentages mean lower latency.

| Prototype | Primary workload | Baseline | Prototype | Change |
| --- | --- | ---: | ---: | ---: |
| Borrow unescaped JSON keys | 10K retained JSON dictionaries | 74.14 ms | 70.55 ms | −4.8% |
| Reuse array lengths from preflight | 10K retained JSON dictionaries | 75.29 ms | 64.17 ms | −14.8% |
| Reuse array lengths from preflight | 100K sparse JSON report | 468.30 ms | 362.91 ms | −22.5% |
| Validate ordered Python fields before staging entries | 100K valid prepared rows | 146.96 ms | 134.91 ms | −8.2% |

Borrowing keys kept planned workspace constant. Escaped keys still use decoded scratch, and duplicate detection compares their decoded bytes with the input bytes of borrowed keys. The array prototype reserves 32 spans per record and uses the original counting path if a span is absent. It adds 800 managed bytes in the measured nested JSON cases, including the reservation metadata. The ordered Python prototype applies to strict reports and stages the remaining fields at the first mismatch. Its shuffled 10K row median increased 1.2%, and Python retained output increased 1.4% in the isolated run.

### Combined prototype

| Workload | Baseline | Combined | Change |
| --- | ---: | ---: | ---: |
| 500K sparse nested JSON report | 2,367.22 ms | 1,783.06 ms | −24.7% |
| 500K valid prepared Python rows | 742.26 ms | 677.51 ms | −8.7% |
| 10K retained JSON dictionaries | 72.79 ms | 62.64 ms | −13.9% |
| 10K retained JSON dictionaries with escapes | 45.09 ms | 37.63 ms | −16.6% |
| 10K shuffled JSON report | 52.58 ms | 42.16 ms | −19.8% |
| 10K shuffled prepared Python rows | 18.60 ms | 18.57 ms | −0.2% |
| 100K flat JSON report | 4.83 ms | 4.75 ms | −1.7% |
| 100K flat Python report | 3.61 ms | 3.67 ms | +1.8% |

Standard-library decode plus Licanius took 56.84 ms on the same 10K valid-output case. Native output remains 10.2% slower on that comparison. The four prototype wheels each passed the 64 targeted tests and focused checks for cache overflow fallback, declaration order after an input key mismatch, and duplicate keys written once literally and once with an escape. The combined installed wheel passed the full Python suite with 1,072 passed and 1 skipped.

### Repeat runs and decision

- **Array span cache first.** The isolated repeat cut 10K valid retained JSON latency by 12.5% and escaped output latency by 18.2%. The cache has the largest measured benefit and keeps scratch independent of row count.
- **Ordered Python traversal second.** The isolated repeat cut 100K valid-row latency by 7.5%. The shuffled case was 0.5% slower in the repeat and essentially unchanged on the combined wheel.
- **Borrowed keys are a smaller follow-up.** The isolated repeat cut retained JSON latency by 1.1% on valid input, and escaped output was effectively unchanged. Adding borrowed keys on top of the array cache lowered valid retained output from 63.73 to 61.41 ms and lowered the 100K sparse JSON report from 371.52 to 354.74 ms. Those direct comparisons show a 3.6% and 4.5% benefit respectively. Both wheels use the same JSON array cache and neither enables ordered Python traversal on the timed JSON paths.

The [experiment evidence](phase-0.7-catchup-experiments.json) includes fixture and wheel hashes, per-process timings, sampled RSS, managed bytes and the exact prototype patches. The prototypes were built outside the main checkout. The release gates remain pending.

## Msgspec catch-up investigation

Three fresh-process sessions compared the best shared-path-stack candidate with msgspec 0.20.0 on macOS ARM64. The Python case was 500K valid prepared rows; the JSON case returned 10K normalized dictionaries. Licanius measured 608.4 ms versus 426.1 ms for msgspec Struct conversion and discard on Python rows, and 60.7 ms versus 26.0 ms for direct msgspec TypedDict decoding on retained JSON. Licanius still needs about 30.0% less Python latency and 57.2% less JSON latency to tie. The graph shows the medians and spread across sessions.

![Three-session Licanius and msgspec latency comparison](../benchmark-graphics/phase-0.7-msgspec-comparison.png)

The shared mutable path stack improved the combined prototype by 7.3% on 500K valid rows across two sessions and improved shuffled and all-invalid row cases. Its installed wheel passed the full Python suite (**1,072 passed, 1 skipped**) and the Section 5 controls. A safe exact-size-list prototype passed 64 targeted tests but made retained JSON output 7.6% slower and was rejected.

Native report-only JSON validation beat Python `json.loads` plus Licanius row validation on the shared valid input (34.9 ms versus 58.6 ms). Retaining normalized output raised native JSON time to 58.4 ms in that session; direct TypedDict decoding took 26.9 ms. The follow-up Time Profiler sample weights attribute 19.04% of normalized-output self samples to cyclic-GC collection and show additional allocator/container work. They do not provide per-order operation counts. The GC-disabled diagnostic is not a safe library strategy and still leaves 44.11% to reduce to tie msgspec TypedDict. Keep a larger scanner rewrite gated on stronger before-and-after evidence.

The [investigation evidence](phase-0.7-msgspec-investigation.json) contains raw samples, source manifests, wheel and native-module hashes, the semantic audit, profiler reports and fixed-workspace controls. This is single-host ARM64 evidence; a second-machine run is still needed for broader claims. Phase 0.7 release gates and owner review remain pending.

### Follow-up profiles and traversal experiments

The [self-time evidence](phase-0.7-msgspec-self-time.json) adds Instruments top-frame sample weights for nested Python rows, a flat Python control, JSON report-only validation and normalized JSON output. Recursive row scanning and text validation dominate the nested Python profile. Normalized JSON output shows 19.04% self samples in cyclic-GC collection; disabling GC for the timed loop cut latency by 16.09%, but still left 44.11% to reduce to tie msgspec TypedDict. GC behavior remains unchanged.

Three installed-wheel traversal probes found no production candidate. Ordered key pointer identity stayed within noise, an all-key pointer map regressed all four cases by 6.2–15.2%, and direct scalar validation regressed ordered valid and sparse cases by 1.7% and 4.4%. Each wheel passed the full Python suite; the later Rust variants also passed formatting, Clippy and workspace tests. The probes remain outside the repository’s implementation. Safe PyO3 dictionary pre-sizing is unavailable in version 0.29, while its FFI omits the private presizing entry point and using it would require a private unsafe FFI call, outside the project safety boundary. Detailed paired samples and artifact hashes are in the evidence JSON. Release gates remain pending.
