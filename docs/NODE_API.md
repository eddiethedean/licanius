# Node.js API

Import `lc`, `loadContract` and `LicaniusError` from `licanius` using ESM or CommonJS. This reference covers [Licanius 0.21.0](releases/0.21.0.md). Validation is strict by default. Calls are synchronous except for [CSV file, stream and preview operations](#csv). For installation and runnable JavaScript and TypeScript examples, see the [Node guide](guide/NODE.md).

## Schemas and compilation

Define a root with `lc.object(shape)`. Use a plain mapping of enumerable string keys to schemas. The builder snapshots own property order, membership arrays and binary literals. Methods return new schemas. Getters and proxy mappings are rejected.

| Builder | Values and refinements |
|---|---|
| `int8`, `int16`, `int32`, `uint8`, `uint16`, `uint32`, `float32`, `float64` | Call as `lc.int32()`, for example. Use finite numbers within the declared domain. |
| `int64`, `uint64` | Use BigInt for record values and all bounds, including `0n`. |
| Numeric refinements | `eq`, `ne`, `gt`, `ge`, `lt`, `le`, `between` (inclusive), `positive`, `nonnegative`, `multipleOf`, `oneOf`. |
| `boolean` | `eq`, `ne`, `oneOf` with booleans. |
| `string`, `largeString` | Length in Unicode code points, `minByteLength`, `maxByteLength`, `exactByteLength` in UTF-8, `notBlank`, `startsWith`, `endsWith`, `contains`, `pattern`, `email`, `url`, `uuid`, `oneOf`. |
| `binary`, `largeBinary` | Length in bytes and `oneOf` with fixed, unshared `Uint8Array` views. |
| `list(item)`, `object(shape)` | Homogeneous lists with length rules and nested records. |

Use `minLength`, `maxLength` and `exactLength` for length rules. Pass an array to `oneOf`. A named field's `alias(sourceName)` selects its input key. `nullable()` permits an explicit null. Apply it separately to a list or its items. The root cannot have an alias or be nullable.

- `schema.compile()` returns the cached default plan. `schema.compile({ name, extra, limits })` creates a separate plan. Options are optional. The default name is `Model`. Extra fields are forbidden unless `extra` is `'ignore'`.
- `loadContract(bytes, { limits }?)` takes a fixed, unshared `Uint8Array` or `Buffer` with a [version 1 contract](guide/CONTRACTS.md#load-in-nodejs). The immutable `CompiledContract` exposes `modelName` and the same validation methods as a root builder. Python exports can express additional layouts and rules.
- `lc.Infer<typeof schema>` and `lc.Infer<typeof plan>` infer declared names and logical values from builders and their compiled plans. TypeScript cannot infer the shape of arbitrary contract bytes.

### Author and exchange contracts

Use `lc.objectEntries([['10', lc.int32()], ['2', lc.int32()]])` for explicit order, including integer-like names. Use `plan.outputKeys(path, names)` to recover that order through nested lists. The default path is the root. Use declared path segments and choose `'declared'` or `'alias'` for output names.

- `.alias('orderId', { accept: ['id'], allowName: true })` permits the declared name too. Supply only one spelling per field. Alternate names are input-only.
- `.exclude('ignore')` drops a field. `.exclude('forbid')` rejects its presence. Apply `.jsonFormat()` to an ordinary `lc.list()` or struct to decode embedded JSON text or bytes on records, columns and CSV. Formats cannot overlap.
- See the [row predicate example](guide/NODE.md#check-a-relationship-between-fields). Pass portable v1 arrays as `predicates` or `datasetRules` to `compile`. Predicates can check related fields or list items. Ordered dataset rules require strict Arrow.
- `inspect()` returns a detached declaration. `exportContract()` returns fresh v1 bytes for `loadContract` or [Python](guide/CONTRACTS.md#export-from-nodejs). Reader settings and data stay local.

## Validation methods

Direct validation methods take input followed by an optional options object and return a `ValidationReport` or, for asynchronous CSV, a promise for that report. For a session, supply the source to `readRecords` and options to `validate`. For large batches, call the method in a Node worker thread with a plan compiled in that worker. Keep input stable until the call returns, the promise settles or the stream closes. Set `coerce: true` to check supported conversions without materializing output. For Arrow, specify source types by declared name, for example `textSources: { id: "LargeUtf8" }`. Strict Arrow checks require matching physical layouts.

| Method | Input | Route restrictions |
|---|---|---|
| `validateRecord` | One plain object | Use own enumerable string data properties and an ordinary or null prototype. |
| `validateRecords` | Dense array of records | Nested lists must be dense. Accessors and proxies are rejected by default. |
| `validateColumns` | Plain mapping of dense arrays | Check lengths for every column, including ignored columns. |
| `readRecords(source).validate()` | Synchronous iterable or factory | [Session ownership and cleanup](guide/NODE.md#one-pass-records). |
| `checkSchemaBuffers` (0.20) | Independent [buffer schema](#direct-buffers-020) | No batches are read. |
| `validateBuffers` (0.20) | Finite CPU buffer descriptors | No Arrow JS peer required. |
| `checkSchemaIpc` | IPC stream bytes | Check schema compatibility without scanning values. |
| [`validateCsv`](#csv) | Fixed byte view, path object or async byte iterable | Use explicit conversion for numbers. Await paths and iterables. |
| `validateJson` | Well-formed string or UTF-8 byte view containing one array | Nullable binary accepts null. Other binary values give `type_mismatch`. Use integer tokens for integers and a fraction or exponent for floats. |
| `validateIpc` | Fixed, unshared `Uint8Array` or `Buffer` | One uncompressed little-endian V5 IPC stream with an explicit end marker. |
| `validateTable` | Apache Arrow JS 21.2.0 `Table` | Checked IPC serialization or [direct validation](releases/0.20.0.md#layout-support) for eligible 0.20 plans. |

### Normalize a batch

Use `normalizeRecord`, `normalizeRecords`, `normalizeColumns`, `normalizeCsv`, `normalizeJson`, `normalizeIpc`, `normalizeTable` or a record reader’s `normalize()`. Each returns `{ report, output }`, wrapped in a promise for asynchronous CSV. Output is null on invalid or unsupported requests. Exceptions expose no partial result. Call `report.raiseForErrors()` to throw with the original report on either unsuccessful status.

Normalization produces a fresh record, array of records (including CSV and JSON), mapping of arrays, IPC stream or Arrow JS table respectively. Output records have a null prototype. Set `names: 'alias'` to write primary aliases for strict revalidation. Conversion still requires `coerce: true`.

### Exact values and storage

| Declaration | Records and columns |
|---|---|
| `lc.date32()`, `lc.timestamp(unit, timezone)`, `lc.decimal(precision, scale)` | Convert supported text with `coerce: true`. Keep the returned frozen object for strict checks. Copying it loses its type. Read BigInt `days`, `ticks` or `coefficient` plus applicable unit, timezone or scale. |
| `lc.date64()`, `lc.time32(unit)`, `lc.time64(unit)`, `lc.duration(unit)` | BigInt ticks. Date64 uses whole days in milliseconds. |
| `lc.yearMonthInterval()`, `lc.dayTimeInterval()`, `lc.monthDayNanoInterval()` | BigInt tuples for months, days and milliseconds, or months, days and nanoseconds respectively. |
| `largeString`, `largeBinary` | Same logical inputs as `string` and `binary`. |
| `.dictionary('int8')`, `.runEnd('int16')` on eligible primitives | Logical scalar values on records for existing flat plans. Encoded storage is unsupported on JSON. |
| Composed storage (0.19) | Unsupported on records and columns. Use [strict Arrow validation](#arrow). |

Use `decimal32`, `decimal64`, `decimal128` or `decimal256` for an explicit width. Text conversion requires a scale between zero and precision. Host timestamps require whole microseconds. Records and columns accept timezone `null` or `'UTC'`. Other zones return `record_timestamp_timezone` before acquisition. Use IPC for other zones or nanosecond precision. JSON checks nullability even for types without a matching non-null token.

## Arrow

See the [IPC, table and buffer matrix](releases/0.20.0.md#layout-support). Use `plan.checkSupport` for the complete plan on each route. The following table lists IPC and Arrow JS choices for common layouts. Direct buffers also support strict checks of byte views, list views, dictionary chains and extension placement.

| Strict physical layout | IPC stream | Arrow JS table |
|---|---|---|
| Boolean, signed and unsigned 8–64-bit integers, Float32, Float64 | Yes | Yes |
| `lc.nullType()`, `lc.float16()`, `lc.fixedSizeBinary(width)` (0.17) | Yes | Yes |
| `lc.binaryView()`, `lc.stringView()` (0.17) | Yes | Use IPC |
| UTF-8 and binary | 32-bit and 64-bit offsets | 32-bit offsets |
| Struct and standard List | Supported children | Supported children |
| LargeList, FixedSizeList, Map, SparseUnion, DenseUnion | Yes | Yes, with table-compatible children |
| ListView, LargeListView | Yes | Use IPC |
| Dictionary of integers, Float32, Float64 or Boolean in a [flat scalar plan](#mixed-dictionary-schemas) | Yes | Use IPC |
| Same numeric or Boolean dictionary alongside a list or dictionary text | Yes | Yes, with table-compatible fields |
| Dictionary of Utf8, Binary or a supported container, or a dictionary item in a list | Yes | Yes, with table-compatible values |
| Run-end encoding, including runs of dictionaries | Yes, when representable | Use IPC |
| Two adjacent dictionaries on one field | Unsupported | Direct validation in 0.20 for single-chunk dictionary vectors |
| Dates, times, timestamps, durations, intervals and decimals | Exact declared parameters | Use IPC |

Apply `.dictionary('int8')` or `.runEnd('int16')` to a field or item. Index types are signed or unsigned integers of 8, 16, 32 or 64 bits. Run ends are signed 16-, 32- or 64-bit integers. Use `.encodingChain([['run_end', 'int16'], ['dictionary', 'int8']])` for adjacent layers, outermost first. New compositions support strict validation and schema checks via IPC or, in 0.20, buffers. Tables support validation only. A chain accepts 2–32 layers. The [33-level physical depth limit](guide/ARROW.md#encoding-depth) leaves room for 30 layers on a top-level scalar or 28 on a scalar inside a plain standard list. [Encoded list example](guide/NODE.md#encoded-lists)

For explicit text conversion, `validateTable` and `normalizeTable` accept both `Utf8` and `LargeUtf8` as source layouts. For plain strict `lc.largeString()` use IPC or, in 0.20, buffers. See [converting a table column](guide/NODE.md#arrow-tables-and-ipc).

The five builders marked 0.17 support strict Arrow validation, including struct and standard list children. Use `lc.nullType().nullable()` for an all-null column. Fixed binary width must be an integer between 0 and 2147483647. The five layouts are unsupported in records, columns, JSON and normalized output schemas. To convert text views to a supported target, use IPC and pass `{ coerce: true, textSources: { order_id: 'Utf8View' } }` to `validateIpc` or `normalizeIpc`. Arrow JS 21.2.0 loses referenced payloads on sliced view tables.

Physical types must match. For example, a dictionary string column supplied for plain UTF-8 yields a metadata finding. Use `vectorFromArray(values, new Utf8())` for an unencoded column. Extra columns produce `extra_field` by default. Ignoring extra columns still requires structurally readable input. A scan checks every present value in ignored view columns, which adds read time. Invalid storage can throw `invalid_ipc` or `invalid_table`. [Upgrade from 0.18](guide/MIGRATIONS.md#upgrade-to-019) · [Convert a text view](guide/NODE.md#convert-arrow-text-views)

### Mixed dictionary schemas

Check the complete model with `plan.checkSupport('table')`, `plan.checkSupport('ipc')` or `plan.checkSupport('records')` before reading input. Adding a field can change which routes accept an existing dictionary. For example, start with `n: lc.int32().dictionary('int8')` and vary the second field.

| Second field | Arrow JS table | IPC | JavaScript records |
|---|---|---|---|
| None | Use IPC | Yes | Yes |
| `sku: lc.string()` | Use IPC | Yes | Yes |
| `sku: lc.string().dictionary('int32')` | Yes | Yes | Unsupported |
| `items: lc.list(lc.string())` | Yes | Yes | Unsupported |

The first two plans keep the flat scalar behavior. A dictionary of text or a list selects the composed validation path for the entire model. It accepts numeric dictionaries on tables when every field is table-compatible. These mixed plans support strict Arrow validation only.

### Canonical extensions (0.20)

Compile with `family: 'arrow'`. Use `lc.arrowJson(lc.string())` for one JSON value per present string, `lc.bool8().eq(true)` for logical equality over signed bytes and `lc.arrowUuid()` for 16 stored bytes. `lc.opaque(lc.binary(), {vendorName: 'v', typeName: 't'})` checks the named storage. The [tensor and timestamp builders](phases/0.20.md#declarations-and-exchange) preserve shape, dimension order, unit and offset storage. These declarations only support strict Arrow checks. Use `checkSupport` for each transport.

IPC and JS tables cannot distinguish a dictionary of extension values from an extension on dictionary storage. Both return `ambiguous_extension_placement` before reading such input. IPC returns `adjacent_ipc_dictionaries` first for adjacent dictionary layers. For supported adjacent dictionaries, `validateTable` passes checked descriptors to the native buffer reader. Each dictionary vector must contain a single chunk. The reader keeps the supplied key widths and validity bit offsets. It reports zero `copiedIpcBytes` and accounts for array views and aligned copies as [direct buffers](#direct-buffers-020).

### Direct buffers (0.20)

Use plain records and dense arrays. Each `BufferField` has an Arrow C Data `format`, an optional `name`, `nullable` (default true), ordered `metadata` byte pairs, `children` and an optional `dictionary` field for the values. Use `keysSorted` on maps. Each array has a `length`, optional element `offset`, optional bitmap `validity` and bit `validityOffset` (defaults to `offset`), `buffers` in Arrow order **excluding validity**, `children` and an optional `dictionary` array. Supply fixed, attached, unshared typed arrays for data views. Use `Uint8Array` or `Buffer` for **each** metadata key and value and for the validity bitmap. Keep their backing storage stable until return.

```js
const { lc } = require('licanius');
const plan = lc.object({ x: lc.arrowJson(lc.string()).dictionary('int8') }).compile();
const metadata = [[Buffer.from('ARROW:extension:name'), Buffer.from('arrow.json')]];
const schema = { fields: [{ name: 'x', format: 'c', dictionary: { format: 'u', metadata } }] };
const dictionary = { length: 2, buffers: [Int32Array.of(0, 4, 8), Buffer.from('null[1,]')] };
const columns = [{ length: 3, buffers: [Int8Array.of(0, 1, 1)], dictionary }];
const check = plan.checkSchemaBuffers(schema);
console.log(check.status, check.stage, check.rowsExamined); // valid metadata 0n
check.raiseForErrors();
const batches = [{ length: 3, columns }];
const result = plan.validateBuffers({ schema, batches });
console.log(result.errorCount); // 2n
```

The extension marker in this example belongs to the dictionary values. IPC cannot preserve that placement, so `checkSupport('ipc')` reports `ambiguous_extension_placement` for this plan. The three data views occupy 3 + 12 + 8 = 23 bytes. Setting `maxIpcBytes: 22` or `maxBatches: 0` throws `limit_exceeded` before scanning.

Allow up to 4,096 field nodes, including dictionary values, and depth 32 for field and array trees. Lengths, offsets and validity offsets must be integers from 0 through 2,147,483,647. `maxIpcBytes` bounds the sum of array view byte lengths. Count each occurrence, including repeated views of the same backing storage and dictionaries in each batch. `borrowedBufferBytes` records that input span. `copiedBufferBytes` records copies into aligned native storage. The reader reserves descriptor and per-batch copy space under `memoryBudgetBytes`. For a supported plan, `estimateWorkspace('buffers')` returns `estimate: 'unknown'` and `requiredBytes: null` because the cost depends on the descriptors and views. Neither the direct table route nor the buffer route serializes IPC.

| Invalid input | Exception | Code |
|---|---|---|
| Negative length, malformed descriptor, shared data view or invalid physical contents | `ArrowInputError` | `invalid_buffers` |
| Resizable backing on a data view, or shared, resizable or detached backing on metadata bytes | `UnsupportedInputError` | `unsupported_backing` |
| Metadata key or value supplied as a string or non-byte typed array | `UnsupportedInputError` | `unsupported_input` |

The reader checks offsets and present text, including unused dictionary entries. It clears unspecified null-slot payloads in the private copy and leaves the original views unchanged.

## Trusted records

Only `validateRecord` and `validateRecords` take `trusted: true`. Reserve it for stable objects and arrays you control throughout the entire tree. Use plain data with no hidden properties, symbols, accessors or proxies. Direct reads may run getters or proxy traps. Keep the default descriptor checks for external objects.

Trusted mode preserves strict value rules, extra-field detection and diagnostic order. The compiled plan can use a specialized JavaScript scanner. Summaries, unsupported optimizations and runtimes that disallow dynamic compilation fall back to checked validation. See [measurements and tradeoffs](BENCHMARKS.md#nodejs-records-and-json).

## Reports

| `status` | `valid` | `stage` | `errorCount` | Action |
|---|---|---|---|---|
| `valid` | `true` | `metadata` | `0n` | Zero rows examined. Follow `checkSchemaIpc(input)` with `validateIpc(input)` or `checkSchemaBuffers(schema)` with `validateBuffers({schema, batches})`. |
| `valid` | `true` | `data` | `0n` | Accept the batch. |
| `invalid` | `false` | `metadata` or `data` | Exact BigInt | Check schema or findings. Metadata mismatches examine zero rows. |
| `unsupported` | `false` | `null` | `null` | Inspect `unsupported.adapter`, `feature` and `path`. Choose a compatible route. No rows were scanned. |

`rowsExamined` and summary counts are BigInts. `errors` is an ordered, capped sample. `truncated` indicates omitted findings. `failureSummary` is nullable. Issue `row` is zero-based BigInt or null for schema issues. `path` uses declared names and numeric list indices. Arrow maps add a zero-based entry index followed by `key` or `value`. Unions add the active variant name. Check `pathTruncated` and branch on `code`. To serialize BigInts use `JSON.stringify(report, (_, v) => typeof v === 'bigint' ? v.toString() : v)`.

Node checks support before reading input. For example, ordered dataset rules return an unsupported report on JSON without parsing it. With a supported schema, malformed syntax, duplicate decoded keys or trailing documents throw `invalid_json`. For unexpected record keys and columns, read `sourceName` on `extra_field`. The path identifies the containing object and `field` is null. [Migration example](guide/MIGRATIONS.md#upgrade-to-016)

Invalid declarations or options, malformed input encountered during a scan and exhausted budgets throw `LicaniusError`. Inspect `error.code`, for example `invalid_contract`, `unsupported_contract_version`, `invalid_ipc`, `invalid_options`, `limit_exceeded` or `memory_budget`. [Troubleshooting](guide/TROUBLESHOOTING.md#nodejs)

## Options and limits

| Scope | Defaults |
|---|---|
| Model checks | `maxErrors: 100`, `summarize: false`, `memoryBudgetBytes: 67108864` |
| Record, column and JSON validation | `maxRows: 4294967295` |
| Record, column and JSON normalization | `maxRows: 1000000` |
| All normalization | `maxOutputBytes: 268435456`, `names: 'declared'` |
| Arrow | `workers: 1` (1–64), optional `textSources` with `Utf8` or `LargeUtf8` on tables and IPC. IPC also accepts `Utf8View`. |
| Validation and normalization | `coerce: false` |
| Records only | `trusted: false` |
| CSV model operations | `header: true`, `nullTokens: []`. `maxRows` defaults to 1,000,000 for normalization and `Number.MAX_SAFE_INTEGER` otherwise. |
| CSV `openRows` and `preview` | `header: false`, `maxRows: Number.MAX_SAFE_INTEGER`, `memoryBudgetBytes: 67108864`. Preview requires `rows` and defaults to `maxOutputBytes: 268435456`. |
| Both CSV modes | `delimiter: ","`, `chunkBytes: 65536`, `maxRecordBytes: 65536`, `maxFields: 4096`. |
| JSON only | `maxJsonBytes: 536870912` |
| Strict Arrow validation | [`maxLogicalVisits`](guide/RESOURCES.md#logical-visits) defaults to 16,777,216 for the seven collection or union layouts added in 0.18 and new encoded plans containing lists, maps or unions. In 0.20 any selected extension activates the same limit across all fields and batches. Include sibling lists, repeated references and both data items and dimensions of variable tensors. |
| IPC, table and buffers (0.20) | `maxIpcBytes: 536870912`, `maxBatches: 65536` |
| Compilation and loading, inside `limits` | `maxArtifactBytes: 2097152`, `maxDepth: 128`, `maxFields: 4096`, `maxMetadataBytes: 8388608`, `maxWorkspaceBytes: 268435456` |

Numeric options use nonnegative safe integers within the native range. Unknown options throw. Set `maxErrors: 0` for counts only. `managedBytes` covers managed scratch and bounded diagnostic work. Account separately for caller data, JavaScript allocations, returned objects, serialization and copying. Arrow reports expose `encodedIpcBytes`, `copiedIpcBytes`, `alignmentCopyUpperBoundBytes` and `decoderPeakUpperBoundBytes`. A private IPC message body copy for masked text or dictionary views counts toward the managed budget and decoder peak estimate. These figures do not measure process RSS.

### Arrow collections

Use `lc.largeList(item)`, `lc.fixedSizeList(item, width)`, `lc.listView(item)`, `lc.largeListView(item)` and `lc.map(key, value, { keysSorted, uniqueKeys })`. Both map options default to false. Aliases, exclusions and embedded JSON formats apply only to named fields. Collection items, map keys and values, and union variants cannot carry these options. `lc.Infer` preserves the order of map entries as an array of pairs.

Pass ordered triples to `lc.sparseUnion` or `lc.denseUnion`. For example, `lc.denseUnion([[7, 'qty', lc.int32()], [2, 'label', lc.string()]])` infers values with correlated `typeId`, `name` and `value` properties. Apply `.nullable()` to the union to accept null selections.

Use `checkSchemaIpc` or `validateIpc` for all seven layouts. In 0.20, `checkSchemaBuffers` and `validateBuffers` also support all seven. `validateTable` supports the five non-view layouts with Arrow JS 21.2.0. All three validation routes accept [`maxLogicalVisits`](guide/RESOURCES.md#logical-visits). These declarations support strict validation only. A nullable or direct Null map key is invalid. See [map uniqueness workspace](guide/RESOURCES.md#map-uniqueness) and [dense offset ordering](guide/MIGRATIONS.md#upgrade-to-018).

### Estimate before reading

Pass `operation` to `checkSupport` and `estimateWorkspace` to inspect the intended operation. Choose `'validate'` (default), `'normalize'`, `'check_schema'` (IPC or buffers) or the [CSV stream operation](#csv). Use `maxOutputBytes` for normalization. CSV streams that yield typed rows can also set `names` and `maxRowOutputBytes`. Omit `operation` when calling the execution method.

Pass a route (`record`, `records`, `columns`, `csv`, `json`, `ipc`, `buffers` or `table`) and its validation options to `checkSupport` or `estimateWorkspace`. Check `supported` first. A rejection includes a reason and path. For supported calls, an exact estimate gives `requiredBytes` and categories. IPC, tables, buffers and embedded JSON can return `estimate: 'unknown'` with null bytes because costs depend on input. Embedded decoders cannot provide grouped summaries.

The output ceiling is separate from managed scratch. For Arrow it covers the returned IPC encoding including framing. Successful IPC normalization snapshots the input twice, including a second pass to materialize output. Check `copiedIpcBytes` and `report.execution` for copy volume, requested and effective workers and SIMD backends. [Output accounting](phases/0.16.md#sessions-and-limits)

### Fixed input limits

The limits below apply to each record, including ignored fields. Exceeding one throws `LicaniusError` with code `limit_exceeded`. Raising `maxJsonBytes` or `memoryBudgetBytes` cannot raise these ceilings. The `maxDepth` option under `limits` controls contract compilation and loading only.

| What is counted | JavaScript records | JSON |
|---|---|---|
| Size | 1 MiB combined UTF-8 keys, text and binary bytes | 1 MiB per encoded array element, including internal whitespace |
| Members | 4,096 values, including the root, containers and list items | 4,096 object members across the element's objects |
| Depth | 32 levels, counting the record as level one and descending for every value | 32 open containers below the outer array |
| String or key | Counts toward the combined payload | 256 KiB per encoded token, including quotes and escapes |
| Number | Subject to the declared numeric type | 1,024 bytes per token, including sign, fraction and exponent |

## CSV

Builders and compiled contracts expose the same checked CSV operations. A byte view must be a fixed, unshared `Uint8Array` or `Buffer`. Use `{ path: 'orders.csv' }` for a file or `AsyncIterable<Uint8Array>` for chunks. Keep the source stable until completion.

| Method | Byte view | Path or async iterable | Inspection operation |
|---|---|---|---|
| `validateCsv(source, options?)` | Report | Promise for a report | `'validate'` |
| `normalizeCsv(source, options?)` | Report and typed array, with null output on failure | Promise for the same result | `'normalize'` |
| `openValidCsv(source, options?)` | Binary readable | Binary readable | `'filter'` |
| `openValidCsvRows(source, options?)` | Async iterator of typed rows | Async iterator of typed rows | `'filter_rows'` |
| `openInvalidCsv(source, options?)` | Binary readable of rejected records | Same | `'invalid_csv'` |
| `openInvalidCsvRows(source, options?)` | Async iterator of rejections | Same | `'invalid_rows'` |
| `openCsvEvents(source, options?)` | Async iterator of accepted or rejected events | Same | `'events'` |
| `openValidCsvBatches(source, options)` | Async iterator of arrays of typed rows | Same | `'batches'` |

Use the inspection operation in `plan.checkSupport('csv', options)` and `plan.estimateWorkspace('csv', options)`. For example, inspect accepted bytes with `{ operation: 'filter', coerce: true }` before calling `plan.openValidCsv(source, { coerce: true })`. Match the dialect, limits and diagnostic caps. Unsupported filters and insufficient known workspace throw synchronously.

Both byte streams require the original header. [Typed rows](guide/NODE.md#csv) support either header mode. Set `names: 'alias'` for alias keys and `maxRowOutputBytes` for an output budget per row (default 256 MiB). Consume iterators with `for await` or call `return()` to close early. Pass `signal` for cancellation. [CSV settings](guide/CSV_RECORDS.md#dialect-and-limits) · [Types and conversion](guide/CSV_RECORDS.md#types-and-conversion)

The following ES module writes only CSV to standard output. It waits for a slow destination and sends the counts to standard error.

```js
import { once } from 'node:events'
import { lc } from 'licanius'

const orders = lc.object({ id: lc.int64(), quantity: lc.int64().ge(1n) })
const data = Buffer.from('id,quantity\n1,2\n2,0\n')
const stream = orders.openValidCsv(data, { coerce: true })
for await (const bytes of stream) {
  if (!process.stdout.write(bytes)) await once(process.stdout, 'drain')
}
console.error(stream.rowsSkipped, stream.report.errorCount)
```

The stream forwards original bytes even with conversion enabled. Both byte filters retain ignored columns. Use `openValidCsvRows` for accepted objects containing only the model’s active fields. Only clean `end` publishes `report` and `rowsSkipped` (BigInt). Both remain null on failure, cancellation or early destruction.

Handle errors around consumption as well as creation. Earlier bytes may already have reached the destination when an error occurs.

- A key in `headerMap` must match a source name after any trimming. A missing key throws `invalid_options`. A mismatch between the resulting names and the model produces a metadata report for validation or normalization and a stream error before output for checked streams.
- A short record produces `missing_field` for each missing bound cell. Extra cells beyond the header produce one row-level `extra_field` with an empty path and null `field` and `sourceName`.
- A malformed document produces a `LicaniusError` with `name === 'CsvDocumentError'`, `code === 'invalid_csv'` and a zero-based `byteOffset`. [CSV failure handling](guide/CSV_RECORDS.md#handle-failures)

Set `maxRowErrors` on rejections and events (default 1), including when [estimating workspace](guide/NODE.md#budget-for-rejection-details). This per-rejection cap is independent of `maxErrors` on the final report. Request `includeRaw: true` on either of those iterators to copy original bytes into `rawBytes`. All checked streams count skipped blanks separately in `blankRowsSkipped`. Final counts describe the entire pass, including rejections after the last accepted record. [Pipeline example](guide/NODE.md#send-csv-to-a-slow-destination)

```js
import { lc } from 'licanius'

const orders = lc.object({ id: lc.int64(), quantity: lc.int64().ge(1n) })
const data = Buffer.from('id,quantity\n1,2\n2,0\n')
const events = orders.openCsvEvents(data, { coerce: true, maxErrors: 0 })
for await (const event of events) {
  if (event.kind === 'accepted') console.log(event.row.id)
  else console.error(event.rowIndex, event.start, event.end, event.errors)
}
console.log(events.rowsAccepted, events.rowsRejected)
```

Set `includeSourcePosition: true` on `openValidCsvRows` to receive accepted events. Read the typed object from `event.row` and its location from `event.rowIndex`, `event.start` and `event.end`. Batches require positive `batchRows` and honor `maxBatchOutputBytes` in addition to the per-row ceiling. Both default byte ceilings are 256 MiB. Poll `stream.progress` for a frozen snapshot with BigInt counts. [Progress and cancellation](guide/NODE.md#poll-progress-and-stop-early) · [Routing contract](guide/CSV_RECORDS.md#route-accepted-and-rejected-orders)

### Inspect CSV without a model

- `lc.csv.sniff(sample)` takes only a fixed, unshared `Uint8Array` or `Buffer` of at most 65,536 bytes. It returns a suggestion synchronously. It accepts no options, path or stream.
- `lc.csv.openRows(source, options?)` returns an async iterator of string arrays. `lc.csv.preview(source, { rows, ...options })` always returns a promise, even for a buffer.
- Both positional helpers include the first record as data by default. Set `header: true` to expose it separately as `header`. Both accept lexical settings, `maxRows`, `memoryBudgetBytes` and `signal`. Only preview accepts `maxOutputBytes`. Omit model settings such as `nullTokens`, `coerce` and `maxErrors`.

[Inspect a sample](guide/NODE.md#inspect-a-csv-prefix) · [Import a vendor export](guide/NODE.md#import-a-vendor-export)
