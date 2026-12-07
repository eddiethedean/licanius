---
tags:
  - Archive
search:
  boost: 0.4
---

# Phase 0.5 candidate verification

This record preserves pre-publication measurements for flat UTF-8 and binary storage, strict text and bytes on Python record paths, and compiled scalar constraints. Licanius 0.5.0 was published on December 4, 2026 (December 5 UTC). [Published artifacts and verification](0.5.0.md#distribution-and-compatibility) · [Scope and acceptance gates](../phases/0.5.md)

## Artifacts and local checks

The measured release-profile wheel was built from commit `f305aba59f081e281ca3240a35628348633dcd87` with version metadata `0.5.0`. The comparison used the published 0.4.0 wheel verified against the distribution manifest. [Measured source](https://github.com/eddiethedean/licanius/commit/f305aba59f081e281ca3240a35628348633dcd87) · [Published manifest](0.4.0-release-manifest.json)

| macOS ARM64 ABI3 wheel | SHA-256 |
|---|---|
| Phase 0.5 candidate | `948a80d825b49d845f8e027dd4c369266fd36cf5fb7f9af1e664f2a9b1ad3e7e` |
| Published 0.4.0 | `ff702fa00de1ccace075f02ca01e033ea3a30e477780cef618afde84f46cb17f` |

The installed macOS ARM64 wheel passed 820 Python tests with one skipped. A wheel rebuilt from the source archive passed all 143 Phase 0.5 tests. The Rust workspace passed 32 unit and integration tests and one doctest. Formatting, Clippy, strict MkDocs, and the Cargo packaging dry run for both crates passed. The tests cover both Arrow protocols, ownership, malformed layouts, independent oracles, checked workspace admission, and ordered prefixes with multiple active partitions. [Cross-platform PR checks](https://github.com/eddiethedean/licanius/pull/39)

The source archive SHA-256 was `889cc6d70a8189f28d8b0bbae03edc8328c284feaad3787a06f1167649bd19ab`. The rebuilt wheel SHA-256 was `c39f1f70a2b2f4bd4d4ed6f7514398a3c84ef3426eb9480d45c6e1eb28614a7e`.

## Inherited workload comparison

On an Apple M4 Pro Mac mini with macOS 26.7.3, CPython 3.11.14 and PyArrow 23.0.1, the runner recorded 231 fresh timing processes and 41 separate first-call RSS processes. Each timed configuration used three fresh processes, two warmups and five timed samples per process. The runner checked every timed result against the fixture oracle outside timing. The short Arrow calls were grouped 64 at a time. [Raw evidence](phase-0.5-candidate-macos-arm64.json.gz) · [Reproduction](../../benchmarks/README.md#phase-05-variable-width-scalars)

The paired change is the median of within-round latency ratios. It can differ from the ratio of the two displayed medians. None of the ten inherited workloads exceeded the policy's 15% investigation threshold on this host.

| Prepared workload | Published 0.4.0 (ms) | Candidate (ms) | Paired change |
|---|---:|---:|---:|
| Empty Arrow | 0.0047 | 0.0047 | +1.51% |
| 10K valid Arrow rows | 0.0112 | 0.0112 | −0.02% |
| 5M valid Arrow rows | 2.017 | 2.013 | −1.11% |
| 1M dense-invalid Arrow rows, cap 100 | 0.419 | 0.415 | −0.16% |
| 1M dense-invalid Arrow rows, cap 100K | 33.429 | 32.926 | −1.04% |
| 5M dictionary rows | 1.276 | 1.275 | −0.04% |
| 20M run-end rows, mixed failures | 0.0319 | 0.0356 | +11.49% |
| 100K strict Python records | 4.975 | 5.496 | +9.62% |
| 100K coercibility checks | 9.076 | 9.089 | −0.72% |
| 100K normalized Python records | 15.759 | 15.901 | +0.90% |

## Variable-width throughput and memory

These two-field Arrow workloads check Unicode length, a literal, and binary length, with a 1% injected invalid row rate, cap 100, one requested worker, and summaries enabled. Each invalid row fails both fields. All nine configurations reserved **56,504 bytes** of managed call workspace. RSS was sampled externally at 0.5 ms intervals through the end of the first call. It includes prepared input and process allocations. The worker starts verification after sampling ends. The reported baseline and peak are observations from one first-call process per workload.

| Prepared rows | Text distribution | Median ms | M rows/s | Payload MB/s | Producer buffers (MB) | RSS baseline → peak (MiB) |
|---:|---|---:|---:|---:|---:|---:|
| 100K | Short ASCII | 3.199 | 31.26 | 684 | 3.02 | 119.28 → 119.88 |
| 100K | Mixed Unicode | 14.823 | 6.75 | 1,062 | 16.57 | 145.44 → 146.03 |
| 100K | Skewed lengths | 10.941 | 9.14 | 1,184 | 13.78 | 127.70 → 128.30 |
| 1M | Short ASCII | 32.105 | 31.15 | 682 | 30.15 | 168.84 → 169.44 |
| 1M | Mixed Unicode | 140.758 | 7.10 | 1,118 | 165.66 | 287.00 → 287.58 |
| 1M | Skewed lengths | 107.307 | 9.32 | 1,209 | 138.02 | 258.31 → 258.89 |
| 5M | Short ASCII | 159.106 | 31.43 | 688 | 150.75 | 340.02 → 340.61 |
| 5M | Mixed Unicode | 721.697 | 6.93 | 1,091 | 828.30 | 926.34 → 933.27 |
| 5M | Skewed lengths | 544.876 | 9.18 | 1,191 | 690.12 | 845.23 → 845.81 |

PyArrow compute took 12.432 ms and 116.779 ms on the 100K and 1M mixed Unicode workloads. That comparator constructs vector masks, exact counts and the same ordered prefix. The raw results also include the large-cap, 64-bit-offset, chunked, search/full regex and membership cases.

The five-million-row mixed-Unicode case was repeated twice after its first-call RSS increase stood out. The three sampled increases ranged from 0.61 to 15.94 MiB. All three calls reserved 56,504 bytes of managed workspace. The table shows the original observation. The raw archive includes both follow-up runs.

The matched worker comparison uses one unsliced batch of one million mixed Unicode rows with the same schema, cap and 1% invalid rate.

| Requested workers | Effective workers | Median ms | Managed bytes |
|---:|---:|---:|---:|
| 1 | 1 | 140.758 | 56,504 |
| 4 | 4 | 38.321 | 65,464 |

The cold compile workload prepares a regex and a set of allowed values. The worker pauses after compilation so that sampled RSS excludes row verification. Short-lived allocations can fall between samples. Python normalized output containers are recorded separately from managed workspace in the output case.

| Allowed values | Median compile time (ms) | Retained rules (bytes) | RSS baseline → peak (MiB) |
|---:|---:|---:|---:|
| 2 | 0.043 | 1,411 | 35.59 → 35.95 |
| 32 | 0.053 | 2,641 | 35.09 → 35.47 |
| 1,024 | 0.333 | 43,313 | 34.84 → 35.23 |
| 4,096 | 1.172 | 169,265 | 35.00 → 35.45 |

## Native allocation follow-up

The release-profile Rust probe ran on Apple M4 Pro with macOS 26.7.3 and Rust 1.96.0, using the Phase 0.5 fixes based on `58f25237`. It counts successful allocation and reallocation requests and tracks live bytes requested from the Rust allocator above the pre-call baseline. The compile window includes native declaration construction and schema compilation. It covers the Rust core without the Python bridge, process RSS, or allocator overhead. The difference between peak and retained bytes is a lower bound on peak temporary live bytes. [Reproduction](../../benchmarks/README.md#phase-05-variable-width-scalars)

The rebuilt macOS ARM64 wheel from the same working tree passed 836 tests with one skipped on CPython 3.11.15 and PyArrow 23.0.1. Its SHA-256 was `b8717ab5a9a3b9e59a7046ae0601200006000167dfb431c95ed98e4b6b48480d`. The latency and RSS tables above apply to the earlier wheel identified in [Artifacts and local checks](#artifacts-and-local-checks).

| Pattern | Allowed values | Peak live bytes | Retained schema bytes | Peak above retained (bytes) | Retained rule bytes | Matcher states | Allocation requests |
|---|---:|---:|---:|---:|---:|---:|---:|
| `token[0-9]{4}` | 2 | 3,942 | 1,329 | 2,613 | 1,133 | 12 | 80 |
| `token[0-9]{4}` | 32 | 5,202 | 2,589 | 2,613 | 2,393 | 12 | 110 |
| `token[0-9]{4}` | 1,024 | 46,866 | 44,253 | 2,613 | 44,057 | 12 | 1,102 |
| `token[0-9]{4}` | 4,096 | 175,890 | 173,277 | 2,613 | 173,081 | 12 | 4,174 |
| `a{32768}` | — | 4,097,425 | 787,456 | 3,309,969 | 787,260 | 32,771 | 67 |

For each cap, the probe reserved the exact planned workspace and scanned 2,048 prepared rows with one worker and summaries enabled. It checked the exact failure count and ordered prefix. The final row was a 64 KiB nonmatch for `(a+)+z` in full mode.

| Detail cap | Managed bytes | Regex scratch bytes | Scan allocation requests |
|---|---:|---:|---:|
| 0 | 776 | 112 | 0 |
| 100 | 56,376 | 112 | 0 |
| 1,025 | 570,748 | 112 | 0 |

## Release readiness benchmark rerun

GitHub CI passed the eight-wheel matrix, the source-distribution rebuild, and bundle assembly for `57a2d348dff98fd5905fc40b92004d8724d6bdfe`. All nine downloaded distribution hashes matched the CI manifest. [CI run](https://github.com/eddiethedean/licanius/actions/runs/47475409708) · [Candidate manifest](phase-0.5-readiness-ci-manifest.json)

### Local wheel

The full matrix ran again on Apple M4 Pro with macOS 26.7.3, CPython 3.11.15, PyArrow 23.0.1, and Rust 1.96.0. The installed release-profile 0.5.0 wheel came from the clean `57a2d348dff98fd5905fc40b92004d8724d6bdfe` checkout and had SHA-256 `56f7c53fa3b76adf3b35692ff1d5c5ef2b8328a5f08b65bff17a397bc0ed360e`. The 0.4.0 comparator matched the published wheel hash above. All 231 timing processes and 41 separate first-call RSS processes completed. The runner used three fresh processes per configuration, two warmups, and five timed samples per timing process. Each result was checked outside timing. [Raw results](phase-0.5-readiness-macos-arm64.json.gz) · [Reproduction](../../benchmarks/README.md#phase-05-variable-width-scalars)

The paired change is the median of within-round latency ratios. All ten inherited workloads stayed below the +15% median investigation threshold. The unrounded per-round results, including individual observations above the threshold, are in the archive.

| Prepared workload | Published 0.4.0 (ms) | Candidate (ms) | Paired change |
|---|---:|---:|---:|
| Empty Arrow | 0.0044 | 0.0050 | +1.93% |
| 10K valid Arrow rows | 0.0117 | 0.0111 | −7.98% |
| 5M valid Arrow rows | 1.905 | 1.903 | +3.62% |
| 1M dense-invalid Arrow rows, cap 100 | 0.382 | 0.419 | +9.55% |
| 1M dense-invalid Arrow rows, cap 100K | 25.110 | 25.452 | +1.26% |
| 5M dictionary rows | 1.162 | 1.161 | +0.19% |
| 20M run-end rows, mixed failures | 0.0323 | 0.0341 | +8.14% |
| 100K strict Python records | 5.703 | 4.803 | −16.46% |
| 100K coercibility checks | 8.669 | 8.408 | −2.54% |
| 100K normalized Python records | 14.682 | 14.480 | −1.37% |

The mixed-Unicode and binary workload uses 32-bit offsets, 1% invalid rows, exact summaries, and cap 100. The first-call sample includes the process and prepared input. The worker comparison uses the same prepared one-million-row batch.

| Rows | Effective workers | Median (ms) | Managed bytes | Producer buffer bytes | Sampled RSS baseline → peak (MiB) |
|---:|---:|---:|---:|---:|---:|
| 100,000 | 1 | 13.869 | 56,504 | 16,565,864 | 105.95 → 106.55 |
| 1,000,000 | 1 | 136.139 | 56,504 | 165,659,504 | 248.48 → 249.06 |
| 1,000,000 | 4 | 37.851 | 65,464 | 165,659,504 | 248.92 → 249.67 |
| 5,000,000 | 1 | 676.000 | 56,504 | 828,299,336 | 784.61 → 889.66 |

Two additional first-call processes repeated the five-million-row mixed-Unicode case. Sampled RSS rose from 756.48 to 925.22 MiB and from 948.08 to 948.67 MiB. The three runs each reserved 56,504 managed bytes and used the same 828,299,336 bytes of producer buffer capacity. Process RSS and the amount of producer memory resident before the call can vary between workers. The archive retains both follow-ups.

### Verified CI wheel

The complete matrix was repeated on the same host with the macOS ARM64 wheel downloaded from the tested bundle. Its SHA-256 `fd490492f93f99f61347a8f5ca88fbd4b89298ce9c6dc0f2f20805bc45b32209` matches the manifest. The same 0.4.0 baseline, timing protocol, and fixture oracles applied. Across the ten inherited workloads the paired median changes ranged from −5.67% for strict Python records to +8.35% for five million valid fixed-width Arrow rows. All ten were below the +15% investigation threshold. [Raw results](phase-0.5-readiness-ci-macos-arm64.json.gz)

| Mixed-Unicode and binary rows | Effective workers | Median (ms) | Managed bytes | Producer buffer bytes | Sampled RSS baseline → peak (MiB) |
|---:|---:|---:|---:|---:|---:|
| 100,000 | 1 | 13.505 | 56,504 | 16,565,864 | 106.73 → 107.31 |
| 1,000,000 | 1 | 136.725 | 56,504 | 165,659,504 | 248.56 → 249.12 |
| 1,000,000 | 4 | 38.684 | 65,464 | 165,659,504 | 248.53 → 249.25 |
| 5,000,000 | 1 | 692.448 | 56,504 | 828,299,336 | 947.98 → 948.56 |

### Fixed-width timing follow-up

The 8.35% slowdown in the three-pair CI-wheel run prompted a repeat with the same hash-verified 0.4.0 and 0.5.0 wheels. The paired median change was +0.78% across 16 fresh pairs with the original timing settings and +1.44% across 16 pairs with longer warmup. With both wheels reading the same read-only Arrow buffers in alternating order, the paired median change was +0.19% across 12 pairs. A same-wheel control varied by up to 8.82% in a single fresh pair, and the three native numeric reducers used in this case had identical machine code in both wheels. [Samples, same-wheel controls, and reproduction scripts](phase-0.5-fixed-width-follow-up-macos-arm64.json.gz)

## Unconstrained UTF-8 scheduling follow-up

The verified CI wheel scheduled unconstrained text from row count alone. The local follow-up wheel uses the visible payload span in addition to accounting for per-value work. On Apple M4 Pro, the comparison alternated the wheel order across five fresh process pairs per configuration, with three warmups and seven timed calls per process. Both wheels validated the same prepared 32-bit-offset Arrow data at cap zero and checked the complete report outside timing. The candidate was built from the PR working tree. [Raw results, wheel hashes, and paired runner](phase-0.5-utf8-scheduling-macos-arm64.json.gz)

| Rows | UTF-8 bytes per value | Requested workers | CI wheel effective workers | Follow-up effective workers | CI wheel median (ms) | Follow-up median (ms) |
|---:|---:|---:|---:|---:|---:|---:|
| 8,192 | 16 | 1 | 1 | 1 | 0.104 | 0.098 |
| 8,192 | 16 | 4 | 1 | 1 | 0.094 | 0.099 |
| 8,192 | 4,096 | 1 | 1 | 1 | 9.702 | 9.706 |
| 8,192 | 4,096 | 4 | 1 | 4 | 9.668 | 2.897 |
| 800,000 | 0 | 1 | 1 | 1 | 3.758 | 3.728 |
| 800,000 | 0 | 4 | 2 | 2 | 2.147 | 2.207 |
| 800,000 | 4 | 1 | 1 | 1 | 5.073 | 5.230 |
| 800,000 | 4 | 4 | 2 | 2 | 2.939 | 2.941 |

The 32 MiB batch qualified for four partitions with the payload-based estimate. The 8,192 short values stayed serial, and the 800,000 empty or short values kept two effective workers with four requested. The short-value cases support keeping the per-row cost in the estimate.

## Release candidate with payload-aware scheduling

The full matrix ran on Apple M4 Pro with macOS 26.7.3, CPython 3.11.15, and PyArrow 23.0.1. The locally built and installed release-profile ARM64 wheel from `7b8c46d054904b9723e234e3d9ecbc1f7e6d724f` has SHA-256 `e6227a2987137868138ffee321bdd901581a66c0899e6099e29719c7a4239809`. The 0.4.0 baseline matched the published manifest. The matrix completed 255 fresh timing processes and 49 first-call RSS processes. Each call was checked against the fixture oracle outside timing. [Raw results and artifact hashes](phase-0.5-release-candidate-macos-arm64.json.gz) · [Reproduction](../../benchmarks/README.md#phase-05-variable-width-scalars)

The paired median change stayed below the +15% investigation threshold for all ten inherited workloads.

| Prepared workload | Published 0.4.0 (ms) | Candidate (ms) | Paired change |
|---|---:|---:|---:|
| Empty Arrow | 0.0053 | 0.0046 | +0.91% |
| 10K valid Arrow rows | 0.0103 | 0.0122 | +1.77% |
| 5M valid Arrow rows | 1.860 | 1.918 | +3.13% |
| 1M dense-invalid Arrow rows, cap 100 | 0.465 | 0.436 | -6.15% |
| 1M dense-invalid Arrow rows, cap 100K | 25.356 | 25.300 | -1.18% |
| 5M dictionary rows | 1.162 | 1.151 | -0.93% |
| 20M run-end rows, mixed failures | 0.0367 | 0.0297 | -8.28% |
| 100K strict Python records | 5.373 | 4.943 | -4.35% |
| 100K coercibility checks | 8.976 | 8.608 | -5.54% |
| 100K normalized Python records | 14.647 | 14.246 | -2.74% |

The mixed-Unicode and binary batch uses 32-bit offsets, a 1% injected invalid row rate, exact summaries, and cap 100. The worker comparison uses the same prepared one-million-row batch.

| Rows | Effective workers | Median (ms) | Managed bytes | Producer buffer bytes | Sampled RSS baseline → peak (MiB) |
|---:|---:|---:|---:|---:|---:|
| 100,000 | 1 | 13.646 | 56,504 | 16,565,864 | 106.05 → 106.64 |
| 1,000,000 | 1 | 136.076 | 56,504 | 165,659,504 | 248.66 → 249.22 |
| 1,000,000 | 4 | 37.901 | 65,464 | 165,659,504 | 248.50 → 249.22 |
| 5,000,000 | 1 | 678.454 | 56,504 | 828,299,336 | 949.00 → 949.58 |
