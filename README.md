# Licanius

![Licanius sword logo](https://raw.githubusercontent.com/eddiethedean/licanius/719054e1a0ac4d2b800b64d014ba84ed77b13e82/docs/assets/licanius-mark.png)

[![PyPI version](https://img.shields.io/pypi/v/licanius?label=PyPI&logo=pypi&logoColor=white&color=087f8c)](https://pypi.org/project/licanius/)
[![npm version](https://img.shields.io/npm/v/licanius?label=npm&logo=npm&logoColor=white&color=087f8c)](https://www.npmjs.com/package/licanius)
[![Documentation status](https://readthedocs.org/projects/licanius/badge/?version=v0.21.0)](https://licanius.readthedocs.io/en/v0.21.0/)
[![CI status](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/License-MIT-087f8c)](https://licanius.readthedocs.io/en/v0.21.0/LICENSE)

**Validate batches in Python, JavaScript and TypeScript.**

Define a schema once and validate records, columns, UTF-8 CSV, JSON or CPU Arrow data. Get an exact failure count and an ordered sample of issues. Python and Node.js can both export and load the same contract, check conversions and return normalized data. Validation is strict by default.

**0.21.0** · [Validate CSV as you read it](#validate-csv-as-you-read-it) in Python and Node.js. Pass accepted records straight to a DataFrame, SQL query or database import.

[Documentation](https://licanius.readthedocs.io/en/v0.21.0/) · [Start with Node.js](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/NODE/) · [Start with Python records](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/QUICKSTART/#python-records) · [Start with Arrow](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/QUICKSTART/#arrow-tables) · [API reference](https://licanius.readthedocs.io/en/v0.21.0/docs/API/) · [Node API](https://licanius.readthedocs.io/en/v0.21.0/docs/NODE_API/) · [Release notes](https://github.com/eddiethedean/licanius/blob/main/docs/releases/0.21.0.md) · [Benchmarks](https://licanius.readthedocs.io/en/v0.21.0/docs/BENCHMARKS/)

## Install

[Release files and checksums](https://github.com/eddiethedean/licanius/blob/main/docs/releases/0.21.0.md#publication) · [Upgrade from 0.20](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/MIGRATIONS/#upgrade-to-021)

```sh
npm install licanius@0.21.0
```

Use Node.js 22.14 or later in the 22.x line, 24.x or 26.x. Both `validateTable` and `normalizeTable` need `apache-arrow@21.2.0`. [Node platforms and installation](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/INSTALL/#nodejs)

```bash
python -m pip install --only-binary=:all: "licanius==0.21.0"
```

Use standard CPython 3.11–3.14. The base install includes the native records and columns adapters, including on native Windows ARM64. Add `licanius[csv]` for CSV, `licanius[json]` for raw JSON and `licanius[arrow]` for PyArrow, and keep every Licanius Python distribution on the same version. [Python records quickstart](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/QUICKSTART/#python-records) · [Install options](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/INSTALL/) · [Platform matrix](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/INSTALL/#tested-compatibility)

## <a name="filter-a-csv-file"></a>Validate CSV as you read it

Give your CSV consumer a stream that checks each record against your schema as it reads. Licanius forwards the original header and every passing record, so you can skip invalid rows without building a DataFrame or writing an intermediate file.

The example runs unchanged with either Python installation. [Node.js](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/NODE/#csv) includes CSV support.

| Python installation | Command |
|---|---|
| Records, columns and CSV | `python -m pip install "licanius[csv]==0.21.0"` |
| [Standalone CSV](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/INSTALL/#standalone-adapters) | `python -m pip install "licanius.csv==0.21.0"` |

```python
import licanius.api as lc
import licanius.csv as csv_reader


class Order(lc.ValidationModel):
    order_id: int
    quantity: lc.PositiveInt


orders = csv_reader.read(b'order_id,quantity\n1,"2"\n2,0\n3,5\n')
with orders.open_valid_csv(Order, coerce=True) as accepted:
    filtered = accepted.read()
    print(accepted.report.rows_examined, accepted.rows_skipped)  # 3 1

assert filtered == b'order_id,quantity\n1,"2"\n3,5\n'
```

CSV cells start as text. With `coerce=True`, Licanius checks `"2"` as an integer and preserves its quotes in the stream. Order 2 drops out because its quantity is zero. The final report covers all three orders.

| Goal | Python | Node.js |
|---|---|---|
| Count failures and inspect a sample | `validate` | `validateCsv` |
| Get typed rows only if every row passes | `normalize` | `normalizeCsv` |
| Stream accepted model fields as typed rows | `open_valid_rows` | `openValidCsvRows` |
| Handle accepted and rejected records in one pass | `open_csv_events` | `openCsvEvents` |
| Stream the original bytes of accepted rows | `open_valid_csv` | `openValidCsv` |

For a UTF-8 file, use `csv_reader.read("orders.csv")`. With the facade you can also use `import licanius as lc` and `lc.csv.read("orders.csv")`. Pass `accepted` directly to a consumer inside the `with` block. Read to the end before checking totals. A malformed record can interrupt the stream after earlier bytes have reached the consumer.

**Byte filters keep every column**, including columns the model ignores. To omit sensitive columns, [stream typed rows](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/#stream-typed-orders) and write only the fields the destination needs.

[Read with pandas](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/#read-with-pandas) · [Stream PyArrow batches](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/#stream-batches-with-pyarrow) · [Read with Polars](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/#read-with-polars) · [Query with DuckDB](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/#query-with-duckdb) · [Load PostgreSQL with Psycopg](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/#copy-into-postgresql-with-psycopg) · [CSV settings and limits](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/#dialect-and-limits)

## Validate JavaScript records

Save as `orders.mjs` and run `node orders.mjs`. The second row fails the quantity rule.

```js
import { lc } from 'licanius';

const Order = lc.object({ id: lc.uint64(), quantity: lc.int32().positive() });
const report = Order.validateRecords([
  { id: 9007199254740993n, quantity: 2 },
  { id: 9007199254740994n, quantity: 0 },
]);
console.log(report.errorCount, report.errors[0].path); // 1n [ 'quantity' ]
```

Use `bigint` for 64-bit integers in records. In TypeScript, `type OrderRow = lc.Infer<typeof Order>` infers the row type. [TypeScript example](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/NODE/#typescript) · [Reuse a Python contract](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CONTRACTS/#load-in-nodejs) · [Reports and unsupported inputs](https://licanius.readthedocs.io/en/v0.21.0/docs/NODE_API/#reports)

### Normalize JavaScript columns

Keep identifiers as strings until conversion so a JavaScript Number cannot round them. A bad value anywhere in the batch leaves `output` null.

```js
import { lc } from 'licanius';

const Order = lc.object({ id: lc.uint64() });
const input = { id: ['9007199254740993'] };
const { report, output } = Order.normalizeColumns(input, { coerce: true });
report.raiseForErrors();
console.log(output.id[0]); // 9007199254740993n
```

## <a name="quick-start"></a>Read a source

Create a reader with `lc.records.read_one()`, `lc.records.read()`, `lc.columns.read()`, `lc.csv.read()`, `lc.json.read()` or `lc.arrow.read()`. The reader consumes the input when you call an operation. `validate` returns a report. `normalize` returns `(report, output)`, with output keyed by Python field names. Validation is strict unless you pass `coerce=True`.

```python
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel):
    order_id: Annotated[int, lc.Alias("orderId")]
    quantity: Annotated[int, lc.Ge(1)]


rows = [{"orderId": 1, "quantity": 2}, {"orderId": 2, "quantity": "3"}]
reader = lc.records.read(rows)

report = reader.validate(Order)
print(report.error_count, report.errors[0].code)  # 1 type_mismatch

report, normalized = reader.normalize(Order, coerce=True)
print(normalized)  # [{'order_id': 1, 'quantity': 2}, {'order_id': 2, 'quantity': 3}]
```

An aliased field accepts only its alias, so a row keyed `order_id` would report `forbidden_name`. [Readers and sessions](https://licanius.readthedocs.io/en/v0.21.0/docs/API/#readers) · [Coercion guide](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/COERCION/)

## Validate columns and reuse a contract

Use `lc.columns.read()` when your Python data already consists of named lists or tuples. Reuse the same model and rules across columns and records. To carry that model between jobs, export it with `lc.export_contract(Model.compile())` and pass the resulting bytes to `lc.load_contract()` in the receiving job.

[Python columns](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/COLUMNS/) · [Export and load a contract](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CONTRACTS/)

## Read your own source

Subclass `lc.records.Reader`, `lc.columns.Reader`, `lc.csv.Reader`, `lc.json.Reader` or `lc.arrow.Reader` and implement `open_source`. The example adapts Python’s `csv.DictReader`. For native CSV, use `lc.csv.read` directly. A context manager keeps the source open, and repeat scans within that session require a reader that can restart traversal. [Reader sessions](https://licanius.readthedocs.io/en/v0.21.0/docs/API/#reader-sessions)

```python
import csv
import io
from contextlib import contextmanager
from dataclasses import dataclass

import licanius as lc


class Order(lc.ValidationModel):
    order_id: int
    quantity: int


@dataclass(frozen=True)
class CsvOrders(lc.records.Reader):
    text: str

    @contextmanager
    def open_source(self):
        yield csv.DictReader(io.StringIO(self.text))


reader = CsvOrders("order_id,quantity\n1,2\n2,x\n")
report = reader.validate(Order, coerce=True)
print(report.error_count, report.errors[0].row, report.errors[0].field)  # 1 1 quantity
```

## <a name="reports"></a>Read a report

`validate` and Arrow's `check_schema` return an immutable `ValidationReport`. The report is the first item in the pair returned by `normalize`. It holds counts, a bounded sample of issues with their paths, optional grouped counts and the managed native workspace used. Reports omit cell values.

```python
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel):
    order_id: int
    quantity: Annotated[int, lc.Ge(1)]


rows = [
    {"order_id": 1, "quantity": 0},
    {"order_id": "2", "quantity": 0},
    {"order_id": 3, "quantity": 5},
]
options = lc.ValidationOptions(max_errors=2, summarize=True)
report = lc.records.read(rows).validate(Order, options=options)

print(report.status, report.rows_examined, report.error_count, report.truncated)
# invalid 3 3 True

for issue in report.errors:
    print(issue.row, issue.render_path(), issue.code, issue.message)
# 0 quantity lower_bound Value must be at least 1.
# 1 order_id type_mismatch Value has the wrong type.

for failure in report.failure_summary:
    print(failure.field, failure.code, failure.count)
# order_id type_mismatch 1
# quantity lower_bound 2

try:
    report.raise_for_errors()
except lc.ValidationError as exc:
    print(exc.report is report)  # True
```

- **Status.** `status` is `valid`, `invalid` or `unsupported`. The `stage` is `metadata` for an Arrow schema check, a column-name failure or a CSV header mismatch, `data` for a completed scan and `None` for an unsupported request.
- **Counts.** `error_count` is the exact number of issues and `rows_examined` the number of rows checked. An unsupported request examines zero rows and has `error_count=None`.
- **Samples.** `errors` keeps the first `max_errors` issues in a fixed order, and `truncated` tells you more were found. Each issue has a `row`, `field`, `path`, `code` and `message`, and `render_path()` prints nested paths such as `products[1].quantity`.
- **Summaries.** Pass `options=lc.ValidationOptions(summarize=True)` for exact counts by field and code in `failure_summary`, even with `max_errors=0`. This works on Arrow, records, columns, CSV and standalone JSON. Embedded JSON decoders still return an unsupported report for summaries.
- **Resources.** `workspace` reports the managed native bytes against `max_workspace_bytes`, and `execution` reports the workers and SIMD kernels used.
- **Errors.** `raise_for_errors()` raises `ValidationError` for invalid data, its subclass `SchemaMismatchError` for invalid metadata, or `UnsupportedOperationError` for a capability gap. Each exception carries the report.

[Reports and issues](https://licanius.readthedocs.io/en/v0.21.0/docs/API/#reports-and-issues) · [Memory, limits and diagnostics](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/RESOURCES/)

## <a name="arrow-tables"></a><a name="flat-json"></a>One model, three formats

Nest models and lists, and check the same model against Python records, JSON and Arrow. Install `licanius[arrow,json]` to run this example.

```python
import json
from typing import Annotated

import licanius as lc
import pyarrow as pa


class Product(lc.ValidationModel):
    name: str
    quantity: lc.PositiveInt


class Order(lc.ValidationModel):
    id: lc.UInt64
    products: Annotated[list[Product], lc.MinLength(1)]


orders = [{"id": 1, "products": [{"name": "bolt", "quantity": 1}, {"name": "nut", "quantity": 0}]}]
arrow_schema = pa.schema([
    ("id", pa.uint64()),
    ("products", pa.list_(pa.struct([("name", pa.string()), ("quantity", pa.int64())]))),
])

for reader in (
    lc.records.read(orders),
    lc.json.read(json.dumps(orders).encode()),
    lc.arrow.read(pa.Table.from_pylist(orders, schema=arrow_schema)),
):
    issue = reader.validate(Order).errors[0]
    print(issue.render_path(), issue.code)  # products[1].quantity lower_bound
```

Paths use Python field names and zero-based list indices. [Python records](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/ROWS/) · [JSON guide and limits](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/JSON/) · [Arrow validation](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/ARROW/) · [Nested models and lists](https://licanius.readthedocs.io/en/v0.21.0/docs/API/#nested-models-and-lists)

## Validate a dictionary of lists

With `licanius[arrow]`, validate the quantities for three orders. Orders 1 and 2 share a list whose second item fails. Both failures have the path `qty[1]`. With the detail cap set to one, the report counts both and shows only row 1.

```python
from typing import Annotated
import licanius as lc
import pyarrow as pa

class Order(lc.arrow.Model):
    qty: Annotated[list[Annotated[lc.Int32, lc.Gt(0)]], lc.arrow.Dictionary(lc.Int8)]

values = pa.array([[2, 3], [4, 0]], pa.list_(pa.int32()))
qty = pa.DictionaryArray.from_arrays(pa.array([0, 1, 1], pa.int8()), values)
batch = pa.record_batch({"qty": qty})
report = lc.arrow.read(batch).validate(Order, options=lc.ValidationOptions(max_errors=1))
print(report.error_count, report.errors[0].row, report.errors[0].path)  # 2 1 ('qty', 1)
```

[Run the same check in Node.js](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/NODE/#encoded-lists) · [Check transport support](https://licanius.readthedocs.io/en/v0.21.0/docs/releases/0.20.0/#layout-support)

## Convert Arrow text views

Use `licanius[arrow]` for this example. The producer sends an order ID as a text view. Check the original layout first, then request an exact unsigned integer.

```python
import licanius as lc
import pyarrow as pa


class TextOrder(lc.arrow.Model):
    order_id: lc.arrow.Utf8View


class Order(lc.ValidationModel):
    order_id: lc.UInt64


table = pa.table({"order_id": pa.array(["9007199254740993"], type=pa.string_view())})
reader = lc.arrow.read(table, text_sources={"order_id": lc.arrow.Utf8View})
assert reader.validate(TextOrder).valid
assert reader.validate(Order).errors[0].code == "physical_type"
report, output = reader.normalize(Order, coerce=True)
report.raise_for_errors()
print(output.column("order_id").to_pylist())  # [9007199254740993]
```

Use `reader.validate(Order, coerce=True)` to check conversion without allocating an output table. For Node.js, [pass an IPC stream](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/NODE/#convert-arrow-text-views). Arrow JS tables support Null, Float16 and fixed-size binary. Use IPC or direct buffers for strict validation of binary, UTF-8 and list views in Node.js.

## <a name="why-licanius"></a>More in the guides

- [Share fields with model inheritance](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/SCHEMAS/#share-fields-with-inheritance) and declare [text, binary and membership rules](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/SCHEMAS/#text-binary-and-membership). [Schema guide](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/SCHEMAS/)
- [Check order and totals across Arrow batches](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/DATASETS/) with ordered dataset rules, and [compare fields](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/PREDICATES/) with typed predicates.
- [Validate timestamps and decimals](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/ARROW/#validate-timestamps-and-decimals), [convert Arrow text columns](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/ARROW/#explicit-arrow-text-conversion) to typed tables, and validate [dictionary and run-end encoded columns](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/ARROW/#encoded-columns).
- [Bound workspace, rows and output](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/RESOURCES/), and keep exact counts with capped detail. [Memory, limits and diagnostics](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/RESOURCES/)

## <a name="performance-and-memory-at-a-glance"></a>Benchmarks

[CSV benchmarks](https://licanius.readthedocs.io/en/v0.21.0/docs/BENCHMARKS/#csv-validation-and-filtering) cover validation, normalization, byte filtering and pandas imports on million-row files. The measurements come from development builds and include separate checks for managed workspace and process memory.

[Node records and JSON comparisons](https://licanius.readthedocs.io/en/v0.21.0/docs/BENCHMARKS/#nodejs-records-and-json) cover Ajv, Typia and Zod. Compare default checks and opt-in trusted reads separately.

In a [Python 0.15.0 reader comparison](https://licanius.readthedocs.io/en/v0.21.0/docs/BENCHMARKS/#python-0150-records-and-json) on Apple M4 Pro, validating 500,000 numeric rows with one failing row per thousand took 7.323 ms for prepared records and 25.422 ms for JSON bytes. The local build took 32.1% and 39.3% less time respectively than 0.14.0. Multilingual JSON took 3.5% longer.

On Apple M4 Pro with CPython 3.11.14 and 0.14.0 wheels built from `971ab344`, Licanius Columns counted 244 failed cells across one million rows in 6.72 ms. Polars expressions took 12.63 ms. Every route started from the same Python lists, and timing included DataFrame construction and other required input conversions. The C6 qualification separately measured flat and nested validation, normalization, and managed workspace. [Python-list comparison](https://licanius.readthedocs.io/en/v0.21.0/docs/benchmark-results/phase-0.14-columns-peers/) · [Optimized C6 results](https://licanius.readthedocs.io/en/v0.21.0/docs/releases/0.14.0/#rerun-after-the-columns-optimizations) · [Known performance differences](https://licanius.readthedocs.io/en/v0.21.0/docs/releases/0.14.0/#known-performance-differences) · [Reproduce the Python-list benchmark](https://licanius.readthedocs.io/en/v0.21.0/benchmarks/#phase-014-python-list-competitor-benchmarks)

## Compatibility

Python adapter wheels target x86-64 and ARM64 on Linux and Windows, plus Apple Silicon on macOS. Windows ARM64 covers records, columns, CSV, JSON and direct Arrow producers. [Supported inputs](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/INPUTS/#supported-inputs-and-types) · [Roadmap](https://licanius.readthedocs.io/en/v0.21.0/ROADMAP/)

<a name="documentation-and-contributing"></a>[Contributing](https://licanius.readthedocs.io/en/v0.21.0/CONTRIBUTING/) · [Changelog](https://licanius.readthedocs.io/en/v0.21.0/CHANGELOG/) · [Support](https://licanius.readthedocs.io/en/v0.21.0/SUPPORT/) · [Issues](https://github.com/eddiethedean/licanius/issues) · [MIT license](https://licanius.readthedocs.io/en/v0.21.0/LICENSE) · [Third-party notices](https://licanius.readthedocs.io/en/v0.21.0/LICENSES/THIRD-PARTY-NOTICES/)
