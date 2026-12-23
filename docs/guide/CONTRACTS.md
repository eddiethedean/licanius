# Save and load a validation contract

Export a compiled model as version 1 JSON bytes. Load the bytes in another Python 0.14.0 job with a native adapter or [in Node.js](#load-in-nodejs) with npm 0.15.0. Neither consumer needs the original Python class. The contract preserves field order, aliases, supported constraints and exact type parameters. The reader still determines which declarations it can execute. [Install options](INSTALL.md) · [Supported declarations](../phases/0.14.md#support-matrix)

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

Python `int` maps to Int64 here. Record values use BigInt while JSON uses integer tokens. Both readers accept the input alias `qty` and report the declared name `quantity`. Node loads contracts and validates strictly. Export and normalization remain Python operations. Check [route support](../NODE_API.md#validation-methods) before reusing a contract that includes Arrow-specific declarations.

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
