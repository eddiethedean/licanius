# Benchmark results

Licanius is designed to validate existing data quickly with predictable managed native workspace. The graphs below use measured results from a release-profile 0.2.0 build before publication; they are not a claim about every workload or competitor.

[Open the interactive benchmark explorer →](benchmark-graphics/phase-0.2.0-lines-explorer.html){ .md-button .md-button--primary }

Hover, tap, or use the keyboard to compare exact measured values by size.

## Arrow runtime

![Arrow validation runtime across measured row counts](benchmark-graphics/phase-0.2.0-lines-arrow-runtime.png)

## Managed Arrow workspace and sampled RSS

![Arrow managed workspace and sampled process RSS](benchmark-graphics/phase-0.2.0-lines-arrow-memory.png)

## Python rows

![Python validation runtime and sampled RSS](benchmark-graphics/phase-0.2.0-lines-python-rows.png)

## Optional coercion

![Coercion runtime by size and conversion rate](benchmark-graphics/phase-0.2.0-lines-coercion-runtime.png)

![Coercion RSS by size and conversion rate](benchmark-graphics/phase-0.2.0-lines-coercion-memory.png)

## Evidence and reproduction

- [Benchmark tables and usage guide](../README.md#benchmark-details)
- [Performance methodology and comparison limitations](PERFORMANCE.md)
- [0.2.0 release evidence](releases/0.2.0.md)
- [Benchmark reproduction commands](../benchmarks/README.md)

Managed workspace is not total process memory. Peer output representations and invalid-error reporting differ; see the methodology before interpreting ratios.
