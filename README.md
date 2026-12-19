# Licanius

![Licanius sword logo](https://raw.githubusercontent.com/eddiethedean/licanius/719054e1a0ac4d2b800b64d014ba84ed77b13e82/docs/assets/licanius-mark.png)

[![PyPI version](https://img.shields.io/pypi/v/licanius?label=PyPI&logo=pypi&logoColor=white&color=087f8c)](https://pypi.org/project/licanius/)
[![Documentation status](https://readthedocs.org/projects/licanius/badge/?version=v0.13.0)](https://licanius.readthedocs.io/en/v0.13.0/)
[![CI status](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/License-MIT-087f8c)](https://github.com/eddiethedean/licanius/blob/main/LICENSE)

**Validate batches of data against a Python schema.**

Validate flat and nested records in Arrow, Python, and UTF-8 JSON. Reuse a compiled schema across inputs that support its declared types and storage. Reports give exact failure counts and an ordered, capped sample of diagnostics. Arrow validation borrows compatible buffers.

[Start with Arrow](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/QUICKSTART/#arrow-tables) · [Start with Python records](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/QUICKSTART/#python-records) · [Nested validation](#nested-validation) · [JSON records](#json-records) · [Documentation](https://licanius.readthedocs.io/en/v0.13.0/) · [API reference](https://licanius.readthedocs.io/en/v0.13.0/docs/API/)

Version 0.13 reads every input through a reader: `lc.record`, `lc.records`, `lc.json` and `lc.arrow` wrap a source, and each reader runs `validate`, `normalize`, `check_support` and `estimate_workspace` against a model. Records install by default. Use the JSON and Arrow extras for those formats. The [model inheritance](#reuse-fields-with-model-inheritance), [ordered dataset rules](#check-a-sequence-across-arrow-batches) and [typed predicates](#compare-fields-in-an-order) examples show how to reuse schemas and check values within and across batches. [Release notes](https://licanius.readthedocs.io/en/v0.13.0/docs/releases/0.13.0/) · [Benchmarks](https://licanius.readthedocs.io/en/v0.13.0/docs/BENCHMARKS/)

## Install

These commands target the 0.13.0 candidate. [Publication status and checksums](https://licanius.readthedocs.io/en/v0.13.0/docs/releases/0.13.0/#publication) · [Platform support](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/INSTALL/#tested-compatibility)

```bash
python -m pip install --only-binary=:all: "licanius==0.13.0"
```

Use regular CPython 3.11 or later. The base install includes the native records adapter, including on native Windows ARM64. Use `licanius[json]` for raw JSON, `licanius[arrow]` for the PyArrow examples, or both extras to run every example. If a compatible Licanius wheel is unavailable, [build from the source archive](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/INSTALL/#build-from-source).

```bash
python -m pip install --only-binary=:all: "licanius[arrow,json]==0.13.0" "pyarrow==23.0.1"
```

[Python records quickstart](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/QUICKSTART/#python-records) · [Install from a verified wheelhouse](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/INSTALL/#install-from-a-verified-wheelhouse)

## Read a source

Wrap the input in a reader and pass the model to an operation. A reader holds the source and its settings; the model is compiled once and cached. `validate` returns a report, and `normalize` returns `(report, output)`, with output keyed by Python field names unless you pass `names="alias"`. An aliased field accepts only its alias, so the Python name below reports `forbidden_name`.

Subclass `RecordsReader`, `JsonReader` or `ArrowReader` to read your own source. `open_source` returns a context manager for the source, and a `with` block keeps one session open across several calls. A reader makes one pass per session unless it sets `reusable = True`.

```python
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Annotated

import licanius as lc
import licanius_records as records


class Order(lc.ValidationModel):
    order_id: Annotated[int, lc.Alias("orderId")]
    quantity: Annotated[int, lc.Ge(1)]


rows = [{"orderId": 1, "quantity": 2}, {"orderId": 2, "quantity": "3"}]
reader = lc.records(rows)
assert reader.check_support(Order).supported
print(reader.validate(Order).error_count, reader.validate(Order, coerce=True).valid)
report, normalized = reader.normalize(Order, coerce=True)
assert normalized == [{"order_id": 1, "quantity": 2}, {"order_id": 2, "quantity": 3}]
_, aliased = reader.normalize(Order, coerce=True, names="alias")
assert aliased[1] == {"orderId": 2, "quantity": 3}
issue, = lc.record({"order_id": 3, "quantity": 1}).validate(Order).errors
print(issue.code, issue.field)


@dataclass(frozen=True, slots=True)
class Lines(records.RecordsReader):
    lines: tuple[str, ...]

    @contextmanager
    def open_source(self):
        yield ({"orderId": int(a), "quantity": int(b)} for a, b in (line.split(",") for line in self.lines))


with Lines(("1,2", "2,0")) as session:
    estimate = session.estimate_workspace(Order)
    report = session.validate(Order, options=lc.ValidationOptions(max_workspace_bytes=estimate.required_bytes))
    print(report.error_count, report.errors[0].code)
```

[Readers and sessions](https://licanius.readthedocs.io/en/v0.13.0/docs/API/#readers) · [Migrating from 0.12](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/MIGRATIONS/)

## Reuse fields with model inheritance

An account event can have a null sequence number. A payment needs a sequence number and an amount in cents. Subclass `AccountEvent` to express those differences.

```python
from typing import Annotated

import licanius as lc


class AccountEvent(lc.ValidationModel):
    account: Annotated[lc.UInt64, lc.Alias("account.id")]
    sequence: lc.UInt64 | None


class Payment(AccountEvent):
    sequence: lc.UInt64
    cents: lc.NonNegativeInt


event = {"account.id": 7, "sequence": None}
assert lc.record(event).validate(AccountEvent.compile()).valid

schema = Payment.compile()
assert schema.fields == ("account", "sequence", "cents")
assert lc.record({"account.id": 7, "sequence": 1, "cents": 25}).validate(schema).valid
issue, = lc.record({**event, "cents": 25}).validate(schema).errors
print(issue.field, issue.code)  # sequence null_not_allowed
```

`Payment` inherits the external key `"account.id"`. Overriding `sequence` keeps its position and replaces its entire annotation. Repeat any alias or constraint you want to keep on an overridden field. [Nested subclasses, multiple bases, and ClassVar](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/SCHEMAS/#share-fields-with-inheritance)

## Check a sequence across Arrow batches

The first batch ends at event 41. The second starts at 43. Pass both to one `lc.arrow(source).validate` call so the check spans the boundary.

```python
import licanius as lc
import pyarrow as pa


class Event(lc.ValidationModel):
    sequence: int


schema = Event.compile(dataset_rules=(
    lc.SequenceStep("next_event", lc.FieldRef("sequence"), step=1),
))
first = pa.record_batch([[40, 41]], names=["sequence"])
second = pa.record_batch([[43, 44]], names=["sequence"])
reader = pa.RecordBatchReader.from_batches(first.schema, [first, second])

report = lc.arrow(reader).validate(schema)
issue, = report.errors
print(issue.row, issue.code, issue.rule_id)  # 2 sequence_step next_event
```

Row 2 is the first event after the gap. Row numbers start at zero and span the whole reader. Each call starts fresh. Dataset rules run serially on strict CPU Arrow inputs. Use `Monotonic` for ascending order or `GroupCount` and `GroupSum` for contiguous groups in ascending key order. [Ordered dataset guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/DATASETS/)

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
report = lc.json(b'[{"products":[{"ordered":4,"shipped":4},{"ordered":2,"shipped":3}]}]').validate(schema, options=lc.ValidationOptions(max_errors=1))
issue, = report.errors
assert report.error_count == 1
assert (issue.row, issue.path, issue.code, issue.rule_id) == (
    0, ("products", 1), "predicate_failed", "within_order",
)
```

Reuse the schema with Python records or compatible Arrow data. Use a row predicate to compare fields elsewhere in the same record. [Typed predicate guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/PREDICATES/)

## Nested validation

Install `licanius[arrow,json]` to run all three checks. The [nested quickstart](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/QUICKSTART/#nested-records) needs only `licanius[json]` for Python records and JSON.

Use another `ValidationModel` or a required-key `TypedDict` for a fixed object shape. Use `list[T]` for a homogeneous list, including lists of structs, lists of lists, and nullable items. The same compiled schema checks all three inputs below.

```python
from typing import Annotated

import licanius as lc
import pyarrow as pa


class Product(lc.ValidationModel):
    name: str
    quantity: lc.PositiveInt


class Order(lc.ValidationModel):
    id: lc.UInt64
    products: Annotated[list[Product], lc.MinLength(1)]


schema = Order.compile()
records = [{
    "id": 9007199254740993,
    "products": [{"name": "bolt", "quantity": 1}, {"name": "nut", "quantity": 0}],
}]
arrow_schema = pa.schema([
    ("id", pa.uint64()),
    ("products", pa.list_(pa.struct([("name", pa.string()), ("quantity", pa.int64())]))),
])
batch = pa.RecordBatch.from_pylist(records, schema=arrow_schema)
payload = b'[{"id":9007199254740993,"products":[{"name":"bolt","quantity":1},{"name":"nut","quantity":0}]}]'

assert lc.arrow(batch).check_schema(schema, batch.schema).valid
for report in (
    lc.records(records).validate(schema, options=lc.ValidationOptions(max_errors=1)),
    lc.arrow(batch).validate(schema, options=lc.ValidationOptions(max_errors=1)),
    lc.json(payload).validate(schema, options=lc.ValidationOptions(max_errors=1)),
):
    issue, = report.errors
    assert report.error_count == 1
    assert (issue.row, issue.code, issue.path) == (0, "lower_bound", ("products", 1, "quantity"))
    assert issue.render_path() == "products[1].quantity"
```

Paths use external field names and zero-based list indices. Apply `Alias` to alias a model field at any level and `MinLength`, `MaxLength`, or `ExactLength` to constrain a list. Keys remain required when their values are nullable. [Nested models and lists](https://licanius.readthedocs.io/en/v0.13.0/docs/API/#nested-models-and-lists-phase-07)

## <a name="arrow-tables"></a>Arrow tables, batches, and streams

Compile the schema once and pass a CPU Arrow table, batch, or stream to `lc.arrow(source).validate`. Column names, order, and physical types must match the schema. Use `check_schema` to check metadata before scanning values.

```python
from typing import Annotated

import licanius as lc
import pyarrow as pa

class Reading(lc.ValidationModel):
    sensor_id: lc.UInt32
    reading: Annotated[lc.Float64, lc.Ge(0.0)]

schema = Reading.compile()
table = pa.table({
    "sensor_id": pa.array([10, 11, 12], type=pa.uint32()),
    "reading": pa.array([2.5, -3.0, 1.0], type=pa.float64()),
})
assert lc.arrow(table).check_schema(schema, table.schema).valid

report = lc.arrow(table, workers=4).validate(schema, options=lc.ValidationOptions(max_errors=1, summarize=True))
print(report.rows_examined, report.error_count)  # 3 1
assert report.failure_summary[0].count == 1
```

`error_count` is the exact issue total. `errors` is a capped sample, and `truncated` marks omitted details. With `summarize=True`, `failure_summary` gives exact counts by field and code. For Arrow streams, row indices are zero-based across all batches. For flat Arrow schemas without dataset rules, `workers` sets a ceiling on native parallelism. Nested Arrow validation runs serially. [Arrow validation](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/ARROW/)

## Temporal and decimal validation

Declare units, timezone labels, decimal precision, and scale in your schema. Use `Ticks(0)` to express a timestamp floor and `Coefficient(5)` to express five-cent increments for a decimal with scale 2. These fields use unencoded Arrow storage and exact, representable Python values in strict record validation. Strict JSON rejects schemas with temporal or decimal fields. Use `lc.json(data).validate(Model, coerce=True)` or `lc.json(data).normalize` to admit strings for the supported Date32, timestamp and decimal subset. [Exact text conversions](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/COERCION/#dates-timestamps-and-decimals) · [Timestamp and Decimal256 ledger example](https://licanius.readthedocs.io/en/v0.13.0/docs/phases/0.8/#1-installed-ledger-workflow)

## Convert Arrow text

Name each source column by its external field name and select the matching offset width. Use `lc.arrow(source, text_sources=...).validate(Model, coerce=True)` to check conversion or `lc.arrow(source, text_sources=...).normalize(Model, coerce=True)` to build a typed table from a supported flat schema.

```python
import licanius as lc
import pyarrow as pa


class Order(lc.ValidationModel):
    order_id: lc.UInt64


schema = Order.compile()
source = pa.table({"order_id": pa.array(["9007199254740993"], type=pa.string())})
text_sources = {"order_id": lc.Utf8}

assert lc.arrow(source, text_sources=text_sources).validate(schema, coerce=True).valid
report, table = lc.arrow(source, text_sources=text_sources, max_batches=1).normalize(schema, max_output_bytes=4096, coerce=True)
assert report.valid and table.to_pydict() == {"order_id": [9007199254740993]}
```

The output call requires both limits and returns `None` for the table if conversion or validation finds a bad value. Unmapped columns can share source buffers. Keep all writable aliases of shared buffers stable until the last output view is released. [Supported conversions and ownership](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/ARROW/#explicit-arrow-text-conversion)

## <a name="quick-start"></a>Python records

Use `lc.records(rows).validate` to check a finite iterable of existing dictionaries and get one report for the batch. Here the scan counts both bad readings and keeps the first detail.

```python
from typing import Annotated

import licanius as lc

class Reading(lc.ValidationModel):
    sensor_id: lc.UInt32
    reading: Annotated[lc.Float64, lc.Ge(0.0)]

schema = Reading.compile()
rows = [
    {"sensor_id": 10, "reading": 2.5},
    {"sensor_id": 11, "reading": -3.0},
    {"sensor_id": 12, "reading": -1.0},
]
report = lc.records(rows).validate(schema, options=lc.ValidationOptions(max_errors=1, summarize=True))

print(report.error_count, report.truncated)  # 2 True
first, = report.errors
print(first.row, first.field, first.code)    # 1 reading lower_bound
assert report.failure_summary[0].count == 2
```

Validation is strict by default. Use `lc.records(rows).validate(Model, coerce=True)` to check whether values such as numeric strings can be converted in a finite iterable of dictionaries. To get normalized records, call `lc.records(rows).normalize(Model, coerce=True)`. It returns `(report, normalized_rows)`. If any record is invalid, `normalized_rows` is `None`. Both calls preserve the original records, and normalized output is always made of fresh containers keyed by Python field names. [Python records](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/ROWS/) · [Coercion guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/COERCION/)

## <a name="flat-json"></a>JSON records

Install the [JSON extra](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/INSTALL/#raw-json). The JSON API takes exact built-in `bytes` containing one UTF-8 JSON array of records. `lc.json(data).validate` scans the bytes directly and returns a report for flat or nested records. Use `coerce=True` to check conversion, or `lc.json(data).normalize` to return normalized dictionaries after the whole document passes.

```python
from typing import Annotated

import licanius as lc

class Order(lc.ValidationModel):
    order_id: lc.UInt64
    quantity: Annotated[lc.UInt16, lc.Ge(1)]
    expedited: lc.Bool

schema = Order.compile()
payload = b'[{"order_id":9007199254740993,"quantity":"3","expedited":false}]'

strict = lc.json(payload).validate(schema)
assert strict.error_count == 1
assert (strict.errors[0].field, strict.errors[0].code) == ("quantity", "type_mismatch")
assert lc.json(payload).validate(schema, coerce=True).valid

report, rows = lc.json(payload, max_rows=1).normalize(schema, coerce=True)
assert report.valid
assert rows == [{"order_id": 9007199254740993, "quantity": 3, "expedited": False}]
```

JSON validation preserves integer IDs above `2**53` and keeps integer and floating-point token types distinct in strict mode. Malformed documents, duplicate decoded keys, and unpaired Unicode surrogates in keys raise `JsonDocumentError` with a byte offset. Report-only calls use bounded native parser workspace and require the JSON adapter. [JSON guide and limits](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/JSON/)

## Text and binary

Declare text with `str` and binary with `bytes`. `MaxLength` counts Unicode code points for text and bytes for binary. Use `MaxByteLength` when a text limit is measured in UTF-8 bytes.

```python
from typing import Annotated

import licanius as lc

class Account(lc.ValidationModel):
    handle: Annotated[str, lc.MaxByteLength(32), lc.Pattern(r"[a-z][a-z0-9_]*", mode="full")]
    status: Annotated[str, lc.OneOf("active", "paused")]
    digest: Annotated[bytes, lc.ExactLength(32)]

report = lc.records([
    {"handle": "ops_1", "status": "active", "digest": b"x" * 32},
    {"handle": "ops_2", "status": "unknown", "digest": b"x" * 32},
]).validate(Account.compile(), options=lc.ValidationOptions(max_errors=1, summarize=True))
assert report.error_count == 1
assert report.errors[0].code == "not_in_set"
```

For Arrow, `str` and `bytes` select the 32-bit-offset layouts. Declare `LargeUtf8` or `LargeBinary` for 64-bit offsets. The same schema accepts exact Python `str` or `bytes` on the record path. [Text and binary rules](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/SCHEMAS/#text-binary-and-membership) · [Arrow storage](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/ARROW/#text-and-binary-columns)

`Pattern` searches within a string by default. Use `mode="full"` to check the whole string. A value that reaches the regex rule and exceeds 64 KiB of UTF-8 yields `pattern_input_too_long`. `OneOf.from_enum(MyEnum)` checks the enum's stored scalar values. [Rule semantics and limits](https://licanius.readthedocs.io/en/v0.13.0/docs/phases/0.5/#3-length-text-and-regex-rules)

## Encoded Arrow columns

Declare the encoding and its exact key or run-end type alongside the logical scalar. Below, the second run covers logical rows 2 and 3. Licanius counts both failures directly from the encoded buffers.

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
    pa.array([5.0, -1.0], type=pa.float64()),
)
batch = pa.record_batch([zone, reading], names=["zone", "reading"])
report = lc.arrow(batch).validate(Reading.compile(), options=lc.ValidationOptions(max_errors=1))

print(report.error_count, report.errors[0].row)  # 2 2
assert report.truncated
```

Flat and encoded columns can share a schema. A null key, a referenced null dictionary value, and a null run all follow the field's declared nullability. Compatible buffers are borrowed during the scan. Export or flat-buffer realignment can allocate separately. [Encoded Arrow guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/ARROW/#encoded-columns) · [Schema guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/SCHEMAS/)

## <a name="performance-and-memory-at-a-glance"></a>Benchmarks

The released 0.12.1 wheels were benchmarked on Apple Silicon. The repeat of the empty, 8,000-column Arrow text check measured 4.898 ms on 0.12.1 and 4.162 ms on 0.11.0. [Workloads and raw measurements](https://github.com/eddiethedean/licanius/blob/main/docs/releases/0.12.1.md#macos-arm64-benchmarks)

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
