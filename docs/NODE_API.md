# Node.js API

Import `lc`, `loadContract` and `LicaniusError` from `licanius` using ESM or CommonJS. Version 0.15.0 provides synchronous strict validation. For installation and runnable JavaScript and TypeScript examples, see the [Node guide](guide/NODE.md).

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

## Validation methods

Each method takes the input followed by an optional options object and returns a `ValidationReport`. For large batches, call the method in a Node worker thread with a plan compiled in that worker. Input must stay stable until the call returns. Node has no coercion, normalization or contract export in this release.

| Method | Input | Route restrictions |
|---|---|---|
| `validateRecord` | One plain object | Use own enumerable string data properties and an ordinary or null prototype. |
| `validateRecords` | Dense array of records | Nested lists must be dense. Accessors and proxies are rejected by default. |
| `validateJson` | Well-formed string or UTF-8 byte view containing one array | No binary fields. Use integer tokens for integers and a fraction or exponent for floats. |
| `validateIpc` | Fixed, unshared `Uint8Array` or `Buffer` | One uncompressed little-endian V5 IPC stream with an explicit end marker. |
| `validateTable` | Apache Arrow JS 21.2.0 `Table` | Checked serialization to IPC within the call. |

Records and JSON accept nested objects, lists, aliases, nullability and strict scalar rules. Arrow-specific storage (including `largeString` and `largeBinary`), exact temporal and decimal types, embedded formats, predicates and dataset rules produce an unsupported report on these routes.

## Arrow

| Physical layout | IPC stream | Arrow JS table |
|---|---|---|
| Boolean, signed and unsigned 8–64-bit integers, Float32, Float64 | Yes | Yes |
| UTF-8 and binary | 32-bit and 64-bit offsets | 32-bit offsets |
| Struct and standard List | Supported children | Supported children |
| Dictionary and run-end encoded primitive values | Supported flat numeric and Boolean layouts | Use IPC |
| Dates, times, timestamps, durations, intervals and decimals | Exact declared parameters | Use IPC |

Physical types must match. For example, a dictionary string column supplied for plain UTF-8 yields a metadata finding. Use `vectorFromArray(values, new Utf8())` for an unencoded column. Extra columns produce `extra_field` by default. Ignoring extra columns still requires structurally readable input. [Detailed layout coverage](phases/0.15.md#routes-and-supported-layouts)

## Trusted records

Only `validateRecord` and `validateRecords` take `trusted: true`. Reserve it for stable objects and arrays you control throughout the entire tree. Use plain data with no hidden properties, symbols, accessors or proxies. Direct reads may run getters or proxy traps. Keep the default descriptor checks for external objects.

Trusted mode preserves strict value rules, extra-field detection and diagnostic order. The compiled plan can use a specialized JavaScript scanner. Summaries, unsupported optimizations and runtimes that disallow dynamic compilation fall back to checked validation. See [measurements and tradeoffs](BENCHMARKS.md#nodejs-records-and-json).

## Reports

| `status` | `valid` | `stage` | `errorCount` | Action |
|---|---|---|---|---|
| `valid` | `true` | `data` | `0n` | Accept the batch. |
| `invalid` | `false` | `metadata` or `data` | Exact BigInt | Check schema or findings. Metadata mismatches examine zero rows. |
| `unsupported` | `false` | `null` | `null` | Inspect `unsupported.adapter`, `feature` and `path`. Choose a compatible route. No rows were scanned. |

`rowsExamined` and summary counts are BigInts. `errors` is an ordered, capped sample. `truncated` indicates omitted findings. `failureSummary` is nullable. Issue `row` is zero-based BigInt or null for schema issues. `path` uses declared names and numeric list indices. Check `pathTruncated` and branch on `code`. To serialize BigInts use `JSON.stringify(report, (_, v) => typeof v === 'bigint' ? v.toString() : v)`.

Node checks options and whether the schema supports the chosen method before reading input. An `unsupported` report tells you nothing about the input's syntax. For example, a binary field makes `validateJson` return `unsupported` even for malformed JSON. With a supported schema, the parser throws `LicaniusError` with code `invalid_json` for malformed syntax, duplicate decoded keys or trailing documents. [Compare both outcomes](guide/NODE.md#handle-the-result).

Invalid declarations or options, malformed input encountered during a scan and exhausted budgets throw `LicaniusError`. Inspect `error.code`, for example `invalid_contract`, `unsupported_contract_version`, `invalid_ipc`, `invalid_options`, `limit_exceeded` or `memory_budget`. [Troubleshooting](guide/TROUBLESHOOTING.md#nodejs)

## Options and limits

| Scope | Defaults |
|---|---|
| Every call | `maxErrors: 100`, `summarize: false`, `memoryBudgetBytes: 67108864` |
| Records and JSON | `maxRows: 4294967295` |
| Records only | `trusted: false` |
| JSON only | `maxJsonBytes: 536870912` |
| IPC and table | `maxIpcBytes: 536870912`, `maxBatches: 65536` |
| Compilation and loading, inside `limits` | `maxArtifactBytes: 2097152`, `maxDepth: 128`, `maxFields: 4096`, `maxMetadataBytes: 8388608`, `maxWorkspaceBytes: 268435456` |

Numeric options use nonnegative safe integers within the native range. Unknown options throw. Set `maxErrors: 0` for counts only. `managedBytes` covers managed scratch and bounded diagnostic work. Account separately for caller data, JavaScript allocations, returned objects, serialization and copying. Arrow reports expose `encodedIpcBytes`, `copiedIpcBytes`, `alignmentCopyUpperBoundBytes` and `decoderPeakUpperBoundBytes`. These figures do not measure process RSS.

### Fixed input limits

The limits below apply to each record, including ignored fields. Exceeding one throws `LicaniusError` with code `limit_exceeded`. Raising `maxJsonBytes` or `memoryBudgetBytes` cannot raise these ceilings. The `maxDepth` option under `limits` controls contract compilation and loading only.

| What is counted | JavaScript records | JSON |
|---|---|---|
| Size | 1 MiB combined UTF-8 keys, text and binary bytes | 1 MiB per encoded array element, including internal whitespace |
| Members | 4,096 values, including the root, containers and list items | 4,096 object members across the element's objects |
| Depth | 32 levels, counting the record as level one and descending for every value | 32 open containers below the outer array |
| String or key | Counts toward the combined payload | 256 KiB per encoded token, including quotes and escapes |
| Number | Subject to the declared numeric type | 1,024 bytes per token, including sign, fraction and exponent |
