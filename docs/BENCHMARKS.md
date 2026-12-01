# Benchmark results

Licanius is designed to validate existing data quickly with predictable managed native workspace. These measured results are specific to the 0.2.0 benchmark build, workloads and reporting contracts, not a claim about every competitor or dataset. The charts below use the fresh hardened-candidate peer matrix; the earlier [paired regression check](releases/0.2.0-review-followup.json) and [original peer data](releases/0.2.0-local-preflight.json) remain available.

[Open the interactive benchmark explorer →](benchmark-graphics/phase-0.2.0-branded-lines-explorer.html){ .md-button .md-button--primary }

Hover, tap, or use the keyboard to compare exact measured values by size. Highlight individual implementation families, expand the numerical tables, or download each chart’s exact data as CSV. The tables below contain the same measurements.

## Measurement context

All results below come from the same local, hardened release-profile 0.2.0 pre-publication benchmark run against the actual 0.1.0 wheel downloaded from PyPI: Apple M4 Pro Mac mini, 24 GiB RAM, macOS 26.7.3, CPython 3.11.14, one configured worker. Timings are medians of three fresh process medians, with two warmups and five calls each. Input creation and schema compilation are outside the timer. Each RSS figure is a separate first-call sample with external 0.5 ms polling. An earlier independent [Linux VM run](releases/0.2.0-linux-peer-matrix.json) also measured the pre-hardening manylinux wheel; the figures below are specifically from the Mac.

The headline facts are computed from the raw peer matrix. The static charts connect measured row counts only, using clearly labeled logarithmic axes where the ranges differ substantially. For mouse-hover comparisons and exact values by size, [open the interactive benchmark explorer](benchmark-graphics/phase-0.2.0-branded-lines-explorer.html). The static graphics and numerical tables are readable without JavaScript; the project README highlights the Arrow speed and memory results.

## Arrow runtime

![Arrow validation runtime across measured row counts](benchmark-graphics/phase-0.2.0-branded-lines-arrow-runtime.png)

| Prepared Arrow workload | Licanius 0.1 | Licanius 0.2.0 build | PyArrow compute | Polars expressions |
|---|---:|---:|---:|---:|
| 100K valid rows | 1.014 ms | **0.041 ms** | 0.402 ms | 0.638 ms |
| 1M valid rows | 10.406 ms | **0.351 ms** | 3.522 ms | 2.420 ms |
| 1M invalid rows (3M failed cells) | 11.055 ms | **0.379 ms** | 3.615 ms | 2.284 ms |
| 5M valid rows | 52.184 ms | **1.728 ms** | 35.892 ms | 20.364 ms |

## Managed Arrow workspace and sampled RSS

![Line graphs of managed Arrow workspace and separately sampled process RSS from 100K to 5M rows](benchmark-graphics/phase-0.2.0-branded-lines-arrow-memory.png)

Licanius used exactly **56,224 bytes** of managed native workspace for the fixed three-column schema at 100K, 1M, and 5M rows with `max_errors=100`. The separate 5M-row RSS increases were **1.844 MiB** for Licanius 0.2.0, 1.578 MiB for 0.1.0, 43.875 MiB for PyArrow, and 44.891 MiB for Polars. The expression baselines allocate temporary results; these single process samples vary and cannot establish allocation counts or a global memory limit.

## Python rows

![Line graphs of strict validation time and sampled RSS from 100K to 500K Python records](benchmark-graphics/phase-0.2.0-branded-lines-python-rows.png)

| Valid Python records | 100K runtime | 100K RSS increase | 500K runtime | 500K RSS increase |
|---|---:|---:|---:|---:|
| Licanius: bounded report | **4.525 ms** | 0.078 MiB | **22.778 ms** | 0.109 MiB |
| Pydantic: per-row model discard | 64.449 ms | 0.688 MiB | 320.005 ms | 0.266 MiB |
| Pydantic: retained model list | 75.499 ms | 48.438 MiB | 584.143 ms | 243.812 MiB |
| msgspec: per-row Struct discard | 15.736 ms | 0.234 MiB | 78.641 ms | 0.641 MiB |
| msgspec: retained Struct list | 4.856 ms | 6.828 MiB | 25.400 ms | 34.016 MiB |

Returned representations differ. Licanius checks the existing records; the peer methods construct models or Structs. Per-row discard checks acceptance but does not recreate Licanius's complete invalid-error reporting; its sampled RSS can be lower than the bounded report path. Retained model lists incur substantially more process memory on these inputs.

## Optional coercion

![Coercion runtime line graphs from 100K to 500K rows at 0%, 10%, and 100% string conversion](benchmark-graphics/phase-0.2.0-branded-lines-coercion-runtime.png)

| Rows / converted | Licanius report | Licanius dict output | Pydantic discard | Pydantic model list | msgspec discard | msgspec Struct list |
|---|---:|---:|---:|---:|---:|---:|
| 100K / 0% | 5.114 ms | 5.585 ms | 64.903 ms | 75.395 ms | 16.138 ms | 5.234 ms |
| 100K / 10% | 5.582 ms | 6.848 ms | 65.533 ms | 76.898 ms | 16.195 ms | 5.442 ms |
| 100K / 100% | 8.932 ms | 15.468 ms | 70.028 ms | 83.045 ms | 19.531 ms | 8.219 ms |
| 500K / 0% | 25.844 ms | 28.822 ms | 324.113 ms | 598.078 ms | 83.474 ms | 25.498 ms |
| 500K / 10% | 28.827 ms | 35.201 ms | 332.555 ms | 592.574 ms | 82.275 ms | 27.292 ms |
| 500K / 100% | 44.044 ms | 78.510 ms | 349.461 ms | 646.855 ms | 101.982 ms | 42.961 ms |

![Sampled RSS line graphs from 100K to 500K rows for report-only coercion and retained normalized output](benchmark-graphics/phase-0.2.0-branded-lines-coercion-memory.png)

The measured 0.2.0 build reserved 32,364 managed bytes for report-only coercion and 32,428 bytes for output staging, regardless of conversion rate. Retained normalized dictionaries allocate additional Python memory. msgspec remains faster at producing retained Structs on the measured coercion workloads; the outputs and diagnostic duties differ.

**Reproduce these results:** [raw peer data](releases/0.2.0-final-peer-matrix.json) (186 timing process runs, 58 RSS samples) · [staged optimization results](releases/phase-0.2-gap-followup.json) · [methodology and artifact hashes](PERFORMANCE.md) · [benchmark runner](../benchmarks/run_phase_02.py).

## Evidence and reproduction

- [Performance methodology and comparison limitations](PERFORMANCE.md)
- [0.2.0 release evidence](releases/0.2.0.md)
- [Benchmark reproduction commands](../benchmarks/README.md)

Managed workspace is not total process RAM. Peer output representations and invalid-error reporting differ; see the methodology before interpreting ratios.
