# Phase 0.15 Node records and JSON benchmarks

A local synthetic comparison on an Apple M4 Pro Mac mini with macOS 26.7.3, 24 GiB RAM and Node 26.7.0. The verified release-profile npm candidate was built from `20b23dffe8a8de02c81666de9cd8acb211f48b84` with tarball SHA-256 `ae2c6fd7b5f6e7ccb50b8b9d5cd9c6b32b5a91dc52b02f8bb363c60b69d622c5`.

Ajv 8.20.0, Typia 12.2.1 and Zod 4.6.7 validate the same flat records with a UInt32 ID, a bounded Float64 score and a Boolean flag. The prepared-record cases start with JavaScript objects. The JSON cases start with identical UTF-8 byte views and include parsing. The peer JSON paths use `JSON.parse`, which collapses duplicate keys and integer versus decimal token spelling. The corpus has unique keys, safe integer IDs and fractional scores. Zod creates its normal parse output before the adapter extracts findings.

Three fresh processes per combination ran two warmups and five timed calls. All 480 timed calls matched the independent exact counts and ordered prefixes at cap 100. Each value below is the median of the three process medians in milliseconds.

| Input and workload | Licanius | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|
| Records, 100K valid | 95.12 | 3.09 | 0.78 | 7.76 |
| JSON, 100K valid | 21.39 | 14.24 | 11.45 | 19.56 |
| Records, 100K sparse | 95.84 | 3.77 | 1.56 | 8.50 |
| JSON, 100K sparse | 21.33 | 15.50 | 12.71 | 21.44 |
| Records, 100K dense | 96.96 | 4.86 | 8.14 | 112.07 |
| JSON, 100K dense | 22.23 | 16.62 | 18.71 | 124.64 |
| Records, 1M sparse | 957.05 | 36.21 | 13.79 | 86.21 |
| JSON, 1M sparse | 206.90 | 151.33 | 130.76 | 202.42 |

On sparse records, the Licanius route was slower than all three peers. It checked own data properties and staged each row before native validation. On 100K dense JSON, Licanius was faster than Zod and slower than Ajv and Typia. On 1M sparse JSON, Licanius was close to Zod and slower than Ajv and Typia.

The 1M sparse JSON run counted 2,006 failures. Licanius used 1,648,833 managed bytes for JSON and 4,417,696 for records across both measured row counts at cap 100. Median sampled process peak RSS for 1M sparse JSON was 89.3 MiB for Licanius, 513.7 MiB for Ajv, 527.6 MiB for Typia and 541.3 MiB for Zod. Samples include the runtime, retained input and transient work. RSS is distinct from managed workspace.

[Gzipped raw samples](phase-0.15-node-records-macos-arm64.json.gz) contain fixture digests, the verified report results, individual timings, RSS and invocation settings. Compressed SHA-256 is `1f187561439f9fbc2633b07aa6f5bef58184f6b213086cef0d60108e77d1c84a`. See the [benchmark setup](../../benchmarks/README.md#phase-015-node-records-and-json) for reproduction. This run covers a single local macOS ARM64 host.
