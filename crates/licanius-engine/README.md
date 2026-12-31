# licanius-engine

Format-independent validation for Licanius. The engine implements scalar and nested schema checks, predicates, diagnostic ordering, bounded samples, and checked workspace accounting. It also supplies the incremental CSV scanner and streaming validation state used by the Python and Node.js bindings. It can be used from Rust without linking Arrow or Python.

Run the example from the repository root to compile a scalar schema, check a value against a bound, and exercise the workspace budget check.

```sh
cargo run --locked -p licanius-engine --example check_values
```

Use [licanius-core](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/RUST/) for Rust Arrow batches. See the [example source](https://github.com/eddiethedean/licanius/blob/v0.21.0/crates/licanius-engine/examples/check_values.rs) and the [Licanius architecture](https://licanius.readthedocs.io/en/v0.21.0/docs/ARCHITECTURE/) for the adapter split.
