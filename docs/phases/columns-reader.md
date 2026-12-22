---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.14 — columns reader

**Scheduled for [0.14.0](../../ROADMAP.md#0140--portable-validation-contracts) by [ADR-047](../DECISIONS.md#adr-047--2026-12-19--ship-the-columns-reader-in-014).** The candidate includes the reader. Release qualification is in progress. Adding a required dependency to the `licanius` facade changes the [0.13 package graph](../READERS.md#distribution-and-migration).

**Goal.** Validate and normalize one Python mapping of column names to equal-length sequences of values. `lc.records.read` reads a list of row dicts. `lc.columns.read` reads the same data turned on its side, with no transposition by the caller and no PyArrow dependency. For matching column names, the same model gives the same cell findings on both readers. The columns reader checks source shape and names once before scanning rows.

**0.13 baseline.** Base this work on the installed 0.13 reader API, [protocol 2](../READERS.md#generating-adapter-payloads) and the five-distribution layout. The facade requires `licanius-api` and `licanius-records`. `licanius-records`, `licanius-json` and `licanius-arrow` share `licanius-engine`, `licanius-pyo3` and the private provider pattern. `scripts/check_adapter_only_install.py` checks each adapter installed alone. Ordered dataset rules on records follow [their own phase](record-dataset-rules.md). Columns inherits whatever records supports at its release.

```python
import licanius as lc

class Order(lc.ValidationModel, extra="ignore"):
    order_id: int
    quantity: lc.Field = lc.Int64().where(lc.Gt(0))

data = {"order_id": [1, 2, 3], "quantity": [2, 0, "4"], "trace": ["a", "b", "c"]}
with lc.columns.read(data) as orders:
    strict = orders.validate(Order)
    assert [(e.row, e.field, e.code) for e in strict.errors] == [
        (1, "quantity", "lower_bound"), (2, "quantity", "type_mismatch"),
    ]
    report, result = orders.normalize(Order, coerce=True)
    assert result is None and report.error_count == 1  # Row 1 still fails Gt(0)

data["quantity"][1] = 1
report, result = lc.columns.read(data).normalize(Order, coerce=True)
assert report.valid and report.rows_examined == 3
assert result == {"order_id": [1, 2, 3], "quantity": [2, 1, 4]}
assert data["quantity"] == [2, 1, "4"]  # Source unchanged
```

## API

| Call | Behavior |
|---|---|
| `lc.columns.read(data, *, max_rows=None, formats=None)` | Returns an `lc.columns.Reader[lc.columns.Settings]`. `data` must be an exact `dict`. Anything else raises `UnsupportedInputError` in the factory. The reader is reusable and reopenable because the mapping can be read again. |
| `reader.validate`, `reader.normalize`, `reader.check_support`, `reader.estimate_workspace` | The [common interface](../READERS.md#common-interface), unchanged. `check_support` and `estimate_workspace` never touch the mapping. No `check_schema`. A schema query returns an unsupported reason, as on records and JSON. |
| `lc.columns.Reader`, `lc.columns.Settings` | Defined in `licanius_api` beside the other reader bases and re-exported. Custom readers subclass `lc.columns.Reader` and implement `open_source()`, as for [any reader](../READERS.md#writing-a-reader). |
| `licanius_api.columns` and `licanius.columns` | The exports are `read`, `Reader`, `Settings` and `Model`. The native provider lives in `licanius.columns`. |

`lc.columns.Settings` has `max_rows: Size | None` and `formats: Formats | None`, with the same meaning as `lc.records.Settings`. Settings follow the [settings rules](../READERS.md#reader-settings) unchanged.

**Keys and values.** Each key must be an exact `str`. Each value must be an exact `list` or `tuple`. A non-string key, another sequence type, a generator, a NumPy array or a nested mapping in column position raises `UnsupportedInputError` at the start of a pass and publishes no report. Use `lc.arrow.read` for NumPy or Arrow buffers. Cells use the [exact Python domains](../READERS.md#canonical-layouts-and-adapter-boundaries) of the records reader. A nested model cell is an exact dict and a list cell is an exact list, as in a record.

**Names.** Resolve the top-level keys once per pass, before reading cells. Use the [shared alias rules](../READERS.md#aliases-across-readers) and records precedence. For each active field in model order, take only the first applicable row of this table.

| Condition | Single outcome for this field |
|---|---|
| The disabled Python spelling is present (`allow_name=False` on an aliased field) | `forbidden_name`, even if accepted spellings are present or extras are ignored |
| Two or more distinct accepted spellings are present | `duplicate_field`, once regardless of how many spellings matched |
| No accepted spelling is present | `missing_field`, including for a nullable field |
| Exactly one accepted spelling is present | Bind that column |

For a duplicate, set `source_name` to the second present spelling in declaration order (primary alias, alternatives in `accept` order, then the Python name if enabled). This only selects diagnostic context. Never pick a winning column. For a forbidden name use the Python spelling, and for a missing field use `None`. Set `source_index=None` for this mapping.

For undeclared keys and excluded spellings, apply the model’s extra policy or the excluded field’s explicit `if_present` override. Skip ignored keys. After active fields, emit one unbound `extra_field` per forbidden key, sorted by full source name in Unicode code point order. Never recount an active spelling as an extra. Compare before truncation and retain only the bounded prefix within reserved workspace.

Any name finding ends the operation at stage `metadata` with zero examined rows and no cell access. All name findings have schema scope and `row=None`. Keep the exact count and any requested summary independent of the detail cap and insertion order. Nullability permits a cell containing `None`. Nested dictionaries inside cells keep records semantics.

**Normalization output.** `normalize` returns a fresh `dict` of fresh `list` columns. Keys follow the model's field order and the selected [output names](../READERS.md#output-names-and-round-trips). Excluded and ignored columns are dropped. Nested cells are fresh dicts and lists built exactly as records builds them. Apply the [shared component charges](../READERS.md#default-budgets-and-output-accounting) to the actual output shape before each allocation or growth step. Charge the outer dictionary and its emitted keys once, one list per emitted column, each list slot and each cell recursively against `max_output_bytes`. An invalid or unsupported operation returns `(report, None)`. An operational failure raises and discards provisional output. Use `names="python"` by default or `names="alias"` for primary aliases recursively. Never emit input-only alternatives. Reject `names="auto"` before acquisition.

**Conversions and formats.** `coerce=True` uses the records conversion rules for each cell. `formats` binds embedded JSON per field exactly as records does, including defaults, overrides and `invalid_json`. Embedded JSON parsing uses the shared engine code linked into this wheel. No import of `licanius_json` and no Python callback per cell.

## Equal-length rules

Every column in the mapping has the same length. That length is the row count of the pass. The rule is a property of the source, not the model.

- Check every value in mapping order, including columns the model ignores or excludes. A model that reads two columns cannot make a mapping with a short third column valid.
- The first value's length is the expected length. Report the first column whose length differs. Never scan rows when lengths differ.
- A mapping with no keys has zero rows. Validation then gives only the name findings for required fields.
- Check lengths once per pass after acquisition and before any cell access. A caller may change a reusable mapping between passes, so a later pass checks again.
- Keep the exact source dict alive for the whole pass. It owns strong references to every column. Pin each flat sequence while scanning it. The general kernel also holds an ordered list of references. Callers must keep the mapping and sequences stable during the pass. Use checked indexing and raise `ProducerError` on a failed read without publishing a report or output.

**Agreed direction.** Unequal lengths raise `ColumnLengthError`, a new subclass of `LicaniusError` and `ValueError`. It carries the bounded column name, the expected length and the actual length. It never includes cell values. This follows the rule that [malformed top-level documents raise](../READERS.md#schema-checks-and-raising-errors), like `JsonDocumentError`. A ragged mapping is not a table, so it has no rows to report against. No report is published. `raise_for_errors()` is unchanged.

Rejected alternative: a new schema-scope diagnostic code. It would grow the [diagnostic catalog](../READERS.md#diagnostic-definitions-and-lazy-formatting) for one adapter, make the outcome depend on columns the model ignores, and give records and JSON no matching finding.

**Limits.** `max_rows` applies to the common length. A longer mapping raises `LimitExceededError` before any cell is read. This replaces the records end probe, because the row count is known up front. The normalization row ceiling and the [default budgets](../READERS.md#default-budgets-and-output-accounting) apply as they do for records.

## Row indices in diagnostics

`ValidationIssue.row` is the zero-based position in the column sequences. It is the same value that `lc.records.read` reports for the transposed rows. Use these rules for every scope:

| Scope | `row` | `field` and path |
|---|---|---|
| Schema (column names) | `None` | The Python field name, or `None` for an unbound column. Never the cell position. |
| Field (a cell) | Position in the columns | The Python field path, the same as records |
| Item (a list element in a cell) | Position in the columns | Field path plus item index, the same as records |
| Row (row predicates, nested row findings) | Position in the columns | As records |
| Dataset, once [record dataset rules](record-dataset-rules.md) ship | Position where the rule fails | As records |

Order data findings by row, then by field order, then by path, exactly as records does. This order holds even if a later optimization scans column by column. The order never depends on the order of keys in the source mapping. A `max_rows` or budget failure carries no row index.

## Engine and adapter design

- Add the `licanius-columns` crate with the `_columns_native` module and a `licanius_columns._provider` protocol 2 provider. Bind `RecordPlan`-equivalent plans in this wheel. Never pass native handles between wheels.
- Move the records cell decoders in `rows/exact.rs`, `rows/scalar.rs`, `rows/text.rs` and `rows/nested.rs` into a shared module so both wheels link the same code. Use `licanius-pyo3` or a feature of `licanius-engine`, whichever avoids a PyO3 dependency in the engine. Records output and diagnostics must not change. Prove it with the existing records suites before adding columns.
- Finish column metadata validation before allocating native scan workspace. On success, keep only the column binding and the bounded row scratch. Reserve the maximum of the metadata and scan phases. The scan can omit top-level extra-key storage after validating all source names. Nested scan scratch still covers deferred extras inside cells.
- After name and length checks, flat scalar models without predicates or embedded formats scan one sequence at a time. Keep the earliest findings by (row, field) in a bounded max-heap and sort that prefix in place. Count all failures and summary entries. Charge each accepted scalar before appending it to private output. Stop output growth on a failure or exhausted budget and finish validation.
- Other calls scan in row order. Read one private, exact-size list of cells per row and reuse it for canonicalization and converted values. Only nested dictionaries need native dictionary slots. The root fields and row predicates run in declaration order.
- Add `"columns"` to the provider discovery in `licanius_api._providers`. Missing `licanius.columns` in a facade install raises the same reinstall error as missing records.
- Columns preparation checks the same capability matrix as records. A feature records rejects, columns rejects with the same unsupported reason, before acquisition.

## Packaging

Apply [14E](0.14.md#installed-acceptance-matrix) to the coordinated release. Verify `import licanius.columns as columns` with `import licanius.api as api` in an isolated direct install. The shared API wheel supplies the public module and the columns wheel supplies the native provider.

| Distribution | Required Licanius dependencies | Change |
|---|---|---|
| `licanius.columns` | `licanius.api` | New native adapter, built for the same eight targets with the stable ABI and abi3 tags |
| `licanius` | `licanius.api`, `licanius.records`, `licanius.columns` | Adds the required pin. Exposes the `columns` module. Native providers load on demand |
| `licanius.api` | None | Adds the `columns` module, `ColumnLengthError` and the provider name |

Pin every internal dependency to the same release. Ship `py.typed` and license files as the other adapters do. A direct `licanius.columns` install works without the facade or any sibling adapter. Updates:

- `pyproject.toml` adds `licanius.columns==0.14.0` to `dependencies`.
- `Cargo.toml` adds the crate to the workspace members.
- `scripts/build_adapter_wheels.py` and `scripts/adapter_release.py` add the adapter. The release check requires exactly `licanius.api`, `licanius.records` and `licanius.columns` as the facade's required pins.
- `scripts/check_adapter_only_install.py` accepts `columns`. It checks distribution metadata for the absence of sibling adapters, the facade and PyArrow. It validates `{"order_id": [1], "quantity": [0]}` and expects `[(0, "quantity", "lower_bound")]`, then checks constrained `lc.columns.Settings`.
- [RELEASING.md](../RELEASING.md) inventory changes from 34 to 43 artifacts: 2 pure wheels, 32 native wheels (four adapters on eight targets), 6 source distributions and 3 Cargo archives. `licanius.columns` is a new PyPI name. Verify name ownership and publisher access before release authorization.

**Upgrade.** Upgrading `licanius` pulls in `licanius.columns`. Verify an upgrade from the previous release's pinned artifacts and a downgrade that leaves no stale provider.

## Testing

Author expected reports independently of production compilation and execution. Then require transposition parity as an extra check, not as the oracle.

- **Transposition parity.** Classify every records fixture. Compare losslessly transposable rows with a common, schema-valid set of exact string keys against `lc.records.read(rows)`. Give each reader sufficient workspace and output budget for its own representation. Require identical status, stage, counts, ordered `(row, field, path, code)` tuples and normalized output after transposing back. Cover caps 0, 1, 100 and above the total.
- **Separate expectations.** For column name errors use the schema findings above, with no cell scan. Test empty mappings and named empty columns independently. Record why a fixture has no equivalent column source, including varying keys, malformed rows and nonempty sequences of empty dictionaries. Never insert nulls for missing keys or drop extra keys to force parity. Keep the original records tests.
- **Equal lengths.** Equal, empty, zero-key, one-key and many-key mappings. A short or long column first, last, ignored, excluded and with an alias. Check the reported column and lengths. Check no cell is read, no report or output is published and the reader stays usable. Change a reusable mapping between passes.
- **Source types.** Exact dict and subclass, non-string and `str` subclass keys, list, tuple, list subclass, range, generator, NumPy array, `array.array` and mapping values. Require explicit rejection with bounded messages.
- **Names.** Every row of the name table, with missing nullable columns, aliases, `allow_name=False`, excluded fields, `extra` modes, `if_present` and nested models. Check no row scan on any schema finding.
- **Row indices.** First, last and middle rows. Nested fields, list items, row predicates and embedded JSON at the same rows. Shuffle key order in the source and require the same report.
- **Normalization.** Strict and converted output, both output name modes, rejection of unknown modes, nested and embedded values, source immutability, fresh containers and output after the reader closes. Test exact-fit and one-byte-short `max_output_bytes` independently for each output shape. Late failure in the last row leaves no output.
- **Limits and lifecycle.** `max_rows` at, below and one above the length. Workspace exact fit and one byte short. The [session traces](0.13.md#p04--session-ownership-and-custom-sources) for the reusable built-in and a custom `lc.columns.Reader`.
- **Typing.** mypy `--strict` and Pyright on the factory, settings, custom subclass and returned output type. The same class identities with each adapter imported first.
- **Rust.** Unit tests for the shared cell module run from both crates. Records results unchanged after the move.

### Alias acceptance cases

For an integer field `x` declared with `.alias("X", accept=("legacy", "old"))`, use equal-length columns. Repeat each case in every key order with caps 0, 1, 100 and above the total. Verify the same results for the class and loaded contract.

| Present keys | Exact count | Code | `source_name` |
|---|---:|---|---|
| `X`, `legacy`, `old` | 1 | `duplicate_field` | `legacy` |
| `old`, `legacy` | 1 | `duplicate_field` | `old` |
| `x`, `X`, `legacy`, `old` | 1 | `forbidden_name` | `x` |
| `x` alone | 1 | `forbidden_name` | `x` |
| `x`, `X` with `allow_name=True` | 1 | `duplicate_field` | `x` |

Add a second required field `y` after `x`. With keys `z`, `old`, `a`, `X` and forbidden extras, expect four findings in order. First comes `duplicate_field` for `x` (source `old`), then `missing_field` for `y`, then `extra_field` for `a` and `z`. Shuffle the keys and verify the same prefix at every cap. Cap 3 retains only the first extra and cap 4 retains both. At cap zero the summary still counts both extras when requested.

### Output budget acceptance cases

For one integer field `x` with values 1 and 2, compute each limit independently using the Python container and scalar charges. These are accounted output bytes, separate from managed workspace and process memory.

| Normalized output | Byte calculation | Exact fit | One byte short |
|---|---|---:|---:|
| Records `[{"x": 1}, {"x": 2}]` | `64 + 2 × 8 + 2 × (64 + 48 + 1 + 32)` | 370 | 369 |
| Columns `{"x": [1, 2]}` | `64 + 48 + 1 + 64 + 2 × (8 + 32)` | 257 | 256 |

At each exact fit require successful normalization. One byte short must raise `LimitExceededError` without partial output. At 257 bytes the columns reader succeeds and the records reader raises. At 370 bytes both succeed and transposing the columns back gives the records output. Repeat the independent boundary checks with an aliased key of different UTF-8 length, empty columns and nested cells.

## Performance

Compare on the same host and release build. Do not claim speedups for unmatched work.

- Primary case: the 1M-order flat model from 0.13 with one failure every 4,096 rows, as columns, as records and as an Arrow table built from the same lists. Include the transposition a caller would otherwise write before `lc.records.read`.
- Clean and dense-failure controls. Narrow and wide schemas. Strict and converted. Validation and normalization timed separately.
- Report managed workspace, output bytes and sampled RSS separately at 100K, 1M and 5M rows. Columns must not reserve more workspace than records for the same model.
- Measure import time of `licanius` before and after the new required dependency.


### Flat scan and normalization

Specialize strict validation for long lists and tuples of range-checked Int64
and Float64 fields. The scan advances over accepted built-in numbers and
passes each miss to the regular checker. After a short run of accepted values
it checks one block through the regular path before trying again. Both paths
preserve exact counts and row-major diagnostic order. Keep each borrowed
Python reference inside one checked read under the GIL and use owned
references in free-threaded builds.

When flat normalization validates a text cell, carry the measured UTF-8 byte
length to output accounting. Keep the source string immutable and avoid
populating its UTF-8 cache.

### Managed workspace status

Compare the full peak with records for the same schema, operation, conversion, summary and diagnostic cap. Include both the selected column binding and any row scratch. The total must fit the records reservation. [Measurements](../releases/0.14.0.md#columns-workspace-and-the-original-c6-limit)

| Component | Managed bytes |
|---|---:|
| Flat scalar cursor and binding | 480 |
| Flat row scratch and conversion slots | 0 |
| General kernel column binding | 224 + 8 × active fields |
| General kernel ordered row | 64 + 8 × active fields |
| Metadata peak | Binding + 96 × diagnostic cap, plus 96 × (active fields + 1) with summaries |

Flat scans reuse the reserved diagnostic vector for the heap. The general kernel replaces the root dictionary slots with its two lists. Both paths read Unicode code points directly, eliminating the inline 128-code-point buffer. The peak is the larger of metadata and the scan, including binding and row scratch.

Check the itemized reservation for each phase, including exact fit and one byte short. Keep the reservation independent of row count. Output stays subject to its separate byte ceiling. For embedded formats, also measure the decoder workspace under matched payloads because its peak depends on the input.

## Release gates

These gates are part of 0.14 as [14D](../../ROADMAP.md#0140--portable-validation-contracts). Apply [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase) to the whole release. A 0.14 contract artifact loads in a columns-only installation the same way it loads in a records-only one.

| Gate | Evidence required |
|---|---|
| C1 — API and typing | Factory, reader, settings and family model exported from `licanius.columns` and `licanius_api.columns` with one identity. Typing results above. |
| C2 — equal lengths and names | All length and name checks, including [alias cases](#alias-acceptance-cases). Verify the documented exceptions, precedence, exact counts and stable capped order before cell access. |
| C3 — diagnostics and parity | Independent oracle results, classification of every records fixture and parity for each losslessly comparable case with sufficient budgets. Row indices and order as specified. |
| C4 — normalization, ownership and limits | Output shape, [per-representation byte limits](#output-budget-acceptance-cases), atomicity, source immutability and lifecycle traces. |
| C5 — distribution | The [14E matrix](0.14.md#installed-acceptance-matrix) passes. Wheels for all eight targets. Columns-only install check passes. Facade, extras and upgrade matrix pass on CPython 3.11–3.14. Artifact inventory and release tooling updated. |
| C6 — performance | Matched results above with no records regression from the shared cell module. |

## Out of scope

- One-pass or chunked column sources, such as an iterable of column mappings.
- NumPy, pandas, Polars and buffer-protocol columns. Use the Arrow reader.
- A columns representation for JSON. JSON keeps its array of objects.
- Column-level constraints that need no row, such as a declared row count.
