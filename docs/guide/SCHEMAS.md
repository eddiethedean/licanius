# Define schemas

Licanius schemas describe data that already exists. They do not construct model instances, supply defaults, or infer types from input. Define a direct subclass of `ValidationModel`, then compile once and reuse the resulting schema.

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

## Supported types

See the [released input matrix](INPUTS.md#supported-inputs-and-types) for JSON tokens, source framing, and unsupported layouts.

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

Unsigned values range from 0 to `2**width - 1`; signed values from `-2**(width-1)` to `2**(width-1)-1`. Strict validation never substitutes `bool` for an integer or `int` for a float; subclasses are not accepted. Python `0.5` is representable in Float32; `0.1` is not. NaN and infinity are invalid. Arrow Float32 values already have the declared physical representation.

## Arrow storage

Scalar fields use flat Arrow storage by default. Text and binary support flat offset-based layouts. Add `Dictionary(index_type)` or `RunEndEncoded(run_end_type)` inside `Annotated` to require an encoded column. These markers apply to fixed-width scalar fields. The declaration fixes the encoding, integer key or run-end width, and scalar value type. Python record methods validate the declared scalar values. [Encoded Arrow examples](ARROW.md#encoded-columns)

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

Compiled schemas are immutable and cached per model class. If you change declarations or their referenced types, call `Model.clear_schema_cache()` before compiling again; previously compiled objects remain snapshots. Validation models cannot be instantiated as data objects, and field defaults, model inheritance beyond the base, arbitrary unions and nested structures are outside the supported schema shapes.

Next steps include [Arrow validation](ARROW.md), [Python records](ROWS.md), [flat JSON](JSON.md), and the [API reference](../API.md).
