# Upgrade Licanius

Pin the installed version and compare reports on representative input before changing a production pipeline. [Changelog](../../CHANGELOG.md) · [Compatibility policy](COMPATIBILITY.md)

| Upgrade | What to review |
|---|---|
| 0.20.0 to 0.21.0 | [Add native CSV and review parser differences](#upgrade-to-021). |
| 0.19.0 to 0.20.0 | [Check extension placement and storage](#upgrade-to-020). |
| 0.18.0 to 0.19.0 | [Check encoded layouts, stored values and visit limits](#upgrade-to-019). |
| 0.17.0 to 0.18.0 | [Review ignored maps, logical visits and contract compatibility](#upgrade-to-018). |
| 0.16.0 to 0.17.0 | [Check ignored Arrow columns and contract compatibility](#upgrade-to-017). |
| 0.15.0 to 0.16.0 | [Update diagnostic handling and reader options](#upgrade-to-016). |
| 0.14.0 to 0.15.0 | [Upgrade Python packages together](#upgrade-to-015). |
| Adding Node.js 0.15.0 | [Define a Node schema](NODE.md) or [reuse a Python export](CONTRACTS.md#load-in-nodejs). |
| 0.13.0 to 0.14.0 | [Upgrade the package set and adopt dotted imports](#upgrade-to-014). |
| 0.12.2 to 0.13.0 | [Move schema-first calls to readers](#upgrade-to-013). |
| Partial 0.12.0 publication to 0.12.2 | [Install the complete adapter set](#upgrade-from-the-partial-0120-publication). |
| 0.11.0 to 0.12.2 | [Select format adapters and handle unsupported reports](#upgrade-from-0110). |
| 0.10.0 to 0.11.0 | [Check ordered Arrow datasets and reuse model fields](#upgrade-from-0100). |
| 0.9.0 to 0.10.0 | [Add typed predicates and handle their findings](#upgrade-from-090). |
| 0.8.1 to 0.9.0 | [Opt into Arrow text conversion and exact host text conversion](#upgrade-from-081). |
| 0.7.0 to 0.8.0 | [Temporal and decimal validation and migration notes](../releases/0.8.0.md#upgrade-from-070). |
| 0.6.0 to 0.7.0 | [Nested validation and migration notes](../releases/0.7.0.md#upgrade-from-060). |
| 0.5.1 to 0.6.0 | [Move a decoded-record pipeline to flat JSON](#move-from-decoded-python-records-to-flat-json). Existing Arrow and Python-record method signatures are unchanged. |
| 0.5.0 to 0.5.1 | [Text-validation patch notes](../releases/0.5.1.md). |
| 0.4.0 to 0.5.0 | [Text, binary, and scalar constraints](../releases/0.5.0.md). |
| 0.3.0 to 0.4.0 | [Validate encoded Arrow columns directly](UPGRADE_04.md). |
| Earlier releases | [0.3.0 release record](../releases/0.3.0.md) and [0.1 to 0.2 migration](../releases/0.2.0.md#compatibility-and-migration-from-01). |

## Upgrade to 0.21

Keep existing model declarations and v1 contracts. Choose [the install for your input](INSTALL.md#native-csv). Upgrade all installed Licanius distributions together. For example, if you already use JSON and Arrow and want CSV, run `python -m pip install --upgrade "licanius[arrow,json,csv]==0.21.0"`. A standalone CSV installation needs only `licanius.csv` and its dependencies. For Node, use `npm install licanius@0.21.0`.

### Switch CSV parsers

If your pipeline currently uses Python's `csv.reader` or `csv.DictReader`, or Node's `csv-parse`, first decide whether you need decoded strings, checked rows or the original bytes. [Choose a Licanius output](CSV_RECORDS.md#choose-the-output).

| Current workflow | Python replacement | Node replacement |
|---|---|---|
| `csv.reader` or `csv-parse` arrays | `lc.csv.open_rows(data)` | `lc.csv.openRows(data)` |
| Read the first record separately as names | `lc.csv.open_rows(data, header=True)` | `lc.csv.openRows(data, { header: true })` |
| `DictReader` or `columns: true` followed by schema checks | `reader.open_valid_rows(Order, coerce=True)` | `order.openValidCsvRows(data, { coerce: true })` |
| Inspect only rejected rows | `reader.open_invalid_rows(Order, coerce=True)` | `order.openInvalidCsvRows(data, { coerce: true })` |
| Route good and bad rows from the same pass | `reader.open_csv_events(Order, coerce=True)` | `order.openCsvEvents(data, { coerce: true })` |

Here `reader = lc.csv.read(data)`, `Order` is a Python model and `order` is a Node model or compiled plan. Supply UTF-8 bytes, a Python path or a Node `{ path }` object. Open Python streams in a `with` block and consume Node iterators with `for await`. Positional readers deliver arrays of strings. Specifying a header separates the names and leaves the remaining rows positional. Use a string field to preserve an identifier such as `001`.

The valid-row iterator yields accepted typed rows. The invalid-row iterator yields only rejections. The [event iterator](CSV_RECORDS.md#route-accepted-and-rejected-orders) yields both in source order. Branch on `event.kind` before reading `event.row` or `event.errors`. All three use the same validation decisions, even with a global detail cap of zero.

Compare these cases on a representative file. The parser columns below describe CPython 3.11 defaults and `csv-parse` 6.1.0 defaults, with `columns: true` where indicated. Custom parser options can change these outcomes.

| Input | Python `csv` | Node `csv-parse` | Licanius |
|---|---|---|---|
| First record | `reader` returns it. `DictReader` takes names from it. | Arrays include it. `columns: true` takes names from it. | Positional reads include it. Model operations use it as the header unless you supply names. |
| Duplicate header `id,id` with data `1,2` | `DictReader` keeps the last value for `id`. | `columns: true` keeps the last value for `id`. | Validation and normalization report duplicate names before data. Checked streams fail before delivery. |
| Short record after a two-column header | `reader` returns a shorter list. `DictReader` supplies `None` for missing values. | Inconsistent field counts raise an error by default. | Positional reads preserve width. Checked reads report `missing_field` for each missing bound cell, even when nullable. |
| Empty line between two-column records | `reader` yields an empty list. `DictReader` skips it. | The width mismatch raises an error by default. | An empty line is one empty field. Enable `skip_blank_lines` / `skipBlankLines` to skip it. |
| `NA` and `"NA"` | Both decode to the same string. | Both decode to the same string. | Positional strings match. With a configured `NA` null token, only the unquoted value becomes null on checked reads. |

Before switching production traffic, compare the following on both paths.

1. Compare decoded fields and header order with [Python preview](CSV_RECORDS.md#inspect-a-file) or [Node preview](NODE.md#inspect-a-csv-prefix). Set delimiter, quoting, escapes and BOM handling explicitly. Malformed CSV aborts a pass.
2. Compare typed values and rejected positions. Enable `coerce=True` or `coerce: true` for numeric text. Use normalization when every record must pass before you receive output.
3. Drain through EOF and compare final counts. Count rejected records separately from findings. For byte filters, compare the original header, quotes and line endings as well. A late error leaves final totals unavailable. Stage output until completion if the destination requires an atomic file.

To return to 0.20.0, remove `licanius.csv` and reinstall the matching earlier versions of all retained packages. Replace native CSV calls with your previous producer and rerun the comparison.

<a name="prepare-for-020"></a>
## Upgrade to 0.20

Upgrade both sides of [contract exchange](CONTRACTS.md) to at least 0.20.0 before sending the new `extension` type. The v1 envelope stays the same. Published 0.19 readers reject the new type. Existing plain declarations still reject tagged fields, even when storage types match.

1. Match the producer’s field name, [extension declaration](ARROW.md#canonical-extensions), storage and encoding order. Keep JSON text as text and UUIDs as 16 bytes. These declarations support strict Arrow checks only.
2. Check the [0.20 transport matrix](../releases/0.20.0.md#layout-support) before acquiring input. Supply [Node buffer descriptors](../NODE_API.md#direct-buffers-020) when a dictionary and extension share a field. IPC cannot carry their relative placement. For adjacent dictionaries without that ambiguity, use a compatible JS table or buffer descriptors.
3. Handle `invalid_json` and `invalid_tensor_shape` as data findings. A malformed parameter object or exhausted parser limit aborts the call. Allow for the parser reservation even on small inputs. Plans with JSON, Opaque or either tensor type reserve 7,405,568 bytes of managed workspace for metadata and parsing, plus scan and report space. Check the [measured examples](../phases/0.20.md#local-verification) if you set a budget below the 64 MiB default.
4. Size [logical visits](RESOURCES.md#logical-visits) across every selected field and batch. Any extension, even Bool8, activates the 16,777,216 default for sibling lists too. Include variable tensor data items and dimensions. Set `max_logical_visits` or `maxLogicalVisits` explicitly when needed. A larger workspace cannot raise the visit limit.

## Upgrade to 0.19

1. [Upgrade Python packages together](../releases/0.19.0.md#python). Upgrade contract consumers before sending dictionary text, encoded children or `encoding_chain`. Existing v1 declarations retain their meaning. A 0.18 reader can reject the new declarations even though the format version stays at 1.
2. Inspect the producer schema. Plain fields still require plain storage. Match widths and layer order at each field or item. Use [strict Arrow validation](ARROW.md#composed-storage) for new compositions. Check the [transport matrix](../releases/0.19.0.md#layout-support) before sharing a contract.
3. Check ignored columns and unused dictionary entries. Invalid present UTF-8, out-of-range keys and map keys resolving to null can abort a scan even with zero retained errors. Expect `UnsupportedInputError` in Python or `invalid_ipc` or `invalid_table` in Node. Unused values spend no logical visits and produce no rule findings.
4. Count repeated items when setting [logical visit limits](RESOURCES.md#logical-visits). A run covering 10 million two-item lists costs 20 million visits, exceeding the default of 16,777,216. Set `max_logical_visits` or `maxLogicalVisits` explicitly if you intend to allow that workload.
5. Check large shared schemas against the 4,096-entry expanded limit. Each layer counts at every use in a composed schema. Storage adds no diagnostic path segments. Allow for [additional IPC workspace](RESOURCES.md#ipc-dictionary-workspace) when testing production batches.

## Upgrade to 0.18

[Upgrade Python packages together](../releases/0.18.0.md#python). Upgrade contract consumers before producers. A 0.18 loader can read existing v1 contracts. A 0.17 loader rejects contracts containing any of the seven new tags.

**Check ignored maps before upgrading.** Even with `extra="ignore"` and a zero detail cap, a null map entry or key now fails the scan. For example, 0.17 could accept an ignored map whose key selected a Null union arm. Expect `UnsupportedInputError` in Python or `invalid_ipc` or `invalid_table` in Node. An inactive null arm is harmless. Repair the producer or remove the unused column before validation. A schema check cannot detect these values.

Keep ordinary `list[T]` and `lc.list(item)`. Choose the [Python](../API.md#arrow-collections) or [Node](../NODE_API.md#arrow-collections) declaration that matches the actual Arrow layout. Readers reject a width, sorted flag or variant mapping mismatch at the schema stage. Keep conversion, normalization and host-format validation on schemas without these declarations.

A strict scan selecting a new layout defaults to 16,777,216 visits across the whole call. Set `max_logical_visits` in Python or `maxLogicalVisits` in Node to an integer from 0 through 9,007,199,254,740,991. An explicit ceiling also applies to ordinary lists. Each list item, map entry or active union selection costs one visit, including null items and repeated references. A null list or map contributes no child visits. Empty batches and worker settings never reset the allowance. Exceeding it raises a limit error and discards the report.

Map paths use the local entry index followed by `key` or `value`. The sorted flag matches producer metadata. It does not verify ordering. Optional uniqueness checks compare integer, UTF-8 or binary keys exactly, including large offset strings and binary values. Each later occurrence produces `duplicate_key` after any key rule failure and before the value. The [additional managed reservation](RESOURCES.md#map-uniqueness) depends on map lengths.

A selected dense union requires strictly increasing offsets per type ID within each physical array slice. Gaps and nonzero starting offsets are valid. If a producer reuses or reverses offsets, write a fresh child slot for each occurrence in order. Projected-away unions retain the existing tag and bounds checks. Replaying a valid physical slot through a list view is allowed and can yield multiple findings.

## Upgrade to 0.17

[Upgrade the Python packages together](../releases/0.17.0.md#install). If you exchange contracts between services, upgrade consumers before producers. Version 1 contracts from 0.16 keep their meaning. A 0.16 loader rejects contracts declaring Null, Float16, fixed-size binary, binary views or UTF-8 views. A reader's text source mapping stays outside the contract.

### Check ignored Arrow columns

With `extra="ignore"`, a scan now checks storage before dropping extra columns. It applies no field rules to those columns. A source that passed in 0.16 can raise `UnsupportedInputError` in Python or `invalid_ipc` or `invalid_table` in Node.js. A successful metadata check alone cannot detect bad dictionary indices, union offsets or view references.

- Test representative slices, including nulls and nested columns. If a producer exports incomplete children, upgrade it or [select the required columns before export](ARROW.md#ignored-columns).
- Include ignored columns in performance tests. Checking each present view and validating UTF-8 in text views adds work. See the [measured cost of an ignored column](../releases/0.17.0.md#local-measurements). For a one-pass source, allow for [input-dependent workspace](RESOURCES.md#workspace-options) and reopen it after a failed scan.

### Choose the operation

Use the five new declarations for strict Arrow checks. Records, columns, JSON and normalized output schemas do not accept them. On Arrow JS tables, only Null, Float16 and fixed-size binary are available among these five. Use [IPC for views](NODE.md#convert-arrow-text-views).

For typed output from a text view, keep the flat target schema, specify `lc.arrow.Utf8View` in Python's `text_sources` or `'Utf8View'` in Node's `textSources`, and enable coercion explicitly. In Node, pass `operation: 'normalize'` to `checkSupport` or `estimateWorkspace` to check output support before reading input. The default operation checks validation only.

## Upgrade to 0.16

[Upgrade the matching packages together](../releases/0.16.0.md#install). Existing v1 contracts keep their format. Check support for the target reader before consuming a one-pass source.

- **Node diagnostics.** For `extra_field` on records, JSON and columns, replace `issue.path.at(-1)` with `issue.sourceName`. For an unexpected `zip` inside `address`, the path changes from `['address', 'zip']` to `['address']`. A root extra has path `[]`. The field and field index are null.
- **Node JSON.** A binary field no longer blocks parsing. Nullable binary accepts null. Other values give `type_mismatch`, and malformed documents now throw `invalid_json`. Handle exceptions separately from invalid reports.
- **Node records and columns.** Timestamps accept UTC or no zone. Other zones return `record_timestamp_timezone`. Use IPC for that layout. Encoded scalar storage requires a flat schema.
- **Python JSON.** Standalone arrays now support `options=lc.ValidationOptions(summarize=True)`. Check the completed report even if older code expected an unsupported result. Embedded formats remain unsupported with summaries.
- **Conversion.** Existing strict calls stay strict. Set `coerce` explicitly for supported conversions. When normalizing aliased inputs, choose alias output to revalidate against the same external-only schema.

## Upgrade to 0.15

Keep your existing imports, reader calls and version 1 contracts. Upgrade the facade and any optional adapters in one install. Include only the extras you use.

```bash
python -m pip install --upgrade --only-binary=:all: "licanius[arrow,json]==0.15.0"
python -m pip check
```

For [standalone installs](INSTALL.md), pin every installed Licanius adapter to 0.15.0 so they resolve the same `licanius.api`. Node.js can load existing 0.14.0 exports without regenerating them.

## Upgrade to 0.14

Upgrade every installed Licanius distribution together and regenerate your lockfile. The facade now installs records and columns. This command upgrades a facade installation that uses both optional formats.

```sh
python -m pip install --only-binary=:all: "licanius[arrow,json]==0.14.0"
python -m pip check
```

Include only the extras you need. If you use a direct Arrow producer without PyArrow, pin `licanius.arrow==0.14.0` directly. Standalone environments can upgrade just their installed adapters and the shared API. Hyphenated, underscored and dotted distribution requirements resolve to the same package. The dotted spelling also gives you the new public imports, such as `import licanius.records as records` and `import licanius.api as lc`. Existing facade and `licanius_api` imports still work. [Install options](INSTALL.md#standalone-adapters)

To downgrade, uninstall `licanius.columns` and pin the facade (if used) and every retained adapter to 0.13.0 in the same pip invocation. Pip selects the matching 0.13.0 API dependency. Use the 0.13 import paths again, run `python -m pip check` and verify the imports in a fresh interpreter.

## Upgrade to 0.13

Import `licanius as lc` and use `lc.records`, `lc.json` and `lc.arrow` for adapter-specific functions, classes and declarations. When installing an adapter without the facade, import `licanius_api as lc` and use the same namespaces. Compiled schemas describe the model. Create a reader for each source and pass the schema to its operations. For Rust C Data integrations, use `NestedSchema::arrow_import_schema` and `ArrowExecution::add_imported_batch` after checking the external schema and buffers.

0.13 replaces the schema-first calls with readers. Choose a reader for the source and pass it a model or a compiled schema. `validate` and Arrow's `check_schema` return a `ValidationReport`. `normalize` returns a report and its output. `check_support` returns a `SupportResult`, and `estimate_workspace` returns a `WorkspaceEstimate` or an `UnsupportedReason`. The old methods are removed without a compatibility period. [Reader design](../READERS.md) · [0.13.0 release notes](../releases/0.13.0.md)

Upgrade every Licanius distribution together. 0.13 adds the pure `licanius-api` package, which the facade and every adapter pin exactly. Regenerate your lockfile after installing.

```bash
python -m pip install --only-binary=:all: "licanius[arrow,json]==0.13.0"
```

| 0.12 call | 0.13 call |
|---|---|
| `schema.validate_row(row)` | `lc.records.read_one(row).validate(schema)` |
| `schema.validate_rows(rows, max_rows=n)` | `lc.records.read(rows, max_rows=n).validate(schema)` |
| `schema.coerce_rows(rows)` | `lc.records.read(rows).normalize(schema, coerce=True)` |
| `schema.validate_json(data, coerce=True)` | `lc.json.read(data).validate(schema, coerce=True)` |
| `schema.coerce_json(data)` | `lc.json.read(data).normalize(schema, coerce=True)` |
| `schema.validate_many(source, workers=4)` | `lc.arrow.read(source, workers=4).validate(schema)` |
| `schema.validate_arrow_text(source, text_sources=m)` | `lc.arrow.read(source, text_sources=m).validate(schema, coerce=True)` |
| `schema.coerce_arrow_text(source, text_sources=m, ...)` | `lc.arrow.read(source, text_sources=m).normalize(schema, coerce=True)` |
| `schema.check_schema(metadata)` | `lc.arrow.read(None).check_schema(schema, metadata)` |
| `schema.estimate_workspace(mode=...)` | `reader.estimate_workspace(schema, operation=..., coerce=...)` |
| `schema.check_support(adapter=...)` | `reader.check_support(schema, operation=...)` |
| `max_errors=`, `memory_budget=`, `summarize=` | `options=lc.ValidationOptions(max_errors=..., max_workspace_bytes=..., summarize=...)` |
| `lc.Column("name")` | `lc.Alias("name")`, plus `allow_name=True` to also accept the Python name |
| `lc.LargeUtf8`, `lc.Decimal32`–`lc.Decimal256`, `lc.Dictionary`, `lc.RunEndEncoded` | The same names in `lc.arrow`, on a model derived from `lc.arrow.Model` |
| `SchemaReport`, `SchemaIssue` | A metadata-stage `ValidationReport` and its `ValidationIssue` values |

Recompile the model under 0.13 with its original `predicates=` and `dataset_rules=` arguments, then pass that compiled snapshot as `schema`. Passing the class selects its default schema without rules supplied to a separate `compile()` call.

```python
import licanius as lc


class Allocation(lc.ValidationModel):
    quantity: int
    available: int


schema = Allocation.compile(predicates=(
    lc.RowPredicate("within_stock", lc.Compare(lc.FieldRef("quantity"), "<=", lc.FieldRef("available"))),
))
report = lc.records.read([{"quantity": 3, "available": 2}]).validate(schema)
assert report.error_count == 1 and report.errors[0].rule_id == "within_stock"
```

Review these behavior changes before switching.

- Rule references, `formats`, `text_sources` and diagnostic paths use Python names, even when a field has an alias. Aliased fields reject their Python name with `forbidden_name` unless `allow_name=True`.
- `normalize()` returns Python names by default. Pass `names="alias"` for output that revalidates against the same model.
- Normalized records are always fresh containers. 0.12 copy-on-write output could share unchanged dicts and lists with the input.
- Extra keys report `extra_field` at row scope with `source_name`. `report.workspace.managed_bytes` replaces `report.managed_bytes`, and `report.execution` holds worker and SIMD details.
- With multiple bases, the winning field declaration follows normal Python MRO. In 0.12 the first direct base that exposed a field supplied it, even when a later base overrode it.
- Records and JSON return an unsupported report for ordered dataset rules. In 0.13, JSON and calls with an embedded `formats` decoder also returned one for `summarize=True`. Standalone JSON supports summaries from 0.16.
- `normalize()` output is bounded by `max_output_bytes`, which defaults to `lc.DEFAULT_MAX_OUTPUT_BYTES` (256 MiB). A larger result raises `LimitExceededError` instead of returning. Pass a higher limit if your 0.12 pipeline normalized larger batches. [Output limits](RESOURCES.md#output-limits)
- JSON resolves aliases and projection during native parsing. Records resolve single-spelling aliases natively on flat scalar models without predicates or summaries. More complex naming, projection and embedded formats on records can require a Python pre-pass. Benchmark these routes before switching a hot path. JSON and Arrow return an unsupported report for an embedded format, including a model default. Clear the default with `formats={name: None}` only if it can be removed without crossing model families.
- Arrow-only declarations need a model derived from `lc.arrow.Model`. For a decimal that works on every reader, use `lc.Decimal(precision=p, scale=s)` instead of `lc.Decimal128(p, s)`.

<!-- typecheck -->
```python
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel):
    qty: Annotated[lc.Int64, lc.Ge(1)]


reader = lc.records.read([{"qty": 3}, {"qty": 0}])
options = lc.ValidationOptions(max_errors=1)
estimate = reader.estimate_workspace(Order, options=options)
assert isinstance(estimate, lc.WorkspaceEstimate) and estimate.required_bytes is not None
report = reader.validate(
    Order, options=lc.ValidationOptions(max_errors=1, max_workspace_bytes=estimate.required_bytes)
)
assert report.status == "invalid"
assert report.error_count == 1
assert report.errors[0].code == "lower_bound"

ordered = Order.compile(dataset_rules=(lc.Monotonic("order", lc.FieldRef("qty")),))
source = iter([{"qty": 3}])
stream_reader = lc.records.read(source)
decision = stream_reader.check_support(ordered)
report = stream_reader.validate(ordered, options=lc.ValidationOptions(max_errors=0))
assert report.status == "unsupported"
assert report.unsupported == decision.reason
assert report.error_count is None
assert next(source) == {"qty": 3}

try:
    report.raise_for_errors()
except lc.UnsupportedOperationError as exc:
    assert exc.report is report
else:
    raise AssertionError("Expected an unsupported operation")
```

An unsupported request leaves a one-pass source untouched, so you can hand it to another reader.

### Revalidate an embedded JSON value

Keep a model-level decoder that establishes a required JSON-family boundary.
A records reader passes an already structured value through that decoder.
For JSON or Arrow input, use a separate model for the native nested structure
when the records model requires the boundary.

<!-- typecheck -->
```python
import licanius as lc

class Details(lc.json.Model):
    quantity: int

class Order(lc.records.Model):
    payload = lc.Struct(Details).format(lc.json.JsonFormat())

report, row = lc.records.read_one({"payload": b'{"quantity": 2}'}).normalize(Order)
assert report.valid and row is not None
assert lc.records.read_one(row).validate(Order).valid
```

### Declare Arrow-specific types

Arrow-specific declarations are available in the shared API. Install the Arrow adapter to validate Arrow input or check its metadata.

```python
from typing import Annotated

import licanius as lc
import licanius.arrow as arrow


class Reading(arrow.Model):
    label: arrow.LargeUtf8
    zone: Annotated[lc.UInt8, arrow.Dictionary(lc.Int16)]
```

## Upgrade from the partial 0.12.0 publication

Use matching 0.12.2 versions of the interface and every adapter your application uses. If you installed the standalone 0.12.0 records wheel, the 0.12.2 interface replaces it through its exact dependency pin. The source archive repair shipped in 0.12.1. [Installation options](INSTALL.md) · [0.12.1 recovery record](../releases/0.12.1.md)

## Upgrade from 0.11.0

Licanius 0.12.2 installs the pure Python interface and native records adapter together. Select the extras that match your inputs and regenerate your lockfile. Use matching versions for all Licanius distributions.

| Inputs or output | Requirement |
|---|---|
| Exact Python dictionaries | `licanius` |
| Raw UTF-8 JSON | `licanius[json]` |
| PyArrow input or typed Arrow table output | `licanius[arrow]` |
| All three formats | `licanius[arrow,json]` |
| Direct Arrow C Data or C Stream producer | Matching `licanius` and `licanius-arrow` |

Test in a clean environment. For an offline installation of all three routes, place the four Licanius wheels for your platform and a compatible PyArrow wheel in your [verified wheelhouse](INSTALL.md#install-from-a-verified-wheelhouse).

```bash
python -m pip install --no-index --find-links ./wheelhouse 'licanius[arrow,json]==0.12.2'
```

In 0.12, the format-specific methods delegated to typed accessors and `estimate_workspace` took an explicit mode. The [0.12.2 migration guide](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/guide/MIGRATIONS.md#upgrade-from-0110) has the 0.12 example. In 0.13 use the reader calls in [Upgrade to 0.13](#upgrade-to-013).

Use `report.valid` when accepting data. An unsupported report has `error_count=None` and an empty `errors` tuple. Use `report.raise_for_errors()` to raise `ValidationError` for findings or `UnsupportedOperationError` for a capability gap. Both exceptions carry the report. A missing package raises `ImportError` and names its extra. Dropping an optional adapter leaves the other installed routes available after restarting the application.

The interface restores trusted reports saved with 0.11. Rendered paths now quote non-ASCII field names in brackets. Use the typed `issue.path` tuple when reading diagnostic coordinates programmatically. To roll back in a fresh environment, install your pinned 0.11.0 wheel. For an environment that already contains 0.12 adapters, remove the split distributions before installing the older version.

```bash
python -m pip uninstall licanius licanius-records licanius-json licanius-arrow
python -m pip install 'licanius==0.11.0'
```

[Adapter contract and method mapping](../ADAPTERS.md) · [0.12.0 release review](../releases/0.12.0.md)

## Upgrade from 0.10.0

In 0.13, add [ordered dataset rules](DATASETS.md) to a separate compiled schema and pass the ordered input to `lc.arrow.read(source).validate(schema)`. Use a schema without ordered dataset rules for Python records, JSON and Arrow text conversion. Recalculate the Arrow workspace budget with the new schema. Dataset checks run serially even when you request more workers.

When consuming diagnostics, read `rule_id` on field findings as well as non-field findings. A group bounds issue points to the group's last row and has no field index. A single row may have both a predicate failure and a dataset finding. Summaries combine rules that share a field index and code.

To move repeated fields into a [shared base model](SCHEMAS.md#share-fields-with-inheritance) while preserving an existing Arrow layout, follow these steps.

1. Move the common leading fields into a `ValidationModel` in their original order. Subclass it for each record type.
2. Repeat any `Alias`, constraints, nullability and storage markers you need when overriding a field. An override replaces the whole annotation.
3. Compile each subclass with its own rules. Check `schema.fields` for Python name order and use [`lc.arrow.read(None).check_schema(schema, metadata)`](../API.md#check_schema) to verify external names, order and physical types. Update `FieldRef` paths when Python field names change.

## Upgrade from 0.9.0

Existing calls to `Model.compile()` keep the default field rules. To add cross-field rules, pass a tuple of predicates and reuse the resulting schema. Strict validation is still the default. Explicit coercion checks predicates on successfully converted values. [Typed predicates](PREDICATES.md)

When enabling predicates, update any code that reads findings. A row predicate has an empty path and no field index. An item predicate points to the list item. Both include a `rule_id`, and their findings precede the affected scope's descendants. Check `truncated` when using retained findings to classify rows. Re-estimate workspace with the predicate-enabled schema and the options used in production. [Reports and diagnostic limits](RESOURCES.md)

## Upgrade from 0.8.1

Strict Arrow, Python and JSON validation keep their existing defaults. For an Arrow source that supplies numbers as strings, configure `lc.arrow.read(source, text_sources=...)` with Python field names and the exact source text layouts. Call `reader.validate(Model, coerce=True)` to check coercibility. Call `reader.normalize(Model, coerce=True)` for a typed table, with `max_batches` on the reader and `max_output_bytes` on the operation as needed. Keep shared source buffers stable for as long as output views use them. [Arrow text conversion](ARROW.md#explicit-arrow-text-conversion)

For Python and JSON, explicitly enable coercion to accept strings for Date32, naive or UTC timestamps, and supported fixed-scale decimals. Python datetime output requires whole microseconds. Check schema and token boundaries against representative input before replacing an existing parser. [Dates, timestamps, and decimals](COERCION.md#dates-timestamps-and-decimals)

## Move from decoded Python records to flat JSON

Use `lc.json.read(payload).validate(schema)` when you already have immutable UTF-8 bytes containing one array of flat objects. Use `lc.records.read(rows).validate(schema)` when an upstream decoder supplies dictionaries, when you need grouped failure counts, or when the application intentionally applies its own JSON decoding or framing policy.

For well-formed input with unique keys, compare exact counts and ordered findings on representative fixtures. The following example also exercises explicit normalization, token types, duplicate keys, framing, and caller limits.

~~~python
import json
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel):
    order_id: lc.UInt64
    quantity: Annotated[lc.UInt16, lc.Ge(1)]


schema = Order.compile()
payload = b'[{"order_id":9007199254740993,"quantity":3},{"order_id":2,"quantity":0}]'
before = lc.records.read(json.loads(payload)).validate(schema, options=lc.ValidationOptions(max_errors=1))
after = lc.json.read(payload).validate(schema, options=lc.ValidationOptions(max_errors=1))
assert (before.rows_examined, before.error_count, before.errors) == (
    after.rows_examined, after.error_count, after.errors
)
assert lc.json.read(payload).validate(schema, options=lc.ValidationOptions(max_errors=0)).error_count == 1

convertible = b'[{"order_id":9007199254740993,"quantity":"3"}]'
assert lc.json.read(convertible).validate(schema).errors[0].code == "type_mismatch"
assert lc.json.read(convertible).validate(schema, coerce=True).valid
report, normalized = lc.json.read(convertible).normalize(schema, coerce=True)
assert report.valid and normalized == [{"order_id": 9007199254740993, "quantity": 3}]
assert lc.json.read(payload).normalize(schema, coerce=True)[1] is None

fraction_token = b'[{"order_id":1,"quantity":3.0}]'
assert lc.json.read(fraction_token).validate(schema).errors[0].code == "type_mismatch"

duplicate = b'[{"order_id":1,"quantity":0},{"order_id":2,"quantity":3,"quantity":4}]'
assert json.loads(duplicate)[1]["quantity"] == 4
for bad_document, expected_code in (
    (duplicate, "duplicate_key"),
    (b'[]\n[]', "trailing_input"),
    (b'{"order_id":1,"quantity":3}', "invalid_framing"),
):
    try:
        lc.json.read(bad_document).validate(schema)
    except lc.JsonDocumentError as exc:
        assert exc.code == expected_code
    else:
        raise AssertionError("Expected a document error")

try:
    lc.json.read(payload, max_rows=1).validate(schema)
except lc.LimitExceededError as exc:
    assert (exc.limit_name, exc.limit) == ("max_rows", 1)
else:
    raise AssertionError("Expected a row-limit error")
~~~

The native API also applies fixed parser ceilings to keys, values, and per-record syntax. JSON normalization produces new dictionaries. Before replacing a decoder, verify its treatment of duplicate keys, malformed input, leading byte-order marks, numeric token kinds, and any pre-validation hooks. [JSON diagnostic reference](JSON_DIAGNOSTICS.md) · [Operator guidance](PRODUCTION.md)
