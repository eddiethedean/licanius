# Validate data in Node.js

Use the same immutable builders in JavaScript and TypeScript. The npm package bundles a native addon, including the [CSV reader](#csv). You can define a schema without Python or [load one exported by Python](CONTRACTS.md#load-in-nodejs).

Use [collection builders](../NODE_API.md#arrow-collections) with IPC for overlapping list views. Use [direct buffers](../NODE_API.md#direct-buffers-020) for layouts that IPC cannot represent. Each range counts separately toward [`maxLogicalVisits`](RESOURCES.md#logical-visits). See the [0.21.0 release notes](../releases/0.21.0.md) and [platform support](INSTALL.md#nodejs) before installing.

```sh
npm install licanius@0.21.0
```

## JavaScript

Save this as `readings.mjs` and run `node readings.mjs`. Each call validates the whole batch. The cap controls how many details you keep.

```js
import { lc } from 'licanius';

const Reading = lc.object({
  station: lc.string().minLength(1),
  percent: lc.float64().between(0, 100),
});

const report = Reading.validateRecords([
  { station: 'Oslo', percent: 72.5 },
  { station: 'Lima', percent: 101 },
  { station: 'Kyoto', percent: -1 },
], { maxErrors: 1 });

console.log(report.status, report.errorCount, report.truncated); // invalid 2n true
console.log(report.errors[0].row, report.errors[0].path); // 1n [ 'percent' ]
```

For CommonJS, replace the import with `const { lc } = require('licanius')` in a `.cjs` file. Reuse the schema across batches. The first call compiles it and caches the default plan. Call `Reading.compile()` during setup to catch declaration errors before handling data.

## TypeScript

Save as `orders.mts`. Reusing `Price` keeps the original price required while allowing a null sale price. A nullable field still needs a key.

```ts
import { lc } from 'licanius';

const Price = lc.float64().nonnegative();
const Item = lc.object({ sku: lc.string().notBlank(), price: Price, sale: Price.nullable() });
const Order = lc.object({ id: lc.uint64(), items: lc.list(Item).minLength(1) });
type OrderRow = lc.Infer<typeof Order>;

const row: OrderRow = {
  id: 9007199254740993n,
  items: [{ sku: 'P-17', price: 12.5, sale: null }],
};
console.log(Order.validateRecord(row).status); // valid
```

```sh
npm install --save-dev typescript @types/node
npx tsc --strict --target ES2022 --module NodeNext orders.mts
node orders.mjs
```

TypeScript checks the row shape. Validation checks ranges, membership and other constraints at runtime. Pass untrusted values directly to the validator without a type assertion. An alias changes the source key while `lc.Infer` and diagnostics retain the declared field name.

## Columns and conversion

Pass equal-length arrays. Use `checkSupport` before supplying data. Keep the input untouched and choose alias output when another service expects the original spelling.

```js
import assert from 'node:assert/strict';
import { lc } from 'licanius';

const plan = lc.object({ id: lc.uint64().alias('orderId') }).compile();
const options = { coerce: true };
assert.equal(plan.checkSupport('columns', options).supported, true);
const input = { orderId: ['9007199254740993'] };
const result = plan.normalizeColumns(input, { ...options, names: 'alias' });
result.report.raiseForErrors();
assert.deepEqual(result.output.orderId, [9007199254740993n]);
assert.equal(input.orderId[0], '9007199254740993');
assert.equal(plan.validateColumns(result.output).valid, true);
```

## CSV

Use `validateCsv` for a report, `normalizeCsv` for an array of typed objects, `openValidCsvRows` for typed rows one at a time or `openValidCsv` for a binary readable. This example checks [the same four orders as Python](CSV_RECORDS.md#check-four-orders). Two records fail three checks. The one retained detail identifies the first failure.

```js
import assert from 'node:assert/strict'
import { lc } from 'licanius'

const plan = lc.object({
  order_id: lc.int64(),
  quantity: lc.int64().ge(1n),
  price_cents: lc.int64().ge(0n),
}).compile()
const header = 'order_id,quantity,price_cents\r\n'
const data = Buffer.from(header + '1,"2",100\r\n2,0,-1\r\n3,1,0\r\n4,0,25')
const options = { coerce: true, maxErrors: 1, summarize: true }
const stream = plan.openValidCsv(data, options)
assert.equal(stream.report, null)
const parts = []
for await (const chunk of stream) parts.push(chunk)
const accepted = Buffer.concat(parts)
assert.deepEqual(accepted, Buffer.from(header + '1,"2",100\r\n3,1,0\r\n'))
assert.equal(stream.rowsSkipped, 2n)
assert.equal(stream.report.rowsExamined, 4n)
assert.equal(stream.report.errorCount, 3n)
assert.equal(stream.report.errors[0].row, 1n)
assert.equal(plan.normalizeCsv(data, options).output, null)
assert.deepEqual(plan.normalizeCsv(accepted, options).output.map(row => row.order_id), [1n, 3n])

const rows = plan.openValidCsvRows(data, options)
let units = 0n
for await (const row of rows) units += row.quantity
assert.equal(units, 3n)
assert.equal(rows.rowsSkipped, 2n)
assert.equal(rows.report.errorCount, 3n)
```

For files use `await plan.validateCsv({ path: 'orders.csv' }, options)`. A bare string is invalid. Validation and normalization run synchronously on byte views and return promises for paths and async byte iterables. [Switch from csv-parse](MIGRATIONS.md#switch-csv-parsers)

Use `openCsvEvents` to handle both outcomes from one upload. To collect only failed records, choose `openInvalidCsvRows` for diagnostics or `openInvalidCsv` for original CSV bytes. For a sink that takes arrays of typed objects, use `openValidCsvBatches` with a positive `batchRows`. [Choose the output](CSV_RECORDS.md#choose-the-output) · [Settings](CSV_RECORDS.md#dialect-and-limits)

### Inspect a CSV prefix

Give `sniff` only a byte sample of at most 64 KiB. It takes no options. Choose a delimiter explicitly for `preview` and `openRows`. Both return strings and treat the first record as data by default. Checked operations such as `validateCsv` read that record as the header by default.

```js
import assert from 'node:assert/strict'
import { lc } from 'licanius'

const data = Buffer.from('code\tunits\n001\t2\n002\t\n')
const suggestion = lc.csv.sniff(data.subarray(0, 65536))
assert.equal(suggestion.delimiter, '\t')
const first = await lc.csv.preview(data, { rows: 1, ...lc.csv.TSV })
assert.deepEqual(first.rows, [['code', 'units']])

const rows = lc.csv.openRows(data, { header: true, ...lc.csv.TSV })
const codes = []
for await (const fields of rows) codes.push(fields[0])
assert.deepEqual(rows.header, ['code', 'units'])
assert.deepEqual(codes, ['001', '002'])
```

Preview always returns a promise. This example reuses a buffer. For a one-pass stream, replay any sampled bytes and reopen or recreate the source after preview. [Discovery settings](../NODE_API.md#inspect-csv-without-a-model)

### Import a vendor export

Read the [same supplier file as Python](CSV_RECORDS.md#import-a-vendor-export). Trim the header before mapping names. Use declared field names for per-column settings. With `trim: 'both'`, an unquoted ` NA ` matches the null token. Quoting protects the second note.

```js
import assert from 'node:assert/strict'
import { lc } from 'licanius'

const sale = lc.object({
  active: lc.boolean(),
  amount: lc.decimal(10, 2),
  note: lc.string().nullable(),
})
const data = Buffer.from(
  '# weekly sales\nactive; Total EUR ;note\nflag;EUR;text\n' +
  'Y;1.234,50; NA \n' +
  'N;9,00;"NA"\n'
)
const { report, output } = sale.normalizeCsv(data, {
  coerce: true, delimiter: ';', comment: '#', skipRowsAfterHeader: 1,
  headerTrim: true, headerMap: { 'Total EUR': 'amount' }, trim: 'both',
  columnNullTokens: { note: ['NA'] },
  columnFormats: {
    active: { trueValues: ['Y'], falseValues: ['N'] },
    amount: { decimalPoint: ',', thousands: '.' },
  },
})
report.raiseForErrors()
assert.equal(report.rowsExamined, 3n)
assert.deepEqual(output.map(s => [s.active, s.amount.coefficient, s.note]), [
  [true, 123450n, null],
  [false, 900n, 'NA'],
])
```

The units row counts toward the three examined records. The output contains two sales with amounts at scale 2. Each [custom Boolean token](CSV_RECORDS.md#scalar-spellings) can contain up to 128 Unicode code points and must be unique across both lists.

### Poll progress and stop early

`openValidCsvRows` yields typed objects by default. Set `includeSourcePosition: true` to receive each object in `event.row` with its source location. This example polls at each delivery. The bad ID is skipped, so the loop notices it when ID 3 arrives.

```js
import assert from 'node:assert/strict'
import { lc } from 'licanius'

const orders = lc.object({ id: lc.int64() })
const data = Buffer.from('id\n1\noops\n3\n4\n')
const controller = new AbortController()
const rows = orders.openValidCsvRows(data, {
  coerce: true, includeSourcePosition: true, signal: controller.signal,
})
for await (const event of rows) {
  const progress = rows.progress
  if (progress.rowsRejected > 0n) {
    assert.equal(event.row.id, 3n)
    assert.equal(event.rowIndex, 2n)
    assert.equal(progress.rowsExamined, 3n)
    controller.abort()
    break
  }
}
assert.equal(rows.report, null)
assert.equal(rows.rowsRejected, null)
```

Use `openCsvEvents` to react to the rejection itself. A loop break closes the iterator. An external caller can also abort via the controller. Handle `AbortError` if a pending read rejects. A progress snapshot is provisional and cannot replace the final report. [Python example](CSV_RECORDS.md#poll-progress-and-stop-early)

### Budget for rejection details

Keep the same `maxRowErrors` and `maxErrors` for inspection and execution. Here the rejection carries two details even though the final report retains none.

```js
import assert from 'node:assert/strict'
import { lc } from 'licanius'

const order = lc.object({ quantity: lc.int32().positive(), price: lc.int32().nonnegative() })
const options = { coerce: true, maxRowErrors: 2, maxErrors: 0 }
const estimate = order.estimateWorkspace('csv', { ...options, operation: 'events' })
assert.equal(estimate.estimate, 'exact')
const events = order.openCsvEvents(Buffer.from('quantity,price\n0,-1\n'), {
  ...options, memoryBudgetBytes: estimate.requiredBytes,
})
for await (const event of events) {
  assert.equal(event.kind, 'rejected')
  assert.equal(event.errors.length, 2)
}
assert.equal(events.report.errorCount, 2n)
assert.equal(events.report.errors.length, 0)
assert.equal(events.report.managedBytes, estimate.requiredBytes)
```

For `openInvalidCsvRows`, inspect with `operation: 'invalid_rows'`. With embedded JSON the estimate can be unknown. Account separately for output and consumer buffers. [Python example](CSV_RECORDS.md#budget-for-rejection-details)

### Send CSV to a slow destination

Use `pipeline` to let the destination control how fast the reader delivers bytes. Here the writable waits for each asynchronous write to finish before acknowledging the chunk. A small buffer exercises backpressure even on this short input.

```js
import assert from 'node:assert/strict'
import { Writable } from 'node:stream'
import { pipeline } from 'node:stream/promises'
import { lc } from 'licanius'

const orders = lc.object({ id: lc.int64(), quantity: lc.int64().ge(1n) })
const input = Buffer.from('id,quantity\n1,2\n2,0\n3,0\n')
const accepted = orders.openValidCsv(input, { coerce: true })
let written = 0
const destination = new Writable({
  highWaterMark: 1,
  write(chunk, encoding, done) {
    setImmediate(() => {
      written += chunk.length
      done()
    })
  },
})
await pipeline(accepted, destination)
assert.equal(written, Buffer.byteLength('id,quantity\n1,2\n'))
assert.equal(accepted.rowsSkipped, 2n)
assert.equal(accepted.report.rowsExamined, 3n)
```

For a file, replace `input` with `{ path: 'orders.csv' }` and the example destination with a file writable. Both byte filters require a source header and [retain ignored columns](CSV_RECORDS.md#use-the-accepted-records). Use `openValidCsvRows` when the destination should receive only model fields. Treat chunks as bytes and keep input buffers stable until completion. To cancel, pass the same `signal` to the reader and pipeline.

The last accepted row can precede a long run of rejections. Drain the stream to get final counts, then wait for the destination to finish before publishing the output. A failed write can leave a partial file even if the reader has reached EOF. For manual writes, [wait for drain](../NODE_API.md#csv) whenever `write()` returns `false`.

## One-pass records

Pass a synchronous generator function to open a fresh iterator per call. A single borrowed iterator gets one pass and you own cleanup. Arrays can restart. To manage a session explicitly, pair `open()` with `close()` in a `finally` block. A row ceiling can require one final pull to detect excess input.

```js
import assert from 'node:assert/strict';
import { lc } from 'licanius';

function* readings() {
  yield { percent: 12 };
  yield { percent: 101 };
}
const model = lc.object({ percent: lc.int32().between(0, 100) });
const reader = model.readRecords(readings);
const result = reader.normalize({ maxErrors: 0, summarize: true });
assert.equal(result.report.errorCount, 1n);
assert.equal(result.report.failureSummary[0].count, 1n);
assert.equal(result.output, null);
```

Use `readRecords(factory, { release })` to release a factory-owned source at close. On early exit the reader calls `return()` on a separate factory-created iterator when available. If the iterator is the source itself, a supplied release callback owns cleanup. Use `reusable` and `reopenable` to describe other source policies. [Exchange a contract with Python](CONTRACTS.md#export-from-nodejs)

## Check a relationship between fields

A row predicate can compare two fields. Use declared names in the portable rule, even when input keys have aliases. Check `ruleId` to identify the failed comparison.

```js
import assert from 'node:assert/strict';
import { lc } from 'licanius';

const range = lc.object({ start: lc.int32(), end: lc.int32() }).compile({
  predicates: [{
    kind: 'row', rule_id: 'ordered', on_null: 'skip',
    expression: {
      kind: 'compare', op: '<',
      left: { kind: 'field', path: ['start'] },
      right: { kind: 'field', path: ['end'] },
    },
  }],
});
assert.equal(range.validateRecord({ start: 1, end: 2 }).valid, true);
assert.equal(range.validateRecord({ start: 2, end: 1 }).errors[0].ruleId, 'ordered');
```

## JSON

Pass the original string or bytes to preserve integer tokens beyond the safe range of JavaScript numbers. Write a floating-point token with a fraction or exponent.

```js
import { lc } from 'licanius';

const Reading = lc.object({ id: lc.uint64(), value: lc.float64() });
const report = Reading.validateJson('[{"id":9007199254740993,"value":21.0}]');
console.log(report.status, report.rowsExamined); // valid 1n
```

A single record in JSON still needs surrounding square brackets. For a decoded JavaScript record use `validateRecord({ id: 9007199254740993n, value: 21 })` on the schema. Check the [fixed input limits](../NODE_API.md#fixed-input-limits) for large records and strings.

## Arrow tables and IPC

Run `npm install apache-arrow@21.2.0` for this example. Use explicit vectors when the physical width matters.

```js
import { lc } from 'licanius';
import { makeTable, tableToIPC } from 'apache-arrow';

const Inventory = lc.object({ quantity: lc.int32().positive() });
const table = makeTable({ quantity: Int32Array.of(3, 0) });
console.log(Inventory.validateTable(table).errorCount); // 1n
const stream = tableToIPC(table, 'stream');
console.log(Inventory.validateIpc(stream).errorCount); // 1n
```

If you already have IPC stream bytes, pass them directly to `validateIpc` without installing Arrow JS. Most tables require serialization and copying. In 0.20, tables with adjacent single-chunk dictionaries use direct buffer copies. Compare [IPC, table and buffer support](../releases/0.20.0.md#layout-support) before choosing a route.

For an Arrow JS table, match the source column's offset width in `textSources`. Use `Utf8` for 32-bit offsets or `LargeUtf8` for 64-bit offsets. Keep the target field typed as an integer.

```js
import { lc } from 'licanius';
import { LargeUtf8, makeTable, vectorFromArray } from 'apache-arrow';

const ids = vectorFromArray(['9007199254740993'], new LargeUtf8());
const table = makeTable({ order_id: ids });
const Order = lc.object({ order_id: lc.uint64() });
const options = { coerce: true, textSources: { order_id: 'LargeUtf8' } };
Order.validateTable(table, options).raiseForErrors();
const { report, output } = Order.normalizeTable(table, options);
report.raiseForErrors();
console.log(output.getChild('order_id').get(0)); // 9007199254740993n
```

## Encoded lists

Three orders share two lists. The second list contains a zero at position 1. Both orders using it fail. This example uses `apache-arrow@21.2.0` to create the stream. If you already have IPC bytes, only `licanius` is required.

```js
import * as arrow from 'apache-arrow';
import { lc } from 'licanius';

const lists = new arrow.List(new arrow.Field('item', new arrow.Int32(), true));
const qty = arrow.makeData({
  type: new arrow.Dictionary(lists, new arrow.Int8(), 0),
  dictionary: arrow.vectorFromArray([[2, 3], [4, 0]], lists),
  data: Int8Array.of(0, 1, 1),
  length: 3,
});
const table = new arrow.Table([new arrow.RecordBatch({ qty })]);
const bytes = arrow.tableToIPC(table, 'stream');
const model = lc.object({ qty: lc.list(lc.int32().gt(0)).dictionary('int8') });
const schema = model.checkSchemaIpc(bytes);
console.log(schema.status, schema.stage, schema.rowsExamined); // valid metadata 0n
const report = model.validateIpc(bytes, { maxErrors: 1 });
console.log(report.status, report.stage, report.rowsExamined); // invalid data 3n
console.log(report.errorCount, report.errors[0].row, report.errors[0].path.join('.')); // 2n 1n qty.1
```

The schema matches, but the scan finds two failures in six [logical visits](RESOURCES.md#logical-visits). If each item has its own dictionary key, move `.dictionary('int8')` to the item and keep `.gt(0)`. The same quantities still fail at the same positions.

```js
import assert from 'node:assert/strict';
import * as arrow from 'apache-arrow';
import { lc } from 'licanius';

const item = new arrow.Dictionary(new arrow.Int32(), new arrow.Int8(), 0);
const child = arrow.makeData({
  type: item,
  dictionary: arrow.vectorFromArray([2, 3, 4, 0], new arrow.Int32()),
  data: Int8Array.of(0, 1, 2, 3, 2, 3),
  length: 6,
});
const qty = arrow.makeData({
  type: new arrow.List(new arrow.Field('item', item, true)),
  valueOffsets: Int32Array.of(0, 2, 4, 6),
  child,
  length: 3,
});
const table = new arrow.Table([new arrow.RecordBatch({ qty })]);
const model = lc.object({ qty: lc.list(lc.int32().gt(0).dictionary('int8')) });
const report = model.validateIpc(arrow.tableToIPC(table, 'stream'));
assert.deepEqual(report.errors.map(e => [e.row, e.path]), [
  [1n, ['qty', 1]],
  [2n, ['qty', 1]],
]);
```

For runs of dictionary text use `lc.string().encodingChain([['run_end', 'int16'], ['dictionary', 'int8']])` with IPC. [Check route support](../NODE_API.md#arrow)

## Convert Arrow text views

Use an uncompressed IPC stream for `lc.stringView()` and `lc.binaryView()`. Arrow JS 21.2.0 can lose referenced data when writing sliced view columns. You can create a sample stream with PyArrow 23.0.1. Run the next two examples in the same directory.

```python
import pyarrow as pa

ids = pa.array(["123456789012", "1234567890123", "9007199254740993"], type=pa.string_view())
batch = pa.record_batch({"order_id": ids})
with pa.ipc.new_stream("order-ids.arrow", batch.schema) as writer:
    writer.write_batch(batch)
```

The first ID fits inside the view descriptor. The longer IDs refer to a backing buffer. Both representations use the same declaration. The integer model requires explicit conversion.

```js
import { readFileSync } from 'node:fs';
import { lc } from 'licanius';

const input = readFileSync('order-ids.arrow');
const TextOrder = lc.object({ order_id: lc.stringView() }).compile();
console.log(TextOrder.checkSupport('ipc', { operation: 'normalize' }).supported); // false
console.log(TextOrder.validateIpc(input).rowsExamined); // 3n

const Order = lc.object({ order_id: lc.uint64() }).compile();
const options = { coerce: true, textSources: { order_id: 'Utf8View' } };
console.log(Order.validateIpc(input).errors[0].code); // physical_type
console.log(Order.validateIpc(input, options).valid); // true
const { report, output } = Order.normalizeIpc(input, options);
report.raiseForErrors();
console.log(Order.validateIpc(output).valid); // true
```

The output is an IPC stream of UInt64 values. A failed conversion returns no output. Use [operation-specific support checks](../NODE_API.md#options-and-limits) before opening a one-pass source.

## Handle the result

Accept a batch only when `report.status === 'valid'` and `report.stage === 'data'`. A successful `checkSchemaIpc` report has stage `'metadata'` and covers only the schema. A report can have no retained errors because the detail cap was zero or because the route was unsupported.

A zero detail cap preserves the failure count. Malformed JSON still raises an exception.

```js
import assert from 'node:assert/strict';
import { lc, LicaniusError } from 'licanius';

const incomplete = '[{';
const TextRow = lc.object({ payload: lc.string() });
const report = TextRow.validateJson('[{"payload":42}]', { maxErrors: 0 });
assert.equal(report.status, 'invalid');
assert.equal(report.errorCount, 1n);
assert.equal(report.errors.length, 0);

assert.throws(
  () => TextRow.validateJson(incomplete),
  error => error instanceof LicaniusError && error.code === 'invalid_json',
);
```

[Node API reference](../NODE_API.md) · [Trusted records](../NODE_API.md#trusted-records) · [Troubleshooting](TROUBLESHOOTING.md#nodejs) · [Performance comparisons](../BENCHMARKS.md#nodejs-records-and-json)
