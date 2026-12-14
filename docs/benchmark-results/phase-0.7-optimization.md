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

### Python string creation and dictionary insertion

With the field and number caches at `2f31c783`, the extra time to create unique product names accounts for part of Licanius’s slowdown relative to repeated names. The comparison with msgspec also depends on how many values each decoder creates. On 10,000 orders with unique short product names, Licanius created 100,007 Python strings because it could reuse address values. msgspec 0.20.0 created 160,000. Both inserted 420,000 dictionary entries.

The following estimates are in milliseconds per 10,000 orders. Each pair gives the two session medians. Separate instrumented builds sampled roughly one operation in 64 and subtracted an empty timing interval. Creation covers the Python string constructor and any copy. Insertion includes releasing the temporary value reference and, for Licanius, retrieving the compiled key. The estimates use different timer implementations and include instrumentation effects. The repeated Licanius case had only 14 creations and one sample per call, too few to estimate reliably.

| Input | Licanius creation | msgspec creation | Licanius insertion | msgspec insertion |
| --- | ---: | ---: | ---: | ---: |
| Repeated values | — | 0.83 / 1.19 | 3.49 / 3.51 | 3.08 / 3.09 |
| Unique short names | 1.00 / 1.07 | 1.33 / 1.24 | 3.45 / 3.59 | 3.03 / 3.17 |
| All strings unique, colliding fingerprints | 1.49 / 1.44 | 1.69 / 1.25 | 3.79 / 3.47 | 3.20 / 3.16 |
| Mixed-length names | 3.06 / 3.05 | 3.64 / 3.63 | 3.18 / 3.23 | 3.11 / 3.09 |

On short unique names the two measured operations together cost Licanius about 0.09 / 0.25 ms more than msgspec. On mixed lengths they cost about 0.51 / 0.44 ms less. These measurements leave most of the end-to-end gap unexplained. The insertion difference on short names also appeared on repeated names.

A separate C extension timed each operation as a batch. It created 100,000 fresh Python strings from prepared product names, then inserted the names, prices and quantities into 100,000 preallocated empty dictionaries. The UTF-8 constructor took 1.44 / 1.07 ms for short unique names and the 300,000 insertions took 3.23 / 3.07 ms. Allocating and copying proven ASCII directly, as msgspec does, took 1.10 / 1.08 ms for creation. The advantage varied by session. Using the stable ABI Latin-1 decoder for proven ASCII took 1.40 / 1.34 ms. Both Licanius variants using this decoder also slowed unique names in full calls, including the variant that reused the reader’s ASCII check for character counts.

**Full-call measurements.** Six prototypes ran as isolated release wheels. Two advanced to the first confirmation run. The first inlined scalar scanning, Python value creation, cache access and dictionary insertion. The second added a bit mask to locate the first quote, escape or control byte in each eight-byte block. Both retain the existing UTF-8, rule, record and document checks. The first five rows compare uninstrumented `coerce_json` and strict msgspec TypedDict decoding on shared valid inputs on macOS ARM64 with CPython 3.11.14. Licanius also returned its report. Each session rotated six fresh processes per route with one warm-up and five timed calls per process. The second session reversed case and route order. The verifier checked exact values, types and key order outside timing.

| 10,000 orders, ms | Licanius 2f31c783 | Inlining | Inlining and bit mask | msgspec |
| --- | ---: | ---: | ---: | ---: |
| Repeated values | 24.91 / 24.86 | 24.60 / 24.14 | 24.29 / 24.25 | 24.89 / 25.15 |
| Unique short names | 26.74 / 26.83 | 26.18 / 26.28 | 26.15 / 26.15 | 24.88 / 24.71 |
| All strings unique with colliding fingerprints | 27.20 / 27.61 | 26.71 / 27.45 | 26.64 / 26.93 | 23.05 / 23.57 |
| Repeated then unique colliding strings | 27.75 / 27.32 | 27.02 / 26.90 | 27.02 / 26.76 | 23.51 / 23.80 |
| Mixed-length unique names | 32.04 / 32.01 | 31.30 / 31.12 | 31.07 / 31.24 | 28.63 / 28.77 |
| Strict report, zero retained errors | 7.01 / 7.15 | 7.22 / 7.22 | 7.42 / 7.51 | — |

The combination closed 32% of the short unique-name gap and 24–28% of the mixed-length gap. Repeated orders took 2.4–2.5% less time than the baseline. Repeating the baseline wheel under a second label produced differences of at most 1.4% across those fixtures. The combination also increased strict report time by 5.2–5.8%. The report, escaped and late-invalid controls used three fresh processes per route. Escaped orders and late failures both took less time in these sessions.

**Inlining only the output helpers.** A follow-up limited inlining to dictionary insertion, scalar boxing and the string and float caches. It used six fresh processes for every case, including strict reports. Compare each result with its own baseline.

| 10,000 orders, ms | Licanius 2f31c783 | Output helpers only | msgspec |
| --- | ---: | ---: | ---: |
| Repeated values | 24.92 / 24.56 | 24.39 / 24.43 | 25.00 / 24.92 |
| Unique short names | 26.83 / 26.68 | 26.45 / 26.20 | 24.75 / 24.70 |
| All strings unique with colliding fingerprints | 27.36 / 27.52 | 27.10 / 27.31 | 23.58 / 23.67 |
| Repeated then unique colliding strings | 27.49 / 27.46 | 26.90 / 27.15 | 23.36 / 23.50 |
| Mixed-length unique names | 31.79 / 31.89 | 31.15 / 31.20 | 28.33 / 28.93 |
| Strict report, zero retained errors | 7.13 / 6.98 | 6.84 / 6.94 | — |

Inlining only the output helpers closed 18–24% of the short unique-name gap and 18–23% of the mixed-length gap. Time fell by 1.4–1.8% and 2.0–2.1% respectively, compared with at most 0.34% variation between identical wheels on these fixtures. Repeated orders and reports were faster in both runs, with second-session differences inside same-wheel variation. This is the smallest candidate with repeatable unique-name gains and no observed repeated-value or report regression. The bit mask would merit another trial if it can be restricted to output construction.

Each of the six prototypes matched 123,725 differential outcomes and passed 132 focused installed-wheel tests. The three confirmation builds also matched 2,112 numeric checks and 10,184 checks for strings around the borrowing limit. Each passed 1,117 Python tests with one skip, Rust workspace tests, formatting and Clippy with warnings denied. Compact reports reserved 1,512,681 managed bytes at 100K, 1M and 5M orders on all three builds and the baseline. The results describe one host. Phase 0.7 release gates remain pending. [Timing samples, instrumentation, candidate diffs and checks](phase-0.7-json-string-creation-macos-arm64.json.gz)

### Nested JSON output inlining

The production change adds inlining to dictionary insertion, scalar boxing and the string and float cache helpers. The installed release wheel was compared with `2f31c783` and msgspec 0.20.0 on macOS ARM64 and CPython 3.11.14. Each session used six fresh processes per route, with one warm-up and five measured calls per process. The runner checked dictionary values, exact types and key order outside timing. Licanius also produced a validation report.

| 10,000 orders, ms | Licanius 2f31c783 | Inlined output | msgspec TypedDict |
| --- | ---: | ---: | ---: |
| Repeated values | 24.01 / 24.51 | 23.61 / 23.89 | 23.93 / 24.55 |
| Unique short names | 25.79 / 26.21 | 25.41 / 25.78 | 23.71 / 24.20 |
| Mixed-length unique names | 30.89 / 31.17 | 30.09 / 30.49 | 27.98 / 27.91 |
| All strings unique with colliding fingerprints | 26.77 / 26.89 | 26.40 / 26.36 | 22.71 / 22.98 |
| Repeated then unique colliding strings | 26.72 / 26.93 | 26.15 / 26.38 | 22.85 / 22.85 |
| Strict report, zero retained errors | 6.88 / 7.09 | 6.92 / 6.81 | — |

The new wheel reduced elapsed time by 1.6–2.5% for repeated values, 1.5–1.7% for short unique names and 2.2–2.6% for mixed-length names. Same-wheel differences on those fixtures were at most 0.6%. In the two sessions, the short unique-name gap narrowed by 18% and 22%, leaving 1.70 ms and 1.58 ms to msgspec. Strict report time rose 0.6% in one session and fell 4.0% in the other. The same-wheel report varied by up to 3.4%.

The installed wheel matched 136,021 differential outcomes, including string and number boundaries, plus the peer audit. It passed 1,117 Python tests with one skip, eight stress tests, and 160 tests without PyArrow on each of CPython 3.11 and 3.14. Cargo formatting, Clippy with warnings denied, Rust workspace tests, and mypy passed. Ruff reported the same 40 diagnostics as the baseline. Compact reports reserved 1,512,681 managed bytes at 100K, 1M and 5M orders on both builds. These measurements cover one host. Phase 0.7 release gates remain pending. [Raw timings, wheel hashes and verification](phase-0.7-json-output-inlining-macos-arm64.json.gz)

### Remaining JSON string costs after output inlining

The largest repeatable saving on the standard unique-name cases came from specializing one text rule. The current nested reader counts every Unicode scalar and evaluates the general text rules for each product name. An isolated wheel recognized fields whose only constraint was `MinLength(1)` at schema compilation. After the existing Unicode checks, an empty slice fails with `min_length` and every other valid UTF-8 slice passes. Combined rules still use the full evaluator.

**Full orders.** The baseline was the inlined wheel above. Both Licanius builds returned the ordered dictionaries and a validation report. The strict msgspec 0.20.0 TypedDict decoder returned the same dictionaries on these valid inputs. Two sessions on macOS ARM64 and CPython 3.11.14 each used six fresh processes per route, one warm-up and five timed calls per process. Session two reversed case and route order. The runner checked values, exact types and key order outside timing.

| 10,000 orders, ms | Inlined baseline | Nonempty check | msgspec |
| --- | ---: | ---: | ---: |
| Repeated values | 24.85 / 24.23 | 23.46 / 23.62 | 24.60 / 25.20 |
| Unique short names | 26.05 / 26.36 | 25.62 / 25.89 | 24.25 / 24.86 |
| Mixed-length unique names | 31.32 / 31.10 | 30.07 / 30.34 | 28.44 / 28.72 |
| Unique names and addresses with shared ends | 27.07 / 26.97 | 26.88 / 26.60 | 23.53 / 23.57 |

The prototype closed 24–31% of the short-name gap, 32–43% of the mixed-length gap and 5–11% of the gap with unique addresses and names. For short and mixed names the identical baseline wheel varied by at most 0.69%. Repeated orders improved by 2.51–5.58%, with same-wheel variation of up to 3.11%. In the initial three-process trials, strict reports with zero retained errors improved by 5.70–7.60%.

**Where the time goes.** Separate diagnostics used three fresh processes per route in each session. With 100,000 unique 18-byte names in lists across 5,000 containers, Licanius took 4.42 / 4.48 ms, the prototype 3.90 / 3.91 ms and msgspec 2.60 / 2.63 ms. This leaves about 1.3 ms even without a dictionary per name. At 64 bytes, switching the suffix from ASCII to multibyte text raised the prototype’s gap from 0.73–0.82 ms to 2.41–2.58 ms. The reader validates UTF-8 and Python decodes the string for output. These measurements do not separate those costs.

**A separate length boundary.** Moving from 127 to 128 ASCII bytes per name increased baseline time from 6.92–6.99 ms to 17.33–17.52 ms. Coercibility reports alone rose from 3.06–3.10 ms to 13.66–14.60 ms. The closing quote falls outside the 128-byte window, so the general decoder scans the string again and copies it into scratch. The standard mixed-length fixture stops at 120 bytes. A follow-up should try continuing the checked scan for long unescaped spans while preserving record, token, escape and UTF-8 checks.

**Cache behavior.** Among 64 sets of 16 repeated strings, the current cache retained exactly 16 live Python strings in 14 sets. Probing up to four adjacent slots raised that to 63 sets. One repeated fixture fell from 40,012 live strings to 16. On equal-size inputs with all 160,000 names and address values unique, the baseline took 26.89 / 26.94 ms with varied fingerprints and 26.63 / 26.82 ms with shared ends. Extra probes helped particular repeated sets and added 0.35–1.00% on these all-unique fixtures. Prefer the current cache. Locating the first marked byte with a bit mask saved about 1% on short unique names, close to same-wheel variation. Combining key and colon parsing or checking cached numbers earlier gave no consistent improvement.

**Checks and decision.** The rule prototype matched 133,909 differential outcomes, 2,112 additional numeric checks and 1,323 targeted text checks covering empty, invalid, escaped, multibyte and combined-rule inputs at error caps of 0, 1 and 100. It passed 1,117 installed-wheel tests with one skip, Rust workspace tests, formatting and Clippy with warnings denied. Compact reports reserved 1,512,681 managed bytes at 100K, 1M and 5M orders on both builds.

On a follow-up using six fresh processes per route and nine calls per process, flat Python row validation slowed by 2.46–2.90% versus 0.83–0.95% variation between identical wheels. Flat JSON improved by 2.31–2.55%. Arrow varied from −0.31% to +1.52%. The flat schema has two integer fields, so the row slowdown needs a separate explanation. Keep the specialization experimental and test storing the decision in the nested JSON plan before adopting it. These are single-host results. Phase 0.7 release gates remain pending. [Raw samples, prototype diffs and checks](phase-0.7-json-string-distribution-macos-arm64.json.gz)

### Compiled nonempty rule and long string borrowing

The compiled nested JSON plan recognizes text leaves whose only predicate is `MinLength(1)`. Once the reader has validated Unicode, these fields only need an emptiness check. The general evaluator still handles combined rules. A plain 128-byte prefix now leads to a continuation scan up to the existing token and record bounds. The reader borrows a valid unescaped slice directly from the input. Escapes, invalid UTF-8 and limit failures fall back to the general decoder, which preserves error precedence and offsets.

Two serial sessions used the installed output-inlining baseline, a wheel with the compiled rule alone, a wheel with both changes and msgspec 0.20.0 on macOS ARM64 and CPython 3.11.14. Each session used six fresh processes per route and five measured calls after warming up. The comparison verifies all dictionary values, exact types and key order. Each Licanius result also includes a validation report.

| 10,000 orders, ms | Inlined baseline | Compiled rule | Both changes | msgspec |
| --- | ---: | ---: | ---: | ---: |
| Repeated values | 23.83 / 24.46 | 23.05 / 23.48 | 23.25 / 23.79 | 24.62 / 24.95 |
| Unique short names | 25.67 / 26.40 | 25.15 / 25.81 | 25.33 / 25.75 | 24.18 / 24.73 |
| Mixed-length unique names | 30.77 / 31.26 | 29.57 / 29.96 | 29.97 / 30.11 | 28.64 / 28.63 |
| Unique names and addresses with shared ends | 26.81 / 27.01 | 26.16 / 26.36 | 26.58 / 26.30 | 23.41 / 23.37 |
| Repeated then unique strings with shared ends | 27.06 / 26.84 | 26.05 / 26.28 | 26.22 / 26.60 | 23.20 / 23.55 |
| Strict report, zero retained errors | 7.02 / 6.87 | 6.19 / 6.17 | 6.48 / 6.48 | — |

The combined build was 2.43–2.75% faster on repeated orders and 2.62–3.66% faster on mixed-length names. The short-name gap was 1.02–1.15 ms. The short-name improvement was within same-wheel variation in the first session and exceeded it in the second. The rule-only build ran faster on repeated and mixed-length orders in both sessions. The continuation adds its main benefit on names longer than the initial window. Escaped, reordered, coercing and late-invalid order timings are in the archive.

| 100,000 distinct names in lists, ms | Inlined baseline | Both changes | msgspec |
| --- | ---: | ---: | ---: |
| 64-byte ASCII | 5.61 / 5.54 | 4.52 / 4.54 | 3.79 / 3.79 |
| 64-byte UTF-8 with multibyte suffix | 11.01 / 10.70 | 9.80 / 9.69 | 7.56 / 7.53 |
| 127-byte ASCII | 6.75 / 6.83 | 5.67 / 5.62 | 5.31 / 5.25 |
| 128-byte ASCII | 17.33 / 17.15 | 6.16 / 5.87 | 5.62 / 5.41 |
| 1,024-byte ASCII | 100.15 / 96.19 | 21.67 / 21.81 | 27.47 / 27.71 |
| 1,024-byte UTF-8 with multibyte suffix | 365.62 / 358.33 | 85.59 / 83.54 | 63.75 / 65.22 |
| 1,024-byte ASCII with an escaped quote | 99.25 / 95.86 | 106.88 / 106.63 | 28.58 / 28.48 |

The continuation removes the sharp rise at 128 bytes in the two measured sessions. Names with a final escape took 7.68–11.23% longer in the 1,024-byte fixture because the borrow attempt scans their prefix before the general decoder restarts. The standard escaped-order control improved by 2.47–3.87%. For the 64-byte names, changing the suffix from ASCII to multibyte text increased the combined wheel's report-only time from 1.34 / 1.36 ms to 3.20 / 3.28 ms. This places part of the cost before Python string creation. Python still decodes UTF-8 to build its owned Unicode representation. Switching between PyO3's string constructors would still call the same CPython UTF-8 API.

Flat JSON took 1.50–2.23% less time, and flat Arrow took 0.36–5.53% more, on calls lasting about 0.11 ms. Flat Python rows took 1.03–2.14% longer in the first pair. With twelve fresh processes per session, the difference narrowed to 0.47–0.59%, compared with up to 0.51% variation when timing the same wheel twice. Compact JSON retained exactly 1,512,681 managed bytes for 100K, 1M and 5M orders on both wheels. The installed suite passed 1,119 tests with one skip. Differential checks, the peer audit, Rust tests and Clippy also passed. The phase lint selection and mypy passed. Full phase Ruff reported the same 40 findings as the baseline. Phase 0.7 release gates remain pending. [Raw timing samples, source patches and verification](phase-0.7-json-long-string-plan-macos-arm64.json.gz)

### Escaped strings and UTF-8 decoding experiments

Seven isolated release wheels used the compiled rule and long-string reader above as their baseline. The experiments ran on one macOS ARM64 host with CPython 3.11.14 and msgspec 0.20.0. Paired times show medians from two serial sessions with reversed case and route order. Each order session used six fresh processes per route for the final comparison. The initial screens and name arrays used three. Each process warmed up once and timed five calls. Output checks covered nested values, exact types and key order. Licanius also returned its validation report.

**Where an escape occurs matters.** When borrowing fails at a backslash, the general decoder restarts at the opening quote and copies plain text one character at a time. These arrays hold distinct 1,024-byte names. Moving a single escaped quote changes its position while keeping the encoded length constant.

| 10,000 names, ms | Current | Reuse prefix | Copy runs | msgspec |
| --- | ---: | ---: | ---: | ---: |
| Quote after 18 bytes | 9.45 / 9.46 | 9.47 / 9.46 | 2.33 / 2.34 | 2.45 / 2.45 |
| Quote halfway through | 9.90 / 9.88 | 5.91 / 5.95 | 2.99 / 3.04 | 2.36 / 2.37 |
| Quote at the end | 10.23 / 10.25 | 2.27 / 2.24 | 3.10 / 3.11 | 2.44 / 2.46 |
| 32 quotes | 9.67 / 9.66 | 9.71 / 9.69 | 7.93 / 7.81 | 3.53 / 3.53 |
| Multibyte suffix and final quote | 36.42 / 35.86 | 11.22 / 11.55 | 37.61 / 37.67 | 5.96 / 6.19 |

Reusing the validated prefix saved the most time on a late quote. An early quote left nearly the entire string to decode. Copying validated runs inside the general decoder helped both cases. Its first implementation checked for a run only at exact multiples of 32 bytes. Two-byte characters could step over every probe position. The combined prototype tests the distance traveled since the previous probe, so it also handles that alignment.

**Unique names.** A separate wheel moved plain `MinLength(1)` output ahead of general field lookup. It took 25.94 / 25.43 ms on short unique orders against 25.62 / 26.05 ms for the baseline. Checking syntax and using Python's strict UTF-8 decoder to create uncached strings reduced mixed-length orders to 28.72 / 29.06 ms, but added roughly 3% on repeated orders.

The combined prototype checks full byte equality against cached text first. For an uncached, unescaped, nonempty string with that sole rule, one strict Python decode both validates UTF-8 and creates the result. Any decoding failure returns to the reader for the canonical diagnostic. Reports, discarded output and other rule sets still use Rust validation. Escapes use the revised block copy.

| 10,000 orders, ms | Current | Prototype | Current rerun | msgspec |
| --- | ---: | ---: | ---: | ---: |
| Repeated values | 23.70 / 23.67 | 23.25 / 23.27 | 23.64 / 23.79 | 24.84 / 24.93 |
| Unique short names | 25.66 / 25.65 | 25.24 / 25.19 | 25.72 / 25.82 | 24.89 / 24.71 |
| Mixed-length unique names | 30.04 / 30.22 | 28.60 / 29.14 | 30.18 / 30.11 | 28.70 / 28.83 |
| Unique addresses and names with shared ends | 26.55 / 26.59 | 26.18 / 26.06 | 26.39 / 26.49 | 23.55 / 23.80 |
| Escaped orders | 15.23 / 15.18 | 14.99 / 15.05 | 15.23 / 15.23 | — |
| Strict report with cap zero | 6.63 / 6.47 | 6.37 / 6.35 | 6.34 / 6.51 | — |
| Late invalid value | 28.22 / 28.21 | 27.34 / 27.50 | 28.22 / 28.23 | — |

On 10,000 orders this closed 49–54% of the short-name gap. The remaining difference was 0.35 / 0.48 ms. For mixed lengths the prototype led by 0.10 ms in one session and trailed by 0.31 ms in the other. Repeated values improved by 1.7–1.9%. Unique addresses and names still trailed msgspec by 2.26–2.63 ms. The decoder optimization only applies to the product names in that schema.

| 100,000 names, ms | Current | Prototype | msgspec | Current report | Prototype report |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1,024-byte ASCII with final escaped quote | 107.20 / 106.91 | 34.68 / 34.75 | 28.63 / 28.69 | 96.67 / 97.96 | 22.63 / 22.59 |
| 1,024 bytes with multibyte suffix | 87.13 / 87.68 | 59.56 / 53.59 | 65.51 / 64.61 | 40.25 / 47.41 | 47.86 / 53.07 |
| 128-byte ASCII | 6.00 / 5.94 | 5.51 / 5.53 | 5.52 / 5.54 | 2.11 / 2.00 | 2.19 / 2.11 |

On the original 100,000-name fixture, the late-quote case improved by about 68% with retained output and about 77% in the coercibility report. Report-only calls still use Rust validation. The first long multibyte report pair ran 12–19% slower. A repeat gave +21.7% and −4.1%, while the same wheel varied by up to 10.9%. The 128-byte ASCII report repeated a smaller slowdown of 3.1–4.4% (about 0.1 ms).

The 10,000-name diagnostic still showed a short-ASCII gap of about 0.10 ms in lists with no per-name dictionaries. In the same diagnostic, 32 escaped quotes per name took 8.12 / 7.93 ms versus 3.55 / 3.53 ms for msgspec. Each escape ends a plain run and returns control to scalar decoding.

**Malformed input.** With the source allocated before tracing, a single 262,142-byte name ending in an invalid byte raised median peak Python allocations from 1,109 to 524,679 bytes when Python decoded first. These are seven-call `tracemalloc` measurements, separate from managed scratch and process RSS. A sixth build prevalidated plain strings longer than 128 bytes in Rust before calling Python. It restored the measured peak to 1,109 bytes. On long ASCII names this cost 16–18% because the reader had already established that the bytes were ASCII.

The seventh build reused the reader's ASCII check. It only prevalidated longer strings in Rust when the scan found a high bit. At 1,024 bytes this reduced the ASCII penalty to 3.1–3.7%. The measured invalid-token peak remained 1,109 bytes. A late escaped quote took 3.04 / 3.03 ms versus 10.23 / 10.32 ms on 10,000 names. Long unescaped multibyte names returned to baseline speed.

The following order comparison uses this last build and three fresh processes per route in each session.

| 10,000 orders, ms | Current | 128-byte cutoff with ASCII check | Current rerun | msgspec |
| --- | ---: | ---: | ---: | ---: |
| Repeated values | 25.06 / 24.94 | 23.85 / 23.40 | 24.40 / 24.01 | 25.65 / 25.74 |
| Unique short names | 26.47 / 26.03 | 25.57 / 25.57 | 26.28 / 26.09 | 25.13 / 24.89 |
| Mixed-length unique names | 30.13 / 30.16 | 28.87 / 28.83 | 30.28 / 30.28 | 28.66 / 28.78 |
| Unique addresses and names with shared ends | 26.76 / 26.79 | 26.33 / 26.32 | 26.75 / 26.45 | 23.35 / 23.64 |
| Escaped orders | 15.36 / 15.09 | 15.18 / 15.22 | 15.17 / 15.18 | — |
| Strict report with cap zero | 6.57 / 6.59 | 6.33 / 6.44 | 6.75 / 6.44 | — |

The last build is the strongest candidate for mixed-length orders. It reduced the gap to 0.05–0.20 ms, while short unique names still trailed by 0.44–0.68 ms. Repeated orders improved by 4.8–6.2%, with same-wheel variation up to 3.7%. Escaped orders varied in direction. Before adoption, preserve the existing long ASCII path and repeat the report controls. The remaining 2.68–2.97 ms gap when every address and name is unique merits a separate test on unconstrained address fields.

In the combined prototype, flat Python row times changed by +0.29% and −0.28% in the two sessions, within the variation between identical wheels. Flat JSON improved by 0.42–0.45%, and Arrow ranged from 2.50% faster to 2.38% slower. These controls used nine calls per process. Compact reports reserved 1,512,681 managed bytes on both wheels at 100K, 1M and 5M orders.

All seven wheels matched 133,909 earlier differential outcomes and 82,926 additional checks for octets, escapes, surrogate pairs, malformed UTF-8, cache bypass, capped findings and input limits. Each passed 134 focused installed tests. The three combined builds passed 1,119 Python tests with one skip, Rust workspace tests, formatting and Clippy with warnings denied. Phase 0.7 release gates remain pending. [Raw timings, source diffs and checks](phase-0.7-json-escape-and-utf8-macos-arm64.json.gz)

### Bounded JSON output decoding and escaped spans

The nested JSON plan classifies unconstrained text separately from text whose only constraint is `MinLength(1)`. For either eligible field, the output builder can check its cache against the original bytes and decode a cache miss with Python's strict UTF-8 decoder. An invalid byte sequence goes through the reader for the original document error and byte offset. The speculative decode is limited to 127 bytes of content. Long strings use the existing checked borrowing scan, including its ASCII proof, before Python creates the result. Other predicates, report-only validation and discarded output still use Rust validation.

The general decoder copies validated runs into its existing scratch buffer. It checks record and token bounds before copying and resumes the scalar decoder at escapes, control bytes or the first invalid UTF-8 sequence. This removes repeated per-character work even when a string has an early escape. No additional parser buffer is reserved.

The first build increased reordered-order time by 2.1–4.2%. The follow-up used the same borrow check for plain strings encountered during collection. The reordered-order change was -1.2% and -0.8% across its two sessions. That pass still checks syntax, UTF-8 and record and token limits.

The installed release wheel was compared with the earlier long-string build and msgspec 0.20.0 on macOS ARM64 and CPython 3.11.14. Each pair gives session medians from fresh processes with five measured calls after warm-up. The first order experiment used six processes for the shared valid cases and three for the remaining controls. The follow-up used six for reordered keys and three elsewhere. The second session reversed case and engine order, and a second label timed the identical baseline wheel. The harness verified exact values, Python types and key order outside timing. Licanius also returned its report.

| 10,000 orders, ms | Long-string baseline | Installed candidate | Baseline rerun | msgspec |
| --- | ---: | ---: | ---: | ---: |
| Repeated values | 23.37 / 23.49 | 22.70 / 23.00 | 23.46 / 23.51 | 24.69 / 24.52 |
| Unique short names | 25.35 / 25.62 | 24.88 / 25.04 | 25.43 / 25.44 | 24.24 / 24.71 |
| Mixed-length unique names | 29.78 / 29.76 | 28.09 / 28.34 | 29.92 / 30.10 | 28.49 / 28.61 |
| Unique names and addresses with shared ends | 26.04 / 26.37 | 25.50 / 25.55 | 26.41 / 26.32 | 23.22 / 23.30 |
| Reordered keys | 47.82 / 47.87 | 47.27 / 47.49 | 47.72 / 47.91 | — |
| Escaped orders | 14.98 / 15.07 | 14.83 / 14.95 | 15.00 / 15.03 | — |
| Strict report with cap zero | 6.36 / 6.34 | 6.37 / 6.76 | 6.58 / 6.43 | — |

An address-only control isolated unconstrained output from the rest of the order schema. The two address fields each contained a street, city and aliased postal code.

| 10,000 address-only rows, ms | Long-string baseline | Installed candidate | Baseline rerun | msgspec |
| --- | ---: | ---: | ---: | ---: |
| Repeated values | 2.96 / 2.97 | 2.68 / 2.65 | 2.95 / 2.95 | 2.87 / 2.87 |
| Unique addresses | 3.88 / 3.92 | 3.63 / 3.68 | 3.86 / 3.89 | 2.82 / 2.87 |

The name arrays used three fresh processes per route per session. Keeping long ASCII on the borrowing path removed the previous 3–4% slowdown on this fixture. Unescaped 1,024-byte names with multibyte suffixes took 8–11% longer than the first baseline pass. The identical baseline wheel varied by up to 8%, and this route still validates in Rust before decoding in Python. Dense escapes leave less plain text for the block copy. The initial build took 7.96–8.41 ms on the 32-escape fixture versus 3.38–3.41 ms for msgspec.

| 10,000 distinct names, ms | Long-string baseline | Installed candidate | Baseline rerun | msgspec |
| --- | ---: | ---: | ---: | ---: |
| 1,024-byte ASCII with a final escaped quote | 10.21 / 10.19 | 3.00 / 3.01 | 10.23 / 10.22 | 2.46 / 2.45 |
| 1,024 bytes with a multibyte suffix and final escaped quote | 36.93 / 37.54 | 14.38 / 14.59 | 36.87 / 36.45 | 6.70 / 5.99 |
| 1,024-byte ASCII | 1.75 / 1.74 | 1.72 / 1.72 | 1.67 / 1.74 | 2.33 / 2.33 |
| 1,024 bytes with a multibyte suffix | 8.82 / 8.18 | 9.77 / 8.84 | 8.30 / 8.82 | 5.90 / 5.93 |
| 64 bytes with a multibyte suffix | 0.88 / 0.89 | 0.66 / 0.65 | 0.89 / 0.88 | 0.63 / 0.64 |

At a malformed 262,142-byte name, the measured Python allocation peak was 1,109 bytes on both builds. This is a seven-call `tracemalloc` probe with the input allocated before tracing. It is separate from sampled RSS and managed scratch. Compact reports reserved 1,512,681 managed bytes at 100K, 1M and 5M rows. The flat Python row control improved by about 1%. The 1,024-byte multibyte report rerun varied substantially between identical baseline wheels. The archive includes those controls, the original 100,000-name fixtures and separate report-only timings.

The installed wheel passed 1,120 tests with one skip, eight stress tests, 299,761 differential outcomes, the peer audit, Rust workspace tests, formatting and Clippy with warnings denied. The no-PyArrow selection passed 163 tests each on CPython 3.11 and 3.14. The phase lint selection and mypy passed. Full phase Ruff reported 40 pre-existing findings. Phase 0.7 release gates remain pending. [Raw timings, source patches and verification](phase-0.7-json-bounded-decoding-macos-arm64.json.gz)

### Long multibyte strings and unique addresses

Five isolated release wheels tested where nested JSON normalization still spends time. The baseline was the installed bounded-decoding wheel above. The last prototype used `simdutf8` 0.1.5 for long non-ASCII spans and decoded scratch, located the first special byte in short output blocks with a bit mask, and handled eligible ordered text fields directly. It retained both interruption checkpoints, path and limit checks, full cache equality, and the standard fallback for escapes and malformed input. The 127-byte speculative decode limit stayed in place. The production dependency list is unchanged.

The two sessions on macOS ARM64 used CPython 3.11.14 and msgspec 0.20.0. Each number is the median of three fresh-process medians, with a checked warm-up and five timed calls per process. The second session reversed workload and engine order. A second label ran the identical baseline wheel. On shared valid inputs, each warm-up checked all nested values, types and key order. Licanius also returned its report. Only Licanius ran the diagnostic controls.

| 10,000 names, address pairs or orders, ms | Baseline | Prototype | Baseline rerun | msgspec TypedDict |
| --- | ---: | ---: | ---: | ---: |
| 1,024-byte names with a long two-byte UTF-8 suffix | 9.31 / 9.31 | 5.62 / 5.85 | 8.96 / 9.08 | 6.23 / 6.38 |
| 1,024-byte plain ASCII names | 1.70 / 1.72 | 1.66 / 1.69 | 1.71 / 1.72 | 2.33 / 2.33 |
| Unique addresses | 3.64 / 3.61 | 3.42 / 3.44 | 3.73 / 3.63 | 2.83 / 2.88 |
| Repeated addresses | 2.74 / 2.71 | 2.43 / 2.48 | 2.68 / 2.70 | 2.80 / 2.88 |
| Repeated orders | 22.94 / 23.05 | 22.33 / 22.52 | 22.95 / 22.98 | 24.71 / 24.68 |
| Orders with unique short product names | 24.72 / 24.94 | 24.49 / 24.36 | 24.68 / 24.88 | 24.56 / 24.65 |
| Orders with mixed-length unique names | 28.16 / 28.43 | 27.92 / 27.72 | 28.07 / 28.34 | 28.39 / 28.36 |
| Orders with unique names and addresses sharing their first and last bytes | 25.51 / 25.72 | 25.38 / 25.44 | 25.48 / 25.64 | 22.92 / 23.26 |
| Unique addresses, strict report | 1.35 / 1.37 | 1.01 / 0.99 | 1.38 / 1.35 | — |
| Repeated addresses, strict report | 1.32 / 1.34 | 1.00 / 1.01 | 1.34 / 1.31 | — |
| Orders, strict report at cap zero | 6.55 / 6.47 | 6.07 / 6.08 | 6.42 / 6.34 | — |

**What changed.** In the initial two-process screen, vectorizing UTF-8 validation alone reduced the long multibyte case from 8.67 to 5.53 ms. Direct ordered output alone helped the address cases but raised long ASCII time from 1.77 to 1.91 ms. In the combined trials, adding the bit mask reduced unique address latency from 3.49 / 3.48 to 3.40 / 3.42 ms. That build slowed repeated address reports by 3–4%. The last prototype inlined plain output and extended ordered field handling to report-only and discarded values. It recovered the report regression and preserved long ASCII performance.

**Long strings.** On 10,000 unescaped names ending in 503 copies of `é`, report time fell from 4.82 / 5.27 to 1.51 / 1.51 ms. The same baseline varied by about 10% on this control. Most of the saving was visible before constructing Python output. A varied two-byte suffix, mixed scripts and emoji also beat msgspec in both sessions. Results split for the three-byte Chinese character fixture, at 5.68 / 5.17 ms against 5.56 / 5.55 ms. Adding a final escaped quote to the long multibyte fixture still required a second scan and scratch copy. Time fell from 14.20 / 14.41 to 7.88 / 8.22 ms, behind msgspec at 6.08 / 6.15 ms.

**Unique addresses.** The prototype closed 23–27% of the gap on the original address-only case. The remaining 0.56–0.59 ms over 60,000 values amounts to roughly 9–10 ns per field across the whole call. That average includes traversal and dictionary insertion as well as string creation. Four additional cases held each field at 19 ASCII bytes and each input at 2,170,001 bytes. A separate pass counted live Python string identities while retaining the entire result.

| 10,000 address pairs | Distinct values | Live Licanius strings | Prototype, ms | msgspec, ms |
| --- | ---: | ---: | ---: | ---: |
| Repeated, six cache slots | 6 | 6 | 2.48 / 2.51 | 2.78 / 2.75 |
| Unique, six cache slots | 60,000 | 60,000 | 3.31 / 3.37 | 2.80 / 2.83 |
| Repeated, one shared slot | 6 | 60,000 | 3.31 / 3.32 | 2.77 / 2.78 |
| Unique, one shared slot | 60,000 | 60,000 | 3.31 / 3.28 | 2.80 / 2.79 |

msgspec retained 60,000 strings on all four inputs. Collisions eliminated reuse on the repeated fixture. Changing the slot distribution made little difference when every value was unique. The 10,000 full orders with unique names and addresses still trailed by 2.19–2.46 ms. For that workload, investigate the cost of creating and inserting fresh strings together with field traversal. A larger reuse cache offers little benefit for values that occur once.

**Checks and decision.** All five wheels passed 135 focused installed tests. The last wheel matched 337,981 differential outcomes, including malformed sequences crossing block boundaries, empty and nullable fields, aliases, duplicates, limits and capped paths. The peak traced Python allocation on a malformed 262,142-byte string with a final invalid byte remained 1,109 bytes. Managed bytes matched within each workload across Licanius builds. The last wheel passed 1,120 Python tests with one skip, eight stress tests, the peer audit, Rust workspace tests, formatting and Clippy with warnings denied.

Reversing the field order on otherwise repeated orders raised latency by 0.14% and 0.75%. A six-process recheck measured 47.64 / 47.75 ms against 47.49 / 47.51 ms, a 0.32–0.51% increase. Baseline reruns took 47.33 / 47.61 ms. Keep these changes experimental until the reordered path is checked independently and the additional dependency is reviewed on supported targets. These single-host results leave release gates pending. [Raw samples, checks, harnesses and prototype patches](phase-0.7-json-multibyte-addresses-macos-arm64.json.gz)

### SIMD UTF-8 and direct text-field implementation

The production reader uses the pinned `simdutf8` crate for long non-ASCII borrowed spans and for validating decoded scratch. The compatibility API finds the valid prefix of an unescaped run so the existing scalar decoder can report the exact failure offset. The initial output scan locates the first quote, escape or control byte with a bit mask. Short strings still use the existing 127-byte bound on speculative Python decoding. Long ASCII still takes the path that proves ASCII during the syntax scan.

The original prototype specialized text fields during the first traversal of ordered objects. The implementation uses the same direct handler for eligible quoted fields during replay. Replay still starts only after collection has checked syntax, limits and duplicates. The handler uses the same checkpoints for the nullability wrapper and the leaf and leaves general rules and non-string tokens to the regular traversal. Two alternative builds were screened against the prior wheel. Sharing the direct handler improved reversed-key output in both sessions. Changing the general dispatch instead reproduced a small slowdown in the first reversed-key session and was slower on the unique address fixture.

**Platform review.** The pinned crate has no transitive dependencies and uses the standard-library feature. On x86-64 it selects AVX2 or SSE4.2 at runtime when available. On AArch64 it uses NEON when the compiler target provides it. The standard-library validator is the fallback. The eight dependency builds used the default CPU settings for the Linux glibc and musl, macOS and Windows x86-64 and ARM64 targets. The full extension also passed `cargo check` with the stable ABI on all eight targets. A standalone comparison with Rust's standard library passed on native macOS ARM64 and under Rosetta on x86-64. The installed wheel and performance tests ran on macOS ARM64. The wheel includes the upstream MIT and Apache-2.0 license files, with MIT selected in the project notice inventory. [Pinned crate documentation](https://docs.rs/simdutf8/0.1.5/simdutf8/) · [Notice inventory](../../LICENSES/THIRD-PARTY-NOTICES.md)

The installed release wheels were compared on CPython 3.11.14 and macOS ARM64 with msgspec 0.20.0. Each pair lists two session medians from fresh processes with one warm-up and five measured calls. The second session reversed order, and the baseline rerun used the identical wheel. On matched peer workloads, the harness checked every nested value, type and key order during warm-up. Licanius also returned its validation report. The reversed-key and long ASCII confirmation runs used six processes per route per session. The other retained-output cases used three.

| 10,000 names, address pairs or orders, ms | Previous | Installed | Baseline rerun | msgspec TypedDict |
| --- | ---: | ---: | ---: | ---: |
| Reversed-key orders | 47.47 / 47.85 | 46.92 / 47.31 | 47.64 / 48.19 | — |
| 1,024-byte names with a long multibyte suffix | 9.24 / 9.26 | 5.60 / 5.95 | 8.84 / 8.96 | 5.85 / 6.52 |
| 1,024-byte plain ASCII names | 1.71 / 1.71 | 1.71 / 1.70 | 1.72 / 1.71 | 2.35 / 2.33 |
| Unique addresses | 3.57 / 3.81 | 3.38 / 3.49 | 3.58 / 3.60 | 2.78 / 2.84 |
| Repeated addresses | 2.69 / 2.66 | 2.43 / 2.46 | 2.63 / 2.74 | 2.82 / 2.84 |
| Repeated orders | 23.27 / 23.48 | 22.61 / 22.95 | 23.70 / 23.60 | 25.68 / 25.13 |
| Orders with unique short product names | 26.75 / 25.50 | 25.09 / 25.00 | 25.91 / 25.51 | 25.34 / 25.25 |
| Orders with mixed-length unique names | 28.29 / 29.14 | 27.63 / 28.44 | 28.30 / 28.77 | 28.40 / 29.59 |
| Orders with unique names and addresses | 26.23 / 26.18 | 25.89 / 25.70 | 26.00 / 26.71 | 23.84 / 23.57 |
| Unique addresses, strict report | 1.34 / 1.37 | 0.99 / 0.99 | 1.39 / 1.35 | — |
| Orders, strict report at cap zero | 6.32 / 6.57 | 6.08 / 5.84 | 6.52 / 6.55 | — |

The reversed-key follow-up improved by 1.1–1.2% across both sessions. The long ASCII control was within 0.6% of the previous wheel in both sessions. Long multibyte output was 36–39% faster than before and ahead of msgspec in both sessions on the two-byte suffix, Chinese character and emoji fixtures. A final escaped quote still left a 1.43–1.91 ms gap to msgspec. Unique address output still trailed by 0.60–0.65 ms, and orders with unique names and addresses by 2.05–2.14 ms. The flat Python, Arrow and JSON controls varied in direction between sessions.

The installed wheel passed 1,122 Python tests with one skip, eight stress tests, 337,981 differential outcomes, and 165 tests each on CPython 3.11 and 3.14 without PyArrow. Rust workspace tests, formatting, Clippy with warnings denied, mypy, and the phase Ruff selection passed. The full phase Ruff count stayed at 40. Compact reports reserved 1,512,681 managed bytes at 100K, 1M and 5M rows on both wheels. The peak traced Python allocation for a malformed 262,142-byte string ending in an invalid byte stayed at 1,109 bytes.

The 500,000-order sparse report retained the same first 100 of 500 findings. The previous wheel took 313.55 / 312.08 ms, the installed wheel took 298.92 / 295.41 ms, and the baseline rerun took 317.41 / 314.65 ms. The archive records managed workspace and sampled RSS separately.

The platform checks and benchmarks are Phase 0.7 implementation evidence. Release gates remain pending. [Raw results, wheel hashes, harnesses and source diffs](phase-0.7-json-simd-implementation-macos-arm64.json.gz)

### Escaped strings and the cost of unique values

Six experimental release wheels used the SIMD implementation at `fa4e3bef` as the baseline. These are local results on macOS ARM64 with CPython 3.11.14 and msgspec 0.20.0. Each pair shows two counterbalanced sessions in milliseconds. Each session used three fresh processes per route, one warm-up and five timed calls per process. The warm-up checked types, key order and every value against the fixture. The comparison covers valid dictionaries only. Licanius also returns a validation report and enforces its own document policies.

**Escapes.** The plain-string probe scans for syntax before borrowing a string. An escape sends the reader back to the opening quote. The general parser then walks the prefix again, copies decoded bytes to scratch and validates the completed buffer. Short runs between escapes often miss the block scanner.

The prototype tries block copies earlier, resumes at a validated block boundary before a late escape and avoids a second UTF-8 check on decoded scratch for eligible fields. The parser still checks raw byte sequences, escapes, Unicode scalars, record and token limits. The output path requires an exact match to previously validated bytes or a strict Python decode. Malformed sequences retain the diagnostic path.

| 10,000 names of 1,024 decoded bytes, ms | Baseline | Prototype | Baseline rerun | msgspec TypedDict |
| --- | ---: | ---: | ---: | ---: |
| ASCII, 32 escaped quotes | 8.18 / 7.98 | 3.67 / 3.64 | 8.78 / 8.43 | 3.58 / 3.58 |
| ASCII, one final escaped quote | 2.93 / 3.09 | 1.92 / 2.03 | 2.96 / 3.03 | 2.50 / 2.49 |
| Multibyte suffix, one final escaped quote | 8.22 / 8.04 | 6.15 / 6.15 | 8.01 / 7.96 | 6.18 / 6.94 |
| ASCII, one early escaped quote | 2.19 / 2.15 | 2.19 / 2.19 | 2.17 / 2.18 | 2.49 / 2.50 |
| Plain ASCII | 1.72 / 1.71 | 1.73 / 1.77 | 1.76 / 1.75 | 2.42 / 2.37 |
| Plain multibyte suffix | 5.69 / 5.69 | 5.88 / 6.11 | 5.90 / 6.15 | 6.39 / 6.22 |

Trying block copies earlier alone cut the dense case from 8.39 / 8.61 to 3.80 / 3.91 ms. Omitting prefix reuse from the combined prototype left the final ASCII escape at 2.95 / 3.00 ms. Strict report-only calls also benefited from prefix reuse and block copies. They fell from 2.22 / 2.22 to 1.26 / 1.25 ms for the final ASCII escape and from 7.41 / 7.86 to 3.00 / 3.16 ms for dense escapes. These gains occur before Python output allocation.

**Regression checks.** Initial runs showed 6–7% slower repeated orders and 5–8% slower reversed orders. Four fresh processes per route per session gave the following recheck. The reader-only build kept the original scratch validation and output handling.

| 10,000 names or orders, ms | Baseline | Prototype | Reader only | Baseline rerun |
| --- | ---: | ---: | ---: | ---: |
| Repeated orders | 24.03 / 23.92 | 23.81 / 24.28 | 24.31 / 24.31 | 23.72 / 24.91 |
| Reversed orders | 49.06 / 49.27 | 49.15 / 49.45 | 49.02 / 49.06 | 48.83 / 48.98 |
| All strings unique | 26.64 / 27.12 | 26.76 / 27.13 | 27.43 / 26.71 | 26.93 / 27.24 |
| Plain ASCII | 1.75 / 1.76 | 1.74 / 1.80 | 1.75 / 1.75 | 1.74 / 1.74 |
| Multibyte suffix, one final escaped quote | 8.07 / 8.16 | 6.44 / 6.28 | 7.45 / 6.68 | 8.70 / 8.23 |

The escape gains repeated. The earlier large order regressions did not repeat. Plain ASCII was still 2.4% slower in the second recheck session. Keep the prototype experimental and recheck plain strings and repeated orders before adoption.

**Unique values.** On 10,000 unique shipping and billing address pairs, the baseline took 3.63 / 3.82 ms, its rerun 3.56 / 3.61 ms, and msgspec 2.93 / 3.07 ms. Switching only the cache-bypass constructor to strict `PyUnicode_DecodeUTF8` took 3.57 / 3.52 ms. On fully unique orders it took 27.98 / 26.36 ms against 26.50 / 26.55 ms for the baseline. The evidence does not support adding that FFI path.

**How much does reuse explain?** A second fixture held all 10,000 orders at 8,520,001 input bytes, with six 19-byte address fields and ten 18-byte product names per order. Each position used a separate cache slot. The two extreme cases retained 16 or 160,000 distinct Python string objects in Licanius. msgspec retained 160,000 in either case. With ordinary collection enabled, Licanius took 25.75 / 25.89 ms for repeated values and 26.73 / 28.55 ms for unique values. The same-wheel rerun for unique values took 26.44 / 26.71 ms. That variation makes it difficult to isolate the cost of each field group.

The diagnostic below temporarily paused automatic cyclic garbage collection inside each worker. Each session used three processes, seven calls per condition and the same validation and output checks. The processes rotated case order and alternated the two decoders. These diagnostic times are separate from the public-call comparisons.

| Fixed-width orders, automatic collection paused, ms | Licanius baseline | msgspec TypedDict |
| --- | ---: | ---: |
| Repeated addresses and names | 13.15 / 13.23 | 12.15 / 12.49 |
| Unique addresses only | 13.68 / 14.00 | 12.22 / 12.82 |
| Unique product names only | 14.34 / 14.33 | 12.15 / 12.36 |
| Unique addresses and names | 14.93 / 14.88 | 12.22 / 12.31 |

With unique values, the gap persisted at 2.71 / 2.57 ms. Changing only address cardinality cost Licanius 0.52 / 0.78 ms and changing only name cardinality cost 1.18 / 1.10 ms. Those differences include the cost of losing reuse, allocating fresh strings and building output. They do not isolate allocation alone. A gap of 1.00 / 0.74 ms remained even with all 16 positions reused.

With collection enabled and callbacks timing each collection, Licanius spent 8.16 / 8.56 ms in collection on the fully unique fixture and msgspec spent 8.27 / 8.85 ms. Varying all unique strings from 15 to 16 to 18 bytes changed Licanius's paused medians by at most 0.14 ms within each session. Collection contributes substantially to elapsed time on both routes. The next useful measurement is the per-field cost of traversing the schema, matching keys and inserting owned values into dictionaries on these same fixed-width inputs. Keep the default collection policy and validation checks intact.

**Verification.** Each of the six installed wheels passed 137 focused tests. The combined prototype matched 354,145 differential outcomes, including 16,164 new checks of UTF-8 boundaries, escapes, reversed keys, caps and token limits. It passed 1,122 Python tests with one skip, eight stress tests, the peer audit, Rust workspace tests, formatting and Clippy with warnings denied. The baseline and combined prototype each reserved 1,512,681 managed bytes on the 100K, 1M and 5M compact reports. The 100K flat Python, Arrow and JSON controls stayed within 1% of baseline across both sessions using six processes and nine timed calls per route. The archive records managed bytes and sampled RSS separately.

The installed implementation below follows these experiments. [Raw timings, verification results, harnesses and experimental patches](phase-0.7-json-escapes-cardinality-macos-arm64.json.gz)

### Escaped-string implementation

The installed reader records a reusable prefix only when the long-string scan reaches its first escape. The parser resumes at that escape after checking the prefix's UTF-8 and confirming the saved opening quote. Short unescaped strings still take the bounded direct path. The scratch decoder copies runs between escapes and checks any incomplete or invalid sequence at its original byte offset. For unconstrained and nonempty text leaves, the output builder consumes the validated decoded bytes directly. Tests cover malformed UTF-8 and control bytes next to escapes, unpaired surrogates, dense escapes in multibyte strings, and token and record limits.

The prior SIMD wheel at `fa4e3bef`, the rebuilt wheel and msgspec 0.20.0 ran on macOS ARM64 with CPython 3.11.14. Each cell gives the medians of two counterbalanced sessions. Each process warmed up once and made five timed public calls. The long-string and repeated-order controls used six fresh processes per route per session. The unique-string fixtures used three. Warm-up checked the full dictionaries, including nested value types and key order. Licanius also returned its validation report.

| 10,000 names, address pairs or orders, ms | Prior wheel | Installed wheel | Prior wheel rerun | msgspec TypedDict |
| --- | ---: | ---: | ---: | ---: |
| Plain long ASCII names | 1.759 / 1.737 | 1.767 / 1.723 | 1.764 / 1.758 | 2.429 / 2.398 |
| Repeated orders | 25.726 / 24.154 | 25.204 / 24.122 | 25.722 / 24.089 | 29.422 / 27.308 |
| Dense escaped quotes | 8.311 / 8.417 | 3.776 / 3.784 | 8.482 / 8.474 | 3.669 / 3.745 |
| Late ASCII escape | 2.980 / 2.982 | 1.863 / 1.838 | 3.004 / 2.957 | 2.491 / 2.490 |
| Late multibyte escape | 8.301 / 8.094 | 6.040 / 5.957 | 8.479 / 8.419 | 6.499 / 6.450 |
| Unique addresses | 3.543 / 3.545 | 3.592 / 3.577 | 3.543 / 3.540 | 2.920 / 3.035 |
| Unique short product names | 26.377 / 25.844 | 26.400 / 26.468 | 26.086 / 26.157 | 26.358 / 26.483 |
| Mixed-length unique names | 29.599 / 29.080 | 29.160 / 29.550 | 29.811 / 29.084 | 31.187 / 29.838 |
| Unique names and addresses | 26.350 / 26.733 | 26.681 / 27.359 | 26.687 / 26.716 | 24.456 / 24.785 |

Plain ASCII changed by +0.5% and −0.8%, and repeated orders improved by 2.0% and 0.1%. The dense escape case improved by 55% in both sessions. The late ASCII and multibyte cases beat msgspec in both sessions. On strict reports, dense escapes dropped from 7.22 / 7.39 to 3.01 / 3.02 ms and late multibyte escapes from 3.81 / 3.83 to 2.43 / 2.43 ms.

Unique address output took 0.9–1.4% longer than the prior wheel. Unique names and addresses took 1.3–2.3% longer. The same-wheel rerun for the latter varied by up to 1.3%. The archive also includes fixed-width fixtures that vary address and name cardinality independently.

Reversed-key orders took 52.25 / 50.37 ms against 49.41 / 49.66 ms in the initial comparison. The confirmation run measured 49.93 / 49.71 ms against 48.90 / 48.75 ms and a baseline rerun of 49.20 / 49.16 ms, a roughly 2% slowdown. The flat Python, Arrow and JSON controls stayed within 2.4% of baseline.

The 500K sparse report returned 500 findings and the same first 100 paths. It took 295.57 / 293.47 ms against 300.54 / 303.84 ms on the prior wheel and 299.61 / 299.86 ms on its rerun. The 100K, 1M and 5M compact reports reserved 1,512,681 managed bytes on each wheel.

The rebuilt wheel passed 1,122 Python tests with one skip, eight stress tests, and 165 tests each on CPython 3.11 and 3.14 without PyArrow. It matched 354,145 differential outcomes. Rust workspace tests, formatting, Clippy with warnings denied, mypy, the phase Ruff selection, and the peer audit passed. The full phase Ruff run reported the same 40 existing diagnostics. Release gates remain pending. [Raw timings, verification results, wheel hashes and harnesses](phase-0.7-json-escaped-string-implementation-macos-arm64.json.gz)

### Reordered keys and unique strings after the escape changes

An instrumented build counted operations on 10,000 orders. Reversing every object's fields produced 780,000 calls to the general key decoder and 420,000 field replays. When an object falls out of declaration order, the reader checks its remaining members and records their byte ranges. Replaying a nested object in schema order can encounter those keys again. This preserves duplicate detection, error precedence and canonical output order. Ordered and reversed orders both made 420,000 dictionary insertions and reused 159,986 of 160,000 text values.

The ordered, fully unique fixture entered the general key and value decoders zero times. All 160,000 strings took the short output path. Of these, 96 filled cache entries and 159,904 bypassed the cache. The unique address fixture had 72 fills and 59,928 bypasses. Neither fixture used the saved escape prefix. These counts explain which operations the workloads exercise. They do not measure time per operation.

The timing runs used separate uninstrumented release wheels on macOS ARM64 with CPython 3.11.14. One experiment borrowed validated plain keys and copied them into the existing key buffer. Another compiled the general parser separately for keys and values. A third used the closing quote identified by the block scanner directly for plain output and kept scalar handling for a partial final block. The fourth combined borrowing with the direct quote check.

On reversed strict reports, borrowing alone reduced 31.07 / 31.14 ms to 28.84 / 28.74 ms in the initial screen. Specializing the parser took 31.28 / 31.26 ms. The direct quote check alone took 30.71 / 31.44 ms. Each pair gives two session medians with three fresh processes per route and five timed calls after warm-up.

The confirmation run used five fresh processes per route per session. The prior wheel is the SIMD build at `fa4e3bef`. The current wheel includes the escaped-string implementation. The rerun used the identical current wheel.

| 10,000 orders or address pairs, ms | Prior | Current | Current rerun | Borrow plain keys | Borrow and check quotes directly |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reversed keys, strict report | 30.31 / 30.31 | 30.63 / 30.54 | 30.96 / 30.52 | 28.17 / 28.30 | 28.42 / 28.28 |
| Reversed keys, output | 51.06 / 49.31 | 50.72 / 49.96 | 50.48 / 50.21 | 48.92 / 48.66 | 48.23 / 48.88 |
| Shuffled keys, output | 50.21 / 50.64 | 50.19 / 50.71 | 49.86 / 49.59 | 49.73 / 47.37 | 50.08 / 47.33 |
| Unique addresses, output | 3.56 / 3.62 | 3.53 / 3.56 | 3.63 / 3.50 | 3.60 / 3.64 | 3.56 / 3.54 |
| Unique names and addresses, output | 27.43 / 27.97 | 28.80 / 29.83 | 28.64 / 27.33 | 27.59 / 29.52 | 27.63 / 27.51 |
| Repeated orders, output | 24.82 / 24.02 | 24.72 / 24.89 | 26.21 / 24.39 | 27.14 / 24.61 | 26.57 / 24.06 |

Borrowing keys saved about 2.2–2.5 ms on reversed reports and 1.3–1.8 ms on reversed output in this run. The earlier screen gave mixed results on reversed output. The combined build took 3.99 / 4.04 ms for dense escapes against 3.67 / 3.83 ms on the current wheel. It also slowed repeated addresses in both sessions.

The two current-wheel runs differed by 2.50 ms on fully unique orders in the second confirmation session. A diagnostic repeated the public calls with automatic cyclic collection temporarily paused in the workers. It used three processes per route and nine timed calls per condition. With collection paused, reversed output still took 40.21 / 40.71 ms against 38.28 / 38.89 ms before the escape changes. The same-wheel rerun took 40.34 / 39.62 ms. Collection alone cannot explain the extra time on reversed keys.

Unique addresses with collection paused took 2.68 / 2.78 ms against 2.67 / 2.80 ms. Fully unique orders took 16.60 / 17.02 ms against 16.76 / 16.70 ms. With automatic collection enabled, callbacks measured 9.33 / 10.20 ms in collection on the current wheel and 8.53 / 9.13 ms on its rerun. The small unique-string slowdown relative to the prior wheel was inconsistent. Both wheels still spend time constructing fresh output for every unique value.

Borrowing plain keys is the most promising change for reordered reports. On a separate control run it took 3.72 / 3.86 ms for dense escapes against 3.81 / 3.91 ms on the current wheel. Plain ASCII and repeated orders varied within or below the range seen across the two comparison runs. Late ASCII escapes took 1.85 / 1.95 ms against 1.84 / 1.91 ms. Repeated orders and late escapes warrant a further check before adoption. The measurements identify an opportunity to reduce key decoding work, but do not isolate a single cause for the original timing shift.

All four experimental wheels passed 137 focused tests each. The key-only and combined builds each matched 354,145 differential outcomes. The combined build passed 1,122 Python tests with one skip, eight stress tests, the peer audit, Rust workspace tests, formatting and Clippy with warnings denied. Compact reports reserved 1,512,681 managed bytes at 100K, 1M and 5M rows on the current and combined builds. These experiments leave release gates pending. [Samples, operation counts, verification results and prototype patches](phase-0.7-json-key-replay-experiments-macos-arm64.json.gz)

### Plain-key borrowing implementation

The reader tries the existing validated string scan when it needs to decode a key. A successful borrow copies the key into the existing buffer shared by lookup and duplicate detection. The general decoder still handles escapes and locates malformed bytes. The reader counts the member before either path. The implementation uses the existing short-value scanner.

The escaped-string wheel and the rebuilt wheel ran on macOS ARM64 with CPython 3.11.14. The second baseline route used the identical escaped-string wheel. The reordered-key cases used six fresh processes per route in each of two counterbalanced sessions. The matched dictionary comparisons used five and included msgspec 0.20.0. Each process warmed up once and made five timed public calls. The matched fixtures checked every nested value, exact type and key order during warm-up.

| 10,000 orders, ms | Prior wheel | Rebuilt wheel | Prior wheel rerun |
| --- | ---: | ---: | ---: |
| Reversed keys, strict report | 30.78 / 30.72 | 27.96 / 28.12 | 30.59 / 30.60 |
| Reversed keys, output | 49.50 / 49.68 | 47.05 / 47.97 | 49.97 / 50.08 |
| Shuffled keys, output | 50.55 / 49.12 | 46.65 / 46.97 | 49.28 / 48.77 |
| Escaped keys, output | 27.21 / 27.73 | 27.75 / 27.47 | 26.90 / 27.29 |

Borrowing plain keys reduced reversed report time by 8–9%, reversed output time by 3–5% and shuffled output time by 4–8%. Output on the escaped-key fixture moved in opposite directions against the first baseline route. It was 0.6–3.2% slower against the identical-wheel rerun.

| Matched output, 10,000 orders or address pairs, ms | Prior wheel | Rebuilt wheel | Prior wheel rerun | msgspec TypedDict |
| --- | ---: | ---: | ---: | ---: |
| Repeated orders | 25.18 / 24.14 | 24.98 / 24.80 | 25.01 / 25.29 | 27.82 / 27.29 |
| Unique addresses | 3.52 / 3.53 | 3.52 / 3.55 | 3.52 / 3.51 | 3.00 / 2.84 |
| Unique short product names | 26.28 / 26.16 | 26.75 / 25.90 | 26.63 / 25.92 | 27.55 / 26.47 |
| Mixed-length unique names | 29.49 / 29.55 | 29.92 / 29.81 | 29.48 / 29.70 | 30.31 / 30.63 |
| Unique names and addresses | 26.66 / 27.58 | 26.65 / 28.07 | 27.09 / 27.34 | 24.87 / 25.16 |

On the matched run, late multibyte escapes took 6.44 / 6.09 ms against 5.98 / 5.89 ms on the prior wheel. In a six-process recheck they took 5.91 / 6.23 ms against 5.99 / 6.05 ms. The identical-wheel rerun took 5.72 / 5.94 ms. The report-only version stayed within 0.1% of the prior wheel, and late ASCII escapes stayed within 0.5%. Plain ASCII output ran 1.1–1.3% slower in the recheck. The multibyte output slowdown varied by session and choice of baseline.

The 500K sparse report returned the same 500 findings and first 100 retained paths in 300.58 / 296.64 ms against 296.93 / 296.61 ms on the prior wheel. The flat Python, Arrow and JSON controls stayed within 2% of the prior wheel.

The rebuilt wheel passed 1,123 Python tests with one skip, eight stress tests, and 166 tests each on CPython 3.11 and 3.14 without PyArrow. It matched 354,145 differential outcomes. The new regression test checks duplicate keys across plain and escaped spellings, plus exact offsets for malformed UTF-8, unescaped control bytes and unpaired surrogates in long keys. Rust tests, formatting, Clippy with warnings denied, mypy, the phase Ruff selection, and the peer audit passed. The full phase Ruff run reported the same 40 existing diagnostics. The 100K, 1M and 5M compact reports each reserved 1,512,681 managed bytes on both wheels. Release gates remain pending. [Raw timings, verification results, wheel hashes and harnesses](phase-0.7-json-plain-key-implementation-macos-arm64.json.gz)

### Escaped and reordered keys after plain-key borrowing

**Where the slowdown repeats.** A separate instrumented wheel counted 780,000 successful key borrows on reversed orders and 693,791 on shuffled orders. With one escaped spelling of `quantity` per product, all 100,000 attempts missed. The reader then decoded the key and looked it up in the schema's hash map. Strict validation of 10,000 such orders took 9.08 / 9.24 ms against 8.88 / 8.89 ms before key borrowing. Returning dictionaries took 26.56 / 27.49 ms against 26.37 / 28.40 ms. Only the strict report showed a consistent penalty.

Ordered addresses, ordered product names and long string fixtures made zero key borrowing attempts. Plain ASCII output moved by less than 1% in either direction. A multibyte string with a final escaped quote took 5.89 / 6.23 ms against 5.87 / 5.77 ms. Its strict report took 2.40 / 2.41 ms against 2.37 / 2.39 ms. The larger second-session difference appeared mainly when producing output. The counters rule out extra key probes as its cause.

These repeat measurements pool two routes per wheel, each with four fresh processes per session. All timings here used uninstrumented macOS ARM64 release wheels, CPython 3.11.14, one warm-up and five timed public calls per process. Pairs show the median of process medians in two sessions with reversed execution order.

**Avoiding hash lookups.** One prototype compared the fully decoded name with the next expected field before using the hash map. A second searched the field names directly for schemas of up to four fields, including the unordered tail. It kept the map for wider schemas. Both retained the existing checks for duplicates, unknown keys, UTF-8 and limits. A separate four-digit Unicode decoder tested in the initial screen gave inconsistent results by itself. The following confirmation used four processes per route per session.

| 10,000 orders, ms | Current | Same wheel rerun | Compare expected field | Search up to four fields |
| --- | ---: | ---: | ---: | ---: |
| Escaped keys, strict report | 9.28 / 9.16 | 9.20 / 9.20 | 8.65 / 8.54 | 8.66 / 8.54 |
| Reversed keys, strict report | 28.06 / 28.16 | 28.11 / 28.08 | 28.01 / 28.25 | 25.96 / 25.75 |
| Reversed keys, output | 47.00 / 47.61 | 46.91 / 47.10 | 47.21 / 47.34 | 45.68 / 44.86 |
| Shuffled keys, output | 46.69 / 46.28 | 46.76 / 46.65 | 46.86 / 46.52 | 45.54 / 44.90 |
| Escaped keys, output | 27.62 / 27.67 | 28.41 / 27.03 | 27.40 / 26.48 | 27.70 / 26.51 |

Direct search also reduced strict report time with the escape at the start or end of the key. On reversed orders with escaped keys it took 28.52 / 29.09 ms against 31.23 / 30.78 ms. Escaped-key dictionary output varied across runs.

**Matched dictionary output.** On the same host, msgspec 0.20.0 decoded the shared valid fixtures into typed dictionaries. Warm-up checked every nested value, type and key order. Each route used four processes per session.

| 10,000 orders, address pairs or strings, ms | Current | Same wheel rerun | Search up to four fields | msgspec |
| --- | ---: | ---: | ---: | ---: |
| Repeated orders | 24.11 / 24.26 | 24.13 / 24.56 | 24.48 / 24.55 | 27.40 / 27.14 |
| Repeated addresses | 2.60 / 2.48 | 2.50 / 2.58 | 2.55 / 2.56 | 2.95 / 2.96 |
| Unique addresses | 3.56 / 3.53 | 3.55 / 3.51 | 3.64 / 3.57 | 2.90 / 2.90 |
| Unique product names | 26.18 / 26.49 | 25.40 / 25.95 | 25.67 / 26.47 | 25.30 / 26.42 |
| Unique names and addresses | 27.17 / 27.89 | 27.80 / 27.84 | 27.64 / 27.86 | 24.80 / 25.05 |
| Long ASCII | 1.74 / 1.75 | 1.76 / 1.75 | 1.75 / 1.78 | 2.42 / 2.38 |
| ASCII, final escaped quote | 1.87 / 1.86 | 1.96 / 1.86 | 1.89 / 1.86 | 2.53 / 2.51 |
| Multibyte suffix, final escaped quote | 5.85 / 6.07 | 6.31 / 6.29 | 6.09 / 6.17 | 6.92 / 6.41 |
| Dense escaped quotes | 3.71 / 3.71 | 3.68 / 3.81 | 3.78 / 3.75 | 3.63 / 3.65 |

Repeated addresses hit the string cache 59,994 times for 60,000 values. Unique addresses and fully unique orders had zero hits for 60,000 and 160,000 values respectively. Both ordered fixtures bypass decoded-key lookup entirely. The next investigation for the unique-value gap should focus on output construction and per-field validation. These counts alone cannot assign a time cost to either operation.

**Why keep direct search experimental?** The first direct-search patch moved the forced inlining hint from the key reader to the new lookup helper. Restoring the hint on the reader produced the same ARM64 mnemonic sequences for the seven inspected routines. This comparison ignores operands and addresses. Moving the lookup helper out of line reduced the static instruction count of `scan_struct` from 2,026 to 1,790, compared with 1,873 on the current wheel.

In a further two-session comparison, repeated orders with keys in schema order took 23.95 / 23.82 ms on the current wheel, 24.33 / 24.52 ms with inline search and 23.93 / 23.83 ms with the separate helper. The separate helper retained some of the reversed-key report improvement at 26.52 / 26.55 ms against 28.23 / 28.18 ms. Unique addresses took 3.51 / 3.55 ms on the current wheel, 3.58 / 3.65 ms with inline search and 3.62 / 3.56 ms with the separate helper. The extra time on ordered inputs remains unexplained. Before adoption, test the separate helper on additional builds and CPUs, including schemas with long shared key prefixes.

**Verification.** All six experimental wheels passed 138 focused tests each and matched 135,168 Unicode escape outcomes each. The three direct-search builds also matched 39,285 outcomes across all permutations of one through six aliased fields, including missing, extra and duplicate keys. The first direct-search build matched 528,598 differential outcomes in total. It passed 1,123 Python tests with one skip, eight stress tests, Rust workspace tests, formatting, Clippy with warnings denied and the peer audit. It and the current wheel each reserved 1,512,681 managed bytes for compact reports at 100K, 1M and 5M rows. Release gates remain pending. [Timing samples, counters, verification results, harnesses and prototype patches](phase-0.7-json-decoded-key-experiments-macos-arm64.json.gz)

### Small-field lookup and compact separators

The first inline search prototype reproduced a slowdown on 10,000 unique shipping and billing address pairs. It took 3.650 / 3.643 ms against 3.584 / 3.533 ms for plain-key borrowing. An identical baseline rerun took 3.600 / 3.586 ms. Those addresses use ordered keys, so they never call the decoded-name lookup. Moving the lookup out of line gave mixed results across builds. The precise cause of the original timing shift remains uncertain.

The rebuilt reader compares decoded names directly for objects with up to four fields. Wider objects keep the compiled hash map. Ordered plain keys still use the existing match against the next field. After a colon, a byte above ASCII space cannot be JSON whitespace. At an immediate closing brace, the reader checks the record boundary and closes the object frame directly. Both changes avoid a call to the whitespace loop on compact input. The reader still checks the next value, counts each member and rejects duplicate decoded keys.

A broader shortcut at every whitespace check slowed indented addresses in both sessions. Scanning whitespace in runs, keeping a local cursor and checking four spaces together did not reliably recover that time. We kept the two narrower checks and the original whitespace loop.

**Installed-wheel comparison.** On macOS ARM64 with CPython 3.11.14, two sessions reversed the order of the routes and fixtures. Pairs are medians of fresh-process medians. The address runs used six processes per route and eleven timed calls after warm-up. Reordered and escaped keys used three processes and five calls each. Both baseline columns use the same installation. Each fixture contains 10,000 address pairs or orders.

| Workload, ms | Plain-key baseline | Rebuilt | Baseline rerun |
| --- | ---: | ---: | ---: |
| Compact unique addresses | 3.694 / 3.647 | 3.624 / 3.639 | 3.651 / 3.639 |
| Indented unique addresses | 3.997 / 4.033 | 4.050 / 4.021 | 4.022 / 4.019 |
| Repeated addresses | 2.574 / 2.558 | 2.572 / 2.598 | 2.576 / 2.591 |
| Reversed keys, strict report | 28.388 / 27.767 | 25.531 / 25.711 | 27.911 / 28.657 |
| Escaped keys, strict report | 9.244 / 9.120 | 8.723 / 8.791 | 9.220 / 9.339 |
| Reversed keys, output | 49.908 / 47.677 | 46.619 / 44.762 | 47.897 / 47.507 |
| Shuffled keys, output | 47.787 / 47.711 | 46.252 / 44.655 | 49.006 / 47.656 |

The compact address run returned to baseline timing. Reversed-key reports took 7–10% less time and escaped-key reports took 4–6% less time. The longer indented run varied by session. A separate three-process check with five calls per process measured 3.894 / 3.892 ms on indented addresses against 3.815 / 3.777 ms, a 2–3% penalty. With long shared alias prefixes, four reversed fields took 3.461 / 3.303 ms against 4.292 / 4.211 ms. Five reversed fields took 5.152 / 5.086 ms against 5.172 / 5.147 ms.

The matched run used four processes per route, five calls each and msgspec 0.20.0 with typed dictionaries. Warm-up checked all values, exact types and key order. These are shared valid inputs. Licanius rejects duplicate keys and can collect multiple findings on invalid input.

| Matched dictionary output, ms | Plain-key baseline | Rebuilt | Baseline rerun | msgspec |
| --- | ---: | ---: | ---: | ---: |
| Unique addresses | 3.555 / 3.493 | 3.562 / 3.515 | 3.552 / 3.572 | 2.967 / 2.849 |
| Repeated addresses | 2.665 / 2.559 | 2.547 / 2.525 | 2.637 / 2.523 | 3.013 / 2.923 |
| Repeated orders | 23.316 / 22.851 | 23.584 / 22.983 | 24.152 / 23.140 | 27.363 / 25.552 |
| Long ASCII | 1.748 / 1.709 | 1.767 / 1.715 | 1.751 / 1.710 | 2.382 / 2.396 |

On unique addresses the rebuilt wheel took 0.2% and 0.6% longer than the first baseline route. The second session fell within same-wheel variation. These results support parity on compact unique addresses on this host. The gap to msgspec remained 0.60 / 0.67 ms. Long ASCII output took 1.1% and 0.3% longer than the first baseline.

The 500K sparse report took 283.863 / 286.528 ms against 289.751 / 290.378 ms. All runs returned the same 500 findings and first 100 retained paths. Flat JSON took 3.946 / 3.928 ms against 3.980 / 3.962 ms. The archive includes flat Python and Arrow controls.

**Verification.** The installed wheel passed 1,126 Python tests with one skip, eight stress tests, the peer audit and 593,866 differential checks. These include all byte values at separator positions, interruption boundaries, equivalent escaped and plain names, shared prefixes and schema widths on either side of the lookup threshold. The 100K, 1M and 5M compact reports each reserved 1,512,681 managed bytes on both wheels. Rust tests, formatting, Clippy with warnings denied, mypy and the phase Ruff selection passed. The broader phase Ruff run reported the same 40 existing diagnostics. The results cover one host. Release gates remain pending. [Samples, validation results, build hashes, harnesses and experimental patches](phase-0.7-json-small-field-lookup-macos-arm64.json.gz)

### Compiling ordered JSON prefixes for dictionary output

We built 25 isolated release wheels against the small-field lookup candidate. The most promising design (`dual`) closed 74.6% / 75.0% of the unique-address gap to msgspec. The remaining 0.160 / 0.156 ms was about 16 ns per shipping and billing pair. These measurements preceded the installed implementation below.

The schema already knows which field should come next. For eligible text and nested object fields, the prototype stores the quoted external name, colon and opening quote or brace together. One masked comparison checks up to 16 bytes. A second exact match accepts one space after the colon when it fits. The output builder consumes a run of matching fields, uses the existing string validator and cache, and constructs the text field's diagnostic path only on fallback. The ordinary reader takes over at the first mismatch or short buffer. Member and record limits, interrupt checks, depth, duplicate detection and error collection still apply.

**Matched results.** Two sessions on macOS ARM64 with CPython 3.11.14 rotated and reversed route order. Times are medians of three fresh-process medians per session with five timed calls after warm-up and normal garbage collection. Warm-up checked values, types and key order. Licanius returned a report and dictionaries. msgspec 0.20.0 decoded the same valid inputs to typed dictionaries. Their invalid-input policies differ. Each fixture contains 10,000 address pairs, orders or long strings.

| Workload, ms | Current candidate | Separate table (`dual`) | msgspec |
| --- | ---: | ---: | ---: |
| Unique addresses | 3.467 / 3.471 | 2.999 / 3.003 | 2.839 / 2.847 |
| Repeated addresses | 2.458 / 2.466 | 2.191 / 2.223 | 2.868 / 2.853 |
| Unique multibyte addresses | 6.074 / 6.079 | 5.707 / 5.715 | 5.894 / 5.962 |
| Repeated orders | 23.112 / 22.809 | 22.171 / 22.560 | 24.839 / 25.114 |
| Orders with all text unique | 25.476 / 25.809 | 24.874 / 24.702 | 23.485 / 23.832 |
| Long ASCII | 1.707 / 1.711 | 1.697 / 1.700 | 2.349 / 2.354 |
| Multibyte with a late escape | 5.780 / 5.964 | 5.903 / 5.982 | 6.788 / 6.327 |
| Dense escapes | 3.615 / 3.665 | 3.719 / 3.602 | 3.564 / 3.564 |

**Choosing a design.** The fastest compact variant (`join`) stored the prefix inline and moved the general object loop out of line. With six processes and eleven calls each it took 2.930 / 2.948 ms on unique addresses against 3.451 / 3.459 ms for the candidate and 2.824 / 2.854 ms for msgspec. It closed 83–84% of the gap, but strict reports on 500K sparse orders slowed from 285.489 / 286.409 to 300.616 / 301.386 ms.

The separate table keeps the prefix loop out of report-only code at compile time. In its own 500K comparison, reports took 279.691 / 282.663 ms against 282.493 / 284.813 ms. A second run of the same baseline took 289.448 / 289.002 ms. All returned the same 500 findings and first 100 paths. On indented addresses with five processes and eleven calls each, the separate table took 3.674 / 3.658 ms, inline took 3.908 / 3.871 ms, the candidate took 3.816 / 3.838 ms and msgspec took 3.090 / 3.090 ms.

Both designs add schema memory. On this build the inline field grew from 16 to 72 bytes. The separate table kept fields at 16 bytes and added a 56-byte slot per field, including ineligible fields, before vector overhead and spare capacity. Both wheels still reserved 1,512,681 managed bytes for each 100K, 1M and 5M compact report. That figure excludes schema storage, output and process memory.

**Where to look next.** Keeping the same 60,000 string values in the same order and shortening just the two outer keys reduced the separate-table time from 3.024 / 3.043 to 2.890 / 2.914 ms. Changing all keys to six-byte names brought it to 2.851 / 2.855 ms against 2.844 / 2.848 ms for msgspec. Removing the alias while keeping the original bytes gave no consistent gain. These controls change input size and byte offsets together. They motivate testing a single comparison across the child closing brace, comma and next parent key on the original fixture. For orders, test resuming the prefix loop after numeric fields. Recheck late escapes and dense escapes before adoption given the mixed timings above.

**Verification.** All 25 wheels passed 141 focused tests and matched 58,383 differential outcomes each. Both finalists matched 652,249 outcomes each including those checks, passed 1,126 Python tests with one skip, eight stress tests, the peer audit, Rust workspace tests, formatting and Clippy with warnings denied. Results cover one host. Release gates remain pending. [Raw timings, build hashes, Rust patches, harnesses and verification](phase-0.7-json-compiled-prefix-experiments-macos-arm64.json.gz)

### Compiled-prefix implementation

The installed implementation keeps ordered JSON prefixes in a separate schema table and uses them when building normalized dictionaries. The general reader handles prefix misses. The escaped-string reader reuses the ASCII check for full blocks. If a validated prefix ends with a two-byte escape and a closing quote within the token and record limits, it can pass the decoded bytes directly to the output builder. This preserves the UTF-8 check and leaves malformed escapes and uncertain boundaries to the general reader.

The same valid inputs produced equal dictionaries, value types and key order in both engines. Licanius also returned a validation report. The installed-wheel comparisons used CPython 3.11.14 and msgspec 0.20.0 on macOS ARM64, with two sessions that rotated and reversed engine order. Each value is the median of the fresh-process medians for that session. For addresses and long strings, each session used five processes per route and eleven timed calls after one checked warm-up. Order workloads used five timed calls per process.

| Matched dictionary output, ms | Before | Installed | msgspec |
| --- | ---: | ---: | ---: |
| Unique addresses | 3.444 / 3.498 | 3.042 / 3.085 | 2.810 / 2.869 |
| Repeated addresses | 2.462 / 2.486 | 2.243 / 2.250 | 2.886 / 2.909 |
| Indented unique addresses | 3.808 / 3.848 | 3.683 / 3.738 | 3.151 / 3.151 |
| Multibyte addresses | 6.178 / 6.155 | 5.865 / 5.819 | 6.007 / 5.988 |
| Repeated orders | 22.772 / 22.523 | 22.443 / 22.055 | 25.043 / 24.873 |
| Orders with all text unique | 26.154 / 25.624 | 25.336 / 24.928 | 23.634 / 23.635 |
| Orders with unique product names | 24.764 / 24.701 | 24.141 / 24.233 | 24.899 / 24.653 |
| Orders with mixed unique string lengths | 28.189 / 28.065 | 27.673 / 27.677 | 28.711 / 28.856 |
| Long ASCII | 1.711 / 1.704 | 1.702 / 1.696 | 2.353 / 2.353 |
| Early escape in long ASCII | 2.179 / 2.177 | 1.906 / 1.899 | 2.474 / 2.469 |
| Mid-string escape in long ASCII | 1.871 / 1.869 | 1.762 / 1.765 | 2.384 / 2.388 |
| Late escape in long ASCII | 1.819 / 1.825 | 1.787 / 1.786 | 2.462 / 2.459 |
| Dense escapes | 3.570 / 3.591 | 3.504 / 3.510 | 3.535 / 3.551 |
| Late escape in long multibyte strings | 5.940 / 5.799 | 5.972 / 5.912 | 6.245 / 6.178 |

The installed wheel closed 63% / 66% of the unique-address gap to msgspec. Repeated addresses improved by 8.9% / 9.5%. On the 500K sparse fixture, strict reports took 284.622 / 282.424 ms, compared with 284.480 / 288.264 ms for the baseline and 282.954 / 285.159 ms for the same baseline rerun. All three reported the same 500 findings and first 100 paths. The separate repository msgspec suite measured 22.568 / 22.581 ms for Licanius and 24.831 / 25.051 ms for msgspec on retained order dictionaries.

The late multibyte escape was within the spread of baseline measurements. The same-wheel rerun took 5.998 / 6.333 ms. Dense escapes and early, middle and late ASCII escapes improved in both sessions. Reversed-key output took 43.807 / 43.487 ms against 42.801 / 42.773 ms before.

The rebuild passed 1,128 Python tests with one skip, eight stress tests, the peer audit, 652,249 differential checks, Rust tests, formatting, Clippy and mypy. The phase-wide Ruff selection found the same 40 existing diagnostics. Compact 100K, 1M and 5M reports reserved 1,512,681 managed bytes on both builds. The schema table adds a 56-byte slot per field on this target before vector overhead and spare capacity. Release gates remain pending. [Raw samples, artifact hashes, reproducible patches and harnesses](phase-0.7-json-compiled-prefix-implementation-macos-arm64.json.gz)

### Reordered keys after compiled prefixes

**What reproduced.** On 10,000 reversed orders the compiled-prefix wheel took 40.729 / 42.111 ms against 40.508 / 41.058 ms before. A second run of the earlier wheel took 40.966 / 41.390 ms. The first session fell inside that spread. Strict reports were within 0.05% of the first baseline in both sessions. Shuffled output and long multibyte text with a final escaped quote changed direction between sessions.

**Why key order matters.** The first unexpected key makes the reader check the rest of the object in input order, stage byte ranges and revisit them in schema order. This preserves duplicate detection, deterministic errors and output order. When every object is reversed, the output builder also tries its compiled prefix at the start of eligible nested objects and misses. Disabling only the prefix loop reduced reversed output by 0.32–1.16 ms in the screen but added 0.35–0.36 ms to unique addresses. Code layout also changes between builds, so this comparison estimates the cost of enabling the loop on this fixture.

In a separate test, the worker kept the expected Python trees live, alternated key orders and checked all values, types and dictionary order during warm-up. With the compiled-prefix wheel, ordered output took 27.997 / 27.077 ms. Reversing just the outer keys raised it to 40.555 / 40.153 ms. Reversing just the children took 35.702 / 35.975 ms. Reversing both took 49.139 / 48.866 ms. Disabling prefix matching brought that last case to 48.101 / 48.157 ms. Most of the order penalty comes from collecting and replaying values.

**Late multibyte escapes.** Six fresh processes per session alternated plain and escaped final slashes on otherwise identical multibyte strings, producing identical values. The median within-process cost of escaping 10,000 slashes was 0.055 / 0.064 ms on the compiled-prefix wheel, 0.116 / 0.095 ms on the earlier wheel and 0.089 / 0.112 ms on its rerun. This control and the final-quote rerun give no consistent evidence of an escape regression.

**Tradeoffs.** Direct matching of short, unescaped declared keys in small objects avoids copying a decoded key into scratch and then looking it up. A separate experiment deferred hashing skipped and unknown keys until the seventeenth member. Combining them cut reversed output from 43.199 / 42.400 to 37.558 / 37.374 ms. Strict reports with escaped keys rose from 8.270 / 8.348 to 8.891 / 9.028 ms. Skipped objects with 17 eight-byte keys sharing a prefix went from 2.801 / 2.858 to 4.273 / 4.084 ms. At that boundary the reader had to hash all previously stored keys before it could build its duplicate index.

**Narrower prototype.** Keep the existing duplicate index and only attempt direct key matching after the reader has entered the unordered tail. The experiment tries at most four declared fields and limits raw matches to unescaped names of at most 32 bytes. It checks the complete quoted spelling before consuming a key. Misses go through the existing decoder. The same slots still flag duplicates, including escaped spellings of earlier keys.

Two counterbalanced sessions on macOS ARM64 with CPython 3.11.14 used four fresh processes per route. Each process ran a checked warm-up and five timed calls for orders or eleven for addresses and strings. Pairs are session medians of process medians. Both current columns use the same compiled-prefix wheel.

| Workload, ms | Current | Prototype | Current rerun |
| --- | ---: | ---: | ---: |
| Reversed orders, output | 43.492 / 43.238 | 39.751 / 40.641 | 42.888 / 42.974 |
| Reversed orders, strict report | 25.114 / 24.826 | 22.254 / 22.242 | 24.868 / 25.025 |
| Shuffled orders, output | 43.326 / 43.075 | 41.196 / 40.986 | 43.806 / 42.840 |
| Escaped keys, strict report | 8.633 / 8.399 | 8.339 / 8.412 | 8.361 / 8.513 |
| Escaped keys, output | 25.561 / 24.924 | 25.968 / 25.192 | 25.800 / 25.540 |
| Ordered repeated orders | 22.535 / 22.321 | 22.603 / 22.377 | 22.667 / 22.524 |
| Unique addresses | 3.052 / 3.085 | 3.058 / 3.079 | 3.064 / 3.056 |
| Repeated addresses | 2.242 / 2.240 | 2.235 / 2.252 | 2.248 / 2.245 |
| Orders with all text unique | 25.195 / 24.646 | 25.259 / 24.873 | 24.737 / 24.712 |
| Dense escaped quotes | 3.524 / 3.507 | 3.524 / 3.576 | 3.500 / 3.530 |
| Late multibyte escape | 5.795 / 6.264 | 5.869 / 5.953 | 5.860 / 5.675 |
| Long ASCII | 1.715 / 1.694 | 1.699 / 1.708 | 1.708 / 1.708 |
| Skipped object with 17 eight-byte keys | 2.791 / 2.896 | 2.782 / 2.807 | 2.807 / 2.916 |
| 500K sparse orders, strict report | 281.426 / 286.017 | 288.209 / 286.691 | 287.571 / 284.401 |

The narrower change cut reversed output by 6.0–8.6%, reversed strict reports by 10.4–11.4% and shuffled output by about 4.9%. Unique and repeated address results were within 0.6% of the current wheel. The remaining tradeoffs were smaller and less consistent. Escaped-key output took 1.1–1.6% longer than the first current route and fell within same-wheel variation in the second session. Dense escaped quotes took 2% longer in one session. The 500K report used three processes per session and the skipped-object test used nine calls per process.

A six-process repeat measured escaped-key output at 25.525 / 25.376 ms against 25.853 / 25.214 ms. Dense escapes took 3.533 / 3.524 ms against 3.545 / 3.515 ms. Neither difference repeated consistently. The 500K report took 2.4% and 0.2% longer than the first current route, with a 2.2% same-wheel spread in the first session. These experiments identified the narrower prototype for the installed comparison below.

**Verification.** All eight experimental wheels passed 143 focused Python tests each and matched the current wheel on 172,656 differential checks each. The narrower prototype matched 661,969 outcomes in total, including 9,720 new comparisons around the duplicate index threshold. It passed 1,128 Python tests with one skip, eight stress tests, the peer audit, Rust workspace tests, formatting and Clippy with warnings denied. Both wheels reserved 1,512,681 managed bytes on 100K, 1M and 5M compact reports. These experiments cover one host. Release gates remain pending. [Samples, experimental patches, harnesses and verification](phase-0.7-json-replay-and-hashing-macos-arm64.json.gz)

### Direct key matching in reordered objects

The installed reader tries exact quoted key matches in the remainder of an object after finding an out-of-order key. It tries up to four declared names and limits each attempt to unescaped names of at most 32 UTF-8 bytes. The general decoder handles misses. The reader counts each matched member and uses the existing slots to identify duplicate keys across raw and escaped spellings. Tests cover the length cutoff, shared prefixes, invalid UTF-8 offsets, capped finding order and atomic output.

The macOS ARM64 comparison used CPython 3.11.14 and two counterbalanced sessions with four or five fresh processes per route. Each process ran a verified warm-up and five timed calls for orders or eleven for addresses and strings. Both baseline columns use the same compiled-prefix wheel. The msgspec 0.20.0 route measures shared valid fixtures with identical dictionaries, value types and key order. Licanius also returns a validation report.

| Workload, ms | Baseline | Installed | Baseline rerun | msgspec |
| --- | ---: | ---: | ---: | ---: |
| Reversed orders, output | 46.217 / 47.315 | 43.820 / 43.552 | 46.792 / 46.270 | — |
| Reversed orders, strict report | 25.203 / 25.412 | 22.970 / 22.752 | 25.547 / 25.266 | — |
| Shuffled orders, output | 46.489 / 46.851 | 45.564 / 44.360 | 46.480 / 47.580 | — |
| Escaped keys, output | 28.977 / 28.844 | 28.379 / 28.762 | 29.477 / 28.780 | — |
| Escaped keys, strict report | 9.573 / 8.832 | 8.832 / 8.757 | 8.998 / 8.716 | — |
| Unique addresses | 3.422 / 3.228 | 3.228 / 3.301 | 3.375 / 3.240 | 3.049 / 3.040 |
| Repeated addresses | 2.381 / 2.292 | 2.340 / 2.302 | 2.259 / 2.284 | 3.047 / 3.060 |
| Ordered repeated orders | 25.674 / 24.141 | 24.642 / 24.265 | 25.597 / 24.173 | 30.115 / 27.590 |
| Orders with all text unique | 29.102 / 27.216 | 28.064 / 27.636 | 28.304 / 26.699 | 26.380 / 25.135 |
| Long ASCII | 1.755 / 1.804 | 1.772 / 1.812 | 1.778 / 1.797 | 2.440 / 2.462 |

The six-process repeat measured dense escapes at 3.630 / 3.713 ms against 3.593 / 3.587 ms for the baseline and 3.624 / 3.588 ms for its rerun. That is a 1.0–3.5% increase against the first baseline in the repeat. Late multibyte escapes took 5.970 / 6.156 ms against 5.986 / 5.871 ms and 5.950 / 6.009 ms. The unique-address repeat was 3.157 / 3.237 ms against 3.111 / 3.298 ms and 3.123 / 3.123 ms. Strict 500K sparse reports took 290.563 / 288.381 ms against 290.576 / 288.215 ms and 289.256 / 288.844 ms. All reported the same 500 findings and first 100 paths.

The rebuilt wheel passed 1,130 Python tests with one skip, eight stress tests, the peer audit, 172,656 differential checks, Rust workspace tests, formatting, Clippy and mypy. The installed native module matches the investigated prototype byte for byte, including the module used for its 661,969 differential checks. The phase-wide Ruff selection had 40 existing diagnostics and zero new ones. Both wheels reserved 1,512,681 managed bytes on 100K, 1M and 5M compact reports. Results cover one host. Release gates remain pending. [Raw samples, build hashes, patches and harnesses](phase-0.7-json-direct-key-implementation-macos-arm64.json.gz)

### Dense escapes after direct key matching

**The small slowdown varied by run.** The dense fixture has one ordered `items` key per object. It never reaches the unordered key matcher. The two installed wheels have the same 928 instructions in `parse_string` after accounting for address references. The initial rerun measured 3.510 / 3.558 ms before direct matching and 3.579 / 3.577 ms with it. The later comparison below did not reproduce that difference consistently. Code placement changed, but the measurements cannot establish why the original timings shifted.

**Where work repeats.** Each of 10,000 strings has 32 escaped quotes, usually separated by 30 ASCII bytes. The decoder locates the backslash in an eight-byte word, then checks the remaining six bytes of that run again for high bits. One prototype kept the high bits preceding the first marked byte in the scanner's existing accumulator. A second consumed a following simple escape immediately after a fully validated run, provided both escape bytes fit within the input, record and token limits. Incomplete or invalid UTF-8, Unicode escapes and malformed input still go through the existing checks.

In a three-process screen, dense output took 3.535 / 3.525 ms on the current wheel, 3.211 / 3.211 ms with the partial-word mask, 3.377 / 3.382 ms with immediate escape handling and 3.170 / 3.170 ms with both. Including the entire last word in the high-bit check took 3.353 / 3.224 ms and can trigger extra UTF-8 validation for bytes beyond the run.

The confirmation used installed release wheels on one macOS ARM64 host with CPython 3.11.14. Each pair shows two counterbalanced sessions, with medians across five fresh processes for strings and addresses or four for reversed orders. Each process verified a warm-up and timed eleven calls for strings and addresses or five for orders. The msgspec 0.20.0 comparisons use shared valid inputs with identical dictionary values, types and key order. Licanius also returns a report.

| Workload, ms | Before direct matching | Current | Combined prototype | msgspec |
| --- | ---: | ---: | ---: | ---: |
| Dense escaped quotes, output | 3.557 / 3.526 | 3.532 / 3.547 | 3.147 / 3.175 | 3.544 / 3.546 |
| Dense escaped quotes, strict report | 2.852 / 2.858 | 2.879 / 2.882 | 2.485 / 2.501 | — |
| Reversed orders, output | 43.229 / 43.475 | 40.477 / 40.275 | 40.417 / 39.937 | — |
| Reversed orders, strict report | 25.266 / 24.877 | 22.044 / 22.284 | 22.114 / 21.818 | — |
| Long ASCII | 1.698 / 1.700 | 1.705 / 1.707 | 1.698 / 1.702 | 2.350 / 2.347 |
| Final escaped quote after multibyte text | 5.836 / 5.735 | 5.726 / 5.618 | 6.041 / 5.946 | 6.325 / 6.140 |
| Unique addresses | 3.041 / 3.068 | 3.062 / 3.077 | 3.068 / 3.062 | 2.818 / 2.841 |
| Repeated addresses | 2.244 / 2.239 | 2.244 / 2.249 | 2.263 / 2.236 | 2.851 / 2.865 |

The combined wheel reduced dense output latency by 10.5–10.9% and strict report latency by 13.2–13.7%. A second current-wheel route measured 3.537 / 3.531 ms and 2.884 / 2.893 ms respectively. Reversed output stayed 6.5–8.1% faster than before direct matching. A separate reversed-output repeat moved in opposite directions across sessions, from 40.258 / 40.479 to 40.810 / 39.995 ms.

**Escape placement matters.** With the same decoded slash strings, input length and 320,000 escapes, the combined prototype beat the current wheel at all four placements. It also helped mixed simple escapes and clustered quotes. The mask alone was faster on clustered quotes. Adjacent quotes have no intervening run to copy and showed little change. Dense multibyte timings fell between the two current-wheel routes.

**What still needs checking.** In an eight-process repeat, dense quotes took 3.156 / 3.151 ms with both changes, 3.252 / 3.226 ms with the mask alone and 3.550 / 3.541 ms on the current wheel. The combined change is the strongest candidate for dense quotes and reversed keys. The main uncertainty is the final escaped quote after multibyte text. The 5.5–5.9% slowdown against the first current route in the table shrank to 0.5–3.0% in the repeat. The combined wheel took 5.902 / 5.938 ms against 5.873 / 5.765 ms and a current-wheel rerun of 5.708 / 5.953 ms.

Alternating a literal and escaped final slash in each process held the decoded multibyte text constant. The median within-process increase was 0.077 / 0.042 ms for the combined prototype and 0.047 / 0.048 ms for the current wheel. This did not isolate a consistent increase in escape handling cost. Recheck the original late-quote fixture on a second host before claiming parity.

**Regression controls.** The combined wheel took 287.322 / 290.144 ms on the 500K sparse report against 287.525 / 286.596 ms and a current-wheel rerun of 287.984 / 286.574 ms. Every run returned all 500 findings and the same first 100 paths. Flat JSON reports took 3.763 / 3.712 ms against 3.705 / 3.707 ms and 3.713 / 3.731 ms. The archive also includes prepared Python and Arrow controls.

**Verification.** All four experimental wheels passed 145 focused tests each and matched the current wheel on 384,300 outcomes each. These include 45,792 new checks across all eight byte positions, with all 256 byte values next to escapes, malformed UTF-8, duplicate decoded keys, ignored values, capped findings, atomic output and exact token and record limits. The combined wheel passed 1,130 Python tests with one skip, eight stress tests, the peer audit, Rust workspace tests, formatting and Clippy with warnings denied. Both the current and combined wheels reserved 1,512,681 managed bytes on 100K, 1M and 5M compact reports. The prototypes remain outside the production reader. Release gates remain pending. [Raw samples, incremental patches, build hashes and verification harnesses](phase-0.7-json-dense-escape-experiments-macos-arm64.json.gz)

### Installed dense-escape optimization

The installed reader combines the partial-word ASCII check and immediate decoding of simple escapes. The bounded long-string scan now uses the same mask to locate the first quote, escape or control byte directly. The mask retains the high bits of every byte up to that point. Borrowing still requires valid UTF-8, and the decoder still uses the scalar path for malformed or incomplete input to preserve error offsets and limit precedence.

The follow-up compared three isolated wheels with the original combined prototype and two routes on the current wheel. The variants that kept the original scan for plain output ran slower than the first current-wheel route on late quotes in both sessions. Reusing the mask for long strings took 5.592 / 5.564 ms on the late-quote fixture, against 5.498 / 5.709 ms and a rerun of 5.930 / 5.636 ms. It also reduced long ASCII latency from 1.633 / 1.608 ms to 1.518 / 1.526 ms. The installed native module matches that variant byte for byte.

All numbers below are two session medians of fresh-process medians on macOS ARM64 with CPython 3.11.14 and msgspec 0.20.0. The installed controls used five processes per route with one verified warm-up and five timed order calls or eleven timed string or address calls per process. The paired slash comparison alternated the two spellings within five fresh processes per route in each session. The official matched and unique-string suites used four fresh processes with five timed calls per process in each rotation.

| Installed-wheel control, ms | Previous wheel | Previous wheel rerun | Installed | msgspec |
| --- | ---: | ---: | ---: | ---: |
| Dense escaped quotes, output | 3.446 / 3.514 | 3.446 / 3.516 | 3.050 / 3.136 | 3.401 / 3.479 |
| Dense escaped quotes, strict report | 2.839 / 2.855 | 2.846 / 2.859 | 2.472 / 2.475 | — |
| Final escaped quote after multibyte text | 5.857 / 5.716 | 6.016 / 5.744 | 6.084 / 5.776 | 6.097 / 6.717 |
| Long unescaped multibyte text | 5.677 / 5.704 | 5.620 / 5.699 | 5.608 / 5.623 | 5.988 / 6.221 |
| Long ASCII | 1.631 / 1.661 | 1.646 / 1.649 | 1.519 / 1.570 | 2.232 / 2.254 |
| Unique addresses | 2.973 / 3.040 | 2.918 / 3.015 | 3.002 / 3.027 | 2.779 / 2.804 |
| Repeated addresses | 2.206 / 2.230 | 2.199 / 2.218 | 2.224 / 2.247 | 2.771 / 2.806 |
| Reversed orders, output | 38.475 / 38.855 | 38.738 / 39.128 | 38.905 / 39.254 | — |
| Reversed orders, strict report | 21.519 / 21.932 | 21.784 / 21.499 | 21.944 / 21.985 | — |

The final-quote medians were 0.6–1.1% above the slower previous-wheel route, within the range of its fresh-process medians in each session. Alternating literal and escaped final slashes within each process gave a median change of −0.006 / +0.008 ms on the installed wheel, compared with +0.049 / +0.150 ms and +0.046 / +0.074 ms on the two previous-wheel routes. The decoded values were identical for both slash spellings. This paired comparison measured a smaller escape cost in both sessions.

Reversed output took 38.905 / 39.254 ms, 6.2–7.0% less time than before direct key matching (41.474 / 42.227 ms). Strict reversed reports remained 10.8% faster. Reversed output was about 1% slower than the first previous-wheel route and less than 0.5% slower than its rerun.

The official matched runs verify exact dictionary values, types and key order on 10,000 valid orders per fixture. Licanius returns a validation report alongside those dictionaries.

| Retained dictionaries, ms | Previous wheel | Installed | msgspec |
| --- | ---: | ---: | ---: |
| Repeated order values | 22.891 / 21.885 | 22.739 / 21.993 | 25.423 / 23.897 |
| Unique product names | 24.869 / 23.751 | 24.728 / 24.464 | 24.871 / 24.677 |
| All unique text with shared fingerprints | 25.579 / 24.636 | 25.208 / 24.669 | 23.739 / 23.164 |
| Unique text after 100 repeated orders | 25.256 / 25.205 | 25.327 / 24.871 | 23.776 / 23.713 |
| Unique names with mixed lengths | 26.878 / 27.753 | 26.862 / 27.515 | 29.549 / 28.732 |

Unique product names changed by −0.6% and +3.0% against the previous wheel. The two cases with shared cache fingerprints still trail msgspec. The full run also measured Boolean acceptance and exact reports. Valid JSON acceptance took 6.081 / 5.841 ms for Licanius and 29.999 / 30.866 ms for msgspec. On rejection, Licanius scans the document and msgspec returns at the first error. The archive keeps those decision times and the separate exact-report comparisons.

The 500K sparse report took 288.906 / 288.247 ms against 284.028 / 286.383 ms and a rerun of 285.947 / 287.564 ms. Every route returned all 500 findings with the same first 100 paths. Flat JSON, prepared Python and Arrow controls are included in the archive.

The installed wheel passed 1,138 Python tests with one skip, eight stress tests, the peer and canonical key order audits, 384,300 differential checks, Rust workspace tests, formatting, Clippy and mypy. The edited test file had five existing Ruff diagnostics and zero new ones. Managed workspace remained at 1,512,681 bytes on 100K, 1M and 5M compact reports. Phase 0.7 release gates remain pending. [Raw samples, verification and source patches](phase-0.7-json-dense-escape-implementation-macos-arm64.json.gz)

### Unique strings with shared fingerprints

**How much do collisions cost?** All 160,000 strings in the 10K-order fixture have the same first and last four bytes. An untimed build counted 96 cache fills, zero hits and 159,904 bypasses. The miss counter stops probing after 24 misses in each of four active buckets. With 100 repeated orders first, the counts were 110 fills, 1,586 hits and 158,304 bypasses. Repeated orders throughout produced 159,986 hits and 14 fills.

Moving the varying bytes to the ends gave each unique string a distinct fingerprint while preserving its length and byte composition. Cache counts stayed identical. In two sessions the median within-process cost of shared fingerprints was −0.080 / +0.106 ms for Licanius and −0.012 / +0.147 ms for msgspec. After the repeated warm-up it was +0.007 / −0.015 ms for Licanius. Neither mixing middle bytes into the fingerprint nor moving cache probes out of the bypass path consistently reduced latency.

**Where the time went.** These orders also contain 100,000 prices and 100,000 quantities. The existing ordered reader leaves its fast loop at the first numeric field. Matching the full quoted key, colon and a numeric starter, then calling the usual scalar reader, saved 0.81–0.87 ms in a three-process comparison. Checking the existing validated-number cache before building a diagnostic path saved 1.39–1.65 ms in total. Another version matched the key and cached number together. It helped repeated prices but lost the benefit when prices changed.

The selected prototype (`resume` in the archive) reuses a number only for the same field index and an exact four-byte match including the previously validated delimiter. On a miss it constructs the child path and runs the usual scalar checks. It keeps both signal checkpoints, member and record limits, and the general reader for unfamiliar key spellings, nulls and other token kinds. The text cache is unchanged.

**Installed-wheel confirmation.** Each pair gives session medians of four fresh-process medians on one macOS ARM64 host with CPython 3.11.14. The second session reversed execution order. Each process verified a warm-up and timed five calls for orders or eleven for strings and addresses. The baseline is `a4d3b03a`. The rerun uses that same wheel. The msgspec 0.20.0 comparisons verified identical dictionary values, types and key order on shared valid inputs. Licanius also returned a validation report. Duplicate-key handling, rejection and explicit coercion have different contracts outside this comparison.

| Retained output, ms | Baseline | Baseline rerun | Prototype | msgspec |
| --- | ---: | ---: | ---: | ---: |
| All unique text, shared fingerprints | 24.790 / 24.607 | 24.524 / 24.503 | 22.826 / 22.617 | 22.994 / 23.077 |
| Unique after 100 repeated orders | 24.598 / 24.848 | 24.638 / 24.707 | 22.727 / 22.931 | 23.127 / 23.112 |
| Repeated order values | 22.164 / 22.252 | 22.287 / 22.583 | 20.580 / 20.681 | 24.488 / 24.573 |
| Unique prices | 24.107 / 24.328 | 23.961 / 24.165 | 23.015 / 23.025 | 24.479 / 24.804 |
| Unique product names | 24.271 / 24.049 | 24.131 / 23.914 | 22.147 / 22.257 | 24.317 / 24.427 |
| Unique names with mixed lengths | 27.742 / 27.547 | 27.459 / 27.724 | 25.840 / 25.992 | 28.348 / 28.455 |
| Unique addresses | 3.077 / 3.076 | 3.090 / 3.067 | 2.997 / 3.003 | 2.826 / 2.847 |
| Repeated addresses | 2.252 / 2.250 | 2.265 / 2.271 | 2.241 / 2.265 | 2.879 / 2.880 |
| Dense escaped quotes | 3.141 / 3.170 | 3.156 / 3.147 | 3.179 / 3.184 | 3.514 / 3.523 |
| Reversed keys | 39.707 / 40.258 | 40.249 / 40.004 | 39.690 / 40.013 | — |

The prototype cut latency by 7.9–8.1% on the all-unique fixture and 7.6–7.7% after warm-up. It finished within 0.46 ms of msgspec on both fixtures, ahead in both confirmation sessions. The margin is small relative to process variation. Unique addresses alone still trailed by 0.16–0.17 ms.

**Changing the numbers.** A separate paired experiment changed only numeric digits in the 8,520,001-byte fixture. Prices cycled through 1.5 to 9.5 and quantities through 1 to 9. Each process rotated four inputs and timed each eight times. Compare within this table because the paired protocol interleaves inputs. The fingerprint experiment also used eight calls per input, alternating the two spellings. Both used four fresh processes per route per session.

| Numeric fields varied, ms | Baseline | Prototype | msgspec |
| --- | ---: | ---: | ---: |
| Neither | 22.912 / 22.838 | 20.843 / 21.346 | 20.978 / 21.290 |
| Prices only | 24.844 / 24.397 | 23.509 / 23.383 | 21.111 / 20.922 |
| Quantities only | 23.154 / 23.174 | 21.969 / 22.188 | 20.909 / 21.204 |
| Both | 25.252 / 24.708 | 23.867 / 23.974 | 20.837 / 20.886 |

Untimed counters recorded 99,999 price hits and 80,000 quantity hits in the ordered loop on the original fixture. The four bytes for a one-digit quantity include bytes beyond its delimiter, which change at the end of each product list. Varying either column eliminated its hits. Varying both left a 3.03–3.09 ms gap to msgspec. The next useful measurement is the cost of short-decimal parsing, scalar checks and Python float allocation when prices change. These timings combine those costs.

**Regression checks.** In a six-process repeat, dense output took 3.182 / 3.176 ms against 3.166 / 3.196 ms and a rerun of 3.169 / 3.160 ms. The small increase in the original comparison changed direction against the first baseline route. Repeated addresses took 2.248 / 2.224 ms against 2.240 / 2.246 ms. Reversed output took 39.767 / 39.903 ms against 39.763 / 39.480 ms and a rerun of 39.650 / 39.815 ms. Strict reversed reports took 22.622 / 22.560 ms against 22.694 / 22.049 ms. The largest difference was 0.51 ms in the second strict session.

An alternative (`narrow`) separated the numeric opener check from the existing text and object branches. With four processes per route, all-unique orders took 22.603 / 22.932 ms against 24.326 / 24.870 ms for the baseline and 22.753 / 23.707 ms for msgspec. Reversed output took 40.026 / 40.224 ms against 40.246 / 40.230 ms. Strict reversed reports moved in opposite directions, by +0.100 / −0.076 ms.

The final dense-escape repeat used twelve processes per route in each session. Output took 3.164 / 3.165 ms for `resume`, 3.186 / 3.163 ms for `narrow`, 3.149 / 3.165 ms for the baseline and 3.165 / 3.156 ms for its rerun. Strict reports took 2.520 / 2.525 ms for `resume` against 2.512 / 2.505 ms and 2.538 / 2.506 ms. The output change was comparable to same-wheel variation. A small strict-report slowdown remains possible. Prefer `resume` for a second-host check before adoption given its consistent savings on repeated orders and changing prices.

The 500K sparse report took 280.238 / 280.704 ms against 291.193 / 286.220 ms and a baseline rerun of 285.234 / 286.876 ms. Every run returned all 500 findings with the same first 100 paths. The archive includes flat JSON, prepared Python and Arrow controls. Both wheels reserved 1,512,681 managed bytes for 100K, 1M and 5M compact reports. The retained 10K-order output used 1,516,449 managed bytes, measured separately from the input, Python dictionaries and sampled process RSS.

**Verification.** Both `resume` and `narrow` passed 1,138 Python tests with one skip, eight stress tests, the peer and canonical key order audits, Rust workspace tests, formatting and Clippy with warnings denied. Each of the six timed prototypes passed 153 focused tests including the independent oracle and matched the baseline on 450,162 checks. The 65,862 new checks cover number boundaries, key mutations, field-index collisions, exact error paths and offsets, capped findings, atomic output, and exact-fit and one-byte-short budgets. The prototypes remain outside the production reader. Phase 0.7 release gates remain pending. [Raw samples, counters, incremental patches and reproduction scripts](phase-0.7-json-fingerprint-experiments-macos-arm64.json.gz)

### Installed ordered numeric fields

Nested JSON normalization keeps matching fields in declaration order when an exact quoted key and colon are immediately followed by a digit or minus sign. The scanner reuses a cached number only when the field index and four bytes, including the validated delimiter, match and the token fits the record limit. Otherwise it builds the field path and runs the scalar reader and rules. Both interruption checkpoints still run. Strict reports use the existing scanner.

The installed extension and release wheel were rebuilt from the same source. The controls below use two counterbalanced sessions on one macOS ARM64 host. Each session runs six fresh processes per route with a verified warm-up and five timed calls per process for orders or eleven for string and address controls. The rerun is the same baseline wheel from `a4d3b03a`. Values are medians of process medians.

| Regression control, ms | Baseline | Baseline rerun | Installed |
| --- | ---: | ---: | ---: |
| Dense escaped quotes, output | 2.978 / 3.111 | 2.979 / 3.098 | 2.998 / 3.123 |
| Dense escaped quotes, strict report | 2.371 / 2.476 | 2.366 / 2.508 | 2.373 / 2.503 |
| Reversed keys, output | 37.900 / 38.973 | 37.655 / 39.138 | 37.481 / 39.129 |
| Reversed keys, strict report | 21.135 / 21.723 | 21.275 / 21.990 | 20.974 / 21.870 |
| Repeated addresses | 2.171 / 2.238 | 2.164 / 2.235 | 2.140 / 2.225 |
| Unique addresses | 2.988 / 3.016 | 2.988 / 2.999 | 2.877 / 2.955 |
| Long ASCII | 1.501 / 1.550 | 1.504 / 1.545 | 1.497 / 1.550 |
| Final escaped quote after multibyte text | 5.530 / 5.613 | 5.567 / 5.664 | 5.749 / 5.642 |

The earlier reversed strict-report slowdown did not repeat outside the gap between the baseline routes. Dense strict reports differed from the slower baseline route by at most 0.005 ms. Dense output was up to 0.020 ms slower than the first baseline route and remained ahead of msgspec at 3.311 / 3.462 ms. The late multibyte fixture was 0.182 ms slower than the slower baseline in the first session and between both baselines in the second.

The 500K sparse report used three fresh processes per route. It took 283.681 / 283.160 ms against 287.591 / 284.389 ms and a baseline rerun of 285.935 / 286.162 ms. Each run returned 500 findings with the same first 100 paths. The 100K flat JSON, prepared rows and Arrow controls are included in the archive.

The official matched msgspec and unique-string suites rotated the first route between sessions. Each route used four fresh processes, one verified warm-up and five timed calls per process. The shared inputs produced the same dictionary values, exact types and key order. Licanius returned a report with its dictionaries. The acceptance and exact-report runs are also included in the archive. Rejection comparisons measure the time to each API's decision, since msgspec may exit early and Licanius checks the full document.

| Retained dictionaries per 10,000 orders, ms | Baseline | Installed | msgspec 0.20.0 |
| --- | ---: | ---: | ---: |
| Repeated order values | 21.994 / 21.779 | 20.343 / 20.256 | 25.008 / 23.758 |
| Unique product names | 23.704 / 23.461 | 22.163 / 21.718 | 24.221 / 24.032 |
| Unique prices | 23.783 / 23.699 | 22.829 / 22.651 | 24.851 / 24.341 |
| All unique text with shared fingerprints | 24.308 / 25.184 | 22.592 / 23.725 | 23.093 / 24.117 |
| Unique text after 100 repeated orders | 24.610 / 24.363 | 22.538 / 23.116 | 23.052 / 23.624 |
| Unique names with mixed lengths | 26.940 / 27.783 | 25.466 / 25.557 | 28.207 / 28.272 |

The strict-report suite checked valid, sparse, dense and late findings at caps 0, 1 and 100, plus a cap above the total. A small slowdown on the sparse cap-zero case prompted a repeat with eight fresh processes per route. It took 5.636 / 5.653 ms against 5.679 / 5.825 ms and a baseline rerun of 5.722 / 5.783 ms. The strict dense, reversed and valid cap-100 cases also completed within or below the baseline medians in that repeat.

Both the develop build and the installed wheel used the same native binary. The installed wheel passed 1,141 Python tests with one skip, eight stress tests, 450,162 differential checks against the previous wheel, the peer and key-order audits, Rust workspace tests, formatting, Clippy and mypy. The edited test file had five existing Ruff diagnostics and zero new ones. Fixed-shape reports reserved 1,512,681 managed bytes for 100K, 1M and 5M rows on both wheels. The samples cover one macOS ARM64 host. The Phase 0.7 release gates remain pending. [Raw samples, workspace measurements, patches and reproduction scripts](phase-0.7-json-ordered-number-implementation-macos-arm64.json.gz)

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
## JSON workspace baseline and optional cache

The verified PyPI 0.6.0 wheel reserved 1,497,292 managed bytes on the 100,000-row Phase 0.6 flat order fixture at cap 100. Both Phase 0.7 builds reserved 1,480,804 bytes on that same fixture. Since 0.6.0 did not accept nested schemas, its flat reservation is the reference for the standard Phase 0.7 nested workloads. Each schema and error cap still determines its own reservation.

Both measured builds use compact extra-key offsets during object replay. The default nested JSON output cache holds eight short strings. The historical benchmark used a separate wheel for 64 entries. The same cache sizes are now available in one wheel through `coerce_json(..., large_string_cache=True)` and the matching workspace estimate. The runner's `--large-string-cache` flag exercises this Python option.

| Workload at cap 100 | Default managed bytes | Larger cache managed bytes |
| --- | ---: | ---: |
| Compact nested JSON report at 100K, 1M, and 5M rows | 1,496,297 | 1,496,297 |
| Report on 500K sparse nested orders | 1,496,425 | 1,496,425 |
| Normalize 10K valid nested orders | 1,496,929 | 1,500,065 |

The following are median milliseconds from two counterbalanced sessions with three fresh processes and five timed calls per route per session. The wheels used macOS ARM64, CPython 3.11.14, Rust 1.96.0, and msgspec 0.20.0. The independent fixture checks verified exact findings and order on reports and equal nested values, types, and key order on the shared valid normalization cases.

| Normalize 10K nested orders | Default | Larger cache | msgspec TypedDict |
| --- | ---: | ---: | ---: |
| Repeated values | 27.241 / 26.184 | 21.841 / 21.886 | 26.517 / 26.217 |
| Unique product names | 23.525 / 23.507 | 23.162 / 23.335 | 24.979 / 25.250 |
| Unique prices | 27.825 / 28.601 | 24.050 / 25.291 | 25.885 / 26.771 |
| Unique text in all fields | 24.120 / 25.090 | 24.161 / 24.429 | 24.806 / 24.706 |
| Unique text after warm-up | 25.143 / 24.727 | 25.032 / 24.172 | 24.601 / 24.485 |
| Mixed-length unique text | 26.905 / 27.456 | 27.646 / 26.928 | 29.416 / 29.884 |

The default was near parity on repeated values and did not match msgspec in both sessions. The larger cache beat msgspec in both sessions on repeated values and unique prices. For unique product names and mixed-length unique text, the default already beat msgspec in both sessions. The same-wheel comparisons varied by about 1.2% on repeated values and mixed-length text. The 500K report had the same managed reservation with either build and returned all 500 findings with the same first 100 paths. Direct msgspec Boolean decisions have different work on rejected input and do not return Licanius's exact reports. These tests describe one host.

The [raw benchmark archive](phase-0.7-json-workspace-profiles-macos-arm64.json.gz) records the source patch, wheel and fixture hashes, build flags, commands, per-process samples, report checks, and sampled RSS. Managed workspace excludes input buffers, retained output, compiled schema data, and process overhead.
