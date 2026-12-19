# Licanius

![Licanius sword logo](https://raw.githubusercontent.com/eddiethedean/licanius/719054e1a0ac4d2b800b64d014ba84ed77b13e82/docs/assets/licanius-mark.png)

[![PyPI version](https://img.shields.io/pypi/v/licanius?label=PyPI&logo=pypi&logoColor=white&color=087f8c)](https://pypi.org/project/licanius/)
[![Documentation status](https://readthedocs.org/projects/licanius/badge/?version=v0.13.0)](https://licanius.readthedocs.io/en/v0.13.0/)
[![CI status](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/License-MIT-087f8c)](https://github.com/eddiethedean/licanius/blob/main/LICENSE)

**Validate batches of data against a Python schema.**

Validate flat and nested records in Arrow, Python, and UTF-8 JSON. Reuse a compiled schema across inputs that support its declared types and storage. Reports give exact failure counts and an ordered, capped sample of diagnostics. Arrow validation borrows compatible buffers.

[Start with Arrow](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/QUICKSTART/#arrow-tables) · [Start with Python records](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/QUICKSTART/#python-records) · [Nested validation](#nested-validation) · [JSON records](#json-records) · [Documentation](https://licanius.readthedocs.io/en/v0.13.0/) · [API reference](https://licanius.readthedocs.io/en/v0.13.0/docs/API/)

Version 0.13 reads every input through a reader. `lc.record`, `lc.records`, `lc.json` and `lc.arrow` wrap a source, and you pass a model to the reader's `validate` or `normalize`. Upgrading from 0.12? See the [migration guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/MIGRATIONS/#upgrade-to-013). The [model inheritance](#reuse-fields-with-model-inheritance), [ordered dataset rules](#check-a-sequence-across-arrow-batches) and [typed predicates](#compare-fields-in-an-order) examples show how to reuse schemas and check values within and across batches. [Release notes](https://licanius.readthedocs.io/en/v0.13.0/docs/releases/0.13.0/) · [Benchmarks](https://licanius.readthedocs.io/en/v0.13.0/docs/BENCHMARKS/)

## Install

These commands install 0.13.0. Keep every Licanius distribution on the same version. [Publication record and checksums](https://licanius.readthedocs.io/en/v0.13.0/docs/releases/0.13.0/#publication) · [Platform support](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/INSTALL/#tested-compatibility)

```bash
python -m pip install --only-binary=:all: "licanius==0.13.0"
```

Use regular CPython 3.11 or later. The base install includes the native records adapter, including on native Windows ARM64. Use `licanius[json]` for raw JSON, `licanius[arrow]` for the PyArrow examples, or both extras to run every example. If a compatible Licanius wheel is unavailable, [build from the source archive](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/INSTALL/#build-from-source).

```bash
python -m pip install --only-binary=:all: "licanius[arrow,json]==0.13.0" "pyarrow==23.0.1"
```

[Python records quickstart](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/QUICKSTART/#python-records) · [Install from a verified wheelhouse](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/INSTALL/#install-from-a-verified-wheelhouse)

## Read a source

Wrap the input in a reader and pass your model to it. `validate` returns a report. `normalize` returns `(report, output)`, with output keyed by Python field names. Validation is strict unless you pass `coerce=True`.

```python
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel):
    order_id: Annotated[int, lc.Alias("orderId")]
    quantity: Annotated[int, lc.Ge(1)]


rows = [{"orderId": 1, "quantity": 2}, {"orderId": 2, "quantity": "3"}]
reader = lc.records(rows)

report = reader.validate(Order)
print(report.error_count, report.errors[0].code)  # 1 type_mismatch

report, normalized = reader.normalize(Order, coerce=True)
print(normalized)  # [{'order_id': 1, 'quantity': 2}, {'order_id': 2, 'quantity': 3}]
```

An aliased field accepts only its alias, so a row keyed `order_id` would report `forbidden_name`. [Readers and sessions](https://licanius.readthedocs.io/en/v0.13.0/docs/API/#readers) · [Migrating from 0.12](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/MIGRATIONS/)

### Read your own source

Subclass `RecordsReader`, `JsonReader` or `ArrowReader` and implement `open_source`. Use `with reader as session:` to keep one session open across several calls.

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
class CsvOrders(lc.RecordsReader):
    text: str

    @contextmanager
    def open_source(self):
        yield csv.DictReader(io.StringIO(self.text))


reader = CsvOrders("order_id,quantity\n1,2\n2,x\n")
report = reader.validate(Order, coerce=True)
print(report.error_count, report.errors[0].row, report.errors[0].field)  # 1 1 quantity
```

## Reuse fields with model inheritance

An account event can have a null sequence number. A payment needs a sequence number and an amount in cents.

```python
from typing import Annotated

import licanius as lc


class AccountEvent(lc.ValidationModel):
    account: Annotated[lc.UInt64, lc.Alias("account.id")]
    sequence: lc.UInt64 | None


class Payment(AccountEvent):
    sequence: lc.UInt64
    cents: lc.NonNegativeInt


print(Payment.compile().fields)  # ('account', 'sequence', 'cents')

payment = {"account.id": 7, "sequence": None, "cents": 25}
report = lc.record(payment).validate(Payment)
print(report.errors[0].field, report.errors[0].code)  # sequence null_not_allowed
```

`Payment` inherits the `"account.id"` alias. Overriding `sequence` keeps its position and replaces its entire annotation, so repeat any alias or constraint you want to keep. [Nested subclasses, multiple bases, and ClassVar](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/SCHEMAS/#share-fields-with-inheritance)

## Check a sequence across Arrow batches

The first batch ends at event 41 and the second starts at 43. Pass both batches to one reader so the check spans the boundary.

```python
import licanius as lc
import pyarrow as pa


class Event(lc.ValidationModel):
    sequence: int


schema = Event.compile(dataset_rules=(
    lc.SequenceStep("next_event", lc.FieldRef("sequence"), step=1),
))
first = pa.record_batch({"sequence": [40, 41]})
second = pa.record_batch({"sequence": [43, 44]})
stream = pa.RecordBatchReader.from_batches(first.schema, [first, second])

issue = lc.arrow(stream).validate(schema).errors[0]
print(issue.row, issue.code, issue.rule_id)  # 2 sequence_step next_event
```

Row numbers start at zero and span the whole stream. Dataset rules run serially on strict CPU Arrow inputs. Use `Monotonic` for ascending order or `GroupCount` and `GroupSum` for contiguous groups in ascending key order. [Ordered dataset guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/DATASETS/)

## Compare fields in an order

Use an item predicate to check that each product ships no more than the ordered quantity. Install the [JSON extra](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/INSTALL/#raw-json) to run this example.

```python
import licanius as lc


class Product(lc.ValidationModel):
    ordered: int
    shipped: int


class Order(lc.ValidationModel):
    products: list[Product]


schema = Order.compile(predicates=(
    lc.ItemPredicate(
        "within_order",
        lc.FieldRef("products"),
        lc.Compare(lc.FieldRef("shipped"), "<=", lc.FieldRef("ordered")),
    ),
))
payload = b'[{"products": [{"ordered": 4, "shipped": 4}, {"ordered": 2, "shipped": 3}]}]'

issue = lc.json(payload).validate(schema).errors[0]
print(issue.render_path(), issue.code, issue.rule_id)  # products[1] predicate_failed within_order
```

Reuse the schema with Python records or compatible Arrow data. Use a row predicate to compare fields elsewhere in the same record. [Typed predicate guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/PREDICATES/)

## Nested validation

Use another `ValidationModel` or a required-key `TypedDict` for a fixed object shape, and `list[T]` for a homogeneous list. The same model checks Python records, JSON and Arrow. Install `licanius[arrow,json]` to run this example.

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
    lc.records(orders),
    lc.json(json.dumps(orders).encode()),
    lc.arrow(pa.Table.from_pylist(orders, schema=arrow_schema)),
):
    issue = reader.validate(Order).errors[0]
    print(issue.render_path(), issue.code)  # products[1].quantity lower_bound
```

Paths use Python field names and zero-based list indices, even when a field has an alias. Use `MinLength`, `MaxLength` or `ExactLength` to constrain a list. Keys remain required when their values are nullable. [Nested models and lists](https://licanius.readthedocs.io/en/v0.13.0/docs/API/#nested-models-and-lists)

## <a name="arrow-tables"></a>Arrow tables, batches, and streams

Pass a CPU Arrow table, batch or stream to `lc.arrow`. Column names, order and physical types must match the model. `check_schema` checks the metadata without scanning values.

```python
from typing import Annotated

import licanius as lc
import pyarrow as pa


class Reading(lc.ValidationModel):
    sensor_id: lc.UInt32
    reading: Annotated[lc.Float64, lc.Ge(0.0)]


table = pa.table({
    "sensor_id": pa.array([10, 11, 12], type=pa.uint32()),
    "reading": [2.5, -3.0, 1.0],
})
reader = lc.arrow(table, workers=4)

print(reader.check_schema(Reading, table.schema).valid)  # True
report = reader.validate(Reading)
print(report.rows_examined, report.error_count)  # 3 1
```

For Arrow streams, row indices are zero-based across all batches. For flat schemas without dataset rules, `workers` sets a ceiling on native parallelism. Nested Arrow validation runs serially. [Arrow validation](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/ARROW/)

## Temporal and decimal validation

Declare units, timezone labels, decimal precision and scale in your model. Use `lc.Decimal(precision=p, scale=s)` for a decimal on every reader. `Ticks(0)` expresses a timestamp floor, and `Coefficient(5)` expresses five-cent increments for a decimal with scale 2. Strict JSON rejects temporal and decimal fields. Pass `coerce=True` to accept strings for the supported Date32, timestamp and decimal subset. [Exact text conversions](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/COERCION/#dates-timestamps-and-decimals) · [Timestamp and Decimal256 ledger example](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/ARROW/#validate-timestamps-and-decimals)

## Convert Arrow text

Map each text column to its offset width in `text_sources`, keyed by Python field name. `normalize` with `coerce=True` returns a typed table.

```python
import licanius as lc
import pyarrow as pa


class Order(lc.ValidationModel):
    order_id: lc.UInt64


source = pa.table({"order_id": ["9007199254740993"]})
reader = lc.arrow(source, text_sources={"order_id": lc.Utf8})

report, table = reader.normalize(Order, coerce=True)
print(table.schema.field("order_id").type, table["order_id"][0])  # uint64 9007199254740993
```

The table is `None` if conversion or validation finds a bad value. `max_output_bytes` bounds the table and defaults to 256 MiB. Unmapped columns can share source buffers, so keep writable aliases of those buffers stable until the last output view is released. [Supported conversions and ownership](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/ARROW/#explicit-arrow-text-conversion)

## <a name="quick-start"></a>Python records

Use `lc.record` for one dictionary and `lc.records` for a finite iterable. Here the scan counts both bad readings and keeps the first detail.

```python
from typing import Annotated

import licanius as lc


class Reading(lc.ValidationModel):
    sensor_id: lc.UInt32
    reading: Annotated[lc.Float64, lc.Ge(0.0)]


rows = [
    {"sensor_id": 10, "reading": 2.5},
    {"sensor_id": 11, "reading": -3.0},
    {"sensor_id": 12, "reading": -1.0},
]
report = lc.records(rows).validate(Reading, options=lc.ValidationOptions(max_errors=1, summarize=True))

print(report.error_count, report.truncated)  # 2 True
print(report.errors[0].row, report.errors[0].code)  # 1 lower_bound
print(report.failure_summary[0].count)  # 2
```

`normalize` returns `None` for the rows if any record is invalid. Both calls leave the original records unchanged. [Python records](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/ROWS/) · [Coercion guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/COERCION/)

## <a name="flat-json"></a>JSON records

Install the [JSON extra](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/INSTALL/#raw-json). `lc.json` takes exact `bytes` containing one UTF-8 JSON array of records and scans them without building Python objects.

```python
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel):
    order_id: lc.UInt64
    quantity: Annotated[lc.UInt16, lc.Ge(1)]


reader = lc.json(b'[{"order_id": 9007199254740993, "quantity": "3"}]')

print(reader.validate(Order).errors[0].code)  # type_mismatch
report, rows = reader.normalize(Order, coerce=True)
print(rows)  # [{'order_id': 9007199254740993, 'quantity': 3}]
```

JSON validation preserves integer IDs above `2**53` and keeps integer and floating-point tokens distinct in strict mode. Malformed documents and duplicate keys raise `JsonDocumentError` with a byte offset. [JSON guide and limits](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/JSON/)

## Text and binary

Declare text with `str` and binary with `bytes`. `MaxLength` counts Unicode code points for text and bytes for binary. Use `MaxByteLength` when a text limit is measured in UTF-8 bytes.

```python
from typing import Annotated

import licanius as lc


class Account(lc.ValidationModel):
    handle: Annotated[str, lc.MaxByteLength(32), lc.Pattern(r"[a-z][a-z0-9_]*", mode="full")]
    status: Annotated[str, lc.OneOf("active", "paused")]
    digest: Annotated[bytes, lc.ExactLength(32)]


report = lc.record({"handle": "ops_2", "status": "unknown", "digest": b"x" * 32}).validate(Account)
print(report.errors[0].field, report.errors[0].code)  # status not_in_set
```

For Arrow, `str` and `bytes` select the 32-bit-offset layouts. For 64-bit offsets, derive the model from `licanius_arrow.Model` and declare `licanius_arrow.LargeUtf8` or `licanius_arrow.LargeBinary`. [Text and binary rules](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/SCHEMAS/#text-binary-and-membership) · [Arrow storage](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/ARROW/#text-and-binary-columns)

`Pattern` searches within a string by default. Use `mode="full"` to check the whole string. A value over 64 KiB of UTF-8 that reaches the regex rule yields `pattern_input_too_long`. `OneOf.from_enum(MyEnum)` checks the enum's stored values. [Rule semantics and limits](https://licanius.readthedocs.io/en/v0.13.0/docs/phases/0.5/#3-length-text-and-regex-rules)

## Encoded Arrow columns

Arrow-only declarations live in `licanius_arrow`. Declare the encoding and its key or run-end type next to the logical scalar. Below, the second run covers rows 2 and 3, and Licanius counts both failures directly from the encoded buffers.

```python
from typing import Annotated

import licanius as lc
import licanius_arrow as arrow
import pyarrow as pa


class Reading(arrow.Model):
    zone: Annotated[lc.UInt8, arrow.Dictionary(lc.Int16)]
    reading: Annotated[lc.Float64, arrow.RunEndEncoded(lc.Int32), lc.Ge(0.0)]


zone = pa.DictionaryArray.from_arrays(
    pa.array([0, 1, 0, 1], type=pa.int16()),
    pa.array([2, 3], type=pa.uint8()),
)
reading = pa.RunEndEncodedArray.from_arrays(
    pa.array([2, 4], type=pa.int32()),
    pa.array([5.0, -1.0]),
)
batch = pa.record_batch([zone, reading], names=["zone", "reading"])

report = lc.arrow(batch).validate(Reading)
print(report.error_count, [issue.row for issue in report.errors])  # 2 [2, 3]
```

Flat and encoded columns can share a model. Nulls follow the field's declared nullability. Compatible buffers are borrowed during the scan. [Encoded Arrow guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/ARROW/#encoded-columns) · [Schema guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/SCHEMAS/)

## <a name="performance-and-memory-at-a-glance"></a>Benchmarks

These measurements predate the 0.13 reader API, and 0.13 has not been re-benchmarked yet. On Python records and JSON, models with aliases, ignored extras, exclusions or embedded formats run a Python pre-pass, so expect lower throughput for those models. [Known limitations](https://licanius.readthedocs.io/en/v0.13.0/docs/releases/0.13.0/#known-limitations)

The released 0.12.1 wheels were benchmarked on Apple Silicon. The repeat of the empty, 8,000-column Arrow text check measured 4.898 ms on 0.12.1 and 4.162 ms on 0.11.0. [Workloads and raw measurements](https://licanius.readthedocs.io/en/v0.13.0/docs/releases/0.12.1/#macos-arm64-benchmarks)

### Earlier benchmarks

The source-built 0.11.0 candidate checked **1 million ordered Arrow events in 43.258 ms** on macOS ARM64. It found 244 sequence gaps and 15 incorrect group totals and retained the first 100 issues. With one worker and the same cap, the scan reserved **61,368 managed bytes** at 100K, 1M, and 5M rows. [Workload and measurements](https://licanius.readthedocs.io/en/v0.13.0/docs/releases/0.11.0/#benchmark-evidence) · [Run the benchmark](https://licanius.readthedocs.io/en/v0.13.0/benchmarks/#phase-011-ordered-arrow-datasets)

| 0.9.0 UTF-8 to UInt64 workload | Median |
| --- | ---: |
| Report on 1M rows with 1,000 invalid tokens, cap 100 | **20.136 ms** |
| Return a typed table from 1M valid rows | **48.247 ms** |

On macOS ARM64 with CPython 3.11.14 and PyArrow 23.0.1, the 0.9.0 qualification wheel reserved **57,081 managed bytes** for these workloads at 100K, 1M, and 5M rows. The 1M-row table retained 8,000,000 bytes of converted values outside that reservation. [0.9.0 measurements and raw data](https://licanius.readthedocs.io/en/v0.13.0/docs/releases/0.9.0/#local-benchmark-evidence) · [Reproduction commands](https://licanius.readthedocs.io/en/v0.13.0/benchmarks/#phase-09-arrow-text-conversion) · [Nested JSON measurements](https://licanius.readthedocs.io/en/v0.13.0/docs/releases/0.7.0/#installed-wheel-measurements)

## <a name="why-licanius"></a>Reports and memory

- **Choose the amount of detail.** `max_errors` is the number of diagnostics to keep. Set it to zero for counts without details. On Python record and Arrow calls, add `summarize=True` for exact counts by field and error code at any cap.
- **Use report indices with care.** One row can contribute several issues. When `report.truncated` is true, the retained indices can omit invalid rows. Use `report.valid` to accept a completed, valid scan. Call `report.raise_for_errors()` to raise for findings or a capability gap.
- **Set a native workspace budget.** `max_workspace_bytes` defaults to 64 MiB. Use `estimate_workspace` with the same mode, cap, summary setting, and Arrow worker ceiling as validation. Input buffers, Python report objects, normalized output, and runtime allocations contribute separately to process memory.
- **Bound input consumption.** Use `max_rows` for a record iterable or `max_batches` for Arrow. A generic source can yield one extra item as a limit probe.

Above a cap of 1,024, flat Arrow calls use one call-wide buffer for cell findings. Row predicates and dataset rules each add a separate capped buffer on flat Arrow inputs. A validation capability gap returns a report with `status="unsupported"` and `error_count=None` before reading the source. Schema mismatches, unsupported input representations and exceeded limits raise exceptions. [Memory, limits and diagnostics](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/RESOURCES/) · [API reference](https://licanius.readthedocs.io/en/v0.13.0/docs/API/)

Regex uses a reserved search workspace. Python regex and format checks can also reserve bounded UTF-8 scratch. The benchmarks report managed workspace, producer buffers, and process RSS separately. A native allocation probe also measures peak compilation memory and checks workspace reuse during regex scanning. [Text and binary benchmarks](https://licanius.readthedocs.io/en/v0.13.0/docs/BENCHMARKS/#text-and-binary-workloads) · [Native allocation measurements](https://licanius.readthedocs.io/en/v0.13.0/docs/releases/phase-0.5-candidate/#native-allocation-follow-up)

## Compatibility

Licanius supports UTF-8 and binary at both offset widths, fixed-width integers, Float32, Float64, Boolean fields, and exact temporal, interval and decimal types on supported routes. Nested Arrow uses `Struct` and standard 32-bit-offset `List` with unencoded leaves. Dictionary and run-end encoding cover flat integer, float, and Boolean fields. JSON supports text, integer, float, and Boolean leaves, with additional conversions in explicit mode. Native adapter wheels target x86-64 and ARM64 on Linux, macOS and Windows. Windows ARM64 covers records, JSON and direct Arrow producers. [Supported inputs](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/INPUTS/#supported-inputs-and-types) · [Platform matrix](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/INSTALL/#tested-compatibility) · [Roadmap](https://licanius.readthedocs.io/en/v0.13.0/ROADMAP/)

<a name="documentation-and-contributing"></a>[Contributing](https://licanius.readthedocs.io/en/v0.13.0/CONTRIBUTING/) · [Changelog](https://licanius.readthedocs.io/en/v0.13.0/CHANGELOG/) · [Support](https://github.com/eddiethedean/licanius/blob/main/SUPPORT.md) · [Issues](https://github.com/eddiethedean/licanius/issues) · [MIT license](https://github.com/eddiethedean/licanius/blob/main/LICENSE) · [Third-party notices](https://licanius.readthedocs.io/en/v0.13.0/LICENSES/THIRD-PARTY-NOTICES/)
