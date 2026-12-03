# Licanius phase 0.4 candidate evidence

The candidate adds strict validation of borrowed CPU Arrow dictionary and run-end-encoded (REE) columns and a call-wide detail buffer for large Arrow reports. The implementation and evidence are under review in [PR #31](https://github.com/eddiethedean/licanius/pull/31). The [phase plan](../phases/0.4.md) defines the release gates.

## Installed artifacts

On macOS ARM64, the installed release-profile wheel passed 554 Python tests. The Windows ARM64 row-test selection passed 101 tests locally with PyArrow unavailable. The wheel rebuilt from the source distribution passed all 119 phase 0.4 tests. Rust formatting, Clippy, 26 unit tests, the Rust doctest and the strict MkDocs build passed. The Arrow tests cover both ingestion protocols, buffer identity, release counts, logical nulls and slices, malformed storage, budget boundaries, and compatibility diagnostics for readable unsupported types. [Implementation CI](https://github.com/eddiethedean/licanius/actions/runs/47151369998)

The measured source tree is `3719e51dcedb4685b0065329a68c2e2b1096e0a0`. The candidate uses the current package version metadata for this PR. [Measured implementation commit](https://github.com/eddiethedean/licanius/commit/04b87bd26672afe76c5c659e2a835fe5bffc6101)

| macOS ARM64 artifact | SHA-256 |
|---|---|
| Published 0.3.0 ABI3 wheel | `0efe9daeb0524bdaf23f92d4046de5931b6aebf495097ca24037376b6bf8bbe9` |
| Candidate ABI3 wheel | `08df8cc305e3cb0d3c95c04d2cdbb820e6e8ee7f141dac6aaa24f7970436a052` |
| Candidate ABI3 wheel with dictionary cache disabled | `12ce605bf7d292a73a036ca10fed8798a8e8c1a4834ddce9a48173f0b7f089f5` |
| Candidate source distribution | `d126f7a3d7caa248528e600deace31343cbb932121313debddf45d058cdcc38f` |
| ABI3 wheel rebuilt from the candidate source distribution | `ad886ccc9ee947f81de5f5b3f9180b3b22a6846b9faecd90ba44516ca9ceb96b` |

## Encoded layout measurements

The Apple M4 Pro run used CPython 3.11.14, PyArrow 23.0.1, CFFI 2.0.0 for the export control, and the locked Rust 1.96 toolchain. The matrix retained 624 fresh-process runs, each with two warmups and five timed samples. The 10K-row controls group 64 calls per sample and other samples contain one call. The runner verified every timed result after stopping the timer. The following times are medians of process medians with one requested worker, summaries enabled, and cap 100. [Raw macOS results (gzip)](phase-0.4-macos-arm64.json.gz) · [Reproduction commands](../../benchmarks/README.md#phase-04-encoded-arrow-and-report-quotas)

![Paired encoded and flat Arrow timings and producer buffer sizes on macOS ARM64](../benchmark-graphics/phase-0.4-candidate-arrow.svg)

| Workload | Encoded median | Flat median | Encoded / flat producer buffers |
|---|---:|---:|---:|
| 20M REE rows, 1K valid runs | 0.016 ms | 7.366 ms | 12,000 / 160,000,000 B |
| 20M REE rows, 1K runs with mixed failures | 0.041 ms | 66.766 ms | 12,125 / 162,500,000 B |
| 5M valid dictionary rows | 10.181 ms | 1.826 ms | 10,000,256 / 40,000,000 B |
| 5M dictionary rows with sparse failures | 13.946 ms | 17.343 ms | 10,625,260 / 40,625,000 B |

The REE predicate operates on physical runs and weights each result by its clipped logical length. With one million supplied runs, the mixed REE case took 5.318 ms at one worker. Dictionary validation checks physical keys and looks up referenced values. On the Float64 fixtures, the encoded representation used fewer producer bytes. Prepared flat validation was faster on the valid and dense-failure dictionary cases.

The producer control timed stream setup, one `get_next` batch export and both releases, including the Python and CFFI harness. Its median was 0.004 ms for the 20M-row mixed REE batch and 0.004 ms for the 5M-row sparse dictionary batch.

| Repeated keys at cap zero | Cache enabled | Cache disabled |
|---:|---:|---:|
| 63 | 10.223 ms | 29.059 ms |
| 64 | 10.129 ms | 30.238 ms |
| 65 | 11.566 ms | 28.804 ms |

The raw results retain the collision and high-cardinality controls and their deterministic reference hit and miss counts for the single-partition count pass.

## Large report workspace

On one million all-invalid flat rows at cap 100,000, both serial wheels counted three million failing cells and returned 100,000 ordered details. The published 0.3.0 wheel reserved 55,600,304 B and took 978.976 ms. The candidate reserved 1,600,608 B and took 44.827 ms. With 100 all-invalid mixed-layout rows and a cap of one million, the candidate requested eight workers, ran 1 partition, reserved 16,014,152 B and returned 300 details. The exact-fit and one-byte-short admission tests passed.

On one million all-invalid mixed-layout rows at cap one million, the candidate reserved 16,010,912 B at eight requested workers. The shallow retained Python detail containers occupied 72,000,040 B. Median sampled RSS ran from 395.516 MiB at input readiness to 741.516 MiB at peak, including producer storage, Python report construction and prefix verification.

At the strategy boundary with four requested workers, cap 1,024 used 640,936 B and took 2.480 ms, and cap 1,025 used 22,672 B and took 2.062 ms with the shared prefix buffer. The candidate reserves the requested sample capacity before export on the large-cap route.

With three mixed-layout fields, cap 100 and summaries enabled, managed capacity stayed constant across row counts for each worker request. The raw matrix also includes flat layouts, summary-off cases and fixed-row changes in dictionary and run density.

| Requested workers | Managed capacity | 100K rows RSS | 1M rows RSS | 5M rows RSS |
|---:|---:|---:|---:|---:|
| 1 | 57,376 B | 99.500 → 101.516 MiB | 116.297 → 118.438 MiB | 188.594 → 190.562 MiB |
| 4 | 69,856 B | 99.656 → 101.391 MiB | 116.500 → 118.203 MiB | 188.953 → 190.844 MiB |
| 8 | 82,336 B | 100.422 → 102.203 MiB | 116.297 → 118.297 MiB | 189.078 → 190.859 MiB |

The RSS values are median sampled baselines and peaks in MiB.

### Sparse crossover

Each five-million-row flat fixture has three UInt64 fields and one failure in the first or last row. Both wheels returned one ordered detail at every cap. The count pass locates the first span with failures and records the failing partitions. The fill pass skips the clean fields and spans before the first possible failure. Typed probes skip longer clean spans between failures.

| Failure position | Cap | Published 0.3.0 median | Candidate median | Candidate managed capacity |
|---|---:|---:|---:|---:|
| First row | 1,024 | 1.441 ms | 1.467 ms | 569,736 B |
| First row | 1,025 | 1.481 ms | 1.447 ms | 17,008 B |
| First row | 100,000 | 1.454 ms | 1.458 ms | 1,600,608 B |
| Last row | 1,024 | 1.440 ms | 1.459 ms | 569,736 B |
| Last row | 1,025 | 1.455 ms | 1.456 ms | 17,008 B |
| Last row | 100,000 | 1.492 ms | 1.481 ms | 1,600,608 B |

## Inherited workload regression check

The same-host candidate and 0.3.0 comparisons used paired medians. The largest median increase in the full matrix was 8.1%.

| Workload and settings | Full matrix | Nine fresh pairs | Range across pairs |
|---|---:|---:|---:|
| 1,000,000 dense Arrow rows, 4 workers requested, cap 0 | -9.1% | +3.7% | -19.9% to +16.0% |
| 1,000,000 nullable Arrow rows, 4 workers requested, cap 0 | +3.9% | +3.3% | -17.3% to +33.5% |

The targeted repeats include the inherited cap-zero dense and nullable cases. [Raw regression repeats (gzip)](phase-0.4-macos-arm64-regression-repeat.json.gz)

The previous candidate's separate 10K individual-call probe measured +27.7% across nine fresh pairs for cap zero and four requested workers. The raw archive preserves that probe and its wheel hashes. The revised matrix uses calibrated samples with verification of each call.

## Release boundary

The measured comparisons apply to the installed artifacts and Apple M4 Pro host above. Cross-family performance and release approval require their own evidence. Maintainer approval, release versioning and publication follow the existing release procedure. [Release policy](../RELEASING.md)
