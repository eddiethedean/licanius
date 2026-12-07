# Troubleshooting and FAQ

## pip reports no matching distribution

Check `python --version`, `python -m pip --version`, and `python -m pip debug --verbose` in the environment that runs your application. Compare its Python implementation, architecture, and wheel tags with [tested compatibility](INSTALL.md#tested-compatibility). Try installing Licanius alone first. This distinguishes a Licanius wheel mismatch from a PyArrow wheel mismatch.

If the Python-record install works, use it directly for dictionaries. For an intentional source build, follow the [contributor setup](../../CONTRIBUTING.md#local-setup-and-checks).

## ModuleNotFoundError for PyArrow

Install PyArrow using the same Python executable that runs the example. Confirm the import with `python -c "import pyarrow; print(pyarrow.__version__)"`. Use the [Python-record quickstart](QUICKSTART.md#python-records) on native Windows ARM64, or the [Arrow install command](INSTALL.md#arrow-tables-batches-and-streams) on a compatible platform.

## SchemaMismatchError or an invalid SchemaReport

Compare the source names, order, and physical types with the declaration. Inspect `schema.check_schema(table.schema).issues` when metadata is available, or `exc.report.issues` after catching `SchemaMismatchError`. Look at `report.truncated` before treating the issue sample as complete.

A common case is an inferred Arrow `Int64` column against a Licanius `UInt64` declaration. If the signed representation is correct, use `Int64`. If the pipeline requires unsigned values, convert the producer data explicitly with range checks before validating it. For text and binary columns, compare the 32- or 64-bit offset width. For encoded columns, match dictionary index or run-end width. [Worked Parquet example](PARQUET.md) · [Encoded declarations](ARROW.md#encoded-columns)

## UnsupportedInputError or invalid_row

Use an Arrow table, batch, or stream with a compatible CPU Arrow export and a supported physical layout. Text and binary fields require supported flat layouts. Malformed offsets and invalid UTF-8 in present Arrow strings are structural errors. Nested columns or unsupported extensions can require an explicit projection to supported columns. See the [Arrow input contract](ARROW.md#input-and-ownership) and [supported types](SCHEMAS.md#supported-types).

For Python records, pass exact built-in dictionaries with exact string keys. A malformed item inside an iterable produces an `invalid_row` report issue. A top-level string, bytes object, or dictionary passed to `validate_rows` raises `UnsupportedInputError`. Use `validate_row` for one record. [Python record shape](ROWS.md#shape-and-ordering)

## MemoryBudgetError

Read `exc.required_bytes` and `exc.budget_bytes`. A known required capacity points to the reservation that failed. A metadata-dependent requirement may only become known after export. Estimate the matching-input workspace with the actual mode, cap, worker ceiling, and summary setting. Reduce `max_errors` or `workers` when you can, or raise the per-call budget within the application's memory policy.

A schema mismatch may need additional diagnostic space. Use a smaller detail cap when inspecting metadata with `check_schema`. Producer buffers, returned Python objects, and normalized output contribute separately to process memory. [Memory and limits](RESOURCES.md#workspace-options) · [Production use](PRODUCTION.md#choose-a-workspace-budget)

## LimitExceededError or a producer that stalls

Check `exc.limit_name` and `exc.limit`. `max_rows` counts records and `max_batches` counts Arrow batches, including empty batches. At the limit, a generic source may yield one additional item while Licanius checks for exhaustion. Excess raises `LimitExceededError` without a partial report.

Create a fresh reader or iterator for a full retry. If a pull is blocking, set a deadline or cancellation policy on the producer. Row and batch limits count input items. [Stream and row limits](RESOURCES.md#stream-and-row-limits)

## ProducerError

A producer callback failed during export or iteration. Inspect the message and any chained cause in a private debugging environment. Both can include upstream paths, identifiers, or input data. Build a fresh reader after correcting the producer failure. For production logging, see [logging and data exposure](PRODUCTION.md#log-report-metadata).

## The error list is empty or shorter than error_count

`error_count` counts issues. `errors` contains at most `max_errors` ordered details. At a cap of zero, use `summarize=True` for exact grouped counts. A truncated sample can omit invalid rows. [Identify every invalid row](RESOURCES.md#identify-every-invalid-row)

## Can I validate my current data?

Use the [released input matrix](INPUTS.md) to check Arrow layouts, strict Python types, and JSON token types. Arrow field types can be narrower than the Python objects that produced them. Check the actual metadata with `check_schema` before scanning values.

## JsonDocumentError

Read `exc.code` and `exc.byte_offset` against the original bytes. `invalid_framing` often means the root is an object or NDJSON. For `duplicate_key`, check decoded key names, including escaped spellings. A late error still raises even if earlier rows produced findings. [Document errors and fixes](JSON_DIAGNOSTICS.md#document-errors)

## JSON limits or an unexpected summarize argument

The JSON route takes one document as bytes and uses `max_rows` plus parser ceilings. Limit failures expose `limit_name` and `limit`. JSON report details can be capped, but grouped summaries are unavailable. Use `validate_rows(..., summarize=True)` when grouped counts on decoded dictionaries are required. [Resource limits](JSON_DIAGNOSTICS.md#resource-limits) · [Migration decisions](MIGRATIONS.md#move-from-decoded-python-records-to-flat-json)

## Where should I ask a question?

See [Get help with Licanius](../../SUPPORT.md) for usage, bugs, benchmark reports, and private reporting routes.
