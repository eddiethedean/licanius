# Benchmark results

Compare caller-to-report time for the input you already have. For [CSV](#csv-validation-and-filtering), choose the measurement that includes the output you need.

The [0.18.0 collection measurements](releases/0.18.0.md#local-measurements) cover overlapping ListView ranges, map uniqueness, unions and inherited validation routes. The [0.17.0 candidate measurements](releases/0.17.0.md#local-measurements) cover Arrow views, offset controls, ignored columns and typed output. The [0.16.0 measurements](releases/0.16.0.md#local-measurements) cover validation, normalization and memory use in Python and Node.js at 100,000 to five million rows. The earlier studies below use separate fixtures and artifacts.

For encoded Arrow data, see the [0.19.0 results](releases/0.19.0.md) and the [0.20 development measurements](phases/0.20.md#local-verification). The latter use `e6ee7c44` on macOS ARM64 and include the [workload definitions](phases/0.20.md#json-and-dictionary-controls), [tensor sizing](phases/0.20.md#tensor-benchmark-limits) and [raw samples](phases/fixtures/0.20-local.json). Compare managed workspace, bytes copied, producer storage and sampled RSS separately. The [0.20.0 release measurements](releases/0.20.0.md#release-measurements) include paired repeats for five tensor cases.

## CSV validation and filtering

On the [0.21.0 candidate](releases/0.21.0.md#reference-host-measurements), validating one million plain orders took 75 ms in Python and 81 ms in Node.js. Returning all typed orders took 220 ms and 1.200 s respectively. Choose the row that includes the output your application needs.

### Checked CSV workflows

Each [synthetic file](phases/csv-reader.md#million-row-fixtures) contains one million orders. With the model prepared, timing starts before file open and includes the final report and requested result. Conversion and summaries were enabled, with at most 100 detailed findings. Each time is the median of 15 calls across three fresh processes on an Apple M4 Pro with 24 GiB of memory running macOS 26.7.3 ARM64.

The Python control uses `csv.DictReader` and Licanius records. The [Node control](phases/csv-reader.md#node-parser-control) uses `csv-parse@6.1.0` and Licanius records. Compare each runtime with its own control. The ratio is the median of the 15 paired control times divided by native times. Higher is better.

| Workflow | Runtime | Native (s) | Control (s) | Paired ratio |
|---|---|---:|---:|---:|
| Validate plain | CPython 3.11.14 | 0.075 | 0.813 | 10.96× |
| Validate quoted, 991 findings | CPython 3.11.14 | 0.109 | 0.882 | 8.07× |
| Normalize plain | CPython 3.11.14 | 0.220 | 2.031 | 9.23× |
| Normalize quoted | CPython 3.11.14 | 0.263 | 2.101 | 7.95× |
| Validate plain | Node.js 26.7.0 | 0.081 | 2.961 | 36.39× |
| Validate quoted, 991 findings | Node.js 26.7.0 | 0.117 | 2.996 | 25.61× |
| Normalize plain | Node.js 26.7.0 | 1.200 | 3.580 | 2.97× |
| Normalize quoted | Node.js 26.7.0 | 1.243 | 3.675 | 2.94× |
| Drain accepted bytes, 991 rejected | Node.js 26.7.0 | 0.139 | 3.209 | 23.06× |
| Drain accepted bytes, 500,000 rejected | Node.js 26.7.0 | 0.142 | 3.799 | 26.75× |

### Filtering into pandas

Both paths produced the same pandas 2.3.3 DataFrame. The stream filtered records before pandas parsed the accepted bytes. The whole-file path loaded all rows, then selected valid rows using Licanius Arrow. Each measurement includes DataFrame construction. Here the paired time ratio is **stream divided by whole-file time**, so lower is better.

![For 991 rejections, the stream and whole-file paths took 494 and 499 ms, with peaks of 207 and 285 MiB. For 500,000 rejections, they took 310 and 647 ms, with peaks of 176 and 250 MiB.](benchmark-graphics/phase-021-pandas.svg)

With 991 rejections, the paired time ratio was **0.990** and median sampled peak RSS fell **27.3%**. With 500,000 rejections the ratio was **0.479** and peak RSS fell **29.7%**. Each peak is the median of three separate fresh processes sampled about every millisecond. Sampling can miss short peaks. Process RSS includes producer storage and retained output outside the [managed workspace](guide/RESOURCES.md#csv-streams).

### Routing rejected records

With 500,000 rejections in a million orders, the time to first delivery was under one millisecond for each output below. Total time depended on how much work the consumer requested. The table gives medians in seconds, excluding disk writes. These workflows produce different results.

| Output | Python (s) | Node.js (s) |
|---|---:|---:|
| Original header and rejected CSV bytes | 0.137 | 0.149 |
| Rejected rows with positions, a diagnostic and original bytes | 1.753 | 2.308 |
| Every decision with original bytes, typed acceptances and rejection details | 2.325 | 4.553 |

The byte filter’s first delivery includes the first complete rejected record. For the other workflows, first delivery ends at the first rejection or event. The [slow-consumer investigation](phases/csv-reader.md#node-slow-consumer-investigation) shows how a destination that pauses can affect elapsed time.

The [reproduction commands](../benchmarks/README.md#reproduce-the-csv-performance-checks) and [raw samples](benchmark-results/phase-0.21-reference.json.gz) cover both bindings, including first delivery, complete drain, slow consumers and shared paths against 0.20.0. The [earlier development runs](phases/csv-reader.md#local-benchmark-results) and [research prototype](phases/csv-reader.md#prototype-evidence) have separate build identities and limitations.

## Node.js records and JSON

These local measurements used an Apple M4 Pro, macOS ARM64 and Node 26.7.0. Each number is a median of process medians in milliseconds, including report extraction at a cap of 100. Lower is faster. The results describe the indicated builds and workloads.

### Prepared JavaScript records

For 100,000 valid records with short strings, the fastest validator depended on the Unicode rule. With matched checks for unpaired surrogates, trusted Licanius took 0.740 ms and Typia took 0.921 ms. With the peers' original rules, Typia took 0.637 ms and trusted Licanius took 0.743 ms. Licanius checked Unicode in both runs.

| Unicode checks | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Matched | 82.920 | 0.740 | 3.134 | 0.921 | 7.558 |
| Original peer rules | 83.644 | 0.743 | 2.803 | 0.637 | 5.160 |

The default route inspects descriptors. [Trusted access](NODE_API.md#trusted-records) relies on the caller to guarantee stable plain data. Only use that column if the guarantee holds. Build `c80d93f0` used five processes, 50 warmups and 15 measured calls per process. [Process ranges, sparse failures, distinct strings and raw samples](benchmark-results/phase-0.15-node-records-macos-arm64.md#four-row-unicode-checks)

### UTF-8 JSON

![Time for one million JSON rows with sparse failures in milliseconds. Licanius 47.00, Ajv 146.63, Typia 130.06 and Zod 194.33.](benchmark-graphics/phase-0.15-json.svg)

For one million rows with sparse failures, Licanius scanned the original bytes. Peer pipelines included `JSON.parse`. All used the same bytes with unique keys and checked exact counts and ordered findings. Trusted mode does not apply to JSON. This earlier study used `6eab3003`, three processes, two warmups and five measured calls per process. The Licanius process medians ranged from 45.57 to 47.48 ms.

[JSON results and sampled RSS](benchmark-results/phase-0.15-node-records-macos-arm64.md#earlier-default-records-and-json-comparison) · [Reproduction instructions](../benchmarks/README.md#phase-015-node-records-and-json) · [Arrow IPC and table measurements](phases/0.15.md#local-candidate-evidence)

## Python 0.15.0 records and JSON

On 500,000 numeric rows with one failing row per thousand, the local 0.15.0 build took **32.1% less time for prepared records** and **39.3% less for JSON bytes** than 0.14.0. Text workloads differed by reader. Prepared text records took 23.1–37.9% less time, while JSON text took 1.9–3.5% longer. At 100,000 rows, the largest slowdown was 4.1% for JSON with distinct ASCII values.

![Sparse numeric records took 10.782 and 7.323 ms, sparse numeric JSON took 41.877 and 25.422 ms, and multilingual JSON took 26.263 and 27.182 ms on 0.14.0 and the local 0.15.0 build respectively.](benchmark-graphics/phase-0.15-python-readers.svg)

Each cell shows milliseconds per call at 500,000 rows, from 0.14.0 to 0.15.0. Lower is faster.

| Input | Python records | UTF-8 JSON |
|---|---:|---:|
| Valid numeric | 10.747 → 7.274 | 41.708 → 25.357 |
| Sparse numeric failures | 10.782 → 7.323 | 41.877 → 25.422 |
| Dense numeric failures | 11.701 → 9.850 | 40.363 → 24.532 |
| Repeated ASCII | 24.828 → 16.053 | 19.206 → 19.579 |
| Distinct ASCII | 29.307 → 18.187 | 18.908 → 19.339 |
| Multilingual text | 27.215 → 20.921 | 26.263 → 27.182 |
| Single integer in a list | 20.912 → 20.666 | 22.180 → 16.701 |

The comparison used [verified 0.14.0 wheels](releases/0.14.0.md#publication) and local release wheels from [`66215f8b`](https://github.com/eddiethedean/licanius/commit/66215f8b6e9ae4547736135d69d6bab2dfc4267f) on an Apple M4 Pro running macOS 26.7.3 with CPython 3.11.15. Each result is the median of three fresh process medians with three warmups and nine measured calls per process. The strict, single-worker call includes reader creation and report construction. Schema compilation, input preparation and normalization are outside the timings. JSON starts with compact UTF-8 bytes. Records start with dictionaries.

Each failing numeric row has two violations. At 500,000 rows the sparse case counted 1,000 issues and kept the first 100. The numeric workloads used 32,947 managed bytes for records and 1,480,812 for JSON on both builds and at both sizes. Managed workspace excludes input objects and process RSS. Small timing differences can reflect local variation.

[All 28 comparisons, raw timings, process ranges, p90 and wheel hashes](benchmark-results/phase-0.15-python-readers-macos-arm64.json.gz) · [Reproduce the Python comparison](../benchmarks/README.md#phase-015-python-records-and-json)

## 0.14.0 contract and columns benchmarks

The Python-list study measures 19 routes from the same three lists, including conversion during each call. On one million rows with 244 failed cells, Licanius Columns returned the exact count in 6.72 ms and Polars expressions took 12.63 ms, including DataFrame construction. [Python-list charts, timings and methodology](benchmark-results/phase-0.14-columns-peers.md)

The optimized macOS ARM64 wheels from `971ab344` passed the original C6 matrix. For the one-million-row flat quantity fixture, validation took 2.30 ms with columns, 4.76 ms with prepared records and 54.01 ms when timing the conversion to records. This fixture retains the first 100 findings. Columns stayed within the matching records workspace budget in all 384 comparisons, with 33 bytes to spare in the tightest case. [Optimized C6 timings and workspace checks](releases/0.14.0.md#rerun-after-the-columns-optimizations) · [Raw C6 results](benchmark-results/phase-014-c6-columns-optimization-macos-arm64.json)

### Earlier candidate comparison

The installed 0.14.0 candidate wheels from `d2199526` matched 244 findings and the complete cap-100 prefix across four routes for both one-million-row fixtures. Timings on Apple M4 Pro with CPython 3.11.14 are medians of three process medians with five timed calls per process.

| Input and route | Flat sparse validation | Nested sparse validation |
|---|---:|---:|
| Prepared records, published 0.13.0 | 4.611 ms | 159.913 ms |
| Prepared records, 0.14.0 candidate | 4.647 ms | 157.921 ms |
| Prepared columns, 0.14.0 candidate | 13.602 ms | 182.383 ms |
| Prepared Arrow, 0.14.0 candidate | 0.257 ms | 52.689 ms |
| Columns transposed during the records call, 0.14.0 candidate | 59.004 ms | 365.611 ms |

![Nested order validation took 157.9 ms for prepared records, 182.4 ms for prepared columns, 52.7 ms for prepared Arrow and 365.6 ms with caller transposition.](benchmark-graphics/phase-0.14-c6-nested.png)

For nested validation, columns used 57,568 managed bytes at 100,000, 1 million and 5 million rows. Records used 68,272 managed bytes at those sizes. The archive tracks the costs of the prepared inputs, normalized output and sampled process RSS separately from managed workspace. It also records artifact export, load and first-report timings. [Complete C6 archive](benchmark-results/phase-014-c6-complete-macos-arm64.json) · [C6 workspace checks and earlier comparisons](releases/0.14.0.md#columns-workspace-and-the-original-c6-limit) · [Reproduction](../benchmarks/README.md#phase-014-contracts-and-columns)

## 0.13.0 reader benchmarks

The published 0.13.0 wheels ran one million sparse nested Python records 23.3% faster than 0.12.2 on Apple M4 Pro with CPython 3.11. The same workload ran 16.9–25.1% faster on two Linux jobs. These are paired median changes. For unchanged single-field normalization at 65,536 rows, the final wheels took 9.4% longer on the EPYC 7763 job and 7.7% longer on the EPYC 9V74 job. The 0.13.0 call returns independent dictionaries. [Release-commit measurements](releases/0.13.0.md#release-commit-measurements) · [Known performance differences](releases/0.13.0.md#known-performance-differences)

The chart below shows earlier Linux candidate runs, when both measured unchanged-record sizes crossed the 15% investigation threshold. [Earlier Linux measurements](releases/0.13.0.md#linux-x86_64-benchmarks)

![Two earlier Linux candidate comparisons with unchanged-record normalization above the 15% investigation line.](benchmark-graphics/phase-0.13.0-linux-review.svg)

## 0.12.1 adapter comparison

The published Apple Silicon wheels were compared with 0.11.0 on the same host. The release record covers warm call measurements, managed workspace, separately sampled process RSS, and the follow-up on empty, wide Arrow text schemas. [0.12.1 timings and raw measurements](releases/0.12.1.md#macos-arm64-benchmarks) · [Earlier 0.12.0 candidates](releases/0.12.0.md)

## 0.11.0 ordered Arrow datasets

The installed macOS ARM64 candidate checked 1M ordered events in **43.258 ms** with one worker. The call checked sequence continuity and the count and sum for each of 1,000 groups. It reported 259 issues and retained the first 100. The same schema reserved **61,368 managed bytes** at 100K, 1M and 5M rows. [Timing and RSS methodology](releases/0.11.0.md#benchmark-evidence) · [Raw measurements](benchmark-results/phase-0.11.0-qualification-macos-arm64.json) · [Reproduction commands](../benchmarks/README.md#phase-011-ordered-arrow-datasets)

![Ordered Arrow scan times at 100K, 1M and 5M rows were 4.240, 43.258 and 213.415 milliseconds. Managed workspace stayed at 61,368 bytes.](benchmark-graphics/phase-0.11.0-workspace.svg)

## Phase 0.10 typed predicates

The installed macOS ARM64 candidate checked one million prepared Arrow orders with four items each in a median of **276.725 ms**. It counted 244 findings and retained the first 100. Managed workspace held at **91,048 bytes** across 100K, 1M and 5M orders with one requested worker and cap 100. [Recorded timings and managed workspace](releases/0.10.0.md#benchmark-evidence) · [Reproduction commands](../benchmarks/README.md#phase-010-typed-predicates)

![Bar charts of elapsed time and managed workspace at 100K, 1M and 5M Arrow orders. Workspace is 91,048 bytes at all three sizes.](benchmark-graphics/phase-0.10.0-workspace.png)

## 0.9.0 Arrow text conversion

On the macOS ARM64 qualification wheel, one worker checked 1M prepared UTF-8 rows against UInt64 in **20.136 ms** median with 1,000 findings and a cap of 100. The valid companion workload returned a typed Arrow table in **48.247 ms** median. Both calls reserved **57,081 managed bytes** at 100K, 1M, and 5M rows. The table's converted buffers were accounted separately. [Workloads, peer controls and raw measurements](releases/0.9.0.md#local-benchmark-evidence)

The Python record follow-up normalized 100K dictionaries containing Date32, UTC timestamp, and Decimal256 strings in **76.748 ms**, down from **163.041 ms** on the previous candidate. Report-only checking took **19.560 ms**. [Profile and three-version record comparison](releases/0.9.0.md#python-record-normalization)

## 0.8.1 Python ledger

The benchmarked release candidate checked one million prepared Python dictionaries with exact UTC timestamps and Decimal256 amounts. The installed-wheel comparison matches the complete counts and ordered sample of published 0.8.0 and reserves 33,458 managed bytes. [Timings, memory, and raw results](releases/0.8.1.md#performance-qualification)

## Phase 0.8 candidate ledger

The installed macOS ARM64 candidate validated the 1 million-row Timestamp and Decimal256 ledger in a median of 4.731 ms. The exact report counted 2,000 findings. Managed workspace was 56,792 bytes at 100K, 1M, and 5M rows. [Performance qualification, DataFusion comparison, and raw measurements](releases/0.8.0.md#performance-qualification)


## Choose a comparison

| Your pipeline | Evidence to consult | Work to match |
|---|---|---|
| Validate one prepared JSON document | [Flat JSON](#06-flat-json-benchmarks) | Start from the same bytes. Compare full issue counting and the same retained prefix. Include decoding in any decode-and-validate baseline. |
| Return typed or normalized Python objects | [JSON competitors](benchmark-results/phase-0.6-competitors.md) or [row coercion](#optional-coercion) | Match materialized output and failure behavior. Time report-only work separately. |
| Validate already-decoded dictionaries | [Python records](#051-python-record-benchmarks) | Start with the same records. Keep input preparation, exact summaries, and error retention visible. |
| Validate a prepared Arrow table or stream | [Arrow workloads](#arrow-peer-benchmarks) and [encoded Arrow](#encoded-arrow-and-large-reports) | Match physical layout, producer conversion, workers, and report options. |
| Convert Arrow UTF-8 into typed columns | [Arrow text conversion](#090-arrow-text-conversion) | Compare report-only and typed output separately. Match the token grammar, null policy, and failure reporting. |
| Set memory and concurrency limits | [Benchmark your pipeline](guide/BENCHMARK_PIPELINE.md) | Record producer bytes, managed reservation, retained output, and sampled RSS separately. |

Start with the newest evidence that matches your input and output contract. The archive includes older releases, candidate runs, and comparisons with different work, such as fail-fast validation. Use those cases to understand the tradeoffs of each contract. Keep the versions, host, validation options, and measurement boundary with every number you cite.

<div class="lc-doc-cards" markdown="block">

-   **Licanius 0.7.0 candidate measurements**

    Nested Python and Arrow validation, native nested JSON, and explicit normalization on a shared macOS ARM64 host.

    [Installed 0.7.0 wheels, raw samples and comparisons](releases/0.7.0.md#installed-wheel-measurements) · [Matched-result msgspec benchmarks](benchmark-results/phase-0.7-optimization.md#matched-result-msgspec-benchmarks) · [Earlier competitor benchmarks](benchmark-results/phase-0.7-competitors-final.md) · [Optimization results](benchmark-results/phase-0.7-optimization.md)

-   **Licanius 0.6.0**

    Native flat JSON from UTF-8 bytes, measured against JSON decoding followed by strict row validation.

    [Compare JSON validation paths](#06-flat-json-benchmarks) · [Read the release evidence](releases/0.6.0.md)

-   **Licanius 0.5.0**

    Text and binary scans, worker scaling, regex and membership workloads, and comparisons to the published 0.4.0 wheel.

    [Explore text and binary workloads](#text-and-binary-workloads) · [Read the candidate evidence](releases/phase-0.5-candidate.md)

-   **Licanius 0.4.0**

    Matched flat and encoded Arrow layouts, large diagnostic caps, and managed workspace at increasing row counts.

    [Compare encoded Arrow layouts](#encoded-arrow-and-large-reports) · [Read the release evidence](releases/0.4.0.md)

-   **Licanius 0.3.0**

    Native worker scaling, exact summaries, paired AVX2 and portable measurements, and the 100M-row stress case.

    [Compare Arrow validation peers](#arrow-peer-benchmarks) · [Read the release evidence](releases/0.3.0.md) · [Browse the 0.3.0 data](benchmark-graphics/phase-0.3.0-explorer.html)

-   **Published 0.2.0**

    Arrow, strict Python records, coercion, and native DataFrame comparisons. The explorer supports keyboard navigation and CSV downloads.

    [Explore 0.2.0 results](benchmark-graphics/phase-0.2.0-branded-lines-explorer.html)

</div>

## 0.6 flat JSON benchmarks

In the optimized 0.6.0 candidate, the native JSON path for one million orders with 1,000 findings took **86.992 ms** median. Python decoding plus strict row validation took **552.791 ms**. Both paths start with the same UTF-8 bytes and return exact counts and the same cap of 100. Sampled RSS, normalized output, and the typed peer controls appear in the [release record](releases/0.6.0.md#linux-x86-64-performance).

![Primary strict JSON latency and managed workspace across three input sizes](benchmark-graphics/phase-0.6.0-optimized-flat-json.png)

The competitor study adds Pydantic and msgspec, faster decoder baselines, and end-to-end columnar pipelines. It measures coercibility checks and retained normalized dictionaries separately. [Flat JSON competitor study](benchmark-results/phase-0.6-competitors.md) · [Paired optimization benchmarks](benchmark-results/phase-0.6-json-optimization.md)

## 0.5.1 Python record benchmarks

On Apple M4 Pro, the installed 0.5.1 candidate used 19%–56% less wall time than Pydantic 2.13.4 by paired median across eight cases. Each case used 100,000 prepared dictionaries. Licanius returned an exact summarized report with cap 100. Pydantic returned dictionaries on valid input and built an exception containing all 1,000 errors on sparse input. [Workloads, controls and raw samples](releases/0.5.1.md#apple-m4-pro-performance)

![Median wall time for Licanius 0.5.0, the Licanius 0.5.1 candidate, and Pydantic 2.13.4 across eight prepared-record cases](benchmark-graphics/phase-0.5.1-python-records.png)

The published-wheel rerun includes the eight Pydantic cases and the full six-peer study for Arrow and prepared Python dictionaries. [Published 0.5.1 peer results](releases/0.5.1-text-peers.md)

## Text and binary workloads

The 0.5 release candidate with payload-aware UTF-8 scheduling was measured on macOS ARM64 with PyArrow 23.0.1. The plots compare one million prepared Arrow rows with a text field and a binary field, a 1% injected invalid row rate, exact summaries, and a cap of 100. The checks cover Unicode code-point length, literal containment, and binary byte length. Each latency is the median of three fresh-process medians.

![One-worker median validation time on one million rows. Short ASCII took 29.2 ms, mixed Unicode took 136.1 ms, and skewed lengths took 106.2 ms.](benchmark-graphics/phase-0.5.0-variable-width.png)

On the same one-million-row mixed-Unicode batch, four requested and effective workers completed the scan in **37.901 ms**. With one requested worker and the same schema, cap, and summary setting, the mixed-Unicode workload reserved **56,504 bytes** of managed workspace at 100K, 1M, and 5M rows. Producer buffers and sampled process RSS are reported in the evidence. [Artifact hashes, raw timings, and memory](releases/phase-0.5-candidate.md#release-candidate-with-payload-aware-scheduling) · [Reproduction commands](../benchmarks/README.md#phase-05-variable-width-scalars)

A follow-up on the published wheel compares mixed Unicode and binary checks, Arrow regex and allowlists, and strict Python records with six peer libraries. [Published-wheel peer results](releases/0.5.0-text-peers.md)

## Encoded Arrow and large reports

Licanius 0.4.0 validates dictionary and run-end layouts directly. The versioned macOS ARM64 wheel was measured on an Apple M4 Pro with PyArrow 23.0.1. The layout comparisons use equivalent prepared input, one requested worker, exact summaries, and cap 100. Each result is a median of three fresh-process medians.

![Median validation time by Arrow layout for the 0.4.0 wheel on all-valid and mixed-failure data](benchmark-graphics/phase-0.4.0-layout-latency.png)

[Open the full-size chart (PNG)](benchmark-graphics/phase-0.4.0-layout-latency.png)

For 20 million valid logical rows represented by 1,000 runs, validation took **0.014 ms** with run-end storage and **7.281 ms** with prepared flat storage. Producer buffers occupied 12,000 and 160,000,000 bytes, respectively. On five million valid rows with 32 dictionary values, the encoded column used 10,000,256 bytes and took **1.179 ms**. The flat equivalent used 40,000,000 bytes and took **1.812 ms**.

For one million all-invalid flat rows at cap 100,000, 0.4.0 took **29.854 ms** and reserved **1,600,608 bytes** of managed workspace. The published 0.3.0 wheel took **971.667 ms** and reserved **55,600,304 bytes**. Both counted three million failures and kept the same 100,000 details.

The full matrix covers slices, chunked input, cache controls, and one to eight requested workers. It records managed workspace, producer buffers, Python report objects, and sampled RSS separately. [Versioned wheel results and raw data](releases/0.4.0.md#versioned-wheel-benchmarks) · [Reproduction commands](../benchmarks/README.md#phase-04-encoded-arrow-and-report-quotas)

The release record also preserves the [original layout study](releases/0.4.0.md#encoded-layout-measurements) and the [prototype comparison](releases/0.4.0.md#prototype-performance-catch-up).

## Arrow peer benchmarks

This follow-up benchmarks the published Licanius 0.3.0 macOS ARM64 wheel on an Apple M4 Pro. Each tool starts with the same prepared Arrow table. It has three required columns (`UInt64` employee ID, `UInt8` age, and `Float64` salary) with inclusive ranges and finite salaries. The valid case has five million rows. The sparse case has one million rows with 10,000 out-of-range IDs.

![Grouped bar chart of one- and four-worker latency for Licanius, Pandera, ProofFrame, PyArrow Acero, and Polars on five million valid Arrow rows](benchmark-graphics/phase-0.3.0-arrow-peer-workers.png)

Each number is the median of three fresh-process medians in milliseconds. The labels refer to configured or requested workers. Pandera has separate rows for whole-table and sliced execution. The chart pairs the fastest Pandera path measured at each setting.

| Validation path | 5M valid, 1 worker | 5M valid, 4 workers | 1M sparse, 1 worker | 1M sparse, 4 workers |
|---|---:|---:|---:|---:|
| Licanius 0.3.0 | 1.761 | 0.874 | 0.406 | 0.405 |
| Pandera 0.36.0 with Polars, whole table | 3.664 | 4.015 | 1.431 | 1.571 |
| Pandera 0.36.0 with Polars, four slices | 5.060 | 3.795 | 2.984 | 3.136 |
| ProofFrame 0.7.2, partition API | 20.722 | 5.768 | 4.210 | 1.432 |
| ProofFrame 0.7.2, separate slice checks | 20.941 | 5.918 | 4.414 | 1.606 |
| PyArrow 23.0.1, Acero | 19.232 | 7.321 | 3.838 | 1.446 |
| Polars 1.39.3, native expressions | 20.178 | 9.006 | 2.558 | 2.032 |

### What changed with four workers

- **ProofFrame** hands four zero-copy Arrow slices to `check_partitions(..., threads=workers)` at both settings. Four threads reduced the valid case to 5.768 ms with about 3.9 CPU-seconds per wall-second. The separate-slice alternative executes four `check(..., threads=1)` calls, adds the exact counts, and retains a capped sample for the measured row-local rules. [ProofFrame partition API](https://github.com/emirhuseynrmx/proofframe#dataset-level-rules-and-partitions)
- **PyArrow** runs an Acero plan that projects invalid-cell indicators and sums them across four Arrow batches. The timer includes making the batch wrappers and executing the plan with `use_threads=True` and a CPU pool of one or four threads. The four-thread valid run used about 3.5 CPU-seconds per wall-second. The preregistered release benchmark used eager PyArrow compute. [Acero execution options](https://arrow.apache.org/docs/python/generated/pyarrow.acero.Declaration.html)
- **Polars** imports the prepared table and counts invalid cells with native expressions. The harness sets `POLARS_MAX_THREADS` before starting each fresh process. [Polars thread pool](https://docs.pola.rs/api/python/stable/reference/api/polars.thread_pool_size.html)
- **Pandera** uses its Polars backend with strict ordered schemas. Four concurrent slices improved valid latency over processing the same four slices serially. In the chart run, the fastest valid and sparse Pandera calls used one worker on the whole table. The slice wrapper evaluates each shard independently, so its result applies to the row-local checks used here. [Pandera Polars backend](https://pandera.readthedocs.io/en/v0.36.0/polars.html)
- **Licanius** uses the native workers requested through `validate_many`. Four workers reduced the latency on five million valid rows. The one-million-row sparse case had nearly identical latency at both settings.

Licanius and ProofFrame report exact counts with up to 100 details. Acero and Polars return exact invalid-cell counts. Pandera checks the schema and values and raises on the first failing check in each call. The sparse fixture has failures in just one field, so the timed harness can verify the number of reported failures. The adapters have different output contracts.

The timer includes Arrow import for Polars-based paths, slice creation where used, ProofFrame contract compilation, and result work. Input construction and verification are outside the timer. These are in-memory local timings with no peer RSS sampling. See the [measurement protocol](PERFORMANCE.md#post-release-arrow-peer-protocol) for the full scope.

A verification repeat measured 3.979 ms for four Pandera slices and 4.336 ms for whole-table Pandera with one worker. The order of these two valid-data paths changed between runs. For the sparse case, whole-table Pandera with one worker was fastest in both runs.

[Raw timing and CPU data](releases/0.3.0-arrow-peer-workers.json) · [Verification repeat](releases/0.3.0-arrow-peer-workers-repeat.json) · [Reproduction commands](../benchmarks/README.md#03-arrow-peer-worker-study)

## Bulk Python records with Pydantic

The existing Pydantic batch baseline builds a strict `TypeAdapter(list[BaseModel])` once and reuses it for all timed `validate_python` calls. The follow-up also measures a strict `TypeAdapter(list[TypedDict])` and the same adapter with `FailFast()` on the outer list. All three adapters use native numeric field constraints. [Pydantic performance guidance](https://pydantic.dev/docs/validation/latest/concepts/performance/)

Each case starts with 500,000 prepared employee dictionaries. The sparse case puts an out-of-range ID in every 100th record. The late-failure case puts the same defect in the final record only. Times are median latency in milliseconds across three fresh-process medians.

| Validation path | All valid | 1% invalid, first at row 99 | Final row invalid |
|---|---:|---:|---:|
| Licanius bounded report | 26.305 | 25.871 | 26.089 |
| Pydantic list of BaseModel instances | 333.637 | 229.536 | 232.845 |
| Pydantic list of TypedDict dictionaries | 115.663 | 124.651 | 122.833 |
| Pydantic list of TypedDict dictionaries with FailFast | 121.346 | 0.033 | 122.251 |

The retained `TypedDict` path validated the valid list about **2.9×** as fast as the retained `BaseModel` path in this run. It returned a new list of new dictionaries. Licanius examined all rows, returned an exact count and kept up to 100 error details while preserving the input dictionaries.

`FailFast` raised on the first invalid item. It only checked the first 100 items in the sparse case and reached the last item in the late-failure case. The ordinary Pydantic adapters reported all 5,000 sparse failures through `ValidationError`, with the record index and field in each error location. The benchmark verifies the error records outside the timer.

Run context was an Apple M4 Pro, macOS ARM64, CPython 3.12.13, the published Licanius 0.3.0 wheel, Pydantic 2.13.4 and pydantic-core 2.46.4. Each process reused its prepared list and compiled schema for two warmups and five samples. The samples cover native field constraints and already decoded records. Raw JSON parsing and per-item Python wrap callbacks are separate workloads.

[Raw timings and verification](releases/0.3.0-pydantic-bulk-macos-arm64.json) · [Reproduction commands](../benchmarks/README.md#03-pydantic-bulk-python-records)

## Historical 0.2.0 comparisons

### Measurement context

The original Arrow and Python-row results below come from a local, hardened release-profile 0.2.0 pre-publication benchmark run against the actual 0.1.0 wheel downloaded from PyPI: Apple M4 Pro Mac mini, 24 GiB RAM, macOS 26.7.3, CPython 3.11.14, one configured worker. Timings are medians of three fresh process medians, with two warmups and five calls each. Input creation and schema compilation are outside the timer. Each RSS figure is a separate first-call sample with external 0.5 ms polling. An earlier independent [Linux VM run](releases/0.2.0-linux-peer-matrix.json) also measured the pre-hardening manylinux wheel; the figures below are specifically from the Mac.

Expanded DataFrame and data-quality comparisons use separate matched runs on the same host, as described below. The headline facts are computed from their corresponding raw peer matrices. The static charts connect measured row counts only, using clearly labeled logarithmic axes where the ranges differ substantially. For mouse-hover comparisons and exact values by size, [open the interactive benchmark explorer](benchmark-graphics/phase-0.2.0-branded-lines-explorer.html). The static graphics and numerical tables are readable without JavaScript; the project README highlights the Arrow speed and memory results.

## Arrow runtime

![Arrow validation runtime across measured row counts](benchmark-graphics/phase-0.2.0-branded-lines-arrow-runtime.png)

| Prepared Arrow workload | Licanius 0.1 | Licanius 0.2.0 build | PyArrow compute | Polars expressions |
|---|---:|---:|---:|---:|
| 100K valid rows | 1.014 ms | **0.041 ms** | 0.402 ms | 0.638 ms |
| 1M valid rows | 10.406 ms | **0.351 ms** | 3.522 ms | 2.420 ms |
| 1M invalid rows (3M failed cells) | 11.055 ms | **0.379 ms** | 3.615 ms | 2.284 ms |
| 5M valid rows | 52.184 ms | **1.728 ms** | 35.892 ms | 20.364 ms |

## Managed Arrow workspace and sampled RSS

![Line graphs of managed Arrow workspace and separately sampled process RSS from 100K to 5M rows](benchmark-graphics/phase-0.2.0-branded-lines-arrow-memory.png)

Licanius used exactly **56,224 bytes** of managed native workspace for the fixed three-column schema at 100K, 1M, and 5M rows with `max_errors=100`. The separate 5M-row RSS increases were **1.844 MiB** for Licanius 0.2.0, 1.578 MiB for 0.1.0, 43.875 MiB for PyArrow, and 44.891 MiB for Polars. The expression baselines allocate temporary results; these single process samples vary and cannot establish allocation counts or a global memory limit.

## Python rows

![Line graphs of strict validation time and sampled RSS from 100K to 500K Python records](benchmark-graphics/phase-0.2.0-branded-lines-python-rows.png)

| Valid Python records | 100K runtime | 100K RSS increase | 500K runtime | 500K RSS increase |
|---|---:|---:|---:|---:|
| Licanius: bounded report | **4.525 ms** | 0.078 MiB | **22.778 ms** | 0.109 MiB |
| Pydantic: per-row model discard | 64.449 ms | 0.688 MiB | 320.005 ms | 0.266 MiB |
| Pydantic: retained model list | 75.499 ms | 48.438 MiB | 584.143 ms | 243.812 MiB |
| msgspec: per-row Struct discard | 15.736 ms | 0.234 MiB | 78.641 ms | 0.641 MiB |
| msgspec: retained Struct list | 4.856 ms | 6.828 MiB | 25.400 ms | 34.016 MiB |

The Pydantic batch path reuses a compiled `TypeAdapter(list[BaseModel])` for `validate_python`. Only the prepared, correctly typed valid records are timed in this panel; strict acceptance rules may differ on other Python values (such as integer inputs for float fields). Returned representations differ. Licanius checks the existing records; the peer methods construct models or Structs. Per-row discard checks acceptance but does not recreate Licanius's complete invalid-error reporting; its sampled RSS can be lower than the bounded report path. Retained model lists incur substantially more process memory on these inputs.

## Optional coercion

![Coercion runtime line graphs from 100K to 500K rows at 0%, 10%, and 100% string conversion](benchmark-graphics/phase-0.2.0-branded-lines-coercion-runtime.png)

| Rows / converted | Licanius report | Licanius dict output | Pydantic discard | Pydantic model list | msgspec discard | msgspec Struct list |
|---|---:|---:|---:|---:|---:|---:|
| 100K / 0% | 5.114 ms | 5.585 ms | 64.903 ms | 75.395 ms | 16.138 ms | 5.234 ms |
| 100K / 10% | 5.582 ms | 6.848 ms | 65.533 ms | 76.898 ms | 16.195 ms | 5.442 ms |
| 100K / 100% | 8.932 ms | 15.468 ms | 70.028 ms | 83.045 ms | 19.531 ms | 8.219 ms |
| 500K / 0% | 25.844 ms | 28.822 ms | 324.113 ms | 598.078 ms | 83.474 ms | 25.498 ms |
| 500K / 10% | 28.827 ms | 35.201 ms | 332.555 ms | 592.574 ms | 82.275 ms | 27.292 ms |
| 500K / 100% | 44.044 ms | 78.510 ms | 349.461 ms | 646.855 ms | 101.982 ms | 42.961 ms |

![Sampled RSS line graphs from 100K to 500K rows for report-only coercion and retained normalized output](benchmark-graphics/phase-0.2.0-branded-lines-coercion-memory.png)

The compared string inputs are deliberately in the shared accepted grammar; other strings and type-conversion rules may differ across libraries. The measured 0.2.0 build reserved 32,364 managed bytes for report-only coercion and 32,428 bytes for output staging, regardless of conversion rate. Retained normalized dictionaries allocate additional Python memory. msgspec remains faster at producing retained Structs on the measured coercion workloads; the outputs and diagnostic duties differ.

**Reproduce these results:** [raw peer data](releases/0.2.0-final-peer-matrix.json) (186 timing process runs, 58 RSS samples) · [staged optimization results](releases/phase-0.2-gap-followup.json) · [methodology and artifact hashes](PERFORMANCE.md) · [benchmark runner](../benchmarks/run_phase_02.py).

## Expanded comparisons: DataFrame and data-quality frameworks

Five additional frameworks are measured with their native execution paths on the same Mac, using a locally built 0.2.0 wheel with the same native source as the original results. The [expanded raw evidence](releases/0.2.0-expanded-peer-matrix.json) includes 120 fresh timing processes, 40 separately sampled first-call RSS processes, and 13 boundary/range/null/nonfinite smoke checks per implementation and suite. Timings use three fresh process medians, two warmups and five timed calls. A separate process makes one call for RSS with external 0.5 ms polling. Polars and DuckDB are configured for one worker; pandas uses its normal execution. No backend installation, download, database connection creation, schema definition or input conversion is included in timing.

Unlike the original fixed-value Arrow microbenchmark, these inputs have unique sequential IDs, ages varying from 18 to 80 and salaries varying from 25,000 to 200,000. At each size all three numeric columns must be non-null, have exact physical types and satisfy the same inclusive ranges. The 1M sparse-invalid case corrupts all three fields of every 100th row (30,000 bad cells). Solid lines cover valid input; hollow markers represent that separate invalid case. These are prepared in-memory synthetic workloads, not end-to-end file ingestion, API requests, data pipelines or production deployment timings.

### DataFrame schema validators

![DataFrame validation runtime across matched Pandera, Patito and FrameLaw workloads](benchmark-graphics/phase-0.2.0-branded-lines-dataframe-runtime.png)

![DataFrame validation sampled process RSS increases](benchmark-graphics/phase-0.2.0-branded-lines-dataframe-memory.png)

- **Pandera 0.36.0 and Patito 0.8.6:** exact prepared Polars frames (`UInt64`, `UInt8`, `Float64`), declared non-null range constraints, with their public schema/model validation calls. Pandera uses `lazy=True` to collect failures; Patito uses its public DataFrame validation API with no missing or extra columns. Both measure acceptance/rejection and their own diagnostics, not Licanius's error-report contract.
- **FrameLaw 0.6.0:** same value ranges, but the age column is `UInt64` instead of `UInt8` because the installed FrameLaw version does not support the narrow layout. Both FrameLaw and Licanius receive this wider prepared Polars frame. The FrameLaw adapter checks exact column order and types as part of validation.

### Data-quality frameworks

![Great Expectations and Soda validation workflow runtimes](benchmark-graphics/phase-0.2.0-branded-lines-quality-runtime.png)

![Great Expectations and Soda sampled process RSS increases](benchmark-graphics/phase-0.2.0-branded-lines-quality-memory.png)

- **Great Expectations 1.25.0:** an ephemeral pandas data source, NumPy-backed signed `Int64`, `Int16`, `Float64` columns, and an expectation suite checking ordered column names, types, missing values and ranges. The timed operation obtains a batch and validates the suite with BASIC reporting. Licanius receives the equivalent signed Arrow data and returns its bounded report.
- **Soda Core 4.32.0 / DuckDB 1.5.1:** open-source local contract verification against an in-memory DuckDB view over the same signed Arrow data, with schema, missing and invalid-range checks. Connection/registration are prepared; contract verification and its result are timed. Cloud publication is disabled. This is not a benchmark of remote database or cloud monitoring.

These frameworks perform broader validation/reporting workflows; their result semantics are different. Licanius returns exact counts and at most 100 ordered details; data-quality frameworks return expectation or contract-level results, and schema frameworks may materialize failure information. **Do not interpret ratios as interchangeable service or pipeline speedups.** No claim is made that Licanius implements profiling, monitoring, expectation management or SQL pushdown.

### Paired results at representative sizes

Each cell is runtime / sampled RSS increase, not total RAM. Each Licanius value was measured independently for its corresponding comparison (do not pool results across layouts). Exact values for every size are in the interactive explorer and raw JSON.

| Peer | 5M valid: Licanius | 5M valid: peer | 1M 1% invalid: Licanius | 1M 1% invalid: peer |
|---|---:|---:|---:|---:|
| Pandera | 1.749 ms / 0.812 MiB | 3.951 ms / 12.062 MiB | 0.417 ms / 0.734 MiB | 3.568 ms / 26.969 MiB |
| Patito | 1.743 ms / 0.766 MiB | 2.834 ms / 5.438 MiB | 0.416 ms / 0.938 MiB | 0.921 ms / 5.438 MiB |
| FrameLaw | 1.659 ms / 0.812 MiB | 28.522 ms / 79.609 MiB | 0.396 ms / 0.844 MiB | 6.539 ms / 17.750 MiB |
| Great Expectations | 1.791 ms / 0.953 MiB | 1003.088 ms / 249.312 MiB | 0.409 ms / 1.047 MiB | 216.930 ms / 51.891 MiB |
| Soda | 1.772 ms / 1.125 MiB | 51.972 ms / 5.703 MiB | 0.409 ms / 1.156 MiB | 21.572 ms / 6.062 MiB |

## Evidence and reproduction

- [Performance methodology and comparison limitations](PERFORMANCE.md)
- [0.2.0 release evidence](releases/0.2.0.md)
- [Benchmark reproduction commands](../benchmarks/README.md)

Managed workspace is not total process RAM. Peer output representations and invalid-error reporting differ; see the methodology before interpreting ratios.
