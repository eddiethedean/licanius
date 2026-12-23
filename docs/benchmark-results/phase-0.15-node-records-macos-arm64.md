# Phase 0.15 Node records and JSON benchmarks

## Four-row Unicode checks

Trusted Licanius had the lowest median on all ten cases with matched Unicode checks. The installed four-row build took **0.737 ms per 100K valid short-string records** in a separate nine-round comparison, down 1.3% from 0.747 ms. The median for valid distinct strings fell 2.0%. The process ranges overlapped. The earlier 7.7% short-string gain from the temporary prototype did not reproduce at that magnitude.

For trusted records with one to eight required strings constrained only by `minLength(1)`, the [scanner](../phases/0.15.md#trusted-record-access) combines the UTF-16 units of four records with bitwise OR. Every surrogate has all the bits in `0xd800` set. Ordinary characters may set those bits together, even across different records. On a possible match, unexpected shape, empty string or value longer than four units, the scanner restarts from the first row of the group and checks individual rows. It advances past a group only after every guard passes. It handles a final one to three rows in the same individual loop.

### Matched Unicode with four-row batching

Each time is milliseconds per 100K prepared records through report extraction. We took the median of five fresh process medians with 50 warmups and 15 measured calls per process. Parentheses show the process range for trusted Licanius and Typia. Default and Trusted are the two Licanius access modes. Ajv used a custom format, Typia a tag and Zod a refinement with the [same predicate](https://github.com/eddiethedean/licanius/blob/c80d93f0a11345d8996f2c7f38adc29022d1565e/benchmarks/cross_language/unicode.ts). All five routes required nonempty, well-formed strings. Matched workers ran additional Unicode probes after timing.

| 100K records | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Short strings, valid | 82.920 | 0.740 (0.721–0.761) | 3.134 | 0.921 (0.908–0.999) | 7.558 |
| Short strings, sparse | 83.783 | 0.772 (0.757–0.815) | 3.299 | 1.165 (1.118–1.197) | 8.165 |
| Short strings, dense | 79.230 | 0.542 (0.532–0.561) | 3.707 | 7.470 (7.439–7.559) | 111.057 |
| Distinct strings, valid | 80.753 | 0.910 (0.902–0.945) | 3.644 | 1.373 (1.253–1.389) | 7.586 |
| Distinct strings, sparse | 81.008 | 0.938 (0.910–0.951) | 4.024 | 1.337 (1.291–1.378) | 7.875 |
| Multilingual, valid | 87.092 | 1.659 (1.609–1.699) | 5.930 | 2.252 (2.156–2.306) | 9.595 |
| Multilingual, sparse | 86.291 | 1.800 (1.737–1.826) | 6.082 | 2.449 (2.430–2.471) | 10.162 |
| Nested objects, valid | 109.932 | 0.965 (0.936–1.012) | 4.803 | 1.190 (1.167–1.209) | 10.320 |
| Nested objects, sparse | 109.816 | 1.129 (1.109–1.165) | 5.151 | 1.431 (1.401–1.440) | 10.801 |
| Unpaired surrogates, sparse | 83.186 | 1.193 (1.167–1.265) | 4.030 | 2.089 (1.928–2.133) | 9.551 |

Typia’s matched median for valid distinct strings was 1.373 ms, up 18.4% from 1.160 ms in the [previous comparison](#dense-short-string-counting) with the same peer validator and inputs. We repeated that case in 25 fresh processes with unchanged settings. Typia measured 1.234 ms and trusted Licanius measured 0.883 ms. The repeat narrowed the gap and preserved the ranking. We retained the original measurements above.

| 100K records | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Distinct strings, valid | 82.238 | 0.883 (0.855–0.941) | 3.722 | 1.234 (1.155–1.415) | 7.575 |

### Original peer rules with four-row batching

The peers checked nonempty length without the extra Unicode predicate. Licanius still required well-formed Unicode. Nine cases had byte-identical inputs across configurations. Unpaired surrogates ran only with matched checks.

| 100K records | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Short strings, valid | 83.644 | 0.743 (0.730–0.775) | 2.803 | 0.637 (0.616–0.666) | 5.160 |
| Short strings, sparse | 83.368 | 0.776 (0.751–0.798) | 2.790 | 0.806 (0.802–0.855) | 5.966 |
| Short strings, dense | 79.722 | 0.560 (0.542–0.572) | 3.708 | 7.380 (7.333–7.446) | 110.210 |
| Distinct strings, valid | 81.673 | 0.883 (0.866–0.951) | 3.057 | 0.651 (0.639–0.685) | 5.007 |
| Distinct strings, sparse | 81.347 | 0.933 (0.921–0.985) | 2.998 | 0.827 (0.793–0.841) | 5.430 |
| Multilingual, valid | 87.298 | 1.681 (1.651–1.703) | 4.304 | 0.629 (0.617–0.641) | 5.227 |
| Multilingual, sparse | 87.272 | 1.767 (1.748–1.784) | 4.381 | 0.809 (0.798–0.811) | 5.854 |
| Nested objects, valid | 109.666 | 0.973 (0.949–1.033) | 4.634 | 1.081 (1.055–1.105) | 9.197 |
| Nested objects, sparse | 109.869 | 1.114 (1.093–1.118) | 4.581 | 1.277 (1.261–1.334) | 9.651 |

With the original peer rules, Typia led on valid short strings, both distinct-string cases and both multilingual cases. Trusted Licanius led on dense short strings and both nested cases. It also had a lower sparse short-string median at 0.776 ms versus 0.806 ms for Typia.

### Interleaved package comparison

We randomized the order of the previous installed package at `6286cf46` and the four-row build at `c80d93f0` within each of nine rounds using seed 4158. Each process used the same 50 warmups, 15 measured calls, matched Unicode configuration, fixtures and cap of 100. Changes compare unrounded group medians. The last column counts rounds in which the new package took less time. Parentheses give the range of process medians.

| 100K records | Previous | Four rows | Change | Faster rounds |
|---|---:|---:|---:|---:|
| Short strings, valid | 0.747 (0.718–0.788) | 0.737 (0.730–0.764) | -1.3% | 6/9 |
| Short strings, sparse | 0.791 (0.772–0.853) | 0.793 (0.771–0.817) | +0.3% | 5/9 |
| Short strings, dense | 0.542 (0.535–0.560) | 0.547 (0.535–0.563) | +1.1% | 2/9 |
| Distinct strings, valid | 0.909 (0.881–0.958) | 0.891 (0.854–0.927) | -2.0% | 6/9 |
| Distinct strings, sparse | 0.963 (0.937–1.037) | 0.947 (0.925–0.988) | -1.6% | 5/9 |
| Multilingual, valid | 1.663 (1.606–1.721) | 1.667 (1.645–1.711) | +0.2% | 2/9 |
| Multilingual, sparse | 1.797 (1.789–1.860) | 1.782 (1.745–1.867) | -0.8% | 6/9 |
| Nested objects, valid | 0.969 (0.942–1.001) | 0.963 (0.957–1.023) | -0.6% | 5/9 |
| Nested objects, sparse | 1.112 (1.107–1.144) | 1.119 (1.105–1.167) | +0.6% | 6/9 |
| Unpaired surrogates, sparse | 1.183 (1.158–1.247) | 1.190 (1.179–1.214) | +0.6% | 3/9 |

The four-row package was faster in six of nine rounds on valid short strings and six of nine on valid distinct strings. Sparse short input took 0.3% longer by median, dense input took 1.1% longer and the unpaired-surrogate case took 0.6% longer. None of these changes exceeded the observed run-to-run variation. The nested cases use a separate scanner.

### Native SIMD investigation

This separate macOS ARM64 experiment measures only UTF-16 well-formedness on the two strings of each valid record. The probe returns one Boolean for the batch. It omits shape, minimum length, workspace admission and reporting. These microbenchmarks cannot establish an end-to-end validation speedup. They use the same 100K-row valid inputs, 50 warmups, 15 timed calls and five fresh processes per cell. Times are milliseconds with ranges of process medians.

- The first two columns start with a contiguous UInt16 buffer prepared before timing. Each string ends with an extra zero code unit so a surrogate cannot pair across fields. Both include one Node-API call.
- The NEON kernel checks eight units at a time. It compares low-surrogate positions with high-surrogate positions shifted by one lane, carries the last high flag across vectors and checks the remainder in scalar code.
- JS pack copies strings using `charCodeAt` into a reusable buffer in blocks of 1,024 rows and calls the same NEON kernel for each block. Node-API reads starts with one call, reads the two properties and copies UTF-16 into native scratch in blocks of 128 rows. The JS built-in calls `isWellFormed()` directly on the two properties.

| 100K valid records | Packed scalar | Packed NEON | JS pack + NEON | Node-API reads + NEON | JS built-in |
|---|---:|---:|---:|---:|---:|
| Short strings | 0.258 (0.257–0.258) | 0.041 (0.040–0.041) | 0.694 (0.669–0.705) | 11.597 (11.481–11.818) | 1.816 (1.785–1.818) |
| Distinct strings | 0.387 (0.372–0.387) | 0.062 (0.056–0.062) | 1.033 (1.033–1.037) | 10.655 (10.582–10.681) | 1.562 (1.557–1.596) |
| Multilingual | 0.547 (0.527–0.547) | 0.088 (0.087–0.088) | 1.708 (1.679–1.726) | 12.998 (12.954–13.082) | 1.787 (1.752–1.808) |

On the prepared short-string buffer NEON took 0.041 ms versus 0.258 ms for scalar code. Starting from JS records, packing plus NEON took 0.694 ms on short strings, 1.033 ms on distinct strings and 1.708 ms on multilingual strings before shape checks or reporting. Reading the properties and copying through Node-API took over 10 ms in each case. The packed-buffer results show that data preparation dominates these two approaches. They provide no evidence of a faster complete JavaScript record validator, so the native package remains unchanged.

The isolated C++ probe was compiled with Apple Clang 17.0.0 at `-O3`. Its tests compared scalar, NEON and Node-API results against Node on 81,636 string pairs including every single UTF-16 unit at a vector boundary. They also covered split pairs, adjacent fields, embedded zeros, incomplete tails, block boundaries and out-of-bounds requests. The probe stays outside the npm package.

### Verification and memory for four-row batching

The independent oracle checked validity, exact counts and the first 100 ordered details in 3,750 matched calls, 3,375 original-rule calls, 375 repeat calls and 2,700 interleaved controls. Sparse inputs contained 101 failing rows with 202 findings. Dense input had 200,000 findings. Peer adapters normalize paths and map injected failures to common codes. Zod constructs parsed output. Parsing, compilation and warmup preceded timing. The main comparisons used seed 20261223 with one benchmark process at a time.

Both Licanius modes reserved 4,417,696 managed bytes at cap 100. The table gives median input-ready RSS after warmup and median sampled peak RSS in MiB for the matched dense and sparse cases. Process RSS includes prepared input, VM overhead and possibly post-timing probes. Sampling at a target interval of 1 ms may miss short peaks.

| 100K records | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Short strings, sparse | 141.6 → 141.8 | 88.5 → 88.8 | 94.4 → 94.5 | 93.7 → 93.9 | 119.8 → 142.8 |
| Short strings, dense | 132.5 → 133.3 | 70.6 → 70.9 | 85.7 → 88.9 | 85.0 → 86.3 | 225.1 → 225.5 |
| Distinct strings, sparse | 139.9 → 141.2 | 88.5 → 88.8 | 93.4 → 94.4 | 92.8 → 93.8 | 117.1 → 119.2 |
| Multilingual, sparse | 144.1 → 144.4 | 96.1 → 97.5 | 97.8 → 114.0 | 96.6 → 96.8 | 123.0 → 157.5 |
| Nested objects, sparse | 145.7 → 146.0 | 86.1 → 86.8 | 97.9 → 114.2 | 97.5 → 97.8 | 125.4 → 160.4 |
| Unpaired surrogates, sparse | 137.0 → 137.3 | 85.1 → 85.1 | 91.5 → 91.8 | 88.7 → 88.8 | 113.9 → 115.3 |

These are local synthetic results on an Apple M4 Pro Mac mini with 24 GiB RAM, macOS 26.7.3, Node 26.7.0, Rust 1.96.0, Ajv 8.20.0, Typia 12.2.1 and Zod 4.6.7. The installed release-profile tarball from `c80d93f0a11345d8996f2c7f38adc29022d1565e` had SHA-256 `a9acf782c6c97874a57e40d2bff1ef3e5ef05aa21a9aaf79a53053193d24b69a`. Its native binary matched the previous package. The [reproduction commands](../../benchmarks/README.md#phase-015-node-records-and-json) use `--long-warmup --warmups 50`. The main archives include commands, versions, hashes, timings and reports. The controls include the driver. The SIMD archive includes the prototype source, compiler settings, checks and timings.

| Run | Compressed SHA-256 |
|---|---|
| [Matched Unicode](phase-0.15-node-four-unicode-macos-arm64.json.gz) | `07eb39eb7275c11a8135602969e07a908cbda8ab5bd1f4c967319d6ca8cfff13` |
| [Original peer rules](phase-0.15-node-four-original-macos-arm64.json.gz) | `d36ba9554c87b3e36139eb19ed6b59d3128e704a66e2fb213add4f2a3e3b5c2f` |
| [Interleaved packages](phase-0.15-node-four-paired-macos-arm64.json.gz) | `145a20de13b3b617293d8a0c80a8b5eb905db67ab6f5d7d5f27b8bcb7d912147` |
| [ARM64 SIMD experiment](phase-0.15-node-four-simd-macos-arm64.json.gz) | `43ef06cdf48dcac3408e714debdc6e1a54b95e0cb4c871bcd12bd3b5c5a761ad` |
| [Distinct strings repeat](phase-0.15-node-four-unicode-repeat-macos-arm64.json.gz) | `3016f2a7ee9a85b4a8b0349ddac65fef16a01fc4a480b71b0d36da5fdab6fb29` |

## Dense short-string counting

The dense counting loop reduced trusted validation time by **17.0%** on 100K records with two empty strings per row. The median fell from 0.656 to 0.545 ms in seven interleaved rounds with 50 warmups. With one empty field per row, the median fell 7.1%. The new build was faster in every round on both inputs. In the main comparison, trusted Licanius had the lowest median on all ten matched Unicode cases.

When two consecutive short-string rows fail after the detail cap fills, the [trusted scanner](../phases/0.15.md#trusted-record-access) switches to a count-only loop at the second row. It checks all keys, types and payload shares before counting anything. Empty strings count immediately. Nonempty strings still get a Unicode check. An irregular or over-limit row goes to the checked reader in full. Summaries and default validation keep the checked route.

### Matched Unicode with 50 warmups

Each cell shows milliseconds per 100K prepared records through report extraction. We took the median of five fresh process medians with 50 warmups and 15 measured calls per process. Parentheses show the process range for trusted Licanius and Typia. Default and Trusted are the two Licanius access modes. The [prior comparison](#adaptive-unicode-and-nested-diagnostics) used ten warmups. We reran both builds with 50 warmups in the separate controls below.

The three peers used the [same Unicode predicate](https://github.com/eddiethedean/licanius/blob/6286cf46176dcab30dd6dd64238f4d779b32b5c5/benchmarks/cross_language/unicode.ts) as an Ajv custom format, a Typia tag and a Zod refinement. All five routes required nonempty, well-formed strings. The matched workers ran the additional probes after timing.

| 100K records | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Short strings, valid | 82.256 | 0.765 (0.743–0.815) | 3.100 | 0.939 (0.902–0.956) | 7.594 |
| Short strings, sparse | 82.468 | 0.775 (0.756–0.798) | 3.348 | 1.100 (1.094–1.124) | 8.160 |
| Short strings, dense | 78.530 | 0.537 (0.532–0.558) | 3.708 | 7.493 (7.408–7.607) | 111.978 |
| Distinct strings, valid | 81.073 | 0.933 (0.857–0.967) | 3.790 | 1.160 (1.122–1.260) | 7.602 |
| Distinct strings, sparse | 81.009 | 0.933 (0.887–0.978) | 3.826 | 1.361 (1.289–1.505) | 7.903 |
| Multilingual, valid | 85.371 | 1.665 (1.650–1.687) | 6.133 | 2.304 (2.221–2.358) | 9.606 |
| Multilingual, sparse | 86.667 | 1.782 (1.734–1.841) | 6.221 | 2.489 (2.391–2.535) | 10.087 |
| Nested objects, valid | 109.003 | 0.960 (0.941–0.994) | 4.786 | 1.182 (1.171–1.190) | 10.379 |
| Nested objects, sparse | 109.003 | 1.120 (1.091–1.134) | 4.939 | 1.424 (1.395–1.437) | 10.763 |
| Unpaired surrogates, sparse | 81.472 | 1.187 (1.157–1.255) | 4.025 | 2.093 (2.048–2.118) | 9.494 |

### Original peer rules with 50 warmups

All nine shared fixtures used identical input bytes across the two configurations. The peers checked nonempty length without the additional Unicode predicate. Licanius kept its well-formedness check. The unpaired-surrogate workload ran only in the matched suite.

| 100K records | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Short strings, valid | 83.861 | 0.763 (0.724–0.787) | 2.648 | 0.629 (0.620–0.633) | 5.152 |
| Short strings, sparse | 83.480 | 0.802 (0.780–0.827) | 2.857 | 0.810 (0.804–0.815) | 5.955 |
| Short strings, dense | 79.149 | 0.560 (0.540–0.580) | 3.696 | 7.380 (7.360–7.406) | 110.583 |
| Distinct strings, valid | 80.688 | 0.883 (0.858–0.981) | 2.940 | 0.644 (0.629–0.652) | 5.033 |
| Distinct strings, sparse | 81.237 | 0.979 (0.912–1.012) | 3.046 | 0.832 (0.799–0.856) | 5.417 |
| Multilingual, valid | 86.955 | 1.652 (1.637–1.681) | 4.229 | 0.632 (0.631–0.666) | 5.225 |
| Multilingual, sparse | 87.322 | 1.793 (1.733–1.912) | 4.255 | 0.811 (0.801–0.827) | 5.829 |
| Nested objects, valid | 108.828 | 0.984 (0.969–1.009) | 4.598 | 1.052 (1.014–1.073) | 9.159 |
| Nested objects, sparse | 109.200 | 1.117 (1.104–1.128) | 4.625 | 1.254 (1.247–1.281) | 9.642 |

Under the original rules, trusted Licanius had the lowest median on dense short strings and both nested cases. Sparse short strings were close at 0.802 ms for Licanius and 0.810 ms for Typia, with overlapping process ranges. Typia led on valid short strings, both distinct-string cases and both multilingual cases.

### Testing the 16-row initial pass

We interleaved seven rounds of trusted validation using 50 warmups and 15 timed calls per fresh process. Previous and Dense loop are the installed packages at `a9a35ef7` and `6286cf46`. The two experimental columns used copies of the new package with one change each. Dense split ran the first 16 rows of the count-only loop separately. General split did this for the general scanner used by nested and multilingual inputs. Both resumed within JavaScript. Dashes mark combinations outside the comparison.

| 100K records | Previous | Dense loop | Dense split | General split |
|---|---:|---:|---:|---:|
| Short strings, valid | 0.747 (0.735–0.787) | 0.765 (0.741–0.769) | — | — |
| Short strings, sparse | 0.779 (0.765–0.822) | 0.777 (0.754–0.851) | — | — |
| Short strings, dense | 0.656 (0.611–0.663) | 0.545 (0.539–0.562) | 0.558 (0.536–0.621) | — |
| Distinct strings, valid | 0.911 (0.884–1.003) | 0.933 (0.860–0.958) | — | — |
| Distinct strings, sparse | 0.960 (0.909–1.088) | 0.940 (0.914–0.986) | — | — |
| Multilingual, valid | 1.663 (1.652–1.690) | 1.677 (1.646–1.728) | — | 1.655 (1.624–1.734) |
| Multilingual, sparse | 1.819 (1.764–1.826) | 1.787 (1.754–1.902) | — | 1.789 (1.738–1.873) |
| Nested objects, valid | 0.961 (0.935–1.008) | 0.966 (0.940–1.017) | — | 0.964 (0.935–0.981) |
| Nested objects, sparse | 1.116 (1.102–1.131) | 1.116 (1.108–1.156) | — | 1.112 (1.100–1.133) |
| One empty field | 0.736 (0.714–0.741) | 0.684 (0.668–0.688) | 0.685 (0.664–0.731) | — |
| One unpaired surrogate | 1.121 (1.112–1.171) | 1.091 (1.063–1.111) | 1.089 (1.066–1.142) | — |
| 16 failures, 48 valid | 0.890 (0.880–0.906) | 0.900 (0.871–0.916) | 0.890 (0.858–0.933) | — |

The one-empty and one-malformed controls inject one failure per row. The bursts case alternates 16 rows with one empty field and 48 valid rows, for 25,008 findings. The main dense fixture has two empty fields per row and 200,000 findings. All sparse fixtures have 101 failing rows and 202 findings.

The 16-row variants remain experimental. In three separate V8 traces per case, the installed dense loop left optimized code 28–36 times during warmup and the general scanner on valid nested input did so 31–39 times. Splitting the first 16 rows eliminated these events in the observed functions. No version showed a bailout in those functions during the following 15 calls. The traces ran separately from timing.

After 50 warmups, splitting the dense loop took 0.558 ms versus 0.545 ms without the split. The general split took 0.964 ms on valid nested records versus 0.966 ms without it. The process ranges overlapped. Neither change showed a consistent benefit across its controls.

Compared with the previous package, the new build took 2.7% less time on one malformed field per row and 1.2% more on bursts. The medians for valid short and distinct strings each increased 2.4% with overlapping ranges. These valid inputs never enter the dense loop. Changes use unrounded group medians.

### Verification and memory for dense counting

The independent oracle checked validity, exact counts and the first 100 ordered details in 3,750 matched calls, 3,375 original-rule calls and 3,360 additional controls. Peer adapters normalize paths and map injected failures to common codes. Zod constructs parsed output. Input parsing, schema compilation and warmup preceded timing. The main comparisons used seed 20261223 and one benchmark process at a time.

Both Licanius modes reserved 4,417,696 managed bytes at cap 100. The table gives median input-ready RSS after warmup and median sampled peak RSS in MiB for the matched dense and sparse cases. Process RSS includes prepared input, VM overhead and possibly post-timing probes. Sampling at a target interval of 1 ms may miss short peaks.

| 100K records | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Short strings, sparse | 141.5 → 141.8 | 81.5 → 81.7 | 94.3 → 94.3 | 93.6 → 93.8 | 119.6 → 141.9 |
| Short strings, dense | 132.5 → 133.2 | 70.5 → 71.0 | 85.8 → 88.6 | 85.0 → 86.3 | 224.5 → 225.0 |
| Distinct strings, sparse | 140.1 → 141.3 | 79.0 → 79.3 | 93.4 → 94.2 | 92.7 → 93.6 | 117.1 → 119.1 |
| Multilingual, sparse | 144.2 → 144.5 | 96.1 → 97.4 | 97.7 → 114.0 | 96.9 → 97.1 | 122.6 → 157.2 |
| Nested objects, sparse | 145.8 → 146.2 | 86.1 → 86.9 | 97.8 → 114.2 | 97.5 → 97.8 | 125.4 → 160.5 |
| Unpaired surrogates, sparse | 136.9 → 137.3 | 85.1 → 85.2 | 91.7 → 92.0 | 88.5 → 88.8 | 113.9 → 115.3 |

These are local synthetic results on an Apple M4 Pro Mac mini with 24 GiB RAM, macOS 26.7.3, Node 26.7.0, Rust 1.96.0, Ajv 8.20.0, Typia 12.2.1 and Zod 4.6.7. The installed release-profile tarball from `6286cf46176dcab30dd6dd64238f4d779b32b5c5` had SHA-256 `873bb8eceba353e7be5dca28da5ec31089f263099550861359a404b369d9bc2d`. The native binary matched the previous package. The [reproduction commands](../../benchmarks/README.md#phase-015-node-records-and-json) set `--long-warmup --warmups 50`. The two main archives contain commands, settings, versions, hashes, timings and reports. The controls archive includes the driver, the experimental diffs, fixture hashes, raw runs and V8 trace excerpts.

| Run | Compressed SHA-256 |
|---|---|
| [Matched Unicode](phase-0.15-node-dense-unicode-macos-arm64.json.gz) | `bdea06d4616a0d3033a7c5e9b1425910110992f4955e1c5f8d816c4238d41c9c` |
| [Original peer rules](phase-0.15-node-dense-original-macos-arm64.json.gz) | `d8a0ebd6fbc650eda9b2b0ec7e17221f90c5775a2222eec92685d01aaaff8478` |
| [Installed builds and 16-row variants](phase-0.15-node-dense-controls-macos-arm64.json.gz) | `0b9e565c6bda0614b96c45138265251be51f1fe3120877dbf2ffd08a43d3d24f` |

## Adaptive Unicode and nested diagnostics

With matched Unicode checks, trusted Licanius took **1.655 ms for valid multilingual records, 1.782 ms for sparse multilingual records and 1.122 ms for sparse nested objects** per 100K rows. Those medians fell 21.2%, 20.0% and 19.8% from the prior package. Sparse unpaired surrogates took 1.234 ms, down 35.0%. Trusted Licanius had the lowest median on all ten matched cases in this local run.

For flat schemas the [trusted scanner](../phases/0.15.md#trusted-record-access) checks up to eight UTF-16 code units inline. It verifies possible surrogate pairs and delegates longer inputs to Node. The existing four-unit prefix scanner still handles the short and distinct-string controls. The multilingual case mixes variable-length names, emoji and city names across the cutoff.

For nested objects without lists, JavaScript sends Rust up to 128 failing scalar values with their row and declaration positions. Rust resolves the paths, applies the compiled rules and reuses descriptions for repeated paths and codes. A row that requires fallback loses all its provisional findings before replay. We measured both changes in one installed build.

### Matched Unicode checks for the adaptive scanner

All engines required nonempty, well-formed strings. Ajv used a custom format, Typia used a tag and Zod used a refinement with the [same predicate](https://github.com/eddiethedean/licanius/blob/be1ec8226fd96f643f3f03afd701d697641484af/benchmarks/cross_language/unicode.ts). Each worker ran the [additional Unicode probes after timing](#effect-of-probe-order).

Times are milliseconds per 100K prepared records through report extraction. Each cell shows the median of five process medians, with ten warmups and fifteen timed calls per process. Parentheses show the range of process medians for trusted Licanius and Typia. Default and Trusted refer to checked and trusted Licanius access. The prior trusted column uses the [installed package at `5b325319`](#compact-string-diagnostics) with the corresponding Unicode configuration.

| 100K records | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Short strings, valid | 0.761 | 81.425 | 0.743 (0.723–0.769) | 3.093 | 0.998 (0.933–1.045) | 7.603 |
| Short strings, sparse | 0.784 | 81.364 | 0.783 (0.761–0.832) | 3.287 | 1.136 (1.114–1.248) | 8.066 |
| Short strings, dense | 0.635 | 78.818 | 0.716 (0.618–0.720) | 3.597 | 7.429 (7.406–7.479) | 110.364 |
| Unique strings, valid | 0.892 | 80.823 | 0.896 (0.857–0.931) | 3.651 | 1.257 (1.204–1.490) | 7.596 |
| Unique strings, sparse | 0.916 | 79.719 | 0.944 (0.914–0.967) | 3.949 | 1.450 (1.359–1.518) | 7.916 |
| Multilingual, valid | 2.100 | 85.364 | 1.655 (1.633–1.729) | 5.981 | 2.326 (2.246–2.332) | 9.650 |
| Multilingual, sparse | 2.227 | 84.334 | 1.782 (1.751–1.847) | 6.048 | 2.434 (2.380–2.513) | 9.994 |
| Nested objects, valid | 1.025 | 108.873 | 1.075 (0.946–1.177) | 4.792 | 1.296 (1.246–1.311) | 10.210 |
| Nested objects, sparse | 1.399 | 106.945 | 1.122 (1.102–1.165) | 4.924 | 1.410 (1.404–1.458) | 10.600 |
| Surrogates, sparse | 1.900 | 81.981 | 1.234 (1.143–1.250) | 3.990 | 2.049 (1.969–2.108) | 9.576 |

### Original peer rules for the adaptive scanner

Ajv, Typia and Zod required nonempty text without the extra Unicode predicate. Licanius still checked well-formedness. These nine shared cases used byte-identical inputs in both configurations. The unpaired-surrogate case only ran with matched checks.

| 100K records | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Short strings, valid | 0.757 | 82.714 | 0.746 (0.739–0.762) | 2.717 | 0.682 (0.675–0.696) | 5.184 |
| Short strings, sparse | 0.773 | 82.899 | 0.794 (0.774–0.817) | 2.789 | 0.844 (0.840–0.847) | 5.911 |
| Short strings, dense | 0.649 | 78.930 | 0.649 (0.620–0.730) | 3.628 | 7.373 (7.370–7.417) | 110.391 |
| Unique strings, valid | 0.956 | 81.255 | 0.935 (0.888–0.984) | 2.953 | 0.713 (0.671–0.897) | 5.051 |
| Unique strings, sparse | 0.944 | 81.627 | 0.919 (0.894–0.943) | 2.926 | 0.833 (0.807–0.860) | 5.479 |
| Multilingual, valid | 2.199 | 86.303 | 1.667 (1.614–1.717) | 4.139 | 0.646 (0.636–0.712) | 5.243 |
| Multilingual, sparse | 2.269 | 86.415 | 1.811 (1.728–1.817) | 4.231 | 0.838 (0.803–0.859) | 5.780 |
| Nested objects, valid | 1.005 | 108.511 | 1.007 (0.939–1.132) | 4.674 | 1.136 (1.071–1.169) | 9.177 |
| Nested objects, sparse | 1.413 | 108.692 | 1.130 (1.096–1.151) | 4.738 | 1.285 (1.276–1.300) | 9.568 |

With the original peer rules, the trusted sparse nested median fell from 1.413 to 1.130 ms. Typia took 1.285 ms. Trusted Licanius also had the lower median for valid nested objects and for sparse and dense short strings. Typia led on valid short strings, both distinct-string cases and both multilingual cases. The peers skipped well-formedness checks in this configuration. Licanius ran the same checks in both suites.

### Repeat measurements

We reran the dense short-string case with matched Unicode checks to investigate the increased time. We also repeated the two sparse cases below under the original peer rules. The reruns used the same artifact, fixture hashes, engines, cap, warmups and process count. The tables show these repeats separately from the main comparison.

| 100K records | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Short strings, dense | 0.635 | 79.351 | 0.720 (0.663–0.721) | 3.625 | 7.476 (7.411–7.523) | 113.616 |

The dense matched median rose 12.8% in the main run and 13.4% in the repeat compared with 0.635 ms previously. With the original peer settings, both builds measured 0.649 ms. Licanius performs the same validation in both configurations. After two consecutive failures in counting mode, the short-string scanner delegates to the general loop. This case therefore exercises that loop on nearly every row. The runs do not isolate a cause for the difference.

| 100K records | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Short strings, sparse | 0.773 | 83.351 | 0.771 (0.755–0.794) | 2.814 | 0.818 (0.802–0.843) | 5.938 |
| Nested objects, sparse | 1.413 | 109.824 | 1.112 (1.100–1.138) | 4.616 | 1.252 (1.235–1.290) | 9.602 |

Under the original rules, trusted Licanius again had the lower median on both sparse cases. The nested repeat took 1.112 ms versus Typia’s 1.252 ms. On valid nested input, the main matched median rose 5.0% from the prior package with overlapping process ranges. Its original-rule median changed by 0.2%.

### Adaptive scanner verification and memory

We repeated the [same fixtures](#inputs-and-verification) with seed 20261223 and a detail cap of 100. The sparse inputs had 101 failing rows and 202 findings. Every timed call included report extraction. Parsing, schema compilation and warmup preceded timing. Zod also constructed parsed output. The peer adapters normalized paths and assigned the rule codes for the injected failures. The oracle checked validity, exact counts and the ordered prefix for all 3,750 matched calls and 3,375 calls under the original rules, plus 1,125 repeat calls.

In a separate untimed check on the same nested sparse input, the previous installed build needed 101 scanner calls and 50 full row snapshots. The new build used two calls and zero snapshots. The first call returned 128 findings and the second counted the remaining 74. The report retained the first 100 as two internal templates and 800 bytes of references. The public report matched checked access exactly, including the paths `customer.id` and `customer.name`.

Both Licanius modes reserved 4,417,696 managed bytes at cap 100. The bounded triples fit in the existing record staging allowance and the row references use the per-issue reservation. The table shows median process RSS after warmup and median sampled peak RSS in MiB for matched sparse cases. Process RSS includes prepared input, VM overhead and potentially the final probes. Sampling at a target interval of 1 ms can miss short peaks.

| 100K records | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Short strings, sparse | 108.8 → 141.8 | 81.3 → 81.4 | 94.3 → 94.3 | 93.9 → 94.1 | 114.5 → 116.5 |
| Unique strings, sparse | 107.2 → 140.9 | 77.5 → 78.1 | 93.3 → 120.7 | 92.5 → 119.7 | 97.4 → 114.9 |
| Multilingual, sparse | 111.5 → 144.4 | 93.0 → 93.6 | 97.8 → 97.8 | 96.2 → 96.4 | 117.6 → 119.6 |
| Nested objects, sparse | 112.8 → 145.9 | 84.8 → 84.9 | 97.8 → 97.8 | 97.1 → 97.3 | 119.2 → 121.7 |
| Surrogates, sparse | 104.1 → 137.1 | 81.5 → 82.8 | 91.7 → 91.9 | 89.1 → 89.3 | 94.2 → 111.9 |

These are local synthetic measurements on an Apple M4 Pro Mac mini with 24 GiB RAM, macOS 26.7.3, Node 26.7.0, Rust 1.96.0, Ajv 8.20.0, Typia 12.2.1 and Zod 4.6.7. The installed release-profile tarball from `a9a35ef721ef64b05bc7445e1d9c226b1d39804b` had SHA-256 `d380590a99b38338ac8e3843d40c98569ba68a5ee7624c31603cb9e0ae074dcb`. The [reproduction commands](../../benchmarks/README.md#phase-015-node-records-and-json) use the same harness, peer lockfile and compiled TypeScript validators as the prior comparison. The machine ran on AC power with one benchmark process at a time. The archives contain commands, hashes, per-call timings, reports and memory samples.

| Run | Compressed SHA-256 |
|---|---|
| [Matched Unicode](phase-0.15-node-adaptive-unicode-macos-arm64.json.gz) | `97f9d61d75666aa84f475c792aa34779ced6af8a180db95b4f4c0567d04439ae` |
| [Original peer rules](phase-0.15-node-adaptive-original-macos-arm64.json.gz) | `bee134baab218fc3a904ef913b4331585806fb2abba33d9fc66b75dcdf581488` |
| [Matched dense repeat](phase-0.15-node-adaptive-unicode-repeat-macos-arm64.json.gz) | `45cf06583213485e2f06544de0efaec96b081137674c99264cec7f7a79c5de6f` |
| [Original sparse repeat](phase-0.15-node-adaptive-original-repeat-macos-arm64.json.gz) | `2f72970e70a3dd452e59aab4fb42a7f5caa8d80c90392e76e4aabbcc04d25005` |

## Compact string diagnostics

With matched Unicode checks, trusted Licanius validated **100K short-string records in 0.761 ms for valid input and 0.784 ms with sparse errors**. Compared with the previous package, those medians fell 7.2% and 9.4%, respectively. Typia took 0.999 and 1.108 ms. The process ranges did not overlap on either fixture.

For flat records with up to eight required strings constrained only by `minLength(1)`, the [trusted scanner](../phases/0.15.md#trusted-record-access) checks up to 1,024 rows at a time. Generated code checks each field when a row needs a closer look. Rust orders and caps the findings before sharing repeated field and error descriptions. JavaScript expands them into separate immutable issues with BigInt row numbers. The measurements cover all three changes together.

### Matched Unicode checks for compact diagnostics

All engines required nonempty, well-formed strings. Ajv used a custom format, Typia used a tag and Zod used a refinement with the [same predicate](https://github.com/eddiethedean/licanius/blob/5b325319c4b01705d073809e07f9cc0066891401/benchmarks/cross_language/unicode.ts). The [earlier experiment](#effect-of-probe-order) showed that presenting other inputs before warmup could change the ranking. We kept those probes after timing in each matched worker.

Times are milliseconds per 100K prepared records through report extraction. Each cell shows the median of five process medians, with ten warmups and fifteen timed calls per process. Parentheses show the range of process medians for trusted Licanius and Typia. Default and Trusted refer to checked and trusted Licanius access. The prior trusted column uses the [installed package at `be1ec822`](#batched-sparse-diagnostics) with the corresponding Unicode configuration.

| 100K records | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Short strings, valid | 0.820 | 79.774 | 0.761 (0.727–0.774) | 3.073 | 0.999 (0.992–1.041) | 7.601 |
| Short strings, sparse | 0.865 | 80.529 | 0.784 (0.768–0.792) | 3.337 | 1.108 (1.090–1.171) | 7.993 |
| Short strings, dense | 0.732 | 76.624 | 0.635 (0.622–0.673) | 3.604 | 7.445 (7.421–7.503) | 110.526 |
| Unique strings, valid | 1.004 | 78.538 | 0.892 (0.850–0.953) | 3.702 | 1.376 (1.299–1.411) | 7.636 |
| Unique strings, sparse | 1.048 | 78.217 | 0.916 (0.895–0.991) | 4.000 | 1.431 (1.340–1.531) | 7.881 |
| Multilingual, valid | 2.136 | 84.441 | 2.100 (2.042–2.151) | 5.869 | 2.275 (2.211–2.322) | 9.568 |
| Multilingual, sparse | 2.360 | 84.917 | 2.227 (2.201–2.231) | 6.083 | 2.463 (2.361–2.523) | 10.057 |
| Nested control, valid | 1.033 | 106.279 | 1.025 (0.949–1.044) | 4.962 | 1.242 (1.200–1.286) | 10.392 |
| Nested control, sparse | 1.399 | 106.736 | 1.399 (1.393–1.410) | 4.811 | 1.422 (1.376–1.432) | 10.623 |
| Surrogates, sparse | 1.975 | 80.640 | 1.900 (1.872–1.922) | 3.989 | 2.088 (2.063–2.095) | 9.500 |

### Original peer rules for compact diagnostics

Ajv, Typia and Zod required nonempty text without the extra Unicode predicate. Licanius still checked well-formedness. These nine shared cases used byte-identical inputs in both configurations. The unpaired-surrogate case only ran with matched checks.

| 100K records | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Short strings, valid | 0.805 | 82.637 | 0.757 (0.746–0.788) | 2.691 | 0.703 (0.662–0.713) | 5.170 |
| Short strings, sparse | 0.882 | 82.302 | 0.773 (0.754–0.794) | 2.812 | 0.822 (0.798–0.829) | 5.889 |
| Short strings, dense | 0.742 | 77.423 | 0.649 (0.623–0.724) | 3.631 | 7.378 (7.359–7.436) | 109.740 |
| Unique strings, valid | 0.907 | 80.003 | 0.956 (0.908–0.980) | 2.946 | 0.714 (0.674–0.931) | 5.047 |
| Unique strings, sparse | 1.039 | 79.978 | 0.944 (0.896–0.993) | 3.454 | 0.818 (0.803–0.838) | 5.452 |
| Multilingual, valid | 2.154 | 85.416 | 2.199 (2.162–2.283) | 4.219 | 0.707 (0.678–0.718) | 5.277 |
| Multilingual, sparse | 2.353 | 85.055 | 2.269 (2.244–2.381) | 4.373 | 0.829 (0.819–0.850) | 5.808 |
| Nested control, valid | 1.006 | 108.659 | 1.005 (0.995–1.156) | 4.719 | 1.164 (1.037–1.183) | 9.217 |
| Nested control, sparse | 1.407 | 108.104 | 1.413 (1.387–1.422) | 4.925 | 1.298 (1.258–1.329) | 9.529 |

With the peers’ original rules, trusted validation time fell from 0.882 to 0.773 ms for sparse short strings and from 0.805 to 0.757 ms for valid input. These reductions of 12.3% and 5.9% use unrounded medians. Typia led on valid short strings and on both distinct-string workloads. For valid distinct strings, the trusted median rose 5.3% from 0.907 to 0.956 ms. Licanius always checked Unicode, so small differences in its times across configurations reflect separate runs.

### Repeated short strings under the original rules

The prototype had close results on sparse errors, so we ran the original valid and sparse cases twice more with the same tarball, cases, cap and timing protocol. The repeats used 50 fresh processes each across both cases and all five engines. The oracle checked 1,500 additional timed calls.

| 100K records | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Short strings, valid | 0.805 | 82.392 | 0.742 (0.720–0.755) | 2.744 | 0.720 (0.630–0.738) | 5.198 |
| Short strings, sparse | 0.882 | 82.893 | 0.793 (0.762–0.828) | 2.826 | 0.806 (0.795–0.835) | 5.943 |

The second repeat used the same settings.

| 100K records | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Short strings, valid | 0.805 | 82.394 | 0.776 (0.741–0.787) | 2.685 | 0.701 (0.684–0.720) | 5.186 |
| Short strings, sparse | 0.882 | 82.356 | 0.779 (0.770–0.819) | 2.807 | 0.829 (0.802–0.850) | 5.929 |

Trusted Licanius had the lower sparse median in all three runs. The first and second repeats measured 0.793 and 0.779 ms for Licanius, compared with 0.806 and 0.829 ms for Typia. Their process ranges overlapped in both repeats. Typia retained the lower valid median in all three runs. These findings apply to the repeated short strings on this host.

### Distinct valid strings with matched Unicode checks

Typia’s median on this control rose from 1.237 to 1.376 ms in the main comparison, an 11.3% increase. We repeated this case with all five engines, the same fixture and the same longer warmup. All 375 additional timed calls matched the oracle.

| 100K records | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Unique strings, valid | 1.004 | 81.074 | 0.883 (0.882–0.885) | 3.575 | 1.231 (1.153–1.498) | 7.667 |

The higher time for Typia did not recur. Its repeat median was 1.231 ms. Trusted Licanius took 0.883 ms.

### Distinct sparse strings under the original rules

Ajv’s median for this case rose from 3.017 to 3.454 ms, up 14.5%. We repeated the same case for all engines. All 375 additional timed calls matched the oracle.

| 100K records | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Unique strings, sparse | 1.039 | 81.182 | 0.980 (0.924–1.678) | 2.978 | 0.824 (0.814–0.852) | 5.533 |

The higher time for Ajv did not recur. Its repeat median was 2.978 ms. Trusted Licanius took 0.980 ms and Typia took 0.824 ms.

### Compact report verification and memory

We repeated the [same fixtures](#inputs-and-verification) with seed 20261223 and a detail cap of 100. The sparse inputs had 101 failing rows and 202 findings. Every timed call included report extraction. Parsing, schema compilation and warmup preceded timing. Zod also constructed parsed output. The peer adapters normalized paths and assigned the rule codes for the injected failures. The oracle checked validity, exact counts and the ordered prefix for all 3,750 matched calls and 3,375 calls under the original rules.

In a separate untimed check on the 100K sparse fixture, Rust sent two field descriptions and 100 pairs of row and template indices (800 bytes). The public report contained 202 findings and the first 100 details in order. A separate eight-field test expanded all 16 field and code combinations into 4,080 individual frozen issues with distinct paths.

Both Licanius modes reserved 4,417,696 managed bytes at cap 100. The input buffer holds up to 64 failing rows in 512 bytes. Each retained compact finding uses two UInt32 words in the existing diagnostic staging allowance. Returned JavaScript objects are separate from managed workspace. The table shows median process RSS after warmup and median sampled peak RSS in MiB for matched sparse cases. Process RSS includes prepared input, VM overhead and potentially the final probes. Sampling at a target interval of 1 ms can miss short peaks.

| 100K records | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Short strings, sparse | 108.7 → 141.5 | 81.2 → 81.3 | 94.4 → 94.4 | 94.0 → 94.1 | 114.8 → 116.8 |
| Unique strings, sparse | 107.2 → 141.0 | 77.4 → 77.9 | 93.3 → 120.6 | 92.3 → 119.5 | 97.4 → 114.7 |
| Multilingual, sparse | 111.5 → 144.4 | 84.7 → 85.3 | 97.7 → 97.7 | 96.5 → 96.7 | 117.8 → 119.9 |
| Nested control, sparse | 112.9 → 146.0 | 85.3 → 87.5 | 97.8 → 97.9 | 97.1 → 97.3 | 119.2 → 121.6 |
| Surrogates, sparse | 104.0 → 137.0 | 77.0 → 78.3 | 91.7 → 91.9 | 88.6 → 88.7 | 94.1 → 111.9 |

These are local synthetic measurements on an Apple M4 Pro Mac mini with 24 GiB RAM, macOS 26.7.3, Node 26.7.0, Rust 1.96.0, Ajv 8.20.0, Typia 12.2.1 and Zod 4.6.7. The installed release-profile tarball from `5b325319c4b01705d073809e07f9cc0066891401` had SHA-256 `b5d8611d4593c464c1a27ece3ba073b68ec8fd5df2f902804571f0a3a232c680`. The [reproduction commands](../../benchmarks/README.md#phase-015-node-records-and-json) use the same harness, peer lockfile and compiled TypeScript validators as the prior comparison. The archives contain commands, hashes, per-call timings, reports and memory samples.

| Run | Compressed SHA-256 |
|---|---|
| [Matched Unicode](phase-0.15-node-compact-unicode-macos-arm64.json.gz) | `9caa41c038df80bca18016640932137de84f6a78b1b75a166348389f0d98f63d` |
| [Original peer rules](phase-0.15-node-compact-original-macos-arm64.json.gz) | `a93c9f3dccb67ae8d28eb2de4c5c61407590a955df660cbdfd3fbd38132b3409` |
| [Original rules, repeat 1](phase-0.15-node-compact-original-repeat1-macos-arm64.json.gz) | `880e37598c9a77fa9611d99c861b541591f415b974dfcd35b53c3f0cb6df385d` |
| [Original rules, repeat 2](phase-0.15-node-compact-original-repeat2-macos-arm64.json.gz) | `cffea5618b6441ddcccff9b52a84ee0c3033f6555dbf9839abe7b605eb23ae73` |
| [Matched Unicode, distinct valid strings repeat](phase-0.15-node-compact-unicode-unique-macos-arm64.json.gz) | `93711c128809ec17d2f57e055f9ab5098501bfba3d6de941cc69cbb12dd6a22c` |
| [Original rules, distinct sparse strings repeat](phase-0.15-node-compact-original-unique-macos-arm64.json.gz) | `2c61dc7437dc1001309d3efed61887d970c739c6ba36738724c06e72ae9c9f1b` |

## Batched sparse diagnostics

This earlier comparison used the installed package at `be1ec822`.

With matched Unicode checks, trusted Licanius took **0.865 ms for 100K short-string records with sparse errors**, down 15.7% from 1.027 ms. Valid input was nearly unchanged at 0.820 ms. Typia took 1.156 ms for sparse input and 0.997 ms for valid input. The ranges of process medians for the two validators did not overlap on either fixture. On the unpaired-surrogate fixture the ranges overlapped.

The [trusted scanner](../phases/0.15.md#trusted-record-access) checks for possible surrogates within each row. It sends Rust up to 64 failing rows at once using row numbers and field masks for empty strings and unpaired surrogates. Rust produces ordered details. Once the detail cap is full, the scanner can count isolated failures and resume at the next row. Long strings and irregular rows retain the existing fallback. The two optimizations were measured together.

### Matched Unicode checks for sparse diagnostics

All engines required nonempty, well-formed strings. Ajv used a custom format, Typia used a tag and Zod used a refinement with the [same predicate](https://github.com/eddiethedean/licanius/blob/be1ec8226fd96f643f3f03afd701d697641484af/benchmarks/cross_language/unicode.ts). The [earlier experiment](#effect-of-probe-order) showed that presenting other inputs before warmup could change the ranking. We kept those probes after timing in each matched worker.

Times are milliseconds per 100K prepared records through report extraction. Each cell shows the median of five process medians, with ten warmups and fifteen timed calls per process. Parentheses show the range of process medians for trusted Licanius and Typia. Default and Trusted refer to checked and trusted Licanius access. The prior trusted column uses the [installed package at `505e474c`](#short-string-batches) with the corresponding Unicode configuration.

| 100K records | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Short strings, valid | 0.821 | 80.757 | 0.820 (0.730–0.837) | 3.103 | 0.997 (0.917–1.026) | 7.631 |
| Short strings, sparse | 1.027 | 81.137 | 0.865 (0.848–0.880) | 3.251 | 1.156 (1.103–1.171) | 8.042 |
| Short strings, dense | 0.780 | 76.362 | 0.732 (0.726–0.823) | 3.599 | 7.442 (7.399–7.509) | 111.648 |
| Unique strings, valid | 0.988 | 79.542 | 1.004 (0.932–1.034) | 3.742 | 1.237 (1.173–1.389) | 7.597 |
| Unique strings, sparse | 1.222 | 79.804 | 1.048 (1.015–1.089) | 3.896 | 1.323 (1.284–1.424) | 7.863 |
| Multilingual, valid | 2.201 | 85.319 | 2.136 (2.106–2.140) | 5.939 | 2.241 (2.219–2.349) | 9.812 |
| Multilingual, sparse | 2.385 | 85.011 | 2.360 (2.342–2.453) | 6.116 | 2.464 (2.312–2.505) | 10.028 |
| Nested control, valid | 1.037 | 107.011 | 1.033 (0.941–1.124) | 4.773 | 1.237 (1.165–1.251) | 10.225 |
| Nested control, sparse | 1.408 | 108.430 | 1.399 (1.370–1.404) | 4.877 | 1.458 (1.433–1.488) | 10.637 |
| Surrogates, sparse | 2.119 | 80.343 | 1.975 (1.945–2.012) | 4.162 | 2.066 (1.972–2.085) | 9.437 |

### Original peer rules for sparse diagnostics

Ajv, Typia and Zod required nonempty text without the extra Unicode predicate. Licanius still checked well-formedness. These nine shared cases used byte-identical inputs in both configurations. The unpaired-surrogate case only ran with matched checks.

| 100K records | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Short strings, valid | 0.845 | 82.015 | 0.805 (0.741–0.866) | 2.743 | 0.700 (0.652–0.724) | 5.214 |
| Short strings, sparse | 1.041 | 82.588 | 0.882 (0.871–0.917) | 2.837 | 0.821 (0.806–0.859) | 5.921 |
| Short strings, dense | 0.776 | 79.068 | 0.742 (0.717–0.846) | 3.617 | 7.360 (7.349–7.376) | 110.788 |
| Unique strings, valid | 1.015 | 80.946 | 0.907 (0.858–1.080) | 3.030 | 0.660 (0.638–0.915) | 5.065 |
| Unique strings, sparse | 1.231 | 81.215 | 1.039 (0.987–1.114) | 3.017 | 0.826 (0.806–0.852) | 5.527 |
| Multilingual, valid | 2.183 | 85.302 | 2.154 (2.139–2.305) | 4.247 | 0.658 (0.628–0.699) | 5.308 |
| Multilingual, sparse | 2.430 | 87.855 | 2.353 (2.338–2.430) | 4.323 | 0.841 (0.823–0.860) | 5.788 |
| Nested control, valid | 1.007 | 108.732 | 1.006 (0.939–1.174) | 4.757 | 1.131 (1.062–1.183) | 9.177 |
| Nested control, sparse | 1.406 | 109.301 | 1.407 (1.376–1.424) | 4.776 | 1.290 (1.272–1.317) | 9.521 |

With the original peer rules, the trusted short-string median fell from 1.041 to 0.882 ms for sparse input and from 0.845 to 0.805 ms for valid input. These are reductions of 15.3% and 4.8% using unrounded times. Typia still led at 0.821 and 0.700 ms, respectively. Licanius performed the same Unicode validation in both configurations. The timings reflect separate process runs.

### Verification and memory

We repeated the [same fixtures](#inputs-and-verification) with seed 20261223 and a detail cap of 100. The sparse inputs had 101 failing rows and 202 findings. Every timed call included report extraction. Parsing, schema compilation and warmup preceded timing. Zod also constructed parsed output. The peer adapters normalized paths and assigned the rule codes for the injected failures. The oracle checked validity, exact counts and the ordered prefix for all 3,750 matched calls and 3,375 calls under the original rules.

An untimed check counted calls to the JavaScript scanner on the 100K sparse short-string fixture at cap 100. The previous package made 102 callbacks and the new package made two. The first batch contained 64 failing rows and the second call counted the remaining 74 findings. Both packages reported 202 findings and retained 100 details.

Both Licanius modes reserved 4,417,696 managed bytes at cap 100. The 512-byte diagnostic buffer fits in the existing record staging allowance. The table shows median process RSS after warmup and median sampled peak RSS in MiB for matched sparse cases. Process RSS includes prepared input, VM overhead and potentially the final probes. Sampling at a target interval of 1 ms can miss short peaks.

| 100K records | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Short strings, sparse | 108.6 → 141.6 | 81.2 → 81.3 | 94.3 → 94.3 | 93.9 → 94.1 | 114.5 → 116.6 |
| Unique strings, sparse | 107.2 → 140.9 | 77.7 → 78.6 | 93.4 → 120.7 | 92.2 → 119.4 | 97.3 → 114.9 |
| Multilingual, sparse | 111.5 → 144.3 | 84.7 → 85.8 | 97.7 → 97.7 | 96.3 → 96.5 | 117.6 → 119.6 |
| Nested control, sparse | 112.9 → 146.0 | 85.2 → 87.5 | 97.8 → 97.9 | 97.3 → 97.5 | 119.1 → 121.6 |
| Surrogates, sparse | 104.1 → 137.1 | 77.2 → 80.6 | 91.6 → 91.9 | 89.2 → 89.4 | 94.1 → 111.8 |

These are local synthetic measurements on an Apple M4 Pro Mac mini with 24 GiB RAM, macOS 26.7.3, Node 26.7.0, Rust 1.96.0, Ajv 8.20.0, Typia 12.2.1 and Zod 4.6.7. The installed release-profile tarball from `be1ec8226fd96f643f3f03afd701d697641484af` had SHA-256 `df403af3e37f0c9fe56910dfa39eaf5e564c954732c9ba6da9d72c7156cdbf20`. The [reproduction commands](../../benchmarks/README.md#phase-015-node-records-and-json) use the same harness, peer lockfile and compiled TypeScript validators as the prior comparison. The archives contain commands, hashes, per-call timings, reports and memory samples.

| Run | Compressed SHA-256 |
|---|---|
| [Matched Unicode](phase-0.15-node-sparse-unicode-macos-arm64.json.gz) | `a27d796d5c4847c07c508cf63c100a23104ae165b5ef58f27196b007de7d14ce` |
| [Original peer rules](phase-0.15-node-sparse-original-macos-arm64.json.gz) | `e5bef399960769ecc015bc9ed3414a05140ade290e47295c0b72f1c466414c54` |

## Short string batches

This earlier comparison used the installed package at `505e474c`.

With all engines checking for well-formed Unicode, trusted Licanius validated **100K short-string records in 0.821 ms on valid input and 1.027 ms with sparse errors**. Typia took 1.007 and 1.154 ms. Their process ranges did not overlap on these two fixtures. Both measured about 2.119 ms on the sparse unpaired-surrogate fixture. Typia led on valid and sparse strings with its original nonempty check. The sparse result also depended on [when we ran the Unicode probes](#effect-of-probe-order).

The [trusted scanner](../phases/0.15.md#trusted-record-access) checks up to 256 records together for flat schemas with one to eight required strings constrained only by `minLength(1)`. It verifies field counts, types and lengths before accepting a block. For strings of one to four UTF-16 code units it combines the code units to rule out surrogates. If a block might contain one, the existing trusted scanner rechecks the unverified values. The optimization does not cache input strings.

### Matched Unicode checks

All four libraries required nonempty, well-formed strings. Ajv used a custom format, Typia used a tag and Zod used a refinement. They shared [one well-formedness predicate](https://github.com/eddiethedean/licanius/blob/505e474c477b89f4e2dca5a3187df0f7705a5d95/benchmarks/cross_language/unicode.ts). Licanius checks well-formedness in both modes. After timing and before returning results, each Unicode worker tested valid pairs, isolated high and low surrogates, empty strings and longer inputs. Other library semantics can differ.

Default and Trusted refer to Licanius with checked access and with `{ trusted: true }`, respectively. Each time is the median of five process medians in milliseconds. Each fresh process performed ten warmups and fifteen timed calls. Parentheses show the range of process medians for trusted Licanius and Typia.

| 100K records | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Short strings, valid | 82.172 | 0.821 (0.767–0.853) | 3.070 | 1.007 (0.962–1.032) | 7.614 |
| Short strings, sparse | 83.469 | 1.027 (1.006–1.041) | 3.443 | 1.154 (1.088–1.209) | 8.215 |
| Short strings, dense | 78.399 | 0.780 (0.769–0.807) | 3.624 | 7.460 (7.421–7.480) | 113.614 |
| Unique strings, valid | 80.430 | 0.988 (0.956–1.137) | 3.542 | 1.306 (1.194–1.420) | 7.676 |
| Unique strings, sparse | 81.032 | 1.222 (1.190–1.299) | 4.040 | 1.414 (1.369–1.473) | 8.025 |
| Multilingual, valid | 85.993 | 2.201 (2.149–2.215) | 6.223 | 2.380 (2.290–2.435) | 9.695 |
| Multilingual, sparse | 87.441 | 2.385 (2.383–2.426) | 6.234 | 2.496 (2.488–2.687) | 10.199 |
| Nested control, valid | 108.825 | 1.037 (0.938–1.118) | 4.840 | 1.248 (1.170–1.284) | 10.451 |
| Nested control, sparse | 108.446 | 1.408 (1.395–1.443) | 4.979 | 1.471 (1.433–1.488) | 10.851 |
| Surrogates, sparse | 81.391 | 2.119 (2.095–2.141) | 4.033 | 2.119 (2.061–2.168) | 9.615 |

### Original peer rules

These runs used the same nine shared fixture files and timing settings. Ajv, Typia and Zod checked nonempty strings without the extra Unicode predicate. Licanius retained its Unicode checks. The malformed fixture is excluded here.

| 100K records | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Short strings, valid | 82.582 | 0.845 (0.835–0.861) | 2.720 | 0.715 (0.685–0.756) | 5.211 |
| Short strings, sparse | 83.004 | 1.041 (1.022–1.055) | 2.808 | 0.845 (0.824–0.867) | 5.962 |
| Short strings, dense | 78.690 | 0.776 (0.762–0.807) | 3.645 | 7.394 (7.245–7.450) | 110.826 |
| Unique strings, valid | 81.108 | 1.015 (0.990–1.110) | 2.881 | 0.701 (0.651–0.905) | 5.037 |
| Unique strings, sparse | 80.907 | 1.231 (1.193–1.296) | 3.207 | 0.824 (0.800–0.833) | 5.496 |
| Multilingual, valid | 87.290 | 2.183 (2.141–2.240) | 4.113 | 0.706 (0.695–0.732) | 5.303 |
| Multilingual, sparse | 86.314 | 2.430 (2.385–2.448) | 4.289 | 0.831 (0.828–0.871) | 5.871 |
| Nested control, valid | 109.150 | 1.007 (0.963–1.131) | 4.690 | 1.164 (1.133–1.196) | 9.219 |
| Nested control, sparse | 108.595 | 1.406 (1.387–1.641) | 4.739 | 1.291 (1.282–1.514) | 9.630 |

The [previous package](#longer-warmup) took 0.941 ms for valid short strings and 1.088 ms for sparse errors with the same fixtures, cap and longer warmup. With batching, the corresponding trusted medians were 0.845 and 1.041 ms, down 10.1% and 4.3% using unrounded times. These measurements come from separate runs on one host. Only the original peer rules are comparable to that earlier table.

### Effect of probe order

We also ran both suites with the [first version of the driver](https://github.com/eddiethedean/licanius/tree/505e474c477b89f4e2dca5a3187df0f7705a5d95/benchmarks/cross_language). In that version, only the matched Unicode workers ran synthetic probes before warmup. This exposed the compiled validators to additional input shapes, including malformed strings, even when the timed fixture had only short valid text. Here are the results with probes **before warmup**.

| 100K records | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Short strings, valid | 82.913 | 2.320 (2.274–2.473) | 7.876 | 3.114 (3.077–4.580) | 11.242 |
| Short strings, sparse | 82.477 | 3.216 (3.201–3.246) | 7.821 | 3.158 (3.042–3.221) | 11.209 |

The relative order on sparse strings changed between runs. The [revised driver](https://github.com/eddiethedean/licanius/tree/a337ff2229a5266ff9b7faa6e3c54a248eed9ed8/benchmarks/cross_language) warms up only on the measured fixture and still requires every probe to pass on the same validator. The package, fixtures, peer versions and generated TypeScript validators were unchanged. We report the two runs separately because the results depend on which inputs the validators have already seen.

### Inputs and verification

- **Short strings** used repeated Latin and East Asian text. **Unique strings** used distinct four-character base-36 values in each field. **Multilingual** rows mixed names with row numbers, non-Latin scripts, emoji and longer cities.
- **Nested control** rows used a positive UInt32 identifier and a nonempty customer name. These exercise the existing scanner for nested objects. **Surrogates** rows used a valid pair in the city on good rows and two unpaired surrogates in separate fields on bad rows.
- All fixtures used 100K prepared JavaScript objects. Sparse cases had 101 failing records with two findings each. Dense inputs had 200,000 findings. Timed calls included report extraction. Zod also constructed its parsed output. Parsing and compilation were outside the timer. Peer adapters normalized failed paths and mapped them to the injected rule codes.

All 3,750 calls with matched Unicode checks and 3,375 calls with the original peer rules matched the independent oracle for validity, counts and the first 100 ordered findings. The earlier pair of runs produced the same reports on another 7,125 calls. Both Licanius modes reserved 4,417,696 managed bytes per call. Below are median RSS after warmup and median sampled peak RSS in MiB for the matched sparse cases. Process memory includes prepared objects and VM allocations. The external sampler targeted 1 ms and can miss short peaks. Its peak can include the post-timing probes.

| 100K records | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Short strings, sparse | 108.7 → 141.6 | 83.3 → 83.8 | 94.4 → 94.4 | 94.0 → 94.2 | 114.6 → 116.6 |
| Unique strings, sparse | 107.3 → 141.0 | 80.5 → 82.0 | 93.3 → 120.6 | 92.4 → 119.8 | 97.4 → 114.7 |
| Multilingual, sparse | 111.7 → 144.5 | 84.3 → 85.7 | 97.7 → 97.7 | 96.6 → 96.8 | 117.6 → 119.6 |
| Nested control, sparse | 112.9 → 145.9 | 85.3 → 87.4 | 97.8 → 97.8 | 97.1 → 97.2 | 119.4 → 121.8 |
| Surrogates, sparse | 104.0 → 137.0 | 78.7 → 80.6 | 91.4 → 91.6 | 88.5 → 88.7 | 94.1 → 111.8 |

This local synthetic comparison ran on one Apple M4 Pro Mac mini with 24 GiB RAM, macOS 26.7.3, Node 26.7.0, Rust 1.96.0, Ajv 8.20.0, Typia 12.2.1 and Zod 4.6.7. The [driver](../../benchmarks/README.md#phase-015-node-records-and-json) shuffled jobs with seed 20261223. The installed release-profile package from `505e474c477b89f4e2dca5a3187df0f7705a5d95` had SHA-256 `97a10f5840312e467fa4cef4c0c1e995babc5bc9b289f21108253b70c03bb5f2`. The archives contain commands, fixture and harness hashes, timings, reports and memory samples.

| Run | Compressed SHA-256 |
|---|---|
| [Matched Unicode](phase-0.15-node-short-unicode-post-macos-arm64.json.gz) | `9f94b38d2729afee2b85248052fd8d28da60fd42c50bbd130d5c3dd83887db5d` |
| [Original rules](phase-0.15-node-short-original-post-macos-arm64.json.gz) | `aadee490d90a41a1e23f23e5db4d88449c1503dc69988e477c2c544b103e20f3` |
| [Earlier run with probes before warmup](phase-0.15-node-short-unicode-macos-arm64.json.gz) | `d00de1e825c32cbb5e9cc8d425d686ab615f6f7db52c19d23ef9e585b86d7b31` |
| [Earlier control with original rules](phase-0.15-node-short-original-macos-arm64.json.gz) | `8a8ab22dc0afeb731f227e5aad6eaa5a23055bb0b5cf61abb177e05ba66763cd` |

## Fixed schemas with strings and nested objects

This earlier comparison used the installed package at `5bfae7f5`.

For 100K valid nested objects, trusted validation fell from **1.271 to 1.145 ms**. Typia took 1.200 ms. For 100K valid strings, trusted validation fell from 1.025 to 0.957 ms and Typia took 0.713 ms. Across the standard comparison, trusted Licanius had the lowest median in 18 of 21 cases. Typia led on valid and sparse strings and narrowly on valid numeric rows.

The [trusted scanner](../phases/0.15.md#trusted-record-access) precomputes member and key sizes for schemas containing text and no lists. It uses a combined test for possible UTF-16 surrogates, checks for a second key in single-field objects and specializes UInt32 checks. We measured these changes together. Orders contain a list, so they use the existing scanner.

### Standard comparison

Times are milliseconds from prepared objects through report extraction. Each cell is the median of three process medians, with two warmups and five timed calls per process. Parentheses show the range of process medians for trusted Licanius and Typia. The prior trusted column uses the [earlier package](#trusted-record-key-and-string-optimizations) at `3ce77fdf`. All 21 fixture hashes, the peer lockfile and generated Typia code matched the previous run.

| Workload | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Strings, 100K valid | 1.025 | 83.162 | 0.957 (0.916–1.396) | 3.603 | 0.713 (0.710–0.719) | 5.255 |
| Strings, 100K sparse | 1.293 | 81.697 | 1.555 (1.238–1.555) | 3.862 | 1.198 (1.193–1.208) | 6.343 |
| Strings, 100K dense | 0.875 | 78.759 | 0.847 (0.844–0.890) | 4.167 | 7.322 (7.309–7.339) | 111.011 |
| Nested object, 100K valid | 1.271 | 107.530 | 1.145 (1.134–1.163) | 4.608 | 1.200 (1.170–1.211) | 9.210 |
| Nested object, 100K sparse | 1.502 | 109.238 | 1.464 (1.444–1.483) | 4.831 | 1.640 (1.536–1.666) | 9.957 |
| Nested object, 100K dense | 1.134 | 106.028 | 1.182 (1.160–1.218) | 5.691 | 19.929 (19.783–20.524) | 122.766 |

### Longer warmup

We repeated the valid and sparse cases using `--long-warmup` with five fresh processes, ten warmups and fifteen timed calls per process. Compare columns within this table. The process and call counts also changed, so differences between the two tables cannot be attributed to warmup alone.

| Workload | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Strings, 100K valid | 82.970 | 0.941 (0.899–0.951) | 2.759 | 0.696 (0.681–0.708) | 5.182 |
| Strings, 100K sparse | 82.367 | 1.088 (1.068–1.187) | 2.802 | 0.835 (0.830–0.846) | 5.938 |
| Nested object, 100K valid | 108.702 | 1.042 (1.026–1.122) | 4.635 | 1.127 (1.090–1.166) | 9.217 |
| Nested object, 100K sparse | 109.479 | 1.404 (1.393–1.412) | 4.669 | 1.278 (1.247–1.325) | 9.585 |

Trusted Licanius had the lowest median on valid nested objects under both protocols, with overlapping process ranges after the longer warmup. Typia led on both string workloads and sparse nested objects after the longer warmup.

### Sparse string repeat

The standard trusted median for sparse strings rose from 1.293 to 1.555 ms, a 20.3% increase. Two of three processes had medians above 1.55 ms. The [phase regression policy](../phases/0.15.md#performance-and-resource-evidence) triggered a separate repeat with the same package, fixture, cap and standard process settings.

| Workload | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Strings, 100K sparse repeat | 83.116 | 1.196 | 3.926 | 1.236 | 6.275 |

The repeat yielded trusted process medians of 1.1945–1.2215 ms. The regression did not reproduce. The relative ranking changed across runs, so this comparison does not establish a consistent advantage on sparse strings.

### Control workloads

These cases used the standard protocol. They test the other schemas and the existing scanner for orders with two line items.

| Workload | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| BigInt, 100K valid | 1.119 | 75.194 | 1.116 (1.063–1.119) | 2.883 | 1.144 (1.076–1.202) | 7.622 |
| BigInt, 100K sparse | 1.329 | 74.667 | 1.343 (1.334–1.366) | 2.941 | 1.347 (1.318–1.350) | 8.196 |
| BigInt, 100K dense | 1.107 | 74.856 | 1.065 (1.053–1.075) | 4.407 | 7.421 (7.338–7.489) | 117.296 |
| Array, 100K valid | 0.933 | 99.766 | 0.929 (0.921–0.933) | 1.784 | 0.965 (0.949–0.984) | 15.522 |
| Array, 100K sparse | 0.964 | 98.668 | 0.938 (0.928–0.939) | 2.099 | 1.121 (1.099–1.249) | 16.868 |
| Array, 100K dense | 0.886 | 102.704 | 0.939 (0.919–0.976) | 4.734 | 24.341 (23.759–24.466) | 139.386 |
| Order, 100K valid | 2.910 | 287.660 | 2.951 (2.862–3.109) | 13.358 | 3.091 (3.059–4.765) | 27.559 |
| Order, 100K sparse | 3.229 | 285.099 | 3.280 (3.079–3.364) | 12.932 | 3.674 (3.665–3.745) | 28.035 |
| Order, 100K dense | 3.163 | 289.874 | 3.105 (3.079–3.265) | 14.345 | 24.267 (23.970–24.374) | 157.776 |
| Numeric control, 100K valid | 0.790 | 14.138 | 0.782 (0.779–0.783) | 3.222 | 0.777 (0.765–0.789) | 8.019 |
| Numeric control, 100K sparse | 1.049 | 14.209 | 1.024 (1.017–1.034) | 3.759 | 1.608 (1.588–1.620) | 8.784 |
| Numeric control, 100K dense | 0.943 | 17.097 | 0.976 (0.880–0.979) | 5.098 | 8.186 (8.142–8.286) | 115.067 |
| Order, 1M valid | 29.375 | 2848.928 | 28.555 (27.075–30.550) | 128.233 | 32.239 (29.046–32.308) | 274.349 |
| Order, 1M sparse | 30.076 | 2840.578 | 28.576 (27.545–28.720) | 124.463 | 36.441 (35.571–36.631) | 282.363 |
| Numeric control, 1M sparse | 6.191 | 136.524 | 6.364 (6.224–6.406) | 36.388 | 13.874 (13.602–14.121) | 88.186 |

Aside from sparse strings, the largest increase in a trusted median was 6.0% for dense arrays. The largest increase for default access was 2.7% for valid strings. No other case crossed the 10% threshold. Some process ranges overlap, including those for 100K valid numeric rows and 1M valid orders.

### Resource and correctness checks

Both Licanius modes reserved 4,417,696 managed bytes for the extended workloads and 4,548,768 for numeric controls at cap 100. The table shows standard-run median process RSS after warmup and median sampled peak RSS in MiB. Process memory includes inputs and runtime allocations. Sampling targeted 1 ms intervals and can miss brief peaks.

| Workload | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Strings, 100K sparse | 92.3 → 108.8 | 82.2 → 82.4 | 92.9 → 123.8 | 91.1 → 92.4 | 113.7 → 114.0 |
| BigInt, 100K sparse | 118.2 → 118.2 | 97.6 → 97.7 | 119.1 → 120.2 | 112.6 → 118.7 | 123.1 → 123.2 |
| Nested object, 100K sparse | 112.7 → 112.9 | 85.1 → 85.2 | 97.5 → 97.5 | 95.1 → 96.4 | 117.3 → 118.2 |
| Array, 100K sparse | 108.0 → 109.5 | 79.0 → 79.7 | 101.2 → 109.4 | 99.6 → 107.9 | 114.6 → 137.9 |
| Order, 100K sparse | 187.8 → 187.9 | 140.7 → 152.8 | 189.2 → 193.3 | 185.7 → 234.7 | 197.3 → 197.9 |
| Numeric control, 100K sparse | 89.5 → 106.2 | 76.6 → 77.3 | 91.8 → 91.8 | 89.1 → 123.2 | 112.0 → 112.3 |
| Order, 1M sparse | 784.6 → 839.3 | 745.9 → 747.2 | 789.8 → 790.0 | 786.6 → 786.8 | 796.7 → 803.1 |
| Numeric control, 1M sparse | 267.2 → 300.1 | 234.4 → 235.1 | 243.8 → 244.1 | 238.3 → 238.6 | 257.0 → 278.7 |

All 1,575 standard calls, 1,500 calls with longer warmup and 75 repeat calls matched the independent oracle for validity, exact counts and the first 100 ordered findings. See [fixtures and comparison limits](#workloads-and-limits) for the injected failures and peer code normalization. Text workloads use nonempty checks on short, well-formed BMP strings. They do not measure isolated surrogates or arbitrary Unicode rules. BigInt preparation, parsing and validator compilation took place before measurement.

This synthetic comparison used one Apple M4 Pro Mac mini with 24 GiB RAM, macOS 26.7.3, Node 26.7.0, Rust 1.96.0, Ajv 8.20.0, Typia 12.2.1 and Zod 4.6.7. Job order used seed 20261223. The [driver](../../benchmarks/README.md#phase-015-node-records-and-json) used the installed release-profile package from `5bfae7f5497922841fd31ed498fde25f7d67ea6c` with tarball SHA-256 `c11831a63cac5614aba5cc9b995d887c8d7c4a7d0711101dd72f5dedaeb65dde`.

The archives include commands, fixture identities, timings, reports and sampled RSS.

| Run | Compressed SHA-256 |
|---|---|
| [Standard](phase-0.15-node-fixed-macos-arm64.json.gz) | `e4fc2d91b266fea0a59386e181e96317d8d7edaaf0a21ea633eff85b3f6b7d88` |
| [Longer warmup](phase-0.15-node-fixed-warm-macos-arm64.json.gz) | `d8a339184e4af9657b73e8a41c34a651aceb92aa58eee1ec800764659848999a` |
| [Sparse string repeat](phase-0.15-node-fixed-repeat-macos-arm64.json.gz) | `e7a723c91b52d5afc7d083891b84cb0e931de46c822c2401b3e1f7d92529ab5b` |

## Trusted record key and string optimizations

This earlier run measured the scanner at `3ce77fdf`.

On one million prepared orders, trusted Licanius took **29.38 ms for valid rows** and **30.08 ms for sparse failures**. Typia took 32.03 ms and 35.64 ms respectively. The three process medians for Licanius were all below Typia's on both workloads. For sparse orders, the prior trusted scanner took 92.50 ms on the same input.

Trusted Licanius had the lowest median on 18 of 21 workloads. Typia led on valid and sparse strings and valid nested objects. Some differences at 100K rows are small. For sparse BigInts, sparse arrays and valid numeric rows, the process ranges overlap.

The [trusted scanner](../phases/0.15.md#trusted-record-access) counts enumerable keys and reads each required field. A missing field sends the row to the checked reader, even when an extra key preserves the count. The scanner checks for inherited names at each call. It also checks short strings for surrogate code units before using the built-in Unicode validator. These changes were measured together. Default access still checks descriptors.

### Prepared records to report

Times are milliseconds. Parentheses show the range of the three process medians for trusted Licanius and Typia. The prior trusted column comes from [the earlier installed package](#extended-trusted-records) at `db57396c`. The harness and all 20 shared fixtures have identical hashes across runs. The 1M valid orders case is new.

| Workload | Prior trusted | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Order, 1M valid | — | 2864.64 | 29.38 (27.67–30.89) | 127.40 | 32.03 (32.03–32.23) | 275.14 |
| Order, 1M sparse | 92.50 | 2866.14 | 30.08 (28.23–32.10) | 123.96 | 35.64 (35.58–36.12) | 279.10 |
| Numeric control, 1M sparse | 10.27 | 137.32 | 6.19 (6.18–6.23) | 37.18 | 13.84 (13.78–13.85) | 88.21 |
| Strings, 100K valid | 2.45 | 80.97 | 1.03 (1.01–1.03) | 3.56 | 0.72 (0.70–0.73) | 5.20 |
| Strings, 100K sparse | 2.70 | 82.97 | 1.29 (1.27–1.31) | 3.80 | 1.20 (1.16–1.25) | 6.16 |
| Strings, 100K dense | 2.82 | 77.63 | 0.88 (0.84–0.88) | 4.16 | 7.32 (7.32–7.33) | 110.86 |
| BigInt, 100K valid | 1.24 | 74.29 | 1.12 (1.05–1.13) | 2.82 | 1.17 (1.15–1.20) | 7.59 |
| BigInt, 100K sparse | 1.73 | 74.06 | 1.33 (1.30–1.35) | 3.00 | 1.35 (1.31–1.44) | 8.03 |
| BigInt, 100K dense | 1.65 | 78.18 | 1.11 (1.06–1.11) | 4.48 | 7.36 (7.31–7.40) | 115.59 |
| Nested object, 100K valid | 2.03 | 108.18 | 1.27 (1.25–1.89) | 4.48 | 1.20 (1.19–1.21) | 9.14 |
| Nested object, 100K sparse | 2.53 | 107.49 | 1.50 (1.49–1.51) | 4.82 | 1.57 (1.56–1.68) | 9.95 |
| Nested object, 100K dense | 2.36 | 105.21 | 1.13 (1.13–1.15) | 5.96 | 20.36 (20.09–20.56) | 125.29 |
| Array, 100K valid | 1.21 | 99.94 | 0.93 (0.92–0.93) | 1.81 | 0.96 (0.96–1.06) | 15.68 |
| Array, 100K sparse | 1.39 | 98.50 | 0.96 (0.93–1.19) | 2.10 | 1.11 (1.11–1.15) | 16.89 |
| Array, 100K dense | 1.32 | 102.62 | 0.89 (0.88–0.93) | 4.74 | 24.39 (23.97–25.30) | 136.83 |
| Order, 100K valid | 9.14 | 285.54 | 2.91 (2.75–2.98) | 12.69 | 3.20 (3.17–3.33) | 27.84 |
| Order, 100K sparse | 9.59 | 286.54 | 3.23 (3.09–3.30) | 12.46 | 3.68 (3.66–3.77) | 27.95 |
| Order, 100K dense | 9.25 | 293.92 | 3.16 (3.16–3.24) | 14.25 | 24.64 (24.30–24.85) | 157.80 |
| Numeric control, 100K valid | 1.12 | 13.88 | 0.79 (0.76–0.79) | 3.23 | 0.81 (0.77–1.33) | 7.82 |
| Numeric control, 100K sparse | 1.26 | 14.22 | 1.05 (1.01–1.09) | 3.84 | 1.60 (1.53–1.63) | 8.84 |
| Numeric control, 100K dense | 1.69 | 16.94 | 0.94 (0.92–0.95) | 5.13 | 8.21 (8.16–8.26) | 115.35 |

Trusted medians fell on every shared fixture. The largest increase in default median time was 2.8% on dense BigInts. No matched control exceeded the phase's 10% regression threshold.

### Measurement details

All 1,575 timed calls matched the independent oracle for validity, exact count and the first 100 findings in order. The [workload definitions](#workloads-and-limits) describe the injected failures, peer path normalization and rule differences. Each mixed order has a BigInt ID, a nested customer and two items. All engines received prepared BigInts. Ajv used a custom range keyword. The string fixtures cover nonempty text in the Basic Multilingual Plane. Timings exclude parsing, schema compilation and warmup.

This local synthetic comparison used one Apple M4 Pro Mac mini with 24 GiB RAM, macOS 26.7.3, Node 26.7.0, Rust 1.96.0, Ajv 8.20.0, Typia 12.2.1 and Zod 4.6.7. Each combination used three fresh processes with two warmups and five timed calls per process. The run used seed 20261223 to shuffle jobs. Each cell reports the median of process medians.

Both Licanius modes reserved 4,417,696 managed bytes per call on the five extended schemas and 4,548,768 on the numeric control. Managed capacity stayed constant at cap 100 from 100K to 1M orders. The table shows median process RSS after warmup and median sampled peak RSS in MiB. These figures include the input and VM. The external sampler targets 1 ms and can miss short peaks.

| Workload | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Strings, 100K sparse | 92.4 → 108.8 | 81.9 → 82.0 | 93.0 → 124.0 | 91.2 → 92.5 | 113.7 → 114.2 |
| BigInt, 100K sparse | 118.3 → 118.3 | 97.6 → 97.7 | 119.1 → 120.2 | 112.6 → 118.8 | 123.1 → 123.2 |
| Nested object, 100K sparse | 112.5 → 112.8 | 84.6 → 84.8 | 97.5 → 97.5 | 95.1 → 96.6 | 117.5 → 118.4 |
| Array, 100K sparse | 107.9 → 109.5 | 78.9 → 79.7 | 101.3 → 109.6 | 99.8 → 108.2 | 114.7 → 138.1 |
| Order, 100K sparse | 187.8 → 187.8 | 140.7 → 152.8 | 189.2 → 193.3 | 185.8 → 230.0 | 197.4 → 198.0 |
| Numeric control, 100K sparse | 89.2 → 105.9 | 76.6 → 77.2 | 94.6 → 95.1 | 88.7 → 122.7 | 111.2 → 111.8 |
| Order, 1M valid | 786.9 → 787.1 | 775.9 → 776.0 | 786.5 → 787.3 | 786.4 → 786.5 | 792.0 → 792.1 |
| Order, 1M sparse | 787.1 → 787.3 | 777.0 → 777.0 | 789.9 → 790.1 | 787.0 → 787.2 | 796.7 → 803.1 |
| Numeric control, 1M sparse | 267.3 → 300.0 | 234.3 → 235.0 | 243.8 → 244.0 | 237.3 → 237.7 | 256.6 → 278.3 |

The [benchmark harness](../../benchmarks/README.md#phase-015-node-records-and-json) ran the installed release-profile tarball from `3ce77fdfd47dc21a359a5ed5e487f667266c5504` with SHA-256 `b96680e7913e5b9f9ac0f8cb3ef5a16bf114a01938279f1f1760930d5b4ac96f`. The [raw results](phase-0.15-node-tuned-macos-arm64.json.gz) include commands, fixture hashes, timings, reports and RSS. Compressed SHA-256 is `ee407821cb29ee0b7207653346eccf4beadb3088ce6d5e1b6c3035dfa84cbf2b`.

## Extended trusted records

This earlier run measured the first extended scanner at `db57396c`.

On one million prepared orders with sparse failures, [trusted access](../phases/0.15.md#trusted-record-access) took **92.50 ms**. Typia took 35.54 ms, Ajv 123.16 ms and Zod 279.08 ms. Each order combined a full-width BigInt ID, a nested customer and an array of two line items.

For all five new schemas at 100K rows, Typia had the lowest median on valid and sparse inputs. Trusted Licanius had the lowest median on dense failures. Once the first 100 findings are available, the trusted scanner can count the rest without constructing further diagnostics.

### Workloads and limits

All five new cases and the numeric control start with prepared JavaScript objects. Each invalid record produces two findings. Valid, sparse and dense cases at 100K rows have 0, 202 and 200,000 findings. The sparse 1M cases have 2,006 findings. The oracle checks validity, the exact count and the first 100 findings in order. For the five new cases, peer adapters normalize paths and assign the expected minimum violation code by field. This checks which fields failed and in what order. It does not compare native peer error codes. All 1,500 timed calls matched, including 300 calls on the original numeric control.

| Case | Input and rules | Injected failures |
|---|---|---|
| Strings | Two nonempty strings with Latin and East Asian characters | Both empty |
| BigInt | UInt64 ID at least `9007199254740993n` and positive Int64 cents | ID one below the bound and zero cents |
| Nested object | Customer with positive UInt32 ID and nonempty name | Zero and empty string |
| Array | Nonempty list of four positive UInt32 values | Zeros at indices 1 and 3 |
| Order | BigInt ID, customer name and two items with nonempty SKUs and positive UInt32 quantities | ID one below the bound and zero quantity on item 1 |
| Numeric control | Positive UInt32 ID, Float64 score from 0 to 100 and Boolean flag | Zero ID and out-of-bounds score |

All engines received the same prepared BigInts. The fixture serializes them as decimal strings for transport. Every engine converted them before timing and checked the ID minimum, its lower neighbor, a Number input and UInt64 boundaries. Ajv used a custom `bigintRange` keyword. Typia used explicit BigInt tag expressions to preserve the endpoints. Text workloads use nonempty checks on well-formed Basic Multilingual Plane input. Those cases do not establish equivalence on arbitrary Unicode or pattern rules.

### Extended validation times

Milliseconds from prepared records through report extraction, reported as the median of three process medians. The range shows the lowest and highest trusted process medians. Trusted access assumes stable plain data and may execute getters or proxy traps. The default checks property descriptors. Zod builds its normal parse output before the adapter extracts errors.

| Workload | Default | Trusted | Trusted range | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|
| Strings, 100K valid | 82.10 | 2.45 | 2.39–2.51 | 3.53 | 0.72 | 5.15 |
| Strings, 100K sparse | 81.27 | 2.70 | 2.68–2.72 | 3.83 | 1.21 | 6.12 |
| Strings, 100K dense | 76.57 | 2.82 | 2.33–4.20 | 4.19 | 7.34 | 108.37 |
| BigInt, 100K valid | 72.76 | 1.24 | 1.20–1.43 | 2.76 | 1.08 | 7.65 |
| BigInt, 100K sparse | 72.14 | 1.73 | 1.66–1.95 | 2.87 | 1.34 | 7.94 |
| BigInt, 100K dense | 76.06 | 1.65 | 1.57–2.27 | 4.55 | 7.31 | 114.02 |
| Nested object, 100K valid | 107.14 | 2.03 | 2.02–2.57 | 4.45 | 1.22 | 9.21 |
| Nested object, 100K sparse | 107.75 | 2.53 | 2.44–2.66 | 5.12 | 1.58 | 9.75 |
| Nested object, 100K dense | 104.99 | 2.36 | 2.17–2.39 | 5.93 | 19.86 | 121.51 |
| Array, 100K valid | 98.49 | 1.21 | 1.21–1.38 | 1.70 | 0.98 | 15.73 |
| Array, 100K sparse | 98.62 | 1.39 | 1.37–1.40 | 2.11 | 1.11 | 16.90 |
| Array, 100K dense | 103.11 | 1.32 | 1.29–1.36 | 4.72 | 24.36 | 136.19 |
| Order, 100K valid | 286.29 | 9.14 | 9.13–9.18 | 13.12 | 3.68 | 27.48 |
| Order, 100K sparse | 286.55 | 9.59 | 9.37–9.77 | 12.26 | 3.79 | 27.83 |
| Order, 100K dense | 287.98 | 9.25 | 9.09–9.26 | 14.05 | 23.95 | 156.83 |
| Order, 1M sparse | 2844.63 | 92.50 | 89.84–94.86 | 123.16 | 35.54 | 279.08 |
| Numeric control, 100K valid | 13.73 | 1.12 | 1.06–1.47 | 3.19 | 0.77 | 7.84 |
| Numeric control, 100K sparse | 14.20 | 1.26 | 1.18–1.77 | 3.77 | 1.63 | 8.79 |
| Numeric control, 100K dense | 16.88 | 1.69 | 1.19–1.80 | 5.04 | 8.19 | 115.26 |
| Numeric control, 1M sparse | 135.96 | 10.27 | 9.49–11.80 | 36.22 | 13.90 | 85.28 |

We repeated four numeric controls from the [previous run](#trusted-and-default-records) with identical fixtures. The largest increase in median time was 5.3% for trusted 1M sparse rows, from 9.75 to 10.27 ms. The largest increase for default access was 3.5% on dense rows. All eight comparisons stayed below the 10% regression threshold.

### Workspace and process memory

The extended workloads reserved 4,417,696 managed bytes per call in both Licanius modes. The numeric control reserved 4,548,768 bytes including its batch allowance. The two 1M cases used the same managed capacity as their 100K counterparts. Each pair below shows the median RSS after warmup and median sampled peak RSS in MiB. RSS includes prepared objects, retained input and VM allocations. External sampling targeted a 1 ms interval and may miss brief peaks.

| Sparse workload | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| Strings, 100K | 92.5 → 109.0 | 88.6 → 90.7 | 92.8 → 122.5 | 91.3 → 92.6 | 113.6 → 114.0 |
| BigInt, 100K | 118.4 → 118.4 | 106.7 → 116.9 | 119.0 → 120.1 | 112.7 → 118.9 | 123.1 → 123.1 |
| Nested object, 100K | 112.9 → 113.1 | 94.0 → 95.0 | 97.5 → 97.5 | 95.2 → 96.5 | 117.3 → 118.1 |
| Array, 100K | 108.0 → 109.3 | 90.3 → 104.5 | 101.6 → 109.5 | 99.6 → 108.1 | 114.7 → 137.9 |
| Order, 100K | 187.8 → 187.9 | 170.6 → 186.3 | 189.1 → 193.1 | 185.6 → 232.0 | 197.4 → 198.0 |
| Order, 1M | 787.2 → 787.4 | 787.2 → 787.5 | 789.8 → 790.0 | 787.8 → 787.9 | 796.5 → 802.9 |
| Numeric control, 100K | 89.2 → 106.2 | 88.0 → 91.5 | 92.6 → 92.6 | 89.0 → 122.3 | 110.8 → 111.1 |
| Numeric control, 1M | 267.1 → 300.0 | 236.6 → 236.9 | 243.6 → 243.9 | 237.5 → 237.9 | 256.8 → 278.5 |

### Extended run evidence

This synthetic comparison ran on one Apple M4 Pro Mac mini with 24 GiB RAM, macOS 26.7.3, Node 26.7.0, Rust 1.96.0, Ajv 8.20.0, Typia 12.2.1 and Zod 4.6.7. The harness used three fresh processes per combination, two warmups and five timed calls per process. Execution order used seed 20261223. The timings exclude validator compilation during setup or warmup.

The installed release-profile package from `db57396c74985d06658a86743f0ab4e590e32d89` had tarball SHA-256 `1e06b6b44aa678de99265de34095f9140b969ae9bb62a8cf081774b1ecd89397`. See the [setup instructions](../../benchmarks/README.md#phase-015-node-records-and-json) and [raw timings, outputs, fixture hashes and commands](phase-0.15-node-extended-macos-arm64.json.gz). The compressed SHA-256 is `9c14e26d47df9cb18d76df6e0a4cf550ae2442ef559b3f43a2256878f09de627`.

## Trusted and default records

This earlier run used the numeric-only scanner at `3c7ba3d1`.

On 5 million prepared rows with sparse failures, trusted validation took **45.44 ms** and Typia took **59.45 ms**. Typia had the lowest median on 100K valid and sparse rows. Trusted Licanius had the lowest median on 100K dense, 1M sparse and 5M sparse rows. The 1M result varied across processes. One trusted process had a median of 18.80 ms, above all three Typia process medians of 13.81–14.42 ms.

Use [trusted access](../phases/0.15.md#trusted-record-access) only for stable, plain data. It permits direct property reads, which may execute getters or proxy traps. The default checks descriptors. Both modes validate the same UInt32 ID, bounded Float64 score and Boolean flag. The inputs were decoded before timing and had keys in declaration order. These results apply to this flat schema. At this revision, nested records, BigInt and text still used the checked path.

### Time to report

Times are milliseconds, measured from prepared objects through report extraction. Each value is the median of three process medians. The range covers the three trusted process medians. Rows with dense failures have two findings per record. After the first 100 findings, the trusted loop counts additional scalar failures without constructing diagnostics.

| Rows | Findings | Default | Trusted | Trusted range | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|---:|---:|
| 100K valid | 0 | 13.80 | 1.07 | 0.99–1.08 | 3.16 | 0.79 | 7.72 |
| 100K sparse | 202 | 13.87 | 1.65 | 1.23–2.01 | 3.65 | 1.57 | 8.62 |
| 100K dense | 200,000 | 16.31 | 1.75 | 1.72–1.80 | 4.92 | 8.05 | 111.45 |
| 1M sparse | 2,006 | 133.91 | 9.75 | 9.71–18.80 | 37.72 | 13.97 | 84.99 |
| 5M sparse | 10,032 | 677.62 | 45.44 | 45.26–47.06 | 180.50 | 59.45 | 420.63 |

The checked medians were within 3.3% of the previous candidate across all five cases. Both Licanius modes reserved 4,548,768 managed bytes at cap 100 for every case, including fallback workspace. Each pair below shows median process RSS after warmup and median sampled peak RSS in MiB. The external sampler targets 1 ms and can miss short peaks. Process memory includes the prepared objects and runtime.

| Rows | Default | Trusted | Ajv | Typia | Zod |
|---|---:|---:|---:|---:|---:|
| 100K valid | 90.0 → 105.8 | 87.5 → 88.5 | 89.5 → 89.6 | 87.8 → 88.0 | 109.1 → 127.5 |
| 100K sparse | 88.8 → 105.7 | 88.3 → 91.2 | 93.5 → 93.5 | 88.7 → 124.1 | 112.0 → 112.2 |
| 100K dense | 89.7 → 105.5 | 86.9 → 89.4 | 89.9 → 133.4 | 89.5 → 134.7 | 238.9 → 239.8 |
| 1M sparse | 266.8 → 299.7 | 236.7 → 237.0 | 243.9 → 244.1 | 237.5 → 237.8 | 256.2 → 277.9 |
| 5M sparse | 1009.1 → 1009.4 | 1008.3 → 1008.6 | 1011.0 → 1011.2 | 1008.9 → 1009.5 | 1033.5 → 1092.1 |

### Trusted run evidence

All 375 timed calls matched the independent oracle for validity, exact counts and ordered findings at cap 100. This local synthetic run used one Apple M4 Pro Mac mini with 24 GiB RAM, macOS 26.7.3, Node 26.7.0, Rust 1.96.0, Ajv 8.20.0, Typia 12.2.1 and Zod 4.6.7. Fixture hashes, the peer lock and generated Typia validator matched the previous run. Each combination used three fresh processes in seeded order with two warmups and five timed calls each. The first trusted call compiles the scan during warmup.

The installed release-profile package from `3c7ba3d1b300c74629dd02702361f2c6e4b252fd` had tarball SHA-256 `8ac69c2e480a493beab1744eb66774f6670e6658e3c09987ab98a92e8be9172f`. Follow the [benchmark setup](../../benchmarks/README.md#phase-015-node-records-and-json) at that revision and pass `--records-only` and the five `--case` arguments from the [raw samples and command](phase-0.15-node-records-trusted-macos-arm64.json.gz). Compressed SHA-256 is `956eab89c2140321f33566ec400fb9b3bced7800971b7f12eb6cff3267b4b38e`.

## Earlier default records and JSON comparison

The following measurements cover the two earlier packages. Trusted mode applies only to JavaScript records.

On 1 million rows with sparse failures, the optimized Licanius package took **132.67 ms for prepared records** and **47.00 ms for UTF-8 JSON**. The previous package took 957.05 ms and 206.90 ms on the same inputs. Licanius had the lowest JSON latency in each measured case. Typia was fastest on prepared valid and sparse records. Ajv was fastest on dense records.

### End-to-end time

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

### Memory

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

### Reproduction and artifacts

This synthetic comparison ran on one Apple M4 Pro Mac mini with 24 GiB RAM, macOS 26.7.3, Node 26.7.0 and Rust 1.96.0. The locked peers were Ajv 8.20.0, Typia 12.2.1 and Zod 4.6.7. The default suite used the same fixtures, harness, lockfile, environment and settings as the baseline. Each combination used three fresh processes in seeded order with two warmups and five timed calls per process. The 5M extension ran separately with identical settings.

Follow the [benchmark setup](../../benchmarks/README.md#phase-015-node-records-and-json) at the source commit below. Run the default suite and repeat with `--case rows:5000000:sparse:100` and a separate output path. The compressed files include individual timings, verified outputs, RSS, commands, package versions and fixture digests.

- Optimized release-profile npm package from `6eab3003636c8f45dd46884fa55a76093f236e67` with SHA-256 `06b380f57a67c5b0c434bfc33f7b3f666ea9537ebf31fe031a27dcefcb6afd49`.
- Baseline release-profile npm package from `20b23dffe8a8de02c81666de9cd8acb211f48b84` with SHA-256 `ae2c6fd7b5f6e7ccb50b8b9d5cd9c6b32b5a91dc52b02f8bb363c60b69d622c5`.
- [Baseline samples](phase-0.15-node-records-macos-arm64.json.gz) with compressed SHA-256 `1f187561439f9fbc2633b07aa6f5bef58184f6b213086cef0d60108e77d1c84a`.
- [Optimized samples](phase-0.15-node-records-optimized-macos-arm64.json.gz) with compressed SHA-256 `8bfbfcbb686cdec1f44a70cccffb06b635fa70fef5cd80807a1f7f3c92957809`.
- [5M samples](phase-0.15-node-records-optimized-5m-macos-arm64.json.gz) with compressed SHA-256 `225b4c5f896ea006aa7bc69dab3fe202017b144a2f28fafbfd00ab18ad7e96b2`.
