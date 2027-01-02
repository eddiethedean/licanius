# Troubleshooting and FAQ

## Node.js

Run `node -p "[process.version, process.platform, process.arch]"` and `npm ls licanius apache-arrow` in the application directory. On Linux check `node -p "process.report.getReport().header.glibcVersionRuntime"`. Compare the results with the [Node platform matrix](INSTALL.md#nodejs).

- **Installation or addon error.** For `unsupported_runtime` or `unsupported_platform` check the Node major line, CPU architecture and libc. For a missing native binary reinstall the package for the target runtime. Keep bundled `.node` files when deploying.
- **Table input fails.** Install the exact `apache-arrow@21.2.0` peer. For a `physical_type` finding check the actual vector type, especially dictionary-encoded strings. For an Int32 dictionary of UTF-8 strings, declare `lc.string().dictionary('int32')`. For plain `lc.string()`, build an explicit UTF-8 vector. Check `plan.checkSupport('table')` on the [complete model](../NODE_API.md#mixed-dictionary-schemas). Use IPC for runs and views.
- **JSON fails.** Wrap records in one array. If the schema is unsupported, Node returns before parsing. Otherwise duplicate keys and malformed syntax throw `invalid_json`. For `limit_exceeded` check the [fixed input limits](../NODE_API.md#fixed-input-limits). For `type_mismatch` check integer versus fractional tokens. Use BigInt for Int64 and UInt64 in JavaScript records.
- **No errors but the batch failed.** Inspect `status` before `errors.length`. An unsupported route has a null count. A capped invalid report can have an empty sample. See [report fields](../NODE_API.md#reports).

## CSV

- **Adapter missing.** Install [`licanius[csv]` or `licanius.csv`](INSTALL.md#native-csv). Importing the Python namespace alone does not establish that its native adapter is installed.
- **All quantities fail.** CSV cells start as text. Set `coerce=True` or `coerce: true` for numeric targets. Check [null tokens and quoting](CSV_RECORDS.md#dialect-and-limits) separately.
- **Header mismatch.** Check duplicate, missing and unexpected names. Validation and normalization report zero rows. Handle errors around the first filter read as well as creation.
- **Header mapping fails.** If Python raises `InvalidOptionError` or Node reports `invalid_options`, check that each [header map key](CSV_RECORDS.md#handle-failures) matches a source name after trimming and before renaming.
- **Malformed document.** Use Python `byte_offset` or Node `byteOffset` on `invalid_csv` to inspect the original bytes. A byte offset can differ from both a character index and a physical line number.
- **Missing totals.** Drain to clean EOF. On failure or early close, discard incomplete results. For Node, handle stream errors and await the consumer. [Failure handling](CSV_RECORDS.md#handle-failures)
- **Uneven Node throughput.** Time a full drain into a counting sink, then repeat with your destination using the same input and settings. Include the rejected tail and compare final counts and byte totals. A timer in a consumer loop can vary the drain time even on identical input. Use [writable backpressure](NODE.md#send-csv-to-a-slow-destination) to wait for capacity.

## pip reports no matching distribution

Check `python --version`, `python -m pip --version`, and `python -m pip debug --verbose` in the environment that runs your application. Compare its Python implementation, architecture, and wheel tags with [tested compatibility](INSTALL.md#tested-compatibility). Try installing Licanius alone first. This distinguishes a Licanius wheel mismatch from a PyArrow wheel mismatch.

If the Python-record install works, use it directly for dictionaries. For an intentional source build, follow the [contributor setup](../../CONTRIBUTING.md#local-setup-and-checks).

## ModuleNotFoundError for PyArrow

Install PyArrow using the same Python executable that runs the example. Confirm the import with `python -c "import pyarrow; print(pyarrow.__version__)"`. Use the [Python-record quickstart](QUICKSTART.md#python-records) on native Windows ARM64, or the [Arrow install command](INSTALL.md#arrow-tables-batches-and-streams) on a compatible platform.

## A subclass fails to compile or expects a different key

- **Missing alias or constraint.** Overriding `account: Annotated[int, Alias("account.id")]` with `account: int` changes the expected key to `"account"`. Repeat the alias and any constraints you want to keep. Use `FieldRef("account")` with or without the alias.
- **Duplicate source name.** If two inherited fields map to the same key, give one a distinct `Alias` in the child or exclude it with `ClassVar`.
- **Shadowed field.** Check every base for a value, method or property with an inherited field's name. Rename the conflicting member or declare a field override with an annotation and no default.

See [model inheritance](SCHEMAS.md#share-fields-with-inheritance) for examples and [the API reference](../API.md#model-inheritance) for declaration scope.

## An invalid metadata-stage report

For columns, check missing or conflicting field spellings and forbidden extra columns. The report contains schema findings with zero examined rows. If the source columns have unequal lengths, the call raises `ColumnLengthError` with the first mismatched column and both lengths. [Columns guide](COLUMNS.md#input-shape-and-names)

For Arrow, compare the source names, order, and physical types with the declaration. Inspect `lc.arrow.read(table).check_schema(Model, table.schema).errors` when metadata is available. A `validate` call on incompatible data returns the same issues with `report.stage == "metadata"`, and `raise_for_errors()` raises `SchemaMismatchError` for it. Look at `report.truncated` before treating the issue sample as complete.

A common case is an inferred Arrow `Int64` column against a Licanius `UInt64` declaration. If the signed representation is correct, use `Int64`. If the pipeline requires unsigned values, convert the producer data explicitly with range checks before validating it. Match the actual text or binary layout, including offset width, view type or fixed binary width. Check struct child order and the [list, map or union layout](ARROW.md#collections-and-unions). For encoded columns, match layer order, dictionary index type and run-end width. A dictionary of lists and a list of dictionary items require different declarations. [Worked Parquet example](PARQUET.md) · [Nested Arrow layouts](ARROW.md#nested-structs-and-lists) · [Encoded declarations](ARROW.md#encoded-columns)

If your schema expects `Struct<city: Utf8, postalCode: Utf8>` for `shipping_address` and your Arrow source reverses the two children, the report shows one `physical_type` issue for `shipping_address`. Compare `issue.expected_type` with `issue.actual_type` for the child order. The `field_order` code applies to reordered top-level fields.

## UnsupportedInputError or invalid_row

Use an Arrow table, batch, or stream with a compatible CPU Arrow export and a supported physical layout. Check offsets, present UTF-8, view descriptors and dictionary indices even in ignored columns and unused dictionary entries. A malformed entry can abort validation at `max_errors=0`. An unused entry that only fails a field rule contributes no findings. For a map, check whether a key resolves to null through a dictionary or union. Unsupported Arrow layouts can require explicit projection or conversion before validation. See the [Arrow input contract](ARROW.md#input-and-ownership) and [supported types](SCHEMAS.md#supported-types).

For Python records, pass exact built-in dictionaries with exact string keys, and exact lists for declared list fields. A malformed item inside an iterable produces an `invalid_row` report issue. A top-level string, bytes object, or dictionary passed to `lc.records.read(rows).validate` raises `UnsupportedInputError`. Use `lc.records.read_one(row).validate` for one record. [Python record shape](ROWS.md#shape-and-ordering)

A schema with `dataset_rules` requires strict Arrow input. Use `validate` for a report. Use `normalize` for PyArrow output only when all fields support it. [Composed encodings](ARROW.md#composed-storage) support strict validation and schema checks only. Compile a second schema without dataset rules for records, columns, CSV, JSON or explicit text conversion.

## A sequence gap went undetected

A separate call for each batch resets the preceding value. Pass all batches through one reader. A null or an invalid representation also breaks adjacency. Set `on_null="fail"` to flag nullable nulls. [Ordered dataset checks](DATASETS.md)

## Group checks stopped after a key error

A key decrease produces `group_key_order` for each affected rule. A required null key produces `null_not_allowed`. Either disables checks for that key tuple from that row onward. Check the producer's key order and nulls before retrying with a fresh reader. [Group boundaries](DATASETS.md#when-groups-close)

## JsonDocumentError

Use `error.code` and the zero-based `error.byte_offset` to locate a malformed document. The parser compares decoded keys, so `"a"` and `"\u0061"` are duplicates within the same object. Invalid UTF-8 and unpaired surrogate escapes in keys also reject the document, including in ignored subtrees. [JSON framing and resource limits](JSON.md#framing-and-resource-limits)

Read `exc.code` and `exc.byte_offset` against the original bytes. `invalid_framing` often means the root is an object or NDJSON. For `duplicate_key`, check decoded key names, including escaped spellings. A late error still raises even if earlier rows produced findings. [Document errors and fixes](JSON_DIAGNOSTICS.md#document-errors)

## MemoryBudgetError

Read `exc.required_bytes` and `exc.budget_bytes`. A known required capacity points to the reservation that failed. A metadata-dependent requirement may only become known after export. Estimate the matching-input workspace with the actual mode, cap, worker ceiling, and summary setting. Reduce `max_errors`, reduce the worker ceiling for parallel flat Arrow scans, or raise the per-call budget within the application's memory policy.

A schema mismatch may need additional diagnostic space. Use a smaller detail cap when inspecting metadata with `check_schema`. Producer buffers, returned Python objects, and normalized output contribute separately to process memory. [Memory and limits](RESOURCES.md#workspace-options) · [Production use](PRODUCTION.md#choose-a-workspace-budget)

## LimitExceededError or a producer that stalls

Check `exc.limit_name` and `exc.limit`. For `max_logical_visits` (Node `maxLogicalVisits`), count repeated list positions, map entries and active union selections across the whole scan. Lowering the detail cap cannot prevent this failure. [Size the visit limit](RESOURCES.md#logical-visits) before retrying. `max_rows` counts records and `max_batches` counts Arrow batches, including empty batches. At the limit, a generic source may yield one additional item while Licanius checks for exhaustion. Excess raises `LimitExceededError` without a partial report.

Create a fresh reader or iterator for a full retry. If a pull is blocking, set a deadline or cancellation policy on the producer. Row and batch limits count input items. [Stream and row limits](RESOURCES.md#stream-and-row-limits)

## ProducerError

A producer callback failed during export or iteration. Inspect the message and any chained cause in a private debugging environment. Both can include upstream paths, identifiers, or input data. Build a fresh reader after correcting the producer failure. For production logging, see [logging and data exposure](PRODUCTION.md#log-report-metadata).

## The error list is empty or shorter than error_count

`error_count` counts issues. `errors` contains at most `max_errors` ordered details. At a cap of zero, use `summarize=True` on Arrow and standalone JSON calls and on records or columns without an embedded decoder for exact grouped counts. A truncated sample can omit invalid rows. [Identify every invalid row](RESOURCES.md#identify-every-invalid-row)

## Can I validate my current data?

Use the [supported input matrix](INPUTS.md) to check Arrow layouts, strict Python types, and JSON token types. Arrow field types can be narrower than the Python objects that produced them. Check the actual metadata with `check_schema` before scanning values.

## JSON limits or an unexpected summarize argument

The JSON route takes one document as bytes and uses `max_rows` plus parser ceilings. Limit failures expose `limit_name` and `limit`. For standalone JSON, call `lc.json.read(data).validate(Model, options=lc.ValidationOptions(summarize=True))`. If your input is already a list of dictionaries, use `lc.records.read(rows).validate(Model, options=lc.ValidationOptions(summarize=True))`. Passing `summarize` directly to `validate` is invalid. For embedded JSON, omit summaries. [Resource limits](JSON_DIAGNOSTICS.md#resource-limits) · [Migration decisions](MIGRATIONS.md#move-from-decoded-python-records-to-flat-json)

## Where should I ask a question?

See [Get help with Licanius](../../SUPPORT.md) for usage, bugs, benchmark reports, and private reporting routes.
