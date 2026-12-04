# Phase 0.5 candidate verification

The candidate adds flat UTF-8 and binary storage, strict text and bytes on Python record paths, and compiled scalar constraints. The release procedure still requires maintainer approval of the exact 0.5.0 artifacts. [Scope and acceptance gates](../phases/0.5.md)

## Artifacts and local checks

The measured wheel was built from commit `fb88a101ea6403fe68cbb671b130d0b338dc8b2b` and carries development metadata `0.4.0`. The comparison used the published 0.4.0 wheel verified against the distribution manifest. [Measured source](https://github.com/eddiethedean/licanius/commit/fb88a101ea6403fe68cbb671b130d0b338dc8b2b) · [Published manifest](0.4.0-release-manifest.json)

| macOS ARM64 ABI3 wheel | SHA-256 |
|---|---|
| Phase 0.5 candidate | `60677bdae5cce308e3cb411ec80d192b7951bf7ae0d06a4dfe91716ef977c443` |
| Published 0.4.0 | `ff702fa00de1ccace075f02ca01e033ea3a30e477780cef618afde84f46cb17f` |

The installed release-profile wheel passed 764 Python tests. Targeted cases cover both Arrow protocols, exactly-once release, safely allocated malformed layouts, independent row and Arrow oracles, checked workspace admission, and ordered prefixes with multiple active partitions on both sides of the large-cap threshold. Rust passed 30 unit tests and one doctest, plus formatting and Clippy. The strict MkDocs build and Cargo package dry run passed. A wheel rebuilt in a clean environment from the candidate sdist passed all 142 phase tests. Cross-platform installed-wheel coverage is tracked on the implementation PR. [PR and CI](https://github.com/eddiethedean/licanius/pull/39)

The sdist SHA-256 was `d68d7b5cd57b0f8bb5a7195742b0ef06ad6cdcd1f0c013a459b73b4405db131b`. The rebuilt wheel SHA-256 was `43bff72101b0f9cf9a2ed140ce28a0ac4f7736a064977a8c586d88cd3b031bb7`.

## Inherited workload comparison

On an Apple M4 Pro Mac mini with macOS 26.7.3, CPython 3.11.14 and PyArrow 23.0.1, the runner recorded 231 fresh timing processes and 41 separate first-call RSS processes. Each timed configuration used three fresh processes, two warmups and five timed samples per process. The runner checked every timed result against the fixture oracle outside timing. The short Arrow calls were grouped 64 at a time. [Raw evidence](phase-0.5-candidate-macos-arm64.json.gz) · [Reproduction](../../benchmarks/README.md#phase-05-variable-width-scalars)

The paired change is the median of within-round latency ratios. It can differ from the ratio of the two displayed medians. None of the ten inherited workloads exceeded the policy's 15% investigation threshold on this host.

| Prepared workload | Published 0.4.0 (ms) | Candidate (ms) | Paired change |
|---|---:|---:|---:|
| Empty Arrow | 0.0044 | 0.0046 | +3.69% |
| 10K valid Arrow rows | 0.0107 | 0.0112 | +3.87% |
| 5M valid Arrow rows | 1.898 | 1.875 | −1.78% |
| 1M dense-invalid Arrow rows, cap 100 | 0.399 | 0.409 | +1.06% |
| 1M dense-invalid Arrow rows, cap 100K | 28.009 | 27.632 | −1.06% |
| 5M dictionary rows | 1.217 | 1.229 | +1.58% |
| 20M run-end rows, mixed failures | 0.0352 | 0.0309 | −14.10% |
| 100K strict Python records | 4.907 | 5.296 | +7.50% |
| 100K coercibility checks | 8.829 | 8.989 | +2.74% |
| 100K normalized Python records | 15.409 | 15.622 | +1.55% |

## Variable-width throughput and memory

These two-field Arrow workloads check Unicode length, a literal, and binary length, with a 1% injected invalid row rate, cap 100, one requested worker, and summaries enabled. Each invalid row fails both fields. All nine configurations reserved **56,504 bytes** of managed call workspace. RSS was sampled externally at 0.5 ms intervals through the end of the first call. It includes prepared input and process allocations. The worker starts verification after sampling ends. The reported baseline and peak are observations from one first-call process per workload.

| Prepared rows | Text distribution | Median ms | M rows/s | Payload MB/s | Producer buffers (MB) | RSS baseline → peak (MiB) |
|---:|---|---:|---:|---:|---:|---:|
| 100K | Short ASCII | 3.054 | 32.75 | 717 | 3.02 | 78.78 → 79.39 |
| 100K | Mixed Unicode | 14.013 | 7.14 | 1,123 | 16.57 | 103.95 → 104.56 |
| 100K | Skewed lengths | 10.802 | 9.26 | 1,199 | 13.78 | 87.45 → 88.06 |
| 1M | Short ASCII | 29.916 | 33.43 | 732 | 30.15 | 127.72 → 128.31 |
| 1M | Mixed Unicode | 141.557 | 7.06 | 1,112 | 165.66 | 246.66 → 247.25 |
| 1M | Skewed lengths | 105.989 | 9.43 | 1,224 | 138.02 | 218.59 → 219.19 |
| 5M | Short ASCII | 150.748 | 33.17 | 726 | 150.75 | 299.91 → 300.52 |
| 5M | Mixed Unicode | 695.719 | 7.19 | 1,131 | 828.30 | 946.05 → 946.66 |
| 5M | Skewed lengths | 532.575 | 9.39 | 1,218 | 690.12 | 804.73 → 805.33 |

PyArrow compute took 11.930 ms and 114.409 ms on the 100K and 1M mixed Unicode workloads. That comparator constructs vector masks, exact counts and the same ordered prefix. The raw results also include the large-cap, 64-bit-offset, chunked, search/full regex and membership cases.

The matched worker comparison uses one unsliced batch of one million mixed Unicode rows with the same schema, cap and 1% invalid rate.

| Requested workers | Effective workers | Median ms | Managed bytes |
|---:|---:|---:|---:|
| 1 | 1 | 141.557 | 56,504 |
| 4 | 4 | 37.412 | 65,464 |

The cold compile workload prepares a regex and a set of allowed values. The worker pauses after compilation so that sampled RSS excludes row verification. Short-lived allocations can fall between samples. Python normalized output containers are recorded separately from managed workspace in the output case.

| Allowed values | Median compile time (ms) | Retained rules (bytes) | RSS baseline → peak (MiB) |
|---:|---:|---:|---:|
| 2 | 0.038 | 1,411 | 34.25 → 34.61 |
| 32 | 0.055 | 2,641 | 34.19 → 34.55 |
| 1,024 | 0.318 | 43,313 | 34.23 → 34.62 |
| 4,096 | 1.155 | 169,265 | 34.28 → 34.73 |
