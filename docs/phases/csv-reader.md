---
tags:
  - Planned work
search:
  boost: 0.25
---

# Future phase — CSV reader

**Unscheduled proposal.** Part of the [reader API follow-ups](../../ROADMAP.md#reader-api-follow-ups). Tracks enhancement [#86](https://github.com/eddiethedean/licanius/issues/86), which [ADR-032](../DECISIONS.md#adr-032--2026-12-06--narrow-the-feature-release-roadmap) moved out of the release plan. Version, implementation and release approval are pending.

**Goal.** Validate and normalize CSV bytes natively, without building a Python row per record. Every CSV cell is text, so typed fields use the released explicit conversion grammar.

**0.13 baseline.** Python callers use `csv.reader` and `lc.records.read(..., coerce=True)` or the planned [tuples reader](tuples-reader.md). The [research ledger](../RESEARCH.md) measured a prototype native CSV path but requires fresh evidence and equivalence tests.

```python
import licanius as lc

class Order(lc.ValidationModel):
    order_id: int
    note: str | None

data = b'order_id,note\r\n1,"two, three"\r\n2,\r\nx,ok\r\n'
report, rows = lc.csv(data, null_tokens=("",)).normalize(Order, coerce=True)
assert [(e.row, e.field, e.code) for e in report.errors] == [(2, "order_id", "invalid_token")]
assert rows is None
```

## API

| Call | Behavior |
|---|---|
| `lc.csv(source, *, header=True, delimiter=",", null_tokens=(), max_rows=None, max_record_bytes=DEFAULT, max_fields=DEFAULT, formats=None)` | `source` is exact `bytes` (reusable) or an iterable of exact `bytes` chunks (one pass). `header=True` reads names from the first record. A sequence of `str` supplies names and treats every record as data. Returns a `CsvReader[CsvSettings]`. |
| `validate`, `normalize`, `check_support`, `estimate_workspace` | The [common interface](../READERS.md#common-interface). `normalize` returns a fresh list of dicts. No `check_schema`. |
| `licanius_csv` | New native distribution `licanius-csv`, optional through `licanius[csv]`. Exports `csv`, `CsvReader`, `CsvSettings` and `Model`. |

## Parsing rules

- RFC 4180 records. Fields separated by `delimiter`, one byte other than CR, LF or `"`. Records end with CRLF or LF. A final terminator is optional.
- Quoted fields use `"` and doubled `""` for a literal quote. Quoted fields may contain delimiters, CR and LF. A quote inside an unquoted field, an unterminated quote and content after a closing quote raise `CsvDocumentError`, a new subclass of `LicaniusError` and `ValueError`, with no report. Like a malformed JSON document, a quoting error makes every later record boundary unreliable.
- Strict UTF-8. Reject a byte order mark and invalid UTF-8 with `CsvDocumentError`. Encoding conversion is the caller's job.
- An empty line is a record with one empty field, as RFC 4180 defines. No blank-line skipping.
- A field is text. It is null only if it exactly matches an entry in `null_tokens`, compared on the raw unquoted text. A quoted `""` is never null. The default has no null tokens.
- `row` is the zero-based data record index, excluding the header. It is not a line number, because quoted fields can span lines.

## Header and arity

- The header must be unique after the exact byte comparison. A duplicate gives `duplicate_field` at schema scope with the unbound owner. Other name findings follow the [columns reader](columns-reader.md#api) table at schema scope. Any schema finding ends the operation before the first data record.
- A short record gives `missing_field` for each required field without a cell. A long record gives one row-scope `extra_field`.
- Over `max_fields` cells or `max_record_bytes` bytes raises `LimitExceededError`.

## Types and conversion

Strict validation accepts only text-compatible targets: `str` and string constraints. Any other declared type gives `type_mismatch` without `coerce=True`. With `coerce=True`, apply the [0.9 conversion grammar](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/phases/0.9.md) shared with Arrow text, including exact integer, float and Boolean tokens. Use `invalid_token`, `out_of_range` and `precision_loss` exactly as Arrow text does. Temporal and decimal text follow enhancement [#92](https://github.com/eddiethedean/licanius/issues/92). Embedded JSON through `formats` applies to string cells.

## Resources

Scratch is bounded by one record. Reserve `max_record_bytes` plus the field offset table before the first pull. Normalized output is charged as rows arrive and discarded on failure. Report source bytes, scratch, output and RSS separately.

## Testing and gates

- **Oracle.** An independent parser built on Python's `csv` module with documented strict settings, cross-checked by hand-authored fixtures where the two differ.
- **Parsing.** Every quoting rule, CR, LF and CRLF inside and outside quotes, final terminators, empty lines, BOM, invalid UTF-8 and every chunk split position of small fixtures.
- **Conversion parity.** The Arrow text conversion matrix through CSV, with the same codes.
- **Header and arity.** Duplicates, aliases, supplied headers, short and long records at first, middle and last positions.
- **Performance.** 1M records report-only and with output, against `csv.reader` plus `lc.records.read(coerce=True)` and against PyArrow and Polars CSV readers plus `lc.arrow.read`, noting their different acceptance rules.

Gates: V1 parsing and document errors, V2 header, arity and diagnostics, V3 conversion parity, V4 resources and lifecycle, V5 distribution of the new wheel on all eight targets, V6 performance, plus [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase).
