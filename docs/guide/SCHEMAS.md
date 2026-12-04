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

| Annotation | Arrow physical representation | Strict Python value |
|---|---|---|
| `UInt8`, `UInt16`, `UInt32`, `UInt64` | uint8/16/32/64 | Exact `int`, unsigned width |
| `Int8`, `Int16`, `Int32`, `Int64` | int8/16/32/64 | Exact `int`, signed width |
| `Float32`, `Float64` | float32/64 | Exact finite `float`; Float32 must round-trip losslessly |
| `Bool` | boolean (bit-packed) | Exact `bool` |
| `int`, `float`, `bool` | int64, float64, boolean | Aliases for `Int64`, `Float64`, `Bool` |

Unsigned values range from 0 to `2**width - 1`; signed values from `-2**(width-1)` to `2**(width-1)-1`. Strict validation never substitutes `bool` for an integer or `int` for a float; subclasses are not accepted. Python `0.5` is representable in Float32; `0.1` is not. NaN and infinity are invalid. Arrow Float32 values already have the declared physical representation.

## Arrow storage

Fixed-width scalar fields use flat Arrow storage by default. Add `Dictionary(index_type)` or `RunEndEncoded(run_end_type)` inside `Annotated` to require an encoded column. The declaration fixes its encoding, integer key or run-end width, and scalar value type. Python record methods validate the declared scalar values. [Encoded Arrow examples](ARROW.md#encoded-columns)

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

`PositiveInt`, `NegativeInt`, `NonNegativeInt`, and `NonPositiveInt` expand to `Int64` plus a zero bound. Their `Float` counterparts expand to `Float64`. Further rules may be combined with these aliases. Booleans accept only `Eq`, `Ne`, and nullability as value rules. Numeric endpoints must be representable in the target width, and integer endpoints must be exact integers. Repeated bounds intersect and identical rules normalize. Each field supports one distinct rule of each kind among `Eq`, `Ne`, and `MultipleOf`.

Compilation raises `SchemaError` for empty representable intervals, an `Eq` that conflicts with a bound, `Ne`, or `MultipleOf`, and a singleton interval excluded by `Ne` or `MultipleOf`. Validation enforces all compiled rules. For example, `UInt8` with `Range(1, 2)` and `MultipleOf(3)` compiles, then rejects every input value.

!!! note "Floating-point divisibility"
    `MultipleOf` evaluates exact represented binary values, without tolerance. Float64 `0.3` is not a multiple of `0.1`, but `0.5` is a multiple of `0.25`.

## Names, nullability, and cache

Every declared field is required, including nullable fields. `Column("Employee ID")` changes the expected source name, not the original data. Source names must be nonempty, valid UTF-8, and unique. Use `Column` directly in annotations. Its subclasses raise `SchemaError` during compilation. Arrow columns follow declaration order; Python dictionary order does not affect acceptance.

Compiled schemas are immutable and cached per model class. If you change declarations or their referenced types, call `Model.clear_schema_cache()` before compiling again; previously compiled objects remain snapshots. Validation models cannot be instantiated as data objects, and field defaults, model inheritance beyond the base, arbitrary unions and nested structures are outside the supported schema shapes. String values may be converted to numeric/boolean targets, but declared string fields are not supported yet.

Next: [Arrow validation](ARROW.md), [Python records](ROWS.md), or the [API reference](../API.md).
