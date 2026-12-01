# Benchmarks

The 0.1 synthetic Arrow harness compares the complete Licanius call with PyArrow compute and native Polars expressions on equivalent primitive workloads. See [the protocol and measured results](../docs/PERFORMANCE.md#phase-01-baseline). Run `python benchmarks/run_phase_01.py --help` for process/repetition/workload options; it writes raw local results under `benchmarks/results/` by default. Generated datasets stay out of git. The reviewed local advisory run is preserved as [`docs/releases/0.1-local-benchmark.json`](../docs/releases/0.1-local-benchmark.json); it is not release-gate evidence. Historical prototype results are summarized in [the research ledger](../docs/RESEARCH.md).

The README charts use the preserved [2026-12-01 local run](../docs/benchmark-graphics/0.1.0-local.json) (36 fresh-process runs). To regenerate their SVG and PNG versions from those exact measurements, install Matplotlib and run from the repository root:

```bash
python benchmarks/plot_phase_01.py docs/benchmark-graphics/0.1.0-local.json docs/benchmark-graphics
```

The memory chart reports managed workspace separately from the median sampled RSS increase. In-process RSS polling may miss short-lived peaks, including during native execution that holds the Python interpreter lock. The comparisons are local advisory measurements and do not certify release performance gates.
