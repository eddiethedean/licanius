# Dependency and license inventory

The [generated inventory](../LICENSES/THIRD-PARTY-NOTICES.md) lists every locked Cargo registry package, its version, license selection and included files. It covers the whole workspace, including Node build dependencies. Individual distributions use subsets of this graph.

## Python and shared dependencies

| Crate | Version | Configuration |
|---|---:|---|
| `arrow-array` | `60.1.0` | `default-features = false`, `ffi` feature enabled |
| `arrow-schema` | `60.1.0` | `default-features = false` |
| `arrow-buffer` | `60.2.0` | Direct use of the already-locked bitmap iterators |
| `ethnum` | `1.5.2` | Signed 256-bit decimal coefficients in the engine, default features disabled |
| `rayon` | `1.12.0` | Call-owned pool and scoped native batch tasks |
| `regex-automata` | `0.4.19` | Thompson construction, syntax and Unicode with default features disabled |
| `pyo3` | `0.29.0` | `extension-module`; build enables `abi3-py311` |
| `licanius-core` | workspace | Python-independent Arrow validation crate |

The optional [`licanius.csv` distribution](guide/INSTALL.md#native-csv) depends on the matching `licanius.api`. The scanner is part of `licanius-engine`. pandas is an optional consumer. Neither PyArrow nor a separate CSV parser is required.

## Node package

`licanius-node` is a private Node-API addon in the public npm tarball. It depends on the matching core and engine. The npm package includes prebuilt native binaries and has one optional peer, `apache-arrow@21.2.0`, for table validation. Records, columns, CSV, JSON and IPC need no runtime JavaScript dependency.

| Native component | Pinned crates |
|---|---|
| Node-API 9 | `napi 3.16.3`, `napi-derive 3.7.2`, `napi-build 2.7.0` (build only) |
| Arrow IPC | `arrow-ipc`, `arrow-array`, `arrow-data` and `arrow-schema` 60.1.0, `arrow-buffer 60.2.0`, `flatbuffers 25.12.19` |
| Contract decoding | `serde 1.0.228`, `serde_json 1.0.157` |

## Locked registry packages

Use the [complete package and license table](../LICENSES/THIRD-PARTY-NOTICES.md) for the exact inventory. Regenerate it when `Cargo.lock` changes. Python development pins are split across `requirements-build.txt`, `requirements-test.txt` and `requirements-dev.txt`.

Licanius-authored code uses MIT under ADR-022. For dependencies with alternatives, the release bundle chooses MIT where available; mandatory `AND` terms remain, and packages without an MIT option use their declared license. In particular, the locked `r-efi` package uses its MIT option. This does not relicense third-party code: each package retains its own notices and license terms in the bundled inventory. The project license and copyright are also present in the repository root `LICENSE` and package metadata.
