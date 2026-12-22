# Validation from Python column lists

Every route starts with the same three Python lists. The timer starts before any conversion and includes building arrays, DataFrames, Arrow tables, or row dictionaries as needed, registering SQL tables, and running validation.

On the million-row fixture with 244 failed cells, **Licanius Columns took 6.72 ms** to return the exact count. Polars expressions took **12.63 ms**, including Polars DataFrame construction. When both returned the exact count and first 100 ordered findings, Columns took **6.81 ms** and Polars took **13.47 ms**.

## All 19 routes

The last column records what the harness verified. Frameworks may generate additional diagnostics. Each median summarizes three process medians. The whiskers show the range of those process medians.

![Elapsed time for 19 routes from Python lists on the million-row sparse fixture, including conversion.](../benchmark-graphics/phase-0.14-columns-peers/counts-1000000-sparse.svg)

| Route | Input built inside the timer | Median | Verified result |
| --- | --- | ---: | --- |
| Licanius Columns | Direct lists | 6.72 ms | Failed cells |
| Patito | Polars frame | 12.34 ms | Pass / fail |
| Polars expressions | Polars frame | 12.63 ms | Failed cells |
| Pandera · Polars | Polars frame | 15.35 ms | Pass / fail |
| FrameLaw | Polars frame | 18.73 ms | Pass / fail |
| Licanius Arrow | Arrow table | 21.09 ms | Failed cells |
| PyArrow compute | Arrow table | 21.63 ms | Failed cells |
| DataFusion SQL | Arrow + register | 22.47 ms | Failed cells |
| Pointblank · Polars | Polars frame | 23.96 ms | Failed cells |
| DuckDB SQL | Arrow + register | 27.58 ms | Failed cells |
| Soda · DuckDB | Arrow + register | 38.02 ms | Failed cells |
| NumPy masks | NumPy arrays | 39.72 ms | Failed cells |
| pandas masks | pandas frame | 39.92 ms | Failed cells |
| Pandera · pandas | pandas frame | 45.93 ms | Pass / fail |
| Licanius Records | Row dictionaries | 93.87 ms | Failed cells |
| Python loop | Direct lists | 93.88 ms | Failed cells |
| Great Expectations | pandas frame | 96.23 ms | Failed cells |
| msgspec per row | Row dictionaries | 214.33 ms | Failed rows |
| Pydantic per row | Row dictionaries | 615.58 ms | Failed rows |

## Exact count and ordered findings

Eight routes also returned the total failed-cell count and up to 100 findings as row, field, and reason tuples. The harness checked every retained tuple in row order and then field order. The native readers used a detail cap of 100, and the array and loop implementations built the equivalent tuples within the timed call.

![Elapsed time for eight routes returning ordered findings from Python lists on the million-row sparse fixture.](../benchmark-graphics/phase-0.14-columns-peers/details-1000000-sparse.svg)

## Charts for each workload

| Rows | Fixture | All routes | Exact count and ordered findings |
| ---: | --- | --- | --- |
| 100,000 | All valid | [Chart](../benchmark-graphics/phase-0.14-columns-peers/counts-100000-valid.svg) | [Chart](../benchmark-graphics/phase-0.14-columns-peers/details-100000-valid.svg) |
| 100,000 | 24 failed cells | [Chart](../benchmark-graphics/phase-0.14-columns-peers/counts-100000-sparse.svg) | [Chart](../benchmark-graphics/phase-0.14-columns-peers/details-100000-sparse.svg) |
| 1,000,000 | All valid | [Chart](../benchmark-graphics/phase-0.14-columns-peers/counts-1000000-valid.svg) | [Chart](../benchmark-graphics/phase-0.14-columns-peers/details-1000000-valid.svg) |
| 1,000,000 | 244 failed cells | [Chart](../benchmark-graphics/phase-0.14-columns-peers/counts-1000000-sparse.svg) | [Chart](../benchmark-graphics/phase-0.14-columns-peers/details-1000000-sparse.svg) |
| 1,000,000 | 93,750 failed cells across 31,250 rows | [Chart](../benchmark-graphics/phase-0.14-columns-peers/counts-1000000-mixed.svg) | [Chart](../benchmark-graphics/phase-0.14-columns-peers/details-1000000-mixed.svg) |

## Measurement and evidence

- **Input.** The timed fixtures use signed integers for ID and age and finite floats for salary. Inclusive ranges are 1 through 1 billion, 18 through 120, and 0 through 1 billion. The sparse fixture changes one cell per affected row. The mixed fixture changes all three cells per affected row, so counts of failed rows and failed cells differ.
- **Timing.** Each route ran on the same shared Apple M4 Pro with macOS ARM64 and CPython 3.11.14. Workers ran sequentially with one thread requested where configurable. Each of three fresh processes used two warmups and five measured calls. Python list generation, reusable schema setup, and correctness assertions were outside timing. Each call rebuilt any input representation required by the route.
- **Semantics.** The native readers used a zero detail cap for the all-routes comparison. Per-row tools construct and discard typed objects and count rejected rows. Array expressions operate on the types produced by conversion. Probes in the raw results record differences for null, non-finite, and mismatched-type inputs. These timings describe the stated numeric fixtures.
- **Candidate and protocol.** The study used installed release wheels built from runtime commit `971ab3440a63debcc662d4f26e5a40422c06609a`. The comparison is local performance evidence. The separate C6 qualification uses the [phase release protocol](../releases/0.14.0.md#columns-workspace-and-the-original-c6-limit).

The evidence retains 405 process measurements and all 2,025 timed calls from the Python-list comparisons with controlled thread settings. It records the installed dependency versions, wheel hashes, worker arguments, probe outcomes, samples, and sampled RSS. Command paths use portable placeholders. Sampled RSS and Licanius managed workspace describe different quantities.

[CSV timings](phase-0.14-columns-peers/timings.csv) · [All-route raw samples](phase-0.14-columns-peers/counts.json) · [Ordered findings raw samples](phase-0.14-columns-peers/details.json) · [Reproduction](../../benchmarks/README.md#phase-014-python-list-competitor-benchmarks)
