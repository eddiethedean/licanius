---
tags:
  - Archive
search:
  boost: 0.4
---

# PR 5 workspace alignment evidence

PR 5 was built from candidate commit
[`8b5d4c1111bc980618f614b932179fd01a6e48ca`](https://github.com/eddiethedean/licanius/commit/8b5d4c1111bc980618f614b932179fd01a6e48ca),
whose parent is the merged PR 4 candidate `e6de6b0838ec801b75b3a921f6966b935398a96f`.
The installed wheel was
`licanius-0.5.1-cp311-abi3-macosx_11_0_arm64.whl`, SHA-256
`bbcd5b9615aa595897267b1a2dc1112f38bcbfcbac756e4f6ae6c2fae94d93b1`.

The check ran on an Apple M4 Pro with macOS 26.7.3, CPython 3.11.14, PyArrow 23.0.1,
Rust 1.96.0, and Maturin 1.14.1. It used one fixed schema,
`x: Annotated[UInt8, Ge(1)]`, and 1,300 rows with `x=0` in each route. For each cap, the public estimate was
used as the exact call budget. `report.capacities` matched `estimate.categories`, and
`report.managed_bytes` matched `required_bytes` for every route and cap.

| Route | Fixed `report_bytes` | Cap 0 | Cap 1 | Cap 100 | Cap 1,025 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Python rows | 240 | 241 | 563 | 32,441 | 330,291 |
| Native JSON | 304 | 1,442,131 | 1,442,679 | 1,496,931 | 2,003,831 |
| Arrow | 368 | 424 | 980 | 56,024 | 16,896 |

Each case counted all 1,300 failures, retained `min(cap, 1,300)` findings in row order,
and reported truncation. Cap 1,025 exercises the Arrow large-cap prefix-fill path above
`PARALLEL_SAMPLE_CAP` (1,024) and deferred schema-issue reservation; its reservation
categories still matched the realized plan. The lower total at that Arrow cap is expected
because structural mismatch details are reserved only if metadata comparison finds a
mismatch.

The installed-wheel run passed 87 tests across `test_refactor_compatibility.py` and
`test_phase_06.py`. Exact-fit budgets were used for the capacity matrix. The one-byte-short
row test confirmed the source was not iterated; the one-byte-short Arrow test confirmed the
producer was not exported. JSON exact-fit and one-byte-short tests remain in the Phase 0.6
suite. `cargo test --workspace --locked` passed 43 unit/integration tests and one doctest;
`cargo clippy --workspace --all-targets --locked -- -D warnings` passed.

The reported fixed sizes are host-specific measurements. PR 5 changed only temporary
workspace-plan metadata; the managed row, JSON, and Arrow workspace structs did not gain
fields. These local workspace results do not close any Phase 0.6 release gate or make a
performance claim.

## Review follow-up

The review fix checks JSON schema support once per call. On the same host, three fresh
processes per wheel timed `validate_json(b"[]", max_errors=0)` with precompiled schemas
of plain `UInt8` fields. Each process ran 300 warmup calls and seven timed batches of
3,000 calls. The table shows the median of the three process medians in microseconds
per call.

| Fields | Merged PR 4 parent | Original PR 5 | PR 5 with fix |
| ---: | ---: | ---: | ---: |
| 1 | 2.437 | 2.498 | 2.440 |
| 128 | 2.523 | 2.568 | 2.509 |
| 1,024 | 3.020 | 3.557 | 3.045 |
| 4,096 | 4.594 | 6.658 | 4.615 |

At 4,096 fields, the three process medians were 4.594, 4.600, and 4.593 µs for the
parent, 6.487, 6.658, and 6.767 µs for the original PR, and 4.607, 4.672, and 4.615 µs
with the fix. The 12 workspace snapshots in the capacity matrix matched across all
three wheels. The fixed wheel SHA-256 was
`24bfbaa23db531b1d7f93b5850665c7a64b6d6ed6c1c6358aca0531c669cf75e`.
