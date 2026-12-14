# Phase 0.7 nested competitor benchmarks

These local measurements cover the Phase 0.7 candidate on a shared macOS ARM64 host with 24 GiB of RAM and CPython 3.11.14. The candidate was built with `maturin build --release --locked` from `680e66f74a3b4646f5416bcbad94d041f84d6bce`. Its wheel still has 0.6.0 package metadata. The flat controls use the independently hash-verified published 0.6.0 wheel. Phase 0.7 release gates are pending.

Each engine and case ran in three fresh processes with one warm-up and five measured calls per process. Tables show pooled medians across the 15 calls. Arrow and Polars used one worker. Input preparation and schema or expression setup took place before timing, except for decoding explicitly included in a JSON route. Every call checked row and error counts, capped prefixes or returned output as applicable. The first retained-output call checked every row against independently specified expected values. Pinned peers were Pydantic 2.13.4, pydantic-core 2.46.4, msgspec 0.20.0, PyArrow 23.0.1 and Polars 1.39.3. NumPy 2.4.3 constructed the compact Arrow controls.

## Strict JSON with the same report

N-ORDER-10 uses two addresses and ten products per order. Every thousandth order fails at `products[9].quantity`. The 500K case contains 6.5 million logical model records and 341,000,001 bytes of unique-key JSON. Its SHA-256 is `3de35a889da8b86019e7a29ea594c30cc017062d43ee13539c930b10fcacf7cb`. Both paths returned the same 500 findings and the first 100 ordered details, starting at row 999 and ending at row 99,999. The two paths start from the same bytes and use the same compiled schema. The runner checks duplicate keys, an incomplete document and the row limit separately from the timing cases.

| Orders | Native JSON (ms) | Decode + rows (ms) |
| --- | ---: | ---: |
| 100 | 0.620 | 0.497 |
| 10,000 | 60.921 | 62.108 |
| 100,000 | 598.324 | 912.749 |
| 500,000 | 3,047.440 | 4,790.035 |

At 500K rows, native JSON took **3,047.440 ms** (min–max 2,995.859–3,137.888 ms), and Python decoding plus row validation took **4,790.035 ms** (min–max 4,607.675–5,097.371 ms). The decoded route took 1.57× as long by pooled median. The fixed pre-run criterion for this local comparison was exact report agreement, followed by latency and spread with no required speed multiplier.

## Prepared Python dictionaries

All peers receive the same prebuilt exact dictionaries. Licanius returns a report. Pydantic and msgspec validate one row at a time, discard the parsed values, and count rejected rows with a capped prefix of row indices. The fixtures have at most one deliberate finding per row, so the row decisions agree. Peer runs include exception construction on rejected rows. The tested field values fit the common numeric domain, including IDs above the JavaScript safe-integer limit and below the signed 64-bit maximum used by msgspec's bound.

| Case | Licanius (ms) | Pydantic BaseModel (ms) | Pydantic TypedDict (ms) | msgspec (ms) |
| --- | ---: | ---: | ---: | ---: |
| 100 valid | 0.180 | 0.544 | 0.324 | 0.078 |
| 10,000 valid | 19.598 | 55.830 | 33.348 | 8.148 |
| 100,000 valid | 195.104 | 570.716 | 340.890 | 84.693 |
| 500,000 valid | 979.537 | 2,825.396 | 1,755.202 | 424.718 |
| 10,000 sparse | 19.263 | 56.540 | 33.768 | 8.330 |
| 10,000 all invalid | 19.390 | 55.559 | 36.513 | 9.922 |
| 10,000 mixed | 19.327 | 56.130 | 33.509 | 8.246 |
| 10,000 escaped | 11.984 | 34.633 | 22.235 | 5.620 |

The mixed fixture rotates across an empty required product list, a malformed product container, a null shipping address and a late quantity failure. The escaped-text fixture also varies the product-list length and sets the optional billing address to null.

## Prepared Arrow

The full native run validates the complete nested order layout, including structs, lists, and lists of lists. The peer comparison uses a smaller Arrow batch containing only `products: list[struct<quantity: int64>]` with ten present products per row. PyArrow and Polars scan quantities and return exact counts and the first 100 failing coordinates. PyArrow derives coordinates from the fixed width, and Polars carries coordinates through its explode operation. Licanius includes Arrow import and structural, nullability and list-length checks. Polars converts the Arrow batch to a DataFrame before timing.

| Orders, sparse | Full Licanius (ms) | Quantity Licanius (ms) | Quantity PyArrow (ms) | Quantity Polars (ms) |
| --- | ---: | ---: | ---: | ---: |
| 100 | 0.084 | 0.022 | 0.013 | 0.073 |
| 10,000 | 6.209 | 1.473 | 0.188 | 0.308 |
| 100,000 | 62.865 | 14.598 | 1.135 | 2.721 |
| 500,000 | 315.896 | 74.550 | 3.076 | 18.613 |

## Retained normalized output

These calls retain their outputs. Licanius and the Pydantic TypedDict route produce dictionaries. BaseModel and msgspec retain typed objects, which the verifier converts to dictionaries after timing. Licanius also returns its report and reuses unchanged Python rows and subtrees when it can. The sparse string fixture changes one last-product quantity to `"1"` per thousand orders. The dense fixture makes that change in every order. Peer coercion is exercised on those shared values. Each peer has its own general coercion contract.

| 10K orders | Licanius (ms) | Decode + Licanius (ms) | Pydantic BaseModel (ms) | Pydantic TypedDict (ms) | msgspec (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| python · valid | 18.592 | — | 180.974 | 52.179 | 21.783 |
| json · valid | 97.294 | 58.709 | 142.572 | 50.924 | 20.145 |
| python · sparse strings | 18.775 | — | 178.392 | 52.521 | 21.888 |
| json · sparse strings | 96.690 | 58.546 | 144.996 | 52.399 | 20.597 |
| python · strings | 24.440 | — | 185.420 | 53.910 | 22.065 |
| json · strings | 96.521 | 64.477 | 139.766 | 50.077 | 20.240 |
| python · escaped | 11.820 | — | 82.038 | 31.579 | 12.592 |
| json · escaped | 58.544 | 36.152 | 76.344 | 32.973 | 13.234 |

For all four JSON output fixtures, decoding with the standard library and then calling Licanius returned the same report and dictionaries in less time than native JSON normalization. msgspec returned typed structs fastest among the measured JSON output paths.

## Workspace and inherited controls

Sampled RSS includes the runtime and input already present at call start. An external sampler polls at roughly 1 ms during the first call while the child process holds the result at return. RSS can miss transient allocations. Managed bytes are Licanius's reported workspace reservation. The raw measurements include input-ready RSS, sampled first-call peak, process high-water, prepared Arrow buffer size or raw JSON bytes where applicable, and the managed capacity breakdown.

| 500K primary | Managed bytes | Input-ready RSS (MiB) | Sampled peak RSS (MiB) | Sampled increase (MiB) |
| --- | ---: | ---: | ---: | ---: |
| Native JSON | 2,708,041 | 355.4 | 355.7 | 0.3 |
| Decode + rows | 911,536 | 355.7 | 2,706.0 | 2,350.3 |

At 100K, 1M and 5M compact rows, the managed workspace reservations stayed at 2,708,041 bytes for JSON, 911,408 bytes for Python, and 81,936 bytes for Arrow.

The compact synthetic controls reuse the same Python row and list where applicable. Arrow and JSON build equivalent logical values in their own physical representations. The suite also sweeps list widths 0, 1, 10, and 100 and list depths 1, 2, 8, and 15, with the root struct taking one schema level.

The flat controls were rerun after correcting the verifier to read the flat issue field and index. The raw evidence preserves both run commands and runner hashes.

| Flat route | Published 0.6.0 (ms) | Candidate (ms) | Median change |
| --- | ---: | ---: | ---: |
| JSON, 100 rows | 0.008 | 0.009 | +11.8% |
| Python, 100 rows | 0.007 | 0.007 | -1.8% |
| Arrow, 100 rows | 0.009 | 0.009 | -4.1% |
| JSON, 100,000 rows | 4.279 | 4.917 | +14.9% |
| Python, 100,000 rows | 3.567 | 3.792 | +6.3% |
| Arrow, 100,000 rows | 0.121 | 0.119 | -1.0% |

The 100K flat JSON case was 14.9% slower on the candidate in the first completed flat run and 10.1% slower on repeat. No flat case crossed the 15% investigation threshold in either run.

[Reproduction commands](../../benchmarks/README.md#phase-07-nested-competitor-benchmarks) · [Raw samples, fixture hashes and verification](phase-0.7-local.json) · [Phase 0.7 protocol](../phases/0.7.md#5-primary-benchmark-and-regression-controls)
