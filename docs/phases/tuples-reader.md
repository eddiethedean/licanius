---
tags:
  - Planned work
search:
  boost: 0.25
---

# Future phase — tuples reader

**Unscheduled proposal.** Part of the [reader API follow-ups](../../ROADMAP.md#reader-api-follow-ups). Version, implementation and release approval are pending.

**Goal.** Validate positional rows, such as database cursor results and `csv.reader` output, without building a dict per row. One header names the positions for the whole source.

**0.13 baseline.** `lc.records.read` reads exact dicts. A caller with tuples must zip each row with a header first, which allocates a dict per row and hides arity errors.

```python
import licanius as lc

class Order(lc.ValidationModel):
    order_id: int
    quantity: lc.Field = lc.Int64().where(lc.Gt(0))

rows = [(1, 2), (2, 0), (3,)]
report = lc.records.read_tuples(rows, header=("order_id", "quantity")).validate(Order)
assert [(e.row, e.field, e.code) for e in report.errors] == [
    (1, "quantity", "lower_bound"), (2, "quantity", "missing_field"),
]

cursor.execute("SELECT order_id, quantity FROM orders")
report = lc.records.read_tuples(cursor, header=[d[0] for d in cursor.description]).validate(Order)
```

## API

Apply [14E](0.14.md#installed-acceptance-matrix) to `licanius.records`. Verify `read_tuples()` through both `import licanius.records as reader` and the facade with the required dependencies installed.

| Call | Behavior |
|---|---|
| `lc.records.read_tuples(rows, *, header, max_rows=None, formats=None)` | `rows` is a list or tuple of rows (reusable) or any iterable (one pass). Each row is an exact `tuple` or `list`. `header` is a sequence of exact `str`. Returns a `TuplesReader[TuplesSettings]`. |
| `validate`, `normalize`, `check_support`, `estimate_workspace` | The [common interface](../READERS.md#common-interface). No `check_schema`. |
| `licanius_api.records` and `licanius.records` | Proposed public exports are `read_tuples`, `TuplesReader` and `TuplesSettings`. Use the existing native records provider and its cell decoders. |

The factory argument is `header`, not `names`, because `normalize(names=...)` already selects output names.

## Header and arity rules

- Resolve `header` against the model once, in the factory, using the [shared alias rules](../READERS.md#aliases-across-readers). A repeated header name, a non-string or an empty header raises `InvalidOptionError` before any row is read.
- Header name findings are schema scope with `row=None`, as in the [columns reader](columns-reader.md#api): `missing_field` for a required field with no position, `duplicate_field`, `forbidden_name` and, with `extra="forbid"`, `extra_field`. Any schema finding ends the operation before the first row is pulled.
- A row shorter than the header gives `missing_field` at field scope for each required field whose position is missing. Optional fields beyond the end are absent.
- A row longer than the header gives one `extra_field` at row scope, whatever the model's `extra` policy, because the extra cell has no name.
- A row that is not an exact tuple or list gives `invalid_row`.
- `row` is the zero-based position in `rows`.

## Output and resources

`normalize` returns a fresh list of dicts keyed by the selected output names, as records does. Positional output is out of scope because the dict form is what the model describes. Charge output as rows arrive. Header resolution is retained per reader. No per-row dict is built during validation.

## Testing and gates

- **Parity.** For every records fixture, compare with the same rows as tuples under a header. Require identical reports and output, except for the header-level findings above.
- **Header.** Duplicates, aliases, Python names with `allow_name=False`, excluded fields, extra policies and the empty header.
- **Arity.** Short, long and empty rows at the first, middle and last positions, mixed lists and tuples, subclasses and dicts as rows.
- **DB-API.** A `sqlite3` cursor as a one-pass source, with cleanup when validation stops early.
- **Performance.** 1M rows as tuples against the same data as dicts through `lc.records.read`, and against a caller zipping each row into a dict first.

Gates: T1 header and arity rules, T2 parity, T3 lifecycle and output, T4 distribution in the records wheel, T5 performance, plus [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase).
