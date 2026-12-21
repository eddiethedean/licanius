---
tags:
  - Planned work
search:
  boost: 0.25
---

# Future phase — JSON Lines reader

**Unscheduled proposal.** Part of the [reader API follow-ups](../../ROADMAP.md#reader-api-follow-ups). Version, implementation and release approval are pending.

**Goal.** Validate and normalize newline-delimited JSON, one object per line, without loading it as one array. Accept whole documents and one-pass byte streams. A malformed line is a finding on that row, not a failure of the whole source.

**0.13 baseline.** `lc.json.read` reads exact bytes holding one JSON array of objects. A malformed document raises `JsonDocumentError`. The JSON wheel reads standalone documents. Records decodes embedded JSON using the shared scanner. The shared API supplies `lc.json.Model` and `lc.json.JsonFormat` in both installations.

```python
import licanius as lc

class Event(lc.ValidationModel):
    event_id: int
    kind: str

data = b'{"event_id":1,"kind":"open"}\n{"event_id":2,"kind":7}\n{"event_id":3,\n[1]\n'
report = lc.json.read_lines(data).validate(Event)
assert [(e.row, e.field, e.code) for e in report.errors] == [
    (1, "kind", "type_mismatch"), (2, None, "invalid_json"), (3, None, "invalid_row"),
]
```

## API

Apply [14E](0.14.md#installed-acceptance-matrix) to `licanius.json`. Verify `read_lines()` through both `import licanius.json as reader` and the facade with the required dependencies installed.

| Call | Behavior |
|---|---|
| `lc.json.read_lines(source, *, max_rows=None, max_line_bytes=DEFAULT, large_string_cache=False, formats=None)` | `source` is exact `bytes` (reusable) or an iterable of exact `bytes` chunks, such as a binary file iterated with `iter(partial(f.read, n), b"")` (one pass). Returns an `NdjsonReader[NdjsonSettings]`. |
| `validate`, `normalize`, `check_support`, `estimate_workspace` | The [common interface](../READERS.md#common-interface). `normalize` returns a fresh list of dicts, as `lc.json.read` does. No `check_schema`. |
| `licanius_api.json` and `licanius.json` | Proposed public exports are `read_lines`, `NdjsonReader` and `NdjsonSettings`. The JSON model family applies to both readers. |

**Agreed direction.** Ship the reader in `licanius.json` under the existing `licanius[json]` extra, not as a new distribution. It reuses the same scanner, model family and conversions. A separate wheel would link the same parser twice and add eight native artifacts for no isolation benefit.

## Line rules

- A record is one complete JSON value terminated by LF. Accept CRLF by stripping one CR before LF. A missing final newline is allowed.
- Reject a UTF-8 byte order mark and any empty or whitespace-only line, except that one final newline ends the document. Strict JSON Lines has no blank records, and allowing them would make row numbers differ from line numbers.
- `row` is the zero-based line number. Because blank lines are rejected, it is also the record index.
- A line that is not valid JSON, has trailing content after the value or repeats a decoded key gives one `invalid_json` at row scope and no other findings for that row. This needs a new row-scope use of the existing `invalid_json` code in the [diagnostic catalog](../READERS.md#diagnostic-definitions-and-lazy-formatting), not a new code.
- A valid JSON value that is not an object gives `invalid_row`, as in a JSON array.
- A line longer than `max_line_bytes` raises `LimitExceededError`. A blank line, a BOM, invalid UTF-8 outside a string and a producer error raise `JsonDocumentError` or `ProducerError` with no report. These make the line structure itself unreliable.
- Chunk boundaries may fall anywhere, including inside a UTF-8 sequence or between CR and LF. Results never depend on chunking.

## Diagnostics and resources

Findings inside a line follow the JSON reader exactly, with the same paths and order. Order is by row, then field order. Ordered dataset rules and exact summaries follow their own phases for JSON.

Scratch is bounded by one line, not by the document. Reserve `max_line_bytes` of line buffer before the first pull. Normalized output is charged as rows arrive and discarded on failure.

## Testing and gates

- **Parity.** For valid lines, compare every JSON conformance fixture as an array and as JSON Lines. Require identical reports and output, with rows equal to array indices.
- **Line structure.** LF, CRLF, lone CR, no final newline, two final newlines, blank lines at the start, middle and end, BOM and whitespace-only lines.
- **Malformed lines.** Truncated, trailing comma, trailing content, duplicate keys, non-object values and invalid UTF-8 inside and outside strings, at the first, middle and last lines, at caps 0, 1 and above the total.
- **Chunking.** Every split position of a small fixture, one-byte chunks and chunks larger than the document. Line limit exact fit and one byte over.
- **Lifecycle.** One-pass streams consumed once, reuse rejected, cleanup on producer failure and early exit.
- **Performance.** 1M lines against the same data as a JSON array through `lc.json.read`, report-only and with output, with workspace and RSS reported separately.

Gates: N1 line rules and diagnostics, N2 parity and chunking, N3 resources and lifecycle, N4 distribution through the JSON wheel, N5 performance, plus [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase).
