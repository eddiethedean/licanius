# Phase 0.5 candidate verification

The candidate adds flat UTF-8 and binary storage, strict text and bytes on Python record paths, and compiled scalar constraints. The release procedure still requires maintainer approval of the exact 0.5.0 artifacts. [Scope and acceptance gates](../phases/0.5.md)

## Artifacts and local checks

The measured wheel was built from commit `273c9ee9d4b9c4bb3319bdb5da2da8a5a50f84ed` and carries development metadata `0.4.0`. The comparison used the published 0.4.0 wheel verified against the distribution manifest. [Measured source](https://github.com/eddiethedean/licanius/commit/273c9ee9d4b9c4bb3319bdb5da2da8a5a50f84ed) · [Published manifest](0.4.0-release-manifest.json)

| macOS ARM64 ABI3 wheel | SHA-256 |
|---|---|
| Phase 0.5 candidate | `8fc93f0adb5f0791327a1ccfc865c20858717e25ee13da9defe52d9508c91622` |
| Published 0.4.0 | `ff702fa00de1ccace075f02ca01e033ea3a30e477780cef618afde84f46cb17f` |

The installed release-profile wheel passed 746 Python tests. Targeted cases cover both Arrow protocols, exactly-once release, safely allocated malformed layouts, independent row and Arrow oracles, checked workspace admission, and ordered prefixes with multiple active partitions on both sides of the large-cap threshold. Rust passed 29 unit tests and one doctest, plus formatting and Clippy. The strict MkDocs build and Cargo package dry run passed. A wheel rebuilt in a clean environment from the candidate sdist passed all 126 phase tests. Cross-platform installed-wheel coverage is tracked on the implementation PR. [PR and CI](https://github.com/eddiethedean/licanius/pull/39)

The sdist SHA-256 was `636f925c6c5cb2d85424a81e1f1e8ca14df6f787f9c86b5a880d982e93d57f48`. The rebuilt wheel SHA-256 was `10dbec3a51509eedffa30ea843cf2c3149d09cf1c76f0f69f4da82f9aedb68a6`.

## Inherited workload comparison

On an Apple M4 Pro Mac mini with macOS 26.7.3, CPython 3.11.14 and PyArrow 23.0.1, the runner recorded 228 fresh timing processes and 40 separate first-call RSS processes. Each timed configuration used three fresh processes, two warmups and five timed samples per process. The runner checked every timed result against the fixture oracle outside timing. The short Arrow calls were grouped 64 at a time. [Raw evidence](phase-0.5-candidate-macos-arm64.json.gz) · [Reproduction](../../benchmarks/README.md#phase-05-variable-width-scalars)

The paired change is the median of within-round latency ratios. It can differ from the ratio of the two displayed medians. None of the ten inherited workloads exceeded the policy's 15% investigation threshold on this host.

| Prepared workload | Published 0.4.0 (ms) | Candidate (ms) | Paired change |
|---|---:|---:|---:|
| Empty Arrow | 0.0042 | 0.0045 | +8.01% |
| 10K valid Arrow rows | 0.0099 | 0.0099 | −0.42% |
| 5M valid Arrow rows | 1.768 | 1.749 | +0.14% |
| 1M dense-invalid Arrow rows, cap 100 | 0.366 | 0.367 | −0.09% |
| 1M dense-invalid Arrow rows, cap 100K | 25.664 | 26.204 | +1.34% |
| 5M dictionary rows | 1.129 | 1.130 | +0.06% |
| 20M run-end rows, mixed failures | 0.0302 | 0.0303 | −3.83% |
| 100K strict Python records | 4.628 | 5.004 | +8.37% |
| 100K coercibility checks | 8.231 | 8.215 | −0.08% |
| 100K normalized Python records | 14.716 | 14.565 | −1.74% |

## Variable-width throughput and memory

These two-field Arrow workloads check Unicode length, a literal, and binary length, with a 1% injected invalid row rate, cap 100, one requested worker, and summaries enabled. Each invalid row fails both fields. All nine configurations reserved **56,504 bytes** of managed call workspace. RSS was sampled externally at 0.5 ms intervals and includes prepared input and process allocations. The reported baseline and peak are observations from one first-call process per workload.

| Prepared rows | Text distribution | Median ms | M rows/s | Payload MB/s | Producer buffers (MB) | RSS baseline → peak (MiB) |
|---:|---|---:|---:|---:|---:|---:|
| 100K | Short ASCII | 2.677 | 37.36 | 818 | 3.02 | 77.69 → 79.02 |
| 100K | Mixed Unicode | 12.528 | 7.98 | 1,257 | 16.57 | 103.73 → 104.97 |
| 100K | Skewed lengths | 9.790 | 10.21 | 1,323 | 13.78 | 87.27 → 88.77 |
| 1M | Short ASCII | 26.928 | 37.14 | 813 | 30.15 | 127.22 → 128.11 |
| 1M | Mixed Unicode | 128.057 | 7.81 | 1,229 | 165.66 | 246.36 → 247.72 |
| 1M | Skewed lengths | 99.231 | 10.08 | 1,308 | 138.02 | 218.33 → 219.70 |
| 5M | Short ASCII | 134.565 | 37.16 | 814 | 150.75 | 299.77 → 300.95 |
| 5M | Mixed Unicode | 640.675 | 7.80 | 1,229 | 828.30 | 945.78 → 948.16 |
| 5M | Skewed lengths | 487.693 | 10.25 | 1,330 | 690.12 | 803.73 → 805.62 |

PyArrow compute took 10.965 ms and 108.441 ms on the 100K and 1M mixed Unicode workloads. That comparator constructs vector masks, exact counts and the same ordered prefix. The raw results also include the large-cap, 64-bit-offset, chunked, search/full regex and membership cases.

The cold compile workload prepares a regex and a set of 2, 32, 1,024 or 4,096 values. Median compile times were 0.040, 0.051, 0.301 and 1.048 ms, with 1,411, 2,641, 43,313 and 169,265 bytes of retained rule storage respectively. The raw compile-only RSS processes show sampled transients. Short-lived allocations can fall between samples. Python normalized output containers are recorded separately from managed workspace in the output case.
