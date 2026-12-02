# Phase 0.3 candidate evidence

The repository build implements adaptive Arrow workers, runtime-selected UInt64 kernels, and exact failure summaries. The measured macOS ARM64 wheels carry 0.2.0 package metadata while Phase 0.3 acceptance remains open. The published 0.2.0 artifact is the comparison baseline.

[Interactive measurements](../benchmark-graphics/phase-0.3-candidate-explorer.html) · [Exact CSV](../benchmark-graphics/phase-0.3-candidate.csv) · [Raw timing and RSS data](phase-0.3-macos-arm64.json) · [Earlier implementation checkpoints](phase-0.3-staged-local.json)

## Host and artifacts

The local host was an Apple M4 Pro Mac mini with 12 logical CPUs and 24 GiB RAM, running macOS 26.7.3 and CPython 3.11.14. The wheels used the portable release profile and CPython 3.11 stable ABI. The runner verified the installed native and Python files against the supplied wheels.

| Artifact | SHA-256 |
|---|---|
| Published 0.2.0 macOS ARM64 | `e946cc0557bb01776f69ed4e05fa29d16e59daf36ac4433379cf485390408304` |
| Phase 0.3 macOS ARM64 candidate | `facd5a62f3cb2f7317792ff755478048f82566cdf21a3a7ed3b1164737f35898` |
| Phase 0.3 forced-portable macOS ARM64 candidate | `4933f2b9a4718cb868925933df6847482dd3c8368ea4a6d91ec041e49bcc5f69` |

The harness recorded 660 fresh-process timing runs and 70 separate cold runs. Each case used three seeded rounds, two warmups and five timed samples. Empty and 10K Arrow cases batched 64 calls per timing sample. Each call returned a complete report or ran the documented peer comparator. The comparable workloads check the expected count and, where supplied, the ordered samples and grouped counts. The measurements are from a local desktop, with load recorded in the raw artifact.

## Fixed Arrow performance target

![Phase 0.3 candidate Arrow timing, scaling, managed workspace and sampled RSS](../benchmark-graphics/phase-0.3-candidate-arrow.png)

[Arrow charts as SVG](../benchmark-graphics/phase-0.3-candidate-arrow.svg)

The preregistered P-5M-valid case scanned 85,000,000 logical bytes in one prepared UInt64/UInt8/Float64 batch. Latencies are medians of the fresh-process medians. Ranges give the minimum and maximum individual timed calls.

| P-5M-valid implementation | Requested / effective workers | Median | Range |
|---|---:|---:|---:|
| Published 0.2.0 | 1 / 1 | 1.943 ms | 1.925–2.116 ms |
| Phase 0.3 candidate | 1 / 1 | 1.990 ms | 1.933–2.134 ms |
| Phase 0.3 candidate | 4 / 4 | 0.824 ms | 0.745–1.135 ms |
| PyArrow compute | 1 / 1 | 40.011 ms | 38.081–44.431 ms |

The median of the paired ratios was **20.03× against single-thread PyArrow compute** and **2.37× against the published serial wheel with four requested workers**. The four-partition call processed about 103 GB/s of logical input on this prepared workload. The matching four-worker streaming read reduction took 0.614 ms. This reference uses prepared NumPy views and an already started executor.

The separately prepared Polars frames took 21.742 ms in the one-thread native expression comparator and 1.933 ms through Licanius with one requested worker. At four workers the corresponding medians were 9.357 ms and 0.811 ms. The peer expressions produce exact invalid-cell counts. Licanius also returns a bounded diagnostic report. The Polars cases exercise the tested frame exporter and layout.

At 1M rows with three failures per row, the published wheel took 0.420 ms and the four-worker candidate took 0.339 ms. On the 1M nullable and sparse cases the four-worker medians were 0.306 ms and 0.366 ms. Calibrated 10K serial latency was 11.16 µs versus 10.38 µs on the published wheel. The largest speedup in this worker series was at six requested workers, with a 0.677 ms median. Eight and twelve workers took 0.744 ms and 0.797 ms. The 5M case with two simultaneous four-worker calls took 1.074 ms for both reports, including caller scheduling and separate pool setup.

## Scheduling, summaries and memory

The initial 512 KiB threshold planned three partitions at 100K rows. The preliminary four-request median was 0.093 ms compared with 0.047 ms at one requested worker. The final 4 MiB threshold uses one partition there and achieved 0.054 ms with four requested workers. In the scoped executor experiment the standard-library implementation had the lower median for one scan, and the reusable Rayon pool had the lower median across sixteen batches. Streaming 5M rows in batches of about 1.1M used four partitions and took 0.875 ms. The 350K-batch stream stayed serial and took 2.028 ms.

The forced-portable build took 2.009 ms at one worker and 0.777 ms at four on P-5M-valid. The default build selected `portable` and `neon`. The incremental NEON contribution remains unresolved. Disassembly showed that the portable build also emits vector comparisons on ARM64. The native ARM64 tests execute the explicit NEON path and compare its tails, offsets and extremes against the independent oracle. The x86-64 core compiled and passed twelve tests under macOS translation with AVX2 runtime detection false, so that run exercises x86 fallback.

| Case | Requested / effective workers | Managed bytes | Median | Sampled RSS before → peak |
|---|---:|---:|---:|---:|
| 5M Arrow, summary disabled | 4 / 4 | 62,752 | 0.824 ms | 179.58 → 180.69 MiB |
| 5M Arrow, summary enabled | 4 / 4 | 64,552 | 1.241 ms | 179.58 → 180.64 MiB |
| 100M Arrow, summary disabled | 8 / 8 | 69,600 | 9.645 ms | 1,714.86 → 1,717.42 MiB |
| 100M Arrow, summary enabled | 8 / 8 | 72,840 | 14.195 ms | 1,712.34 → 1,715.89 MiB |

The eight-worker reservation was 69,600 bytes without summaries and 72,840 bytes with summaries at the fixed three-field schema and cap 100 through 100M rows. The summary increment is 3,240 bytes. The stress batch contained 1.7 GB of logical values. The matching eight-worker streaming reduction took 7.638 ms. The process samples include producer buffers and runtime allocations. Thread stacks, Rayon runtime memory, input buffers, and Python output are outside the managed categories. The polling interval was 1 ms, so short-lived RSS peaks can be missed.

## Python record regression

![Phase 0.3 candidate Python validation and coercion with summary overhead](../benchmark-graphics/phase-0.3-candidate-rows.png)

[Python charts as SVG](../benchmark-graphics/phase-0.3-candidate-rows.svg)

| 500K records, cap 100 | Published 0.2.0 | Candidate | Candidate with summaries |
|---|---:|---:|---:|
| Valid strict | 25.470 ms | 24.733 ms | 25.118 ms |
| Missing, 1% | 25.310 ms | 24.802 ms | 25.014 ms |
| Mixed, 10% | 25.512 ms | 25.075 ms | 25.580 ms |
| Coercion report | 45.206 ms | 45.691 ms | 45.377 ms |
| Normalized output | 82.109 ms | 82.690 ms | 87.855 ms |

The mixed strict case counted all 50,000 issues and retained the first 100 details. Managed bytes were 32,396 without summaries and 32,996 with summaries. The normalized-output run constructs changed dictionaries. The median sampled process RSS increase was about 122 MiB for the candidate with summaries disabled, while its managed capacity was 32,460 bytes. The local matrix showed no paired median default regression above 15% against the published wheel.

Pydantic and msgspec per-row comparisons construct and discard valid objects and count invalid records. Bulk Pydantic collects errors or returns retained models. Bulk msgspec returns retained Structs on valid input and stops at the first invalid record. The raw data and explorer label those differences.

## Acceptance and verification

The local source archive passed the release artifact check. Its rebuilt, separately installed macOS ARM64 wheel passed all 339 Python tests. The archive SHA-256 is `d748df2fd8c594f3355626f8541062ba7a89492f95dc617c471151e07c254b7c` and the rebuilt wheel SHA-256 is `ed72fcc18873ce1000ca9cab35a0d5c2d7323f8a005a6d2ec6c2960975a32e62`. Strict MkDocs, Rust formatting and Clippy checks passed.

- The installed ARM64 candidate passed 339 integration tests on CPython 3.11.14 and 63 dependency-free package and row tests on CPython 3.14. The forced-portable wheel passed 71 focused Arrow and row tests. The Rust workspace passed 14 tests, the forced-portable core passed 12 tests, and nine README and guide examples ran against the installed candidate.
- Local evidence covers ARM64 scalar and native parity, exact summary reconciliation, capacity bounds, source stability, release callbacks, stream failures, and interrupts at batch boundaries. The fixed 3C timing targets were met on this host.
- The release gates still require actual AVX2 execution on native x86-64, the full eight-target wheel matrix, further isolated tuning evidence, and approved artifact publication and post-publication verification. The existing PR workflow exercises the installed candidate on the eight build targets. The separate Phase 0.3 benchmark runner compares the candidate against the independently verified published baseline.
