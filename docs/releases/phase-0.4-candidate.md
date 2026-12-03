# Licanius phase 0.4 candidate evidence

The candidate adds strict validation of borrowed CPU Arrow dictionary and run-end-encoded (REE) columns and a call-wide detail buffer for large Arrow reports. The implementation and evidence are under review in [PR #31](https://github.com/eddiethedean/licanius/pull/31). The [phase plan](../phases/0.4.md) defines the release gates.

## Installed artifacts

On macOS ARM64, the installed release-profile wheel passed 539 Python tests. The wheel rebuilt from the source distribution passed all 104 phase 0.4 integration tests. Rust formatting, Clippy, 25 unit tests, the Rust doctest and the strict MkDocs build passed. The Arrow tests cover both data protocols, buffer identity at import, release counts, logical nulls and slices, malformed storage, and large-cap budget boundaries. The first implementation commit passed all 18 required GitHub CI jobs. [CI run](https://github.com/eddiethedean/licanius/actions/runs/47137690334)

The measured source tree is `357132d422ec0d3b03569b7fd88d4c0ebd73fce6`. The candidate uses the current package version metadata for this PR. The checksums identify the exact files. [Measured implementation commit](https://github.com/eddiethedean/licanius/commit/55e2b3148fdeef345f4a3b04b9294c88084c3ae9)

| macOS ARM64 artifact | SHA-256 |
|---|---|
| Published 0.3.0 ABI3 wheel | `0efe9daeb0524bdaf23f92d4046de5931b6aebf495097ca24037376b6bf8bbe9` |
| Candidate ABI3 wheel | `7edf4a3d3442f49eb0c7d97752bf2af5a9d0889133f9b2b0d929d55e180205bf` |
| Candidate ABI3 wheel with dictionary cache disabled | `e1fe08da278a461df144373bb0a4480f7dcdbb066c716dc354f2212d27c876ab` |
| Candidate source distribution | `4ac9a29500b50c590a7b77e5ddd8bdf5ebad9890d172d526c67be8662de7907c` |
| ABI3 wheel rebuilt from the candidate source distribution | `ae9096a42e2e1bbdbc24fa9a9215095874d63232638c17f1f28c72866303f6bc` |

## Encoded layout measurements

The Apple M4 Pro run used CPython 3.11.14, PyArrow 23.0.1 and the locked Rust 1.96 toolchain. The matrix retained 492 fresh-process runs. Each uses two warmups and five timed public calls with independently verified exact counts and ordered prefixes. The following times are medians of process medians with one requested worker, summaries enabled, and cap 100. The physical bytes count producer buffers. [Raw macOS results (gzip)](phase-0.4-macos-arm64.json.gz) · [Reproduction commands](../../benchmarks/README.md#phase-04-encoded-arrow-and-report-quotas)

![Paired encoded and flat Arrow timings and producer buffer sizes on macOS ARM64](../benchmark-graphics/phase-0.4-candidate-arrow.svg)

| Workload | Encoded median | Flat median | Encoded / flat producer buffers |
|---|---:|---:|---:|
| 20M REE rows, 1K valid runs | 0.013 ms | 7.363 ms | 12,000 / 160,000,000 B |
| 20M REE rows, 1K runs with mixed failures | 0.042 ms | 63.200 ms | 12,125 / 162,500,000 B |
| 5M valid dictionary rows | 10.296 ms | 1.777 ms | 10,000,256 / 40,000,000 B |
| 5M dictionary rows with sparse failures | 12.888 ms | 15.387 ms | 10,625,260 / 40,625,000 B |

The REE predicate runs at physical run granularity and weights each result by its clipped logical length. With one million supplied runs, the mixed REE case took 5.256 ms at one worker. Dictionary validation checks the physical keys and looks up referenced values. On the Float64 fixtures, the encoded representation used fewer producer bytes, and the flat representation completed the valid and dense-failure cases sooner. The raw matrix preserves requested and effective workers, chunked, sliced and high-cardinality cases, and separate producer-export measurements.

At cap zero with 63, 64 and 65 distinct repeated keys, the cache-enabled medians were 10.515, 10.165 and 11.621 ms. The cache-disabled medians were 31.294, 29.214 and 31.043 ms. Adversarial collisions and high cardinality were close to the uncached controls. This evidence supports the 64-slot bound and retaining the checked fallback on collisions. The raw results retain the deterministic reference hit and miss counts for the single-partition count pass.

## Large report workspace

On one million all-invalid flat rows at cap 100,000, both serial wheels returned 100,000 ordered details and counted three million failing cells. The published 0.3.0 wheel reserved 55,600,304 B and took 978.215 ms. The candidate reserved 1,600,560 B and took 44.160 ms. On 100 all-invalid mixed-layout rows, the candidate requested eight workers, ran one partition and reserved 16,014,104 B at cap one million. It returned 300 details. The exact-fit and one-byte-short pre-export tests passed.

On one million all-invalid mixed-layout rows at cap one million, the candidate reserved 16,010,864 B at eight requested workers. The shallow retained Python detail containers occupied 72,000,040 B. Median sampled RSS ran from 395.156 MiB at input readiness to 741.188 MiB at peak, including producer storage, Python report construction and the benchmark's prefix verification. The raw evidence records actual worker counts and RSS samples separately from native capacity.

At the strategy boundary for the same mixed layout with four requested workers, cap 1,024 used 640,936 B of managed workspace and took 2.305 ms. Cap 1,025 used 22,624 B and took 2.033 ms with the shared prefix buffer. The candidate still reserves the requested sample capacity before export on the large-cap route.

With three fields, cap 100, summaries enabled and eight requested workers, the mixed-layout managed reservation was 82,336 B at each measured row count.

| Rows | Median sampled RSS baseline → peak |
|---|---:|
| 100K | 99.453 → 101.516 MiB |
| 1M | 116.141 → 118.188 MiB |
| 5M | 188.750 → 190.656 MiB |

## Inherited workload regression check

The full matrix compared the candidate to the published 0.3.0 wheel on the same machine. Most paired medians were within the regression threshold. The 1M nullable flat case with four requested workers and cap zero initially measured a 21.2% latency increase, with individual paired changes of −15.2%, +23.7%, and +21.2%. Nine fresh paired repeats gave a median change of −2.8% with a −22.6% to +28.8% spread. The cap-zero dense case moved from +10.9% in the full matrix to −4.5% in the targeted repeat. The retained data show the observed variability in these short workloads. [Raw regression repeats (gzip)](phase-0.4-macos-arm64-regression-repeat.json.gz)

## Release boundary

The measured comparisons apply to the installed artifacts and Apple M4 Pro host above. Cross-family performance and release approval require their own evidence. Maintainer approval, release versioning and publication follow the existing release procedure. [Release policy](../RELEASING.md)
