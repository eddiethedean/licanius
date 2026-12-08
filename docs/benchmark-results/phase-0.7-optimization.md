# Phase 0.7 optimization results

These are engineering results for the current Phase 0.7 candidate. They do not constitute phase acceptance or release approval. Release gates and owner review remain pending.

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
- The JSON scanner now streams nested struct members while they arrive in schema order. At the first ordering mismatch it retains and processes the remaining object in declaration order. Root objects still use the validated collection prepass, preserving syntax, duplicate-key and limit error precedence. The final paired run improved the 500K strict report by 23.0%; ordered and reversed/shuffled inputs and retained output were also measured.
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
