# Licanius

![Licanius sword logo](https://raw.githubusercontent.com/eddiethedean/licanius/719054e1a0ac4d2b800b64d014ba84ed77b13e82/docs/assets/licanius-mark.png)

[![PyPI version](https://img.shields.io/pypi/v/licanius?label=PyPI&logo=pypi&logoColor=white&color=087f8c)](https://pypi.org/project/licanius/)
[![Documentation status](https://readthedocs.org/projects/licanius/badge/?version=v0.8.1)](https://licanius.readthedocs.io/en/v0.9.0/)
[![CI status](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/License-MIT-087f8c)](https://github.com/eddiethedean/licanius/blob/main/LICENSE)

**Validate batches of data against a Python schema.**

Validate flat and nested records in Arrow, Python, and UTF-8 JSON. Reuse a compiled schema across inputs that support its declared types and storage. Reports give exact failure counts and an ordered, capped sample of diagnostics. Arrow validation borrows compatible buffers.

[Start with Arrow](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/QUICKSTART/#arrow-tables) · [Start with Python records](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/QUICKSTART/#python-records) · [Nested validation](#nested-validation) · [JSON records](#json-records) · [Documentation](https://licanius.readthedocs.io/en/v0.9.0/) · [API reference](https://licanius.readthedocs.io/en/v0.9.0/docs/API/)

Phase 0.9 checks borrowed Arrow text and can return a typed table. Date32, timestamps and fixed-scale decimals also support explicit text conversion on Python and JSON routes. [Arrow text workflow](https://licanius.readthedocs.io/en/v0.9.0/docs/phases/0.9/#1-installed-order-workflow)

Licanius 0.8.1 speeds up exact decimal validation in Python dictionaries. [Performance and release evidence](https://licanius.readthedocs.io/en/v0.9.0/docs/releases/0.8.1/)

Licanius 0.8.0 adds exact validation for dates, times, timestamps, durations, calendar intervals, and fixed-scale decimals in Arrow and Python records. [What's new in 0.8.0](https://licanius.readthedocs.io/en/v0.9.0/docs/releases/0.8.0/) · [Timestamp and Decimal256 ledger example](https://licanius.readthedocs.io/en/v0.9.0/docs/phases/0.8/#1-installed-ledger-workflow) · [What's new in 0.7.0](https://licanius.readthedocs.io/en/v0.9.0/docs/releases/0.7.0/) · [What's new in 0.6.0](https://licanius.readthedocs.io/en/v0.9.0/docs/releases/0.6.0/) · [What's new in 0.5.0](https://licanius.readthedocs.io/en/v0.9.0/docs/releases/0.5.0/) · [Benchmarks](https://licanius.readthedocs.io/en/v0.9.0/docs/BENCHMARKS/)

## Install

Install the platform wheel from PyPI. [Publication and verified artifacts](https://licanius.readthedocs.io/en/v0.9.0/docs/releases/0.9.0/#publication)

```bash
python -m pip install --only-binary=:all: "licanius==0.9.0"
```

Use regular CPython 3.11 or later. The wheel includes the Rust extension and handles Python records and JSON without extra dependencies, including on native Windows ARM64. For the Arrow examples, install PyArrow on a supported platform with CPython 3.11–3.14. [Install and compatibility](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/INSTALL/#tested-compatibility)

```bash
python -m pip install --only-binary=:all: "pyarrow==23.0.1"
```

[Python records quickstart](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/QUICKSTART/#python-records) · [Install from a verified wheelhouse](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/INSTALL/#install-from-a-verified-wheelhouse)

## Nested validation

Install Licanius and PyArrow to run all three checks. The [nested quickstart](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/QUICKSTART/#nested-records) uses only Licanius for Python and JSON.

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

assert schema.check_schema(batch.schema).valid
for report in (
    schema.validate_rows(records, max_errors=1),
    schema.validate_many(batch, max_errors=1),
    schema.validate_json(payload, max_errors=1),
):
    issue, = report.errors
    assert report.error_count == 1
    assert (issue.row, issue.code, issue.path) == (0, "lower_bound", ("products", 1, "quantity"))
    assert issue.render_path() == "products[1].quantity"
```

Paths use external field names and zero-based list indices. Apply `Column` to alias a model field at any level and `MinLength`, `MaxLength`, or `ExactLength` to constrain a list. Keys remain required when their values are nullable. [Nested models and lists](https://licanius.readthedocs.io/en/v0.9.0/docs/API/#nested-models-and-lists-phase-07)

## <a name="arrow-tables"></a>Arrow tables, batches, and streams

Compile the schema once and pass a CPU Arrow table, batch, or stream to `validate_many`. Column names, order, and physical types must match the schema. Use `check_schema` to check metadata before scanning values.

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
assert schema.check_schema(table.schema).valid

report = schema.validate_many(table, workers=4, max_errors=1, summarize=True)
print(report.rows_examined, report.error_count)  # 3 1
assert report.failure_summary[0].count == 1
```

`error_count` is the exact issue total. `errors` is a capped sample, and `truncated` marks omitted details. With `summarize=True`, `failure_summary` gives exact counts by field and code. For Arrow streams, row indices are zero-based across all batches. For flat Arrow schemas, `workers` sets a ceiling on native parallelism. Nested Arrow validation runs serially. [Arrow validation](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/ARROW/)

## Temporal and decimal validation

Declare units, timezone labels, decimal precision, and scale in your schema. Use `Ticks(0)` to express a timestamp floor and `Coefficient(5)` to express five-cent increments for a decimal with scale 2. The same schema can check exact, representable Python values. These fields require unencoded Arrow storage. JSON schemas cannot include them.

A pre-release macOS ARM64 wheel checked the 1 million-row ledger in a median of 4.731 ms and reserved 56,792 managed bytes. [Benchmark method and raw evidence](https://licanius.readthedocs.io/en/v0.9.0/docs/releases/0.8.0/#performance-qualification)

## <a name="quick-start"></a>Python records

Use `validate_rows` to check a finite iterable of existing dictionaries and get one report for the batch. Here the scan counts both bad readings and keeps the first detail.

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
report = schema.validate_rows(rows, max_errors=1, summarize=True)

print(report.error_count, report.truncated)  # 2 True
first, = report.errors
print(first.row, first.field, first.code)    # 1 reading lower_bound
assert report.failure_summary[0].count == 2
```

Validation is strict by default. Use `validate_rows(..., coerce=True)` to check whether values such as numeric strings can be converted in a finite iterable of dictionaries. To get normalized records, pass an exact `list` of dictionaries to `coerce_rows(...)`. It returns `(report, normalized_rows)`. If any record is invalid, `normalized_rows` is `None`. Both calls preserve the original records. Nested normalization reuses unchanged subtrees and copies only the containers on paths to converted values. [Python records](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/ROWS/) · [Coercion guide](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/COERCION/)

## <a name="flat-json"></a>JSON records

The JSON API takes exact built-in `bytes` containing one UTF-8 JSON array of records. `validate_json` scans the bytes directly and returns a report for flat or nested records. Use `coerce=True` to check conversion, or `coerce_json` to return normalized dictionaries after the whole document passes.

```python
from typing import Annotated

import licanius as lc

class Order(lc.ValidationModel):
    order_id: lc.UInt64
    quantity: Annotated[lc.UInt16, lc.Ge(1)]
    expedited: lc.Bool

schema = Order.compile()
payload = b'[{"order_id":9007199254740993,"quantity":"3","expedited":false}]'

strict = schema.validate_json(payload)
assert strict.error_count == 1
assert (strict.errors[0].field, strict.errors[0].code) == ("quantity", "type_mismatch")
assert schema.validate_json(payload, coerce=True).valid

report, rows = schema.coerce_json(payload, max_rows=1)
assert report.valid
assert rows == [{"order_id": 9007199254740993, "quantity": 3, "expedited": False}]
```

JSON validation preserves integer IDs above `2**53` and keeps integer and floating-point token types distinct in strict mode. Malformed documents, duplicate decoded keys, and unpaired Unicode surrogates in keys raise `JsonDocumentError` with a byte offset. Report-only calls use bounded native parser workspace and require only the Licanius wheel. [JSON guide and limits](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/JSON/)

## Text and binary

Declare text with `str` and binary with `bytes`. `MaxLength` counts Unicode code points for text and bytes for binary. Use `MaxByteLength` when a text limit is measured in UTF-8 bytes.

```python
from typing import Annotated

import licanius as lc

class Account(lc.ValidationModel):
    handle: Annotated[str, lc.MaxByteLength(32), lc.Pattern(r"[a-z][a-z0-9_]*", mode="full")]
    status: Annotated[str, lc.OneOf("active", "paused")]
    digest: Annotated[bytes, lc.ExactLength(32)]

report = Account.compile().validate_rows([
    {"handle": "ops_1", "status": "active", "digest": b"x" * 32},
    {"handle": "ops_2", "status": "unknown", "digest": b"x" * 32},
], max_errors=1, summarize=True)
assert report.error_count == 1
assert report.errors[0].code == "not_in_set"
```

For Arrow, `str` and `bytes` select the 32-bit-offset layouts. Declare `LargeUtf8` or `LargeBinary` for 64-bit offsets. The same schema accepts exact Python `str` or `bytes` on the record path. [Text and binary rules](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/SCHEMAS/#text-binary-and-membership) · [Arrow storage](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/ARROW/#text-and-binary-columns)

`Pattern` searches within a string by default. Use `mode="full"` to check the whole string. A value that reaches the regex rule and exceeds 64 KiB of UTF-8 yields `pattern_input_too_long`. `OneOf.from_enum(MyEnum)` checks the enum's stored scalar values. [Rule semantics and limits](https://licanius.readthedocs.io/en/v0.9.0/docs/phases/0.5/#3-length-text-and-regex-rules)

## Encoded Arrow columns

Declare the encoding and its exact key or run-end type alongside the logical scalar. Below, the second run covers logical rows 2 and 3. Licanius counts both failures directly from the encoded buffers.

```python
from typing import Annotated

import licanius as lc
import pyarrow as pa

class Reading(lc.ValidationModel):
    zone: Annotated[lc.UInt8, lc.Dictionary(lc.Int16)]
    reading: Annotated[lc.Float64, lc.RunEndEncoded(lc.Int32), lc.Ge(0.0)]

zone = pa.DictionaryArray.from_arrays(
    pa.array([0, 1, 0, 1], type=pa.int16()),
    pa.array([2, 3], type=pa.uint8()),
)
reading = pa.RunEndEncodedArray.from_arrays(
    pa.array([2, 4], type=pa.int32()),
    pa.array([5.0, -1.0], type=pa.float64()),
)
batch = pa.record_batch([zone, reading], names=["zone", "reading"])
report = Reading.compile().validate_many(batch, max_errors=1)

print(report.error_count, report.errors[0].row)  # 2 2
assert report.truncated
```

Flat and encoded columns can share a schema. A null key, a referenced null dictionary value, and a null run all follow the field's declared nullability. Compatible buffers are borrowed during the scan. Export or flat-buffer realignment can allocate separately. [Encoded Arrow guide](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/ARROW/#encoded-columns) · [Schema guide](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/SCHEMAS/)

## <a name="performance-and-memory-at-a-glance"></a>Benchmarks

| Workload | Phase 0.7 candidate | Comparison |
| --- | ---: | --- |
| Report on 500K nested JSON orders | **289.563–289.894 ms** | Counts all 500 findings and retains the first 100 |
| Normalize 10K valid nested JSON orders | **24.337–24.749 ms** | On the repeated-value fixture, msgspec 0.20.0 took 23.875–24.735 ms |
| Nested JSON managed workspace | **1,496,297 bytes** | Same reservation at 100K, 1M, and 5M fixed-shape rows |

The ranges show the medians for the local and CI wheels on one macOS ARM64 host with CPython 3.11.14 and the default cache. Both normalization paths returned the same nested values, exact types, and key order on the shared valid fixture. Licanius also returned a validation report. Managed workspace excludes input buffers, returned dictionaries, and process overhead. [Phase 0.7 measurements and raw data](https://licanius.readthedocs.io/en/v0.9.0/docs/releases/0.7.0/#installed-wheel-measurements) · [Reproduction commands](https://licanius.readthedocs.io/en/v0.9.0/benchmarks/#phase-07-nested-competitor-benchmarks) · [0.6.0 flat JSON measurements](https://licanius.readthedocs.io/en/v0.9.0/docs/releases/0.6.0/#linux-x86-64-performance)

## <a name="why-licanius"></a>Reports and memory

- **Choose the amount of detail.** `max_errors` is the number of diagnostics to keep. Set it to zero for counts without details. On Python record and Arrow calls, add `summarize=True` for exact counts by field and error code at any cap.
- **Use report indices with care.** One row can contribute several issues. When `report.truncated` is true, the retained indices can omit invalid rows. Call `report.raise_for_errors()` if your pipeline should raise on invalid data.
- **Set a native workspace budget.** `memory_budget` defaults to 64 MiB. Use `estimate_workspace` with the same mode, cap, summary setting, and Arrow worker ceiling as validation. Input buffers, Python report objects, normalized output, and runtime allocations contribute separately to process memory.
- **Bound input consumption.** Use `max_rows` for a record iterable or `max_batches` for Arrow. A generic source can yield one extra item as a limit probe.

Flat Arrow calls with caps above 1,024 use one native sample buffer for the whole call. Schema mismatches, unsupported inputs, and exceeded limits raise exceptions. [Memory, limits and diagnostics](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/RESOURCES/) · [API reference](https://licanius.readthedocs.io/en/v0.9.0/docs/API/)

Regex uses a reserved search workspace. Python regex and format checks can also reserve bounded UTF-8 scratch. The benchmarks report managed workspace, producer buffers, and process RSS separately. A native allocation probe also measures peak compilation memory and checks workspace reuse during regex scanning. [Text and binary benchmarks](https://licanius.readthedocs.io/en/v0.9.0/docs/BENCHMARKS/#text-and-binary-workloads) · [Native allocation measurements](https://licanius.readthedocs.io/en/v0.9.0/docs/releases/phase-0.5-candidate/#native-allocation-follow-up)

## Compatibility

Licanius supports UTF-8 and binary at both offset widths, fixed-width integers, Float32, Float64, and Boolean fields. Nested Arrow uses `Struct` and standard 32-bit-offset `List` with unencoded leaves. Dictionary and run-end encoding cover flat integer, float, and Boolean fields. JSON supports text, integer, float, and Boolean leaves. Wheels target x86-64 and ARM64 on Linux, macOS, and Windows. Windows ARM64 covers Python records and JSON. [Supported inputs](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/INPUTS/#supported-inputs-and-types) · [Platform matrix](https://licanius.readthedocs.io/en/v0.9.0/docs/guide/INSTALL/#tested-compatibility) · [Roadmap](https://licanius.readthedocs.io/en/v0.9.0/ROADMAP/)

<a name="documentation-and-contributing"></a>[Contributing](https://licanius.readthedocs.io/en/v0.9.0/CONTRIBUTING/) · [Changelog](https://licanius.readthedocs.io/en/v0.9.0/CHANGELOG/) · [Support](https://github.com/eddiethedean/licanius/blob/main/SUPPORT.md) · [Issues](https://github.com/eddiethedean/licanius/issues) · [MIT license](https://github.com/eddiethedean/licanius/blob/main/LICENSE) · [Third-party notices](https://licanius.readthedocs.io/en/v0.9.0/LICENSES/THIRD-PARTY-NOTICES/)
