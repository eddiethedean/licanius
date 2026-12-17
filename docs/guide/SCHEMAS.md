# Define schemas

Licanius schemas describe data that already exists. They do not construct model instances, supply defaults, or infer types from input. Define a subclass of `ValidationModel`, then compile once and reuse the resulting schema.

```python
from typing import Annotated
from licanius import Column, Ge, Le, PositiveFloat, UInt8, UInt64, ValidationModel

class Employee(ValidationModel):
    id: Annotated[UInt64, Column("Employee ID")]
    age: Annotated[UInt8, Ge(18), Le(120)]
    salary: PositiveFloat | None
    active: bool

schema = Employee.compile()
assert Employee.compile() is schema
assert schema.validate_row({"Employee ID": 1, "age": 30, "salary": None, "active": True}).valid
assert not schema.validate_row({"Employee ID": 1, "age": 30, "active": True}).valid
```

Scalar constraints apply to individual fields. Use [typed predicates](PREDICATES.md) to compare two fields within one row or list item. Use [dataset rules](DATASETS.md) to compare adjacent rows or check groups in an ordered Arrow input.

## Share fields with inheritance

Subclass an existing schema to add fields or specialize their declarations.

```python
from typing import Annotated
from licanius import Column, Ge, UInt64, ValidationModel

class AccountEvent(ValidationModel):
    account: Annotated[UInt64, Column("account.id")]
    sequence: UInt64 | None

class Payment(AccountEvent):
    sequence: UInt64
    cents: Annotated[int, Ge(0)]

schema = Payment.compile()
assert schema.fields == ("account", "sequence", "cents")
assert schema.validate_row({"account.id": 9, "sequence": 1, "cents": 25}).valid
```

Inherited fields keep their positions and metadata. An override keeps the position and replaces the entire annotation. Repeat any alias or constraint you want to retain. Use `ClassVar` to exclude a field, including when wrapped in `Annotated`. A descendant can restore it with a new annotation in the original position. New fields append in declaration order for a single base. For multiple bases, field order follows reverse Python method resolution order and the first direct base exposing a field supplies its inherited definition. See the exact precedence rules and examples in the [Phase 0.11 contract](../phases/0.11.md#field-resolution).

Each annotation resolves in the scope of the class that declares it. Compile while the declaring function is active if a field depends on a local binding. All ancestor annotations must resolve, including those replaced in the child. An unannotated value, method or descriptor that shadows an inherited field raises `SchemaError`, including a conflict between bases.

A subclass can serve as a nested struct or list item. A field typed as the base uses the base schema. Pass predicates and ordered dataset rules to the compilation that uses them. Each model has its own cache. After editing a shared annotation, clear the cache of each model you plan to recompile, including enclosing models.

## Supported types

See the [input matrix](INPUTS.md#supported-inputs-and-types) for JSON tokens, source framing, and unsupported layouts. The [exact representation table](../phases/0.8.md#2-declarations-and-exact-domains) covers dates, times, timestamps, durations, calendar intervals, and fixed-scale decimals.

| Annotation | Arrow physical representation | Strict Python value |
|---|---|---|
| `UInt8`, `UInt16`, `UInt32`, `UInt64` | uint8/16/32/64 | Exact `int`, unsigned width |
| `Int8`, `Int16`, `Int32`, `Int64` | int8/16/32/64 | Exact `int`, signed width |
| `Float32`, `Float64` | float32/64 | Exact finite `float`; Float32 must round-trip losslessly |
| `Bool` | boolean (bit-packed) | Exact `bool` |
| `str`, `Utf8` | UTF-8, 32-bit offsets | Exact `str` with Unicode scalar values |
| `LargeUtf8` | UTF-8, 64-bit offsets | Exact `str` with Unicode scalar values |
| `bytes`, `Binary` | Binary, 32-bit offsets | Exact `bytes` |
| `LargeBinary` | Binary, 64-bit offsets | Exact `bytes` |
| `int`, `float`, `bool` | int64, float64, boolean | Aliases for `Int64`, `Float64`, `Bool` |
| Nested `ValidationModel` or required-key `TypedDict` | Struct | Exact `dict` |
| `list[T]` | Standard List with signed 32-bit offsets | Exact `list` |

Unsigned values range from 0 to `2**width - 1`; signed values from `-2**(width-1)` to `2**(width-1)-1`. Strict validation never substitutes `bool` for an integer or `int` for a float; subclasses are not accepted. Python `0.5` is representable in Float32; `0.1` is not. NaN and infinity are invalid. Arrow Float32 values already have the declared physical representation.

## Nested models and lists

Use a `ValidationModel` or a required-key `TypedDict` as a field or list-item annotation. Nested declarations can share definitions and use acyclic forward references. A `TypedDict` can inherit required keys or mark keys explicitly with `Required[T]`. Every effective key must be required.

If a deferred annotation refers to a function-local type, bind that type in the function that declares your `ValidationModel` and compile the model while that invocation is active. You can return and reuse the compiled schema. Annotations that only need class, module, or builtin names can also compile after the function returns.

For a `ValidationModel` nested inside a module-level class, you can compile deferred annotations while the enclosing class body or its `__init_subclass__` hook is running, or while the original classes are still bound under their declaration names. When a decorator copies an enclosing class, as `@dataclass(slots=True)` does, deferred annotations can still resolve names independent of the enclosing scope when the original class is available at the time of copying. Use evaluated field types or reuse a compiled schema if the original enclosing bindings cannot be verified.

Declare class-based `TypedDict` schemas with deferred annotations directly at module scope. A `TypedDict` nested inside another class requires evaluated field types for any fields used in the compiled schema, including fields inherited by a subclass. Use evaluated field types if Python leaves the original bases unavailable, as can happen for inherited declarations on CPython 3.11. The functional form always requires evaluated field types, including list items and inherited fields. Use `TypedDict("Entry", {"values": list[LocalType]})`. A string reference such as `list["LocalType"]` raises `SchemaError` because the constructor does not retain the declaration scope.

```python
from typing import Annotated, TypedDict

from licanius import Column, MaxLength, PositiveInt, ValidationModel


class Item(TypedDict):
    quantity: PositiveInt


class Order(ValidationModel):
    line_items: Annotated[list[Item | None], Column("lineItems"), MaxLength(2)]


report = Order.compile().validate_row({"lineItems": [None, {"quantity": 0}]})
issue, = report.errors
assert issue.path == ("lineItems", 1, "quantity")
assert issue.code == "lower_bound"
```

- Use `list[T | None]` for nullable items and `list[T] | None` for a nullable list. Every declared object key must be present.
- Apply `MinLength`, `MaxLength`, and `ExactLength` to the list dimension they annotate. A list's length includes null items. Licanius checks list length before checking its accessible items.
- Use `Column` for an external key on any `ValidationModel` field. A `TypedDict` uses its declared key as the external key.
- A declaration supports up to 16 logical container levels, with the root at level one, and 4,096 schema entries across definitions and declaration edges. Recursive declarations, optional `TypedDict` keys, and container subclasses are unsupported.

[Python records](ROWS.md#nested-records) · [Nested Arrow layouts](ARROW.md#nested-structs-and-lists) · [JSON framing and limits](JSON.md#framing-and-resource-limits)

## Arrow storage

Scalar fields use flat Arrow storage by default. Text and binary support flat offset-based layouts. Add `Dictionary(index_type)` or `RunEndEncoded(run_end_type)` inside `Annotated` to require an encoded column. These markers apply to flat integer, float, and Boolean fields. Temporal, calendar interval, and decimal fields require unencoded Arrow storage. The declaration fixes the encoding, integer key or run-end width, and scalar value type. Python record methods validate the declared scalar values. [Encoded Arrow examples](ARROW.md#encoded-columns)

## Constraints

Use `typing.Annotated` to combine rules. Constraints run against the declared representation, or against an explicitly converted value when coercion is enabled.

| Rule | Meaning |
|---|---|
| `Gt(x)`, `Ge(x)` | Greater than / greater than or equal to `x` |
| `Lt(x)`, `Le(x)` | Less than / less than or equal to `x` |
| `Range(lo, hi)` | Inclusive lower and upper bounds |
| `Min(x)`, `Max(x)` | Inclusive aliases for `Ge(x)` and `Le(x)` |
| `Eq(x)`, `Ne(x)` | Exact equality / inequality |
| `MultipleOf(x)` | Exact divisibility by a strictly positive value |
| `Nullable()` | Allow a present null (also `T | None` or `Optional[T]`) |
| `Column(name)` | Exact external Arrow column or Python dictionary key |

`PositiveInt`, `NegativeInt`, `NonNegativeInt`, and `NonPositiveInt` expand to `Int64` plus a zero bound. Their `Float` counterparts expand to `Float64`. Further rules may be combined with these aliases. Boolean fields support `Eq`, `Ne`, and `OneOf`, plus nullability. Numeric endpoints must be representable in the target width, and integer endpoints must be exact integers. Repeated bounds intersect and identical rules normalize. Each field supports one distinct rule of each kind among `Eq`, `Ne`, and `MultipleOf`.

Compilation raises `SchemaError` for empty representable intervals, an `Eq` that conflicts with a bound, `Ne`, or `MultipleOf`, and a singleton interval excluded by `Ne` or `MultipleOf`. Validation enforces all compiled rules. For example, `UInt8` with `Range(1, 2)` and `MultipleOf(3)` compiles, then rejects every input value.

!!! note "Floating-point divisibility"
    `MultipleOf` evaluates exact represented binary values, without tolerance. Float64 `0.3` is not a multiple of `0.1`, but `0.5` is a multiple of `0.25`.

### Text, binary, and membership

| Rule | Meaning |
|---|---|
| `MinLength(n)`, `MaxLength(n)`, `ExactLength(n)` | Length in Unicode code points for text and octets for binary |
| `MinByteLength(n)`, `MaxByteLength(n)`, `ExactByteLength(n)` | Length in UTF-8 bytes for text |
| `NonEmptyStr`, `NotBlank()` | At least one code point, or at least one non-whitespace code point, respectively |
| `StartsWith(s)`, `EndsWith(s)`, `Contains(s)` | Case-sensitive literal matching |
| `Pattern(expr)`, `Pattern(expr, mode="full")` | Rust regex search anywhere, or a match covering the whole string |
| `OneOf(*values)`, `OneOf.from_enum(MyEnum)` | Exact membership of any supported scalar in a declared set |
| `Email()`, `Url()`, `Uuid()` | Offline checks of the supported ASCII syntax |

The string `"é"` has one code point and two UTF-8 bytes. The visually similar `"e\u0301"` has two code points and three bytes. Licanius keeps both representations as supplied. `NonEmptyStr` accepts a string containing only spaces. Add `NotBlank()` to require a non-whitespace code point.

Regex uses Rust syntax, rejects backreferences and look-around, and checks at most 64 KiB of UTF-8 input per value. A longer value reaching the regex rule yields `pattern_input_too_long`. Enum membership expects the underlying scalar, such as `"active"` for a `StrEnum`. Declare nullability independently of membership. The offline formats check syntax and leave values unchanged. [Regex semantics](../phases/0.5.md#3-length-text-and-regex-rules) · [Membership and format syntax](../phases/0.5.md#4-membership-and-offline-formats)

This example checks an account handle, stored status, and binary digest together.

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

## Names, nullability, and cache

Every declared field is required, including nullable fields. `Column("Employee ID")` changes the expected source name, not the original data. Source names must be nonempty, valid UTF-8, and unique. Use `Column` directly in annotations. Its subclasses raise `SchemaError` during compilation. Arrow columns follow declaration order; Python dictionary order does not affect acceptance.

Compiled schemas are immutable. The default schema is cached per model class. Compiling with a nonempty `predicates` or `dataset_rules` tuple creates a separate snapshot. Reuse that snapshot for validation. If you change declarations or their referenced types, call `Model.clear_schema_cache()` before compiling again; previously compiled objects remain snapshots. Validation models cannot be instantiated as data objects, and field defaults, generic models, unrelated mixins and arbitrary unions are unsupported.

Next steps include [Arrow validation](ARROW.md), [Python records](ROWS.md), [flat JSON](JSON.md), and the [API reference](../API.md).
