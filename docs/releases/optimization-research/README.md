---
tags:
  - Archive
search:
  boost: 0.25
---

# Local prototype optimization investigation (2026-11-30)

Advisory research records supporting [ADR-024](../../DECISIONS.md) and the [optimization inventory](../../OPTIMIZATIONS.md). None certifies a release gate.

| Record | Experiment |
|---|---|
| `results.json` | original phase 0.1 vs v0.6, cap 100, three fresh processes, five timed calls each |
| `results-cap0.json` | same workload matrix, cap zero, exact counts and empty detail |
| `results-portable.json` | same cap-100 matrix, v0.6 rebuilt from its source with `simd::select()` forced to return `(portable, "portable-ablation")`; all other source unchanged. The portable count loop may still be compiler-vectorized. |
| `results-empty.json` | empty and 10K valid tables, one requested worker, five fresh processes, three warmups and ten timed calls each |

The raw records preserve all individual results and artifact hashes. The copied experimental harness reused descriptive top-level strings mentioning cap 100 and default repetitions even in the cap-zero and empty-table variants; the per-run `max_errors`, `warmups`, `repetitions`, `workers_requested` and top-level repetition counts are authoritative. Raw files are compact JSON serializations of the original records, with workspace-relative artifact paths and no numeric changes.

The local harness created strictly typed NumPy-backed PyArrow tables before timing, compiled equivalent schemas before warmup, and timed the whole public validation call plus count and ordered row/field extraction. Each iteration checked against independent expected failure positions and counts; error-code labels were retained in the results but differ across builds. The cap-zero, portable and empty variants used the same harness with the changes above. The 1 ms RSS sampler ran separately from timed repetitions, can miss short peaks, and is not a process memory budget. The prototype was a CPython-specific release wheel, whereas phase 0.1 was a stable-ABI release wheel. Both use `opt-level=3`, fat LTO and one codegen unit. These runs isolate useful suspects, not a causal decomposition of every optimization or a hardware-independent guarantee.
