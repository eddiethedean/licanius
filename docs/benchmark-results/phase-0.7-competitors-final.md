# Phase 0.7 final-candidate competitor benchmarks

These comparisons use the final optimized candidate from commit `e8f7349ee739ef64bea4a6fe57e2f205efb6bfaf`, built with `maturin build --release --locked` on macOS ARM64 with CPython 3.11.14. The wheel SHA-256 is `ee5fd2d1df778e4aabbef92d543770d2672892dc9b96edbcfbdd6f3cb771c6e1`; its native module SHA-256 is `d9f7a7d71a2abeba9e4243d401fa4d18a929c4a8c5d8fe5b29f8d7b5c45b7f48`. Its wheel metadata remains 0.6.0 pending phase release.

For msgspec comparisons on the later forward-scanner build, see the [matched-result benchmarks](phase-0.7-optimization.md#matched-result-msgspec-benchmarks). The timings below preserve the public calls and output choices in the original competitor study.

Each case ran in three fresh processes with one warm-up and five measured calls per process. Tables report medians across 15 calls and min–max ranges. Schemas and input preparation were outside timed calls. PyArrow and Polars used one worker. The runner verified exact counts, capped details, or retained values before recording each case. Peer versions: Pydantic 2.13.4, pydantic-core 2.46.4, msgspec 0.20.0, PyArrow 23.0.1 and Polars 1.39.3.

![Final Phase 0.7 candidate compared with Python, JSON and Arrow validation peers](../benchmark-graphics/phase-0.7-competitors-final.png)

## Prepared Python dictionaries

The same 500K prebuilt dictionaries were validated in each route. Licanius returns a validation report; Pydantic and msgspec validate each row and discard their parsed values.

| 500K valid orders | Median | Min–max |
| --- | ---: | ---: |
| Licanius | 725.078 ms | 715.853–756.246 ms |
| Pydantic BaseModel | 2,827.761 ms | 2,751.785–2,871.956 ms |
| Pydantic TypedDict | 1,725.920 ms | 1,668.544–1,740.778 ms |
| msgspec | 412.678 ms | 403.904–546.885 ms |

Licanius was about 3.9× faster than BaseModel and 2.4× faster than TypedDict by median. msgspec was about 1.8× faster than Licanius on this valid-row case.

## Strict JSON report

Both routes consumed the same 341,000,001-byte JSON fixture, with 500 findings and the same first 100 ordered details.

| 500K orders | Median | Min–max |
| --- | ---: | ---: |
| Licanius native JSON | 2,259.690 ms | 2,202.833–2,396.680 ms |
| Python `json` decode + Licanius rows | 4,397.401 ms | 4,224.324–4,758.856 ms |

The decode-plus-validation route took 1.95× as long by median.

## Arrow quantity projection

| 500K orders, sparse failures | Median | Min–max |
| --- | ---: | ---: |
| Licanius quantity check | 72.661 ms | 71.410–73.281 ms |
| PyArrow | 2.677 ms | 2.390–3.306 ms |
| Polars | 17.503 ms | 17.034–21.173 ms |

This is a useful overhead comparison, not equivalent full-order validation: PyArrow and Polars scan the quantity projection, while Licanius also checks nested structure, nullability and list constraints. Polars includes conversion of the Arrow batch to a DataFrame.

## Retained JSON output

These 10K-row calls keep their results. Licanius returns a report and dictionaries; BaseModel and msgspec retain typed objects; TypedDict retains dictionaries. The verifier checks the outputs after timing.

| Route | Median | Min–max |
| --- | ---: | ---: |
| Licanius native JSON | 69.375 ms | 64.898–71.288 ms |
| Python `json` decode + Licanius | 52.871 ms | 48.425–56.983 ms |
| Pydantic BaseModel | 139.904 ms | 128.085–149.039 ms |
| Pydantic TypedDict | 50.079 ms | 48.594–54.850 ms |
| msgspec | 19.467 ms | 15.463–20.210 ms |

Native JSON normalization was 1.31× the latency of decode-plus-Licanius, 1.39× TypedDict, and 3.56× msgspec by median. These routes construct different output representations and should be read with that distinction in mind.

## Files and limits

The [raw benchmark result](phase-0.7-competitors-final.json) contains the command, artifact hashes, fixture hashes and per-process samples. The [earlier Phase 0.7 competitor suite](phase-0.7-competitors.md) covers more shapes and row counts but uses the pre-optimization candidate. The [optimization results](phase-0.7-optimization.md) compare the final candidate directly with that earlier candidate. Release gates remain pending.
