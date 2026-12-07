# PR 6 Arrow execution evidence

This is a provisional comparison for PR 6, authorized while the Phase 0.6 release gates
remain open. The parent is merged PR 5 at `deb048695a9cc07bbbfa94590c3aa13b8d90dbd4`.
It does not re-pin the release baseline or pass a Phase 0.6 or universal release gate.

## Installed-wheel conformance

The candidate release-profile wheel was built from Rust source commit `99d00f52` with
`maturin build --release --locked --interpreter python3.11`. Its SHA-256 is
`1f9ceb575e93549408f60e69ae6ca3bee283f7f117ba5a4607d1a9a6a0e6f55f`. The wheel was
installed into a separate target directory, and both `licanius` and its native extension
were verified to import from that directory. The host was an Apple M4 Pro Mac mini running
macOS 26.7.3, CPython 3.11.14, PyArrow 23.0.1, and rustc 1.96.0.

- `cargo test --workspace --locked`: 45 passed across core, public Rust paths, native
  bindings, and doctests.
- `cargo test -p licanius-core --features dictionary-uncached --lib --locked`: 32 passed.
- `cargo clippy --workspace --all-targets --locked -- -D warnings`: passed.
- Strict MkDocs build after adding the evidence page to navigation: passed.
- Installed-wheel Arrow checks in `test_phase_03.py`, `test_phase_04.py`, and
  `test_phase_04_ffi.py`: 183 passed with actual parallel workers required. These cover
  flat and encoded reports, sliced offsets, nulls, ordered large caps, exactly-once C Data
  and C Stream releases, and borrowed buffer identity.
- Installed-wheel compatibility and exception serialization checks:
  45 passed.

The global pytest plugin autoloader was disabled for the installed-wheel runs because the
host's `pytest_cases` plugin fails during collection against pytest 9.1.1. This avoids
loading that unrelated plugin; it does not change the selected tests.

## Paired public-call timing check

The parent wheel was built from merged PR 5 and has SHA-256
`854e5839816ad831c2a69adf71eef600372814724f0ab2dee1647234e831902a`. The candidate wheel
hash is above. The reproducible runner is
[`run_pr6_arrow_policy.py`](../../benchmarks/run_pr6_arrow_policy.py); the full raw samples
are in [`pr6-arrow-policy-macos-arm64.json`](pr6-arrow-policy-macos-arm64.json).

Each case used one million rows with three invalid fields, a requested worker count of four,
cap 100 for ordinary reports or 100,000 for the large-prefix case, two warmups and five
timed calls in each of three fresh paired processes. Parent/candidate order was shuffled by
pair. Every timed report was checked for one million examined rows, three million failures,
and the exact expected ordered prefix. The flat case used three primitive columns; the mixed
case used a dictionary column and a run-end-encoded column. The observed active worker counts
were four for flat and two for mixed on this host.

| Layout | Cap | Paired median candidate change | Parent process median | Candidate process median |
| --- | ---: | ---: | ---: | ---: |
| Flat | 100 | −9.82% | 0.248 ms | 0.218 ms |
| Mixed dictionary and run-end | 100 | −2.14% | 0.484 ms | 0.463 ms |
| Mixed dictionary and run-end | 100,000 | −0.21% | 31.385 ms | 31.074 ms |

These local paired timings are a narrow regression check, not a speed claim or release
measurement. Process-pair variation was visible, while the median paired results showed no
repeatable regression above the 15% investigation threshold. The full Phase 0.6 performance
and release evidence remains pending.
