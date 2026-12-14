---
tags:
  - Archive
search:
  boost: 0.4
---

# Phase 0.6 native JSON optimization benchmarks

These experiments led to the native flat JSON optimizations included in the [0.6.0 release candidate](../releases/0.6.0.md). The comparison used the original 0.6.0 candidate as a baseline and development wheels labeled 0.6.1 as optimization prototypes. The raw archives retain their original wheel labels, commit IDs and hashes. The [Phase 0.6 contract](../phases/0.6.md) defines the public behavior.

## Implementation

The scanner first compares the quoted input key against up to two known field names at each of the first eight member positions. It checks for duplicate declared keys using the row's existing presence flags. A general path decodes escaped names, and keeps exact duplicate tracking for unknown names and objects in ignored values. The record member count includes all keys and is independent of the duplicate tracking storage.

Common short positive integers for unsigned targets are scanned and accumulated together. Signed tokens, zero, fractional forms, exponents and integers over 19 digits use the general scanner and scalar conversion. The normal rules still check target width and declared constraints. The scanner borrows short unescaped UTF-8 strings for the duration of validation.

Normalization can reuse either of two recently boxed short Python strings with exactly equal decoded bytes. It stops caching after eight consecutive short-text misses. The two key predictions per position and two text cache entries fit inside the preflighted native workspace. Normalized objects are output allocations and retain their own Python references.

## Performance criteria

Compare installed release-profile wheels on the same host and input bytes, with the 0.6.0 candidate before these optimizations as the baseline. Target a 1.8× median speedup on the 1M-row primary validation workload and a 1.5× speedup on 100K text-heavy retained normalization. Investigate repeatable regressions above 15%. Record portable Linux x86-64 and macOS ARM64 results. Keep managed bytes, retained Python output estimates and sampled RSS as distinct measurements. Use fixed schema and cap for the 100K, 1M and 5M workspace check.

The competitor workloads include different return values and error contracts. Use the paired Licanius results for acceptance and report comparisons with other libraries for the fixtures and adapters measured. See the [0.6 competitor methods](../benchmark-results/phase-0.6-competitors.md).

## macOS ARM64 measurements

The Apple M4 Pro run used CPython 3.11.14 and installed the macOS ARM64 wheel from the [release distribution bundle](https://github.com/eddiethedean/licanius/actions/runs/47752779338) at merge preview `9545151c`. The 0.6.0 wheel came from release merge preview `144b23e1`, and the pre-adaptive 0.6.1 wheel was built in release mode at `e63c924d`. Each figure is the median of five fresh-process medians, each from five timed calls after two warmups. The oracle checked the exact findings and ordered prefix.

| Workload | Original 0.6.0 (ms) | Pre-adaptive (ms) | Adaptive prototype (ms) | Peer (ms) |
|---|---:|---:|---:|---:|
| 1M sparse invalid, strict | 144.418 | 56.667 | 52.078 | |
| 100K Unicode, ordered, strict | 19.875 | 9.318 | 8.771 | 10.799 |
| 100K alternating key order, strict | 20.092 | 9.417 | 9.058 | 10.701 |
| 100K randomized key order, strict | 21.722 | 17.677 | 10.613 | 12.726 |
| 100K mixed key order, strict | 20.326 | 12.146 | 9.563 | 11.336 |
| 100K, 10% quantity text, normalization | 29.871 | 16.484 | 15.660 | 19.107 |
| 100K unique Unicode notes, normalization | 34.573 | 22.132 | 21.048 | 21.768 |

The peer column uses the msgspec typed route for valid strict fixtures and the guarded msgspec dictionary route for normalization. Relative to 0.6.0, the primary workload ran 2.77× faster and the repeated-text normalization workload ran 1.91× faster. Relative to the pre-adaptive build, randomized-key latency dropped 40.0%, ordered latency dropped 5.9%, and alternating latency dropped 3.8%.

The fixed schema and cap used 1,497,292 managed bytes at 100K, 1M and 5M rows. Sampled native RSS increases were 114,688, 245,760 and 229,376 bytes, respectively. The installed native wheel passed 965 Python tests with one skip using the corrected tests. The empty-array benchmark completed six timing rounds and an RSS call for all nine adapters and the paired 0.6.0 native path. PyArrow returned zero findings.

[Raw macOS samples and distribution manifest](phase-0.6.1-adaptive-macos-arm64.json.gz)

Archive SHA-256 `1f6d9b085c772a03227f619285723781ba06439a701c8c819689d4a5d8846d3a`.

## Linux x86-64 measurements

A fresh Ubuntu 24.04 runner with an AMD EPYC 7763 and CPython 3.11.18 installed the tested `manylinux_2_17_x86_64.manylinux2014_x86_64` wheel from CI merge preview `2b02620d`. The wheel SHA-256 in the benchmark output matches the distribution manifest and the independently downloaded wheel. The runner built the 0.6.0 baseline from `ed6581a8` with the locked release profile and timed it on the same fixtures. Figures are medians of three fresh-process medians with five timed calls and two warmups each. [Benchmark run](https://github.com/eddiethedean/licanius/actions/runs/47833846375) · [Release wheel build and distribution bundle](https://github.com/eddiethedean/licanius/actions/runs/47829738179/attempts/2)

| Workload | Original 0.6.0 (ms) | 0.6.1 prototype (ms) | Baseline / candidate | Peer (ms) |
|---|---:|---:|---:|---:|
| 1M sparse invalid, strict | 360.920 | 111.066 | 3.25× | |
| 100K Unicode, ordered, strict | 48.118 | 19.329 | 2.49× | 32.482 |
| 100K alternating key order, strict | 47.014 | 20.196 | 2.33× | 31.396 |
| 100K randomized key order, strict | 52.332 | 23.044 | 2.27× | 36.757 |
| 100K escaped keys, strict | 49.766 | 26.103 | 1.91× | 34.640 |
| 100K, 10% quantity text, normalization | 87.431 | 43.947 | 1.99× | 59.182 |
| 100K unique notes, normalization | 71.815 | 43.624 | 1.65× | 48.142 |

The peer column uses typed msgspec structs for the valid strict fixtures and guarded msgspec dictionaries for normalization. The raw record contains all 13 cases and labels the fail-fast controls. The two native wheels returned matching parity digests across 100,000 generated documents. PyArrow returned zero findings on the empty array. Managed workspace was 1,497,292 bytes at 100K, 1M and 5M rows with the same schema and cap. Sampled native RSS increased 110,592 bytes in each of the three runs. All nine distribution hashes were verified independently.

[Raw Linux samples, parity records, and distribution manifest](phase-0.6.1-adaptive-linux-x86-64.json.gz)

Archive SHA-256 `8bf443e69c838cbb7f8726b0d60f705f022e1b6f0f382187c417e338a856d219`.

## Adaptive key lookup follow-up

The adaptive lookup target compares against the pre-adaptive 0.6.1 prototype at `e63c924d`. It calls for a median randomized-key latency reduction of at least 25% on macOS ARM64 and Linux x86-64. The ordered and alternating controls allow a median slowdown of up to 5%. Recheck reproducible hot-path regressions over 15% under the repository performance policy.

The scanner first predicts field names by position. When one tracked position encounters a third distinct eligible field, the scanner tries to build an order-independent lookup for the current call. It checks for a distinguishing byte within the first eight bytes of schema field names. The fixed lookup table provides a candidate index and each hit still checks the complete quoted name. Layouts with no suitable byte, names requiring escapes, and unknown keys use the existing positional or decoded lookup. Once activated, the table stays active for that call.

A 64-bit mask tracks field presence through 64 fields. Larger schemas use the existing presence vector. Complete valid rows skip the diagnostic scan. The scanner keeps checking duplicate decoded names, parser limits and missing or invalid fields in their original order. The lookup table and wide-schema vector are included in workspace accounting.

An earlier adaptive A/B run on an AMD EPYC 9V74 Linux host used release-profile `manylinux_2_34` builds at merge preview `32fc1d46` and baseline `e63c924d`. Randomized-key latency decreased from 30.126 ms to 16.841 ms (44.1%). Ordered Unicode latency decreased from 15.987 ms to 13.898 ms, and alternating-key latency decreased from 16.462 ms to 14.386 ms. This comparison isolates the adaptive follow-up using the earlier benchmark builds. The packaged-wheel comparison above uses the original 0.6.0 candidate.

The [validation-first recipe](../guide/JSON.md#validate-before-materializing-rows) covers batches that often fail near the end. Fail-fast behavior would need its own contract and benchmark.

## Historical pre-adaptive macOS ARM64 measurements

These paired runs used release-profile wheels, CPython 3.11.14 and a shared Apple M4 Pro desktop. Figures are medians of three fresh-process medians from five timed calls after two warmups. Each round shuffled routes and each wheel was verified before timing. The oracle checked the exact findings and ordered prefix. The local candidate came from `ac977ffd` and the baseline wheel came from the 0.6.0 release merge preview `144b23e1`.

![Paired strict validation and retained output latency on macOS](../benchmark-graphics/phase-0.6.1-macos-arm64.png)

| Workload | Original 0.6.0 (ms) | 0.6.1 prototype (ms) | Baseline / candidate |
|---|---:|---:|---:|
| 1M sparse invalid, strict | 148.096 | 59.225 | 2.50× |
| 100K plain, strict | 15.526 | 5.890 | 2.64× |
| 100K Unicode, strict | 21.170 | 9.590 | 2.21× |
| 100K Unicode, 200 failures | 20.651 | 9.580 | 2.16× |
| 100K Unicode, last row invalid | 21.421 | 9.611 | 2.23× |
| 500K Unicode, strict | 103.302 | 48.179 | 2.14× |
| 100K, 10% quantity text, coercibility | 21.458 | 10.012 | 2.14× |
| 100K, 10% quantity text, normalization | 31.089 | 17.169 | 1.81× |
| 100K, late failure, normalization | 32.327 | 18.459 | 1.75× |
| 500K, 10% quantity text, normalization | 156.442 | 84.750 | 1.85× |
| 100K unique notes, normalization | 27.642 | 16.634 | 1.66× |
| 100K reversed keys, strict | 20.886 | 9.966 | 2.10× |
| 100K alternating key order, strict | 21.009 | 9.631 | 2.18× |
| 100K randomized key order, strict | 23.651 | 18.803 | 1.26× |
| 100K escaped key, strict | 21.886 | 11.515 | 1.90× |
| 100K, 28 fields, strict | 140.301 | 96.343 | 1.46× |
| Empty array, strict | 0.003 | 0.003 | 0.99× |
| One row, strict | 0.004 | 0.003 | 1.13× |

The 1M-row primary workload ran 2.50× faster and the 100K retained-output case ran 1.81× faster. The candidate also led the guarded msgspec dictionary route on the repeated-text workload at 100K and 500K rows. msgspec led on randomized keys and was slightly quicker for unique output strings. Its fail-fast timings measure a shorter scan on the sparse-invalid and late-invalid fixtures. The escaped-key median was 11.515 ms, above the 11 ms exploratory target.

The integer parser uses scalar accumulation. An isolated eight-digit arithmetic trial measured 60.37 ms versus 60.40 ms on the 1M-row case, with no consistent benefit across the controls. Copying a dictionary template slowed both normalization controls, while the bounded text cache reduced repeated-text output latency.

None of the nine inherited Python row controls crossed the 15% regression threshold. The highest paired median latency increase was 3.02%.

The local candidate and 0.6.0 produced identical results across 100,000 generated documents in both strict validation and normalization. The candidate passed 954 installed-wheel Python tests with one skip.

### Memory controls

| Rows | Input bytes | Managed bytes | Sampled native RSS increase (bytes) |
|---:|---:|---:|---:|
| 100,000 | 6,050,001 | 1,497,167 | 196,608 |
| 1,000,000 | 60,500,001 | 1,497,167 | 180,224 |
| 5,000,000 | 302,500,001 | 1,497,167 | 212,992 |

The raw evidence includes process high-water measurements and the separately estimated Python output graphs. RSS is sampled in a fresh process and can miss transient allocations.

[Raw macOS samples and wheel hashes](phase-0.6.1-macos-arm64.json.gz) · [Reproduction commands](../../benchmarks/README.md#paired-flat-json-optimization-measurements)

Archive SHA-256 `a552bec5b62ec5b724f717b523ce17410fcda9e7b60fc821e5c9d85221ab5f0a`.

## Historical pre-adaptive Linux x86-64 measurements

The hosted Ubuntu 24.04 x86-64 runner reported an AMD EPYC 7763. The job built both wheels with Rust 1.96.0 and locked release profiles. The candidate came from CI merge preview `030a08ae`, and the baseline came from the 0.6.0 source at `ed6581a8`. This run used the same paired process protocol as macOS.

| Workload | Original 0.6.0 (ms) | 0.6.1 prototype (ms) | Baseline / candidate |
|---|---:|---:|---:|
| 1M sparse invalid, strict | 361.922 | 137.272 | 2.64× |
| 100K Unicode, strict | 48.077 | 21.634 | 2.22× |
| 100K, 10% quantity text, normalization | 87.223 | 47.894 | 1.82× |
| 100K unique notes, normalization | 72.287 | 47.005 | 1.54× |
| 100K randomized order, strict | 52.385 | 41.727 | 1.26× |

On the repeated-text normalization workload, the guarded msgspec dictionary path took 59.39 ms. On randomized key order, msgspec returned typed structs in 36.07 ms. Licanius validated the full document and returned a bounded report.

The parity digest matched across both Linux wheels for 100,000 documents. The candidate reserved 1,497,167 managed bytes for each of the 100K, 1M and 5M controls. The wheel matrix and source rebuild passed, and all nine files in the CI distribution bundle were checked against its manifest. [CI run](https://github.com/eddiethedean/licanius/actions/runs/47745532757)

[Raw Linux samples, wheel hashes, and CI bundle manifest](phase-0.6.1-linux-x86-64.json.gz)

Archive SHA-256 `79fddd44ec03d8f56bdc110c3fa9a90399e0b17d07d22802e52139caf6820389`.
