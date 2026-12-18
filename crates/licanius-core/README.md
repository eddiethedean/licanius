# licanius-core

Validate CPU Arrow `RecordBatch` values in Rust using the Licanius engine. Compile a `CompiledSchema`, reserve managed workspace for an `ArrowExecution`, add batches in order, and finish once to collect exact counts and a bounded sample of issues.

Run the example from the repository root. It validates two values and reports a lower-bound violation on row 1.

```sh
cargo run --locked -p licanius-core --example validate_batch
```

The [Rust guide](https://licanius.readthedocs.io/en/v0.12.2/docs/guide/RUST/) shows the dependency pins for a standalone project. See the [example source](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-core/examples/validate_batch.rs) for the Rust types and the [Python installation guide](https://licanius.readthedocs.io/en/v0.12.2/docs/guide/INSTALL/) for Python dictionaries, JSON, and Python Arrow producers.
