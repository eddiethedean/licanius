# licanius-engine

For the [0.16.0 release](https://github.com/eddiethedean/licanius/blob/dbb7c617b97c4b6982fc200dc312c29b5fb4756b/docs/releases/0.16.0.md), use `licanius-engine = "=0.16.0"`. The versioned reference links below cover 0.15.0.

Format-independent validation for Licanius. The engine implements scalar and nested schema checks, predicates, diagnostic ordering, bounded samples, and checked workspace accounting. It can be used from Rust without linking Arrow or Python.

Run the example from the repository root to compile a scalar schema, check a value against a bound, and exercise the workspace budget check.

```sh
cargo run --locked -p licanius-engine --example check_values
```

Use [licanius-core](https://licanius.readthedocs.io/en/v0.15.0/docs/guide/RUST/) for Rust Arrow batches. See the [example source](https://github.com/eddiethedean/licanius/blob/v0.15.0/crates/licanius-engine/examples/check_values.rs) and the [Licanius architecture](https://licanius.readthedocs.io/en/v0.15.0/docs/ARCHITECTURE/) for the adapter split.
