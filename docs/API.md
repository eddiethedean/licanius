# API reference

This reference covers Licanius 0.12.2. Python records work with the base installation. JSON and Arrow require their format adapters. PyArrow is required for typed Arrow output. [Install by input format](guide/INSTALL.md)

| Task | Method |
|---|---|
| Share fields across models or override a field | [Model inheritance](#model-inheritance) |
| Validate a CPU Arrow table, batch, or stream | [validate_many](#validate_many) |
| Check order, sequence steps, counts and totals across batches | [Ordered dataset rules](#ordered-dataset-rules) |
| Check Arrow UTF-8 columns and optionally return typed data | [validate_arrow_text and coerce_arrow_text](#validate_arrow_text-and-coerce_arrow_text) |
| Validate one Python record or an iterable | [validate_row](#validate_row) or [validate_rows](#validate_rows) |
| Return normalized Python records | [coerce_rows](#coerce_rows) |
| Validate or normalize a JSON array of records | [validate_json](#validate_json), [coerce_json](#coerce_json) |
| Check Arrow metadata without scanning values | [check_schema](#check_schema) |
| Choose a format adapter or check capability | [Typed adapters](#typed-adapters-in-012) |
| Estimate native capacity before validation | [estimate_workspace](#estimate_workspace) |

Start with the [schema guide](guide/SCHEMAS.md), [Arrow guide](guide/ARROW.md), or [Python record guide](guide/ROWS.md). See the [0.12.2 release record](releases/0.12.2.md) and [migration guide](guide/MIGRATIONS.md#upgrade-from-0110) for changes.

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
| `Nullable()`, `Column(name)` | Present-null permission and external source name |
| `Dictionary(index_type)`, `RunEndEncoded(run_end_type)` | Require dictionary or run-end encoding for an Arrow scalar field |

Built-in aliases and constraint restrictions are documented under [supported types and constraints](guide/SCHEMAS.md). Model annotations and `Annotated` metadata must be resolvable when compiled. Compilation can raise `SchemaError`; model instantiation is unsupported.

Attach storage markers to scalar fields through `Annotated`. Dictionary keys support the eight explicit integer descriptors. Run ends support `Int16`, `Int32`, and `Int64`. The marker fixes the Arrow storage and structural width. Python record calls use the declared logical scalar directly. See [the encoded Arrow example](guide/ARROW.md#encoded-columns).

### Model inheritance

A `ValidationModel` can inherit from one or more models. The same [field resolution rules](guide/SCHEMAS.md#combine-models-and-exclude-fields) apply at the root, in a struct and in a list item.

| Declaration | Effect on the compiled schema |
|---|---|
| New field | Appends in declaration order after inherited fields. |
| Override by Python name | Keeps the field's position and replaces its type, nullability, alias, constraints and storage. |
| Multiple bases | Reserve positions by first occurrence in reverse Python method resolution order (MRO), including class variables. The first direct base from the left that exposes a field supplies its definition unless the child overrides it. |
| `ClassVar` | Omit the field if its nearest explicit annotation in normal MRO order is a class variable. A later field annotation restores the position. Remaining fields receive consecutive indices. |
| Nested model | The annotated class determines the exact fields, even when it has subclasses. |

Each class's annotations must resolve in its declaring scope, including overridden annotations. For deferred references to function-local names, [compile while the declaring function is active](guide/SCHEMAS.md#nested-models-and-lists). Field defaults, unannotated shadowing, unrelated mixins and generic models raise `SchemaError` anywhere in the hierarchy. Licanius checks field types and external name uniqueness within each struct on the final layout. An empty base is allowed. The compiled schema must contain at least one field.

Each class caches its own default schema. Clearing a cache leaves related classes and existing snapshots unchanged. Predicates and dataset rules apply only to the compilation that receives them. Their `FieldRef` paths use the final external names. [Inheritance examples](guide/SCHEMAS.md#share-fields-with-inheritance)

## Temporal, interval, and decimal fields

Date declarations accept `datetime.date` or `Date32` for signed days and `Date64` for signed whole-day milliseconds. Times require `Annotated[time, Time32(unit)]` with `s` or `ms`, or `Annotated[time, Time64(unit)]` with `us` or `ns`. Use `Annotated[datetime, Timestamp(unit, timezone=None)]` and `Annotated[timedelta, Duration(unit)]` with any of these four units. Arrow checks exact units and timezone labels. Python times and timestamps require `fold=0`. Python timestamps require either a naive datetime for an absent zone or `datetime.timezone.utc` for the `UTC` label. Other labels are available on Arrow.

Use `Annotated[Decimal, Decimal32(precision, scale)]`, `Decimal64(precision, scale)`, `Decimal128(precision, scale)`, or `Decimal256(precision, scale)` with matching Arrow metadata. The maximum precisions are 9, 18, 38, and 76 respectively. Scale is signed 32-bit. Python `Decimal` values must be finite and match the declared exponent exactly. The validator compares signed coefficients and preserves the original value.

Use `Ticks(n)` with temporal constraints and `Coefficient(n)` with decimal constraints. For example, `Ge(Ticks(0))` on a timestamp requires the epoch or later, and `MultipleOf(Coefficient(5))` on a decimal with scale 2 requires five-cent increments. Divisibility applies to durations and fixed-scale decimals.

`YearMonthInterval(months)`, `DayTimeInterval(days, milliseconds)`, and `MonthDayNanoInterval(months, days, nanoseconds)` represent independent signed components. `Eq`, `Ne`, and `OneOf` use the component tuple. Apply integer rules with `Component(name, rule)`, for example `Component("days", Ge(0))`. A read-only `ValidationIssue.component` identifies the first failing component in physical order. Other findings have `component=None`. Component findings retain the interval's path and the summary group for its existing error code.

`validate_many` and `check_schema` support these unencoded leaves in flat schemas and in supported nested structs and lists. Strict Python validation requires exact host values. Explicit Python and JSON coercion accept text for [the supported Date32, timestamp and decimal subset](phases/0.9.md#python-and-json-entry-points). Strict JSON returns an unsupported report for schemas containing temporal, interval or decimal fields. See the [ledger example](phases/0.8.md#1-installed-ledger-workflow) and the [exact domain table](phases/0.8.md#2-declarations-and-exact-domains).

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

### Nested models and lists (Phase 0.7)

Annotate a field with another `ValidationModel` or a required-key `TypedDict` to declare a fixed struct. Use evaluated types in functional `TypedDict` declarations, including nested type arguments. See [declaration scopes](guide/SCHEMAS.md) for deferred annotations. Use `list[T]` for a homogeneous list, including nested lists, nullable items and lists of structs. Reuse the compiled declaration across routes that support its types and storage. Binary leaves work with Python records and Arrow. Strict JSON accepts numeric, Boolean, and text leaves. Explicit JSON coercion also supports the [exact text conversion subset](phases/0.9.md#python-and-json-entry-points).

```python
from typing import Annotated

from licanius import Column, Ge, MinLength, PositiveFloat, PositiveInt, UInt64, ValidationModel


class Address(ValidationModel):
    street: str
    city: str
    postal_code: Annotated[str, Column("postalCode")]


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
report = orders.validate_rows([{
    "id": 9007199254740993,
    "shipping_address": {"street": "1 Main", "city": "Albany", "postalCode": "12207"},
    "billing_address": None,
    "products": [{"name": "bolt", "price": 1.5, "quantity": 1}],
    "tags": [],
    "quantities": [[], [0, 2]],
}])
assert report.valid
```

In Python, nested objects require exact built-in dictionaries and lists require exact built-in lists. Report-only validation preserves input identity. `coerce_rows` copies only changed ancestors and returns normalized rows after successful validation. Nested Arrow uses structs and standard 32-bit-offset lists with unencoded leaves. JSON uses the existing array framing and parser limits. A schema supports up to 4,096 entries across definitions and declaration edges and up to 16 logical container levels. The JSON parser independently limits input to 32 structural levels. Recursive declarations, optional TypedDict keys, container subclasses, alternate Arrow list layouts, and nested Arrow encodings are unsupported.

Ordinary findings follow row, declared field, and list index order. Row and item predicates produce findings before descendants of their scope. Each `ValidationIssue.path` is a tuple of external string names and zero-based integer indices. A null at a nullable parent suppresses descendant field findings; a list length finding does not suppress item findings. See the [nested model contract](CONTRACT.md#nested-models-07) for the full source and failure rules.

`Model.compile()` returns the default cached schema for the class. Pass [typed predicates](#typed-predicates) or [dataset rules](#ordered-dataset-rules) in a nonempty tuple to compile a separate snapshot. It raises `SchemaError` when the declarations cannot be compiled. `Model.clear_schema_cache()` takes no arguments and returns `None`. The next call compiles a new snapshot.

```python
assert Reading.compile() is schema
Reading.clear_schema_cache()
assert Reading.compile() is not schema
assert schema.validate_row({"value": 2}).valid
```

## Typed predicates

Call `Model.compile(predicates=(... ,))` to use immutable predicate declarations. `FieldRef(*segments)` accepts literal external-name path segments. `Compare(left, op, right)` compares fields with matching canonical types. Compose comparisons with `AllOf(*expressions)`, `AnyOf(*expressions)`, or `Not(expression)`.

`RowPredicate(rule_id, expression, *, on_null="skip")` checks a record. `ItemPredicate(rule_id, scope, expression, *, on_null="skip")` checks each present struct in the list identified by a `FieldRef` scope. Set `on_null="fail"` to report a final unknown result. The compiled snapshot can be shared across calls. `Model.compile()` continues to use the default schema cache.

A false predicate reports `predicate_failed`. A final unknown with the fail policy reports `predicate_null`. Each predicate finding has a `ValidationIssue.rule_id` and the path to its row or list item. Ordinary findings have `rule_id=None`. Explicit conversion compares canonical values and requires predicate validity before returning normalized output. Findings at each scope follow predicate declaration order and come before descendant findings. See the [typed predicate guide](guide/PREDICATES.md) for examples, supported routes, and operand availability.

## Ordered dataset rules

Pass `dataset_rules` as an exact tuple of up to 128 declarations, independently of the 128-predicate limit. Each rule ID must match `[A-Za-z_][A-Za-z0-9_]{0,63}` and be unique across dataset, row and item rules. Invalid declarations raise `SchemaError`.

Use `validate_many` over a CPU Arrow batch, table or stream. Rules apply to the
producer's logical order across batch boundaries. Use one-segment `FieldRef`
references with the external Arrow field names. Group declarations take an
ordered tuple of one to eight distinct nonnullable keys. See the [type matrix and worked example](guide/DATASETS.md).

| Declaration | Behavior |
|---|---|
| `Monotonic(rule_id, field, *, strict=False, on_null="skip")` | Check ascending adjacent values. With `strict=True`, equal values fail. |
| `SequenceStep(rule_id, field, *, step=1, on_null="skip")` | Check the exact integer difference at the later row. |
| `GroupCount(rule_id, *, by, lower=None, upper=None)` | Check inclusive group size bounds on the group's final row. |
| `GroupSum(rule_id, field, *, by, lower=None, upper=None, on_null="skip")` | Check inclusive exact totals on the group's final row. Use `Coefficient` for decimal bounds at the column's scale. |

Use an exact `bool` for `strict` and either `"skip"` or `"fail"` for `on_null`. A nullable null always breaks adjacency. For sums it contributes zero under `"skip"` and invalidates the group's total under `"fail"`. The fail policy also emits `dataset_null`. An unavailable key or a key decrease disables that tuple and discards its open group. [Group boundaries](guide/DATASETS.md#when-groups-close)

Steps and integer bounds require exact Python integers. For an integer type with endpoints `lo` and `hi`, steps range from `lo - hi` through `hi - lo`. Counts range from zero through `2**64 - 1`. Sum bounds must fit the mathematical total domain of up to that many rows, including zero. Supply at least one bound. If both are present, `lower <= upper` must hold.

With dataset rules, `check_schema` only verifies metadata. Record, JSON and
Arrow text validation return an unsupported report before reading the source.
Normalization returns `(report, None)`. Only the `arrow` workspace mode is
available. Estimates in other modes raise `UnsupportedOperationError`. Use the
same cap and summary settings as validation.
The estimate includes fixed state under `dataset_rules`, dataset and cell details
under `sample_records` and summary counters under `failure_summary` when enabled.
Execution is serial at every cap. The report preserves the requested worker
ceiling and shows one effective worker for nonempty input or zero for empty input.

## CompiledSchema

Construct using `Model.compile()`, with optional `predicates` and `dataset_rules` tuples. `fields` is a tuple of Python field names in final schema order, including inherited fields. `model_name` is the name of the class you compiled. The object is immutable.

### validate_many

=== "0.12.2 / 0.12.1 / 0.12.0 / 0.11.0 / 0.10.0 / 0.9.0 / 0.8.0 / 0.7.0 / 0.6.0 / 0.5.0 / 0.4.0 / 0.3.0"

    ```text
    validate_many(
        source,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_batches=None,
        workers=1,
        summarize=False,
    ) -> ValidationReport
    ```

=== "0.2.0"

    ```text
    validate_many(
        source,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_batches=None,
    ) -> ValidationReport
    ```

**Inputs** A compatible CPU Arrow table, record batch, or stream. Struct child names, order, and physical types must match recursively. Nested lists use standard 32-bit offsets. A one-pass stream is consumed to exhaustion within `max_batches`, which includes empty batches. Nested calls and calls with dataset rules run serially at any requested worker ceiling. [Arrow validation](guide/ARROW.md)

**Returns** A frozen `ValidationReport` with exact issue counts and an ordered detail sample. A completed scan with invalid values has `valid=False`. Use `summarize=True` for grouped counts.

**Raises** `SchemaMismatchError` for readable incompatible schemas, `UnsupportedInputError` for unsupported inputs, `ProducerError` on export or iteration failure, and `LimitExceededError` on excess batches. Resource and option failures are listed under [Exceptions](#exceptions).

**Example**

```python
import pyarrow as pa

table = pa.table({"value": pa.array([2, 0], type=pa.uint64())})
report = schema.validate_many(table, max_errors=0, summarize=True)
assert report.error_count == 1 and report.errors == ()
```

### validate_arrow_text and coerce_arrow_text

`validate_arrow_text(source, *, text_sources, max_errors=100, memory_budget=64 * 1024**2, max_batches=None, workers=1, summarize=False)` returns a report. Use a supported flat, unencoded schema without dataset rules and pass a nonempty exact `dict` mapping external field names to the `Utf8` or `LargeUtf8` descriptor. The chosen offset width must match the source. Unmapped fields use their strict declarations.

`coerce_arrow_text(source, *, text_sources, max_output_bytes, max_batches, max_errors=100, memory_budget=64 * 1024**2, workers=1, summarize=False)` returns `(report, table)`. A report with findings carries `None` in place of the table. Both required ceilings count across the entire call. The byte ceiling covers converted value buffers and the declared nullable bitmap charge. Shared unmapped buffers keep their source owners alive through the last output view. [Installed order example and support matrix](phases/0.9.md#1-installed-order-workflow) · [Ownership and limits](phases/0.9.md#4-ownership-diagnostics-and-limits)

Both methods check schema capability before export. An unsupported conversion returns an unsupported report and, for `coerce_arrow_text`, `None` for the table. An unavailable PyArrow dependency raises `ImportError` on the output path before export. Use `estimate_workspace(mode="arrow_text", text_sources=...)` or `mode="arrow_text_output"` with the same cap, worker and summary options.

### validate_row

=== "0.12.2 / 0.12.1 / 0.12.0 / 0.11.0 / 0.10.0 / 0.9.0 / 0.8.0 / 0.7.0 / 0.6.0 / 0.5.0 / 0.4.0 / 0.3.0"

    ```text
    validate_row(
        row,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        coerce=False,
        summarize=False,
    ) -> ValidationReport
    ```

=== "0.2.0"

    ```text
    validate_row(
        row,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        coerce=False,
    ) -> ValidationReport
    ```

**Inputs** One Python record. The supported shape is an exact built-in dictionary with exact string keys. `coerce=True` checks explicit scalar conversions.

**Returns** A `ValidationReport` with row index zero on any retained issue. A dict subclass or any other input that fails the exact `dict` type check produces one `invalid_row` issue. In an exact `dict`, each key that fails the exact `str` type check produces one `invalid_key` issue. `max_errors` caps retained details.

**Raises** `UnsupportedInputError` for a cycle encountered during nested traversal, `InvalidOptionError` for invalid options, and `MemoryBudgetError` for an insufficient managed workspace budget. See [Exceptions](#exceptions) for other runtime failures.

**Example**

```python
report = schema.validate_row({"value": 0})
assert (report.errors[0].row, report.errors[0].code) == (0, "lower_bound")
```

### validate_rows

=== "0.12.2 / 0.12.1 / 0.12.0 / 0.11.0 / 0.10.0 / 0.9.0 / 0.8.0 / 0.7.0 / 0.6.0 / 0.5.0 / 0.4.0 / 0.3.0"

    ```text
    validate_rows(
        rows,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_rows=None,
        coerce=False,
        summarize=False,
    ) -> ValidationReport
    ```

=== "0.2.0"

    ```text
    validate_rows(
        rows,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_rows=None,
        coerce=False,
    ) -> ValidationReport
    ```

**Inputs** A finite iterable of Python records. `max_rows` limits validated items and can require an extra read to distinguish exhaustion. `coerce=True` checks converted native values. See [Python record shape](guide/ROWS.md#shape-and-ordering).

**Returns** One `ValidationReport`. Malformed items and field issues are reported at their input positions. The iterable is consumed and the return value contains diagnostics.

**Raises** `UnsupportedInputError` for an unsupported top-level input or a cycle encountered during nested traversal, `ProducerError` for an iterator failure, and `LimitExceededError` for excess records. See [Exceptions](#exceptions) for resource and option errors.

**Example**

```python
report = schema.validate_rows(iter(records), max_rows=2, max_errors=1)
assert report.rows_examined == 2 and report.errors[0].row == 1
```

### coerce_rows

=== "0.12.2 / 0.12.1 / 0.12.0 / 0.11.0 / 0.10.0 / 0.9.0 / 0.8.0 / 0.7.0 / 0.6.0 / 0.5.0 / 0.4.0 / 0.3.0"

    ```text
    coerce_rows(
        rows,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_rows=None,
        summarize=False,
    ) -> tuple[
        ValidationReport,
        list[
            dict[str, object]
        ] | None,
    ]
    ```

=== "0.2.0"

    ```text
    coerce_rows(
        rows,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_rows=None,
    ) -> tuple[
        ValidationReport,
        list[
            dict[str, object]
        ] | None,
    ]
    ```

**Inputs** An exact built-in list of records. Scalar conversions follow the [coercion rules](guide/COERCION.md#conversion-rules).

**Returns** `(report, normalized)`. A valid canonical list is returned by identity. Conversions copy only the dictionaries and lists on paths to changed leaves, sharing unchanged subtrees. Invalid or unsupported reports produce `(report, None)`.

**Raises** `UnsupportedInputError` for an unsupported top-level input or a cycle encountered during nested traversal, `LimitExceededError` for excess records, and `MemoryBudgetError` or `InvalidOptionError` for resource or option failures.

**Example**

```python
report, normalized = schema.coerce_rows([{"value": "2"}])
assert report.valid and normalized == [{"value": 2}]
```

### validate_json

=== "0.12.2 / 0.12.1 / 0.12.0 / 0.11.0 / 0.10.0 / 0.9.0 / 0.8.0 / 0.7.0 / 0.6.0"

    ~~~text
    validate_json(
        source,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_rows=None,
        coerce=False,
    ) -> ValidationReport
    ~~~

**Inputs** Exact built-in `bytes` containing one UTF-8 JSON array. Version 0.6.0 supports flat schemas. Starting in 0.7.0, JSON also supports nested declarations. Strict mode accepts integer, float, Boolean, and text leaves. With `coerce=True`, 0.9.0 also accepts JSON strings for Date32, naive or UTC timestamps, and supported fixed-scale decimals, including at nested leaves. The source is borrowed for the call. Strings, byte subclasses, mutable buffers, memory views, paths, and file-like objects are unsupported. [Exact conversion support and grammar](phases/0.9.md#python-and-json-entry-points)

**Returns** A `ValidationReport` with zero-based array row indices, exact counts, and the deterministic capped prefix. Non-object array elements produce one `invalid_row` finding. Missing keys, nullability, declared value rules and unexpected keys follow the compiled schema. Strict mode is the default. JSON reports have no grouped summary and the methods have no `summarize` option. A valid schema with binary fields, Arrow encodings, dataset rules, or an exact type outside the selected mode's supported subset returns an unsupported report before scanning the input.

**Raises** `JsonDocumentError` for malformed framing or JSON, invalid UTF-8, duplicate decoded keys, unpaired surrogate keys, or trailing input. It carries `code` and a zero-based `byte_offset`. Key checks apply in ignored subtrees. `LimitExceededError` reports parser ceilings or a caller-supplied `max_rows`. [JSON diagnostics and limits](guide/JSON_DIAGNOSTICS.md)

### coerce_json

=== "0.12.2 / 0.12.1 / 0.12.0 / 0.11.0 / 0.10.0 / 0.9.0 / 0.8.0 / 0.7.0"

    ~~~text
    coerce_json(
        source,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_rows=None,
        large_string_cache=False,
    ) -> tuple[ValidationReport, list[dict[str, object]] | None]
    ~~~

=== "0.6.0"

    ~~~text
    coerce_json(
        source,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_rows=None,
    ) -> tuple[ValidationReport, list[dict[str, object]] | None]
    ~~~

**Inputs** The same exact `bytes` and supported schemas as `validate_json(..., coerce=True)`. Supported date, timestamp and decimal strings produce exact Python values. Timestamps must fit the Python datetime range and be representable in whole microseconds.

**Cache option** Starting in 0.7.0, pass `large_string_cache=True` for a nested schema to reserve 64 short-string cache entries for the call. The default reserves eight. For a matching reservation, pass the same option to `estimate_workspace(mode="json_output")`. The estimate and call require an exact bool, and `True` on a flat schema raises `InvalidOptionError`.

**Returns** `(report, normalized)`. A fully valid document returns new Python rows with object keys in schema order. An invalid or unsupported report returns `(report, None)`. A late document or limit failure discards staged output.

Example:

~~~python
report, normalized = schema.coerce_json(b'[{"value":"2"}]')
assert report.valid and normalized == [{"value": 2}]
~~~

### check_schema

```text
check_schema(
    metadata,
    *,
    max_errors=100,
    memory_budget=64 * 1024**2,
) -> SchemaReport
```

**Inputs** An Arrow schema exporter, such as `table.schema`. The operation reads schema metadata.

**Returns** A `SchemaReport` with compatibility issues for readable metadata. Its `valid` field describes structure. Use `validate_many` to scan values.

**Raises** `UnsupportedOperationError` when the schema cannot be represented in Arrow, `UnsupportedInputError` for unsupported metadata, `ProducerError` for a failed export, and `MemoryBudgetError` or `InvalidOptionError` for resource or option failures.

**Example**

```python
import pyarrow as pa

assert schema.check_schema(pa.schema([("value", pa.uint64())])).valid
```

### Typed adapters in 0.12

| Accessor | Operations |
|---|---|
| `schema.records` | `validate_one`, `validate`, `coerce` |
| `schema.json` | `validate`, `coerce` |
| `schema.arrow` | `validate`, `check_schema`, `validate_text`, `coerce_text` |

Use `schema.check_support(adapter="records", operation="validate")` without a source. Its `SupportResult` exposes `supported: bool` and `reason: UnsupportedReason | None`. Use the same options you intend to pass to the selected operation. The check covers the schema and options. Buffer validity, producer failures and available memory are determined during execution.

The existing format-specific methods retain their keyword defaults and delegate to these accessors. A capability gap returns an [unsupported report](#reports-and-issues) before the adapter reads the source. Normalization pairs it with `None`. Metadata checks and estimates raise `UnsupportedOperationError` for a capability gap. A missing adapter or required producer dependency raises `ImportError`. [Adapter method mapping](ADAPTERS.md#typed-adapters-and-capability-checks) · [Upgrade from 0.11.0](guide/MIGRATIONS.md#upgrade-from-0110)

### estimate_workspace

In 0.12, pass `mode` explicitly. For example, pass `mode="arrow"` for strict Arrow validation. The 0.12 `CompiledSchema.check_support()` method returns a frozen `SupportResult` with a capability decision and an optional `UnsupportedReason`. It uses the same preparation path as the typed adapters. See [adapter operations and capability checks](ADAPTERS.md#typed-adapters-and-capability-checks).

=== "0.12.2 / 0.12.1 / 0.12.0"

    ```text
    estimate_workspace(
        *,
        mode,
        max_errors=100,
        workers=1,
        summarize=False,
        large_string_cache=False,
        text_sources=None,
    ) -> WorkspaceEstimate
    ```

=== "0.11.0 / 0.10.0 / 0.9.0"

    ```text
    estimate_workspace(
        *,
        max_errors=100,
        mode="arrow",
        workers=1,
        summarize=False,
        large_string_cache=False,
        text_sources=None,
    ) -> WorkspaceEstimate
    ```

=== "0.8.0 / 0.7.0"

    ```text
    estimate_workspace(
        *,
        max_errors=100,
        mode="arrow",
        workers=1,
        summarize=False,
        large_string_cache=False,
    ) -> WorkspaceEstimate
    ```

=== "0.6.0 / 0.5.0 / 0.4.0 / 0.3.0"

    ```text
    estimate_workspace(
        *,
        max_errors=100,
        mode="arrow",
        workers=1,
        summarize=False,
    ) -> WorkspaceEstimate
    ```

=== "0.2.0"

    ```text
    estimate_workspace(
        *,
        max_errors=100,
        mode="arrow",
    ) -> WorkspaceEstimate
    ```

**Inputs** Modes `arrow`, `arrow_text`, `arrow_text_output`, `rows`, `rows_coerce`, `rows_output`, `json`, `json_coerce`, `json_output`. Pass the same cap as the intended call. Both Arrow text modes require the matching `text_sources` mapping. Non-Arrow modes use `workers=1`. JSON modes reserve parser scratch. Flat `json_output` also reserves native scalar slots. Nested JSON modes reserve object member spans and path storage. With predicates, the estimate accounts for their workspace under `predicates`. Returned Python rows and typed Arrow buffers are accounted separately.

Use `large_string_cache=True` only with `mode="json_output"` on a nested schema. Use the same value when calling `coerce_json`.

**Returns** A `WorkspaceEstimate` in managed native bytes. Its status describes the reservation assumptions. See [workspace estimate statuses](#workspace-estimate-statuses).

**Raises** `UnsupportedOperationError` for a capability gap and `InvalidOptionError` for invalid modes, options, or overflow in a checked capacity calculation.

**Example**

```python
options = {"max_errors": 0, "summarize": True}
estimate = schema.estimate_workspace(mode="rows", **options)
report = schema.validate_rows(records, memory_budget=estimate.required_bytes, **options)
assert report.managed_bytes == estimate.required_bytes
```

See [the Arrow budget example](guide/RESOURCES.md#try-an-arrow-workspace-budget) for a matching budget and a one-byte-short failure.


### Options and limits

All error caps, byte budgets and finite limits require exact nonnegative Python integers within the native size range. Optional row or batch limits accept `None`. `coerce_arrow_text` requires integer values for both `max_batches` and `max_output_bytes`. `coerce` and `summarize` require exact bools. Arrow worker requests require exact ints from 1 through 64. Estimates for Python and JSON modes require `workers=1`. JSON calls provide exact issue counts and capped details. Failure summaries are available on Arrow and Python record calls. `max_errors=0` retains no details and counts every issue. For generic sources a limit can consume one extra item without validating it. See [memory and limits](guide/RESOURCES.md).

Above a detail cap of 1,024, flat `validate_many` without dataset rules uses one call-wide buffer for cell findings and can still use multiple partitions. `validate_arrow_text` and `coerce_arrow_text` run serially at these caps. Predicate-enabled flat Arrow calls also reserve a separate capped sample buffer for row predicate findings.

## Reports and issues

Reports, issues and estimates are frozen dataclasses. Tuples are immutable; no report retains the source data or includes cell values.

| `ValidationReport` field | Meaning |
|---|---|
| `status: str` | `valid`, `invalid`, or `unsupported` |
| `rows_examined: int` | Number of rows examined. Zero for an unsupported operation. |
| `error_count: int \| None` | Exact total issues for a completed scan. An unsupported outcome has no count. |
| `errors: tuple[ValidationIssue, ...]` | Deterministic prefix of retained details |
| `valid: bool` | True after a completed scan with no findings |
| `truncated: bool` | True when a completed scan has more findings than retained details |
| `unsupported: UnsupportedReason \| None` | Records a capability gap. Completed reports carry `None`. |
| `managed_bytes: int` | Accounted native workspace capacity in bytes |
| `capacities: tuple[tuple[str, int], ...]` | Itemized managed byte categories |

An `UnsupportedReason` includes the adapter, operation, stable feature code and optional path and rule ID. Use `report.valid` to accept data. An unsupported report has `error_count=None` and `errors=()`.

`str(report)` summarizes `rows_examined`, `error_count`, `retained_errors` (the length of `report.errors`), `truncated`, and `managed_bytes`. Read `report.errors` for the individual retained issues.

**Inputs** `ValidationReport.raise_for_errors()` takes no arguments.

**Returns** `None` when the report is valid.

**Raises** `ValidationError` for an invalid report or `UnsupportedOperationError` for an unsupported report. Both exceptions carry the original report.

**Example**

```python
report = schema.validate_row({"value": 0})
try:
    report.raise_for_errors()
except lc.ValidationError as exc:
    assert exc.report is report
else:
    raise AssertionError("Expected an invalid report")
```


| `ValidationIssue` field | Meaning |
|---|---|
| `row: int` | Global zero-based row index |
| `field_index: int \| None` | Zero-based top-level declaration index. Group order and bounds findings, row predicate findings and shape issues without a declaration use `None`. |
| `field: str \| None` | Bounded external source name, if available |
| `code: str` | Stable primary diagnostic code |
| `path: tuple[str \| int, ...]` | Typed external field names and zero-based list indices. Dataset findings, row predicate findings, flat cell findings and root-shape issues have an empty path. Item predicate findings identify the list item. |
| `component: str \| None` | Failing interval component. Possible names are `months`, `days`, `milliseconds`, and `nanoseconds`. Other findings use `None`. |
| `path_truncated: bool` | True when the retained tuple omits trailing segments or shortens a field name |
| `rule_id: str \| None` | Declared rule ID for a predicate or ordered dataset issue. Ordinary findings use `None`. |
| `render_path() -> str` | Render external names and indices as `products[1].quantity`. Escaped names use quoted brackets, as in `["a.b"]`. The UTF-8 result fits in 256 bytes, including the ellipsis when shortened. |

For a declared field with a `Column` mapping, `schema.fields[issue.field_index]` gives the top-level Python declaration name when `field_index` is present. Check `code` and `path_truncated` before following a nested path into the input. Even a complete path can describe an absent or invalid key. For `missing_field`, the final segment is the absent key. For `invalid_key`, the path identifies the containing dictionary. If the diagnostic encounters an unpaired surrogate while capturing an unexpected Python string key, `extra_field` omits that key from the path and sets `path_truncated=True`. [Working with a report](guide/RESOURCES.md#working-with-a-report)

| `SchemaReport` field | Meaning |
|---|---|
| `issue_count: int` | Exact metadata mismatches |
| `issues: tuple[SchemaIssue, ...]` | Bounded ordered mismatch details |
| `valid: bool` | True if `issue_count == 0` |
| `truncated: bool` | True if `issue_count > len(issues)` |
| `managed_bytes: int` | Managed metadata-check workspace in bytes |
| `capacities: tuple[tuple[str, int], ...]` | Itemized managed byte categories |

A `SchemaIssue` has `code: str`, `name: str`, `declaration_index: int | None`, `source_index: int | None`, `expected_type: str | None`, `actual_type: str | None`, and `annotation_alias: str | None`. Optional fields are populated when applicable. Indices are zero-based. On a physical type mismatch for a field declared with a built-in Python alias, `annotation_alias` contains that alias. A `float` field supplied as Arrow Float32 reports `expected_type="Float64"`, `actual_type="Float32"`, and `annotation_alias="float"`.

| `WorkspaceEstimate` field | Meaning |
|---|---|
| `required_bytes: int` | Calculated native workspace capacity |
| `categories: tuple[tuple[str, int], ...]` | Itemized capacity in bytes |
| `estimate: str` | Estimate status from the reservation planner |

### Arrow execution and failure summaries

| `ValidationReport` field | Meaning |
|---|---|
| `requested_workers: int` | Accepted worker ceiling, always 1 for row operations |
| `effective_workers: int \| None` | Largest planned partition count for flat Arrow, or 1 for a nonempty serial scan. Empty inputs report 0. Legacy manually constructed reports can omit it. |
| `simd_backends: tuple[str, ...]` | Distinct selected Arrow kernels, in the order `portable`, `neon`, `avx2`. An empty tuple means no Arrow kernel ran. |
| `failure_summary: tuple[FailureCount, ...] \| None` | Grouped counts, enabled with `summarize=True`. Disabled reports carry `None`. |

Phase 0.3 appends the new fields after the existing positional fields. Report representation includes them. Worker and backend metadata are excluded from dataclass equality. Equality still includes managed capacity and the optional summary.

Pickled reports and workspace estimates from 0.2.0 load with their original fields and the defaults for the new fields.

A `FailureCount` has `field_index: int | None`, `field: str | None`, `code: str`, and `count: int`. Entries contain only nonzero counts, ordered by declaration index and then code. Non-field issues use `None` for both index and name and appear last, ordered by code. Nested declared failures and item predicate findings group by top-level field. Group order and bounds findings and row predicate findings group under `None` by code. Rule IDs do not split summary entries. Extra keys and invalid keys group under `None` at every depth. The sum of the group counts equals `error_count` at every cap. A valid summary-enabled report carries an empty tuple. Use [memory, limits and diagnostics](guide/RESOURCES.md#exact-failure-summaries) for examples.

| `WorkspaceEstimate` field | Meaning |
|---|---|
| `requested_workers: int` | Accepted worker ceiling |
| `effective_workers_upper_bound: int` | Maximum partition count covered by the reservation |
| `worker_assumptions: tuple[str, ...]` | Conditions used to derive the bound |

### Workspace estimate statuses

| `WorkspaceEstimate.estimate` | Reservation described |
|---|---|
| `exact_for_matching_declared_schemas` | Serial Arrow capacity for matching inputs. A metadata mismatch can need additional managed diagnostic space. |
| `conservative_for_requested_workers` | Arrow capacity for the requested worker ceiling. Actual partition planning can use fewer workers. |
| `exact_for_reserved_rust_vectors` | Reserved native capacity for the selected Python-record mode. Returned Python objects use separate memory. |
| `exact_for_nested_serial_traversal` | Nested Arrow capacity for matching schemas, including traversal and schema comparison. A name mismatch can require extra scratch. |
| `exact_for_reserved_nested_vectors` | Reserved native capacity for the selected nested Python record mode. |
| `exact_for_reserved_json_vectors` | Reserved native JSON parser and diagnostic capacity, plus mode-specific output scratch or nested member spans and path storage. Returned Python objects use separate memory. |

## Diagnostic codes

Rows are ordered globally. Within each object, declared fields are visited in declaration order, then unexpected keys in input order. Lists are visited in index order after their length check. A failing scalar receives at most one primary code. A present nullable null bypasses rules and descendant checks.

| Validation code | Condition |
|---|---|
| `invalid_row` | Record is not an exact dictionary (no field checks) |
| `missing_field` | Declared key absent, including a nullable key |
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
| `extra_field` | Unexpected exact string key |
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

Coercion validates token grammar before interpreting numeric value, then finite/range/precision rules before declared constraints. For overlapping declared constraints, lower and upper bounds precede equality, inequality, then divisibility. A physical Arrow type mismatch produces a schema issue. Malformed text buffers raise `UnsupportedInputError`. See the [primary-code order](phases/0.5.md#5-diagnostics-execution-and-workspace) for combined text and binary rules.

| Schema code | Condition |
|---|---|
| `duplicate_field` | Repeated source name |
| `missing_field` | Declared source name absent |
| `extra_field` | Unexpected source name |
| `field_order` | Relative ordering of unique common fields differs |
| `physical_type` | Source child's physical type differs or is unsupported |

The table's name and order codes apply to top-level fields. Below a top-level field, a missing, extra, duplicate, or reordered struct child produces one `physical_type` issue for the enclosing field, as does a mismatched child type. Inspect `expected_type` and `actual_type` for the nested layouts. [Nested schema troubleshooting](guide/TROUBLESHOOTING.md#schemamismatcherror-or-an-invalid-schemareport)

Metadata issues appear in the table's order. Duplicates and extras follow source order. Missing fields, order mismatches, and type mismatches follow declaration order within each code. Reports may contain independent issues for the same field.

## Exceptions

All package-defined exceptions derive from `LicaniusError`. Ordinary invalid values return reports; exceptions indicate a failed operation or an explicit raising request.

| Exception | Meaning and attributes |
|---|---|
| `SchemaError` (also `ValueError`) | Unsupported or inconsistent schema declaration |
| `InvalidOptionError` (also `ValueError`) | Invalid option or checked size calculation |
| `UnsupportedInputError` | Unsupported source or representation, including a cycle encountered during Python record traversal |
| `UnsupportedOperationError` (subclass of `UnsupportedInputError`) | Capability gap raised by metadata checks, workspace estimates, or the explicit raising helper. Carries `report: ValidationReport`. |
| `SchemaMismatchError` (subclass of `UnsupportedInputError`) | Readable incompatible Arrow data schema; `report: SchemaReport` |
| `MemoryBudgetError` (also `MemoryError`) | Managed reservation exceeds budget; `required_bytes: int \| None`, `budget_bytes: int` |
| `CountOverflowError` (also `OverflowError`) | Exact count exceeded its supported native range |
| `ProducerError` | Export, iterator or stream callback failure; inspect the chained cause when available |
| `LimitExceededError` | Source has more items than allowed; `limit_name: str`, `limit: int` |
| `JsonDocumentError` (also `ValueError`) | JSON syntax, framing, UTF-8, duplicate-key or trailing-input failure; `code: str`, `byte_offset: int` |
| `ValidationError` | Explicit raising helper; `report: ValidationReport` |

`JsonDocumentError` also exposes stable `code` and zero-based `byte_offset` attributes. Native allocation failures and interpreter interruptions may propagate standard Python exceptions. No partial success report is returned for failed operations.

In 0.3.0, `SchemaMismatchError`, `MemoryBudgetError`, `LimitExceededError`, and `ValidationError` preserve their structured attributes when serialized through Python process pools.

## Text and binary

Use `str` or `Utf8` for Arrow UTF-8, and `bytes` or `Binary` for Arrow binary. `LargeUtf8` and `LargeBinary` select signed 64-bit offsets. On Python record paths the types accept exact `str` and `bytes`, respectively. Use the same validation methods and worker settings.

```python
from typing import Annotated
from licanius import ExactLength, MaxByteLength, NonEmptyStr, OneOf, ValidationModel

class Event(ValidationModel):
    name: Annotated[NonEmptyStr, MaxByteLength(128)]
    digest: Annotated[bytes, ExactLength(32)]
    status: Annotated[str, OneOf("new", "done")]

assert Event.compile().validate_row({
    "name": "Imported",
    "digest": b"0" * 32,
    "status": "new",
}).valid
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

Use the [input matrix](guide/INPUTS.md) for 0.12.2. The [roadmap](../ROADMAP.md) and [engineering contract](CONTRACT.md) describe proposed coverage.
