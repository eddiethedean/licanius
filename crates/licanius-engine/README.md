# licanius-engine

Format-independent validation for Licanius. The engine implements scalar and nested schema checks, predicates, diagnostic ordering, bounded samples, and checked workspace accounting. It can be used from Rust without linking Arrow or Python.

Run the example from the repository root to compile a scalar schema, check a value against a bound, and exercise the workspace budget check.

```sh
cargo run --locked -p licanius-engine --example check_values
```

Use [licanius-core](https://licanius.readthedocs.io/en/v0.12.2/docs/guide/RUST/) for Rust Arrow batches. See the [example source](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-engine/examples/check_values.rs) and the [Licanius architecture](https://licanius.readthedocs.io/en/v0.12.2/docs/ARCHITECTURE/) for the adapter split.
