# Licanius for Node.js

Define models in JavaScript or TypeScript, or load an exported Licanius version 1 contract to validate CPU Arrow data. The Rust addon ships in the npm tarball. The IPC route needs no Apache Arrow JS installation. The table route uses the optional `apache-arrow@21.2.0` peer.

## Install the candidate

```sh
npm install ./licanius-0.15.0.tgz
npm install apache-arrow@21.2.0
```

## Authoring models in Node

Use `defineModel` in JavaScript or TypeScript. Compile once and reuse the plan for IPC bytes and Arrow JS tables. The example reads the published 14B fixtures.

```js
import { readFileSync } from 'node:fs';
import { defineModel } from 'licanius';

const order = defineModel('Order', {
  order_id: { type: 'uint64', eq: 9007199254740993n },
  note: { type: 'utf8', nullable: true },
  items: {
    type: 'list',
    item: { type: 'struct', fields: { quantity: { type: 'int64', gt: 0n } } },
  },
});

const report = order.validateIpc(readFileSync('invalid.arrow'));
console.log(report.errorCount); // 3n
```

In TypeScript, declare static fields on a class. Reuse a nested model's fields and derive the logical row type directly from the class.

```ts
import { readFileSync } from 'node:fs';
import { ValidationModel, type Infer, type ModelFields } from 'licanius';

class LineItem extends ValidationModel {
  static readonly fields = {
    quantity: { type: 'int64', gt: 0n },
  } as const satisfies ModelFields;
}

class Order extends ValidationModel {
  static readonly fields = {
    order_id: { type: 'uint64', eq: 9007199254740993n },
    note: { type: 'utf8', nullable: true },
    items: { type: 'list', item: { type: 'struct', fields: LineItem.fields } },
  } as const satisfies ModelFields;
}

type OrderRow = Infer<typeof Order>;
const order = Order.compile();
console.log(order.validateIpc(readFileSync('valid.arrow')).valid); // true
```

`Infer<typeof order>` also works on a compiled model from either API. The inferred row has required fields, including `note: string | null`, and a readonly list of items with `quantity: bigint`. Validation accepts Arrow data and returns a report. It never constructs row instances. TypeScript annotations alone disappear at runtime, so declare each physical type in `fields`. No decorators are needed.

`Order.compile(options?)` uses the runtime class name and the nearest static `fields` declaration. To extend a base class's fields, spread them into the new declaration. Compilation snapshots the declarations. Later edits leave existing plans unchanged. Use `defineModel(name, fields, options?)` for an explicit name that survives bundler renaming.

### Field declarations

Use a scalar type name directly, such as `id: 'uint64'`, or an object with a `type` and the applicable options. Declaration order follows JavaScript own property order. Use a plain object with enumerable string keys. Accessors, proxies, unknown rules, cycles and incompatible literal types fail at compilation.

| Type | Literal and rule options |
|---|---|
| `int8`, `int16`, `int32`, `uint8`, `uint16`, `uint32`, `float32`, `float64` | Use a representable finite `number`. Numeric rules are `eq`, `ne`, `gt`, `ge`, `lt`, `le`, `multipleOf` and `oneOf`. |
| `int64`, `uint64` | Same numeric rules with `bigint` literals, including small bounds like `0n`. |
| `bool` | Use `boolean` with `eq`, `ne` or `oneOf`. |
| `utf8`, `largeutf8` | Strings support length, `minByteLength`, `maxByteLength`, `exactByteLength`, `notBlank: true`, `startsWith`, `endsWith`, `contains`, `pattern` (search string) and `oneOf`. |
| `binary`, `largebinary` | Length and `oneOf` with fixed, unshared `Uint8Array` values. |
| `list`, `struct` | Lists take an `item` declaration and optional length rules. Structs take a `fields` object. |

Use `minLength`, `maxLength` or `exactLength` for code points, bytes or list elements. A named field may set `alias` to its Arrow source name. Reports and inferred types keep the declared name. Fields and list items default to non-nullable. Set `nullable: true` at each level that permits nulls. The root rejects extra columns by default. Pass `{ extra: 'ignore' }` to allow them.

Both forms accept `{ limits }` with the same limits as `loadContract`. Compilation expands reused fields by value and creates a temporary version 1 JSON string and UTF-8 buffer in JavaScript. The artifact byte limit applies to that encoding. Native parsing and compilation use the managed workspace limit. The JavaScript allocations are separate from that budget. For temporal, decimal, encoded, predicate, dataset and other declarations outside this authoring subset, use `loadContract` with a portable contract.

## Loading a portable contract

Load the contract bytes exported by Python's `licanius.export_contract()`. The examples and the original Python 0.14 export are available in the [Phase 0.15 plan](https://github.com/eddiethedean/licanius/blob/release/phase-0.15/docs/phases/0.15.md#installed-workflow).

```js
import { readFileSync } from 'node:fs';
import { loadContract } from 'licanius';

const contract = loadContract(readFileSync('order.contract.json'));
const report = contract.validateIpc(readFileSync('invalid.arrow'), { maxErrors: 1 });
console.log(report.status, report.errorCount, report.errors);
```

Use `contract.validateTable(table)` for an existing Apache Arrow JS table. Both methods are synchronous. Call them in a Node worker thread when validation needs to run off the calling thread. An IPC source must be a fixed, unshared `Uint8Array` or `Buffer` containing one little-endian uncompressed V5 IPC stream with an explicit end marker. The table route checks the layouts and serializes to IPC. The addon snapshots the exact input view.

The report is immutable. Row positions and exact counts are BigInts. For JSON, pass a replacer to `JSON.stringify` that converts each BigInt to its decimal string. Invalid data and metadata return reports. Malformed input, exhausted limits and insufficient managed workspace raise a `LicaniusError` with a stable `code`.

The candidate targets Node 22.14+, 24.x and 26.x on Linux x64 and ARM64 with glibc 2.28+, macOS 15+ Apple Silicon and Windows x64. See the [support matrix and evidence gates](https://github.com/eddiethedean/licanius/blob/release/phase-0.15/docs/phases/0.15.md#routes-and-supported-layouts) for layout coverage and qualification status.
