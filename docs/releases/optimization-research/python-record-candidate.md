# Python record candidate on macOS ARM64

The local candidate completed the 100,000-dictionary username and binary workload faster than Pydantic 2.13.4 in each of six fresh-process rounds, on both valid and 1%-invalid input. The host was an Apple M4 Pro Mac mini with macOS 26.7.3 and CPython 3.11.14. The candidate wheel SHA-256 was `886f984fabbda2c1bbc785d824f1b2e3ba93dd68191918248db30cd3d84a3d11`. These measurements apply to the local build. [Raw samples and installed wheel hashes](python-record-candidate-macos-arm64.json.gz) · [Published 0.5.0 study](../0.5.0-text-peers.md)

| Time for 100,000 prepared records (ms) | Repeated, valid | Repeated, 1% invalid | Distinct, valid | Distinct, 1% invalid |
|---|---:|---:|---:|---:|
| Published Licanius 0.5.0 | 14.37 | 14.25 | 14.20 | 14.28 |
| Local rebuild of release source | 14.41 | 14.28 | 14.25 | 14.21 |
| Bulk Unicode reads only | 11.73 | 11.63 | 11.47 | 11.41 |
| Compiled full-string DFA only | 8.28 | 8.28 | 8.37 | 8.39 |
| Combined candidate | **5.23** | **5.21** | **5.13** | **5.37** |
| Pydantic strict bulk TypedDict adapter | 10.09 | 11.63 | 10.04 | 11.64 |

Times are medians of six process medians. Each worker reused a compiled schema, ran two warmups and five timed calls, and checked every result after stopping the timer. The driver shuffled cases by round and rotated a seeded engine order through every position. The 36 configurations produced 1,080 timed calls. Pydantic returned fresh dictionaries for valid input and built an exception containing every failure for invalid input. Expanding the exception into dictionaries was outside the timer. Licanius returned a report for both inputs. On sparse input the verifier checked 1,000 failures, exact field and code counts, and the first 100 issues in row and field order. Its managed reservation was 98,794 bytes across all four input cases. This study measured elapsed time and managed reservations. [Oracle and peer adapters](../../../benchmarks/phase05_peers.py)

The original fixture cycles through 1,024 valid usernames. The distinct variant uses a different nine-character valid username per row and preserves the injected failures. On the original valid input the candidate's 30 individual calls covered 4.99–5.57 ms and Pydantic's covered 9.52–10.51 ms. On the original sparse input the ranges were 5.09–5.67 ms and 10.81–14.40 ms.

## Controls and tradeoffs

| Licanius control | Published | Candidate |
|---|---:|---:|
| 100K mixed-Unicode records, full regex | 154.86 ms | 56.59 ms |
| 100K mixed-Unicode records, search regex | 101.70 ms | 91.86 ms |
| 100K valid numeric records | 4.72 ms | 4.63 ms |
| 250K four-field binary records | 10.27 ms | 10.39 ms |
| 250K four-field empty-string records | 11.72 ms | 11.65 ms |
| Compile a full regex and two allowed values | 48.0 µs | 53.8 µs |

The compile control increased retained rule storage from 1,411 to 2,367 bytes. The binary-only control was 2.1% slower by the median within-round comparison. The search-mode control used the Thompson matcher. Corpus-wide throughput and production tail latency require additional workloads and hosts. [Execution and memory design](../../phases/0.5.md#post-release-python-record-candidate)

## Reproduction

Use the peer-study environment and the published wheel in its own site directory. Build each comparison wheel with `maturin build --release --locked -i /path/to/python`, then install it into a separate directory with `python -m pip install --no-deps --target /path/to/site /path/to/wheel`. The local baseline uses release commit `8196c04bb270910e142579253208a68e6b7a5cae`. Against that source, the Unicode-only build changes `crates/licanius-python/src/rows/text.rs`. The DFA-only build changes the core crate's manifest and its `pattern.rs`, `scalar_rules.rs`, and `schema.rs`. The combined build includes both changes. All use the same release profile, lockfile and stable ABI. [Benchmark environment](../../../benchmarks/README.md#05-text-and-binary-peer-study)

```sh
python benchmarks/python_record_candidates.py \
  --build published /path/to/published.whl /path/to/published-site \
  --build local-base /path/to/baseline.whl /path/to/baseline-site \
  --build bulk /path/to/bulk.whl /path/to/bulk-site \
  --build dfa /path/to/dfa.whl /path/to/dfa-site \
  --build candidate /path/to/combined.whl /path/to/combined-site \
  --output python-record-candidate.json.gz
```
