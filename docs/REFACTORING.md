---
tags:
  - Archive
search:
  boost: 0.25
---

# Behavior-preserving refactor

The refactor starts at [`6e74489`](https://github.com/eddiethedean/licanius/commit/6e744894c463f0c845302fc4a986e06ff355fada), the pre-tag 0.3.0 commit. Its tree is `4291a97658dc3de1826776c8a284a3ff9935459a`, identical to the tree built at `c9e6674e71d2f457a08dd6a27923d13502e59971` in [CI run 46907242827](https://github.com/eddiethedean/licanius/actions/runs/46907242827). The [0.3.0 release evidence](releases/0.3.0.md) remains the historical record for that tree.

## Compatibility baseline

The pre-tag artifact manifest SHA-256 is `d42e89d70d7ab6c6b4a0e37e3bcd7d165bb4d50468a8dfd557e487c61fb2a154`. These are the distribution hashes from that manifest.

```text
acc68df90448ae887740fe105550db5f3645855813b75f9019e55f429b8b2a33  licanius-0.3.0-cp311-abi3-macosx_10_12_x86_64.whl
c58ca2d116cded80ae8f69e4c5f6c9d3b30f10bec5134006b794ea4a4591d0ac  licanius-0.3.0-cp311-abi3-macosx_11_0_arm64.whl
0fe663d8ea79effc16b453e6b30b139e11b0755f6a3461c9174ce0dd8a95fa88  licanius-0.3.0-cp311-abi3-manylinux_2_17_x86_64.manylinux2014_x86_64.whl
dfbe6e94d42c924b3f834c854a3690d08759644d8b4262a945871b58ca6a282f  licanius-0.3.0-cp311-abi3-manylinux_2_28_aarch64.whl
70f0e997da2e76beb94fe5518fa2b2df8684861039cb9f51ede696a3612b4938  licanius-0.3.0-cp311-abi3-musllinux_1_2_aarch64.whl
77c6a445188690d92f1484bd6199bc13c377e477caf116eadb05f4f52bf342ed  licanius-0.3.0-cp311-abi3-musllinux_1_2_x86_64.whl
97397b486143744418c4a1c626c0fc4c4aaf7d3a319bde4099a1fdc7c4ff195a  licanius-0.3.0-cp311-abi3-win_amd64.whl
643b66022fe10b0c0b54bf065264175e8a66389915c92c564623382343f457db  licanius-0.3.0-cp311-abi3-win_arm64.whl
cb122fb86d4ddf63d353344a9da55105ae3cc0128fc7b2d9d009ba9c4969c659  licanius-0.3.0.tar.gz
```

### Reproduce compatibility checks

Install the original and refactored wheels into separate environments with the pinned test dependencies from `requirements-test.txt`. The original wheel uses the suite from the baseline test revision. Its public compatibility tests check class identities, signatures, reports, workspace, and structured errors. Run those same compatibility tests against the refactored wheel.

From the repository root, extract the baseline test sources. Set `baseline_python` and `refactor_python` to the absolute paths of the two environments' Python executables.

```sh
baseline_tests=$(mktemp -d "${TMPDIR:-/tmp}/licanius-baseline-tests.XXXXXXXX")
git archive 7c0906e --format=tar | tar -xf - -C "$baseline_tests"
(cd "$baseline_tests" && "$baseline_python" -m pytest -q)
(cd "$baseline_tests" && "$refactor_python" -m pytest -q tests/test_refactor_compatibility.py)
```

Run `"$refactor_python" -m pytest -q` from the current checkout for the full refactor suite, including independent oracle, ownership and pickle fixtures. Each full suite uses the cache and compiler internals of its own revision. The current suite also covers pickles saved by earlier refactor builds.

## Review sequence

1. Pin the compatibility baseline and test it against the original installed wheel.
2. Separate Python schema compilation, caching, and native result translation from the public declarations.
3. Isolate the Arrow adapter, with explicit ownership at each import boundary.
4. Separate Python row traversal, exact scalar parsing and coercion, and copy-on-write output.
5. Separate core schema compilation, diagnostics, kernels, workspace planning, and metadata comparison.
6. Type native failures and call modes, and share equivalent numeric rule preparation.

The [validation contract](CONTRACT.md) and [Phase 0.3 gates](phases/0.3.md#8-release-gates) govern the implementation. Compare performance against a release build of the baseline tree using the same toolchain, interpreter, and host as the refactor. Record execution metadata and managed workspace independently of timing. Publish refactor evidence separately from the pre-tag record.

## Implementation decisions

Public Python classes and methods are defined in the package façade so source inspection and pickle resolve through `licanius`. The private modules still resolve callables saved by earlier refactor builds.

The Rust workspace uses `CoreError` for planning and execution failures. The Python binding maps those variants to the existing public exception classes. Arrow metadata comparison carries the requested and available byte counts when it can compute the reservation. Row and batch limit errors carry the limit as structured data.

The core converts exactly representable integer rule operands for float fields to the field's floating-point representation before checking for conflicts. Range-only plans share endpoint preparation after schema validation. Arrow consumes the prepared ranges directly. The Python adapter converts them to its compact typed row dispatch during compilation. The independent scalar and conversion oracles cover signed and unsigned extrema, exclusive bounds, adjacent floats, and combined rules.

## Refactor measurements

The current harness verifies the Python package and native extension imports before timing. Paired cases require a valid workload and a Licanius engine on both sides. Correctness checks also run under Python optimization. Concurrent timings are recorded separately from the reports checked for equality.

Two local release-profile wheels were built with Rust 1.96.0 and Maturin 1.14.1. The comparison used an Apple M4 Pro Mac mini, CPython 3.11.14, NumPy 2.4.3, PyArrow 23.0.1, and psutil 7.2.2. The refactor engine is at `06946d58cff2f1f75bb564ca97d850bf8800b87b`. The harness verifies installed files against the wheels and checks each report against the Phase 0.3 workload oracle. Three fresh-process pairs per case used two warmups and five samples per process, with order shuffled within pairs. [Harness](../benchmarks/run_refactor_comparison.py) · [Raw paired evidence](refactor-macos-arm64.json)

Representative medians are in milliseconds. The ratio is the median of the paired refactor-to-baseline latency ratios.

| Workload | Baseline | Refactor | Paired ratio | Managed bytes |
|---|---:|---:|---:|---:|
| Arrow, 5M valid, one worker | 1.809 | 1.817 | 1.004× | 55,904 |
| Arrow, 5M valid, four workers | 0.771 | 0.817 | 1.055× | 62,752 |
| Arrow, 1M all-invalid, four workers | 0.249 | 0.267 | 1.068× | 62,752 |
| Arrow, 100M valid, eight workers and summaries | 12.913 | 13.764 | 1.098× | 72,840 |
| Python, 500K strict dictionaries | 24.554 | 24.209 | 0.985× | 32,396 |
| Python, 500K strict rows through a one-pass iterator | 24.489 | 24.826 | 0.996× | 32,396 |
| Python, 500K mixed rows with runtime-created shuffled keys, iterator and summaries | 40.256 | 37.333 | 0.927× | 32,996 |
| Python, 500K rows with normalized output | 81.014 | 78.383 | 0.968× | 32,460 |

Counts, retained detail counts, workspace categories, effective workers and SIMD backends matched for every pair. With cap 100 and summaries, Arrow reservation stayed at 72,840 bytes from 100K through 100M rows. The 100M case's sampled refactor process RSS peaked at about 1.68 GiB, including source buffers and process memory. Normalized Python output also allocates outside the managed workspace.

The initial 1M nullable Arrow case showed a 1.325× paired ratio with four requested workers. Nine isolated fresh-process pairs gave 1.014× with four workers and 0.977× with one worker. The four-worker repeat varied from 0.571× to 1.233× across pairs. The largest paired median increase in the other primary cases was 9.8% on the 100M stress case. [Raw nullable repeats](refactor-nullable-repeat-macos-arm64.json)
