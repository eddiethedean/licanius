# Phase 0.5 candidate verification

The candidate adds flat UTF-8 and binary storage, strict text and bytes on Python record paths, and compiled scalar constraints. The release procedure still requires maintainer approval of the exact 0.5.0 artifacts. [Scope and acceptance gates](../phases/0.5.md)

## Artifacts and local checks

The measured wheel was built from commit `d1e97803513f384ddb3b133429ff3d83d21c3ca8` and carries development metadata `0.4.0`. The comparison used the published 0.4.0 wheel verified against the distribution manifest. [Measured source](https://github.com/eddiethedean/licanius/commit/d1e97803513f384ddb3b133429ff3d83d21c3ca8) · [Published manifest](0.4.0-release-manifest.json)

| macOS ARM64 ABI3 wheel | SHA-256 |
|---|---|
| Phase 0.5 candidate | `c4f19c3ee62a90d74dd9e67349c650e20e473d63ebd821f54968c50f6d879f7b` |
| Published 0.4.0 | `ff702fa00de1ccace075f02ca01e033ea3a30e477780cef618afde84f46cb17f` |

The installed release-profile wheel passed 759 Python tests. Targeted cases cover both Arrow protocols, exactly-once release, safely allocated malformed layouts, independent row and Arrow oracles, checked workspace admission, and ordered prefixes with multiple active partitions on both sides of the large-cap threshold. Rust passed 29 unit tests and one doctest, plus formatting and Clippy. The strict MkDocs build and Cargo package dry run passed. A wheel rebuilt in a clean environment from the candidate sdist passed all 138 phase tests. Cross-platform installed-wheel coverage is tracked on the implementation PR. [PR and CI](https://github.com/eddiethedean/licanius/pull/39)

The sdist SHA-256 was `105e518019c09e9ee904cf6e4f32d312076d0a8e9f0291d9ebb4820294cf6cf7`. The rebuilt wheel SHA-256 was `ce085b68a5e504b972522fa6b94fde59f322fea886593dfa78a31fd9e91da15d`.

## Inherited workload comparison

On an Apple M4 Pro Mac mini with macOS 26.7.3, CPython 3.11.14 and PyArrow 23.0.1, the runner recorded 228 fresh timing processes and 40 separate first-call RSS processes. Each timed configuration used three fresh processes, two warmups and five timed samples per process. The runner checked every timed result against the fixture oracle outside timing. The short Arrow calls were grouped 64 at a time. [Raw evidence](phase-0.5-candidate-macos-arm64.json.gz) · [Reproduction](../../benchmarks/README.md#phase-05-variable-width-scalars)

The paired change is the median of within-round latency ratios. It can differ from the ratio of the two displayed medians. None of the ten inherited workloads exceeded the policy's 15% investigation threshold on this host.

| Prepared workload | Published 0.4.0 (ms) | Candidate (ms) | Paired change |
|---|---:|---:|---:|
| Empty Arrow | 0.0047 | 0.0046 | −3.48% |
| 10K valid Arrow rows | 0.0106 | 0.0107 | +1.14% |
| 5M valid Arrow rows | 1.844 | 1.853 | +0.88% |
| 1M dense-invalid Arrow rows, cap 100 | 0.391 | 0.380 | −2.95% |
| 1M dense-invalid Arrow rows, cap 100K | 27.323 | 27.481 | −0.17% |
| 5M dictionary rows | 1.170 | 1.180 | +0.93% |
| 20M run-end rows, mixed failures | 0.0302 | 0.0302 | −1.43% |
| 100K strict Python records | 4.775 | 5.286 | +9.37% |
| 100K coercibility checks | 8.672 | 9.055 | +6.17% |
| 100K normalized Python records | 15.593 | 15.662 | +0.44% |

## Variable-width throughput and memory

These two-field Arrow workloads check Unicode length, a literal, and binary length, with a 1% injected invalid row rate, cap 100, one requested worker, and summaries enabled. Each invalid row fails both fields. All nine configurations reserved **56,504 bytes** of managed call workspace. RSS was sampled externally at 0.5 ms intervals and includes prepared input and process allocations. The reported baseline and peak are observations from one first-call process per workload.

| Prepared rows | Text distribution | Median ms | M rows/s | Payload MB/s | Producer buffers (MB) | RSS baseline → peak (MiB) |
|---:|---|---:|---:|---:|---:|---:|
| 100K | Short ASCII | 3.057 | 32.71 | 716 | 3.02 | 77.62 → 79.00 |
| 100K | Mixed Unicode | 13.370 | 7.48 | 1,177 | 16.57 | 103.53 → 104.94 |
| 100K | Skewed lengths | 10.482 | 9.54 | 1,236 | 13.78 | 87.03 → 88.16 |
| 1M | Short ASCII | 29.629 | 33.75 | 739 | 30.15 | 129.22 → 130.77 |
| 1M | Mixed Unicode | 130.772 | 7.65 | 1,204 | 165.66 | 246.31 → 247.50 |
| 1M | Skewed lengths | 105.868 | 9.45 | 1,226 | 138.02 | 218.50 → 220.06 |
| 5M | Short ASCII | 148.711 | 33.62 | 736 | 150.75 | 299.61 → 300.97 |
| 5M | Mixed Unicode | 658.981 | 7.59 | 1,194 | 828.30 | 945.75 → 947.28 |
| 5M | Skewed lengths | 520.529 | 9.61 | 1,247 | 690.12 | 803.91 → 805.31 |

PyArrow compute took 11.641 ms and 113.555 ms on the 100K and 1M mixed Unicode workloads. That comparator constructs vector masks, exact counts and the same ordered prefix. The raw results also include the large-cap, 64-bit-offset, chunked, search/full regex and membership cases.

The cold compile workload prepares a regex and a set of allowed values. The worker pauses after compilation so that sampled RSS excludes row verification. Short-lived allocations can fall between samples. Python normalized output containers are recorded separately from managed workspace in the output case.

| Allowed values | Median compile time (ms) | Retained rules (bytes) | RSS baseline → peak (MiB) |
|---:|---:|---:|---:|
| 2 | 0.040 | 1,411 | 34.16 → 34.52 |
| 32 | 0.051 | 2,641 | 34.00 → 34.34 |
| 1,024 | 0.312 | 43,313 | 34.00 → 34.38 |
| 4,096 | 1.136 | 169,265 | 34.28 → 34.73 |
