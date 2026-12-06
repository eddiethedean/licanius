---
tags:
  - Archive
search:
  boost: 0.25
---

# Research ledger — lessons from the experimental prototype

The previous Native Validator v0.1–v0.3 proof of concept was intentionally experimental. Its Rust/PyO3/Arrow approach worked and informed the roadmap; no production engine code is carried into this clean repository. Do not mark any new gate passed using these results.

## Historical measurements (not Licanius release claims)

Final experimental v0.3 portable macOS ARM64 CPython 3.11 release wheel, 12 logical CPUs, 24 GiB RAM, Rust 1.96.0, opt-level=3, fat LTO, one codegen unit; Arrow Rust 60.1.0, PyO3 0.29.0, Rayon 1.12.0. NEON hardware used; x86 SIMD was only cross-compiled. 72 Python tests and a standalone Rust parity test passed in that experiment. Competitor timing used already-loaded synthetic three-column data, three timed calls; ratios are median competitor/native. Native Validator was renamed locally later and rebuilt; the historical numbers were not retimed on that rename.

### Representative nine-competitor snapshot

| Competitor | Input group / rows | Peer ms | Research validator ms | Peer extra sampled RSS MiB | Research extra RSS MiB |
|---|---|---:|---:|---:|---:|
| PyArrow compute | unsigned Arrow / 5M | 5.772 | 2.032 | 6.563 | 0.078 |
| Polars expressions | unsigned Polars / 5M | 3.543 | 0.747 | 7.750 | 0.234 |
| Pandera | unsigned Polars / 5M | 4.556 | 0.747 | 3.203 | 0.234 |
| FrameLaw | wide Polars / 5M | 14.154 | 0.958 | 156.391 | 0.219 |
| Pydantic | dicts per-row / 500K | 462.269 | 17.636 | 0.047 | 0 observed |
| msgspec | dicts per-row / 500K | 200.323 | 17.636 | 0 observed | 0 observed |
| Patito | unsigned Polars / 5M (fresh control) | 2.896 | 0.759 | 6.906 | 0.859 |
| Great Expectations | signed NumPy pandas vs Arrow / 5M | 1055.194 | 1.949 | 354.750 | 0.875 |
| Soda | signed DuckDB-registered Arrow vs Arrow / 5M | 54.373 | 0.775 | 6.938 | 1.641 |

Versions: PyArrow 23.0.1, Polars 1.39.3, Pandera 0.36.0, FrameLaw 0.6.0, Pydantic 2.13.4, msgspec 0.20.0, Patito 0.8.6, GX 1.25.0, Soda DuckDB/Core 4.32.0, DuckDB 1.5.1. FrameLaw rejected UInt8 in that environment, so both used wide layout; GX pandas used default execution compared to one requested native worker, Soda DuckDB four threads. PyArrow comparator default compute vs one native worker; Polars group and FrameLaw/Patito native control four workers. Rule acceptance matched for these valid workloads, but reporting functionality differed; not an isolated kernel or all-capability comparison. These comparisons are not a universal 2.84× speedup promise.

Per-row Pydantic/msgspec discard reconstructed objects; bulk 500K Pydantic used 246.66 MiB extra RSS and msgspec 34.39, versus no observed delta for research validator. The Python row path managed 2,403 B; single/four workers simple column path 5,152/12,472 B. Managed bytes excluded input, producer allocations, Python report objects and runtime overhead.

### Other important measurements

- 100M rows / 300M cells, ~1.7 GB logical value data, cap 100: rerun 41.309 ms / 13.106 ms / 12.823 ms with 1 / 4 / 8 requested workers; 5,152 / 12,472 / 22,232 managed bytes, sampled extra RSS 0.641 / 0.219 / 0.453 MiB. One initial run showed anomalous ~383 MiB extra due to residence of previously allocated pages (cause not proven); rerun documented rather than hidden. Bandwidth limits and scheduling matter more than worker count alone.
- Mixed bitmaps and sparse/last-row failures improved markedly across combined v0.2→v0.3 changes (e.g., 5M ~50% null, one worker 15.992→1.006 ms). Some ordinary expanded or multicore valid/invalid cases regressed; combined changes do not isolate causality. Test each optimization against scalar and previous build.
- 1M invalid, cap 100K, eight requested workers: local per-worker strategy reserved 21,600,312 B vs global-quota strategy 2,400,424 B. With 100 rows / 1M cap, reservation shrank 216,000,312→24,000,424 B; unused capacity may not be resident. Count exact, detail prefix deterministic. Small cap local collection can still win.
- 20M logical run-end values/1000 runs: ~12 KB physical vs 160 MB flat; median 0.010 ms vs 1.023 ms on valid case (tiny timing caveat). Dictionary 5M mixed ~5.6 MB vs 40.6 MB flat but **slower**, 1.261 vs 0.404 ms. Compression is not synonymous with faster validation.

## Decisions informed by this research

| Learning | Design response | Phase |
|---|---|---|
| No coercion/reconstruction enables memory advantage | strict schema/report-only API and borrowed-buffer path, separate data ownership tests | 0.1 |
| Arrow FFI is the trust/lifetime boundary | explicit release/offset/alignment checks and safe owned adapters, no raw address APIs | 0.1 |
| Object models are expensive to rebuild | strict exact dictionary path, one pass and schema-width scratch | 0.2 |
| Validity masks and output materialization can dominate | adaptive bitmap/specialized fused checks, no expanded mask | 0.3 |
| Worker count/small input overhead and bandwidth saturation | adaptive scheduling, effective worker count, serial threshold, measured portable SIMD | 0.3 |
| Large report caps multiplied by workers | global quota/ordered fill with exact count regardless of cap | 0.4 |
| Encoded data must remain physical | native run weighting and bounded dictionary cache; explicit schema storage | 0.4 |
| Benchmark frameworks differ | separate layouts, pinned versions, acceptance smoke, report contract, RSS vs managed memory | all |
| Experimental platform limited | real OS/CPU matrix and packaging gates, no x86 execution claim from cross-build | all |

The owner retains the original prototype, raw JSON/CSV benchmark runs and build manifests separately. This ledger summarizes them for clean-room planning; new public claims require fresh reproductions from this repository and the released wheel hashes. Future independently measured findings belong in dated evidence records, not retrospective edits to research numbers.

## 2026-11-30 — full optimization crosswalk and matched phase 0.1 experiment

The [optimization inventory](OPTIMIZATIONS.md) maps the implemented prototype mechanisms, including the missing typed serial scan, to the roadmap and proposal evidence. The original gate numbers appear in the [earlier roadmap](https://github.com/eddiethedean/licanius/blob/2f445978d7fc3bd07f6d320f86adb751c712d993/ROADMAP.md). The local matched experiment and ablations show a substantial gap even with one worker and report cap zero, while replacing explicit NEON with the portable UInt64 kernel had little effect in this three-column workload. This motivates moving typed contiguous scanning and schema-aware row dispatch into 0.2, retaining 0.1 as the initial independent reference. 0.3 still introduces measured parallelism and deeper specialization. Full evidence is under `docs/releases/optimization-research/`; these observations are advisory, not release evidence or generalized speed claims.

## 2026-11-30 — v0.4 FastAPI prototype experiment

The separate Licanius v0.4 proof of concept used a batch-level Pydantic v2 core-schema adapter to validate exact Python lists of dictionaries in Rust, then let FastAPI/Pydantic serialize the original objects. In 72 independent in-process ASGI request samples (macOS ARM64, CPython 3.11, FastAPI 0.141.1, Pydantic 2.13.4), a valid 500K-row response was 86.98 ms / 248.5 MiB peak RSS for the prototype, 796.19 ms / 495.2 MiB for Pydantic BaseModel, and 228.40 ms / 348.3 MiB for Pydantic TypedDict. The matched input latencies were 162.35, 786.09 and 299.99 ms respectively. The prototype's 85 Python tests passed; native workspace for the four-field example with cap 100 was 2,404 B, excluding the HTTP/JSON layers.

These timings excluded sockets, a msgspec HTTP baseline and concurrent load. The proposals for an [optional FastAPI integration](https://github.com/eddiethedean/licanius/issues/89) and [optimized raw and fused HTTP routes](https://github.com/eddiethedean/licanius/issues/90) require fresh correctness and real HTTP measurements.

## 2026-11-30 — v0.5/v0.6 coercion and text ingestion experiments

The experimental v0.5 proof of concept added opt-in primitive coercion with separate report-only and normalized-output paths; v0.6 used verified schema-order lookup, a native-width integer parser/boxing path, optional bounded per-field caching and direct raw JSON/CSV adapters. The v0.6 release wheel passed 131 Python tests in that experiment. In 156 independent fresh-process timing samples on macOS ARM64/CPython 3.11/Rust 1.96, the matched 500K-row all-string normalization case measured 100.23 ms on v0.5 and 86.72 ms on v0.6, while report-only coercibility measured 48.81 and 46.60 ms. For repeated strings, v0.6 cached normalization used approximately 97.9 MiB additional high-water RSS versus 111.3 MiB uncached, but cache lookup slowed high-cardinality cases. Native report scratch was 2,404 B uncached vs 43,428 B with the four-field cache. Retain cache opt-in and measure before a default change.

| 500K all-string rows (v0.6) | Python decode + validator (ms) | Native text adapter (ms) | Python/native peak RSS MiB |
|---|---:|---:|---:|
| JSON report | 188.98 | 99.61 | 307.6 / 59.7 |
| JSON normalize | 222.17 | 134.49 | 434.5 / 186.4 |
| CSV streaming report | 293.40 | 30.80 | 38.9 / 38.8 |
| CSV normalize | 357.86 | 67.42 | 381.2 / 165.5 |

These raw adapters accepted prepared bytes, ran single-threaded and reported bounded native workspace separately from parser allocations and normalized Python objects. The CSV comparison uses Python's streaming parser for report-only and a materialized Python list for normalized output. JSON/CSV policies differ for some malformed/duplicate/empty cases and need fresh equivalence tests. In a standalone 500K-token Rust integer-parser microbenchmark, the native-width attempt with fallback was 1.34–1.67x faster than the original two-pass parser; that is an isolated measurement, not a package speedup. The current roadmap requires fresh clean-project benchmarks for [flat native JSON](../ROADMAP.md#060--native-flat-json-validation) and [Arrow text conversion](../ROADMAP.md#090--explicit-arrow-text-conversion). Native CSV and optional caching are unassigned proposals. These measurements do not cover the proposed fused HTTP response or Arrow text paths.
