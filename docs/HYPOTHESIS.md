# Hypothesis implementation plan for PR #150

The 0.13 reader property tests were introduced in [PR #150](https://github.com/eddiethedean/licanius/pull/150), starting at `20fdb3c4`. The [verification record](#verification-record) identifies the measured revisions. Use the [reader contract](CONTRACT.md#reader-first-python-api-013) and [operation matrix](READERS.md#operation-support) at the revision under test.

Start with a property that can expose a misplaced finding when a nested item fails two rules and a batch ends at the detail cap. Then cover the records and JSON optimizations, reader state, output ownership and Arrow accounting. Keep the [existing suites](TESTING.md) for their fixed seeds, hand-checked answers, native boundary cases, actual worker dispatch and large workloads.

## Implementation order

Each row is a reviewable change on the same PR. Land the setup with the first working property. Each subsequent change includes a fixed example for its highest-risk interaction, generated cases and an installed-wheel run.

| Order | Proposed files under `tests/properties/` | Evidence for review |
|---|---|---|
| 1 | `conftest.py`, `test_nested.py`, `test_nested_arrow.py`, shared order fixtures | Reproduce an ordered-prefix discrepancy in a deliberate local fault check. Verify the same cases on records and JSON without PyArrow. |
| 2 | `test_records.py`, `test_json.py` | Exercise a late fallback, two consecutive misses, a changed key or value type, and a malformed suffix after the cap fills. |
| 3 | `test_names.py`, `test_settings.py`, `test_normalize.py` | Show independent name resolution, output charges, detachment and atomic failure for strict and converting calls. |
| 4 | `test_sessions.py`, `test_limits.py` | Record traces for every session policy, failed preflight, failed producer, retry and exhaustion. |
| 5 | `test_arrow_metadata.py`, `test_arrow_layouts.py`, `test_arrow_rules.py` | Compare schema and data outcomes, buffer charges, callback counts and ordering across physical layouts. |
| 6 | CI selections and contributor commands | Reproduce a reduced failure on a clean install, measure added test time and report coverage by property family and platform. |

These checks contribute to [P07 and P08](phases/0.13.md#p07--independent-conformance-corpus) and [U2–U5](../ROADMAP.md#universal-gates-u1u9-every-phase). Performance, RSS, release qualification and publication have separate evidence requirements.

## Shared test design

Generate a small description of the input and operations. Compute the answer from that description in plain Python. Then construct fresh sources for each call to `lc.records.read_one`, `lc.records.read`, `lc.json.read` or `lc.arrow.read`. Exercise both model classes and compiled snapshots through public reader methods. Use the same reader calls in seeded tests, generated tests and benchmark checks. Compare logical paths, source names, workspace and execution statistics directly.

- **Independent expectations.** Move reusable pure functions such as `order_oracle` from `tests/test_phase_12_conformance.py` into test helpers that both suites can import. Preserve the seeded inputs and assertions. Keep Hypothesis, PyArrow and production compiler, decoder and report helpers out of the oracle. Use literal field order, paths, type domains, rule precedence and charges. Verify the oracle against hand-written examples before comparing readers.
- **Comparable inputs.** Start with typed, representable values shared by all readers. Use explicit Arrow schemas even for empty and all-null columns. Generate missing keys, duplicate JSON members, invalid Unicode and metadata mismatches separately wherever the representations differ. Each reader must match an independent answer even when all readers agree.
- **Bounded generation.** Start with 0–12 rows, 0–5 children, depth at most three and up to six batch cuts. Draw related choices together with composite strategies. Construct valid cases, then introduce a named change at a chosen position. Keep a separate all-valid strategy so normalization is exercised. Generate long runs as a length plus sparse edits. Avoid filtering large arbitrary trees or drawing opaque native objects.
- **Isolation.** Build new readers, iterators, owners, counters and mutable values inside each example. Close them on all paths. Reuse plans or sources only in properties explicitly testing reuse. Keep the existing concurrency and interruption tests for overlapping calls. Use ordinary strategies for data and a [rule-based state machine](https://hypothesis.readthedocs.io/en/latest/stateful.html) for sequences of reader operations.

### Compare reports before and after truncation

For a completed data pass, let `E` be the full ordered list of expected findings and `N = len(E)`. Draw a cap from zero, one, 100, one below N (floored at zero), N, N + 1 and positions inside a row with several findings. Run a second cap on a fresh source with the same data.

1. Check operation, stage, status, rows examined, `error_count == N`, `valid == (N == 0)`, `truncated == (N > cap)` and the exact sequence `E[:cap]`. A cap of zero must still examine every row.
2. Check scope, global row, field index, Python field name, typed path, code, component and rule ID. Check source coordinates and type labels against each adapter's own expectations. Exercise long multibyte names, controls and dotted names. Verify path truncation, bounded rendering, absence of sensitive cell values and stable lazy messages after close and pickle round trips.
3. With summaries enabled, derive every bucket and its order from all findings. Check disabled summaries separately. Include standalone JSON in 0.16. Records and columns with embedded decoding must reject a summary request before automatic acquisition.
4. Keep metadata, unsupported and exceptional outcomes distinct. A readable Arrow mismatch produces an invalid metadata report with zero rows. A valid empty scan completes at data stage. Unsupported requests have zero rows, no stage or count, no details, a bounded reason and no output. Malformed input and operational failures raise their documented exceptions.

## 1. Nested conformance across readers

Use the order model in `tests/test_phase_12_conformance.py`. Its seed generates 89 orders and splits Arrow at row 17 with an empty batch. Keep that test. Generate nullable lists and elements, absent shipments represented by null, prices around zero and shipped quantities below, equal to and above the ordered quantity. Add the mixed invalid shapes from `tests/test_phase_07_oracle.py` to the records and JSON property.

For Arrow, pad the backing column on both sides, slice to the visible rows, then split at sorted cut positions with duplicates. Include cuts at zero and the end. Compare a contiguous batch and a freshly constructed stream to the same logical answer. Change requested workers between supported settings. Check global row numbers and exclude padding from counts.

**First explicit example.** Use an order with `lines=None`, followed by one with `lines=[None, {"qty.ordered": 1, "shipped": 2, "price": -1}]`. Insert an empty batch between the rows. The oracle should produce these findings in order.

| Row | Python path | Code | Rule |
|---|---|---|---|
| 1 | `("lines", 1)` | `predicate_failed` | `shipment` |
| 1 | `("lines", 1, "price")` | `lower_bound` | None |

At cap one retain only the predicate finding, count both and report truncation. At cap two retain both. Use explicit cases for zero errors, cap zero and a cut immediately after a failing row. For a local sensitivity check, temporarily reset the observed row number at each batch or swap the two observations. Verify the property fails and remove the fault before committing.

## 2. Records and JSON execution paths

| Property | Generate | Independent checks |
|---|---|---|
| Exact lists and iterators | Short repeated runs with the first change at the start, middle or end. Vary identical and equal-but-distinct keys, reordered fields, missing or extra fields, one or two misses, then valid rows again. | Compare each source against a plain row loop. No partial row counted twice, skipped tail or changed order. Compare `lc.records.read_one` for individual rows with coordinates adjusted. |
| Scalar reuse | Alternate one or two values, then introduce a third, a different rule, `True` beside `1`, `0.0` beside `0`, an oversized integer or a convertible string. | Check exact types before equality, range before precision where required, converted output types and strict rejection. Repeat with a different schema and cap to detect stale results. |
| JSON numbers | Construct raw byte tokens from sign, integer digits, optional fraction and exponent. Target single-digit delimiters, signed and unsigned extrema, powers of two around 24 and 53 bits, underflow, overflow and negative zero. Generate quoted numeric text separately at 127, 128 and 129 characters. | Adapt the independent numeric oracle in `tests/test_phase_06.py`. Preserve integer versus fraction/exponent syntax. Check grammar, exact error precedence, output type and float bits. Compare records only on equivalent decoded inputs. |
| JSON structure | Build ordered member pairs with escaped keys, duplicate decoded keys, ignored subtrees, invalid delimiters, broken escapes and trailing bytes. Place corruption after enough earlier findings to fill the cap. | Confirm document errors still raise. Distinguish duplicate keys from two accepted spellings for one field. Verify discarded members still obey parser limits. |

Use direct bytes for lexical tests. A dictionary or a numeric round trip through `json.dumps` can erase the distinction being tested. Keep large cases sparse. Place explicit edits around the [optimization boundaries](phases/0.13.md#reader-and-record-optimizations-under-review) of 1,024, 8,192 and 12,288 rows in focused tests. Avoid multiplying those sizes by every option.

## 3. Declarations, projection and output

- Select from small hand-authored models for inheritance, exclusions, restored fields, ignored extras and nested aliases. Vary primary, alternative, Python and unknown names, both orders of conflicts and `allow_name`. Check declared positions, Python diagnostic paths, `forbidden_name`, and late conflicts that displace earlier provisional findings. Invalid declarations fail before source access.
- Compare constrained settings construction and `dataclasses.replace` with plain Python expectations for exact Boolean and integer types, bounds, optional values and inherited checks. Change a caller-owned mapping after construction and verify the snapshot. Reuse a plan across readers with different settings and limits.
- Compare strict validation, explicit conversion checks and normalization with the corresponding independent answers. For supported operations with ample budgets, validation and normalization must agree on findings under the same conversion policy. Check omitted names, `names="python"` and `names="alias"` recursively. Revalidate alias output using a compatible reader and representation. Exercise restricted Python names separately.
- Pair native nested records with records containing embedded JSON. Check ignored and excluded fields, nulls, late invalid items and early conversions followed by unchanged rows. Keep a deep snapshot of the input. Mutate successful Python output and confirm independence from the source and repeated sibling occurrences. Reuse a producer dictionary between pulls to verify per-pull snapshots. Invalid normalization returns no output.
- Compute the [logical output charge](READERS.md#default-budgets-and-output-accounting) independently. For example, the one-field record `{"x": 1}` costs 145 bytes and a list containing it costs 217. Test exact fit, one byte short and one byte over with multibyte output names and nested values. Distinguish a streaming ceiling reached before the next pull from an in-memory pass that discovers invalid data first.

## 4. Sessions, capabilities and limits

Model the [four session policies](READERS.md#session-rules) with a counted source. Track acquisition, open ownership, pass consumption, failure and closure independently. Generate manual open and close, context entry and exit, support checks, estimation, validation, normalization and injected entry, read, rewind and exit errors. Include illegal transitions. Compare state, result or exception class, and the acquisition, pull and cleanup log after each step.

| Trace to retain | Expected observation |
|---|---|
| Inspect, reject an unsupported request, fail known preflight, retry with sufficient budget | No automatic acquisition or pass consumed before the successful call. Explicitly opened sessions keep their available pass. |
| Complete an empty or invalid pass, switch operation, close, reopen | Apply reusable within a session and reopenable across sessions independently. Inspection remains available after exhaustion. |
| Raise during a read on a reusable source, retry, close | The session stays poisoned until closed. Cleanup occurs once. Check exception chaining if exit also fails. |
| Limit a finite producer below, at and above its length | Probe at most one extra item when needed. Count empty Arrow batches. A failing probe raises. Release every acquired batch including an over-limit batch. |

Cross-check `check_support`, `estimate_workspace` and execution against a hand-authored support table. Include ordered rules on records and JSON, embedded formats outside records and invalid Arrow text mappings. Distinguish option errors from unsupported operations. For known exact workspace requirements, check exact fit and one byte short at fixed options. For bounds, verify sufficiency under the stated assumptions. For unknown estimates, check actual enforcement during execution. Keep managed scratch, output charge, producer storage and RSS separate.

## 5. Arrow metadata, layouts and ordered rules

Use valid producer-owned buffers and the tracked exporters in `tests/arrow_ffi.py`. Create a fresh tracker per example. Keep malformed native memory tests in the existing controlled fixtures.

| Family | Generated variations and required result |
|---|---|
| Metadata | Change one or several names, positions, aliases, nesting levels or physical widths. Compare `check_schema`, validation and normalization on empty and populated inputs. Derive exact source indices, logical paths and summary buckets even at cap zero. A supplied-schema check spends no pass. A mismatched stream spends a pass with zero batch pulls and one release. Stream schema drift raises. |
| Physical layout | Vary validity bit offsets, parent and child slices, chunk boundaries, empty batches, dictionary indices and nulls, and clipped run ends within supported layouts. Compare visible values with an independently expanded small logical sequence. Check unused dictionary entries and hidden descendants. |
| Projection and charges | Vary renamed, dropped and retained columns, nested arrays, shared buffers and repeated references. Check field order, nullability, metadata and retained representation. Count nodes and exposed spans including slice prefixes using the documented formula. Check exact and short output ceilings, deferred owner release on success and cleanup of provisional results on failure. |
| Scalar and text rules | Exercise signed decimal coefficients, precision boundaries, temporal ticks, Unicode code points versus byte lengths, and declared flat text mappings. Compare to integer or string reference calculations. Verify strict calls ignore conversion mappings and unsupported mappings fail as specified. |
| Ordered rules | Adapt the independent loop in `tests/test_phase_11.py`. Move equal, reversed, null and unavailable keys across batch boundaries. Check adjacency resets, independent groups, widened sums, group closure order and clean exhaustion. Compare strict validation and supported normalization. |

Check exactly-once cleanup when ownership ends, including rejection, producer failure and limit errors. Read successful projected output after reader close and verify the original buffers remain intact. Keep the existing large installed-wheel tests for effective parallel workers and SIMD dispatch.

## 6. Test dependencies, CI and replay

1. Pin Hypothesis 6.151.9 and sortedcontainers 2.4.0 in `requirements-properties.txt`. Include it from `requirements-test.txt`. Keep it test-only. Verify the minimal install with the new pin on Windows ARM64 and in Alpine. Keep all Hypothesis imports under `tests/properties/` and PyArrow imports in Arrow-specific modules. Existing pytest-only selections must still collect independently.
2. Add `.hypothesis/` to `.gitignore`. Register the proposed [settings profiles](https://hypothesis.readthedocs.io/en/latest/reference/api.html) before property modules load. Select via `LICANIUS_PROPERTY_PROFILE` in the property suite's conftest, defaulting to the bounded profile. Reject unknown values. Keep health checks and shrinking enabled. Disable per-example deadlines for native calls and bound CI jobs with a timeout.
3. Let the existing full installed-wheel `python -m pytest -q` jobs discover the bounded properties once. In the producer-free selections of `.github/workflows/ci.yml`, install the property pin alongside pytest and explicitly run the non-Arrow modules before installing PyArrow. Include Windows ARM64. Require Arrow imports in the full selection. Direct Hypothesis storage to a writable temporary location in read-only Alpine jobs. Verify this with the actual container mount.
4. Run the deeper profile once against the PR's Linux installed wheels before review. Keep it available as a focused command for subsequent investigations. Record the seed for each exploratory run. Time each family and compare full-suite duration with the same wheel and runner before enabling the additional CI work.

| Proposed profile | Initial budget per property | Reproducibility |
|---|---|---|
| `pr` | 30 examples, up to 12 state-machine steps | Derandomized, database disabled, print failure blobs. Preserve mandatory boundaries as explicit examples. |
| `deep` | 300 examples, up to 40 steps | Randomized with a recorded seed, database disabled for clean replay. |
| `local` | 100 examples, up to 25 steps | Use the local example database for iteration. |

Treat these budgets as starting points. Use statistics to inspect discarded examples and coverage of rare combinations. Track events such as a cap inside an item, a fallback followed by a valid tail, a failing terminal probe and an empty metadata mismatch. Require explicit fixtures for critical combinations so their coverage survives changes in generation.

### Verification commands

Follow the [installed-wheel setup](../CONTRIBUTING.md#local-setup-and-checks) in a clean environment. Confirm the installed interface and three native adapters come from the candidate wheels. From the checkout run the following commands with that interpreter.

```sh
python -m pytest -q tests/properties --hypothesis-show-statistics --durations=15
LICANIUS_PROPERTY_PROFILE=deep python -m pytest -q tests/properties --hypothesis-seed=150013 --hypothesis-show-statistics
python -m pytest -q
```

For a failure, record the commit, wheel hashes, Python, platform, PyArrow where applicable, pytest and Hypothesis versions, profile, node ID, seed when used, minimized example and replay output. Rerun that node in a clean environment. Use a temporary `@reproduce_failure` with the matching version when needed. Promote the reduced input to a readable `@example` or deterministic pytest regression with explicit expectations. Keep the original generated property. See [Hypothesis failure replay](https://hypothesis.readthedocs.io/en/latest/tutorial/replaying-failures.html).

### Completion criteria for PR review

- Each work package has an installed-wheel result, a named interaction the previous seeded suite held fixed, and a hand-checked regression or explicit example. Demonstrate that the first property catches the deliberate local fault and that the clean implementation passes.
- The original seeded and targeted suites pass alongside the properties. Record actual example counts, runtimes, skips, outstanding failures and any budget adjustments. A required selection that skips or collects no tests remains pending.
- Verify the producer-free selection, read-only Alpine run, full wheel matrix and a recorded deep run. Include a clean replay of a reduced failure or the deliberate fault in the review evidence. Keep release gate decisions in the [phase evidence record](phases/0.13.md#completion-evidence).


### Verification record

The local run used freshly built 0.13.0 wheels on macOS ARM64 with CPython 3.11.14, pytest 9.1.1, Hypothesis 6.151.9 and PyArrow 23.0.1. The isolated producer-free environment verified that PyArrow was absent.

| Selection | Result |
|---|---|
| Existing suite on the same wheels | 2,252 passed, 4 skipped in 26.06 s |
| Existing suite plus properties | 2,287 passed, 4 skipped in 23.57 s |
| Producer-free properties | 24 passed in 1.07 s |
| Deep profile with seed 150013 | 35 passed in 7.87 s, 7,416 passing generated examples across 31 properties |

The two full-suite timings were single runs. The focused property selection took 1.22 s. The deliberate diagnostic row-offset fault in a temporary copy failed on the two-order explicit example. The same test passed with unchanged observations.

The CI workflow runs the deep profile on Linux and includes the property selection in installed-wheel and producer-free jobs, including Windows ARM64 and read-only Alpine containers. These jobs passed for `8dd07cb4`. The phase record tracks the evidence required for the release revision. [CI results](https://github.com/eddiethedean/licanius/actions/runs/50714830772) · [Phase 0.13 evidence](phases/0.13.md#completion-evidence)
