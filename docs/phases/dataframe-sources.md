---
tags:
  - Planned work
search:
  boost: 0.25
---

# Future phase — DataFrame sources

**Unscheduled proposal.** Part of the [reader API follow-ups](../../ROADMAP.md#reader-api-follow-ups). Version, implementation and release approval are pending.

**Goal.** Make Polars, pandas and DuckDB results first-class Arrow sources. Certify each producer, read reusable frames more than once, and document exactly which Arrow types each library exports.

**0.13 baseline.** `lc.arrow.read` already accepts any object with `__arrow_c_stream__` or `__arrow_c_array__`. Only PyArrow tables and record batches are treated as reusable. Any other producer gets one pass, even an immutable DataFrame. The [Arrow qualification milestone](../../ROADMAP.md#full-arrow-type-coverage-before-10) requires producer coverage for PyArrow, Polars and pandas on documented paths.

**Agreed direction.** No new factory per library. `lc.arrow.read(df)` stays the one entry point. A wrapper per library would duplicate the Arrow route and hide the real contract, which is the exported Arrow stream. This phase changes `lc.arrow.read` behavior for certified types and adds documentation and tests.

## Work

- **Reusable frames.** Treat `polars.DataFrame`, `pandas.DataFrame` and `duckdb.DuckDBPyRelation` as reusable and reopenable. Each pass calls `__arrow_c_stream__()` again and imports a fresh stream. `polars.LazyFrame` and other lazy queries stay one pass, because each export reruns the query. Identify types by exact module and class name. Never import the library to check.
- **Type matrix.** For each library and supported version, record the exported Arrow type for each common column type. Examples to pin: whether Polars `String` exports a view or large string layout, pandas object columns with mixed values, pandas nullable extension dtypes, categorical columns as dictionaries and index handling. Strict validation checks what the library exports. Licanius never casts.
- **Missing layouts.** Where a library exports a layout Licanius does not yet support, such as view types before [enhancement #78](https://github.com/eddiethedean/licanius/issues/78), return the existing unsupported reason. Document the library option that exports a supported layout instead.
- **Row indices.** `row` is the zero-based position in the exported stream. For pandas it is the position, not the index label.
- **Output.** `normalize` returns a PyArrow table, as today. Returning the source library's type is a separate proposal.

## Testing and gates

- **Producer conformance.** Run the Arrow conformance suite through each certified producer on the installed wheels, with the library version pinned in the record.
- **Reuse.** Two passes on the same frame with identical reports. A frame mutated between passes, where the library allows it. Lazy frames rejected on a second pass.
- **Ownership.** Exactly-once stream release, early exit and producer exceptions during export.
- **Performance.** Export plus validation per library against PyArrow tables of the same data.

Gates: F1 producer conformance and type matrix, F2 reuse and ownership, F3 documentation per library, F4 performance, plus [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase).
