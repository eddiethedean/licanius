---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.22 — Parquet reader

**Planned for [0.22.0](../../ROADMAP.md#0220--parquet-reader).** Proposed API. Implementation, qualification and release approval are pending.

Read one Parquet file, check its footer against a Licanius model and pass accepted rows directly to PyArrow consumers. The final report covers every selected row. The same release retains the [Parquet Variant checks](#variant-qualification) for Arrow arrays.

## First workflow

Write the [four CSV orders](csv-reader.md#reuse-checks) as signed 64-bit integer columns in two row groups. The second order violates two rules, and the last violates one. An error sample of one must still exclude both orders.

```python
from typing import Annotated

import licanius as lc
import pyarrow as pa


class Order(lc.ValidationModel):
    order_id: int
    quantity: Annotated[int, lc.Ge(1)]
    price_cents: Annotated[int, lc.Ge(0)]


reader = lc.parquet.read("orders.parquet", batch_size=2)
options = lc.ValidationOptions(max_errors=1, summarize=True)
with reader.open_valid(Order, options=options) as result:
    assert result.report is None
    accepted = pa.Table.from_batches(result, schema=result.schema)
    report = result.report
    assert result.rows_skipped == 2

assert accepted.column("order_id").to_pylist() == [1, 3]
assert (report.status, report.rows_examined, report.error_count) == ("invalid", 4, 3)
assert report.truncated and report.errors[0].row == 1
```

The example materializes a small table. For a bounded pipeline, iterate over `result` and send each `RecordBatch` to a downstream consumer such as `pyarrow.parquet.ParquetWriter.write_batch`. The caller controls publication of any file written before the input finishes.

## 22C — Footer and batch input

Follow the [shared reader API](../READERS.md#shared-reader-api-for-021-through-024). Expose `read`, `Reader`, `Settings` and `Model` through `licanius.parquet` and `lc.parquet`. Keep the implementation in the existing Arrow adapter. The API wheel owns the public module under [14E](0.14.md#package-ownership-and-migration). No new native distribution is needed. Use [PyArrow ParquetFile](https://arrow.apache.org/docs/python/generated/pyarrow.parquet.ParquetFile.html) for footer access and batch decoding. Support a model class, a compiled schema and a loaded portable contract.

| Proposed operation | Behavior |
|---|---|
| `lc.parquet.read(source, *, batch_size=65_536, row_groups=None, max_batches=None, workers=1, text_sources=None, formats=None)` | Return an `lc.parquet.Reader[lc.parquet.Settings]` for a path or seekable binary file. Reopen paths for fresh passes. Leave caller-owned files open. |
| `check_support`, `estimate_workspace` | Use [`operation="filter"`](../READERS.md#filtered-read-preflight) to plan accepted batches, including the mask, without opening the file. |
| `reader.check_schema(model, *, coerce=False, options=None)` | Check schema and projection from the footer without decoding data pages. See P1 for ambiguous inputs. |
| `reader.validate(model, *, coerce=False, options=None)` | Return one standard report across all selected batches. |
| `reader.normalize(model, *, coerce=False, names="python", options=None, max_output_bytes=DEFAULT_MAX_OUTPUT_BYTES)` | Return the report and a typed PyArrow table on success. Discard provisional output and return `None` for the table on invalid input. |
| `reader.open_valid(model, *, coerce=False, options=None)` | Open a forward-only stream of accepted rows with its projected Arrow schema, final report and skipped count. |

**P1 — Schema and pruning.** Check the full footer schema against the model before column projection, even on empty files. Respect aliases, exclusions and extra-column policy. A schema mismatch ends validation at metadata and raises `SchemaMismatchError` with that report on filtered open. Check exact physical types using the supported PyArrow mapping. Keep the default Arrow mapping without forcing dictionary reads or timestamp casts. Decode only bound columns. Instrument decoding to verify pruning and distinguish footer read-ahead from page decoding.

**Exact projection.** After successful schema matching, resolve bound fields to physical leaf positions using the footer tree and literal names. Verify that the decoder can select exactly those positions before requesting any data pages. Apply this check to `check_schema`, `validate`, `normalize` and filtered open. If the decoder cannot distinguish the selection, raise `UnsupportedInputError` before decoding. Do not read a wider set and discard unwanted columns afterward.

**P1 regression.** Write a literal top-level `a.b` containing 11 and a struct `a` whose child `b` contains 33. Bind only the literal alias `a.b` with `extra="ignore"`. A flattened name can select both leaves. Require only the literal leaf to be decoded and returned, or verify the explicit rejection with zero decoded pages. Repeat with reversed field order and with the struct selected instead. Include an unambiguous dotted name as a positive control.

**P2 — Positions and parity.** Select row groups by zero-based index. Reject repeated or out-of-range indices before scanning and visit the selection in file order. Use one zero-based row index across selected rows, including rejected rows. Expose the selected groups on the reader so reports can be traced to the selection. Honor Arrow batch, workspace, conversion and output limits. Compare against independent expectations and `lc.arrow.read` on equivalent decoded values for every supported layout. Include empty groups, uneven batches, selections and boundaries inside a group.

## Adapter-specific types

Use `lc.parquet.Decimal(precision=p, scale=s, physical_type=...)` to require a particular [Parquet DECIMAL storage type](https://parquet.apache.org/docs/file-format/types/logicaltypes/#decimal). Use `lc.Decimal` when only the decoded decimal matters. Follow the [shared type rules](../READERS.md#adapter-specific-field-types).

```python
import licanius as lc

class Payment(lc.parquet.Model):
    amount = lc.parquet.Decimal(precision=9, scale=2, physical_type="INT32")
```

**22C / P1.** Begin with flat DECIMAL leaves and the exact tags `INT32`, `INT64` and `FIXED_LEN_BYTE_ARRAY`. Accept precision 1–9, 1–18 and 1–38 respectively, with scale from zero through precision. Reject invalid combinations at compilation. Bind by exact leaf position. Check the footer annotation, precision, scale and physical tag before decoding. For fixed storage verify sufficient width. Preserve normal Arrow schema checks, decimal constraints and output. A decoded Arrow array alone cannot prove the file representation.

**P1–P4.** Write the same `123.45` as Decimal(9, 2) twice by toggling [PyArrow integer storage](https://arrow.apache.org/docs/python/generated/pyarrow.parquet.write_table.html). Verify the two tags independently. Both files pass the portable model. Only the INT32 file passes `Payment`. Repeat on empty files, wrong scales and precision boundaries. Require the same metadata decision for footer checks, validation, normalization and filtered entry with zero pages decoded on mismatch. Exercise the Node producer with the original footer and reject a bare IPC stream for this declaration.

## 22D — Accepted batches and reporting

Reuse [CSV's streaming validation state](csv-reader.md#shared-streaming-validation) with Arrow column access. Keep validation columnar. Evaluate each logical row once and use its acceptance decision to filter the projected batch. A per-batch mask is bounded by `batch_size` and charged to managed workspace. Never infer acceptance from sampled errors, retain a file-wide mask, construct Python row dictionaries or rescan to produce the report.

- Preserve original projected column names, physical types, values, multiplicity and order. Explicit conversion affects admission only. Allow compaction to allocate new Arrow buffers. Account for those allocations separately and keep yielded batches usable after closing the reader.
- Expose `result.schema` before iteration so empty and fully rejected selections still produce a correctly typed empty table. Skip empty output batches and continue through a rejected tail. Bound read-ahead under slow consumption.
- Publish the immutable `ValidationReport` with operation `validate` and `rows_skipped` only after clean exhaustion. Count a rejected row once, retain all issue counts and requested summaries and apply one diagnostic cap across workers, batches and groups. Preserve completed results after close.
- Reject all dataset rules during [filtered read preflight](../READERS.md#filtered-read-preflight), before opening the file. Preserve supported dataset checks on `validate` and `normalize`. On early close, cancellation, limit failure or producer failure leave both final properties `None`. Chain corrupt footer, page and decompression errors as `ProducerError`. Previously delivered batches remain with the consumer.

**P3 — Lifecycle and reuse.** Run the shared preflight checks with a file-open counter. For a monotonic model on `[3, 1, 2]` across row groups, verify ordinary validation reports only row 1 and filtered open fails before footer access. Repeat with a row-only model and verify the filter estimate includes the mask at cap zero.

Replay the four orders at caps 0, 1, 3 and 100 with varied batch sizes, row groups and worker counts. Compare original positions, paths, codes, truncation and summaries with an independent oracle and standalone validation. Test all-valid, empty, all-rejected, multiple findings per row, an invalid last row, early exit and late corruption. Verify exactly-once cleanup, safe retained batches, reopening and no further reads on cancellation. Hand the same fixture to [SQLAlchemy](sql-reader.md) and [Spark](spark-reader.md).

## 22E — Installed evidence

**P4 — Bindings.** Exercise `import licanius.parquet as parquet` and `parquet.read` with standalone `licanius.arrow` plus PyArrow, and `lc.parquet.read` with `licanius[arrow]`. Check the same public types and lazy imports under [14E](0.14.md#installed-acceptance-matrix). Pin supported PyArrow versions and record the Parquet-to-Arrow type matrix. Exercise full and incremental consumers. On Node, supply equivalent decoded Arrow batches through IPC and verify accepted rows, exact reports, cancellation and ownership with the same portable contract. Test the file-to-batch boundary with a pinned optional Parquet producer. Document producer-specific mappings and keep PyArrow file handles specific to Python. Apply [N1–N4](node-parity.md#required-checks-for-each-phase) and [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase).

**P5 — Measurements.** Use a wide 1M-row file with few bound columns, sparse and dense failures and multiple row groups. Measure footer checks, validation, atomic normalization and accepted batches separately. Time accepted output from file open to drained consumer and final counts. Record first accepted batch latency, decoded columns, bytes, producer buffers, managed scratch, compaction, retained output and peak RSS. Compare to projected `iter_batches` plus equivalent validation and filtering. Include whole-table `pq.read_table` plus Arrow validation as a separate baseline. Verify fixed scratch at 100K, 1M and 5M rows with fixed settings. Establish thresholds before tuning.

## Variant qualification

Retain [22A and 22B](../../ROADMAP.md#parquet-variant) for the canonical Arrow extension and its three storage forms. Verify the file route for each form a supported producer preserves. Record unsupported mappings explicitly. Reading ordinary files must work without Variant columns. File round trips cannot replace independent Arrow fixtures for extension correctness.
