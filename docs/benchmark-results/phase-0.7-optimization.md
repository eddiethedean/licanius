# Phase 0.7 optimization results

These are engineering results from successive Phase 0.7 candidates. The forward scanner is documented in the [JSON implementation record](../phases/0.7.md#9-nested-json-implementation-plan). Release gates and owner review remain pending.

## Work by requested output

The candidate uses one bounded diagnostic path stack when details can still enter the prefix. At cap zero it allocates no diagnostic path storage. Prepared Python validation defers extra-key names until after declared fields and stops constructing normalized descendants once a finding rules out the output. Nested JSON normalization reuses short immutable strings and repeated float values within a call. Each cache falls back to direct allocation when it detects few hits. Exact float bits distinguish positive and negative zero. The builder drops its cache references with the output on failure. [Implementation plan](../phases/0.7.md#10-minimize-work-by-requested-output)

The comparisons pair the installed candidate with the previous forward-scanner wheel from `78e6513fa56bb24939010e7287c1eb9e217399dd` on one macOS ARM64 host with CPython 3.11.14 and msgspec 0.20.0. Each table entry gives the median of three fresh-process medians in each of two counterbalanced sessions. Each process ran one warm-up and five timed calls. The same-wheel control varied by at most 1.7% on the tested report and retained-output cases. The runner checks identical fixture hashes and verifies the expected public result outside the timers. [Raw samples and artifact hashes](phase-0.7-output-work-macos-arm64.json.gz) · [Reproduction commands](../../benchmarks/README.md#work-by-requested-output)

| Workload | Previous Licanius, ms | Candidate Licanius, ms | msgspec route, ms |
| --- | ---: | ---: | ---: |
| 10K valid JSON, Boolean decision | 12.90 / 13.49 | 11.83 / 12.43 | 29.41 / 30.26 TypedDict and discard |
| 10K JSON, middle order fails, Boolean decision | 13.16 / 13.63 | 11.66 / 12.32 | 12.52 / 13.45 TypedDict and discard |
| 10K JSON, all orders fail, exact report, cap 0 | 13.01 / 13.40 | 11.74 / 12.27 | — |
| 10K JSON, all orders fail, exact report, cap 100 | 13.37 / 13.48 | 11.86 / 12.39 | 42.16 / 45.96 untyped decode plus Licanius rows |
| 500K JSON orders, 500 findings, cap 100 | 658.82 / 666.17 | 599.70 / 600.65 | — |
| 10K valid JSON, retained dictionaries | 36.92 / 37.69 | 32.78 / 31.92 | 26.01 / 26.07 direct TypedDict |
| 10K valid JSON, unique product names | 33.96 / 38.03 | 32.01 / 35.32 | 23.63 / 26.79 direct TypedDict |
| 10K valid JSON, unique prices | 34.87 / 38.01 | 31.61 / 33.55 | 25.30 / 27.22 direct TypedDict |
| 10K prepared Python orders, normalized dictionaries | 14.10 / 14.71 | 13.45 / 13.78 | — |
| 500K valid prepared Python orders, exact report | 726.50 / 732.64 | 681.83 / 700.30 | — |

Valid retained JSON output improved by 11–15%. Direct msgspec still returns those same dictionaries faster on the shared valid fixture. The verifier checks nested values, exact types and key order. Licanius also returns a report and enforces the native document rules. On dense errors, each report-producing route counted all 10,000 findings and kept the same first 100 details at cap 100. On the 500K fixture, Python `json` decoding followed by Licanius row validation returned the same report details in 4,431.50 / 4,561.43 ms. Direct msgspec exposes first-error rejection. See the semantic audit for policy differences outside the shared fixture. [Matched-result method and audit](#matched-result-msgspec-benchmarks)

Instrumented builds confirm where the report work went. On 50 invalid nested orders at cap zero, path segment writes went from 2,800 to zero and prepared findings from 50 to zero. At cap one the same fixture used 50 path writes and prepared one finding. A nested-list fixture still prepared an enclosing length finding after the prefix filled because the length finding outranks its children. For 250 repeated-value orders, 4,000 text fields required 512 Python string creations and 2,500 prices required one Python float creation. A unique-prices probe created all 2,500 floats. Instrumented counts describe operations and the timing table uses uninstrumented wheels.

At cap 100 the prepared-order workspace dropped from 912,048 to 67,528 bytes. The extra-key reservation fell from 857,600 to 12,800 bytes. At 100K, 1M and 5M compact fixed-shape rows, managed capacity stayed at 1,512,361 bytes for JSON, 67,400 bytes for Python rows and 81,936 bytes for Arrow. Nested JSON reports add one 256-byte path stack at positive caps and JSON normalization adds 3,096 bytes of fixed cache scratch. Retained Python objects are accounted outside managed scratch. For the 10K valid JSON output case, the median sampled first-call RSS increase was 31.31 MiB in each candidate session and 42.94 MiB in each predecessor session. Prepared-row RSS varied across workers. Raw results retain input sizes, process HWM and RSS baselines separately.

A Boolean prototype switched later records to generic JSON validation once a schema error made rejection certain. It still checked document syntax, duplicate keys and limits. Early rejection took 14.19 / 14.60 ms with the switch and 12.13 / 12.03 ms with the full schema scan. The generic reader decodes and tracks keys even on ordered objects. The middle-failure prototype also lost in both sessions. Native success-report rendering took a few microseconds in the probe, and the separate Python report conversion had a 1.46-µs median. Those report costs were too small to justify a separate values-only API for the 10K workload. The existing report calls keep their full-scan semantics. msgspec's roughly 2-µs early rejection is a different workload because it stops consuming the document.

The native builds agreed on 15,027 strict, coercibility, and normalization outcomes from 5,009 JSON documents and on 3,600 prepared-row outcomes with grouped summaries. The installed-wheel Python suite passed with 1,104 tests and one skip. The flat 100K JSON control was 9.9–11.3% slower than published 0.6.0, below the 15% investigation threshold. The paired flat Python and Arrow controls remained below the threshold. Release gates remain pending.

### Remaining retained-dictionary gap

The follow-up used commit `f56d280f`, msgspec 0.20.0, and the same 10,000-order input. Each prototype ran from a separately installed release wheel. Two counterbalanced sessions each used three fresh processes and five timed calls per process. The verifier compared exact nested values, types, and key order. It also checked reordered keys, escaped strings, high-cardinality text and prices, and atomic failure on the last order. [Raw results, sampling data, and prototype patches](phase-0.7-json-gap-macos-arm64.json.gz)

The short-decimal prototype uses one reader pass for bounded Float64 decimal lexemes, then applies the ordinary compiled rules. Its significand and divisor are exactly representable in binary64, and one division rounds to the canonical value. The single-digit signed integer prototype keeps the existing width and bound checks. Other lexemes use the general reader. The cache prototype makes a cheaper slot lookup and checks full byte equality before reusing a string. Neither parser prototype relaxes token grammar, duplicate-key rejection, or document limits.

An attribution run controlled GC state after warm-up and compared both engines under the same setting. Their usual GC behavior produced a 5.7–6.1 ms gap. Disabling cyclic GC in both workers widened it to 8.3–8.4 ms. Both routes triggered the same number of collections in the enabled probe. With the original native build, setting `max_errors=0` took 28.73 / 28.96 ms versus 28.31 / 28.70 ms at cap 100. A coercibility report without dictionary materialization took 12.12 / 12.09 ms. These probes preserve the usual output for both GC settings. They identify costs within this workload without treating the difference between the native report and output calls as an attribution of the gap to msgspec.

CPU sampling showed Python allocation and collection in both engines. Licanius also spent samples in its nested scanner, UTF-8 validation, scalar boxing, and number parsing. The sampling loop creates and releases each output, so its weights include deallocation and cannot be used as a per-call latency breakdown.

| Prototype | Previous Licanius, ms | Prototype, ms | msgspec, ms |
| --- | ---: | ---: | ---: |
| Short Float64 decimal | 34.21 / 33.00 | 32.58 / 32.12 | 27.54 / 27.33 |
| Single-digit signed integer | 33.41 / 31.31 | 32.23 / 33.89 | 26.71 / 25.95 |
| Cheaper cached-string lookup | 31.93 / 32.84 | 30.83 / 30.58 | 25.81 / 26.32 |
| Short decimal and cache lookup | 33.80 / 30.78 | 30.18 / 28.63 | 27.91 / 25.08 |
| All three changes | 31.91 / 32.36 | 29.41 / 29.55 | 26.95 / 27.51 |

The three-change prototype saved 2.5–2.8 ms and left 2.0–2.5 ms to msgspec in the same sessions. The cache-only change gained 1.1–2.3 ms on repeated strings and regressed 2.5–4.3% with unique product names. The signed-integer shortcut helped the report-only call in both sessions and its retained-output results changed direction. Short-decimal parsing saved 0.9–1.6 ms on the shared retained-output fixture and 0.8–0.9 ms on report-only validation across the two sessions. It also improved both high-cardinality JSON cases in both sessions. It is the strongest isolated candidate for a follow-up implementation. The measurements come from one host and leave the release gates pending.

The three-change wheel also improved every measured control across both sessions. With unique product names it still took 32.76 / 33.02 ms against msgspec at 26.10 / 26.22 ms. The prototypes agreed with the original wheel on 15,027 raw JSON outcomes and 30,054 decimal cases, including exact float bits and document-error offsets. Both signed-integer prototypes also agreed on 2,349 integer boundary outcomes. The three-change wheel passed the full Python suite with 1,104 tests and one skip. The changes remain isolated research patches.

### Short-decimal implementation

The nested Float64 reader now accepts a short decimal in one pass when it can establish the exact lexeme and its boundary. Up to eight whole digits and four fractional digits keep the significand and divisor exactly representable in binary64. One division produces the canonical value, including signed zero. The scanner then applies its existing compiled scalar rules. Other token shapes and ambiguous boundaries fall back at the original cursor. The fast path checks the token and record limits before advancing. Float32, strict integer-token rejection, duplicate-key detection, and full-document validation retain their existing behavior.

The installed wheel matched the preceding wheel on 30,054 decimal and fallback outcomes and 15,027 raw JSON outcomes. The focused checks exercise exact float bits, Float32 precision, bounded findings, malformed-token error offsets, and exact-fit and over-limit record boundaries. The full installed-wheel suite passed with 1,110 tests and one skip. Rust workspace tests and Clippy with warnings denied passed.

Two counterbalanced sessions compared the installed implementation with the preceding `f56d280f` wheel and msgspec 0.20.0 on the same macOS ARM64 host. Each session used three fresh processes per route with one warm-up and five measured calls. On the shared valid 10K fixture, the verifier checked every returned dictionary, including nested values, types, and key order. The Licanius route also returns its report and enforces its native document rules. [Raw timings, fixture hashes, and verification](phase-0.7-short-decimal-macos-arm64.json.gz)

| 10K valid JSON orders, retained dictionaries | Session 1 | Session 2 |
| --- | ---: | ---: |
| Previous Licanius | 31.12 ms | 31.10 ms |
| Short-decimal Licanius | 30.00 ms | 29.79 ms |
| Direct msgspec TypedDict | 25.56 ms | 24.93 ms |
| Licanius latency saved | 1.12 ms | 1.31 ms |
| Remaining gap | 4.44 ms | 4.86 ms |

The short-decimal path reduced Licanius latency by 3.6–4.2% and closed 20–21% of the gap measured in those sessions. Release gates remain pending.

### Combining signed integers and string-cache lookup with short decimals

This follow-up compares a combined research wheel against the installed `d8023337` short-decimal wheel. The integer reader recognizes complete signed single-digit integer tokens before running the existing width and schema rules. The revised string-cache lookup borrows a slot on a hit and verifies complete byte equality before reusing a string. The [raw evidence](phase-0.7-combined-after-decimal-macos-arm64.json.gz) includes the source patch, fixture generator, and per-process samples.

Two counterbalanced sessions each used three fresh processes, one warm-up, and five timed calls per route on macOS ARM64. Alongside the matched msgspec matrix and the original unique-product-name fixture, the comparison uses two input controls with globally unique short string values whose first and last four bytes are identical. One starts with unique strings and the other starts with 100 repeated-value orders to exercise an already enabled cache. The verifier checks the full returned dictionaries, including exact nested types and key order. Separate same-wheel runs establish variation on all four retained-output fixtures.

| Retain dictionaries for 10K orders | Short decimals only, ms | Combined, ms | msgspec TypedDict, ms |
| --- | ---: | ---: | ---: |
| Repeated values | 29.56 / 29.66 | 27.65 / 27.66 | 24.76 / 24.84 |
| Unique product names | 31.89 / 32.18 | 31.16 / 31.31 | 24.73 / 24.78 |
| All string values unique with colliding fingerprints | 31.20 / 31.75 | 30.80 / 30.69 | 23.42 / 23.19 |
| Repeated values followed by unique colliding strings | 35.03 / 35.97 | 31.76 / 32.02 | 23.27 / 23.35 |

The combination saved 1.91–2.01 ms on the shared retained-output workload and left 2.81–2.89 ms to msgspec in the same sessions. All three unique-string controls were faster in both sessions. The combined wheel adds 512 bytes of fixed managed scratch for the cache slots in normalization mode. The exact-fit output probes verified that accounting alongside colliding strings, Unicode, escapes, and signed integers.

The combined wheel matched the short-decimal wheel on 2,349 signed-integer outcomes, 30,054 decimal outcomes, 15,027 raw JSON outcomes, and 12 exact-output cache probes. It passed 1,110 Python tests with one skip. Rust workspace tests, formatting, and Clippy with warnings denied passed. This is a single-host experiment and the release gates remain pending.

### Combined reader and cache implementation

The implemented wheel pairs the signed-digit reader and revised cache with the existing short-decimal path. The integer shortcut leaves ambiguous tokens at their original cursor for the general parser. The cache fingerprint selects a slot and complete byte equality determines whether the value can be shared. The runtime estimate accounts for the new slot storage. The unique-string controls from the research experiment are now part of `--suite output-work`.

The rebuilt wheel passed 1,112 Python tests with one skip, Rust workspace tests, formatting, Clippy with warnings denied, package mypy, and Ruff for the edited Python files. It agreed with the short-decimal wheel on 2,349 integer outcomes, 30,054 decimal outcomes, 15,027 raw JSON outcomes, and 12 cache probes with exact-fit workspace budgets. [Paired runs, fixture hashes, and verification evidence](phase-0.7-combined-implementation-macos-arm64.json.gz)

| Retain dictionaries for 10K orders | Short decimals only, ms | Combined implementation, ms | msgspec TypedDict, ms |
| --- | ---: | ---: | ---: |
| Repeated values | 29.64 / 31.59 | 27.00 / 28.79 | 25.89 / 26.60 |
| Unique product names | 31.27 / 33.99 | 31.00 / 32.69 | 23.89 / 24.01 |
| All string values unique with colliding fingerprints | 30.56 / 33.00 | 30.06 / 33.60 | 23.00 / 25.24 |
| Repeated values followed by unique colliding strings | 34.41 / 36.87 | 31.06 / 33.58 | 22.76 / 25.14 |

Across the two implementation sessions, the combined change reduced Licanius latency by 8.9% on the shared valid fixture. The remaining gap to msgspec was 1.11–2.19 ms. The matched routes produce the same dictionaries on that fixture and Licanius also returns its validation report. Unique product names and the transition from repeated to unique strings improved in both sessions. The all-unique collision control improved by 1.6% in one session and slowed by 1.8% in the other. Two focused paired repeats improved by 2.5% and 3.9%. The cache adds 512 bytes of fixed managed scratch in normalization mode. Release gates remain pending.

### Scanner overhead after the combined implementation

The follow-up starts from the installed `86fd0936` wheel and msgspec 0.20.0. CPU sampling still showed allocation and collection in both engines. In Licanius, the nested scanner, object-member handling, UTF-8 validation, and scalar boxing were prominent. The sampling loop also releases the returned objects, so the weights include deallocation. [Raw samples, isolated patches, and correctness probes](phase-0.7-json-scanner-followup-macos-arm64.json.gz)

The prototypes test a smaller scanner location, a fused check for an ordered key immediately followed by a colon, checking string bytes eight at a time before the existing UTF-8 validation, and a direct check for a member separator followed by a quote. Two more wheels test combinations. The punctuation paths preserve the member count and use the general reader for other cases. The string path uses the same full UTF-8 validation before returning a borrowed string.

Each pair used installed release wheels and two counterbalanced sessions on macOS ARM64 with CPython 3.11.14. Each session used three fresh processes per route, one warm-up and five measured calls. The verifier checked exact output values, types, and key order. The same-wheel control moved up to 0.77% across the timed fixtures. Each pair has its own same-session baseline because absolute timings vary across runs.

Separate probes held GC state equal for both engines. The gap in those sessions was 3.92–3.99 ms with ordinary cyclic GC and 5.56–5.74 ms with cyclic GC disabled. Running Licanius at `max_errors=0` saved 0.11–0.23 ms with the same output on this valid fixture. A Licanius coercibility report without retained dictionaries took 10.82 / 10.84 ms. The report-only case measures the cost of scanning for coercibility. The paired prototypes measure which parts of the retained-output route respond to changes in scanner overhead.

| Repeat-heavy JSON, 10K retained orders | Baseline Licanius, ms | Prototype, ms | msgspec TypedDict, ms |
| --- | ---: | ---: | ---: |
| Smaller scanner location | 26.86 / 27.13 | 27.14 / 27.06 | 24.12 / 24.49 |
| Fused key and colon | 27.41 / 27.40 | 27.33 / 27.48 | 23.94 / 24.91 |
| Block string scan | 27.14 / 27.33 | 26.81 / 27.12 | 24.52 / 24.38 |
| Smaller location and fused key | 27.18 / 27.43 | 27.06 / 27.12 | 24.22 / 24.32 |
| Compact member separator | 27.21 / 27.26 | 26.88 / 26.93 | 24.43 / 24.62 |
| Block string scan and compact member separator | 27.18 / 27.62 | 26.30 / 27.06 | 24.05 / 24.82 |

Block string scanning plus the compact member separator saved 0.56–0.88 ms, closing 20–28% of the same-session gap and leaving 2.23–2.24 ms. Its report-only control at cap zero took 9.54 / 9.72 ms versus 10.60 / 10.56 ms for the baseline. The smaller scanner location and fused key had inconsistent retained-output gains. Their combination was also 1.85% slower in one run on all-unique colliding strings.

| Unique-string control, 10K orders | Baseline Licanius, ms | Block scan and member separator, ms | msgspec TypedDict, ms | Reduction |
| --- | ---: | ---: | ---: | ---: |
| Unique product names | 30.97 / 31.39 | 29.75 / 30.41 | 24.36 / 24.92 | 3.1–3.9% |
| All string values unique with colliding fingerprints | 30.73 / 30.45 | 29.13 / 29.21 | 23.18 / 23.47 | 4.1–5.2% |
| Repeated values followed by unique colliding strings | 31.71 / 32.09 | 30.34 / 30.33 | 23.34 / 24.22 | 4.3–5.5% |
| Unique ASCII and multibyte product names, 7–120 bytes | 43.38 / 43.29 | 42.21 / 41.34 | 29.35 / 28.80 | 2.7–4.5% |

The combined prototype also improved both runs on escaped strings, reversed keys, and atomic failure on the last order. Its fast paths use the existing record checks and string validation. Each prototype agreed with the installed baseline on 15,027 raw JSON outcomes and 3,066 boundary outcomes, including malformed syntax, duplicate keys, UTF-8, and exact error offsets. All six passed 127 focused installed-wheel tests. The combined wheel passed the full installed Python suite with 1,112 tests and one skip, Rust workspace tests, formatting, and Clippy with warnings denied. Release gates remain pending.

### Block string and compact separator implementation

The native string reader classifies eight bytes at a time within its existing bounded lookahead. It scans a block byte by byte when it contains a quote, escape, or control byte, and still validates the complete borrowed value as UTF-8 before advancing. For a comma immediately followed by a quote, the reader checks the record limit and advances to the quote. The next key goes through the usual key and duplicate checks. The same general reader handles other separators and string tokens. The fast paths use the existing managed workspace reservation.

The rerun compares the installed implementation with the `86fd0936` wheel and msgspec 0.20.0 on macOS ARM64 with CPython 3.11.14. The full matched suite and unique-value controls each use two counterbalanced sessions, three fresh processes per route, one warm-up, and five timed calls. The verifier compares the full nested dictionaries, exact types, and key order on the shared retained-output fixtures. Licanius also returns a validation report. [Raw timings, artifact hashes, and verification](phase-0.7-json-scanner-implementation-macos-arm64.json.gz)

| Retain dictionaries for 10K orders | Previous Licanius, ms | Block scan and separator, ms | msgspec TypedDict, ms |
| --- | ---: | ---: | ---: |
| Repeated values, matched suite | 29.73 / 27.20 | 28.67 / 26.64 | 26.42 / 24.76 |
| Repeated values, focused repeats | 27.23 / 27.40 | 26.35 / 26.57 | 24.59 / 24.58 |
| Unique product names | 31.66 / 31.17 | 30.66 / 30.51 | 26.77 / 24.36 |
| All text values unique with colliding fingerprints | 33.69 / 31.02 | 32.34 / 29.30 | 25.85 / 23.02 |
| Repeated values followed by unique colliding strings | 34.67 / 32.06 | 32.33 / 30.03 | 24.81 / 22.99 |
| Unique ASCII and multibyte names, 7–120 bytes | 47.52 / 43.52 | 43.97 / 40.40 | 30.64 / 28.28 |
| Unique prices | 30.72 / 28.48 | 29.20 / 27.61 | 27.37 / 24.87 |

The matched suite saved 0.56–1.06 ms on repeated values. The same-wheel baseline moved by up to 4.84% on that fixture across the full sessions, and the repeated-value case in the unique-value controls moved in both directions. Two focused sessions with six fresh processes per route saved 0.83–0.88 ms, or 3.0–3.2%, and left 1.76–1.99 ms to msgspec. The focused same-wheel controls varied by at most 0.16%.

All four unique-string controls improved in both sessions by 2.1–7.5%. The valid report-only control improved by 8.7–11.1%, and the inherited 100K flat JSON report improved by 5.3–6.9%. The escaped and reversed-key controls moved in both directions. Late invalid input stayed atomic and was faster in both sessions. The separate peer semantic audit reproduced the preceding wheel's outcomes.

The rebuilt wheel agreed with the preceding wheel on 15,027 raw JSON outcomes and 3,066 scanner boundary outcomes. The installed Python suite passed with 1,114 tests and one skip, including new cases for UTF-8 and escape boundaries, exact syntax offsets, duplicate keys, and exact-fit and over-limit records. Rust workspace tests, formatting, Clippy with warnings denied, mypy on the package source, and Ruff on the edited Python files passed. Release gates remain pending.

### Scanner dispatch and scalar output experiments

This follow-up uses the installed `8cc6a73f` implementation as the baseline. CPU samples from the 10,000-order retained-output workload showed nested scanner dispatch, UTF-8 validation, and scalar boxing in Licanius and substantial Python allocation and cyclic collection in both engines. The fixture materializes 130,000 dictionaries and 50,001 lists in either engine. The sampling loop releases each output, so the samples include deallocation. [Raw timings, profiles, patches, and parity probes](phase-0.7-json-scalar-followup-macos-arm64.json.gz)

The isolated prototypes tested proving ASCII while scanning a string, recognizing an unambiguous one-digit decimal on each side of the point, dispatching ordinary scalar children directly while retaining the same signal checks, borrowing a cached float without taking and replacing the cache entry, and using mutable ownership of both scalar caches. The ASCII path checks every byte before borrowing and sends multibyte text through the existing UTF-8 validator. The decimal path checks the full token boundary and invokes the same compiled scalar rules.

The timings use two counterbalanced sessions on macOS ARM64 with CPython 3.11.14 and msgspec 0.20.0. Each route ran in three fresh processes with one warm-up and five measured calls per process. The verifier checked complete nested values, exact types, and key order. Same-wheel repeated-value controls moved by 0.67–1.05%. The all-unique collision control moved by up to 4.99% in the same-wheel runs.

In a separate probe, the gap was 2.99 ms with ordinary cyclic GC and 4.55–4.73 ms with cyclic GC disabled in both engines. On the same valid input, setting `max_errors=0` saved 0.10–0.12 ms. A Licanius coercibility report without dictionary materialization took 9.80–9.85 ms. The paired prototypes address scanner and output costs within the normal GC settings.

| Repeat-heavy JSON, 10K retained orders | Baseline Licanius, ms | Prototype, ms | msgspec TypedDict, ms |
| --- | ---: | ---: | ---: |
| Prove ASCII in the string scan | 25.93 / 26.81 | 25.09 / 25.66 | 23.87 / 24.77 |
| Single-digit decimal shortcut | 26.07 / 26.57 | 26.47 / 26.70 | 24.15 / 24.44 |
| Direct scalar dispatch | 26.27 / 27.13 | 27.11 / 27.67 | 24.44 / 24.65 |
| Borrow the cached float | 26.36 / 27.80 | 26.29 / 27.08 | 23.96 / 24.96 |
| Mutable ownership of both caches | 26.58 / 26.71 | 27.02 / 27.25 | 24.50 / 24.30 |
| Prove ASCII with a cheaper byte accumulator | 26.51 / 26.60 | 25.65 / 25.51 | 24.71 / 24.60 |

Proving ASCII in the string scan saved 0.84–1.15 ms, closing 41–56% of the same-session gap and leaving 0.89–1.22 ms. Report-only validation saved 1.04–1.10 ms, locating a substantial part of the gain in the reader. The unique-string control medians fell in both sessions. Absolute movement on mixed ASCII and multibyte lengths was within same-wheel variation. The cheaper byte accumulator saved 0.86–1.08 ms on retained output, with a smaller report-only gain and mixed results on multibyte lengths. The cache and dispatch variants failed to deliver a repeatable retained-output improvement outside the observed variation.

| Unique-string control, 10K orders | Baseline Licanius, ms | Prove ASCII in the string scan, ms | msgspec TypedDict, ms |
| --- | ---: | ---: | ---: |
| Unique product names | 29.43 / 30.06 | 28.82 / 29.61 | 23.76 / 24.58 |
| All text values unique with colliding fingerprints | 28.60 / 30.54 | 27.69 / 28.54 | 22.75 / 23.31 |
| Repeated values followed by unique colliding strings | 29.71 / 30.20 | 28.64 / 29.45 | 22.73 / 23.38 |
| Unique ASCII and multibyte names, 7–120 bytes | 40.35 / 41.04 | 40.11 / 40.73 | 27.83 / 28.43 |

Each isolated wheel matched the baseline on 15,027 raw JSON outcomes, 3,066 scanner-boundary outcomes, 12,864 byte and UTF-8 probes, 30,054 decimal outcomes, and 24 cache and exact-fit workspace probes. The decimal and cache probes checked exact float bits, including signed zero. The workspace probes checked both exact fit and a one-byte-short budget. Mutable ownership of the scalar caches saved 512 bytes of managed scratch in the probe and borrowing the float cache in a `RefCell` added eight. All prototype wheels passed 129 focused installed-wheel tests. Both ASCII wheels passed the full installed Python suite with 1,114 tests and one skip. The six wheels in this experiment use isolated research patches. Release gates remain pending.

### ASCII string scan implementation

The production reader accumulates the high bits of skipped eight-byte blocks and of the scalar tail before the closing quote. When every high bit is clear, the exact borrowed slice is ASCII and therefore valid UTF-8. The reader validates the entire slice as UTF-8 when a high bit is present and advances only after the existing record-limit check. The general parser still handles escapes, controls, long strings, and exact error offsets. The fast path uses the existing managed workspace reservation.

The installed release wheel was paired with `8cc6a73f` and msgspec 0.20.0 on macOS ARM64 with CPython 3.11.14. Each of two counterbalanced sessions used three fresh processes per route for the matched suite and unique-string controls, and six per route for the focused repeats and same-wheel controls. Each process performed one warm-up and five measured calls. The runner checked full nested output, exact types, and key order outside the timer. Licanius also returns a validation report. [Raw timings, artifact hashes, and verification](phase-0.7-json-ascii-implementation-macos-arm64.json.gz)

| Retain dictionaries for 10K orders | Previous Licanius, ms | ASCII scan, ms | msgspec TypedDict, ms |
| --- | ---: | ---: | ---: |
| Repeated values, matched suite | 26.29 / 26.15 | 24.82 / 24.99 | 25.11 / 24.10 |
| Repeated values, focused repeats | 26.00 / 26.37 | 24.83 / 25.20 | 23.92 / 24.27 |
| Unique product names | 29.18 / 29.81 | 28.46 / 28.81 | 23.79 / 24.22 |
| All text values unique with colliding fingerprints | 28.60 / 28.84 | 27.73 / 27.51 | 23.07 / 22.87 |
| Repeated values followed by unique colliding strings | 30.18 / 29.78 | 29.38 / 28.76 | 23.19 / 22.79 |
| Unique ASCII and multibyte names, 7–120 bytes | 40.25 / 41.41 | 40.36 / 40.27 | 28.26 / 28.23 |
| Unique prices | 26.90 / 27.46 | 26.12 / 26.58 | 24.05 / 24.23 |

The focused matches saved 1.16–1.18 ms, or 4.4–4.5%, and left 0.91–0.93 ms to msgspec. On the repeated-value fixture, same-wheel controls varied by at most 0.92%. The three short unique-string controls improved by 2.5–4.6% in both sessions. Mixed-length Unicode moved by +0.27% and −2.76%, within the 6.12% observed same-wheel variation on that fixture. The report-only valid control improved by 8.8–9.2%. Escaped strings, reversed keys, and late-invalid input were faster in both runs. The 100K flat JSON, Python, and Arrow controls varied by less than 5%. Fixed-shape nested JSON report scans used 1,512,361 managed bytes on both wheels at 100K, 1M, and 5M orders.

The rebuilt wheel matched all 61,035 differential outcomes and probes, including exact UTF-8 error offsets, float bits, and workspace limits. It reproduced the previous wheel's peer semantic audit. The full installed Python suite passed with 1,114 tests and one skip. Rust workspace tests passed, including an exhaustive single-byte check at every position through the 64-byte lookahead. Formatting, Clippy with warnings denied, mypy on the package source, Ruff on the edited Python test, and the strict docs build passed. Release gates remain pending.

### Where the retained-dictionary gap remains

On the production ASCII reader at `615872b3`, an unescaped string can fall back to byte-by-byte decoding when its closing quote is outside a 64-byte window. Four of the ten product names in each mixed-length order cross that boundary. Widening the window to 128 bytes lets those names borrow directly from the input after the existing syntax, UTF-8 and record-size checks. Across four confirmation sessions, that change removed 50–55% of the mixed-length gap to msgspec. [Raw sessions, prototype patches and verification](phase-0.7-json-text-spans-macos-arm64.json.gz)

| Retained dictionaries for 10,000 orders | Current Licanius, ms | 128-byte prototype, ms | msgspec TypedDict, ms |
| --- | ---: | ---: | ---: |
| Repeated values | 25.72 / 26.42 | 26.28 / 25.67 | 25.22 / 24.81 |
| Unique short product names | 29.53 / 29.59 | 29.86 / 29.75 | 24.67 / 24.92 |
| All strings unique with colliding fingerprints | 28.46 / 28.62 | 28.61 / 28.28 | 23.41 / 23.51 |
| Repeated values followed by unique colliding strings | 29.38 / 29.58 | 29.40 / 29.42 | 23.47 / 23.83 |
| Unique ASCII and multibyte names, 7–120 bytes | 42.34 / 41.12 | 35.05 / 34.95 | 29.01 / 28.91 |

The table shows the two sessions with the rebuilt 128-byte prototype, CPython 3.11.14 and msgspec 0.20.0 on one Apple ARM64 host. Each number is the median of three fresh-process medians, with one warm-up and five timed calls per process. Session two reversed the route and case order. The benchmark checked the complete nested values, exact types and key order outside the timer. Licanius also returned its report. Two runs of the same production wheel differed by up to 1.19 ms on mixed lengths. The prototype saved 6.17–7.29 ms there. On short unique product names it cost 0.16–0.34 ms in these sessions, with smaller increases in the earlier pair. Replication on a second host should cover this possible regression.

**Length and escape controls.** A separate fixture held the schema, output shape and cardinality constant at 1,024 dictionaries containing 8,192 unique strings, alternating ASCII and multibyte text. Increasing each name from 63 to 64 bytes raised current latency from 0.69 to 1.63–1.65 ms. The 128-byte prototype took 0.67–0.68 ms at 64 bytes. With a 1,024-byte window, increasing each name from 1,023 to 1,024 bytes raised latency from 4.58–5.12 to 20.85–20.99 ms. The closing quote accounts for the one-byte difference between the window size and maximum borrowable content.

![Elapsed time across byte lengths for the borrowing windows and span-copy decoder](../benchmark-graphics/phase-0.7-json-text-spans.png)

A separate prototype copied validated UTF-8 spans of up to 256 bytes into existing scratch inside the general decoder. At a content length of 1,024 bytes, it took 9.22–9.31 ms against 19.77–19.78 ms for the current reader. With a late escape in every 256-byte name it took 2.85–2.88 ms against 5.39–5.47 ms. The same prototype slowed the ordinary escaped-order control by 3.3% in both sessions. Combining it with the 128-byte window also slowed that control. A follow-up should enter the span copier only once a substantial plain run has been established, then retest escaped orders and short unique names.

**Short strings and repeated orders.** On the 128-byte prototype, a coercibility report took 8.99–9.04 ms with repeated values and 8.95–9.01 ms with unique short product names. Retaining the dictionaries raised latency to 25.50–25.92 ms and 29.21–29.61 ms respectively. This isolates the additional 3.30–4.11 ms for unique names to the route that builds output. Object allocation, reference handling and cache behavior are still coupled in that measurement. The next experiment should measure short-string cache hits and Python string allocations per field, then test whether repeated address values can keep benefiting from reuse when product names are unique. On repeated orders, precomputing the record end, specializing compact delimiters, avoiding full character counts for a minimum length of one, and precompiling short quoted field names did not establish retained-output parity. The quoted-key combination did improve the valid report-only control in both sessions.

Every prototype passed 129 focused installed-wheel tests. The two window sizes, the span copier and their tested 128-byte combination also passed the full Python suite (1,114 passed, one skipped), Rust workspace tests, formatting and Clippy with warnings denied. The finalist probes compared 123,725 outcomes per approach with the production baseline, including malformed UTF-8, escapes, exact token and record boundaries, report details, output atomicity and workspace limits. All timings are local engineering evidence. Phase 0.7 release gates remain pending.

### 128-byte string window implementation

The production reader now looks up to 128 bytes beyond the opening quote. A closing quote in that window allows it to borrow up to 127 bytes of unescaped content. The reader still checks the record limit and validates UTF-8 when it sees a non-ASCII byte. Strings requiring decoding still take the general path. The implementation adds a compile-time check that the entire borrowed token fits the string-token limit and extends the byte and Unicode tests across the new cutoff.

The installed release wheel was compared with `615872b3` and msgspec 0.20.0 on macOS ARM64 with CPython 3.11.14. Each table entry shows the two session medians in milliseconds for 10,000 orders. Each session used six fresh processes per route, with one warm-up and five measured calls per process. The verifier checked the full dictionaries, exact types and key order outside the timer. Licanius also returned its validation report. [Raw timings, wheel hashes, and verification](phase-0.7-json-window128-macos-arm64.json.gz)

| Retained dictionaries | Previous Licanius, ms | 128-byte window, ms | msgspec TypedDict, ms |
| --- | ---: | ---: | ---: |
| Repeated values | 25.00 / 25.25 | 24.85 / 25.35 | 24.35 / 24.58 |
| Unique short product names | 28.68 / 28.96 | 29.08 / 29.04 | 24.01 / 24.33 |
| All strings unique with colliding fingerprints | 27.57 / 28.69 | 27.74 / 29.16 | 22.92 / 23.53 |
| Repeated values followed by unique colliding strings | 28.62 / 29.22 | 28.90 / 29.51 | 23.00 / 23.67 |
| Unique ASCII and multibyte names, 7–120 bytes | 40.18 / 40.42 | 34.14 / 34.42 | 27.96 / 28.17 |
| Unique prices | 26.14 / 26.56 | 26.21 / 26.69 | 24.42 / 25.13 |

Mixed-length names took 14.9–15.0% less time, closing 49.0–49.5% of the paired gap to msgspec. Same-wheel mixed-length medians varied by at most 0.6%. Repeated-value medians varied by at most 0.6% versus 1.1% in the same-wheel control. The three short unique-string controls were 0.3–1.7% slower, with a 0.28–0.29 ms increase in both sessions for the transition from repeated to unique strings. The timings describe one host.

Both wheels reserved 1,512,361 managed bytes for the fixed-shape JSON report at 100K, 1M, and 5M orders. The candidate matched 123,725 differential outcomes and the peer audit. The installed wheel passed 1,114 Python tests with one skip, all eight stress tests, and 157 tests without PyArrow on each of CPython 3.11 and 3.14. Cargo formatting, Clippy with warnings denied, workspace tests, and mypy passed. Ruff 0.16.3 reported the same 40 diagnostics on the baseline and candidate for the package and Phase 0.7 test files. Phase 0.7 release gates remain pending.

### Field-level string reuse and repeated numbers

Nine experimental release wheels tested where the 128-byte reader still spends time. The most promising combination came within 0.16 ms of msgspec on repeated orders and closed about half the gap on unique product names. It won only one repeated-value session, so parity remains unproven. The table below records the experimental builds. [Source diffs, measurements, and checks](phase-0.7-json-field-reuse-macos-arm64.json.gz)

**Why unique names hurt.** The baseline output builder at `6efaf3df` used the first 96 eligible strings across all fields to decide whether to keep reusing short strings. Unique product names can disable reuse for both addresses. In the short unique-name fixture, 60,000 address values had four distinct spellings and occupied 59,973 live Python string objects. The prototype retained seven. Counting identities with all dictionaries alive measures reuse. Total allocations remain unmeasured. Turning off reuse entirely added 14–16% to repeated-order latency in the initial trials.

The prototype tracks consecutive misses in 32 counters indexed by compiled scalar field modulo 32. After 24 consecutive misses it bypasses reuse for that bucket. The existing 64 slots still require full byte equality. This change alone reduced short unique-name time by 6.0–6.3% and mixed-length time by 5.2–6.1% in the initial trials.

The combined prototype also inlines key, separator and scalar helpers and keeps eight previously validated numbers per call. Only successful single-digit signed integer and short decimal paths can populate the slots. Reuse requires the same compiled field, a four-byte match covering the entire token plus its delimiter, and sufficient record space. All other cases use the existing reader. The extra managed reservation is 320 bytes for a report and 352 bytes when building dictionaries.

Each pair shows session medians in milliseconds for 10,000 orders on one macOS ARM64 host with CPython 3.11.14. Each session used six fresh processes per route for the first five rows and three for the remaining controls. Each process ran one warm-up and five timed calls. The second session reversed case and route order. Checks outside timing compared all dictionary values, exact types and key order. Licanius also produced its report. The comparison covers shared valid inputs only. The decoders have different policies for unknown fields and invalid documents.

| Workload | Licanius `6efaf3df` | Combined prototype | msgspec 0.20.0 TypedDict |
| --- | ---: | ---: | ---: |
| Repeated values | 25.44 / 26.14 | 24.82 / 24.97 | 24.67 / 25.00 |
| Unique short product names | 29.26 / 29.55 | 26.89 / 26.95 | 24.56 / 24.64 |
| All strings unique with colliding fingerprints | 27.97 / 28.15 | 27.52 / 27.67 | 23.26 / 23.32 |
| Repeated values followed by unique colliding strings | 29.23 / 29.23 | 27.48 / 27.43 | 23.35 / 23.57 |
| Unique ASCII and multibyte names, 7–120 bytes | 34.86 / 34.63 | 31.96 / 31.81 | 28.60 / 28.54 |
| Unique prices | 26.64 / 26.67 | 26.44 / 26.60 | 24.93 / 24.97 |
| Strict report only, zero retained errors | 8.57 / 8.83 | 7.08 / 7.13 | — |

The combination reduced short unique-name time by 8.1–8.8%, mixed-length time by 8.1–8.3% and strict report time by 17.4–19.3%. Same-wheel differences on those workloads stayed below 1.3%. The unique-price change was within the observed noise. On the all-unique collision case, the prototype closed only 10% of the gap. Even perfect reuse cannot help values that never recur.

**Holding input size constant.** A separate driver used nine-byte product names and 6,820,001 bytes per document. Changing only the names from repeated to unique added 2.71–3.30 ms on the current wheel, 1.73–1.79 ms on the prototype and 0.12–0.22 ms on the current wheel's coercibility report. msgspec took 0.01–0.28 ms less. The prototype trailed msgspec by 0.92–1.01 ms even on repeated names in this driver. Disabling cyclic garbage collection in both benchmark processes widened the unique-name gap from 2.75–2.99 ms to 4.04–4.16 ms. Keep normal garbage collection enabled. The next experiment should time validated text conversion, reference handling and dictionary insertion separately.

**Limits and next steps.** Field buckets can interfere, and a field that begins with unique values can miss later repetition. In a separate test with 1,000 unique names followed by 9,000 identical ones, the prototype retained 10,000 strings. Periodic retries with field-specific slot selection reduced that to 1,025 but increased live strings on ordinary repeated orders from 14 to 20,012. Keep the existing slot selection and test retries separately. Prioritize field-based reuse, then evaluate inlining and numeric reuse independently on more distributions of prices and quantities.

**Verification.** All nine prototypes passed 129 focused tests and matched 125,837 differential outcomes each, including 2,112 additional numeric and record-boundary checks. The field and inlining combination, with and without numeric reuse, passed the installed Python suite (1,114 passed, one skipped), Cargo formatting, Clippy with warnings denied and Rust workspace tests. The combined prototype reserved 1,512,681 managed bytes for fixed-shape reports at 100K, 1M and 5M orders, up from 1,512,361. In the two 100K sparse flat controls, JSON time fell 15.0–15.5%, prepared Python time rose 1.1–2.0% and Arrow time rose 0.6–1.9%. These controls lack same-wheel noise measurements. Phase 0.7 release gates remain pending.

### Field and number cache implementation

The release wheel built with field-based string reuse, selective inlining and the eight-slot numeric cache was compared with `6efaf3df` and msgspec 0.20.0 on macOS ARM64, CPython 3.11.14. Each entry gives the two session medians. Each session rotated route order across six fresh processes per route, with one warm-up and five measured calls. For retained orders the verifier checked dictionary values, types and key order.

| 10,000 orders | Previous Licanius, ms | New Licanius, ms | msgspec TypedDict, ms |
| --- | ---: | ---: | ---: |
| Repeated values | 24.94 / 25.50 | 24.24 / 24.54 | 24.61 / 24.56 |
| Unique short product names | 28.78 / 29.46 | 26.15 / 26.76 | 24.43 / 24.47 |
| All strings unique with colliding fingerprints | 27.89 / 28.15 | 26.95 / 27.38 | 22.86 / 23.37 |
| Repeated values followed by unique colliding strings | 28.76 / 29.20 | 27.08 / 27.17 | 22.85 / 23.19 |
| Unique ASCII and multibyte names, 7–120 bytes | 34.16 / 34.54 | 31.00 / 31.77 | 27.85 / 28.46 |
| Unique prices | 26.17 / 26.66 | 26.07 / 26.85 | 24.66 / 24.95 |
| Strict report, zero retained errors | 8.72 / 8.66 | 6.96 / 6.99 | — |

The new wheel closed 54–60% of the gap on unique short names and 46–50% on mixed-length names. Every unique-string workload improved in both sessions, with improvements exceeding its same-wheel variation. Unique prices were 0.4% faster in one session and 0.7% slower in the other. Repeated orders edged ahead of msgspec in both six-process controls. The separate three-process matched suite split the result on that fixture, with Licanius at 24.19 / 24.96 ms and msgspec at 24.47 / 24.57 ms. Consistent parity across runs remains unproven.

The compact JSON report reserved 1,512,681 managed bytes at 100K, 1M and 5M orders, 320 bytes above the previous wheel. The nested output reservation increased by 352 bytes. The installed wheel passed 1,117 Python tests with one skip, all eight stress tests and 160 tests without PyArrow on each of CPython 3.11 and 3.14. It matched 125,837 differential outcomes and the peer audit. Cargo formatting, Clippy with warnings denied, Rust workspace tests and mypy passed. Ruff 0.16.3 reported the same 40 diagnostics on both revisions for the package and Phase 0.7 tests. Release gates remain pending. [Measurements, wheel hashes and verification](phase-0.7-json-field-reuse-implementation-macos-arm64.json.gz)

## Matched-result msgspec benchmarks

Two serial sessions ran the forward-scanner wheel built from `78e6513fa56bb24939010e7287c1eb9e217399dd` and msgspec 0.20.0 on the same macOS ARM64 host with CPython 3.11.14. Each fixture contains 10,000 orders. The sessions rotated engine order and used three fresh processes per route with one warm-up and five timed calls. Each value below is the median of the three process medians for one session. Fixture loading, schema setup, and result checks were outside the timers. The runner checked the installed native module against the wheel before each session and verified the input hash in every worker. [Raw timing samples, artifact hashes, and semantic audit](phase-0.7-msgspec-matched-macos-arm64.json.gz) · [Reproduction commands](../../benchmarks/README.md#comparing-results-with-msgspec)

### Boolean acceptance

Both routes return the same Boolean on the three fixtures. Licanius reads `.valid` from strict validation with `max_errors=0` and scans the entire input. msgspec uses typed-dictionary decoding for JSON and bulk typed-dictionary conversion for prepared Python records. It discards any output inside the timed call and stops at the first validation error. The invalid fixtures have one zero quantity in either the first or last order.

| 10K orders | Licanius, ms | msgspec, ms |
| --- | ---: | ---: |
| JSON, valid | 12.63 / 12.82 | 29.63 / 29.33 |
| JSON, first order invalid | 12.93 / 12.83 | 0.0020 / 0.0020 |
| JSON, last order invalid | 12.63 / 12.81 | 29.31 / 29.35 |
| Prepared Python, valid | 14.01 / 13.99 | 28.77 / 29.54 |
| Prepared Python, first order invalid | 13.93 / 14.81 | 0.0080 / 0.0093 |
| Prepared Python, last order invalid | 14.04 / 14.32 | 28.59 / 31.95 |

These are times per decision. A first-order rejection can leave almost the entire input unread. The previous prepared-Python chart measured per-row Struct conversion and discard against a complete Licanius report.

### Retained JSON dictionaries

On the valid fixture, Licanius `coerce_json` took **33.50 / 33.67 ms** and direct msgspec TypedDict decoding took **23.23 / 24.10 ms**. The runner verified all 10,000 returned dictionaries, including nested values, exact types, and key order, without projecting either output. Licanius also produces a report and enforces its document and schema rules. The measured difference is the latency to obtain the same dictionaries through the two public routes on this fixture. The timing alone cannot attribute the difference to any specific check.

### Exact JSON reports

The three routes returned the same number of findings and the same ordered prefix of row indices, nested paths, and finding codes. Both decode-first routes decoded to plain Python values before applying Licanius row validation inside the timer.

| 10K orders | Licanius native JSON, ms | msgspec decode + Licanius rows, ms | Python `json` decode + Licanius rows, ms |
| --- | ---: | ---: | ---: |
| Sparse failures, 10 findings and 10 details | 12.74 / 13.07 | 42.37 / 42.36 | 56.20 / 56.66 |
| Every order fails, 10,000 findings and 100 details | 12.81 / 12.83 | 43.61 / 43.21 | 56.99 / 56.78 |

msgspec has no direct mode that returns an exact finding count and an ordered capped prefix. The decode-first comparison covers well-formed JSON with unique keys. Both decode-first routes accept the audited duplicate-key documents because the decoder has already collapsed the keys. The typed msgspec route also accepts unknown keys and an integer token in a float field on the audit fixtures. The full native JSON contract includes duplicate rejection and document limits. These are single-host workload results. Release gates remain pending.

## Build and method

The candidate was built with `maturin build --release --locked` on macOS ARM64 using CPython 3.11.14 and PyArrow 23.0.1. The source revision was `373e237e0da37457a402eb0dba1fee134e60f6dc`, with source patch SHA-256 `a15b183e46d896a594b7ed8df8a19b0b72c0e625f6ee0809eece9868d7a592d1`.

| Artifact | SHA-256 |
| --- | --- |
| Candidate wheel | `9f984436fefc66ad06123933890d653a96db197d58fd544b33922ca357dbeda7` |
| Candidate native module | `d9f7a7d71a2abeba9e4243d401fa4d18a929c4a8c5d8fe5b29f8d7b5c45b7f48` |
| Immediate predecessor wheel | `387e8280b76f87ac71ba35b92e44df957a9d3132216161f1bcd8e8cfa240a5b7` |
| Published 0.6.0 wheel | `fceca2106a9d84fe8bead21ce8962be5d87a79c7d6f24e9f985ff7180c9c5925` |
| Benchmark runner | `e0bc9d4aa3cb336de29c7c4142a9fea5de4aee1f34f2aca79600399cc46e7708` |

Each paired case used three fresh processes, one warm-up and five measured calls per process. Input generation and schema setup were outside timed calls. The verifier checked exact results and fixture hashes. The table reports the pooled median across 15 calls. The [raw result](phase-0.7-final.json) retains the command, process samples, fixture hashes, workspace breakdowns and sampled RSS fields.

## Candidate versus the previous Phase 0.7 candidate

| Workload | Candidate | Previous candidate | Change |
| --- | ---: | ---: | ---: |
| 500K nested JSON strict report, sparse failures | 2,296.46 ms | 2,984.01 ms | −23.0% |
| 500K prepared Python rows, valid | 721.66 ms | 968.95 ms | −25.5% |
| 10K Python retained dictionaries, valid | 14.24 ms | 18.78 ms | −24.2% |
| 10K JSON retained dictionaries, valid | 70.49 ms | 95.88 ms | −26.5% |
| 10K Python rows, 64-code-point text | 17.97 ms | 32.19 ms | −44.2% |
| 10K Python rows, 128-code-point text | 23.41 ms | 43.93 ms | −46.7% |
| 10K JSON rows, reversed keys | 51.06 ms | 60.70 ms | −15.9% |
| 10K JSON rows, shuffled keys | 52.34 ms | 65.05 ms | −19.5% |
| 100K JSON children, width 10 | 13.03 ms | 15.39 ms | −15.3% |
| 100K JSON children, width 100 | 11.92 ms | 19.29 ms | −38.2% |
| 100K JSON children, width 1,000 | 11.64 ms | 60.38 ms | −80.7% |
| 500K complete Arrow orders, sparse failures | 307.63 ms | 307.51 ms | +0.0% |
| 500K Arrow quantity projection, sparse failures | 72.61 ms | 73.73 ms | −1.5% |

![Latency change for the final candidate relative to the previous Phase 0.7 candidate](../benchmark-graphics/phase-0.7-optimization-results.png)

The flat 100K JSON control was 4.75 ms on the final candidate, 4.74 ms on the previous candidate and 4.30 ms on the published 0.6.0 wheel. That is a 0.3% change against the previous Phase 0.7 candidate and 10.5% slower than the published wheel, below the documented 15% repeatable-investigation threshold. This control has a separate flat dispatch path; the run did not rebuild published 0.6.0 source locally to isolate the difference.

The selected results and flat control were measured in [phase-0.7-final.json](phase-0.7-final.json). Earlier baseline attribution remains in [phase-0.7-optimization.json](phase-0.7-optimization.json). The fixed-shape workspace run is in [phase-0.7-capacity.json](phase-0.7-capacity.json): managed Arrow workspace remained exactly 81,936 bytes at 100K, 1M and 5M rows for both builds.

![Managed Arrow workspace at fixed schema and worker count from 100K through 5M rows](../benchmark-graphics/phase-0.7-workspace-capacity.png)

Managed bytes are reported separately from producer buffers and sampled process RSS.

## Measured implementation decisions

- The JSON reader scopes duplicate-key entries and their byte storage to the current open objects, while preserving ancestor keys and cumulative member limits.
- Nested schema fields cache interpreter-owned Python key objects for JSON output. Python row scanning checks the expected exact-string key first and keeps the fallback lookup.
- Python row text validation uses a bounded inline UCS-4 buffer through 128 code points. Its scratch is included in managed workspace accounting, and invalid Unicode and validation precedence remain covered by tests.
- This candidate streamed nested struct members in schema order and collected the remaining object at the first mismatch. Root objects used the validated collection pass. The paired run reduced the 500K strict report latency by 23.0%. Ordered, reversed and shuffled inputs and retained output were also measured.
- Python row traversal moves an owned dictionary entry into the recursive scan and restores it after scanning, avoiding one redundant reference clone while keeping the owner alive through recursion. The isolated 500K valid-row probe improved 6.5%; the retained-output probe changed by 0.8%, within variation. The integrated final run improved the 500K case by 25.5% against the previous Phase 0.7 candidate.
- Direct streaming of unconstrained list arrays was measured and removed: the 500K report was only 0.8% faster, while retained output was unchanged within measurement noise. See [the array stream probe](phase-0.7-array-stream-probe.json). The isolated ownership and nested-object stream probes are [here](phase-0.7-python-ownership-probe.json) and [here](phase-0.7-nested-object-stream-probe.json).
- The benchmark runner records installed wheel and native-module hashes, source revisions, build flags and fixtures. It supports paired predecessor builds, selected workloads, sibling-width probes and flat-versus-nested path smoke checks.

The remaining larger release matrix, owner review and universal Phase 0.7 acceptance gates are still required before release.

## Arrow optimization decision

The per-schema bound-view prototype was slower in two paired 500K runs. The full Arrow case regressed by 14.8% and 15.4%; the quantity projection regressed by 13.9% and 15.5%. It was removed. A contiguous-child block-scan prototype was also removed after its 16-row version measured 2.3% slower on the projected case, within observed variation, and did not improve the full order case. The projected prototype data is in [phase-0.7-arrow-block-prototype.json](phase-0.7-arrow-block-prototype.json); the repeated bound-view comparison is in [phase-0.7-arrow-bound-run1.json](phase-0.7-arrow-bound-run1.json) and [phase-0.7-arrow-bound-run2.json](phase-0.7-arrow-bound-run2.json).

The final candidate keeps the existing general Arrow traversal. No Arrow fast path or extra Arrow view reservation remains in source.

## Verification and release status

The candidate was rebuilt and installed before the final full suite. The verification wheel SHA-256 was `ee5fd2d1df778e4aabbef92d543770d2672892dc9b96edbcfbdd6f3cb771c6e1`; its native module hash matched the measured candidate above. Rust formatting, Clippy with warnings denied, and all 10 Rust library tests passed. The full installed-wheel Python suite passed with **1,072 passed, 1 skipped**. Mypy reported no issues in the 10 checked Python source files, and Ruff passed on all changed Python files.

The repository-wide `ruff check .` still reports 82 diagnostics in files outside this change; the changed Python files pass. This local implementation evidence does not satisfy the broader Phase 0.7 acceptance matrix. The release gates and owner review remain pending.

## Follow-up experiments against the optimized candidate

Three isolated prototypes were built on macOS ARM64 from `2b8f5088e3d3f6b312fea5b42f56f9b0461ad41d`. Each comparison used installed wheels, the same benchmark fixtures and verifier, and three fresh processes with one warm-up and five timed calls each. Table values are pooled medians. Negative percentages mean lower latency.

| Prototype | Primary workload | Baseline | Prototype | Change |
| --- | --- | ---: | ---: | ---: |
| Borrow unescaped JSON keys | 10K retained JSON dictionaries | 74.14 ms | 70.55 ms | −4.8% |
| Reuse array lengths from preflight | 10K retained JSON dictionaries | 75.29 ms | 64.17 ms | −14.8% |
| Reuse array lengths from preflight | 100K sparse JSON report | 468.30 ms | 362.91 ms | −22.5% |
| Validate ordered Python fields before staging entries | 100K valid prepared rows | 146.96 ms | 134.91 ms | −8.2% |

Borrowing keys kept planned workspace constant. Escaped keys still use decoded scratch, and duplicate detection compares their decoded bytes with the input bytes of borrowed keys. The array prototype reserves 32 spans per record and uses the original counting path if a span is absent. It adds 800 managed bytes in the measured nested JSON cases, including the reservation metadata. The ordered Python prototype applies to strict reports and stages the remaining fields at the first mismatch. Its shuffled 10K row median increased 1.2%, and Python retained output increased 1.4% in the isolated run.

### Combined prototype

| Workload | Baseline | Combined | Change |
| --- | ---: | ---: | ---: |
| 500K sparse nested JSON report | 2,367.22 ms | 1,783.06 ms | −24.7% |
| 500K valid prepared Python rows | 742.26 ms | 677.51 ms | −8.7% |
| 10K retained JSON dictionaries | 72.79 ms | 62.64 ms | −13.9% |
| 10K retained JSON dictionaries with escapes | 45.09 ms | 37.63 ms | −16.6% |
| 10K shuffled JSON report | 52.58 ms | 42.16 ms | −19.8% |
| 10K shuffled prepared Python rows | 18.60 ms | 18.57 ms | −0.2% |
| 100K flat JSON report | 4.83 ms | 4.75 ms | −1.7% |
| 100K flat Python report | 3.61 ms | 3.67 ms | +1.8% |

Standard-library decode plus Licanius took 56.84 ms on the same 10K valid-output case. Native output remains 10.2% slower on that comparison. The four prototype wheels each passed the 64 targeted tests and focused checks for cache overflow fallback, declaration order after an input key mismatch, and duplicate keys written once literally and once with an escape. The combined installed wheel passed the full Python suite with 1,072 passed and 1 skipped.

### Repeat runs and decision

- **Array span cache first.** The isolated repeat cut 10K valid retained JSON latency by 12.5% and escaped output latency by 18.2%. The cache has the largest measured benefit and keeps scratch independent of row count.
- **Ordered Python traversal second.** The isolated repeat cut 100K valid-row latency by 7.5%. The shuffled case was 0.5% slower in the repeat and essentially unchanged on the combined wheel.
- **Borrowed keys are a smaller follow-up.** The isolated repeat cut retained JSON latency by 1.1% on valid input, and escaped output was effectively unchanged. Adding borrowed keys on top of the array cache lowered valid retained output from 63.73 to 61.41 ms and lowered the 100K sparse JSON report from 371.52 to 354.74 ms. Those direct comparisons show a 3.6% and 4.5% benefit respectively. Both wheels use the same JSON array cache and neither enables ordered Python traversal on the timed JSON paths.

The [experiment evidence](phase-0.7-catchup-experiments.json) includes fixture and wheel hashes, per-process timings, sampled RSS, managed bytes and the exact prototype patches. The prototypes were built outside the main checkout. The release gates remain pending.

## Msgspec catch-up investigation

Three fresh-process sessions compared the best shared-path-stack candidate with msgspec 0.20.0 on macOS ARM64. The Python case was 500K valid prepared rows; the JSON case returned 10K normalized dictionaries. Licanius measured 608.4 ms versus 426.1 ms for msgspec Struct conversion and discard on Python rows, and 60.7 ms versus 26.0 ms for direct msgspec TypedDict decoding on retained JSON. Licanius still needs about 30.0% less Python latency and 57.2% less JSON latency to tie. The graph shows the medians and spread across sessions.

![Three-session Licanius and msgspec latency comparison](../benchmark-graphics/phase-0.7-msgspec-comparison.png)

The shared mutable path stack improved the combined prototype by 7.3% on 500K valid rows across two sessions and improved shuffled and all-invalid row cases. Its installed wheel passed the full Python suite (**1,072 passed, 1 skipped**) and the Section 5 controls. A safe exact-size-list prototype passed 64 targeted tests but made retained JSON output 7.6% slower and was rejected.

Native report-only JSON validation beat Python `json.loads` plus Licanius row validation on the shared valid input (34.9 ms versus 58.6 ms). Retaining normalized output raised native JSON time to 58.4 ms in that session; direct TypedDict decoding took 26.9 ms. The follow-up Time Profiler sample weights attribute 19.04% of normalized-output self samples to cyclic-GC collection and show additional allocator/container work. They do not provide per-order operation counts. The GC-disabled diagnostic is not a safe library strategy and still leaves 44.11% to reduce to tie msgspec TypedDict. Keep a larger scanner rewrite gated on stronger before-and-after evidence.

The [investigation evidence](phase-0.7-msgspec-investigation.json) contains raw samples, source manifests, wheel and native-module hashes, the semantic audit, profiler reports and fixed-workspace controls. This is single-host ARM64 evidence; a second-machine run is still needed for broader claims. Phase 0.7 release gates and owner review remain pending.

### Follow-up profiles and traversal experiments

The [self-time evidence](phase-0.7-msgspec-self-time.json) adds Instruments top-frame sample weights for nested Python rows, a flat Python control, JSON report-only validation and normalized JSON output. Recursive row scanning and text validation dominate the nested Python profile. Normalized JSON output shows 19.04% self samples in cyclic-GC collection; disabling GC for the timed loop cut latency by 16.09%, but still left 44.11% to reduce to tie msgspec TypedDict. GC behavior remains unchanged.

Three installed-wheel traversal probes found no production candidate. Ordered key pointer identity stayed within noise, an all-key pointer map regressed all four cases by 6.2–15.2%, and direct scalar validation regressed ordered valid and sparse cases by 1.7% and 4.4%. Each wheel passed the full Python suite; the later Rust variants also passed formatting, Clippy and workspace tests. The probes remain outside the repository’s implementation. Safe PyO3 dictionary pre-sizing is unavailable in version 0.29, while its FFI omits the private presizing entry point and using it would require a private unsafe FFI call, outside the project safety boundary. Detailed paired samples and artifact hashes are in the evidence JSON. Release gates remain pending.
