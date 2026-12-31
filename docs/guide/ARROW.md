# Validate Arrow data

`lc.arrow.read(source).validate` validates matching existing CPU Arrow buffers without reconstructing arrays. Use the [Arrow extra](INSTALL.md#arrow-tables-batches-and-streams) for PyArrow input or typed output. For report-only validation with another compatible producer, [install the Arrow adapter directly](INSTALL.md#use-a-direct-arrow-producer).

```python
import licanius as lc
import pyarrow as pa
from typing import Annotated
from licanius import Ge, UInt64, ValidationModel

class Event(ValidationModel):
    id: Annotated[UInt64, Ge(1)]

schema = Event.compile()
table = pa.table({"id": pa.array([1, 0, 3], type=pa.uint64())})
assert lc.arrow.read(table).check_schema(schema, table.schema).valid
report = lc.arrow.read(table).validate(schema)
assert report.rows_examined == 3
assert report.error_count == 1
assert (report.errors[0].row, report.errors[0].code) == (1, "lower_bound")
```

## Check order and totals across batches

Use [ordered dataset rules](DATASETS.md) to catch a gap between two batches or verify a group's final total. Supply one table or reader to `lc.arrow.read(source).validate`. Each call starts a new dataset. `check_schema` verifies metadata only, so it can succeed on an unsorted table.

## Input and ownership

- Use compatible CPU Arrow tables, record batches, or finite streams exporting `__arrow_c_stream__` or `__arrow_c_array__`. Stream export is preferred when both are available; no implicit fallback or conversion schema is requested.
- Physical types and the relative order of declared columns must match. Names are case-sensitive and follow the model's alias policy. Missing and duplicate columns are rejected. Extra columns are rejected by default, and `extra="ignore"` permits extra top-level columns. Arrow validation and metadata checks support compatible capsule producers without PyArrow. PyArrow is required to return normalized tables. The declared field controls value nullability.
- A record root must be a plain struct without null rows. An extension name marker at the root raises `UnsupportedInputError`. A child marker must match its [extension declaration](#canonical-extensions). An unexpected marker gives a physical-type mismatch. Unrelated metadata payloads may be binary. The reader checks the exported schema before projecting columns or importing batches into PyArrow. An explicit metadata producer supplies that schema through `__arrow_c_schema__`. Declare [dictionary or run-end storage](#composed-storage) on the field or item that carries it. Text and binary support 32- and 64-bit offsets and [view layouts](#text-and-binary-columns). Binary also supports a fixed byte width. Nested schemas support `Struct`, standard 32-bit-offset `List` and [collections and unions](#collections-and-unions) with matching child layouts. GPU or device-only exports and raw pointer integers are unsupported.
- Dictionary and run-end buffers, and text and binary offsets, must have native alignment. Unaligned flat fixed-width values can require a temporary aligned copy outside the managed workspace.
- Licanius consumes one batch at a time. A C Array export transfers both its schema and array owners, including when the schema is rejected before validation. Report-only calls and failed normalization calls release their acquired owners before returning. Keep all buffers and writable aliases stable throughout validation. If a normalized table shares a buffer, keep its backing storage stable until the last output view is released. Exporters may allocate when exposing buffers.

### Temporal, calendar interval, and decimal buffers

Licanius compares the original C format before borrowing exact fixed-width buffers. Unit, timezone label, interval kind, precision, scale and width must match recursively. The native alignment requirements below apply to the value buffer. Validity bitmaps use byte alignment.

| Layout | Value-buffer alignment |
|---|---|
| Date32, Time32, YearMonthInterval, DayTimeInterval, Decimal32 | 4 bytes |
| Date64, Time64, Timestamp, Duration, MonthDayNanoInterval, Decimal64 | 8 bytes |
| Decimal128 and Decimal256 | 16 bytes |

Empty buffers may have no value pointer when the declared span is zero. Licanius checks counts, alignment, declared spans and child coverage before import. The producer guarantees accessible backing storage and keeps it stable through release. Unencoded temporal, interval and decimal buffers retain their addresses on import. See the [ledger example](#validate-timestamps-and-decimals) and the [producer and fixture matrix](../phases/0.8.md#4-ingestion-and-fixture-handoff).

## Canonical extensions

**Development build for 0.20.** Declare the extension on the field or item that carries its marker. Both schema checks and validation compare its name, physical storage and parameters. Use strict Arrow validation for these plans. Host records, JSON documents, conversion and normalization are unsupported.

```python
from typing import Annotated
import pyarrow as pa
import licanius.api as lc
import licanius.arrow as arrow

class Event(arrow.Model):
    payload: arrow.Json(lc.Utf8)
    enabled: Annotated[arrow.Bool8, lc.Eq(True)]

batch = pa.record_batch([
    pa.array(['{"x":1}', '[1,]'], type=pa.json_()),
    pa.ExtensionArray.from_storage(pa.bool8(), pa.array([-7, 0], pa.int8())),
], names=["payload", "enabled"])
plan = Event.compile()
assert arrow.read(None).check_schema(plan, batch.schema).valid
report = arrow.read(batch).validate(plan)
assert [(e.row, e.code) for e in report.errors] == [(1, "invalid_json"), (1, "not_equal")]
```

`arrow.Json` also accepts `arrow.LargeUtf8` and `arrow.Utf8View`. Each present slot must contain one JSON value. Malformed values produce `invalid_json` findings. Duplicate object names and large exponents are valid in these values. Exceeding a [per-value parser limit](../phases/0.20.md#json-values) aborts the call. Separate [schema metadata limits](#preflight-and-limits) apply before the first row. `arrow.Bool8` interprets every nonzero byte as true.

- `arrow.Uuid` requires a tagged fixed-size binary field of exactly 16 bytes. All bit patterns are valid. Use `lc.Uuid()` to check UUID syntax in text.
- `arrow.Opaque(lc.Binary, vendor_name="v", type_name="t")` checks the two names and recursively checks the declared storage. Licanius leaves vendor data uninterpreted.
- `arrow.FixedShapeTensor(lc.Int32, shape=(2, 3))` requires a fixed list of six elements. `arrow.VariableShapeTensor(lc.Int32, rank=2, uniform_shape=(2, None))` checks each row’s physical dimensions against its data length. Null or negative dimensions and length mismatches produce one `invalid_tensor_shape` at the tensor. Element nullability is independent.
- `arrow.TimestampWithOffset("us")` requires a UTC timestamp and Int16 `offset_minutes`, both declared non-nullable. Pass `offset_storage=arrow.Dictionary(lc.Int8)` or `offset_storage=arrow.RunEndEncoded(lc.Int16)` for encoded offsets. Offsets leave stored ticks unchanged.

Use [C Data or C Stream](../phases/0.20.md#dictionary-and-extension-placement) to distinguish an extension on dictionary values from an extension on the dictionary field. The position of `Annotated` determines which one the contract requires.

## Validate timestamps and decimals

A ledger accepts entries from the Unix epoch onward in five-cent increments. The Arrow reader checks the timestamp and decimal buffers directly, without building a Python `datetime` or `Decimal` per cell. `lc.Decimal(precision=76, scale=2)` matches Arrow Decimal256.

```python
from datetime import datetime
from decimal import Decimal
from typing import Annotated

import licanius as lc
import pyarrow as pa


class Entry(lc.ValidationModel):
    posted: Annotated[datetime, lc.Timestamp("ns", timezone="UTC"), lc.Ge(lc.Ticks(0))]
    amount: Annotated[Decimal, lc.Decimal(precision=76, scale=2), lc.MultipleOf(lc.Coefficient(5))]


def ledger(ticks, amounts):
    return pa.record_batch(
        [
            pa.array(ticks, type=pa.timestamp("ns", tz="UTC")),
            pa.array([Decimal(v) for v in amounts], type=pa.decimal256(76, 2)),
        ],
        names=["posted", "amount"],
    )


good = ledger([0, 1], ["1.25", "-0.05"])
bad = ledger([0, -1, 1], ["1.25", "0.03", "0.02"])
assert lc.arrow.read(bad).check_schema(Entry, bad.schema).valid
assert lc.arrow.read(good).validate(Entry).valid
report = lc.arrow.read(bad).validate(Entry, options=lc.ValidationOptions(max_errors=2, summarize=True))
assert (report.rows_examined, report.error_count, report.truncated) == (3, 3, True)
assert [(e.row, e.field, e.code) for e in report.errors] == [
    (1, "posted", "lower_bound"),
    (1, "amount", "not_multiple_of"),
]
assert [(s.field, s.code, s.count) for s in report.failure_summary] == [
    ("posted", "lower_bound", 1),
    ("amount", "not_multiple_of", 2),
]
```

The third finding is `(2, "amount", "not_multiple_of")`. Changing only the source timestamp unit to microseconds gives one `physical_type` issue for `posted`, even for zero rows. [Exact domains](INPUTS.md#supported-inputs-and-types)

## Nested structs and lists

Match top-level and struct child names, declaration order, and physical types. List item wrapper names are producer metadata. Declared nullability applies to each field and item. Null parents bypass descendant value checks.

```python
import licanius as lc
from typing import Annotated

import pyarrow as pa

from licanius import MaxLength, PositiveInt, ValidationModel


class Product(ValidationModel):
    quantity: PositiveInt


class Cart(ValidationModel):
    products: Annotated[list[Product], MaxLength(1)]


schema = Cart.compile()
products = pa.list_(pa.struct([("quantity", pa.int64())]))
batch = pa.record_batch(
    [pa.array([[{"quantity": 2}, {"quantity": 0}]], type=products)],
    names=["products"],
)
assert lc.arrow.read(batch).check_schema(schema, batch.schema).valid
report = lc.arrow.read(batch).validate(schema)
assert [(issue.render_path(), issue.code) for issue in report.errors] == [
    ("products", "max_length"),
    ("products[1].quantity", "lower_bound"),
]
```

Licanius preflights nested array layouts before importing them. Malformed child buffers or invalid UTF-8 in a reachable string raise `UnsupportedInputError`. An ordinary `list[T]` expects 32-bit offsets. Match other list layouts with their own declarations.

## Collections and unions

Use [Arrow-specific fields](../API.md#arrow-collections) for LargeList, FixedSizeList, ListView, LargeListView, Map, SparseUnion and DenseUnion. All seven support strict validation and schema checks on CPU batches and streams. Conversion, normalized output and host readers do not support these layouts. Node accepts all seven via IPC and [five on Arrow JS tables](../NODE_API.md#arrow). The [0.20 buffer route](../NODE_API.md#direct-buffers-020) also accepts all seven.

Here two orders share a zero quantity. The same physical value fails at two logical positions.

```python
from typing import Annotated
import licanius.api as lc
import licanius.arrow as arrow
import pyarrow as pa

class Order(arrow.Model):
    qty: arrow.ListView[Annotated[lc.Int32, lc.Gt(0)]]

items = pa.array([2, 0, 3], pa.int32())
ranges = pa.ListViewArray.from_arrays([0, 1], [2, 2], items)
batch = pa.record_batch({"qty": ranges})
report = arrow.read(batch, max_logical_visits=4).validate(Order)
assert [(e.row, e.path) for e in report.errors] == [(0, ("qty", 1)), (1, ("qty", 0))]
```

Each range consumes two [logical visits](RESOURCES.md#logical-visits). For maps, the path includes the entry index followed by `key` or `value`. Map keys must be present. Optional [uniqueness checks](RESOURCES.md#map-uniqueness) report `duplicate_key` on each later occurrence. For unions, the path includes the active variant name. Apply nullability to the union itself. [Dense offsets](MIGRATIONS.md#upgrade-to-018) must increase per type ID.

## Preflight and limits

Call `lc.arrow.read(table).check_schema(Model, table.schema)` when metadata is already available. It checks compatible names, order, and physical types without scanning values; it does not certify the data or consume a reader to obtain its metadata. Readable mismatches return an invalid report at the `metadata` stage with `scope="schema"` issues. For example, `[]` is valid JSON but has the wrong parameter type for `arrow.json`, so it produces `physical_type`.

In 0.20, both `check_schema` and `validate` can raise before returning any report, even for an empty stream. A malformed parameter object such as `{` or a duplicate decoded parameter name raises `UnsupportedInputError`. The [metadata parser](../phases/0.20.md#source-metadata-parser-limits) shares **1 MiB (1,048,576 bytes)** and **4,096 object members** across all selected JSON, Opaque and tensor fields, including nested and dictionary value fields. Count each occurrence once, including whitespace and unknown members. Each payload has its own depth limit of 32. Any excess raises `LimitExceededError`. Handle both exceptions separately from JSON value findings.

A complete pass consumes to observed exhaustion. By default, validation has no batch ceiling and normalization allows up to 65,536 batches. `max_batches` counts batches, including empty ones; a C Array counts as one batch, even when empty. For a generic stream, reaching the limit can trigger one additional pull to determine exhaustion. An extra batch is released, not validated, and `LimitExceededError` is raised. No partial success report is returned. See [limits and memory](RESOURCES.md).

`lc.arrow.read(source).validate` remains strict at every worker count. Polars frames can use the Arrow path when they export a compatible CPU layout. Try the [Polars producer example](#validate-a-polars-dataframe) for a fixed-width layout.

Typed predicates compare fields over strict Arrow inputs. For a list of structs, an item predicate reports the logical item index. [Typed predicates](PREDICATES.md)

## Explicit Arrow text conversion

Call `lc.arrow.read(source, text_sources=...).validate(Model, coerce=True)` for a report, or `lc.arrow.read(source, text_sources=...).normalize(Model, coerce=True)` for a report and a typed PyArrow table. Both methods require a supported flat, unencoded schema without dataset rules. Pass a `text_sources` dictionary from Python field names to `lc.Utf8`, `lc.arrow.LargeUtf8` or `lc.arrow.Utf8View`. The column itself is matched by the field's alias, if it has one. Each selected column must have the specified physical layout. Other fields follow their strict declarations. Use any compatible CPU producer for report-only validation. PyArrow is required for the table.

This order arrives as text. The ID column is named `Order ID` and uses 32-bit offsets, and the quantity uses 64-bit offsets. The output table is keyed by Python field names.

```python
from typing import Annotated

import licanius as lc
import licanius.arrow as arrow
import pyarrow as pa


class Order(arrow.Model):
    order_id: Annotated[lc.UInt64, lc.Alias("Order ID")]
    quantity: Annotated[lc.UInt16, lc.Ge(1)]
    expedited: lc.Bool


sources = {"order_id": lc.Utf8, "quantity": arrow.LargeUtf8}


def batch(ids, quantities):
    return pa.RecordBatch.from_arrays(
        [pa.array(ids, type=pa.string()),
         pa.array(quantities, type=pa.large_string()),
         pa.array([False, True], type=pa.bool_())],
        names=["Order ID", "quantity", "expedited"],
    )


good = batch(["9007199254740993", "18446744073709551615"], ["3", "1"])
reader = lc.arrow.read(good, text_sources=sources, max_batches=1)
assert reader.validate(Order, coerce=True).valid
report, typed = reader.normalize(Order, coerce=True, max_output_bytes=4096)
assert report.valid
assert typed.schema.names == ["order_id", "quantity", "expedited"]
assert typed.schema.types == [pa.uint64(), pa.uint16(), pa.bool_()]
assert typed.column("order_id").to_pylist() == [9007199254740993, 18446744073709551615]
assert good.column(0).to_pylist()[0] == "9007199254740993"

late = batch(["bad", "9007199254740995"], ["0", "3"])
stream = pa.RecordBatchReader.from_batches(good.schema, [good, late])
options = lc.ValidationOptions(max_errors=1, summarize=True)
report = lc.arrow.read(stream, text_sources=sources, max_batches=2).validate(Order, coerce=True, options=options)
assert report.rows_examined == 4 and report.error_count == 2 and report.truncated
assert [(e.row, e.field, e.code) for e in report.errors] == [(2, "order_id", "invalid_token")]
assert [(s.field, s.code, s.count) for s in report.failure_summary] == [
    ("order_id", "invalid_token", 1), ("quantity", "lower_bound", 1),
]
```

For supported flat targets, row predicates compare successfully converted mapped values and strict unmapped values. A failed predicate prevents typed output.

`max_output_bytes` bounds the returned table and defaults to 256 MiB. `max_batches=None` uses the 65,536-batch normalization ceiling. Set an explicit limit to use a different ceiling. A report with findings returns `None` for the table. Converted buffers are owned by the table. A table, chunk, or slice of an unmapped column can keep source storage alive, even after the original table or reader has been dropped. Keep any writable aliases stable until all sharing views are released. [Supported targets and layouts](../phases/0.9.md#2-public-routes-and-support) · [Output limits](RESOURCES.md#output-limits)

## Native partitions

New storage compositions use the serial nested scan, including dictionary text. For existing flat schemas without dataset rules, pass `workers` to request up to 64 native partitions per Arrow batch. Each partition scans a contiguous range of logical rows. The default is one worker. Low-work layouts use serial execution. For `lc.arrow.read(source).validate` above cap 1,024, partitions can count failures and a call-wide buffer retains the cell detail prefix. The Arrow text methods scan serially above that cap. Flat schemas with row predicates reserve a separate capped buffer for their findings. Typed conversion builds output serially after validation of each batch. A worker request is a ceiling. `report.execution.effective_workers` is the maximum planned partition count across the call and is zero for empty input. `report.execution.simd_backends` identifies the kernels that actually ran, including the portable fallback.

```python
import licanius as lc
import pyarrow as pa
from typing import Annotated
from licanius import Range, UInt64, ValidationModel

class Event(ValidationModel):
    id: Annotated[UInt64, Range(1, 1000)]

schema = Event.compile()
table = pa.table({"id": pa.array([1, 0, 1001], type=pa.uint64())})
reader = lc.arrow.read(table, workers=4)
options = lc.ValidationOptions(max_errors=0, summarize=True)
capacity = reader.estimate_workspace(schema, options=options)
assert isinstance(capacity, lc.WorkspaceEstimate) and capacity.required_bytes is not None
options = lc.ValidationOptions(max_errors=0, summarize=True, max_workspace_bytes=capacity.required_bytes)
report = reader.validate(schema, options=options)
assert report.execution.requested_workers == 4 and report.execution.effective_workers == 1
assert report.failure_summary is not None
assert tuple((group.code, group.count) for group in report.failure_summary) == (
    ("lower_bound", 1), ("upper_bound", 1),
)
```

Nested Arrow scans and scans with dataset rules run serially. They report one effective worker for nonempty input and zero for empty input. The caller thread handles export and import with Python attached. Native scanning runs without the GIL. Follow the [buffer lifetime rules](#input-and-ownership) for writable aliases, including NumPy views. Licanius checks signals between batches and periodically during nested and ordered dataset scans. A blocked producer pull must return before validation can continue. Concurrent callers reserve independent workspaces.

## Text and binary columns

### Scalar and byte layouts in 0.17

On a model derived from `lc.arrow.Model`, use the following exact layouts for strict validation. The same declarations work under structs and standard lists.

| Declaration | PyArrow type |
|---|---|
| `lc.arrow.Null` | `pa.null()` |
| `lc.arrow.Float16` | `pa.float16()` |
| `Annotated[bytes, lc.arrow.FixedSizeBinary(2)]` | `pa.binary(2)` |
| `lc.arrow.BinaryView` | `pa.binary_view()` |
| `lc.arrow.Utf8View` | `pa.string_view()` |

Use `lc.arrow.Null | None` to accept all-null data. A nonnullable `lc.arrow.Null` reports every reachable slot as `null_not_allowed`. Fixed binary accepts width zero. These five declarations are restricted to Arrow schema checks and validation. They cannot appear in normalized output. To convert text views, keep the target model and pass `text_sources={"order_id": lc.arrow.Utf8View}` to `read`, then enable `coerce=True` on the operation.

This batch uses all five layouts. A one-byte code would require a different declaration, even if all the values were null.

```python
from typing import Annotated

import licanius as lc
import pyarrow as pa


class Sample(lc.arrow.Model):
    missing: lc.arrow.Null | None
    score: Annotated[lc.arrow.Float16, lc.Ge(0.5)]
    code: Annotated[bytes, lc.arrow.FixedSizeBinary(2)]
    payload: lc.arrow.BinaryView
    label: Annotated[lc.arrow.Utf8View, lc.MaxByteLength(12)]


batch = pa.record_batch({
    "missing": pa.nulls(2),
    "score": pa.array([0.5, 1.0], type=pa.float16()),
    "code": pa.array([b"AB", b"CD"], type=pa.binary(2)),
    "payload": pa.array([b"", b"\xff"], type=pa.binary_view()),
    "label": pa.array(["é" * 6, "é" * 6 + "x"], type=pa.string_view()),
})
reader = lc.arrow.read(batch)
assert reader.check_schema(Sample, batch.schema).valid
report = reader.validate(Sample)
assert [(e.row, e.code) for e in report.errors] == [(1, "max_byte_length")]
```

The labels occupy 12 and 13 UTF-8 bytes. The first fits inline and the second references a backing buffer. `MaxLength` would count Unicode code points instead. Binary and UTF-8 view scans have [input-dependent workspace](RESOURCES.md#workspace-options).

### Ignored columns

With `extra="ignore"`, the reader checks the storage of ignored columns before dropping them. It still applies no rules to their values. This has two effects when upgrading from 0.16.0:

- Every present value in an ignored `string_view` or `binary_view` column is checked, including UTF-8 for text, so read time grows with the size of the column. Polars exports its strings as views.
- An ignored column with malformed storage raises `UnsupportedInputError`. This includes dictionary keys outside the dictionary and union type IDs or offsets that select no child value. For example, Polars 1.39.3 exports some sliced `Struct` and `Array` columns containing nulls with a child that is too short. Polars 2.2.0 exported the same test slices correctly.

To avoid both, select only the columns the model needs before calling `read`, for example `lc.arrow.read(frame.select("order_id"))`.

### Offset-based text and binary

`str` or `Utf8` matches `pa.string()`, and `bytes` or `Binary` matches `pa.binary()`. Use `lc.arrow.LargeUtf8` with `pa.large_string()` and `lc.arrow.LargeBinary` with `pa.large_binary()`, on a model derived from `lc.arrow.Model`. Match the producer's offset width explicitly.

```python
import licanius as lc
from typing import Annotated

import pyarrow as pa
from licanius import ExactLength, MaxByteLength
from licanius.arrow import LargeBinary, LargeUtf8, Model as ValidationModel

class Payload(ValidationModel):
    label: Annotated[LargeUtf8, MaxByteLength(4)]
    digest: Annotated[LargeBinary, ExactLength(2)]

table = pa.table({
    "label": pa.array(["é", "ééé"], type=pa.large_string()),
    "digest": pa.array([b"ab", b"cd"], type=pa.large_binary()),
})
schema = Payload.compile()
assert lc.arrow.read(table).check_schema(schema, table.schema).valid

report = lc.arrow.read(table).validate(schema)
assert [(issue.row, issue.code) for issue in report.errors] == [(1, "max_byte_length")]
```

Licanius checks offsets and present UTF-8 before applying field rules. A malformed offset or invalid UTF-8 in a present Arrow string raises `UnsupportedInputError`. For views, the reader checks each present descriptor and its referenced bytes. Invalid spans abort the scan even at `max_errors=0`. Plain text and binary declarations require plain storage. For dictionary text use `Annotated[str, lc.arrow.Dictionary(lc.Int8)]` when the keys are Int8. [Text constraints](SCHEMAS.md#text-binary-and-membership)

## Encoded columns

Declare the scalar rules and the exact storage together. In this example, an unused dictionary value never contributes an error. The last run contributes two errors, since it represents two logical rows.

```python
import licanius as lc
from typing import Annotated
import pyarrow as pa
from licanius import Int16, Int32, Range, UInt8
from licanius.arrow import Dictionary, RunEndEncoded, Model as ValidationModel

class Reading(ValidationModel):
    channel: Annotated[UInt8, Range(1, 4), Dictionary(Int16)]
    score: Annotated[UInt8, Range(1, 10), RunEndEncoded(Int32)]

channel = pa.DictionaryArray.from_arrays(
    pa.array([0, 0, 1, 1], type=pa.int16()), pa.array([2, 3, 99], type=pa.uint8()),
)
score = pa.RunEndEncodedArray.from_arrays(
    pa.array([2, 4], type=pa.int32()), pa.array([5, 11], type=pa.uint8()),
)
batch = pa.record_batch([channel, score], names=["channel", "score"])
schema = Reading.compile()
assert lc.arrow.read(batch).check_schema(schema, batch.schema).valid
report = lc.arrow.read(batch).validate(schema, options=lc.ValidationOptions(max_errors=1))
assert report.error_count == 2 and report.truncated
assert [(issue.row, issue.code) for issue in report.errors] == [(2, "upper_bound")]
```

The same declaration accepts logical scalar values on the Python-record path. In Arrow, a null key, a referenced null value, or a null run follows the declared field's nullability. Malformed encoded layouts raise `UnsupportedInputError`. Storage mismatches return a metadata-stage report. Dictionary keys use an explicit signed or unsigned 8-, 16-, 32-, or 64-bit integer descriptor. Run ends use `Int16`, `Int32`, or `Int64`. Both layouts support sliced views. [Encoded Arrow semantics](../phases/0.4.md#2-encoded-semantics-and-failure-boundary)

### Composed storage

For strict Arrow validation, declare the encoding on the value that owns the storage. For example, `Annotated[list[lc.Int32], lc.arrow.Dictionary(lc.Int8)]` uses one key per list. With `list[Annotated[lc.Int32, lc.arrow.Dictionary(lc.Int8)]]`, each item has a key. Paths use logical field names and item positions in both cases.

Use `lc.arrow.EncodingChain(lc.arrow.RunEndEncoded(lc.Int16), lc.arrow.Dictionary(lc.Int8))` for runs of dictionary values. The outer layer comes first. Keep the original layout when exchanging data. Plain and encoded arrays require separate declarations. New compositions require the Arrow validation route. A null key or a referenced null follows the declared null policy. An unused value cannot produce a rule failure, but malformed storage can abort the scan.

Try the [dictionary of lists example](../../README.md#validate-a-dictionary-of-lists) or the [Node IPC equivalent](NODE.md#encoded-lists). The two lists each contain two quantities. Three order rows spend six [logical visits](RESOURCES.md#logical-visits). For adjacent encodings, check the [transport limits](../releases/0.20.0.md#layout-support) before choosing a producer.

### Encoding depth

`EncodingChain` in Python and `encodingChain` in Node accept 2–32 layers in a declaration. Both compilers also check the physical depth of each path from the root. The limit is 33 levels, including the root, field and item wrappers, containers, storage layers and the final scalar.

| Path to the scalar | Levels before adding storage | Available storage layers along the path |
|---|---|---|
| Top-level field | 3 (root, field wrapper, scalar) | 30 |
| Item in a top-level standard list | 5 (root, field wrapper, list, item wrapper, scalar) | 28 |

For example, if the list itself uses a dictionary, its items have room for at most 27 more layers. A 31-layer chain on a top-level scalar fails compilation even though the declaration fits the 32-layer limit. Storage leaves the [16-level logical container limit](SCHEMAS.md#arrow-storage) and diagnostic paths unchanged. [Transport restrictions](../releases/0.20.0.md#layout-support) apply separately.

## Validate a Polars DataFrame

Install the matching Arrow adapter with Polars 1.39.3. The example checks the CPU Arrow stream exported by Polars and runs without PyArrow.

Use the [matching Python packages](../releases/0.19.0.md#python).

~~~bash
python -m pip install --only-binary=:all: "licanius.arrow==0.19.0" "polars==1.39.3"
~~~

~~~python
from typing import Annotated

import licanius.api as lc
import licanius.arrow as arrow
import polars as pl


class Reading(lc.ValidationModel):
    value: Annotated[lc.UInt64, lc.Ge(1)]


frame = pl.DataFrame({"value": [2, 0]}, schema={"value": pl.UInt64})
report = arrow.read(frame).validate(Reading.compile(), options=lc.ValidationOptions(max_errors=1))
assert report.rows_examined == 2 and report.error_count == 1
assert (report.errors[0].row, report.errors[0].code) == (1, "lower_bound")
~~~

Use the actual frame's types and keep backing buffers stable for the call. Producer work and allocations can differ by layout. Consult the [input matrix](INPUTS.md) before changing the schema. [Measured Polars workloads](../releases/0.3.0.md)
