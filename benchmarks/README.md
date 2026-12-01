# Benchmarks

The 0.1 synthetic Arrow harness compares the complete Licanius call with PyArrow compute and native Polars expressions on equivalent primitive workloads. See [the protocol and measured results](../docs/PERFORMANCE.md#phase-01-baseline). Run `python benchmarks/run_phase_01.py --help` for process/repetition/workload options; it writes raw local results under `benchmarks/results/` by default. Generated datasets stay out of git. The reviewed local advisory run is preserved as [`docs/releases/0.1-local-benchmark.json`](../docs/releases/0.1-local-benchmark.json); it is not release-gate evidence. Historical prototype results are summarized in [the research ledger](../docs/RESEARCH.md).

The README charts use the preserved [2026-12-01 M4 Pro Mac mini run](../docs/benchmark-graphics/0.1.0-local.json), containing 36 fresh-process timing records and 21 external RSS records. The exact wheel hash, host, environment, workload checks and per-process results are preserved with the data. To regenerate the SVG and PNG charts, install Matplotlib and run from the repository root:

```bash
python benchmarks/plot_phase_01.py docs/benchmark-graphics/0.1.0-local.json docs/benchmark-graphics
```

The memory chart reports managed workspace separately from RSS. The external sampler measures the child process after input creation and warmups, while a separate parent process polls it every 0.5 ms. This can observe memory use during native execution that holds the Python interpreter lock; brief peaks between polls may still be missed. To rerun the latency protocol and externally sampled memory cases:

```bash
python benchmarks/run_phase_01.py --processes 3 --warmups 2 --repetitions 5 --output /tmp/phase-0.1-timing.json
for rows in 100000 1000000 5000000; do
  for run in 1 2 3; do
    python benchmarks/sample_phase_01_rss.py --scenario P-5M-valid --rows "$rows" --competitor licanius
  done
done
for competitor in licanius pyarrow polars; do
  for run in 1 2 3; do
    python benchmarks/sample_phase_01_rss.py --scenario P-5M-valid --rows 5000000 --competitor "$competitor"
  done
done
```

Repeat the Licanius sampler for `P-1M-invalid` and `P-sparse-null` to verify the independently checked bounded diagnostic prefixes as part of memory sampling. The measurements remain local advisory evidence because desktop background work was not fully isolated; they do not close the dedicated-host release gate.
