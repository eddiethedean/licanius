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
