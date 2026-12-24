---
tags:
  - Planned work
search:
  boost: 0.25
---

# Future phase — Parquet reader

**Unscheduled proposal.** Part of the [reader API follow-ups](../../ROADMAP.md#reader-api-follow-ups). Version, implementation and release approval are pending. Validation of the Arrow [Parquet Variant extension](../../ROADMAP.md#0220--parquet-variant) is scheduled separately for 0.22.

**Goal.** Validate a Parquet file from its footer and decoded batches without the caller managing `pyarrow.parquet`. Check column names and types from metadata before any data page is read. Decode only the columns the model reads.

**0.13 baseline.** `lc.arrow.read` validates PyArrow tables, batches and C streams with ownership preserved. Callers can pass `pq.ParquetFile(path).iter_batches()` today, but get no footer-only schema check and no column pruning tied to the model.

```python
import licanius as lc

with lc.arrow.read_parquet("orders.parquet") as orders:
    schema_report = orders.check_schema(Order)     # Footer only
    report = orders.validate(Order)                # Reads model columns only
```

## API

Apply [14E](0.14.md#installed-acceptance-matrix) to `licanius.arrow`. Verify `read_parquet()` through both `import licanius.arrow as reader` and the facade with the required dependencies installed.

| Call | Behavior |
|---|---|
| `lc.arrow.read_parquet(source, *, batch_size=65_536, row_groups=None, max_batches=None, workers=1, text_sources=None, formats=None)` | `source` is a path or a seekable binary file. Returns a `ParquetReader[ParquetSettings]`, a subclass of `lc.arrow.Reader`. A path is reusable and reopenable. A caller-owned file is reusable only if seekable, and is never closed by the reader. |
| `validate`, `normalize`, `check_support`, `estimate_workspace` | The [common interface](../READERS.md#common-interface) through the Arrow route. `normalize` returns a PyArrow table. |
| `reader.check_schema(model)` | Reads only the footer. No `schema` argument is needed, unlike `lc.arrow.Reader.check_schema`. |
| `licanius_api.arrow` and `licanius.arrow` | Proposed public exports are `read_parquet`, `ParquetReader` and `ParquetSettings`. Pure Python over `pyarrow.parquet`. Requires PyArrow. No new native code or distribution. |

## Rules

- The Arrow schema is the one `pyarrow.parquet` produces from the footer with the reader's fixed options. Declared physical types must match it exactly, as for any Arrow source. Do not set `read_dictionary` or coerce timestamps. Record the logical-to-Arrow mapping for the supported PyArrow range in the support matrix.
- Run the name and type check on the footer schema first. Any schema finding ends the operation without reading a data page. Columns the model ignores still appear in the footer, so `extra="forbid"` sees them.
- Then read only the bound columns. Never decode an ignored or excluded column.
- `row` is the zero-based row in the file, counted across the selected row groups in file order. With `row_groups`, rows are counted within the selection and the report records the selection.
- A corrupt footer, page or decompression failure raises `ProducerError` with the PyArrow error chained. No report or output.
- `max_batches`, workers, text conversion and output limits follow `lc.arrow.Settings`.

## Testing and gates

- **Parity.** For every Arrow conformance fixture that Parquet can store, write a file and compare with `lc.arrow.read` on the table read back. Require identical reports and output.
- **Pruning.** Count decoded columns and pages with an instrumented file and require none for ignored columns or after a footer schema finding.
- **Rows.** Multiple row groups, empty row groups, `row_groups` selections and batch sizes that split row groups.
- **Ownership.** Paths and caller-owned files, early exit, reopening and cleanup on corrupt pages.
- **Performance.** Wide files where the model reads few columns, against `pq.read_table` plus `lc.arrow.read`.

Gates: P1 schema and pruning, P2 parity and rows, P3 ownership and errors, P4 PyArrow version matrix, P5 performance, plus [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase).
