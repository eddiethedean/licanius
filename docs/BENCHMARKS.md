# Benchmark results

Licanius is designed to validate existing data quickly with predictable managed native workspace. These measured results are specific to the 0.2.0 benchmark build, workloads and reporting contracts, not a claim about every competitor or dataset. The later correctness-hardening revision has a separate [paired regression check](releases/0.2.0-review-followup.json); the charts below retain the original measured values.

[Open the interactive benchmark explorer →](benchmark-graphics/phase-0.2.0-lines-explorer.html){ .md-button .md-button--primary }

Hover, tap, or use the keyboard to compare exact measured values by size. The tables below contain the same measurements.

## Measurement context

All results below come from the same local, release-profile 0.2.0 pre-publication benchmark run against the actual 0.1.0 wheel downloaded from PyPI: Apple M4 Pro Mac mini, 24 GiB RAM, macOS 26.7.3, CPython 3.11.14, one configured worker. Timings are medians of three fresh process medians, with two warmups and five calls each. Input creation and schema compilation are outside the timer. Each RSS figure is a separate first-call sample with external 0.5 ms polling. An independent [Linux VM run](releases/0.2.0-linux-peer-matrix.json) also measured the tested manylinux wheel; the figures below are specifically from the Mac.

The static charts connect measured row counts only, using clearly labeled logarithmic axes where the ranges differ substantially. For mouse-hover comparisons and exact values by size, [open the interactive benchmark explorer](benchmark-graphics/phase-0.2.0-lines-explorer.html). The static graphics and numerical tables are readable without JavaScript; the project README highlights the Arrow speed and memory results.

## Arrow runtime

| Prepared Arrow workload | Licanius 0.1 | Licanius 0.2.0 build | PyArrow compute | Polars expressions |
|---|---:|---:|---:|---:|
| 100K valid rows | 1.082 ms | **0.051 ms** | 0.412 ms | 0.715 ms |
| 1M valid rows | 11.060 ms | **0.353 ms** | 3.873 ms | 2.618 ms |
| 1M invalid rows (3M failed cells) | 12.176 ms | **0.377 ms** | 4.042 ms | 2.633 ms |
| 5M valid rows | 55.659 ms | **1.814 ms** | 37.652 ms | 22.544 ms |

![Arrow validation runtime across measured row counts](benchmark-graphics/phase-0.2.0-lines-arrow-runtime.png)

## Managed Arrow workspace and sampled RSS

![Line graphs of managed Arrow workspace and separately sampled process RSS from 100K to 5M rows](benchmark-graphics/phase-0.2.0-lines-arrow-memory.png)

Licanius used exactly **56,224 bytes** of managed native workspace for the fixed three-column schema at 100K, 1M, and 5M rows with `max_errors=100`. The separate 5M-row RSS increases were **2.094 MiB** for Licanius 0.2.0, 1.797 MiB for 0.1.0, 43.812 MiB for PyArrow, and 44.859 MiB for Polars. The expression baselines allocate temporary results; these single process samples vary and cannot establish allocation counts or a global memory limit.

## Python rows

![Line graphs of strict validation time and sampled RSS from 100K to 500K Python records](benchmark-graphics/phase-0.2.0-lines-python-rows.png)

| Valid Python records | 100K runtime | 100K RSS increase | 500K runtime | 500K RSS increase |
|---|---:|---:|---:|---:|
| Licanius: bounded report | **4.749 ms** | 0.469 MiB | **23.942 ms** | 0.484 MiB |
| Pydantic: per-row model discard | 66.908 ms | 0.297 MiB | 330.336 ms | 0.547 MiB |
| Pydantic: retained model list | 86.464 ms | 48.500 MiB | 605.178 ms | 246.797 MiB |
| msgspec: per-row Struct discard | 17.069 ms | 0.234 MiB | 84.391 ms | 0.266 MiB |
| msgspec: retained Struct list | 5.102 ms | 6.906 MiB | 25.913 ms | 34.359 MiB |

Returned representations differ. Licanius checks the existing records; the peer methods construct models or Structs. Per-row discard checks acceptance but does not recreate Licanius's complete invalid-error reporting; its sampled RSS can be lower than the bounded report path. Retained model lists incur substantially more process memory on these inputs.

## Optional coercion

![Coercion runtime line graphs from 100K to 500K rows at 0%, 10%, and 100% string conversion](benchmark-graphics/phase-0.2.0-lines-coercion-runtime.png)

| Rows / converted | Licanius report | Licanius dict output | Pydantic discard | Pydantic model list | msgspec discard | msgspec Struct list |
|---|---:|---:|---:|---:|---:|---:|
| 100K / 0% | 5.165 ms | 5.865 ms | 67.633 ms | 79.217 ms | 16.620 ms | 5.261 ms |
| 100K / 10% | 5.828 ms | 7.092 ms | 66.611 ms | 80.020 ms | 16.870 ms | 5.603 ms |
| 100K / 100% | 9.061 ms | 16.178 ms | 72.204 ms | 86.575 ms | 19.974 ms | 8.591 ms |
| 500K / 0% | 26.108 ms | 29.693 ms | 341.019 ms | 606.317 ms | 83.785 ms | 26.044 ms |
| 500K / 10% | 28.995 ms | 36.015 ms | 340.446 ms | 605.917 ms | 87.544 ms | 28.096 ms |
| 500K / 100% | 45.998 ms | 82.164 ms | 353.247 ms | 655.892 ms | 99.724 ms | 43.949 ms |

![Sampled RSS line graphs from 100K to 500K rows for report-only coercion and retained normalized output](benchmark-graphics/phase-0.2.0-lines-coercion-memory.png)

The measured 0.2.0 build reserved 32,364 managed bytes for report-only coercion and 32,428 bytes for output staging, regardless of conversion rate. Retained normalized dictionaries allocate additional Python memory. msgspec remains faster at producing retained Structs on the measured coercion workloads; the outputs and diagnostic duties differ.

**Reproduce these results:** [raw peer data](releases/0.2.0-local-preflight.json) (186 timing process runs, 58 RSS samples) · [staged optimization results](releases/phase-0.2-gap-followup.json) · [methodology and artifact hashes](PERFORMANCE.md) · [benchmark runner](../benchmarks/run_phase_02.py).

## Evidence and reproduction

- [Performance methodology and comparison limitations](PERFORMANCE.md)
- [0.2.0 release evidence](releases/0.2.0.md)
- [Benchmark reproduction commands](../benchmarks/README.md)

Managed workspace is not total process RAM. Peer output representations and invalid-error reporting differ; see the methodology before interpreting ratios.
