# Dependency and license inventory

This inventory includes the 0.12 engine split and its 79 locked registry packages. Cargo reports license metadata with `cargo metadata --format-version 1 --locked`. The chosen upstream license option and copied source license/notice files are recorded in [the bundled third-party inventory](../LICENSES/THIRD-PARTY-NOTICES.md).

## Direct dependencies

| Crate | Version | Configuration |
|---|---:|---|
| `arrow-array` | `60.1.0` | `default-features = false`, `ffi` feature enabled |
| `arrow-schema` | `60.1.0` | `default-features = false` |
| `arrow-buffer` | `60.2.0` | Direct use of the already-locked bitmap iterators |
| `ethnum` | `1.5.2` | Signed 256-bit decimal coefficients in the engine, default features disabled |
| `rayon` | `1.12.0` | Call-owned pool and scoped native batch tasks |
| `regex-automata` | `0.4.19` | Thompson construction, syntax and Unicode with default features disabled |
| `pyo3` | `0.29.0` | `extension-module`; build enables `abi3-py311` |
| `licanius-core` | workspace | Internal Python-independent validation crate |

`Cargo.lock` resolves `arrow-data` and `arrow-schema` at `60.1.0`, and `arrow-buffer` at `60.2.0`. Producer libraries are not runtime dependencies. Python development pins are split across `requirements-build.txt`, `requirements-test.txt` and `requirements-dev.txt`.

## Locked registry packages

| Crate | Version | Declared license expression |
|---|---:|---|
| `ahash` | `0.8.15` | `MIT OR Apache-2.0` |
| `aho-corasick` | `1.1.5` | `Unlicense OR MIT` |
| `android_system_properties` | `0.1.6` | `MIT OR Apache-2.0` |
| `arrow-array` | `60.1.0` | `Apache-2.0 AND MIT` |
| `arrow-buffer` | `60.2.0` | `Apache-2.0` |
| `arrow-data` | `60.1.0` | `Apache-2.0` |
| `arrow-schema` | `60.1.0` | `Apache-2.0` |
| `autocfg` | `1.5.1` | `Apache-2.0 OR MIT` |
| `bitflags` | `2.13.2` | `MIT OR Apache-2.0` |
| `bumpalo` | `3.20.4` | `MIT OR Apache-2.0` |
| `bytes` | `1.12.2` | `MIT` |
| `cc` | `1.12.0` | `MIT OR Apache-2.0` |
| `cfg-if` | `1.0.5` | `MIT OR Apache-2.0` |
| `chrono` | `0.4.45` | `MIT OR Apache-2.0` |
| `const-random` | `0.1.20` | `MIT OR Apache-2.0` |
| `const-random-macro` | `0.1.18` | `MIT OR Apache-2.0` |
| `core-foundation-sys` | `0.8.7` | `MIT OR Apache-2.0` |
| `crossbeam-deque` | `0.8.8` | `MIT OR Apache-2.0` |
| `crossbeam-epoch` | `0.9.21` | `MIT OR Apache-2.0` |
| `crossbeam-utils` | `0.8.23` | `MIT OR Apache-2.0` |
| `crunchy` | `0.2.4` | `MIT` |
| `either` | `1.19.0` | `MIT OR Apache-2.0` |
| `ethnum` | `1.5.2` | `MIT OR Apache-2.0` |
| `find-msvc-tools` | `0.1.16` | `MIT OR Apache-2.0` |
| `futures-core` | `0.3.34` | `MIT OR Apache-2.0` |
| `futures-task` | `0.3.34` | `MIT OR Apache-2.0` |
| `futures-util` | `0.3.34` | `MIT OR Apache-2.0` |
| `getrandom` | `0.4.3` | `MIT OR Apache-2.0` |
| `half` | `2.7.1` | `MIT OR Apache-2.0` |
| `hashbrown` | `0.17.2` | `MIT OR Apache-2.0` |
| `heck` | `0.5.0` | `MIT OR Apache-2.0` |
| `iana-time-zone` | `0.1.65` | `MIT OR Apache-2.0` |
| `iana-time-zone-haiku` | `0.1.2` | `MIT OR Apache-2.0` |
| `js-sys` | `0.3.107` | `MIT OR Apache-2.0` |
| `libc` | `0.2.191` | `MIT OR Apache-2.0` |
| `libm` | `0.2.16` | `MIT` |
| `log` | `0.4.35` | `MIT OR Apache-2.0` |
| `memchr` | `2.8.3` | `Unlicense OR MIT` |
| `num-bigint` | `0.5.1` | `MIT OR Apache-2.0` |
| `num-complex` | `0.4.6` | `MIT OR Apache-2.0` |
| `num-integer` | `0.1.47` | `MIT OR Apache-2.0` |
| `num-traits` | `0.2.19` | `MIT OR Apache-2.0` |
| `once_cell` | `1.21.4` | `MIT OR Apache-2.0` |
| `pin-project-lite` | `0.2.19` | `Apache-2.0 OR MIT` |
| `portable-atomic` | `1.15.0` | `Apache-2.0 OR MIT` |
| `proc-macro2` | `1.0.107` | `MIT OR Apache-2.0` |
| `pyo3` | `0.29.0` | `MIT OR Apache-2.0` |
| `pyo3-build-config` | `0.29.0` | `MIT OR Apache-2.0` |
| `pyo3-ffi` | `0.29.0` | `MIT OR Apache-2.0` |
| `pyo3-macros` | `0.29.0` | `MIT OR Apache-2.0` |
| `pyo3-macros-backend` | `0.29.0` | `MIT OR Apache-2.0` |
| `quote` | `1.0.47` | `MIT OR Apache-2.0` |
| `r-efi` | `6.0.0` | `MIT OR Apache-2.0 OR LGPL-2.1-or-later` |
| `rayon` | `1.12.0` | `MIT OR Apache-2.0` |
| `rayon-core` | `1.13.0` | `MIT OR Apache-2.0` |
| `regex-automata` | `0.4.19` | `MIT OR Apache-2.0` |
| `regex-syntax` | `0.8.12` | `MIT OR Apache-2.0` |
| `rustversion` | `1.0.23` | `MIT OR Apache-2.0` |
| `shlex` | `2.0.1` | `MIT OR Apache-2.0` |
| `slab` | `0.4.12` | `MIT` |
| `syn` | `2.0.119` | `MIT OR Apache-2.0` |
| `syn` | `3.0.10` | `MIT OR Apache-2.0` |
| `target-lexicon` | `0.13.5` | `Apache-2.0 WITH LLVM-exception` |
| `tiny-keccak` | `2.0.2` | `CC0-1.0` |
| `unicode-ident` | `1.0.27` | `(MIT OR Apache-2.0) AND Unicode-3.0` |
| `version_check` | `0.9.5` | `MIT/Apache-2.0` |
| `wasm-bindgen` | `0.2.130` | `MIT OR Apache-2.0` |
| `wasm-bindgen-macro` | `0.2.130` | `MIT OR Apache-2.0` |
| `wasm-bindgen-macro-support` | `0.2.130` | `MIT OR Apache-2.0` |
| `wasm-bindgen-shared` | `0.2.130` | `MIT OR Apache-2.0` |
| `windows-core` | `0.62.2` | `MIT OR Apache-2.0` |
| `windows-implement` | `0.60.2` | `MIT OR Apache-2.0` |
| `windows-interface` | `0.59.3` | `MIT OR Apache-2.0` |
| `windows-link` | `0.2.1` | `MIT OR Apache-2.0` |
| `windows-result` | `0.4.1` | `MIT OR Apache-2.0` |
| `windows-strings` | `0.5.1` | `MIT OR Apache-2.0` |
| `zerocopy` | `0.8.66` | `BSD-2-Clause OR Apache-2.0 OR MIT` |
| `zerocopy-derive` | `0.8.66` | `BSD-2-Clause OR Apache-2.0 OR MIT` |

Licanius-authored code uses MIT under ADR-022. For dependencies with alternatives, the release bundle chooses MIT where available; mandatory `AND` terms remain, and packages without an MIT option use their declared license. In particular, the locked `r-efi` package uses its MIT option. This does not relicense third-party code: each package retains its own notices and license terms in the bundled inventory. The project license and copyright are also present in the repository root `LICENSE` and package metadata.
