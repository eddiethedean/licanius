# Licanius for Node.js

Define models in JavaScript or TypeScript, or load an exported Licanius version 1 contract to validate CPU Arrow data. The Rust addon ships in the npm tarball. The IPC route needs no Apache Arrow JS installation. The table route uses the optional `apache-arrow@21.2.0` peer.

## Install the candidate

```sh
npm install ./licanius-0.15.0.tgz
npm install apache-arrow@21.2.0
```

## Authoring models in Node

### TypeScript classes

Use `@field` on each public instance field of a `ValidationModel` subclass. Compile once and reuse the plan with IPC bytes or Arrow JS tables. These examples use the published 14B order fixtures.

```ts
import { readFileSync } from 'node:fs';
import { field, ValidationModel, type Infer } from 'licanius';

class LineItem extends ValidationModel {
  @field('int64', { gt: 0n })
  quantity!: bigint;
}

class Order extends ValidationModel {
  @field('uint64', { eq: 9007199254740993n })
  order_id!: bigint;

  @field('utf8', { nullable: true })
  note!: string | null;

  @field('list', { item: LineItem })
  items!: readonly LineItem[];
}

type OrderRow = Infer<typeof Order>;
const order = Order.compile();
const report = order.validateIpc(readFileSync('invalid.arrow'));
console.log(report.errorCount); // 3n
```

Compile with standard TypeScript decorators. For example, save the code as `order.mts` and use TypeScript 5.9.3 with Node typings installed.

```sh
npx tsc --strict --target ES2022 --module NodeNext order.mts
node order.mjs
```

Leave `experimentalDecorators` and `emitDecoratorMetadata` off. Importing Licanius supplies a non-enumerable `Symbol.metadata` when missing on an extensible `Symbol`. No reflection library is required. TypeScript checks the property type against the physical type and nullability. Each 64-bit integer uses `bigint`, including rule literals. For a single nested struct, use `@field('struct', { fields: LineItem })`.

`Order.compile(options?)` uses the runtime class name and reads decorator metadata without constructing instances or evaluating field initializers. Decorated fields inherit in base order. Redeclaring a field with a decorator replaces its descriptor in place. Duplicate decorators and mixing decorated fields with a static `fields` declaration in one class hierarchy are errors.

`Infer<typeof Order>` and `Infer<typeof order>` describe the logical row. Keep public data properties limited to decorated fields. TypeScript sees all public data properties, while the runtime schema includes only decorated fields. Validation takes Arrow data and returns a report.

### JavaScript declarations

Use `defineModel(name, fields, options?)` for an explicit model name and a plain object declaration. This API also works in TypeScript.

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

Existing classes with `static readonly fields` remain supported. The nearest static declaration replaces the entire base declaration. All APIs snapshot the schema at compilation. Later edits leave existing plans unchanged.

### Field declarations

Pass rules in the second argument of `@field(type, options)`. In a plain declaration, use a scalar type name such as `id: 'uint64'`, or an object with a `type` and the same options. Use a plain object with enumerable string keys. Declaration order follows JavaScript own property order. Accessors, proxies, unknown rules, cycles and incompatible literal types fail explicitly.

| Type | Literal and rule options |
|---|---|
| `int8`, `int16`, `int32`, `uint8`, `uint16`, `uint32`, `float32`, `float64` | Use a representable finite `number`. Numeric rules are `eq`, `ne`, `gt`, `ge`, `lt`, `le`, `multipleOf` and `oneOf`. |
| `int64`, `uint64` | Same numeric rules with `bigint` literals, including small bounds like `0n`. |
| `bool` | Use `boolean` with `eq`, `ne` or `oneOf`. |
| `utf8`, `largeutf8` | Strings support length, `minByteLength`, `maxByteLength`, `exactByteLength`, `notBlank: true`, `startsWith`, `endsWith`, `contains`, `pattern` (search string) and `oneOf`. |
| `binary`, `largebinary` | Length and `oneOf` with fixed, unshared `Uint8Array` values. |
| `list`, `struct` | Lists take an `item` declaration and optional length rules. Structs take a `fields` object. |

Use `minLength`, `maxLength` or `exactLength` for code points, bytes or list elements. A named field may set `alias` to its Arrow source name. Reports and inferred types keep the declared name. Fields and list items default to non-nullable. Set `nullable: true` at each level that permits nulls. The root rejects extra columns by default. Pass `{ extra: 'ignore' }` to allow them.

All forms accept `{ limits }` with the same limits as `loadContract`. Compilation expands reused fields by value and creates a temporary version 1 JSON string and UTF-8 buffer in JavaScript. The artifact byte limit applies to that encoding. Native parsing and compilation use the managed workspace limit. The JavaScript allocations are separate from that budget. For temporal, decimal, encoded, predicate, dataset and other declarations outside this authoring subset, use `loadContract` with a portable contract.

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
