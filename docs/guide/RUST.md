# Use the Rust core

`licanius-engine` implements format-independent validation. `licanius-core` connects it to Rust Arrow. Rust applications with existing Arrow Rust `RecordBatch` values can construct a `CompiledSchema`, reserve an `ArrowExecution`, and collect exact counts and bounded diagnostics. The `licanius-pyo3` crate supplies shared Python binding helpers to the native adapters. The combined `licanius-python` crate is part of the 0.11 series. Use the Python API for [ordered dataset rules](DATASETS.md), nested struct and list validation, Python producer protocols, dictionaries, and JSON.

For the [0.16.0 Rust dependencies](../releases/0.16.0.md#rust), keep the Arrow dependencies below aligned with the core crate. The following example uses the previous published release.

[licanius-core 0.15.0 on Docs.rs](https://docs.rs/licanius-core/0.15.0/licanius_core/) · [Architecture](../ARCHITECTURE.md) · [Publication status](../releases/0.15.0.md#publication)

## Validate one Arrow batch

Use Rust 1.96 or newer. For a standalone project that uses 0.15.0, add these dependencies to `Cargo.toml`. The example pins matching Arrow versions so the batch types are shared with the core crate.

```toml
[dependencies]
licanius-core = "=0.15.0"
arrow-array = "=60.1.0"
arrow-schema = "=60.1.0"
```

Copy [the versioned example](https://github.com/eddiethedean/licanius/blob/v0.15.0/crates/licanius-core/examples/validate_batch.rs) into `src/main.rs`, then run `cargo run`. From the Licanius checkout, run `cargo run --locked -p licanius-core --example validate_batch`.

Expected output:

```text
2 rows, 1 issue: row 1 lower_bound
```

The example estimates managed bytes with the same settings it passes to `ArrowExecution::try_new`. Use your application's budget in its place to enforce a ceiling. Add each matching batch in order, then call `finish` once for the whole report. An execution error ends that run. Start a new execution with a fresh source to retry.

Pin the core version when adopting it and review the [release notes](../../CHANGELOG.md) before upgrades. The Rust example uses native Arrow Rust values and the core reservation API. [Install the Python package](INSTALL.md) to validate Python dictionaries or consume Python Arrow protocol exporters.
