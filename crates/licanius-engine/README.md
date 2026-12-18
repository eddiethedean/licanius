# licanius-engine

Format-independent validation for Licanius. The engine implements scalar and nested schema checks, predicates, diagnostic ordering, bounded samples, and checked workspace accounting. It can be used from Rust without linking Arrow or Python.

Run the example from the repository root to compile a scalar schema, check a value against a bound, and exercise the workspace budget check.

```sh
cargo run --locked -p licanius-engine --example check_values
```

Use [licanius-core](https://crates.io/crates/licanius-core) for Rust Arrow batches. See the [engine API](https://docs.rs/licanius-engine) and the [Licanius architecture](https://licanius.readthedocs.io/en/v0.12.1/docs/ARCHITECTURE/) for the adapter split.
