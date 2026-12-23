# Phase 0.15 Node records and JSON benchmarks

On 1 million rows with sparse failures, the optimized Licanius package took **132.67 ms for prepared records** and **47.00 ms for UTF-8 JSON**. The previous package took 957.05 ms and 206.90 ms on the same inputs. Licanius had the lowest JSON latency in each measured case. Typia was fastest on prepared valid and sparse records. Ajv was fastest on dense records.

## End-to-end time

Times are milliseconds from caller input through report extraction. Each entry is the median of three process medians. The range shows the lowest and highest Licanius process medians. The baseline column is the earlier Licanius package. The 5M case was added for this run.

| Input | Baseline | Licanius | Range | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Records, 100K valid | 95.12 | 13.54 | 13.49–13.58 | 3.09 | 0.74 | 7.71 |
| JSON, 100K valid | 21.39 | 4.80 | 4.53–4.82 | 13.95 | 10.52 | 19.06 |
| Records, 100K sparse | 95.84 | 13.61 | 13.57–13.62 | 3.55 | 1.52 | 8.37 |
| JSON, 100K sparse | 21.33 | 4.86 | 4.80–4.86 | 15.24 | 12.42 | 20.81 |
| Records, 100K dense | 96.96 | 15.80 | 15.66–15.97 | 5.00 | 8.02 | 111.57 |
| JSON, 100K dense | 22.23 | 7.92 | 7.83–8.00 | 15.84 | 18.96 | 122.60 |
| Records, 1M sparse | 957.05 | 132.67 | 130.28–137.00 | 36.22 | 13.67 | 84.24 |
| JSON, 1M sparse | 206.90 | 47.00 | 45.57–47.48 | 146.63 | 130.06 | 194.33 |
| Records, 5M sparse | — | 679.88 | 671.46–687.05 | 182.05 | 59.20 | 419.11 |
| JSON, 5M sparse | — | 238.28 | 234.55–239.51 | 757.33 | 636.99 | 1005.60 |

The flat schema requires a UInt32 ID of at least 1, a finite Float64 score from 0 through 100 and a Boolean flag. The 100K valid, sparse and dense fixtures have 0, 202 and 200,000 findings. The 1M and 5M sparse fixtures have 2,006 and 10,032. The independent oracle confirmed each of the 600 timed results, including validity, exact counts and the first 100 findings in order (all findings for smaller reports).

- **Prepared records** start with existing JavaScript objects. Licanius checks own data descriptors, packs flat Number, Boolean and null values into a reusable buffer, and applies Rust rules to each batch. Extra keys and other shapes use the general row reader. These measurements do not establish performance for nested, text or BigInt schemas.
- **JSON** starts with identical UTF-8 bytes. Licanius reads the bytes directly, matches keys in schema order and uses bounded number readers. The peer pipelines include `JSON.parse` and validation. Parsing into JavaScript objects loses duplicate keys and numeric token spelling. The corpus uses unique keys in schema order, safe integer IDs and fractional scores. Zod constructs its usual parsed values before the adapter extracts findings.

## Memory

At cap 100, Licanius reserved 4,548,768 managed bytes for records and 1,648,833 for JSON at all three sizes. Batch-eligible record schemas reserve an additional 128 KiB over the previous 4,417,696 bytes for the key list and 64 KiB cell buffer. JSON workspace was unchanged.

Each pair shows the median process RSS after warmup and the median sampled peak during timing in MiB. The external sampler targets a 1 ms interval and can miss brief peaks. RSS includes retained input, the runtime and transient allocations.

| Sparse input | Licanius | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|
| Records, 100K sparse | 91.4 → 106.4 | 94.9 → 95.6 | 88.9 → 125.2 | 112.1 → 112.5 |
| JSON, 100K sparse | 52.7 → 53.6 | 106.9 → 189.8 | 105.8 → 190.2 | 119.2 → 207.3 |
| Records, 1M sparse | 267.0 → 299.8 | 243.6 → 243.9 | 237.5 → 237.7 | 256.7 → 278.3 |
| JSON, 1M sparse | 88.2 → 89.1 | 427.2 → 513.5 | 425.7 → 527.7 | 435.9 → 544.7 |
| Records, 5M sparse | 1008.9 → 1009.2 | 1011.6 → 1011.8 | 1008.9 → 1009.4 | 1024.0 → 1050.0 |
| JSON, 5M sparse | 250.6 → 251.1 | 1375.6 → 1619.1 | 1589.8 → 1651.3 | 1368.9 → 1646.9 |

## Reproduction and artifacts

This synthetic comparison ran on one Apple M4 Pro Mac mini with 24 GiB RAM, macOS 26.7.3, Node 26.7.0 and Rust 1.96.0. The locked peers were Ajv 8.20.0, Typia 12.2.1 and Zod 4.6.7. The default suite used the same fixtures, harness, lockfile, environment and settings as the baseline. Each combination used three fresh processes in seeded order with two warmups and five timed calls per process. The 5M extension ran separately with identical settings.

Follow the [benchmark setup](../../benchmarks/README.md#phase-015-node-records-and-json) at the source commit below. Run the default suite and repeat with `--case rows:5000000:sparse:100` and a separate output path. The compressed files include individual timings, verified outputs, RSS, commands, package versions and fixture digests.

- Optimized release-profile npm package from `6eab3003636c8f45dd46884fa55a76093f236e67` with SHA-256 `06b380f57a67c5b0c434bfc33f7b3f666ea9537ebf31fe031a27dcefcb6afd49`.
- Baseline release-profile npm package from `20b23dffe8a8de02c81666de9cd8acb211f48b84` with SHA-256 `ae2c6fd7b5f6e7ccb50b8b9d5cd9c6b32b5a91dc52b02f8bb363c60b69d622c5`.
- [Baseline samples](phase-0.15-node-records-macos-arm64.json.gz) with compressed SHA-256 `1f187561439f9fbc2633b07aa6f5bef58184f6b213086cef0d60108e77d1c84a`.
- [Optimized samples](phase-0.15-node-records-optimized-macos-arm64.json.gz) with compressed SHA-256 `8bfbfcbb686cdec1f44a70cccffb06b635fa70fef5cd80807a1f7f3c92957809`.
- [5M samples](phase-0.15-node-records-optimized-5m-macos-arm64.json.gz) with compressed SHA-256 `225b4c5f896ea006aa7bc69dab3fe202017b144a2f28fafbfd00ab18ad7e96b2`.
