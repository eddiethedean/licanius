# licanius-core

For the [0.16.0 release](https://github.com/eddiethedean/licanius/blob/dbb7c617b97c4b6982fc200dc312c29b5fb4756b/docs/releases/0.16.0.md), use `licanius-core = "=0.16.0"`. The versioned reference links below cover 0.15.0.

Validate CPU Arrow `RecordBatch` values in Rust using the Licanius engine. Compile a `CompiledSchema`, reserve managed workspace for an `ArrowExecution`, add batches in order, and finish once to collect exact counts and a bounded sample of issues.

Run the example from the repository root. It validates two values and reports a lower-bound violation on row 1.

```sh
cargo run --locked -p licanius-core --example validate_batch
```

The [Rust guide](https://licanius.readthedocs.io/en/v0.15.0/docs/guide/RUST/) shows the dependency pins for a standalone project. See the [example source](https://github.com/eddiethedean/licanius/blob/v0.15.0/crates/licanius-core/examples/validate_batch.rs) for the Rust types and the [Python installation guide](https://licanius.readthedocs.io/en/v0.15.0/docs/guide/INSTALL/) for Python dictionaries, JSON, and Python Arrow producers.
