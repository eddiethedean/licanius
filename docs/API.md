# API reference

This reference covers Python 0.21.0. For JavaScript and TypeScript, see the [Node.js 0.21.0 API](NODE_API.md). The base installation supports Python records and columns. CSV, JSON and Arrow require their format adapters. PyArrow is required for typed Arrow output. [Install by input format](guide/INSTALL.md)

| Task | Method |
|---|---|
| Share fields across models or override a field | [Model inheritance](#model-inheritance) |
| Choose a reader for records, columns, CSV, JSON or Arrow | [Readers](#readers) |
| Stream original accepted CSV records | [open_valid_csv](#csv-reader) |
| Validate any source and get a report | [validate](#validate) |
| Return a normalized copy, optionally with coercion | [normalize](#normalize) |
| Check order, sequence steps, counts and totals across batches | [Ordered dataset rules](#ordered-dataset-rules) |
| Check Arrow metadata without scanning values | [check_schema](#check_schema) |
| Check capability before reading | [check_support](#check_support) |
| Estimate native capacity before validation | [estimate_workspace](#estimate_workspace) |
| Map external keys to fields | [Aliases](#aliases) |

Start with the [schema guide](guide/SCHEMAS.md), [Arrow guide](guide/ARROW.md), or [Python record guide](guide/ROWS.md). See the [0.21.0 release notes](releases/0.21.0.md) and [migration guide](guide/MIGRATIONS.md#upgrade-to-021) for changes.

## Models and descriptors

| Name | Purpose |
|---|---|
| `ValidationModel` | Base for declarative schemas and their subclasses |
| `Model.compile(*, predicates=(), dataset_rules=()) -> CompiledSchema` | Resolve annotations and compile an immutable schema. Two empty tuples select the default per-class cache. |
| `Model.clear_schema_cache() -> None` | Forget this class's compiled snapshot; existing compiled objects remain valid |
| `UInt8`, `UInt16`, `UInt32`, `UInt64` | Unsigned fixed-width integers |
| `Int8`, `Int16`, `Int32`, `Int64` | Signed fixed-width integers |
| `Float32`, `Float64`, `Bool` | Floating-point and Boolean representations |
| `PositiveInt`, `NegativeInt`, `NonNegativeInt`, `NonPositiveInt` | Int64 with a zero comparison |
| `PositiveFloat`, `NegativeFloat`, `NonNegativeFloat`, `NonPositiveFloat` | Float64 with a zero comparison |
| `Gt(value)`, `Ge(value)`, `Lt(value)`, `Le(value)` | Exclusive and inclusive bounds |
| `Range(lower, upper)`, `Min(value)`, `Max(value)` | Inclusive range and bound aliases |
| `Eq(value)`, `Ne(value)`, `MultipleOf(value)` | Exact equality, inequality, and divisibility |
| `Nullable()`, `Alias(name, *, accept=(), allow_name=False)` | Present-null permission and external source name |
| `String`, `Struct` | `String` is the reader-era spelling of `Utf8`. `Struct` is the descriptor behind a nested model or `TypedDict` field. |
| `Decimal(*, precision, scale)` | Exact decimal with [CSV scale restrictions](guide/CSV_RECORDS.md#types-and-conversion). Decimal128 storage for precision 1–38, Decimal256 for 39–76 |
| `lc.arrow.Model` | Base for models that use the Arrow-only declarations below |
| `lc.arrow.Null` | Arrow Null. Every reachable slot follows the nullability rule. |
| `lc.arrow.Float16` | Finite binary16 numbers. Numeric rule operands must be exactly representable. |
| `Annotated[bytes, lc.arrow.FixedSizeBinary(width)]` | Exact byte width from 0 through 2,147,483,647 |
| `lc.arrow.BinaryView`, `lc.arrow.Utf8View` | Binary and UTF-8 views with inline or referenced data |
| `lc.arrow.LargeUtf8`, `lc.arrow.LargeBinary` | Text and binary with 64-bit Arrow offsets |
| `lc.arrow.Decimal32`–`lc.arrow.Decimal256` | Decimal with an explicit Arrow storage width |
| `lc.arrow.Dictionary(index_type)`, `lc.arrow.RunEndEncoded(run_end_type)` | Require dictionary or run-end storage on a field or item |
| [Canonical extensions](guide/ARROW.md#canonical-extensions) (0.20) | `lc.arrow.Uuid`, `Bool8`, `Json`, `Opaque`, `FixedShapeTensor`, `VariableShapeTensor` and `TimestampWithOffset` support strict CPU Arrow schema checks and validation only. `lc.arrow.Uuid` requires tagged 16-byte storage. `lc.Uuid()` checks text. |
| `lc.arrow.EncodingChain(*layers)` | Declare 2–32 storage layers, outermost first, subject to the [physical depth limit](guide/ARROW.md#encoding-depth) |

Built-in aliases and constraint restrictions are documented under [supported types and constraints](guide/SCHEMAS.md). Model annotations and `Annotated` metadata must be resolvable when compiled. Compilation can raise `SchemaError`; model instantiation is unsupported.

Use `lc.arrow.Model` for Arrow-specific declarations. Declare `lc.arrow.Null | None` to accept an Arrow Null column. The five [layouts added in 0.17](guide/ARROW.md#text-and-binary-columns) support strict schema checks and validation, including under structs and standard lists. Records, columns, CSV, JSON and normalized output schemas do not support these five types.

Install the [Arrow adapter directly](guide/INSTALL.md#use-a-direct-arrow-producer) to validate compatible Arrow input without PyArrow. Use one storage marker per field or item in `Annotated` on `lc.arrow.Model`. Use `EncodingChain` for adjacent layers. A top-level scalar fits at most 30 layers. A scalar inside one standard list fits 28 if the list itself is plain. Keep the root a plain struct. Dictionary keys support the eight explicit integer descriptors. Run ends support `Int16`, `Int32`, and `Int64`. The marker fixes the Arrow storage and structural width. Python records and columns accept logical values for a single dictionary or run-end layer on integers, Float32, Float64 and Boolean only when [the whole schema is flat](guide/INPUTS.md#supported-inputs-and-types). New compositions support strict Arrow validation and schema checks only. See [the encoded Arrow example](guide/ARROW.md#encoded-columns).

### Arrow collections

Declare these fields on `lc.arrow.Model`. Use strict validation or schema checks with a CPU C Array or C Stream producer. Use matching 0.21.0 interface and adapter packages.

| Annotation | Required physical layout |
|---|---|
| `lc.arrow.LargeList[T]` | List with signed 64-bit offsets |
| `Annotated[list[T], lc.arrow.FixedSizeList(width)]` | Fixed width from 0 through 2,147,483,647 |
| `lc.arrow.ListView[T]`, `lc.arrow.LargeListView[T]` | Signed 32-bit or 64-bit starts and sizes |
| `lc.arrow.Map[K, V]` | Ordered entries with non-null keys. Use `Annotated` with `lc.arrow.MapOptions(keys_sorted=True, unique_keys=True)` to require the sorted flag and check uniqueness. Both flags default to false. |
| `lc.arrow.DenseUnion[A, B]`, `lc.arrow.SparseUnion[A, B]` | Ordered, named variants such as `A = Annotated[lc.Int32, lc.arrow.Variant(7, "qty")]`. Put nullability on the union. |

`max_logical_visits` is a keyword on `lc.arrow.read` and `lc.arrow.Settings`. The ellipsis in the reader signature means omission. An omitted limit remains a sentinel in `Settings` until the schema selects the default. Use `isinstance(settings.max_logical_visits, int)` to check for an explicit limit. [Logical visits](guide/RESOURCES.md#logical-visits) default to 16,777,216 for these layouts and for new encoded schemas containing a list, map or union. In 0.20 any selected extension activates this limit across the entire scan, including standard lists in other fields. Count both data items and dimensions for variable tensors. See [visit accounting and migration](guide/MIGRATIONS.md#upgrade-to-019) and the [overlapping ranges example](guide/ARROW.md#collections-and-unions).

### Model inheritance

A `ValidationModel` can inherit from one or more models. The same [field resolution rules](guide/SCHEMAS.md#combine-models-and-exclude-fields) apply at the root, in a struct and in a list item.

| Declaration | Effect on the compiled schema |
|---|---|
| New field | Appends in declaration order after inherited fields. |
| Override by Python name | Keeps the field's position and replaces its type, nullability, alias, constraints and storage. |
| Multiple bases | Reserve positions by first occurrence in reverse Python method resolution order (MRO), including class variables. The winning declaration is the one normal Python MRO finds first, so a later base's override beats an inherited field from an earlier base. |
| `ClassVar` | Omit the field if its nearest explicit annotation in normal MRO order is a class variable. A later field annotation restores the position. Remaining fields receive consecutive indices. |
| Nested model | The annotated class determines the exact fields, even when it has subclasses. |
| `project={"name": lc.extend(*rules, from_=None)}` | Keeps the inherited field and appends rules. `from_` copies the field from an explicit ancestor. |
| `project={"name": lc.exclude()}` | Masks an inherited field while reserving all of its spellings. |

Pass `project=` in the subclass header, keyed by Python field name. Licanius snapshots the mapping at class creation. A projection and a class-body declaration for the same name raise `SchemaError`. The equivalent class-body syntax, such as `name = lc.exclude()`, is also supported.

Use `Mapping[str, lc.Projection]` to annotate a reusable mapping of operations returned by `extend()` and `exclude()`.

Each class's annotations must resolve in its declaring scope, including overridden annotations. For deferred references to function-local names, [compile while the declaring function is active](guide/SCHEMAS.md#nested-models-and-lists). Field defaults, unannotated shadowing, unrelated mixins and generic models raise `SchemaError` anywhere in the hierarchy. Licanius checks field types and external name uniqueness within each struct on the final layout. An empty base is allowed. The compiled schema must contain at least one field.

Each class caches its own default schema. Clearing a cache leaves related classes and existing snapshots unchanged. Predicates and dataset rules apply only to the compilation that receives them. Their `FieldRef` paths use Python field names. [Inheritance examples](guide/SCHEMAS.md#share-fields-with-inheritance)

## Temporal, interval, and decimal fields

Date declarations accept `datetime.date` or `Date32` for signed days and `Date64` for signed whole-day milliseconds. Times require `Annotated[time, Time32(unit)]` with `s` or `ms`, or `Annotated[time, Time64(unit)]` with `us` or `ns`. Use `Annotated[datetime, Timestamp(unit, timezone=None)]` and `Annotated[timedelta, Duration(unit)]` with any of these four units. Arrow checks exact units and timezone labels. Python times and timestamps require `fold=0`. Python timestamps require either a naive datetime for an absent zone or `datetime.timezone.utc` for the `UTC` label. Other labels are available on Arrow.

Use `Annotated[Decimal, lc.Decimal(precision=p, scale=s)]` for a base decimal. CSV requires scale from zero through precision. It matches Arrow Decimal128 for precision 1–38 and Decimal256 for 39–76. To pin another Arrow storage width, derive the model from `lc.arrow.Model` and use `lc.arrow.Decimal32(precision, scale)`, `Decimal64`, `Decimal128` or `Decimal256`. Their maximum precisions are 9, 18, 38, and 76 respectively. Scale is signed 32-bit. Python `Decimal` values must be finite and match the declared exponent exactly. The validator compares signed coefficients and preserves the original value.

Use `Ticks(n)` with temporal constraints and `Coefficient(n)` with decimal constraints. For example, `Ge(Ticks(0))` on a timestamp requires the epoch or later, and `MultipleOf(Coefficient(5))` on a decimal with scale 2 requires five-cent increments. Divisibility applies to durations and fixed-scale decimals.

`YearMonthInterval(months)`, `DayTimeInterval(days, milliseconds)`, and `MonthDayNanoInterval(months, days, nanoseconds)` represent independent signed components. `Eq`, `Ne`, and `OneOf` use the component tuple. Apply integer rules with `Component(name, rule)`, for example `Component("days", Ge(0))`. A read-only `ValidationIssue.component` identifies the first failing component in physical order. Other findings have `component=None`. Component findings retain the interval's path and the summary group for its existing error code.

Arrow `validate` and `check_schema` support these leaves with matching declared storage in flat schemas and in supported nested structs and lists. Strict Python validation requires exact host values. Explicit Python and JSON coercion accept text for [the supported Date32, timestamp and decimal subset](phases/0.9.md#python-and-json-entry-points). Strict JSON accepts null for nullable temporal, interval and decimal fields. Non-null JSON tokens produce `type_mismatch`. See the [ledger example](guide/ARROW.md#validate-timestamps-and-decimals) and the [exact domain table](phases/0.8.md#2-declarations-and-exact-domains).

## Example setup

Run this setup once before the individual method examples. Use the [Arrow install path](guide/INSTALL.md#arrow-tables-batches-and-streams) for examples that import PyArrow.

```python
from typing import Annotated

import licanius as lc


class Reading(lc.ValidationModel):
    value: Annotated[lc.UInt64, lc.Ge(1)]


schema = Reading.compile()
records = [{"value": 2}, {"value": 0}]
```

### Nested models and lists

Annotate a field with another `ValidationModel` or a required-key `TypedDict` to declare a fixed struct. Use evaluated types in functional `TypedDict` declarations, including nested type arguments. See [declaration scopes](guide/SCHEMAS.md) for deferred annotations. Use `list[T]` for a homogeneous list, including nested lists, nullable items and lists of structs. Reuse the compiled declaration across routes that support its types and storage. Binary leaves work with Python records and Arrow. Strict JSON accepts numeric, Boolean, and text leaves. Explicit JSON coercion also supports the [exact text conversion subset](phases/0.9.md#python-and-json-entry-points).

```python
import licanius as lc
from typing import Annotated

from licanius import Alias, Ge, MinLength, PositiveFloat, PositiveInt, UInt64, ValidationModel


class Address(ValidationModel):
    street: str
    city: str
    postal_code: Annotated[str, Alias("postalCode")]


class Product(ValidationModel):
    name: Annotated[str, MinLength(1)]
    price: PositiveFloat
    quantity: PositiveInt


class Order(ValidationModel):
    id: UInt64
    shipping_address: Address
    billing_address: Address | None
    products: Annotated[list[Product], MinLength(1)]
    tags: list[str]
    quantities: list[list[Annotated[int, Ge(0)]]]


orders = Order.compile()
report = lc.records.read([{
    "id": 9007199254740993,
    "shipping_address": {"street": "1 Main", "city": "Albany", "postalCode": "12207"},
    "billing_address": None,
    "products": [{"name": "bolt", "price": 1.5, "quantity": 1}],
    "tags": [],
    "quantities": [[], [0, 2]],
}]).validate(orders)
assert report.valid
```

In Python, nested objects require exact built-in dictionaries and lists require exact built-in lists. Report-only validation preserves input identity. `normalize` returns fresh rows after successful validation. Nested Arrow supports structs and standard 32-bit-offset lists with plain or explicitly encoded leaves. For other list layouts, maps and unions, use the explicit [Arrow collection declarations](#arrow-collections). JSON uses the existing array framing and parser limits. A schema supports up to 4,096 entries across definitions and declaration edges and up to 16 logical container levels. The JSON parser independently limits input to 32 structural levels. For composed storage the 4,096-entry limit counts every use of a shared definition and each encoding layer. Recursive declarations, optional TypedDict keys and container subclasses are unsupported.

Ordinary findings follow row, declared field, and list index order. Row and item predicates produce findings before descendants of their scope. Each `ValidationIssue.path` is a tuple of names and zero-based indices. Map entries add the entry index and `key` or `value`. Unions add the active variant name. A null at a nullable parent suppresses descendant field findings; a list length finding does not suppress item findings. See the [nested model contract](CONTRACT.md#nested-models-07) for the full source and failure rules.

`Model.compile()` returns the default cached schema for the class. Pass [typed predicates](#typed-predicates) or [dataset rules](#ordered-dataset-rules) in a nonempty tuple to compile a separate snapshot. It raises `SchemaError` when the declarations cannot be compiled. `Model.clear_schema_cache()` takes no arguments and returns `None`. The next call compiles a new snapshot.

```python
import licanius as lc
assert Reading.compile() is schema
Reading.clear_schema_cache()
assert Reading.compile() is not schema
assert lc.records.read_one({"value": 2}).validate(schema).valid
```

## Typed predicates

Call `Model.compile(predicates=(... ,))` to use immutable predicate declarations. `FieldRef(*segments)` accepts Python field-name path segments, even for aliased fields. `Compare(left, op, right)` compares fields with matching canonical types. Compose comparisons with `AllOf(*expressions)`, `AnyOf(*expressions)`, or `Not(expression)`.

`RowPredicate(rule_id, expression, *, on_null="skip")` checks a record. `ItemPredicate(rule_id, scope, expression, *, on_null="skip")` checks each present struct in the list identified by a `FieldRef` scope. Set `on_null="fail"` to report a final unknown result. The compiled snapshot can be shared across calls. `Model.compile()` continues to use the default schema cache.

A false predicate reports `predicate_failed`. A final unknown with the fail policy reports `predicate_null`. Each predicate finding has a `ValidationIssue.rule_id` and the path to its row or list item. Ordinary findings have `rule_id=None`. Explicit conversion compares canonical values and requires predicate validity before returning normalized output. Findings at each scope follow predicate declaration order and come before descendant findings. See the [typed predicate guide](guide/PREDICATES.md) for examples, supported routes, and operand availability.

## Ordered dataset rules

Pass `dataset_rules` as an exact tuple of up to 128 declarations, independently of the 128-predicate limit. Each rule ID must match `[A-Za-z_][A-Za-z0-9_]{0,63}` and be unique across dataset, row and item rules. Invalid declarations raise `SchemaError`.

Use strict Arrow `validate` over a CPU Arrow batch, table or stream. Strict `normalize` requires PyArrow and a supported output schema. The [five layouts added in 0.17](guide/ARROW.md#scalar-and-byte-layouts-in-017) support validation only. Rules apply to the
producer's logical order across batch boundaries. Use one-segment `FieldRef`
references with Python field names. Group declarations take an
ordered tuple of one to eight distinct nonnullable keys. See the [type matrix and worked example](guide/DATASETS.md).

| Declaration | Behavior |
|---|---|
| `Monotonic(rule_id, field, *, strict=False, on_null="skip")` | Check ascending adjacent values, including finite Float16 values. With `strict=True`, equal values fail. |
| `SequenceStep(rule_id, field, *, step=1, on_null="skip")` | Check the exact integer difference at the later row. |
| `GroupCount(rule_id, *, by, lower=None, upper=None)` | Check inclusive group size bounds on the group's final row. |
| `GroupSum(rule_id, field, *, by, lower=None, upper=None, on_null="skip")` | Check inclusive exact totals on the group's final row. Use `Coefficient` for decimal bounds at the column's scale. |

Use an exact `bool` for `strict` and either `"skip"` or `"fail"` for `on_null`. A nullable null always breaks adjacency. For sums it contributes zero under `"skip"` and invalidates the group's total under `"fail"`. The fail policy also emits `dataset_null`. An unavailable key or a key decrease disables that tuple and discards its open group. [Group boundaries](guide/DATASETS.md#when-groups-close)

Steps and integer bounds require exact Python integers. For an integer type with endpoints `lo` and `hi`, steps range from `lo - hi` through `hi - lo`. Counts range from zero through `2**64 - 1`. Sum bounds must fit the mathematical total domain of up to that many rows, including zero. Supply at least one bound. If both are present, `lower <= upper` must hold.

With dataset rules, `check_schema` only verifies metadata. Records, columns, CSV, JSON and
Arrow text validation return an unsupported report before reading the source.
Normalization returns `(report, None)`, and `estimate_workspace` on those
readers returns the `UnsupportedReason`. On an Arrow reader, use the same cap
and summary settings as validation.

When the scan estimate is known, it includes fixed state under `dataset_rules`, dataset and cell details under `sample_records` and summary counters under `failure_summary` when enabled. If the scan includes a `Utf8View` or `BinaryView` field, `estimate_workspace` returns `estimate="unknown"`, `required_bytes=None` and `categories=()` even when the rule uses a different field. See the [Float16 and view example](guide/DATASETS.md#check-float16-values-in-order).

Execution is serial at every cap. The report preserves the requested worker
ceiling and shows one effective worker for nonempty input or zero for empty input.

## CompiledSchema

Construct using `Model.compile()`, `compile_schema()` or `load_contract()`. `Model.compile()` accepts optional `predicates` and `dataset_rules` tuples. `fields` is a tuple of Python field names in final schema order, including inherited fields. `model_name` gives the compiled class name, `RuntimeSchema` for a runtime schema, or the name stored in a portable contract. The object is immutable. Pass it to any reader method in place of the model class.

### Portable schemas and runtime fields

`export_contract(schema, *, limits=ContractLimits())` returns deterministic version 1 JSON bytes. `load_contract(data, *, limits=ContractLimits())` checks exact immutable bytes and returns a compiled schema. It preserves `model_name`, field order, names, physical types and supported rules. Export and load apply the same expanded compiler limits to nested declarations.

`compile_schema(fields, *, extra="forbid", limits=ContractLimits())` takes a nonempty tuple of `RuntimeField(name, declaration)` objects. Supply a built-in scalar descriptor such as `Int64().where(Gt(0)).alias("qty")`. Runtime schemas have the display name `RuntimeSchema`.

`ContractLimits` sets the artifact length, JSON depth, field count, metadata bytes and managed scratch ceilings. Invalid options raise `InvalidOptionError`. Invalid schemas or wire data raise `SchemaError`. Configurable size limits raise `LimitExceededError`, and insufficient managed scratch raises `MemoryBudgetError`. An installed native adapter supplies schema compilation and validation checks. The default ceilings are 2 MiB of artifact bytes, JSON depth 128, 4,096 fields, 8 MiB of metadata and 256 MiB of managed scratch. [Portable contracts guide](guide/CONTRACTS.md) · [Format and limits](phases/0.14.md#limits-and-failure-behavior)

```python
import licanius.api as api
import licanius.columns as columns

schema = api.compile_schema((api.RuntimeField("quantity", api.Int64().where(api.Gt(0))),))
loaded = api.load_contract(api.export_contract(schema))
report, result = columns.read({"quantity": [1, 2]}).normalize(loaded)
assert report.valid and result == {"quantity": [1, 2]}
```

## Readers

Choose a reader for the source and pass it a model. Every `model` argument accepts a `ValidationModel` subclass or a `CompiledSchema` from `Model.compile(predicates=..., dataset_rules=...)`. The default class plan is compiled once per class and cached on the class. `Model.clear_schema_cache()` drops it.

| Factory | Source | `normalize` output |
|---|---|---|
| `lc.records.read_one(row, *, formats=None)` | One exact Python `dict` | One fresh `dict` |
| `lc.records.read(rows, *, max_rows=None, formats=None)` | A list or iterable of dicts, including a one-pass iterator | A fresh list of dicts |
| `lc.columns.read(data, *, max_rows=None, formats=None)` | Exact dict of equal-length exact lists or tuples | A fresh dict of fresh lists |
| [`lc.csv.read(source, **settings)`](#csv-reader) | UTF-8 bytes, byte chunks or a file path | A fresh list of dicts |
| `lc.json.read(data, *, max_rows=None, large_string_cache=False, formats=None)` | Exact `bytes` holding a JSON array of objects | A fresh list of dicts |
| `lc.arrow.read(source, *, max_batches=None, workers=1, max_logical_visits=..., text_sources=None, formats=None)` | A CPU Arrow table, record batch, or stream. In 0.20 any selected extension defaults the whole scan to 16,777,216 [logical visits](guide/RESOURCES.md#logical-visits). | A PyArrow table for supported output schemas |

The factories construct readers without consuming the input. Use `lc.records.Model`, `lc.columns.Model`, `lc.csv.Model`, `lc.json.Model` or `lc.arrow.Model` for adapter-specific declarations. The JSON namespace also exposes `lc.json.JsonFormat` for embedded values in records, columns and CSV.

All factories return readers derived from `BaseReader`. Subclass `lc.records.SingleReader` for one record, `lc.records.Reader` for a batch, `lc.csv.Reader` for CSV, `lc.json.Reader` for one JSON document or `lc.arrow.Reader` for an Arrow source. Subclass `lc.columns.Reader` for an exact dict of columns. Each accepts a single settings type parameter.

Use `isinstance(reader, lc.records.SingleReader)` for a single record or `isinstance(reader, lc.records.Reader)` for a batch. A custom records reader inherits from one of those reader types and implements `open_source()` before instantiation.

The record input annotations accept read-only mappings so an inferred `dict[str, int]` or a `TypedDict` can be passed directly. At runtime each record must be an exact Python `dict`. Successful normalization yields a fresh `dict[str, object]` for `lc.records.read_one()` or a fresh list of those dictionaries for `lc.records.read()`, `lc.csv.read()` and `lc.json.read()`.

Arrow normalization returns a PyArrow table on success. Its static type is `lc.arrow.ArrowTable | None`. The `lc.arrow.ArrowTable` protocol exposes `num_rows`, `num_columns`, `column_names` and `to_pylist()` without a PyArrow typing dependency. Use PyArrow's table type after narrowing when the application needs PyArrow-specific operations. See [static typing](READERS.md#static-typing) for supported checks and their limits.

Operations check known workspace requirements and minimum output costs before claiming a pass. If one of those checks raises, you can correct the budget and retry with the same reader.

All five reader modules are importable in the base installation. CSV operations require `licanius.csv`. Calling a JSON operation requires `licanius.json`, and calling an Arrow operation requires `licanius.arrow`. Direct installs expose the matching dotted import and `licanius.api`. The factory keywords populate `lc.records.Settings`, `lc.columns.Settings`, `lc.csv.Settings`, `lc.json.Settings` or `lc.arrow.Settings`. Each is a frozen dataclass derived from `BaseSettings`. A reader subclass can declare its own settings class. Mark a settings method with `@settings_check` to check relationships between options; it runs on construction and on `dataclasses.replace`, which produces a modified copy. `formats` maps Python field names to embedded formats. `text_sources` maps Python field names to `lc.Utf8`, `lc.arrow.LargeUtf8` or `lc.arrow.Utf8View`. Only calls with `coerce=True` use this mapping. Keep the [target model](guide/ARROW.md#explicit-arrow-text-conversion) flat and unencoded.

### CSV reader

```text
lc.csv.read(source, *, header=True, delimiter=",", quotechar='"', escapechar=None,
            doublequote=True, skipinitialspace=False, allow_bare_cr=False, allow_utf8_bom=False,
            skip_blank_lines=False, max_field_bytes=None, null_tokens=(), max_rows=None,
            max_record_bytes=65536, max_fields=4096, chunk_bytes=65536, formats=None,
            comment=None, skip_rows=0, skip_rows_after_header=0, max_preamble_bytes=1048576,
            trim="none", header_trim=False, header_map=None, column_null_tokens=None,
            column_formats=None)
lc.csv.read_file(handle, **settings)
reader.check_support(model, *, operation="validate", coerce=False, options=None,
                     max_row_errors=None) -> SupportResult
reader.estimate_workspace(model, *, operation="validate", coerce=False, options=None,
                          max_row_errors=None) -> WorkspaceEstimate | UnsupportedReason
reader.open_valid_csv(model, *, coerce=False, options=None) -> ValidCsv
reader.open_valid_rows(model, *, coerce=False, names="python", options=None,
                       max_row_output_bytes=268435456, include_source_position=False) -> ValidRows | RowStream[CsvEvent]
reader.open_invalid_csv(model, *, coerce=False, options=None) -> ValidCsv
reader.open_invalid_rows(model, *, coerce=False, options=None, include_raw=False,
                         max_row_errors=1) -> RowStream[CsvEvent]
reader.open_csv_events(model, *, coerce=False, options=None, include_raw=False, max_row_errors=1,
                       names="python", max_row_output_bytes=268435456) -> RowStream[CsvEvent]
reader.open_valid_batches(model, *, batch_rows, coerce=False, options=None, names="python",
                          max_row_output_bytes=268435456, max_batch_output_bytes=268435456)
lc.csv.sniff(sample) -> Suggestion
lc.csv.open_rows(source, *, header=False, max_workspace_bytes=67108864, **lexical_settings)
lc.csv.preview(source, *, rows, max_output_bytes=268435456, **lexical_settings) -> Preview
```

[Install the adapter](guide/INSTALL.md#native-csv). `lc.csv.read` returns a `CsvReader[CsvSettings]`. Exact `bytes` and text paths (`str` or `os.PathLike[str]`) support repeat passes. An iterable of exact `bytes` chunks supports one pass. The first logical record supplies names unless you pass a sequence of names. Supplied names bind before automatic acquisition. Check the [dialect, limits and types](guide/CSV_RECORDS.md#dialect-and-limits) before using a custom delimiter, null tokens or embedded formats.

[Choose an output](guide/CSV_RECORDS.md#choose-the-output) before opening a one-pass source. Use `open_csv_events` to [route both outcomes](guide/CSV_RECORDS.md#route-accepted-and-rejected-orders) in one pass. Use `open_invalid_rows` for individual rejections with diagnostics or `open_invalid_csv` to [copy rejected records](guide/CSV_RECORDS.md#save-the-rejected-records). For a preview or positional strings, see [inspect a file](guide/CSV_RECORDS.md#inspect-a-file). All checked operations use the same [import settings](guide/CSV_RECORDS.md#dialect-and-limits).

[`read_file` and `open_valid_rows`](guide/CSV_RECORDS.md#stream-typed-orders) support one-pass binary uploads and incremental typed output. `read_file` borrows a handle with `read(size)` and leaves it open. With either header mode, `open_valid_rows` yields owned dictionaries by default. With [`include_source_position=True`](guide/CSV_RECORDS.md#poll-progress-and-stop-early), each item is an accepted `CsvEvent`. Access the dictionary through `event.row` and its location through `event.row_index`, `event.start` and `event.end`. Both modes apply the output budget per row and publish final totals only after clean exhaustion.

`lc.csv.sniff` takes only an exact `bytes` sample of at most 65,536 bytes. [`open_rows` and `preview`](guide/CSV_RECORDS.md#inspect-a-file) take a source and lexical settings. They default to `header=False` and keep the first record in the data. Set `header=True` to separate it.

`validate` and `normalize` report model and header mismatches at the metadata stage. A [missing header map key](#csv-diagnostics) raises `InvalidOptionError` during header processing. Each original-byte filter requires `header=True` and raises `UnsupportedOperationError` for unsupported plans before opening the source. It returns a forward-only binary stream. Read inside a context manager to handle `SchemaMismatchError` before the first output and `CsvDocumentError` even after earlier bytes were delivered.

```python
source = lc.csv.read(b"value\n2\n0\n")
assert source.check_support(Reading, operation="filter", coerce=True).supported
with source.open_valid_csv(Reading, coerce=True) as stream:
    assert stream.read() == b"value\n2\n"
    assert stream.rows_skipped == 1
    assert stream.report.operation == "validate"
```

Use `read(size)` or `readinto(buffer)` for bounded consumption. Reads may split a record or UTF-8 sequence. Both byte filters preserve the header and the original bytes of the selected records, including [ignored columns](guide/CSV_RECORDS.md#use-the-accepted-records).

Only clean EOF after draining publishes `report`, `rows_accepted` and `rows_rejected`. They stay `None` after early close or failure. On either byte filter, `rows_skipped` counts validation rejections, including when those records are the ones delivered. [Complete example](guide/CSV_RECORDS.md#check-four-orders)

### Column inputs

Every column counts toward the common length, including ignored or excluded columns. A key other than an exact `str`, or a value other than an exact list or tuple, raises `UnsupportedInputError`. Unequal lengths raise `ColumnLengthError` with `column_name`, `expected_length` and `actual_length`. The reader checks lengths, `max_rows` and column names before accessing cells. Name findings use schema scope at the metadata stage, with zero examined rows. Cell findings use zero-based row indices. Output lists follow model order and are charged by their actual shape. [Columns guide](guide/COLUMNS.md)

### validate

```text
reader.validate(model, *, coerce=False, options=None) -> ValidationReport
```

**Inputs** `coerce=True` permits the documented conversions. `options` is a `ValidationOptions` with `max_workspace_bytes` (default 64 MiB), `max_errors` (default 100) and `summarize` (default `False`).

**Returns** A frozen `ValidationReport`. Invalid values never raise.

**Raises** `ProducerError` when the source fails while producing data, `LimitExceededError` above `max_rows`, `max_batches`, the [CSV limits](guide/CSV_RECORDS.md#dialect-and-limits) or the [logical visit limit](guide/RESOURCES.md#logical-visits), `MemoryBudgetError` when the workspace exceeds `max_workspace_bytes`, `CsvDocumentError` for malformed CSV, `JsonDocumentError` for a malformed JSON document, `ColumnLengthError` for unequal column lengths, and `ReaderStateError` or `ReaderExhaustedError` for a closed or consumed reader.

**Example**

```python
import licanius as lc

report = lc.records.read(records).validate(Reading, options=lc.ValidationOptions(max_errors=0, summarize=True))
assert report.error_count == 1 and report.errors == ()
assert report.failure_summary[0].code == "lower_bound"
```

### normalize

```text
reader.normalize(
    model,
    *,
    coerce=False,
    names="python",
    options=None,
    max_output_bytes=DEFAULT_MAX_OUTPUT_BYTES,
) -> tuple[ValidationReport, output | None]
```

**Inputs** `names="python"` keys output by Python field names. `names="alias"` keys output by declared aliases. `max_output_bytes` bounds the accounted size of the returned value and defaults to 256 MiB. When the reader's input limit is `None`, batch records, columns, CSV and JSON normalization allow up to 1,000,000 rows and Arrow normalization allows up to 65,536 batches. Set an explicit reader limit to change the input ceiling. [Memory and limits](guide/RESOURCES.md#stream-and-row-limits)

**Returns** `(report, output)` for a valid scan and `(report, None)` for an invalid or unsupported one. The input is never mutated. Arrow output keeps any shared source buffers alive after the reader closes.

**Raises** The `validate` exceptions, plus `LimitExceededError` when the output exceeds `max_output_bytes`. Arrow output needs PyArrow and raises `ImportError` without it.

**Example**

```python
report, row = lc.records.read_one({"value": "3"}).normalize(Reading, coerce=True)
assert report.valid and row == {"value": 3}
```

### check_support

```text
reader.check_support(model, *, operation="validate", coerce=False, options=None) -> SupportResult
```

**Inputs** Pass `"validate"`, `"normalize"` or `"check_schema"` as a string or a `ValidationOperation` member. You can reuse `report.operation`. Only Arrow supports `"check_schema"`. For CSV, inspect `open_valid_csv` with `"filter"` or `open_valid_rows` with `"filter_rows"`. For `open_invalid_csv`, `open_invalid_rows`, `open_csv_events` and `open_valid_batches`, use `"invalid_csv"`, `"invalid_rows"`, `"events"` and `"batches"` respectively. The [CSV signature](#csv-reader) also accepts `max_row_errors=None`. Match the stream's cap when inspecting rejections or events. These operation strings apply only to inspection. The final report uses `"validate"`.

**Returns** A frozen `SupportResult`. `supported` is true when `reason` is `None`. An unsupported request carries a bounded `UnsupportedReason`. The source is not touched.

**Example**

```python
assert lc.records.read(records).check_support(Reading, operation="normalize").supported
```

### estimate_workspace

```text
reader.estimate_workspace(model, *, operation="validate", coerce=False, options=None) -> WorkspaceEstimate | UnsupportedReason
```

**Inputs** The same operation, coercion and options you plan to use. The source is not touched, so streams are never probed.

The [CSV signature](#csv-reader) also accepts `max_row_errors=None`. Only `operation="events"` and `operation="invalid_rows"` accept an integer cap. On both inspection methods, `None` uses the stream default of one detail per rejection. Match this cap and the global `options.max_errors` when [setting an exact workspace budget](guide/CSV_RECORDS.md#budget-for-rejection-details).

**Returns** A `WorkspaceEstimate` for a supported plan or an `UnsupportedReason` for an unavailable operation. For input-dependent workspace such as embedded JSON, the estimate is `"unknown"` and `required_bytes` is `None`. Normalized output has a separate budget.

**Example**

<!-- typecheck -->
```python
import licanius as lc


class BudgetReading(lc.ValidationModel):
    value: int


budget_records = [{"value": 42}]
options = lc.ValidationOptions(max_errors=0, summarize=True)
estimate = lc.records.read(budget_records).estimate_workspace(BudgetReading, options=options)
assert isinstance(estimate, lc.WorkspaceEstimate) and estimate.required_bytes is not None
report = lc.records.read(budget_records).validate(
    BudgetReading, options=lc.ValidationOptions(max_workspace_bytes=estimate.required_bytes, max_errors=0, summarize=True)
)
assert report.workspace.managed_bytes == estimate.required_bytes
```

See [the Arrow budget example](guide/RESOURCES.md#try-an-arrow-workspace-budget) for a matching budget and a one-byte-short failure.

### check_schema

```text
arrow_reader.check_schema(model, schema, *, coerce=False, options=None) -> ValidationReport
```

**Inputs** An Arrow schema exported through the Arrow C data interface, such as `pyarrow.Schema`. Only Arrow readers have this method.

**Returns** A `ValidationReport`. A completed check is at the `metadata` stage. Mismatches produce issues with `scope="schema"`. An unsupported request has `stage=None`. No batch is read.

**Example**

```python
import pyarrow as pa

table = pa.table({"value": pa.array([2, 0], type=pa.int64())})
report = lc.arrow.read(table).check_schema(Reading, table.schema)
assert report.status == "invalid" and report.errors[0].code == "physical_type"
```

### Reader sessions

A reader is a session over its source. `reusable` is true for a source that can be read again, such as a list, bytes or an Arrow table, and false for a one-pass iterator or stream. A one-pass reader raises `ReaderExhaustedError` after its pass. `open()`, `close()`, and the context manager protocol control the session explicitly; `is_open` and `exhausted` describe its state. `reopenable` and `open_source()` let a subclass supply a fresh source on each pass. A producer failure poisons the reader and later calls raise `ReaderStateError`.

### Aliases

`Alias("orderId")` declares the external key or column for a field. By default only that exact key matches. For a field named `order_id`, `Alias("orderId", accept=("orderID",), allow_name=True)` accepts both aliases and the Python name. Use `allow_name=True` for the Python name because putting it in `accept` raises `SchemaError`. A Python name supplied where it is not accepted is reported as `forbidden_name`. Report paths, `FieldRef`, `formats` and `text_sources` all use Python names, so renaming an alias leaves rules and diagnostics unchanged.

```python
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel):
    order_id: Annotated[int, lc.Alias("orderId", accept=("orderID",), allow_name=True)]


for spelling in ("orderId", "orderID", "order_id"):
    assert lc.records.read_one({spelling: 1}).validate(Order).valid

report = lc.records.read_one({"orderId": 1, "orderID": 2}).validate(Order)
issue, = report.errors
assert (issue.code, issue.path, issue.source_name) == ("duplicate_field", ("order_id",), "orderID")
```

### Options and limits

All error caps, byte budgets and finite limits require exact nonnegative Python integers within the native size range. Optional row or batch limits accept `None`. `coerce` and `summarize` require exact bools. Arrow worker requests require exact ints from 1 through 64. `max_errors=0` retains no details and counts every issue. For ordinary iterators a limit can consume one extra item. CSV probes for the [next logical record](guide/RESOURCES.md#csv-streams) across byte chunks. See [memory and limits](guide/RESOURCES.md).

## Reports and issues

Reports, issues and estimates are immutable. Reports omit source data and cell values.

| `ValidationReport` field | Meaning |
|---|---|
| `operation: ValidationOperation` | `validate`, `normalize`, or `check_schema` |
| `stage: ValidationStage \| None` | `metadata` for Arrow schema results, CSV header mismatches and columns with name findings, `data` after a scan, `None` for an unsupported request |
| `status: ValidationStatus` | `valid`, `invalid`, or `unsupported` |
| `rows_examined: int` | Number of rows examined. Zero for an unsupported operation. |
| `error_count: int \| None` | Exact total issues for a completed check. An unsupported outcome has no count. |
| `errors: tuple[ValidationIssue, ...]` | Deterministic prefix of retained details |
| `failure_summary: tuple[FailureCount, ...] \| None` | Grouped counts for completed checks when `summarize=True` is supported and enabled |
| `execution: ExecutionStats` | Requested and effective workers and selected SIMD backends |
| `workspace: WorkspaceUsage` | Managed native bytes, the limit and itemized categories |
| `valid: bool` | True after a completed check with no findings |
| `truncated: bool` | True when there are more findings than retained details |
| `unsupported: UnsupportedReason \| None` | Records a capability gap |

`ValidationStatus`, `ValidationStage` and `ValidationOperation` are string enums, so `report.status == "valid"` works. Reports pickle and compare by value.

**Inputs** `ValidationReport.raise_for_errors()` takes no arguments.

**Returns** `None` when the report is valid.

**Raises** `ValidationError` for invalid data, its subclass `SchemaMismatchError` for invalid metadata, or `UnsupportedOperationError` for an unsupported request. Each exception carries the original report.

**Example**

```python
report = lc.records.read_one({"value": 0}).validate(Reading)
try:
    report.raise_for_errors()
except lc.ValidationError as exc:
    assert exc.report is report
else:
    raise AssertionError("Expected an invalid report")
```

| `ValidationIssue` field | Meaning |
|---|---|
| `scope: DiagnosticScope` | `schema`, `row`, `field`, `item`, or `dataset` |
| `code: DiagnosticCode` | Stable primary diagnostic code, a string enum |
| `row: int \| None` | Global zero-based row index. Schema findings use `None`. |
| `field: str \| None` | Top-level Python field name, if available |
| `field_index: int \| None` | Zero-based top-level declaration index |
| `path: tuple[str \| int, ...]` | Field names, zero-based list or map indices, map `key` or `value` and active union variant names |
| `path_truncated: bool` | True when the retained tuple omits trailing segments or shortens a field name |
| `rule_id: str \| None` | Declared rule ID for a predicate or ordered dataset issue |
| `component: str \| None` | Failing interval component: `months`, `days`, `milliseconds`, or `nanoseconds` |
| `expected_type: str \| None` | Declared Arrow type for a schema finding |
| `actual_type: str \| None` | Supplied Arrow type for a schema finding |
| `source_name: str \| None` | Supplied column name for a schema finding, or the input spelling involved in a data issue such as `extra_field`, `duplicate_field` or `forbidden_name` |
| `source_index: int \| None` | Supplied column position for a schema finding |
| `annotation_alias: str \| None` | Built-in Python annotation, such as `float`, on a type mismatch |

`issue.message` describes the finding in words. `issue.render_path()` renders names and indices as `products[1].quantity`. Escaped names use quoted brackets, as in `["a.b"]`. The UTF-8 result fits in 256 bytes, including the ellipsis when shortened.

| `WorkspaceEstimate` field | Meaning |
|---|---|
| `required_bytes: int \| None` | Calculated managed workspace capacity, or `None` when the estimate is unknown |
| `categories: tuple[tuple[str, int], ...]` | Itemized capacity in bytes |
| `estimate: str` | Estimate status from the reservation planner |
| `requested_workers: int` | Accepted worker ceiling |
| `effective_workers_upper_bound: int` | Maximum partition count covered by the reservation |
| `worker_assumptions: tuple[str, ...]` | Conditions used to derive the bound |

| `ExecutionStats` field | Meaning |
|---|---|
| `requested_workers: int` | Accepted worker ceiling, always 1 for records, CSV and JSON |
| `effective_workers: int` | Largest planned partition count; 0 for empty input |
| `simd_backends: tuple[str, ...]` | Distinct selected Arrow kernels in the order `portable`, `neon`, `avx2` |

| `WorkspaceUsage` field | Meaning |
|---|---|
| `managed_bytes: int` | Accounted native workspace capacity in bytes |
| `limit_bytes: int` | The `max_workspace_bytes` in force |
| `categories: tuple[tuple[str, int], ...]` | Itemized managed byte categories |

| `FailureCount` field | Meaning |
|---|---|
| `field_index: int \| None` | Top-level declaration index, or `None` for non-field issues |
| `field: str \| None` | Top-level Python field name |
| `code: str` | Diagnostic code |
| `count: int` | Nonzero exact count |

CSV and standalone JSON support summaries for validation and normalization, including conversion. Embedded JSON decoders reject summary requests. Summary entries are ordered by declaration index and then code. Non-field issues appear last. The sum of the counts equals `error_count` at every cap. See [memory, limits and diagnostics](guide/RESOURCES.md#exact-failure-summaries).

An `UnsupportedReason` has `adapter`, `operation`, `feature`, and optional `path` and `rule_id`. A `SupportResult` has `reason` and the `supported` property.

### Workspace estimate statuses

| `WorkspaceEstimate.estimate` | Reservation described |
|---|---|
| `exact_for_matching_declared_schemas` | Serial Arrow capacity for matching inputs. A metadata mismatch can need additional managed diagnostic space. |
| `conservative_for_requested_workers` | Arrow capacity for the requested worker ceiling. Actual partition planning can use fewer workers. |
| `exact_for_reserved_rust_vectors` | Reserved capacity for flat Python records or columns. Columns can also include a `column_metadata` reservation. Returned Python objects use separate memory. |
| `exact_for_nested_serial_traversal` | Nested Arrow capacity for matching schemas, including traversal and schema comparison. |
| `exact_for_reserved_nested_vectors` | Reserved capacity for nested Python records or columns. |
| `exact_for_reserved_json_vectors` | Reserved native JSON parser and diagnostic capacity. Returned Python objects use separate memory. |
| `exact` | CSV scanner, diagnostics and any forwarding buffers for a plan without embedded JSON. |
| `unknown` | The operation has no input-independent estimate. `required_bytes` is `None` and `categories` is empty. This includes map uniqueness checks, BinaryView and Utf8View scans and conversion from `Utf8View`. List views alone have a known estimate. |

## Diagnostic codes

Rows are ordered globally. Within each object, declared fields are visited in declaration order, then unexpected keys in input order. Lists are visited in index order after their length check. A failing scalar receives at most one primary code. A present nullable null bypasses rules and descendant checks.

| Validation code | Condition |
|---|---|
| `invalid_row` | Record is not an exact dictionary (no field checks) |
| `missing_field` | Declared key or bound CSV cell absent, even when nullable |
| `forbidden_name` | An aliased field was supplied under its Python name without `allow_name=True` |
| `duplicate_key` | A key repeats within an Arrow map declared with `unique_keys=True` |
| `duplicate_field` | Multiple accepted keys resolve to the same declared field |
| `invalid_json` | A selected embedded payload or an `arrow.json` slot contains malformed JSON |
| `invalid_tensor_shape` | A variable tensor has missing or invalid dimensions, missing data, a uniform dimension mismatch or the wrong element count |
| `null_not_allowed` | Present null in non-nullable field |
| `type_mismatch` | Wrong exact type or unsupported conversion route |
| `out_of_range` | Value outside the target physical domain |
| `invalid_token` | Text length, characters or grammar rejected |
| `non_finite` | NaN or infinity; includes float-text parsed overflow |
| `precision_loss` | In-domain conversion cannot represent the source as required |
| `lower_bound` | Declared lower comparison fails |
| `upper_bound` | Declared upper comparison fails |
| `not_equal` | Declared `Eq` fails |
| `forbidden_value` | Declared `Ne` fails |
| `not_multiple_of` | Declared `MultipleOf` fails |
| `predicate_failed`, `predicate_null` | A 0.10 predicate evaluates to false, or to unknown with the fail policy |
| `not_monotonic`, `sequence_step` | Adjacent values fail the declared order or exact integer step |
| `dataset_null` | A nullable dataset operand is null under the fail policy |
| `group_key_order` | A group key decreases |
| `group_count_bounds`, `group_sum_bounds` | A closed group's count or exact sum falls outside its bounds |
| `extra_field` | Unexpected string key or one finding for all cells beyond the [CSV header width](#csv-diagnostics) |
| `invalid_key` | Key is not an exact string; no user-derived key representation |
| `invalid_unicode` | A Python string or declared JSON text value contains an unpaired surrogate |
| `min_length`, `max_length` | Text code-point count, binary octet count, or list item count is outside its bounds |
| `min_byte_length`, `max_byte_length` | A text value's UTF-8 byte length is outside its bounds |
| `blank` | `NotBlank()` found no non-whitespace code point |
| `prefix_mismatch`, `suffix_mismatch`, `substring_missing` | The required literal test fails |
| `not_in_set` | The scalar is outside the declared membership set |
| `pattern_input_too_long` | The UTF-8 value exceeds 64 KiB and reaches the regex rule |
| `pattern_mismatch` | The regex search or full match fails |
| `invalid_email`, `invalid_url`, `invalid_uuid` | The value falls outside the selected offline format syntax |

Malformed top-level JSON raises `JsonDocumentError`. A repeated decoded key in a JSON document also raises `JsonDocumentError`, while two distinct accepted spellings for one field can produce `duplicate_field`. See [JSON diagnostics](guide/JSON_DIAGNOSTICS.md).

Coercion validates token grammar before interpreting numeric value, then finite/range/precision rules before declared constraints. For overlapping declared constraints, lower and upper bounds precede equality, inequality, then divisibility. A physical Arrow type mismatch produces a schema issue. Malformed text buffers raise `UnsupportedInputError`. See the [primary-code order](phases/0.5.md#5-diagnostics-execution-and-workspace) for combined text and binary rules.

| Schema code | Condition |
|---|---|
| `duplicate_field` | Repeated or conflicting source column names for a field |
| `forbidden_name` | An aliased column was supplied under its Python name without `allow_name=True` |
| `missing_field` | Declared source name absent |
| `extra_field` | Unexpected source name |
| `field_order` | Relative ordering of unique common fields differs |
| `physical_type` | Source child's physical type differs or is unsupported |

The table's name and order codes apply to top-level fields. Below a top-level field, a missing, extra, duplicate, or reordered struct child produces one `physical_type` issue for the enclosing field, as does a mismatched child type. Inspect `expected_type` and `actual_type` for the nested layouts. [Nested schema troubleshooting](guide/TROUBLESHOOTING.md#an-invalid-metadata-stage-report)

Arrow metadata issues appear in the table’s order. Duplicates and extras follow source order. Missing fields, order mismatches, and type mismatches follow declaration order within each code. Reports may contain independent issues for the same field.

Columns report at most one name issue per active field, in model order. A forbidden Python spelling takes precedence over duplicate or missing names. Extra names follow in Unicode code point order. Column-name issues have `row=None` and `source_index=None`. [Column name handling](guide/COLUMNS.md#input-shape-and-names)

### CSV diagnostics

A header mismatch produces a metadata report with zero examined rows. A checked stream raises `SchemaMismatchError` with that report before delivery. A missing source key in `header_map` raises `InvalidOptionError` before the reader binds the header to the model. For example, `header_map={"ID": "id"}` requires an `ID` column after any header trimming.

After binding, each missing model cell produces `missing_field`. Any number of unnamed trailing cells produces one `extra_field` at row scope, after the field findings. Its path is empty and both `field` and `source_name` are `None`.

```python
import licanius as lc


class Order(lc.ValidationModel):
    id: int
    note: str | None


report = lc.csv.read(b"id,note\n1\n2,ok,x,y\n").validate(Order, coerce=True)
assert report.error_count == 2
missing, extra = report.errors
assert (missing.row, missing.code, missing.path) == (0, "missing_field", ("note",))
assert (extra.row, extra.code, extra.scope, extra.path) == (1, "extra_field", "row", ())
assert extra.field is None and extra.source_name is None
```

## Exceptions

All package-defined exceptions derive from `LicaniusError`. Ordinary invalid values return reports; exceptions indicate a failed operation or an explicit raising request.

| Exception | Meaning and attributes |
|---|---|
| `SchemaError` (also `ValueError`) | Unsupported or inconsistent schema declaration |
| `InvalidOptionError` (also `ValueError`) | Invalid option or checked size calculation |
| `UnsupportedInputError` | Unsupported source or representation, including a cycle encountered during Python record traversal |
| `UnsupportedOperationError` (subclass of `UnsupportedInputError`) | Capability gap raised by `raise_for_errors()`. Carries `report: ValidationReport`. |
| `ReaderStateError` | A reader was used while closed, open in another call, or poisoned by a producer failure |
| `ReaderExhaustedError` (subclass of `ReaderStateError`) | A one-pass reader was used after its pass |
| `AdapterProtocolError` | An installed adapter speaks a different provider protocol |
| `SchemaMismatchError` (subclass of `ValidationError`) | Raised by `raise_for_errors()` for an invalid report at the `metadata` stage; `report: ValidationReport` |
| `MemoryBudgetError` (also `MemoryError`) | Managed reservation exceeds budget; `required_bytes: int \| None`, `budget_bytes: int` |
| `CountOverflowError` (also `OverflowError`) | Exact count exceeded its supported native range |
| `ProducerError` | Export, iterator or stream callback failure; inspect the chained cause when available |
| `LimitExceededError` | Source has more items than allowed; `limit_name: str`, `limit: int` |
| `ColumnLengthError` (also `ValueError`) | Unequal lengths in a columns source. Carries `column_name: str`, `expected_length: int` and `actual_length: int`. |
| `CsvDocumentError` (also `ValueError`) | Invalid CSV framing or UTF-8. Read `code` and zero-based `byte_offset`. [CSV failures](guide/CSV_RECORDS.md#handle-failures) |
| `JsonDocumentError` (also `ValueError`) | JSON syntax, framing, UTF-8, duplicate-key or trailing-input failure; `code: str`, `byte_offset: int` |
| `ValidationError` | Explicit raising helper; `report: ValidationReport` |

`JsonDocumentError` also exposes stable `code` and zero-based `byte_offset` attributes. Native allocation failures and interpreter interruptions may propagate standard Python exceptions. No partial success report is returned for failed operations.

`SchemaMismatchError`, `MemoryBudgetError`, `LimitExceededError`, and `ValidationError` preserve their structured attributes when pickled.

## Text and binary

Use `str` or `Utf8` for Arrow UTF-8, and `bytes` or `Binary` for Arrow binary. `lc.arrow.LargeUtf8` and `lc.arrow.LargeBinary` select signed 64-bit offsets on a `lc.arrow.Model`. On Python record paths the types accept exact `str` and `bytes`, respectively. For view-backed data or fixed-size binary, [declare the exact Arrow layout](guide/ARROW.md#text-and-binary-columns).

```python
import licanius as lc
from typing import Annotated
from licanius import ExactLength, MaxByteLength, NonEmptyStr, OneOf, ValidationModel

class Event(ValidationModel):
    name: Annotated[NonEmptyStr, MaxByteLength(128)]
    digest: Annotated[bytes, ExactLength(32)]
    status: Annotated[str, OneOf("new", "done")]

assert lc.records.read_one({
    "name": "Imported",
    "digest": b"0" * 32,
    "status": "new",
}).validate(Event.compile()).valid
```

| Rules | Behavior |
|---|---|
| `MinLength(n)`, `MaxLength(n)`, `ExactLength(n)`, `NonEmptyStr` | Unicode code points on text and octets on binary. The alias requires one code point on `Utf8`. |
| `MinByteLength(n)`, `MaxByteLength(n)`, `ExactByteLength(n)` | UTF-8 bytes on text. |
| `StartsWith(s)`, `EndsWith(s)`, `Contains(s)`, `NotBlank()` | Literal and whitespace checks on text. |
| `Pattern(expr, mode="search")` | Bounded regex search or full match on text. |
| `OneOf(...)`, `OneOf.from_enum(EnumType)` | Finite membership on canonical values. |
| `Email()`, `Url()`, `Uuid()` | Offline ASCII syntax checks on text. |

`Pattern(expr, mode="search")` searches anywhere. Set `mode="full"` to match the entire value. `OneOf.from_enum(MyEnum)` accepts the underlying stored scalars. The [phase contract](phases/0.5.md) documents all predicates, format subsets, limits, diagnostic codes and precedence. For regular expressions, workspace estimates include the reusable search arena under `text_scratch`. Python estimates also include bounded staging for regex and format inputs.

## Release scope

See the [input matrix](guide/INPUTS.md) and [0.21.0 release notes](releases/0.21.0.md). The [roadmap](../ROADMAP.md) covers future readers.
