# Phase 0.7 optimization results

These are engineering results for the current Phase 0.7 working-tree candidate. They do not constitute phase acceptance or release approval. Release gates remain pending.

## Build and method

The candidate was built with `maturin build --release --locked` on macOS ARM64 using CPython 3.11.14 and PyArrow 23.0.1. It is based on source commit `680e66f74a3b4646f5416bcbad94d041f84d6bce`, with source patch SHA-256 `f4d59e5e3741284aece18f1cbdee07c9a668df8ada7f088241059d60e71182de`.

| Artifact | SHA-256 |
| --- | --- |
| Candidate wheel | `fcd1af96611895f385da9a40bb6b2387d25dff1d0b468f97ad65b9aa20232fe7` |
| Candidate native module | `5ee10de633e8cdf461d84ae85d18ccfde481fac4e749e33f54303a8eb7293079` |
| Immediate predecessor wheel | `387e8280b76f87ac71ba35b92e44df957a9d3132216161f1bcd8e8cfa240a5b7` |
| Published 0.6.0 wheel | `fceca2106a9d84fe8bead21ce8962be5d87a79c7d6f24e9f985ff7180c9c5925` |
| Benchmark runner | `e0bc9d4aa3cb336de29c7c4142a9fea5de4aee1f34f2aca79600399cc46e7708` |

Each paired case used three fresh processes, one warm-up and five measured calls per process. Input generation and schema setup were outside timed calls. The verifier checked exact results and fixture hashes. The table reports the runner's pooled median across 15 calls. The raw files retain the command, process samples, fixture hashes, workspace breakdowns and sampled RSS fields.

## Candidate versus predecessor

| Workload | Candidate | Predecessor | Change |
| --- | ---: | ---: | ---: |
| 500K nested JSON strict report, sparse failures | 2,631.17 ms | 2,998.89 ms | −12.3% |
| 500K prepared Python rows, valid | 783.22 ms | 977.60 ms | −19.9% |
| 10K Python retained dictionaries, valid | 14.30 ms | 18.77 ms | −23.8% |
| 10K JSON retained dictionaries, valid | 78.25 ms | 95.48 ms | −18.0% |
| 10K Python rows, 64-code-point text | 19.01 ms | 32.87 ms | −42.2% |
| 10K Python rows, 128-code-point text | 24.34 ms | 44.01 ms | −44.7% |
| JSON sibling objects, 100K children at width 10 | 14.69 ms | 15.42 ms | −4.7% |
| JSON sibling objects, 100K children at width 100 | 13.91 ms | 19.50 ms | −28.7% |
| JSON sibling objects, 100K children at width 1,000 | 13.62 ms | 61.61 ms | −77.9% |
| 500K complete Arrow orders, sparse failures | 309.79 ms | 313.48 ms | −1.2% |
| 500K Arrow quantity projection, sparse failures | 74.06 ms | 73.80 ms | +0.4% |

![Candidate latency relative to the immediate predecessor, including the unchanged Arrow cases](../benchmark-graphics/phase-0.7-optimization-results.png)

The Python text-length probes used the same 10K row count. JSON results were mixed for long text: the candidate was 1.5% faster at 64 code points and 0.4% faster at 128. The selected 100K flat JSON control measured 4.74 ms on the candidate, 4.80 ms on the predecessor and 4.23 ms on the published wheel; the candidate was 12.1% slower than published 0.6.0, below the documented 15% repeatable-investigation threshold. This run did not rebuild the published 0.6.0 source locally to isolate that difference.

The complete candidate/predecessor run is in [phase-0.7-optimization.json](phase-0.7-optimization.json). The fixed-shape workspace run is in [phase-0.7-capacity.json](phase-0.7-capacity.json): managed Arrow workspace remained exactly 81,936 bytes at 100K, 1M and 5M rows for both candidate and predecessor.

![Managed Arrow workspace at fixed schema and worker count from 100K through 5M rows](../benchmark-graphics/phase-0.7-workspace-capacity.png)

Managed bytes are reported separately from producer buffers and RSS measurements.

## Arrow optimization decision

The per-schema bound-view prototype was slower in two paired 500K runs. The full Arrow case regressed by 14.8% and 15.4%; the quantity projection regressed by 13.9% and 15.5%. It was removed. A contiguous-child block-scan prototype was also removed after its 16-row version measured 2.3% slower on the projected case, within observed variation, and did not improve the full order case. The projected prototype data is in [phase-0.7-arrow-block-prototype.json](phase-0.7-arrow-block-prototype.json); the repeated bound-view comparison is in [phase-0.7-arrow-bound-run1.json](phase-0.7-arrow-bound-run1.json) and [phase-0.7-arrow-bound-run2.json](phase-0.7-arrow-bound-run2.json).

The final candidate keeps the existing general Arrow traversal. No Arrow fast path or extra Arrow view reservation remains in source.

## Implemented changes and remaining work

- The JSON reader releases duplicate-key entries and their byte storage when each object closes, while preserving ancestor keys and cumulative member limits.
- Nested schema fields cache interpreter-owned Python key objects for JSON output. Python row scanning checks the expected exact-string key first and retains the existing fallback lookup.
- Python row text validation uses a bounded inline UCS-4 buffer through 128 code points. The added scratch is included in managed workspace accounting, and invalid Unicode and validation precedence remain covered by tests.
- The benchmark runner records installed wheel and native-module hashes, source revisions, build flags and fixtures. It supports paired predecessor builds, selected workloads, sibling-width probes and flat-versus-nested path smoke checks.
- Direct JSON replay reduction and further reference-ownership changes remain unimplemented. The larger release matrix, owner review, and remaining universal phase gates are still required before release.

Rust formatting, Clippy, 10 Rust unit tests, changed-file Ruff checks, and the full installed-wheel Python suite passed. The installed-wheel suite reported **1,071 passed, 1 skipped**. These local checks do not pass the Phase 0.7 release gates.
