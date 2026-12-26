# Validate data in Node.js

Use the same immutable builders in JavaScript and TypeScript. The npm package bundles a native addon. You can define a schema without Python or [load one exported by Python](CONTRACTS.md#load-in-nodejs).

Check [platform support](INSTALL.md#nodejs), then install in your project.

```sh
npm install licanius@0.15.0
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

If you already have IPC stream bytes, pass them directly to `validateIpc` without installing Arrow JS. For a table, allow for serialization and copying. See the [layout matrix](../NODE_API.md#arrow).

## Handle the result

Check `status` first. Only `valid` means the batch passed. A report can have no retained errors because the detail cap was zero or because the route was unsupported.

Node checks schema support before it parses JSON. The same incomplete document produces an unsupported report for an Arrow-only LargeBinary field and a syntax error for a string field.

```js
import assert from 'node:assert/strict';
import { lc, LicaniusError } from 'licanius';

const incomplete = '[{';
const report = lc.object({ payload: lc.largeBinary() }).validateJson(incomplete);
assert.equal(report.status, 'unsupported');
assert.equal(report.rowsExamined, 0n);
assert.equal(report.unsupported.feature, 'arrow_only_storage');

const TextRow = lc.object({ payload: lc.string() });
assert.throws(
  () => TextRow.validateJson(incomplete),
  error => error instanceof LicaniusError && error.code === 'invalid_json',
);
```

[Node API reference](../NODE_API.md) · [Trusted records](../NODE_API.md#trusted-records) · [Troubleshooting](TROUBLESHOOTING.md#nodejs) · [Performance comparisons](../BENCHMARKS.md#nodejs-records-and-json)
