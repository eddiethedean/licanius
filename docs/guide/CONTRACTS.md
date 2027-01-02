# Save and load a validation contract

Export a compiled model as version 1 JSON bytes from either Python or Node.js. Load it in the other runtime without carrying application code. The contract preserves field order, aliases, constraints and exact type parameters. Reader support depends on the operation. [Install options](INSTALL.md) · [Supported declarations](../phases/portable-contract-v1.md)

**0.21.** Reuse existing v1 models with [CSV](CSV_RECORDS.md). Header names, delimiter, null tokens, conversion options and limits belong to each reader. Configure them on both sides. Check support for the intended operation, including `filter` when forwarding accepted records.

**0.20.** A v1 declaration with `kind: "extension"` requires a 0.20.0 or newer reader. [Upgrade receivers first](MIGRATIONS.md#upgrade-to-020). A successful load establishes that the reader understands the declaration. Check [transport support](../releases/0.20.0.md#layout-support) separately. For example, Node can load a dictionary of extension values but needs buffer descriptors to distinguish the marker placement.

Upgrade receivers to 0.19.0 before sending [composed storage](ARROW.md#composed-storage), including dictionary text or a storage marker on a list item. The contract stays at v1. A receiver must also support the physical layout on the intended route. [Upgrade checklist](MIGRATIONS.md#upgrade-to-019)

Upgrade receivers to at least 0.18.0 before sending any [collection or union tags](MIGRATIONS.md#upgrade-to-018). The logical visit limit is a reader setting and stays outside the contract.

Upgrade receivers to at least 0.17.0 before sending contracts that declare Null, Float16, fixed-size binary, BinaryView or Utf8View. A 0.16 loader rejects those tags. Selecting a UTF-8 view as the source for an existing integer field leaves that field's contract unchanged. [Upgrade guidance](MIGRATIONS.md#upgrade-to-017)

## Reuse a model across records and columns

Install the facade for this example. The first block writes a contract file. Run the second block in a separate process in the same directory.

```python
from pathlib import Path
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel):
    quantity: Annotated[int, lc.Alias("qty"), lc.Gt(0)]


Path("order.contract.json").write_bytes(lc.export_contract(Order.compile()))
```

```python
from pathlib import Path

import licanius as lc


schema = lc.load_contract(Path("order.contract.json").read_bytes())
records = lc.records.read([{"qty": 2}, {"qty": 0}]).validate(schema)
columns = lc.columns.read({"qty": [2, 0]}).validate(schema)
assert schema.model_name == "Order"
for report in (records, columns):
    assert report.error_count == 1
    assert [(issue.row, issue.path, issue.code) for issue in report.errors] == [
        (1, ("quantity",), "lower_bound"),
    ]
```

A standalone consumer can import `load_contract` from `licanius.api` and its reader from the installed adapter. Export a schema with explicit predicates or dataset rules by passing those rules to `Model.compile()` before exporting. An exclusion keeps the inherited declaration in the contract, so export raises `SchemaError` if the excluded field uses a type or rule that Licanius does not support. The model itself still compiles and validates.

## Load in Node.js

Run the first Python block above to create `order.contract.json`. In that directory, [install the Node package](INSTALL.md#nodejs), save this example as `check.mjs` and run `node check.mjs`.

```js
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { loadContract } from 'licanius';

const order = loadContract(readFileSync('order.contract.json'));
assert.equal(order.modelName, 'Order');
for (const report of [
  order.validateRecords([{ qty: 2n }, { qty: 0n }]),
  order.validateJson('[{"qty":2},{"qty":0}]'),
]) {
  assert.equal(report.status, 'invalid');
  assert.equal(report.errorCount, 1n);
  const issue = report.errors[0];
  assert.deepEqual([issue.row, issue.path, issue.code], [1n, ['quantity'], 'lower_bound']);
}
```

Python `int` maps to Int64 here. Record values use BigInt while JSON uses integer tokens. Both readers accept the input alias `qty` and report the declared name `quantity`. Both bindings validate strictly by default and support explicit conversion and normalization. Check [route support](../NODE_API.md#validation-methods) before reusing a contract that includes Arrow-specific declarations.

## Export from Node.js

Run this module in a writable directory. Ordered entries keep the declared field order even for integer-like names.

```js
import { writeFileSync } from 'node:fs';
import { lc } from 'licanius';

const Order = lc.objectEntries([
  ['order_id', lc.uint64().alias('orderId')],
  ['quantity', lc.int32().positive()],
]).compile({ name: 'Order' });
writeFileSync('node-order.json', Order.exportContract());
```

In the same directory, load the file in Python and check that the canonical bytes survive the round trip. The identifier stays exact.

```python
from pathlib import Path
import licanius as lc

artifact = Path("node-order.json").read_bytes()
plan = lc.load_contract(artifact)
assert lc.export_contract(plan) == artifact
source = [{"orderId": "9007199254740993", "quantity": 2}]
report, rows = lc.records.read(source).normalize(plan, coerce=True)
assert report.valid and rows == [{"order_id": 9007199254740993, "quantity": 2}]
```

## Compile scalar schemas at runtime

Use an ordered tuple of `RuntimeField` declarations when your application already knows the fields and scalar types. Specify types and constraints explicitly.

```python
import licanius.api as lc
import licanius.columns as columns


schema = lc.compile_schema((
    lc.RuntimeField("quantity", lc.Int64().where(lc.Gt(0)).alias("qty")),
))
assert columns.read({"qty": [2]}).validate(schema).valid
```

## Control loading limits

Pass exact `bytes` to `load_contract`. The loader checks the declared version, data and rules without executing Python from the artifact. `ContractLimits` independently bounds bytes, JSON depth, fields, metadata and managed compilation workspace. The defaults include 2 MiB of artifact bytes and 256 MiB of managed workspace. Invalid or unsupported declarations raise `SchemaError`, exceeded configurable size limits raise `LimitExceededError`, and insufficient managed workspace raises `MemoryBudgetError`. Check file size in your application before reading an untrusted file into memory.

Reader options, data sources and native execution plans stay in the receiving process. For the JavaScript option names, see [Node limits](../NODE_API.md#options-and-limits). [API reference](../API.md#portable-schemas-and-runtime-fields) · [Version 1 catalog](../phases/portable-contract-v1.md) · [Limits](../phases/0.14.md#limits-and-failure-behavior)
