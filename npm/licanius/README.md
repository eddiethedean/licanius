# Licanius for Node.js

Define a model in JavaScript or TypeScript and share it with Python. Version 0.21.0 adds [native CSV](https://licanius.readthedocs.io/en/v0.21.0/docs/NODE_API/#csv) to the bundled addon. Read byte views, paths or asynchronous byte streams without an Arrow dependency. [Arrow layouts and limits](https://licanius.readthedocs.io/en/v0.21.0/docs/NODE_API/#arrow)

## Install

Check the [0.21.0 release files and checksums](https://github.com/eddiethedean/licanius/blob/main/docs/releases/0.21.0.md#publication) and [upgrade notes](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/MIGRATIONS/#upgrade-to-021) before installing.

```sh
npm install licanius@0.21.0
```

Use Node.js 22.14+ within 22.x, 24.x or 26.x on Linux x64 or ARM64 with glibc 2.28+, macOS 15+ on Apple Silicon, or Windows x64. For `validateTable` and `normalizeTable`, also run `npm install apache-arrow@21.2.0`.

## Validate your first records

Save this as `orders.mjs` and run `node orders.mjs`. For CommonJS, use `const { lc } = require('licanius')`.

```js
import { lc } from 'licanius';

const Order = lc.object({ id: lc.uint64(), quantity: lc.int32().positive() });
const report = Order.validateRecords([
  { id: 9007199254740993n, quantity: 2 },
  { id: 9007199254740994n, quantity: 0 },
]);
console.log(report.status, report.errorCount); // invalid 1n
console.log(report.errors[0].row, report.errors[0].code); // 1n lower_bound
```

## Convert and normalize records

Use `validateRecords` with `coerce: true` to check conversion without producing rows. Use `normalizeRecords` for a new array. The default output uses declared names. Choose `names: 'alias'` to feed an external-only alias back to the same plan.

```js
import assert from 'node:assert/strict';
import { lc, loadContract } from 'licanius';

const Order = lc.objectEntries([
  ['order_id', lc.uint64().alias('orderId', { accept: ['id'] })],
]);
const plan = loadContract(Order.exportContract());
const rows = [{ id: '9007199254740993' }];
assert.equal(plan.validateRecords(rows).valid, false);
const { report, output } = plan.normalizeRecords(rows, { coerce: true, names: 'alias' });
report.raiseForErrors();
assert.equal(output[0].orderId, 9007199254740993n);
assert.equal(plan.validateRecords(output).valid, true);
```

## Convert Arrow text views

Use [this PyArrow example](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/NODE/#convert-arrow-text-views) to create `order-ids.arrow` or supply an IPC stream with a single `order_id` column of UTF-8 views. Run the following module in the same directory. The IPC methods work without the Arrow JS peer.

```js
import { readFileSync } from 'node:fs';
import { lc } from 'licanius';

const input = readFileSync('order-ids.arrow');
const TextOrder = lc.object({ order_id: lc.stringView() });
TextOrder.validateIpc(input).raiseForErrors();

const Order = lc.object({ order_id: lc.uint64() });
const options = { coerce: true, textSources: { order_id: 'Utf8View' } };
const { report, output } = Order.normalizeIpc(input, options);
report.raiseForErrors();
console.log(Order.validateIpc(output).valid); // true
```

For a conversion check alone, use `Order.validateIpc(input, options)`. Without `coerce: true`, the integer schema reports a physical type mismatch. For [explicit conversion from an Arrow JS table](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/NODE/#arrow-tables-and-ipc), choose `Utf8` or `LargeUtf8` in `textSources` to match the offset width.

Arrow JS tables and IPC both support `lc.nullType()`, `lc.float16()` and `lc.fixedSizeBinary(width)`. Use IPC or direct buffers for `lc.binaryView()`, `lc.stringView()` and list views. These layouts support strict Arrow validation and schema checks only. Normalized output schemas cannot contain them.

## Filter CSV

```js
import assert from 'node:assert/strict';
import { lc } from 'licanius';

const Order = lc.object({ quantity: lc.int32().positive() });
const data = Buffer.from('quantity\n"2"\n0\n');
const stream = Order.openValidCsv(data, { coerce: true });
const parts = [];
for await (const part of stream) parts.push(part);
assert.equal(Buffer.concat(parts).toString(), 'quantity\n"2"\n');
assert.equal(stream.rowsSkipped, 1n);
```

Only a clean end publishes `stream.report` and `stream.rowsSkipped`. Keep byte views stable through consumption. For large files, [pipe the stream to a destination](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/NODE/#send-csv-to-a-slow-destination).

Both byte filters preserve every column, including ignored fields. Use `openValidCsvRows` to send only the model’s active fields. Use `openInvalidCsvRows` for rejection details or [`openCsvEvents`](https://licanius.readthedocs.io/en/v0.21.0/docs/NODE_API/#csv) to route both outcomes in one pass.

## Choose an input

| Method | Input | Limits on schema support |
|---|---|---|
| `validateRecord` / `validateRecords` | One plain object or a dense array of records | Use `bigint` for 64-bit integers. Binary fields accept byte views. |
| `validateColumns` | Object of equally long arrays | Even ignored columns must match the length. |
| `readRecords(source).validate()` | Synchronous iterable or factory | Use a factory for a fresh iterator on each pass. |
| `validateCsv` | Fixed byte view, `{ path }` or async byte iterable | Await paths and iterables. Set `coerce: true` for numeric text. |
| `validateJson` | A string or UTF-8 bytes containing one array of records | Integer tokens retain full precision. Binary accepts only null on a nullable field. Other tokens give `type_mismatch`. |
| `checkSchemaIpc` | One Arrow IPC stream | Inspect the schema before `validateIpc`. |
| `checkSchemaBuffers` | Independent field descriptors | Inspect the schema before `validateBuffers`. |
| `validateBuffers` | `{schema, batches}` with fixed CPU views | Preserve dictionary value metadata without the Arrow JS peer. |
| `validateIpc` | One Arrow IPC stream | Use this for views, exact decimals, temporal and encoded layouts. |
| `validateTable` | An Apache Arrow JS table | Check [IPC, table and buffer support](https://licanius.readthedocs.io/en/v0.21.0/docs/releases/0.20.0/#layout-support). |

Accept a batch when `report.status === 'valid'` and `report.stage === 'data'`. A valid scan has `errorCount === 0n`. A successful `checkSchemaIpc` or `checkSchemaBuffers` call reports `'metadata'` and examines zero rows. An invalid report contains an exact count and capped findings. Unsupported requests have null count and stage. Call `checkSupport('records')` before opening a source. Ordered dataset rules require strict Arrow. A supported JSON plan parses the document even with binary fields, so malformed input throws `invalid_json`.

Use the matching `normalizeRecord`, `normalizeRecords`, `normalizeColumns`, `normalizeCsv`, `normalizeJson`, `normalizeIpc` or `normalizeTable` method for output. An invalid or unsupported report comes with null output. For `extra_field`, read the unexpected key from `sourceName`. The path identifies its parent.

[Quickstart](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/NODE/) · [API and limits](https://licanius.readthedocs.io/en/v0.21.0/docs/NODE_API/) · [Troubleshooting](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/TROUBLESHOOTING/#nodejs) · [Release notes](https://licanius.readthedocs.io/en/v0.21.0/docs/releases/0.21.0/)

## Authoring models in Node

Use `lc` to build the same schema in JavaScript and TypeScript. Each method returns a new immutable schema. For the file examples, download and unpack the [Python 0.14 order fixtures](https://github.com/eddiethedean/licanius/releases/download/v0.14.0/phase-014-14b-fixture.zip). Run the examples from the directory containing `invalid.arrow` and `order.contract.json`.

```js
import { readFileSync } from 'node:fs';
import { lc } from 'licanius';

const Id = lc.uint64().positive();
const LineItem = lc.object({
  quantity: lc.int64().positive(),
});

const Order = lc.object({
  order_id: Id.eq(9007199254740993n),
  note: lc.string().nullable(),
  items: lc.list(LineItem),
});

const report = Order.validateIpc(readFileSync('invalid.arrow'));
console.log(report.errorCount); // 3n
```

Call `Order.validateTable(table)` on a supported Apache Arrow JS table. Both methods compile the default native plan on first use and reuse it. Use `Order.compile()` to prepare that plan ahead of time. Call `Order.compile({ name: 'Order', extra: 'ignore', limits })` to build a separate plan with explicit options. The default name is `Model`. Extra columns are forbidden by default.

### Reuse schemas and infer types

`lc.Infer` describes the logical values under the declared field names. TypeScript infers the physical integer widths that require `bigint`, nested objects, list items and nullability. The validators accept Arrow data and return reports.

```ts
import { lc } from 'licanius';

const Money = lc.float64().nonnegative();
const Percentage = lc.float64().between(0, 100);

const Product = lc.object({
  id: lc.uint64().alias('product_id'),
  name: lc.string().notBlank(),
  price: Money,
  sale_price: Money.nullable(),
  discount: Percentage,
});

type Product = lc.Infer<typeof Product>;
const validator = Product.compile({ name: 'Product' });
```

`price` remains a required `number`. The required `sale_price` field accepts `number | null`. Use `lc.list(Money.nullable())` to allow null items and `lc.list(Money).nullable()` to allow a null list. Use `lc.Infer<typeof validator>` for the same inferred row type from the compiled plan.

### Builder reference

| Builder | Methods and values |
|---|---|
| `lc.int8()`, `lc.int16()`, `lc.int32()`, `lc.uint8()`, `lc.uint16()`, `lc.uint32()`, `lc.float32()`, `lc.float64()` | Use a representable finite `number`. Numeric methods include `eq`, `ne`, `gt`, `ge`, `lt`, `le`, `multipleOf`, inclusive `between`, `positive`, `nonnegative` and `oneOf`. |
| `lc.int64()`, `lc.uint64()` | Same methods with `bigint` literals, including small bounds such as `0n`. |
| `lc.boolean()` | Use `eq`, `ne` and `oneOf` with boolean values. |
| `lc.string()`, `lc.largeString()` | UTF-8 with 32-bit or 64-bit offsets. Use length methods, `minByteLength`, `maxByteLength`, `exactByteLength`, `notBlank`, `startsWith`, `endsWith`, `contains`, `pattern` (search expression string), `email`, `url`, `uuid` and `oneOf`. |
| `lc.binary()`, `lc.largeBinary()` | Bytes with 32-bit or 64-bit offsets. Use length methods and `oneOf` with fixed, unshared `Uint8Array` views. |
| `lc.list(item)`, `lc.object(shape)` | Apply length methods to lists. Nest objects directly or use them as list items. |

Use `minLength`, `maxLength` and `exactLength` for code points, bytes or list elements. Pass an array to `oneOf`. Use `alias(name)` on a named field to select the source column. Diagnostics and inferred types keep the declared name. Only an object with no alias or nullability modifier can serve as the root.

An object snapshots its field mapping in JavaScript own property order. Use enumerable string keys and schema values. Membership rules snapshot their arrays and binary values. Invalid literal types, getters, proxy mappings and incompatible declarations fail during construction or compilation. The native compiler checks combined constraints before input access.

Compilation expands reused fields by value and applies the same `limits` as `loadContract`. The temporary version 1 JSON string and UTF-8 buffer are JavaScript allocations. The artifact byte limit applies to that encoding. Native parsing and compilation use the managed workspace limit. Use `lc.objectEntries` for explicit key order, `.exclude('ignore')` for projection and `.jsonFormat()` to decode a struct or list field in records or columns. Declare exact layouts directly with builders such as `lc.date32()`, `lc.timestamp('us', 'UTC')`, `lc.decimal128(12, 2)` and `lc.int32().dictionary('int8')`. Pass portable v1 rule arrays to `compile({ predicates, datasetRules })`.

## Validate dictionary text

Arrow JS 21.2.0 gives this string column an Int32 dictionary index. Both occurrences of `x` fail the length rule. The error rows refer to orders, even though the dictionary stores `x` once.

```js
import { tableFromArrays } from 'apache-arrow';
import { lc } from 'licanius';

const orders = tableFromArrays({ sku: ['ok', 'x', 'x'] });
const model = lc.object({ sku: lc.string().dictionary('int32').minLength(2) });
const report = model.validateTable(orders);
console.log(report.errorCount, report.errors[0].row, report.errors[1].row); // 2n 1n 2n
```

For a dictionary of lists, [validate an IPC stream](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/NODE/#encoded-lists). Check `model.checkSupport('table')` before serializing a table. New encodings support strict validation only.

## Loading a portable contract

Load the contract bytes exported by Python's `licanius.export_contract()`. Use the order fixtures above or [export your own schema](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CONTRACTS/#load-in-nodejs).

```js
import { readFileSync } from 'node:fs';
import { loadContract } from 'licanius';

const contract = loadContract(readFileSync('order.contract.json'));
const report = contract.validateIpc(readFileSync('invalid.arrow'), { maxErrors: 1 });
console.log(report.status, report.errorCount, report.errors);
```

Use `contract.validateTable(table)` for an existing Apache Arrow JS table. Both methods are synchronous. Call them in a Node worker thread when validation needs to run off the calling thread. An IPC source must be a fixed, unshared `Uint8Array` or `Buffer` containing one little-endian uncompressed V5 IPC stream with an explicit end marker. Most tables serialize to IPC after layout checks. The addon snapshots the exact IPC input view. In 0.20, eligible tables with adjacent dictionaries use direct validation instead. Each dictionary vector must have one chunk. `copiedIpcBytes` is zero. `borrowedBufferBytes` counts every view occurrence and `copiedBufferBytes` counts aligned copies. IPC rejects adjacent dictionaries. For a dictionary and extension sharing a field, use `checkSchemaBuffers(schema)` and `validateBuffers({schema, batches})` to preserve placement.

Arrow JS often dictionary-encodes strings in `tableFromArrays`. A dictionary or string view supplied for `lc.string()` produces a `physical_type` finding. To build a plain UTF-8 column, use `arrow.vectorFromArray(['a', 'b'], new arrow.Utf8())`. Readable extra columns produce `extra_field` by default. Compile with `{ extra: 'ignore' }` to skip field rules for extra columns. The reader still checks their storage. Malformed references can abort a scan.

The report is immutable. Row positions and exact counts are BigInts. For JSON, pass a replacer to `JSON.stringify` that converts each BigInt to its decimal string. Invalid data and metadata return reports. Invalid contracts, malformed input encountered during parsing, exceeded limits and insufficient managed workspace raise a `LicaniusError` with a stable `code`.

## Validating records and JSON

```js
import { lc } from 'licanius';

const Reading = lc.object({ id: lc.uint64(), temperature: lc.float64().ge(-273.15) });

Reading.validateRecord({ id: 9007199254740993n, temperature: 21.5 });
Reading.validateRecords([{ id: 9007199254740993n, temperature: 21.5 }], { maxRows: 1 });
Reading.validateJson('[{"id":9007199254740993,"temperature":21.5}]');
```

Compiled plans expose the same methods. JavaScript records must use own data properties and dense arrays. Use BigInt for 64-bit integers. JSON accepts one top-level array as text or a UTF-8 byte view and preserves exact integer tokens. Write floating-point JSON inputs with a fraction or exponent, such as `21.0`. With a supported schema, malformed JSON and duplicate decoded keys throw `LicaniusError` with code `invalid_json`. The records and JSON routes work with the Arrow peer absent and return immutable, capped validation reports. Both routes enforce fixed per-record limits, including 1 MiB per record and depth 32. JSON string tokens may occupy at most 256 KiB including quotes and escapes. See the [input and option limits](https://licanius.readthedocs.io/en/v0.21.0/docs/NODE_API/#options-and-limits).

### Trusted JavaScript records

Use `{ trusted: true }` on `validateRecords` or `validateRecord` only when you control how the objects were created. The default checks descriptors before reading values. Trusted mode can read properties directly, which may run getters or proxy traps. Supply stable, dense arrays of plain records with only own enumerable string data properties. Avoid accessors, proxies, symbols and hidden properties.

```js
import { lc } from 'licanius';

const Result = lc.object({
  id: lc.uint32().positive(),
  score: lc.float64().between(0, 100),
  active: lc.boolean(),
});
const rows = [{ id: 1, score: 91.5, active: true }];
const report = Result.validateRecords(rows, { trusted: true, maxErrors: 100 });
```

The fast path supports nested objects, dense lists, strings, BigInt, Number and Boolean values. Use BigInt literals for 64-bit bounds. String length checks count Unicode code points and byte limits count UTF-8 bytes.

Only enable trusted access for data you control. See [trusted access and fallback](https://licanius.readthedocs.io/en/v0.21.0/docs/NODE_API/#trusted-records) for the full requirements.

```js
import { lc } from 'licanius';

const Order = lc.object({
  id: lc.uint64().ge(9007199254740993n),
  customer: lc.object({ name: lc.string().minLength(1) }),
  items: lc.list(lc.object({
    sku: lc.string().startsWith('P-'),
    quantity: lc.uint32().positive(),
  })).minLength(1),
});
const orders = [{
  id: 9007199254740993n,
  customer: { name: 'Zoë' },
  items: [{ sku: 'P-17', quantity: 2 }],
}];
const report = Order.validateRecords(orders, { trusted: true });
```

The checked validator handles field names inherited from `Object.prototype`, enumerable properties on that prototype, summaries, oversized plans, binary fields, patterns, formats, floating-point divisibility and runtimes that disable dynamic compilation. Both modes preserve strict value types, exact counts and ordered findings. JSON and Arrow do not accept this option.
