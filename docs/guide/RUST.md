# Use the Rust core

`licanius-engine` implements format-independent validation. `licanius-core` connects it to Rust Arrow. Rust applications with existing Arrow Rust `RecordBatch` values can construct a `CompiledSchema`, reserve an `ArrowExecution`, and collect exact counts and bounded diagnostics. The `licanius-pyo3` crate supplies shared Python binding helpers to the native adapters. The combined `licanius-python` crate is part of the 0.11 series. Use the Python API for [ordered dataset rules](DATASETS.md), nested struct and list validation, Python producer protocols, dictionaries, and JSON.

[licanius-core 0.12.0 API](https://docs.rs/licanius-core/0.12.0/licanius_core/) · [licanius-engine 0.12.0 crate](https://crates.io/crates/licanius-engine/0.12.0) · [Architecture](../ARCHITECTURE.md)

## Validate one Arrow batch

Use Rust 1.96 or newer. To use the published crate, add these dependencies to `Cargo.toml` in a new Cargo project. The example pins matching Arrow versions so the batch types are shared with the core crate.

```toml
[dependencies]
licanius-core = "=0.12.0"
arrow-array = "=60.1.0"
arrow-schema = "=60.1.0"
```

Copy [the versioned example](https://github.com/eddiethedean/licanius/blob/v0.12.0/crates/licanius-core/examples/validate_batch.rs) into `src/main.rs`, then run `cargo run`. From the Licanius checkout, run `cargo run --locked -p licanius-core --example validate_batch`.

Expected output:

```text
2 rows, 1 issue: row 1 lower_bound
```

The example estimates managed bytes with the same settings it passes to `ArrowExecution::try_new`. Use your application's budget in its place to enforce a ceiling. Add each matching batch in order, then call `finish` once for the whole report. An execution error ends that run. Start a new execution with a fresh source to retry.

Pin the core version when adopting it and review the [release notes](../../CHANGELOG.md) before upgrades. The Rust example uses native Arrow Rust values and the core reservation API. [Install the Python package](INSTALL.md) to validate Python dictionaries or consume Python Arrow protocol exporters.
