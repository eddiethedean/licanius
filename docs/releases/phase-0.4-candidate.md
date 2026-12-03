# Licanius phase 0.4 candidate evidence

The candidate adds strict validation of borrowed CPU Arrow dictionary and run-end-encoded (REE) columns and a call-wide detail buffer for large Arrow reports. The implementation and evidence are under review in [PR #31](https://github.com/eddiethedean/licanius/pull/31). The [phase plan](../phases/0.4.md) defines the release gates.

## Installed artifacts

On macOS ARM64, the installed release-profile wheel passed 548 Python tests. The Windows ARM64 row-test selection passed 101 tests locally with PyArrow unavailable. The wheel rebuilt from the source distribution passed all 113 phase 0.4 tests. Rust formatting, Clippy, 25 unit tests, the Rust doctest and the strict MkDocs build passed. The Arrow tests cover both ingestion protocols, buffer identity, release counts, logical nulls and slices, malformed storage, budget boundaries, and compatibility diagnostics for readable unsupported types. [Implementation CI](https://github.com/eddiethedean/licanius/actions/runs/47144490272)

The measured source tree is `c5088afdcdb7598c4a058f6f6ce8b090883e12c0`. The candidate uses the current package version metadata for this PR. [Measured implementation commit](https://github.com/eddiethedean/licanius/commit/2313de79027a983efb369b19815652890c56d46a)

| macOS ARM64 artifact | SHA-256 |
|---|---|
| Published 0.3.0 ABI3 wheel | `0efe9daeb0524bdaf23f92d4046de5931b6aebf495097ca24037376b6bf8bbe9` |
| Candidate ABI3 wheel | `f8a05cf6b1029a14b01f7f95eb61d9e3eca65315f5cabd431c92f5f181ffddfb` |
| Candidate ABI3 wheel with dictionary cache disabled | `6d3d5a12bb080354bea8900afe10e16ad4b4ef4db836bcbe2e2beeb148371002` |
| Candidate source distribution | `9ea3b4f3f23e3b9e133a3a4274ab6f0571724996ea23cdb8aa8a3d1f46e370f2` |
| ABI3 wheel rebuilt from the candidate source distribution | `3f951c04ab558c895cdb1f96631588028aabec480d6894b30c8a148007fd01df` |

## Encoded layout measurements

The Apple M4 Pro run used CPython 3.11.14, PyArrow 23.0.1, CFFI 2.0.0 for the export control, and the locked Rust 1.96 toolchain. The matrix retained 588 fresh-process runs, each with two warmups and five timed samples. The 10K-row controls group 64 calls per sample. All other samples time one call. The runner verifies every result after timing. The 18 revised 10K-row runs use the same wheel files as the original matrix. The following times are medians of process medians with one requested worker, summaries enabled, and cap 100. [Raw macOS results (gzip)](phase-0.4-macos-arm64.json.gz) · [Reproduction commands](../../benchmarks/README.md#phase-04-encoded-arrow-and-report-quotas)

![Paired encoded and flat Arrow timings and producer buffer sizes on macOS ARM64](../benchmark-graphics/phase-0.4-candidate-arrow.svg)

| Workload | Encoded median | Flat median | Encoded / flat producer buffers |
|---|---:|---:|---:|
| 20M REE rows, 1K valid runs | 0.013 ms | 7.132 ms | 12,000 / 160,000,000 B |
| 20M REE rows, 1K runs with mixed failures | 0.046 ms | 63.084 ms | 12,125 / 162,500,000 B |
| 5M valid dictionary rows | 10.215 ms | 1.797 ms | 10,000,256 / 40,000,000 B |
| 5M dictionary rows with sparse failures | 14.570 ms | 16.655 ms | 10,625,260 / 40,625,000 B |

The REE predicate operates on physical runs and weights each result by its clipped logical length. With one million supplied runs, the mixed REE case took 5.266 ms at one worker. Dictionary validation checks physical keys and looks up referenced values. On the Float64 fixtures, the encoded representation used fewer producer bytes. Prepared flat validation was faster on the valid and dense-failure dictionary cases.

The producer control timed stream setup, one `get_next` batch export and both releases, including the Python and CFFI harness. Its median was 0.004 ms for the 20M-row mixed REE batch and 0.004 ms for the 5M-row sparse dictionary batch.

| Repeated keys at cap zero | Cache enabled | Cache disabled |
|---:|---:|---:|
| 63 | 10.994 ms | 29.888 ms |
| 64 | 10.322 ms | 29.254 ms |
| 65 | 12.200 ms | 29.911 ms |

The raw results retain the collision and high-cardinality controls and their deterministic reference hit and miss counts for the single-partition count pass.

## Large report workspace

On one million all-invalid flat rows at cap 100,000, both serial wheels counted three million failing cells and returned 100,000 ordered details. The published 0.3.0 wheel reserved 55,600,304 B and took 963.432 ms. The candidate reserved 1,600,560 B and took 44.678 ms. With 100 all-invalid mixed-layout rows and a cap of one million, the candidate requested eight workers, ran 1 partition, reserved 16,014,104 B and returned 300 details. The exact-fit and one-byte-short admission tests passed.

On one million all-invalid mixed-layout rows at cap one million, the candidate reserved 16,010,864 B at eight requested workers. The shallow retained Python detail containers occupied 72,000,040 B. Median sampled RSS ran from 395.375 MiB at input readiness to 741.266 MiB at peak, including producer storage, Python report construction and prefix verification.

At the strategy boundary with four requested workers, cap 1,024 used 640,936 B and took 2.427 ms, and cap 1,025 used 22,624 B and took 2.146 ms with the shared prefix buffer. The candidate reserves the requested sample capacity before export on the large-cap route.

With three mixed-layout fields, cap 100 and summaries enabled, managed capacity stayed constant across row counts for each worker request. The raw matrix also includes flat layouts, summary-off cases and fixed-row changes in dictionary and run density.

| Requested workers | Managed capacity | 100K rows RSS | 1M rows RSS | 5M rows RSS |
|---:|---:|---:|---:|---:|
| 1 | 57,376 B | 99.719 → 101.594 MiB | 116.391 → 118.281 MiB | 188.688 → 190.734 MiB |
| 4 | 69,856 B | 99.578 → 101.641 MiB | 116.250 → 118.297 MiB | 188.906 → 190.750 MiB |
| 8 | 82,336 B | 99.609 → 101.641 MiB | 116.297 → 118.391 MiB | 188.891 → 190.922 MiB |

The RSS values are median sampled baselines and peaks in MiB.

## Inherited workload regression check

The same-host candidate and 0.3.0 comparisons used paired medians. The largest median increase in the full matrix was 9.1%.

| Workload and settings | Full matrix | Nine fresh pairs | Range across pairs |
|---|---:|---:|---:|
| 1,000,000 dense Arrow rows, 4 workers requested, cap 0 | +0.9% | +5.7% | -21.9% to +22.6% |
| 1,000,000 nullable Arrow rows, 4 workers requested, cap 0 | +4.9% | -19.9% | -27.6% to +4.2% |

The targeted repeats follow the inherited cap-zero dense and nullable cases. [Raw regression repeats (gzip)](phase-0.4-macos-arm64-regression-repeat.json.gz)

The revised 10K-row valid case at cap zero and four requested workers showed a +1.4% paired median latency change with 64 calls per sample. An individual-call probe of that setting measured +20.1% across three fresh pairs and +27.7% across nine fresh pairs. In the nine-pair probe, the median of the fifth sample was 12.25 µs for the candidate and 12.08 µs for 0.3.0. The raw archive includes the individual-call samples and the revision of the runner used for the calibrated rerun. [Benchmark runner revision](https://github.com/eddiethedean/licanius/commit/325d75753c17cd914998ae4d3dee52d330a8d9dc)

## Release boundary

The measured comparisons apply to the installed artifacts and Apple M4 Pro host above. Cross-family performance and release approval require their own evidence. Maintainer approval, release versioning and publication follow the existing release procedure. [Release policy](../RELEASING.md)
