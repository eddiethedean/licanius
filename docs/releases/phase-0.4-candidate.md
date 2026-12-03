# Licanius phase 0.4 candidate evidence

The candidate adds strict validation of borrowed CPU Arrow dictionary and run-end-encoded (REE) columns and a call-wide detail buffer for large Arrow reports. The implementation and evidence are under review in [PR #31](https://github.com/eddiethedean/licanius/pull/31). The [phase plan](../phases/0.4.md) defines the release gates.

## Installed artifacts

On macOS ARM64, the installed release-profile wheel passed 552 Python tests. The Windows ARM64 row-test selection passed 101 tests locally with PyArrow unavailable. The wheel rebuilt from the source distribution passed all 117 phase 0.4 tests. Rust formatting, Clippy, 26 unit tests, the Rust doctest and the strict MkDocs build passed. The Arrow tests cover both ingestion protocols, buffer identity, release counts, logical nulls and slices, malformed storage, budget boundaries, and compatibility diagnostics for readable unsupported types. [Implementation CI](https://github.com/eddiethedean/licanius/actions/runs/47148570377)

The measured source tree is `6b48268f5df6ae1deb81c6ba6834bab8f1bbcce7`. The candidate uses the current package version metadata for this PR. [Measured implementation commit](https://github.com/eddiethedean/licanius/commit/d0a06b65fa01943600d3aac2466325c887e77a6f)

| macOS ARM64 artifact | SHA-256 |
|---|---|
| Published 0.3.0 ABI3 wheel | `0efe9daeb0524bdaf23f92d4046de5931b6aebf495097ca24037376b6bf8bbe9` |
| Candidate ABI3 wheel | `05e707ccca5682f6c2febbb2920e6cabd42c38277dd59323c1c6194d26f906c2` |
| Candidate ABI3 wheel with dictionary cache disabled | `7b3109d87ef986fceed0656b97ff347b9805f3d3726dc222b5ad835680b146a2` |
| Candidate source distribution | `bd18c2e3c045febec66ef9b9ddf38c05e545e86fd78b6b7d37783014edb49ace` |
| ABI3 wheel rebuilt from the candidate source distribution | `55f21ccc924f34d89087c3d7304bd02d660d999b5e64885f05d5e8a24d317e9f` |

## Encoded layout measurements

The Apple M4 Pro run used CPython 3.11.14, PyArrow 23.0.1, CFFI 2.0.0 for the export control, and the locked Rust 1.96 toolchain. The matrix retained 606 fresh-process runs, each with two warmups and five timed samples. The 10K-row controls group 64 calls per sample and other samples contain one call. The runner verified every timed result after stopping the timer. The following times are medians of process medians with one requested worker, summaries enabled, and cap 100. [Raw macOS results (gzip)](phase-0.4-macos-arm64.json.gz) · [Reproduction commands](../../benchmarks/README.md#phase-04-encoded-arrow-and-report-quotas)

![Paired encoded and flat Arrow timings and producer buffer sizes on macOS ARM64](../benchmark-graphics/phase-0.4-candidate-arrow.svg)

| Workload | Encoded median | Flat median | Encoded / flat producer buffers |
|---|---:|---:|---:|
| 20M REE rows, 1K valid runs | 0.014 ms | 7.336 ms | 12,000 / 160,000,000 B |
| 20M REE rows, 1K runs with mixed failures | 0.041 ms | 63.358 ms | 12,125 / 162,500,000 B |
| 5M valid dictionary rows | 10.166 ms | 1.832 ms | 10,000,256 / 40,000,000 B |
| 5M dictionary rows with sparse failures | 14.171 ms | 16.533 ms | 10,625,260 / 40,625,000 B |

The REE predicate operates on physical runs and weights each result by its clipped logical length. With one million supplied runs, the mixed REE case took 5.258 ms at one worker. Dictionary validation checks physical keys and looks up referenced values. On the Float64 fixtures, the encoded representation used fewer producer bytes. Prepared flat validation was faster on the valid and dense-failure dictionary cases.

The producer control timed stream setup, one `get_next` batch export and both releases, including the Python and CFFI harness. Its median was 0.004 ms for the 20M-row mixed REE batch and 0.004 ms for the 5M-row sparse dictionary batch.

| Repeated keys at cap zero | Cache enabled | Cache disabled |
|---:|---:|---:|
| 63 | 10.212 ms | 30.925 ms |
| 64 | 10.228 ms | 30.379 ms |
| 65 | 11.622 ms | 30.653 ms |

The raw results retain the collision and high-cardinality controls and their deterministic reference hit and miss counts for the single-partition count pass.

## Large report workspace

On one million all-invalid flat rows at cap 100,000, both serial wheels counted three million failing cells and returned 100,000 ordered details. The published 0.3.0 wheel reserved 55,600,304 B and took 978.198 ms. The candidate reserved 1,600,584 B and took 44.125 ms. With 100 all-invalid mixed-layout rows and a cap of one million, the candidate requested eight workers, ran 1 partition, reserved 16,014,128 B and returned 300 details. The exact-fit and one-byte-short admission tests passed.

On one million all-invalid mixed-layout rows at cap one million, the candidate reserved 16,010,888 B at eight requested workers. The shallow retained Python detail containers occupied 72,000,040 B. Median sampled RSS ran from 395.250 MiB at input readiness to 741.156 MiB at peak, including producer storage, Python report construction and prefix verification.

At the strategy boundary with four requested workers, cap 1,024 used 640,936 B and took 2.340 ms, and cap 1,025 used 22,648 B and took 2.039 ms with the shared prefix buffer. The candidate reserves the requested sample capacity before export on the large-cap route.

With three mixed-layout fields, cap 100 and summaries enabled, managed capacity stayed constant across row counts for each worker request. The raw matrix also includes flat layouts, summary-off cases and fixed-row changes in dictionary and run density.

| Requested workers | Managed capacity | 100K rows RSS | 1M rows RSS | 5M rows RSS |
|---:|---:|---:|---:|---:|
| 1 | 57,376 B | 99.672 → 101.719 MiB | 116.297 → 118.031 MiB | 188.578 → 190.219 MiB |
| 4 | 69,856 B | 99.594 → 101.625 MiB | 116.250 → 118.266 MiB | 188.875 → 190.516 MiB |
| 8 | 82,336 B | 99.656 → 101.672 MiB | 116.344 → 118.078 MiB | 188.969 → 190.797 MiB |

The RSS values are median sampled baselines and peaks in MiB.

### Sparse crossover

The five-million-row flat fixture has three UInt64 fields and one failure in the first row. Both wheels returned that one ordered detail at each cap. The count pass now records which fields failed in each partition, so report fill skips the two clean fields.

| Cap | Published 0.3.0 median | Candidate median | Candidate managed capacity |
|---:|---:|---:|---:|
| 1,024 | 1.483 ms | 1.458 ms | 569,736 B |
| 1,025 | 1.438 ms | 1.439 ms | 16,984 B |
| 100,000 | 1.441 ms | 1.455 ms | 1,600,584 B |

## Inherited workload regression check

The same-host candidate and 0.3.0 comparisons used paired medians. The largest median increase in the full matrix was 16.4%.

| Workload and settings | Full matrix | Nine fresh pairs | Range across pairs |
|---|---:|---:|---:|
| 1,000,000 dense Arrow rows, 4 workers requested, cap 0 | -0.3% | +3.1% | -29.0% to +42.6% |
| 1,000,000 dense Arrow rows, 4 workers requested, cap 100, summaries enabled | +16.4% | -5.5% | -29.5% to +23.6% |
| 1,000,000 nullable Arrow rows, 4 workers requested, cap 0 | +0.2% | +6.3% | -9.4% to +32.3% |

The targeted repeats include the inherited cap-zero dense and nullable cases. [Raw regression repeats (gzip)](phase-0.4-macos-arm64-regression-repeat.json.gz)

The previous candidate's separate 10K individual-call probe measured +27.7% across nine fresh pairs for cap zero and four requested workers. The raw archive preserves that probe and its wheel hashes. The revised matrix uses calibrated samples with verification of each call.

## Release boundary

The measured comparisons apply to the installed artifacts and Apple M4 Pro host above. Cross-family performance and release approval require their own evidence. Maintainer approval, release versioning and publication follow the existing release procedure. [Release policy](../RELEASING.md)
