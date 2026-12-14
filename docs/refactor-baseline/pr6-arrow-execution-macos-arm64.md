---
tags:
  - Archive
search:
  boost: 0.4
---

# PR 6 Arrow execution evidence

This is a provisional comparison for PR 6, authorized while the Phase 0.6 release gates
remain open. The parent is merged PR 5 at `deb048695a9cc07bbbfa94590c3aa13b8d90dbd4`.
It does not re-pin the release baseline or pass a Phase 0.6 or universal release gate.

## Installed-wheel conformance

The candidate release-profile wheel was built from commit
`cc55149fa7624f50413a4a98788df09aecf97de6` with
`maturin build --release --locked --interpreter python3.11`. Its SHA-256 is
`e51337129795a841a44d6acb8393fb1070db185a90dfcf4636244da1c4bcbf2e`. The wheel was
installed into a separate target directory, and both `licanius` and its native extension
were verified to import from that directory. The host was an Apple M4 Pro Mac mini running
macOS 26.7.3, CPython 3.11.14, PyArrow 23.0.1, and rustc 1.96.0.

- `cargo test --workspace --locked`: 46 passed across core, public Rust paths, native
  bindings, and doctests.
- `cargo test -p licanius-core --features dictionary-uncached --lib --locked`: 33 passed.
- `cargo clippy --workspace --all-targets --locked -- -D warnings`: passed.
- Strict MkDocs build passed.
- Installed-wheel Arrow, compatibility, harness, and exception serialization suites
  reported 390 passes and one skip. The Arrow suites required actual parallel execution
  where the fixture supplies enough work. They cover flat and encoded reports, sliced
  offsets, nulls, ordered large caps, exactly-once C Data and C Stream releases, and
  borrowed buffer identity.
- The timing runner rejected the candidate wheel paired with the parent installation.

The global pytest plugin autoloader was disabled for the installed-wheel runs because the
host's `pytest_cases` plugin fails during collection against pytest 9.1.1. This avoids
loading that unrelated plugin; it does not change the selected tests.

## Paired public-call timing check

The parent wheel was built from merged PR 5 and has SHA-256
`854e5839816ad831c2a69adf71eef600372814724f0ab2dee1647234e831902a`. The candidate wheel
hash is above. The reproducible runner is
[`run_pr6_arrow_policy.py`](../../benchmarks/run_pr6_arrow_policy.py); the full raw samples
are in [`pr6-arrow-policy-macos-arm64.json`](pr6-arrow-policy-macos-arm64.json).

Each case used one million rows and four requested workers. The flat layout used
three primitive columns. The mixed layout used a primitive, a dictionary, and a
run-end-encoded column. Dense inputs failed all three fields on every row. The
valid mixed input exercised the clean dictionary scan. Sparse inputs failed all
three fields at every 4,093rd row and the last row, yielding 735 failures. The
sparse cases used a cap of 1,025 to exercise ordered prefix reconstruction.

Each side used three fresh processes, two warmups and five timed calls per
process. The runner records the shuffled order within each pair. Before timing,
each worker checks the installed files against its supplied wheel and confirms
that both the package and native extension came from those files. After each
call, it checks the exact row and failure counts, ordered prefix, truncation,
validity and workspace totals against the fixture expectations. The raw record
includes each side's effective worker counts.

| Layout | Findings | Cap | Effective workers | Paired median candidate change | Parent process median | Candidate process median |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Flat | Dense | 100 | 4 | +5.90% | 0.260 ms | 0.253 ms |
| Mixed | Dense | 100 | 2 | −13.45% | 0.496 ms | 0.437 ms |
| Mixed | Dense | 100,000 | 2 | −1.44% | 31.484 ms | 31.074 ms |
| Mixed | Valid | 100 | 2 | −5.25% | 0.301 ms | 0.285 ms |
| Flat | Sparse | 1,025 | 4 | +1.81% | 12.126 ms | 12.366 ms |
| Mixed | Sparse | 1,025 | 2 | −0.35% | 10.653 ms | 10.684 ms |

The flat dense case varied from −19.54% to +19.90% across its three pairs. No
case showed a repeatable slowdown above the 15% investigation threshold on this
host. The full Phase 0.6 performance and release evidence remains pending.
