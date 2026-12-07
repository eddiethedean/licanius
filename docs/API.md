# API reference

This reference covers published Licanius 0.6.0 plus the Phase 0.7 nested additions in this branch; the 0.7 additions are not released yet. The Arrow and Python row signatures are shared by 0.5.x, 0.4.0, and 0.3.0. Where 0.2.0 differs, use the synchronized version tabs to see its signature. PyArrow is optional and is only needed when you use it as an Arrow producer.

| Task | Method |
|---|---|
| Validate a CPU Arrow table, batch, or stream | [validate_many](#validate_many) |
| Validate one Python record or an iterable | [validate_row](#validate_row) or [validate_rows](#validate_rows) |
| Return normalized Python records | [coerce_rows](#coerce_rows) |
| Validate or normalize a JSON array of records | [validate_json](#validate_json), [coerce_json](#coerce_json) |
| Check Arrow metadata without scanning values | [check_schema](#check_schema) |
| Estimate native capacity before validation | [estimate_workspace](#estimate_workspace) |

Start with the [schema guide](guide/SCHEMAS.md), [Arrow guide](guide/ARROW.md), or [Python record guide](guide/ROWS.md). See the [0.5.0 release notes](releases/0.5.0.md) for upgrade guidance and verification.

## Models and descriptors

| Name | Purpose |
|---|---|
| `ValidationModel` | Base of a direct declarative schema subclass; not a data-model constructor |
| `Model.compile() -> CompiledSchema` | Resolve annotations, compile and cache an immutable schema per class |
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

Annotate a field with another `ValidationModel` or a required-key `TypedDict` to declare a fixed struct. Use `list[T]` for a homogeneous list, including nested lists, nullable items and lists of structs. The same compiled declaration applies to Python records, Arrow batches and nested JSON arrays.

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

Python nested structs require exact built-in dictionaries and lists. Report-only validation preserves their identities; `coerce_rows` copies only changed ancestors and returns no normalized rows if any finding occurs. Nested Arrow structs and standard 32-bit-offset lists are checked recursively, including raw child layouts before import. Nested JSON uses the existing one-array-of-records framing and parser limits. Fixed schemas are limited to 4,096 nodes and 16 logical container levels; JSON framing also retains its depth limit of 32. Recursive declarations, optional TypedDict keys, container subclasses, large lists, alternate list layouts and nested Arrow encodings are unsupported in this phase.

Finding order is row order, then declared field order and list index order. Each `ValidationIssue.path` is a tuple of external string names and zero-based integer indices. A present nullable parent suppresses descendant findings; a list length finding does not suppress item findings. See the [nested model contract](CONTRACT.md#nested-models-07) for the full source and failure rules.

`Model.compile()` takes the class's declarations and returns its cached compiled schema. It raises `SchemaError` when the declarations cannot be compiled. `Model.clear_schema_cache()` takes no arguments and returns `None`. The next call compiles a new snapshot.

```python
assert Reading.compile() is schema
Reading.clear_schema_cache()
assert Reading.compile() is not schema
assert schema.validate_row({"value": 2}).valid
```

## CompiledSchema

Construct using `Model.compile()`. `fields` is the tuple of declared Python field names in declaration order, and `model_name` is the declared class name. The object is immutable.

<div class="lc-api-signatures" markdown="1">

### validate_many

=== "0.5.0 / 0.4.0 / 0.3.0"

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

**Inputs** A compatible CPU Arrow table, record batch, or stream. For nested schemas, struct child names, order and physical types must match recursively; lists use standard 32-bit offsets and may be nested. A one-pass stream is consumed to exhaustion within `max_batches`, which includes empty batches. See [Arrow validation](guide/ARROW.md).

**Returns** A frozen `ValidationReport` with exact issue counts and an ordered detail sample. A completed scan with invalid values has `valid=False`. Use `summarize=True` for grouped counts.

**Raises** `SchemaMismatchError` for readable incompatible schemas, `UnsupportedInputError` for unsupported inputs, `ProducerError` on export or iteration failure, and `LimitExceededError` on excess batches. Resource and option failures are listed under [Exceptions](#exceptions).

**Example**

```python
import pyarrow as pa

table = pa.table({"value": pa.array([2, 0], type=pa.uint64())})
report = schema.validate_many(table, max_errors=0, summarize=True)
assert report.error_count == 1 and report.errors == ()
```

### validate_row

=== "0.5.0 / 0.4.0 / 0.3.0"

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

**Raises** `InvalidOptionError` for invalid options and `MemoryBudgetError` for an insufficient managed workspace budget. See [Exceptions](#exceptions) for other runtime failures.

**Example**

```python
report = schema.validate_row({"value": 0})
assert (report.errors[0].row, report.errors[0].code) == (0, "lower_bound")
```

### validate_rows

=== "0.5.0 / 0.4.0 / 0.3.0"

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

**Raises** `UnsupportedInputError` for an unsupported top-level input, `ProducerError` for an iterator failure, and `LimitExceededError` for excess records. See [Exceptions](#exceptions) for resource and option errors.

**Example**

```python
report = schema.validate_rows(iter(records), max_rows=2, max_errors=1)
assert report.rows_examined == 2 and report.errors[0].row == 1
```

### coerce_rows

=== "0.5.0 / 0.4.0 / 0.3.0"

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

**Returns** `(report, normalized)`. A valid canonical list is returned by identity. If conversion changes values, the result is a new list with copies of changed dictionaries. Invalid records produce `(report, None)`.

**Raises** `UnsupportedInputError` for an unsupported top-level input, `LimitExceededError` for excess records, and `MemoryBudgetError` or `InvalidOptionError` for resource or option failures.

**Example**

```python
report, normalized = schema.coerce_rows([{"value": "2"}])
assert report.valid and normalized == [{"value": 2}]
```

### validate_json

=== "0.6.0"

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

Inputs: One exact built-in `bytes` containing a UTF-8 JSON document whose root is an array of objects. Fields may use flat or supported nested declarations. The source is borrowed for the call. `coerce=True` checks the existing scalar conversions without returning rows. JSON strings, byte subclasses, mutable buffers, memory views, paths and file-like objects are unsupported.

Returns: A `ValidationReport` with zero-based array row indices, exact counts and the deterministic capped prefix. Non-object array elements produce one `invalid_row` finding. Missing keys, nullability, declared value rules and unexpected keys follow the compiled schema. Strict mode is the default.

Raises: `JsonDocumentError` for malformed framing or JSON, invalid UTF-8, duplicate keys or trailing input. It carries `code` and a zero-based `byte_offset`. `LimitExceededError` reports parser ceilings or a caller-supplied `max_rows`; `SchemaError` rejects binary and Arrow encoded descriptors.

### coerce_json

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

Inputs: The same exact `bytes` and schema contract as validate_json. Scalar conversions are enabled.

Returns: (report, normalized). A fully valid document returns new dictionaries in schema order. Any validation finding returns (report, None). The source bytes are never modified, and no staged rows are returned if later framing, syntax, row or limit checks fail.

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

**Raises** `UnsupportedInputError` for unsupported metadata, `ProducerError` for a failed export, and `MemoryBudgetError` or `InvalidOptionError` for resource or option failures.

**Example**

```python
import pyarrow as pa

assert schema.check_schema(pa.schema([("value", pa.uint64())])).valid
```

### estimate_workspace

=== "0.5.0 / 0.4.0 / 0.3.0"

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

**Inputs** Modes `arrow`, `rows`, `rows_coerce`, `rows_output`, `json`, `json_coerce`, `json_output`. Pass the same cap as the intended call. Non-Arrow modes use `workers=1`. JSON report modes reserve parser scratch; `json_output` also reserves native scalar slots for `coerce_json`.

**Returns** A `WorkspaceEstimate` in managed native bytes. Its status describes the reservation assumptions. See [workspace estimate statuses](#workspace-estimate-statuses).

**Raises** `InvalidOptionError` for invalid modes, options, or overflow in a checked capacity calculation.

**Example**

```python
options = {"max_errors": 0, "summarize": True}
estimate = schema.estimate_workspace(mode="rows", **options)
report = schema.validate_rows(records, memory_budget=estimate.required_bytes, **options)
assert report.managed_bytes == estimate.required_bytes
```

See [the Arrow budget example](guide/RESOURCES.md#try-an-arrow-workspace-budget) for a matching budget and a one-byte-short failure.

</div>

### Options and limits

All error caps, byte budgets and finite limits require exact nonnegative Python integers within the native size range. `max_rows` and `max_batches` also accept `None`. `coerce` and `summarize` require exact bools. Arrow worker requests require exact ints from 1 through 64. Estimates for Python row modes require `workers=1`. `max_errors=0` retains no details and counts every issue. For generic sources a limit can consume one extra item without validating it. See [memory and limits](guide/RESOURCES.md).

Since 0.4.0, Arrow detail caps above 1,024 use a single call-wide sample buffer and can still use multiple partitions up to the requested worker ceiling. In 0.3.0, Arrow validation runs serially at these caps.

## Reports and issues

Reports, issues and estimates are frozen dataclasses. Tuples are immutable; no report retains the source data or includes cell values.

| `ValidationReport` field | Meaning |
|---|---|
| `rows_examined: int` | Number of rows examined across the full completed input |
| `error_count: int` | Exact total issues, not just the retained detail count |
| `errors: tuple[ValidationIssue, ...]` | Deterministic prefix of retained details |
| `valid: bool` | True if `error_count == 0` |
| `truncated: bool` | True if `error_count > len(errors)` |
| `managed_bytes: int` | Accounted native workspace capacity in bytes |
| `capacities: tuple[tuple[str, int], ...]` | Itemized managed byte categories |

`str(report)` summarizes `rows_examined`, `error_count`, `retained_errors` (the length of `report.errors`), `truncated`, and `managed_bytes`. Read `report.errors` for the individual retained issues.

**Inputs** `ValidationReport.raise_for_errors()` uses the completed report and takes no arguments.

**Returns** `None` when the report is valid.

**Raises** `ValidationError` containing the same report when the report is invalid.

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
| `field_index: int \| None` | Zero-based declaration index; absent for shape-only issues without a declaration |
| `field: str \| None` | Bounded external source name, if available |
| `code: str` | Stable primary diagnostic code |
| `path: tuple[str \| int, ...]` | Typed external field names and zero-based list indices; empty for root-shape findings |
| `path_truncated: bool` | True when the path contains a shortened prefix |
| `render_path() -> str` | Render external names and indices as `products[1].quantity`. Escaped names use quoted brackets, as in `["a.b"]`. The UTF-8 result fits in 256 bytes, including the ellipsis when shortened. |

For a declared field with a `Column` mapping, use `schema.fields[issue.field_index]` to obtain its Python declaration name. Field display names may be truncated; use indices for unambiguous declared-field identity.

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
| `effective_workers: int \| None` | Largest partition count planned in any nonempty batch. Empty inputs report 0. Legacy manually constructed reports can omit it. |
| `simd_backends: tuple[str, ...]` | Distinct selected Arrow kernels, in the order `portable`, `neon`, `avx2`. An empty tuple means no Arrow kernel ran. |
| `failure_summary: tuple[FailureCount, ...] \| None` | Grouped counts, enabled with `summarize=True`. Disabled reports carry `None`. |

Phase 0.3 appends the new fields after the existing positional fields. Report representation includes them. Worker and backend metadata are excluded from dataclass equality. Equality still includes managed capacity and the optional summary.

Pickled reports and workspace estimates from 0.2.0 load with their original fields and the defaults for the new fields.

A `FailureCount` has `field_index: int | None`, `field: str | None`, `code: str`, and `count: int`. Entries contain only nonzero counts, ordered by declaration index and then code. Non-field issues use `None` for both index and name and appear last, ordered by code. The sum of the group counts equals `error_count` at every cap. A valid summary-enabled report carries an empty tuple. Use [memory, limits and diagnostics](guide/RESOURCES.md#exact-failure-summaries) for examples.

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
| `exact_for_reserved_json_vectors` | Reserved native capacity for flat JSON parser scratch, diagnostics and optional scalar slots. Returned Python objects use separate memory. |

## Diagnostic codes

Declared-field issues are emitted in declaration order for each row, then unexpected-key issues in dictionary insertion order. Rows are ordered globally. A failing field receives at most one primary code; shape issues count separately. A valid present nullable null bypasses scalar rules.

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
| `extra_field` | Unexpected exact string key |
| `invalid_key` | Key is not an exact string; no user-derived key representation |
| `invalid_unicode` | A Python string contains a surrogate code point |
| `min_length`, `max_length` | A code-point length for text or an octet length for binary is outside its bounds |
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

Metadata issues appear in the table's order: duplicates by source index, missing fields by declaration index, extras by source index, then order and type mismatches by declaration index. Reports may contain independent issues for the same field.

## Exceptions

All package-defined exceptions derive from `LicaniusError`. Ordinary invalid values return reports; exceptions indicate a failed operation or an explicit raising request.

| Exception | Meaning and attributes |
|---|---|
| `SchemaError` (also `ValueError`) | Unsupported or inconsistent schema declaration |
| `InvalidOptionError` (also `ValueError`) | Invalid option or checked size calculation |
| `UnsupportedInputError` | Unsupported source or representation |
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

Licanius 0.5.0 supports flat UTF-8 and binary columns with 32- or 64-bit offsets, plus fixed-width numeric and Boolean columns in flat, dictionary-encoded, and run-end-encoded layouts. Python records use the same logical scalar rules and support explicit numeric and Boolean coercion. Both paths support exact optional failure summaries. See the [roadmap](../ROADMAP.md) and [engineering contract](CONTRACT.md) for later phases.
