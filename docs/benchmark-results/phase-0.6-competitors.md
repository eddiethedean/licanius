# Flat JSON competitor benchmarks

The study measures the Licanius 0.6.0 candidate against direct typed JSON validators and columnar validation pipelines. Every path starts with the same raw JSON bytes for its workload. Parsing, validation, report construction, and any returned materialization are timed. Each typed or columnar path has its own output and error contract.

![Strict validation and retained-dictionary latency on 100,000 flat JSON orders](../benchmark-graphics/phase-0.6-competitors-macos-arm64.png)

## Strict validation

The plain orders contain a UInt64 ID starting at `9007199254740993`, a UInt16 quantity with minimum 1, and a Boolean. Text-heavy orders add a note alternating ASCII and escaped Unicode. The sparse fixture includes 200 quantity failures, starting at row 499. The late fixture puts one failure at row 99,999. Licanius returns the exact count and the first 100 findings.

| Path | 100K plain valid (ms) | 100K text valid (ms) | 100K sparse invalid (ms) | 100K last invalid (ms) | 500K text valid (ms) |
|---|---:|---:|---:|---:|---:|
| Licanius native JSON | 15.227 | 20.557 | 20.896 | 20.663 | 102.809 |
| stdlib JSON + Licanius rows | 26.014 | 39.503 | 39.621 | 38.869 | 200.731 |
| orjson + Licanius rows | 14.959 | 22.889 | 23.295 | 23.425 | 122.730 |
| Pydantic TypedDict | 25.402 | 31.595 | 34.103 | 34.305 | 165.532 |
| msgspec typed structs | 6.058 | 11.039 | 0.055 | 13.002 | 56.300 |
| Polars JSON + checks | 12.697 | 18.783 | 19.059 | 18.715 | 104.087 |
| orjson + PyArrow checks | 15.921 | 23.935 | 24.143 | 23.913 | 126.192 |
| Polars JSON + Pandera | 13.356 | 20.918 | 20.695 | 21.526 | 108.115 |
| orjson + Arrow + ProofFrame | 16.058 | 24.273 | 24.127 | 24.170 | 131.333 |

On the 100K valid text fixture, the paired median ratios for stdlib decoding plus row validation and orjson decoding plus row validation were **1.89×** and **1.12×**, respectively, relative to native JSON. Those three routes produce the same ordered report on these fixtures. Their document rejection semantics differ because the decoder pipelines collapse duplicate keys.

Pydantic materializes typed dictionaries on success and captures all errors in an exception on failure. The harness expands the exception into structured errors during verification after timing. msgspec materializes structs on success and stops at the first failure. The sparse and late msgspec results, therefore, measure time to rejection at different positions in the payload. The Polars and PyArrow compute pipelines enforce the quantity bound and field presence after a typed load. Pandera returns all findings and ProofFrame returns exact counts plus capped findings. All columnar pipelines carry their materialization cost in the timer. Fixture probes confirmed that the typed columnar loads accept fractional-form tokens for integer fields and ignore extra keys, so their timings describe a different contract. [Pydantic TypeAdapter](https://docs.pydantic.dev/latest/api/type_adapter/) · [Polars JSON reader](https://docs.pola.rs/api/python/stable/reference/api/polars.read_json.html) · [Pandera Polars integration](https://pandera.readthedocs.io/en/stable/polars.html) · [ProofFrame 0.7.2](https://pypi.org/project/proofframe/0.7.2/)

PyArrow's JSON reader accepts newline-delimited JSON. The PyArrow and ProofFrame paths here use orjson to read the same array as every other path and build an Arrow table within the timer. [PyArrow JSON input](https://arrow.apache.org/docs/python/json.html) · [orjson](https://github.com/ijl/orjson)

## Coercibility and retained output

The coercibility runs check whether quantities convert successfully. Licanius returns only a report. The typed peers build and return their values. The normalization runs retain complete canonical dictionaries on success, including conversion of msgspec structs to dictionaries and a UInt64 upper-bound guard. All successful dictionary outputs were checked for schema key order, value types, exact IDs, and Unicode text. The late-invalid case returns no normalized rows on the report paths.

| Coercibility path | 100K with 10% quantity text (ms) | 100K with 100% quantity text (ms) |
|---|---:|---:|
| Licanius native JSON | 21.094 | 21.507 |
| stdlib JSON + Licanius rows | 38.987 | 38.219 |
| orjson + Licanius rows | 23.545 | 25.409 |
| Pydantic TypedDict | 31.965 | 33.545 |
| msgspec typed structs | 11.031 | 11.270 |

| Normalization path | 100K already typed (ms) | 100K with 10% text (ms) | 100K with 100% text (ms) | 100K last invalid (ms) | 500K with 10% text (ms) |
|---|---:|---:|---:|---:|---:|
| Licanius native JSON | 31.184 | 30.895 | 31.166 | 33.403 | 154.340 |
| stdlib JSON + Licanius rows | 38.879 | 39.333 | 43.164 | 42.142 | 202.730 |
| orjson + Licanius rows | 22.295 | 23.782 | 29.894 | 26.718 | 124.329 |
| Pydantic TypedDict | 32.969 | 32.553 | 33.797 | 35.225 | 162.953 |
| msgspec + UInt64 guard + dictionaries | 19.467 | 19.415 | 19.811 | 13.152 | 101.126 |

At 100K rows with 10% string quantities, native Licanius normalized in **30.895 ms**. orjson plus Licanius rows took **23.782 ms** and the guarded msgspec dictionary route took **19.415 ms**. The same routes show the output cost at 500K. Their reported results describe this fixture and the compatibility probes below.

The untimed probes found contract differences beyond the benchmark fixtures. Pydantic's quantity-only coercion leaves Boolean fields strict and rejects integer Boolean inputs. msgspec's lax integer parser rejects the string `"003"` in this version. The direct msgspec struct path accepts integers above UInt64 when the upper-bound guard is absent. All measured decoder and parser alternatives accepted duplicate keys in the probe. Native Licanius rejected them. These observed differences limit the comparisons to the specific pinned adapters and inputs.

## Memory

The native 100K text report reserved **1,496,937 bytes** of managed scratch. The native 100K normalization case with 10% string quantities retained an estimated **30,751,293 bytes** of dictionary object graphs, measured separately from the native reservation. RSS below is a separate first-call process measurement at 0.5 ms sampling intervals. The baseline includes imported libraries, schema setup, and the input bytes. The sampler can miss transient allocations.

| 100K text valid route | Baseline RSS (MiB) | Sampled peak RSS (MiB) | Sampled increase (MiB) |
|---|---:|---:|---:|
| Licanius native JSON | 37.62 | 37.72 | 0.09 |
| stdlib JSON + Licanius rows | 37.72 | 77.91 | 40.19 |
| orjson + Licanius rows | 37.88 | 91.83 | 53.95 |
| Pydantic TypedDict | 45.77 | 121.47 | 75.70 |
| msgspec typed structs | 37.38 | 57.38 | 20.00 |
| Polars JSON + checks | 66.72 | 140.14 | 73.42 |
| orjson + PyArrow checks | 69.88 | 168.23 | 98.36 |
| Polars JSON + Pandera | 178.75 | 253.23 | 74.48 |
| orjson + Arrow + ProofFrame | 64.45 | 170.55 | 106.09 |

| 100K normalization with 10% text | Baseline RSS (MiB) | Sampled peak RSS (MiB) | Sampled increase (MiB) |
|---|---:|---:|---:|
| Licanius native JSON | 37.62 | 69.97 | 32.34 |
| stdlib JSON + Licanius rows | 37.73 | 80.58 | 42.84 |
| orjson + Licanius rows | 37.91 | 95.16 | 57.25 |
| Pydantic TypedDict | 46.14 | 121.78 | 75.64 |
| msgspec + UInt64 guard + dictionaries | 37.39 | 76.61 | 39.22 |

## Reproducibility

The benchmark ran on Apple M4 Pro, 24 GiB RAM, macOS-26.7.3-arm64-arm-64bit, and CPython 3.11.14. This is local synthetic evidence from a shared desktop. The one-minute system load average at setup was 2.9. Each path and scenario ran in three fresh processes with two warmups and five timed calls per process. The harness shuffles route order per round with seed 6001. It compiles schemas before timing when the interface exposes reusable schemas. Columnar paths use one worker. ProofFrame's public partition call compiles its contract within the timer. The RSS sample for each path comes from one separate fresh process. There are 12 scenarios, 240 timing processes, and 80 RSS processes.

The pinned peers were Pydantic 2.13.4, msgspec 0.20.0, orjson 3.11.8, Polars 1.39.3, PyArrow 23.0.1, Pandera 0.36.0, and ProofFrame 0.7.2. The installed CI wheel was `licanius-0.6.0-cp311-abi3-macosx_11_0_arm64.whl`, built from merge preview `144b23e11ac231a714640a51e2dfdd11315b4364`, with SHA-256 `6c4551308754afb01766dc7510e0f13917ca67984885275272aeb5939a828cd7`.

[Raw samples, fixture hashes, and compatibility probes](phase-0.6-competitors-macos-arm64.json.gz) · [Reproduction commands](../../benchmarks/README.md#06-competitor-benchmarks)

The raw archive SHA-256 is `6b14876d36ce5490e5610c2ec56c3d6874f8682e8578dd6cec61f79ca43a8020`.
