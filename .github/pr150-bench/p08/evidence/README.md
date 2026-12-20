# Licanius 0.13.0 P08 evidence for PR #150

This evidence applies to the reviewed candidate `9147d39f67316d1a89201725ba66c1339511200c` and manifest SHA-256 `ba37b3e6c7b65d21f64da16e32ec15e5d84bbee7988c44969e6a15cb58bbf7a0`. Published 0.12.2 and all tested candidate wheels match their manifests. **13D remains open.** The existing accepted tradeoff in #154 applies to unchanged-record normalization. The nested-record validation regression is a separate workload. [Release approval](https://github.com/eddiethedean/licanius/pull/150#issuecomment-7877854496) · [Verified wheel bundle](https://github.com/eddiethedean/licanius/actions/runs/50548405594/artifacts/17334905043)

## Million-order benchmark

The benchmark checks one million orders with four products per order. In the sparse case every 4,096th order fails on its first product. Every sparse process reported 244 findings, first at row 4,095, with the correct ordered first 100. Valid, dense and flat counts and paths also matched the oracle. Every process checked cap zero and exact-fit and one-byte-short managed budgets. Each paired process measures three warm calls after the initial call. Each cell is the median change across paired process medians. Positive changes indicate slower calls. Bold marks a median above the 15% investigation threshold.

The macOS runs used a physical M4 Pro Mac mini running macOS 26.7.3. Linux ran on GitHub-hosted Ubuntu 24.04 x86-64 VMs. The repository has no self-hosted runners. Physical Linux evidence is still missing under the phase plan. CPython and dependency versions, host details and absolute timings are in the archive. [Full Linux run](https://github.com/eddiethedean/licanius/actions/runs/50563910161) · [P08 plan](https://github.com/eddiethedean/licanius/blob/9147d39f/docs/phases/0.13.md#p08--resource-and-performance-evidence)

| Workload | macOS 3.11 | Linux 3.13 job 1 | Linux 3.13 job 2 |
|---|---:|---:|---:|
| records · sparse | **+20.0%** | +1.3% | +1.2% |
| records · valid | **+17.7%** | +0.2% | +0.9% |
| records · dense | **+25.6%** | +2.2% | +1.6% |
| records · flat | -79.0% | -50.8% | -54.6% |
| json · sparse | +0.1% | +0.5% | +0.6% |
| json · valid | +0.1% | -0.0% | +0.4% |
| json · dense | +0.3% | +0.2% | +0.5% |
| json · flat | -19.6% | -32.7% | -32.1% |
| arrow · sparse | +5.4% | -1.8% | -0.6% |
| arrow · valid | +5.2% | -0.6% | -1.0% |
| arrow · dense | +5.7% | -3.5% | -2.6% |
| arrow · flat | -0.1% | -19.9% | +2.8% |

| Workload | macOS 3.11 repeat | macOS 3.12 | macOS 3.13 | Linux 3.11 job 1 | Linux 3.11 job 2 |
|---|---:|---:|---:|---:|---:|
| records · sparse | **+19.8%** | -6.1% | -1.2% | +2.3% | -1.6% |
| records · valid | **+19.8%** | +1.8% | -3.7% | +4.6% | -2.2% |
| records · dense | **+26.1%** | +4.5% | -0.3% | +2.6% | -2.3% |

On macOS CPython 3.11 the repeat crossed 15% in 7/7 sparse, 6/7 valid and 7/7 dense pairs. CPython 3.12 and 3.13 used the same published and candidate macOS wheels on the same machine. The slowdown reproduced only on the measured macOS ARM64 CPython 3.11 host. The Linux 3.11 comparison stayed within 15% on both virtual runners. The runtime mechanism remains unresolved. [Linux CPython 3.11 repeat](https://github.com/eddiethedean/licanius/actions/runs/50564783831)

The million-order records normalization rejected the default 256 MiB output ceiling and an exact budget minus one byte. It succeeded at the 1,252,000,064-byte output charge with 68,304 managed scratch bytes. Mutating a returned nested product did not affect another returned row or the source. The primary archive preserves source sizes and sampled RSS separately. Each Linux ownership job passed 198 tests and the macOS job passed 348. Each skipped three tests that require an environment without PyArrow.

## Instrumentation against the approved wheels

| Area | Evidence and status |
|---|---|
| Settings | Each adapter ran in a separate installation. Three constrained constructions, including one replacement, built one native plan and made three native calls, with both fields checked in each call. Unconstrained classes had no native plan. The custom check ran once per construction and never during reader reuse. All 12 dynamically created classes per adapter were collected. Raw results distinguish Python plan storage, instrumented native rule bytes, tracemalloc, RSS, fresh and repeated calls, replacement and open sessions. |
| Field diagnostics and public codes | At cap zero the field paths retained zero issue slots and made zero Python template lookups. At 100 and 100,000 retained repeated findings, one template lookup and one shared issue template sufficed across all three adapters. No rule descriptions were attached at any cap, including 16,000 findings across 8,000 distinct rules. The implementation emits generic lazy messages in these cases. The plan's shared-versus-generic comparison therefore remains open. The archive includes a fresh-process enum-versus-string component control and per-call native sample, Python retention and rendering measurements. |
| Native report packing | The data adapter returned tagged tuples containing issue tuples. The data report control compares the same captured payload through the tagged tuple and dictionary code paths, with native packing excluded from the timer. Arrow schema failures returned dictionaries with intermediate per-issue dictionaries at nonzero caps. This fails the metadata packing criterion. The metadata probes checked physical-type counts, retained prefix length, workspace and Python heap use at caps 0, 1, 100 and 100,000. |
| Embedded JSON | Exactly one decoder call per selected text payload in all four validated and normalized modes. The normalized output was independent of the source and of other rows. Python traced peak for the streaming validation case stayed near 15–20 kB from 100 to 10,000 rows, with 832 managed bytes. |
| Top-level JSON | Direct strict normalization made two native calls on the same payload. The diagnostic build logged two span replays per scan of the out-of-order object. A late alias conflict suppressed 200 provisional field failures per row while preserving the following sibling finding at every tested cap. The canonical alias route checked the input natively, decoded it in Python, and checked rewritten bytes natively. Its traced Python peak rose from 163,326 to 15,866,388 bytes between 100 and 10,000 rows on macOS. Linux repeated the growth from 155,973 to 15,146,201 bytes. Reported managed workspace stayed at 1,442,537 bytes. These results fail the single-traversal and no-replay criteria. |
| Workspace and ownership | Each JSON probe rejected a workspace one byte short and passed at the exact estimate. A separate diagnostic build logged independent sums of actual reserved vector capacities, reader storage and other fixed categories. All eight sums matched preflight and the final public report matched the last pass. This trace covers nested JSON. It leaves independent accounting for disjoint category peaks across Arrow batches open. Existing installed tests cover raw producer release, streams, offsets, slices, nulls, dictionaries and run-end layouts. |
| Other controls | Existing release evidence covers the 29-case Linux comparisons, aliases, mixed and unchanged records, valid and dense Arrow, and the 100K/1M/5M memory sweeps. The million-order worker also measures import, compilation and open-session latency. The probes did not exhaust the custom reader and projection timing cases. |

[Linux instrumentation log](https://github.com/eddiethedean/licanius/actions/runs/50564535861) · [Existing Linux evidence](https://github.com/eddiethedean/licanius/blob/9147d39f/docs/releases/0.13.0.md#unchanged-record-normalization)

## Reproduction and archive

The archive includes raw measurements, expected findings, wheel hashes, test outputs and scripts. These are synthetic fixtures generated by the scripts. No input dataset is included. The release performance measurements used verified, unmodified installed wheels. The separate native trace adds logging to the exact candidate source and is used for traversal and capacity counts only.

Extract `p08-raw.json.gz` with gzip. Each key under `files` is a relative filename, with text contents and its SHA-256. Run `sample-nested-orders.py --help` for the primary paired benchmark and `probes.py --help` for the installed-wheel instrumentation. The approved PR commit and distribution bundle remain the reference for release approval.
