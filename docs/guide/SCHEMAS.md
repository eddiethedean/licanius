# Define schemas

Licanius schemas describe data that already exists. They do not construct model instances, supply defaults, or infer types from input. Define a subclass of `ValidationModel`, then compile once and reuse the resulting schema.

<!-- typecheck -->
```python
import licanius as lc
from typing import Annotated
from licanius import Alias, Ge, Le, PositiveFloat, UInt8, UInt64, ValidationModel

class Employee(ValidationModel):
    id: Annotated[UInt64, Alias("Employee ID")]
    age: Annotated[UInt8, Ge(18), Le(120)]
    salary: PositiveFloat | None
    active: bool

schema = Employee.compile()
assert Employee.compile() is schema
assert lc.records.read_one({"Employee ID": 1, "age": 30, "salary": None, "active": True}).validate(schema).valid
assert not lc.records.read_one({"Employee ID": 1, "age": 30, "active": True}).validate(schema).valid
```

Scalar constraints apply to individual fields. Use [typed predicates](PREDICATES.md) to compare two fields within one row or list item. Use [dataset rules](DATASETS.md) to compare adjacent rows or check groups in an ordered Arrow input.

## Share fields with inheritance

Declare shared fields once on a `ValidationModel`. A subclass inherits each field's type, nullability, constraints, external name and Arrow storage. New fields follow the inherited fields. To change a field, annotate it again in the subclass.

### Specialize a nested record

Install the [JSON extra](INSTALL.md#raw-json) to run both the records and JSON checks. In this envelope, the header can have a null sequence number. Each payment must have a sequence number and a nonnegative amount. Both use the literal key `"account.id"`.

<!-- typecheck -->
```python
import json
from typing import Annotated

import licanius as lc


class AccountEvent(lc.ValidationModel):
    account: Annotated[lc.UInt64, lc.Alias("account.id")]


class Header(AccountEvent):
    sequence: lc.UInt64 | None


class Payment(AccountEvent):
    sequence: lc.UInt64
    cents: lc.NonNegativeInt


class Envelope(lc.ValidationModel):
    header: Header
    payments: list[Payment]


assert Payment.compile().fields == ("account", "sequence", "cents")
schema = Envelope.compile()
row = {
    "header": {"account.id": 9, "sequence": None},
    "payments": [{"account.id": 9, "sequence": None, "cents": 25}],
}
for report in (lc.records.read_one(row).validate(schema), lc.json.read(json.dumps([row]).encode()).validate(schema)):
    issue, = report.errors
    assert issue.path == ("payments", 0, "sequence")
    assert issue.code == "null_not_allowed"
```

The annotation selects the exact schema. Licanius checks the header against `Header` and every list item against `Payment`. Changing the payment's sequence to `1` makes the whole envelope valid. Both schemas require the `sequence` key.

**An override replaces the entire annotation in place.** For example, overriding `account` with `account: lc.UInt64` changes the expected key to `"account"`. To add a lower bound and keep the alias, write `account: Annotated[lc.UInt64, lc.Alias("account.id"), lc.Ge(1)]`.

### Combine models and exclude fields

Two source systems describe an account differently. The combined schema below uses the numeric ID from `Account` and keeps the source label from `Feed`. The public export drops the region.

<!-- typecheck -->
```python
from typing import Annotated

import licanius as lc


class Account(lc.ValidationModel):
    id: Annotated[int, lc.Alias("account.id"), lc.Ge(1)]
    region: str


class Feed(lc.ValidationModel):
    id: Annotated[int, lc.Alias("feed.id")]
    source: str


class ImportedAccount(Account, Feed):
    active: bool


class PublicAccount(ImportedAccount, project={"region": lc.exclude()}):
    pass


class RegionalAccount(PublicAccount, project={"region": lc.extend(from_=ImportedAccount)}):
    pass


schema = ImportedAccount.compile()
assert schema.fields == ("id", "source", "region", "active")
row = {"account.id": 7, "source": "billing", "region": "west", "active": True}
assert lc.records.read_one(row).validate(schema).valid
assert not lc.records.read_one({**row, "account.id": 0}).validate(schema).valid
assert PublicAccount.compile().fields == ("id", "source", "active")
assert RegionalAccount.compile().fields == schema.fields
```

- **Order** follows Python's method resolution order (MRO) in reverse. Here `Feed` contributes `id` and `source` first. `Account` adds `region`, then `ImportedAccount` adds `active`. Each name gets one position.
- **Definition** comes from the declaration that normal Python MRO finds first, unless the child overrides it. Here `Account` supplies the integer type, alias and bound for `id`.
- **Exclusion** removes `region` from the public schema and reserves its position. Naming `ImportedAccount` in `extend(from_=...)` restores `region` before `active`.

### Compile a subclass with rules

Use Python field names for [predicates](PREDICATES.md) and [ordered dataset rules](DATASETS.md#reconcile-account-events). For the ID above, use `lc.FieldRef("id")` even though the data spells it `"account.id"`. Pass rules to the specific `compile()` call that needs them. Compiling a parent with rules leaves the subclass's default schema unchanged.

See the [inheritance reference](../API.md#model-inheritance) for declaration scope and [troubleshooting](TROUBLESHOOTING.md#a-subclass-fails-to-compile-or-expects-a-different-key) for alias and shadowing errors.

## Supported types

See the [input matrix](INPUTS.md#supported-inputs-and-types) for JSON tokens, source framing, and unsupported layouts. The [exact representation table](../phases/0.8.md#2-declarations-and-exact-domains) covers dates, times, timestamps, durations, calendar intervals, and fixed-scale decimals.

| Annotation | Arrow physical representation | Strict Python value |
|---|---|---|
| `UInt8`, `UInt16`, `UInt32`, `UInt64` | uint8/16/32/64 | Exact `int`, unsigned width |
| `Int8`, `Int16`, `Int32`, `Int64` | int8/16/32/64 | Exact `int`, signed width |
| `lc.arrow.Null` | Null, with no value buffer | Arrow only |
| `lc.arrow.Float16` | Finite binary16 | Arrow only |
| `Annotated[bytes, lc.arrow.FixedSizeBinary(n)]` | Exactly `n` bytes per value, including width zero | Arrow only |
| `lc.arrow.BinaryView`, `lc.arrow.Utf8View` | Binary view or UTF-8 view, respectively | Arrow only |
| `Float32`, `Float64` | float32/64 | Exact finite `float`; Float32 must round-trip losslessly |
| `Bool` | boolean (bit-packed) | Exact `bool` |
| `str`, `Utf8` | UTF-8, 32-bit offsets | Exact `str` with Unicode scalar values |
| `lc.arrow.LargeUtf8` | UTF-8, 64-bit offsets | Exact `str` with Unicode scalar values |
| `bytes`, `Binary` | Binary, 32-bit offsets | Exact `bytes` |
| `lc.arrow.LargeBinary` | Binary, 64-bit offsets | Exact `bytes` |
| `int`, `float`, `bool` | int64, float64, boolean | Aliases for `Int64`, `Float64`, `Bool` |
| `Annotated[Decimal, lc.Decimal(precision=p, scale=s)]` | Decimal128 (p ≤ 38) or Decimal256 | Exact finite `decimal.Decimal` with exponent `-s` |
| Nested `ValidationModel` or required-key `TypedDict` | Struct | Exact `dict` |
| `list[T]` | Standard List with signed 32-bit offsets | Exact `list` |
| [Canonical extensions](ARROW.md#canonical-extensions) (0.20 development) | `lc.arrow.Uuid`, `Bool8`, `Json`, `Opaque`, `FixedShapeTensor`, `VariableShapeTensor` and `TimestampWithOffset` require matching markers and storage | Strict CPU Arrow checks only |

For large, fixed-size or view lists, maps and unions, use the [exact Arrow declarations](../API.md#arrow-collections). These seven layouts support strict Arrow validation and schema checks only.

The five Arrow-only layouts introduced in 0.17 support strict checks on top-level fields, struct children and standard list items. They cannot appear in normalized output. See [layout examples](ARROW.md#text-and-binary-columns) and [conversion from UTF-8 views](ARROW.md#explicit-arrow-text-conversion).

Arrow-specific declarations need a model derived from `lc.arrow.Model`. Install the Arrow adapter to read Arrow inputs. The base installation can validate compatible logical values in Python records. The [direct adapter installation](INSTALL.md#use-a-direct-arrow-producer) also provides these declarations. Unsigned values range from 0 to `2**width - 1`; signed values from `-2**(width-1)` to `2**(width-1)-1`. Strict validation never substitutes `bool` for an integer or `int` for a float; subclasses are not accepted. Python `0.5` is representable in Float32; `0.1` is not. NaN and infinity are invalid. Arrow Float32 values already have the declared physical representation.

## Nested models and lists

Use a `ValidationModel` or a required-key `TypedDict` as a field or list-item annotation. Nested declarations can share definitions and use acyclic forward references. A `TypedDict` can inherit required keys or mark keys explicitly with `Required[T]`. Every effective key must be required.

Both `typing.TypedDict` and `typing_extensions.TypedDict` work in annotations and in `lc.Struct()`.

If a deferred annotation refers to a function-local type, bind that type in the function that declares your `ValidationModel` and compile the model while that invocation is active. You can return and reuse the compiled schema. Annotations that only need class, module, or builtin names can also compile after the function returns.

Call `super().__init_subclass__()` from custom subclass hooks so Licanius can record where subclasses are declared. For a function-local model declared without that record, Licanius raises `SchemaError` if any annotation still needs resolution. Evaluated field types can compile without a scope record.

For a `ValidationModel` nested inside a module-level class, you can compile deferred annotations while the enclosing class body or its `__init_subclass__` hook is running, or while the original classes are still bound under their declaration names. When a decorator copies an enclosing class, as `@dataclass(slots=True)` does, deferred annotations can still resolve names independent of the enclosing scope when the original class is available at the time of copying. Use evaluated field types or reuse a compiled schema if the original enclosing bindings cannot be verified.

Declare class-based `TypedDict` schemas with deferred annotations directly at module scope. A `TypedDict` nested inside another class requires evaluated field types for any fields used in the compiled schema, including fields inherited by a subclass. Use evaluated field types if Python leaves the original bases unavailable, as can happen for inherited declarations on CPython 3.11. The functional form always requires evaluated field types, including list items and inherited fields. Use `TypedDict("Entry", {"values": list[LocalType]})`. A string reference such as `list["LocalType"]` raises `SchemaError` because the constructor does not retain the declaration scope.

<!-- typecheck -->
```python
import licanius as lc
from typing import Annotated, TypedDict

from licanius import Alias, MaxLength, PositiveInt, ValidationModel


class Item(TypedDict):
    quantity: PositiveInt


class Order(ValidationModel):
    line_items: Annotated[list[Item | None], Alias("lineItems"), MaxLength(2)]


report = lc.records.read_one({"lineItems": [None, {"quantity": 0}]}).validate(Order.compile())
issue, = report.errors
assert issue.path == ("line_items", 1, "quantity")
assert issue.code == "lower_bound"
```

- Use `list[T | None]` for nullable items and `list[T] | None` for a nullable list. Every declared object key must be present.
- Apply `MinLength`, `MaxLength`, and `ExactLength` to the list dimension they annotate. A list's length includes null items. Licanius checks list length before checking its accessible items.
- Use `Alias` for an external key on any `ValidationModel` field. A `TypedDict` uses its declared key as the external key.
- A declaration supports up to 16 logical container levels, with the root at level one, and 4,096 schema entries across definitions and declaration edges. An Arrow map consumes two levels, one for the list of entries and one for the entry struct. A list or union consumes one level. Recursive declarations, optional `TypedDict` keys, and container subclasses are unsupported.

[Python records](ROWS.md#nested-records) · [Nested Arrow layouts](ARROW.md#nested-structs-and-lists) · [JSON framing and limits](JSON.md#framing-and-resource-limits)

## Arrow storage

Use `lc.arrow.Model` and attach one storage marker inside `Annotated` to the field or item that carries the encoding. `lc.arrow.Dictionary(lc.UInt16)` fixes the index width and signedness. `lc.arrow.RunEndEncoded(lc.Int32)` fixes the run-end width. Combine adjacent layers with `lc.arrow.EncodingChain` in outermost-first order. Text, binary, temporal, interval and decimal fields retain their declared logical parameters. New compositions require strict Arrow validation or schema checks. Each layer and each use of a shared definition counts toward the expanded 4,096-entry limit. [Encoded Arrow examples](ARROW.md#encoded-columns)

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
| `Alias(name)` | Exact external Arrow column or Python dictionary key |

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
| `Email()`, `Url()`, `Uuid()` | Offline checks of the supported ASCII syntax. `Uuid()` checks text. [`lc.arrow.Uuid`](ARROW.md#canonical-extensions) requires a tagged 16-byte field. |

The string `"é"` has one code point and two UTF-8 bytes. The visually similar `"e\u0301"` has two code points and three bytes. Licanius keeps both representations as supplied. `NonEmptyStr` accepts a string containing only spaces. Add `NotBlank()` to require a non-whitespace code point.

Regex uses Rust syntax, rejects backreferences and look-around, and checks at most 64 KiB of UTF-8 input per value. A longer value reaching the regex rule yields `pattern_input_too_long`. Enum membership expects the underlying scalar, such as `"active"` for a `StrEnum`. Declare nullability independently of membership. The offline formats check syntax and leave values unchanged. [Regex semantics](../phases/0.5.md#3-length-text-and-regex-rules) · [Membership and format syntax](../phases/0.5.md#4-membership-and-offline-formats)

This example checks an account handle, stored status, and binary digest together.

<!-- typecheck -->
```python
from typing import Annotated

import licanius as lc

class Account(lc.ValidationModel):
    handle: Annotated[str, lc.MaxByteLength(32), lc.Pattern(r"[a-z][a-z0-9_]*", mode="full")]
    status: Annotated[str, lc.OneOf("active", "paused")]
    digest: Annotated[bytes, lc.ExactLength(32)]

report = lc.records.read([
    {"handle": "ops_1", "status": "active", "digest": b"x" * 32},
    {"handle": "ops_2", "status": "unknown", "digest": b"x" * 32},
]).validate(Account.compile(), options=lc.ValidationOptions(max_errors=1, summarize=True))
assert report.error_count == 1
assert report.errors[0].code == "not_in_set"
```

## Aliases, extra keys and field declarations

`Alias` names the external key or column. By default only that spelling matches. Add other accepted spellings with `accept=`, or set `allow_name=True` to also accept the Python name. A Python name that isn't accepted reports `forbidden_name`. Rules, `FieldRef`, `formats`, `text_sources` and report paths always use Python names.

Pass `extra="ignore"` in the class header to skip undeclared keys instead of reporting `extra_field`. `normalize` drops them, and keys its output by Python name unless you pass `names="alias"`.

A field can also be declared as `name: lc.Field = descriptor`. `lc.Int64().where(rule, ...)` adds rules to a descriptor. In a subclass, use `project=` with Python field names. `lc.extend(rule, ...)` keeps an inherited declaration and adds rules. `lc.exclude()` removes an inherited field from the compiled schema.

<!-- typecheck -->
```python
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel, extra="ignore"):
    order_id: Annotated[int, lc.Alias("orderId", accept=("order-id",))]
    quantity: lc.Field = lc.Int64().where(lc.Ge(1))
    note: Annotated[str, lc.Alias("Note", allow_name=True)]


reader = lc.records.read([
    {"orderId": 1, "quantity": 2, "Note": "a", "trace": "x"},
    {"order-id": 2, "quantity": 3, "note": "b"},
])
assert reader.validate(Order).valid
_, rows = reader.normalize(Order)
assert rows is not None
assert rows[1] == {"order_id": 2, "quantity": 3, "note": "b"}
_, aliased = reader.normalize(Order, names="alias")
assert aliased is not None
assert aliased[1] == {"orderId": 2, "quantity": 3, "Note": "b"}

issue, = lc.records.read_one({"order_id": 3, "quantity": 1, "note": "c"}).validate(Order).errors
assert (issue.code, issue.field) == ("forbidden_name", "order_id")


class BulkOrder(Order, project={
    "quantity": lc.extend(lc.Ge(10)),
    "note": lc.exclude(),
}):
    pass


assert BulkOrder.compile().fields == ("order_id", "quantity")
issue, = lc.records.read_one({"orderId": 4, "quantity": 5}).validate(BulkOrder).errors
assert (issue.field, issue.code) == ("quantity", "lower_bound")
```

## Names, nullability, and cache

Every declared field is required, including nullable fields. `Alias("Employee ID")` changes the expected source name, not the original data. Source names must be nonempty, valid UTF-8, and unique. Use `Alias` directly in annotations. Its subclasses raise `SchemaError` during compilation. Arrow columns follow declaration order; Python dictionary order does not affect acceptance.

Compiled schemas are immutable. The default schema is cached per model class. Compiling with a nonempty `predicates` or `dataset_rules` tuple creates a separate snapshot. Reuse that snapshot for validation. If you edit a shared declaration or referenced type, call `Model.clear_schema_cache()` on each affected model before recompiling, including subclasses and enclosing models. Previously compiled objects keep their original behavior. Validation models cannot be instantiated as data objects, and field defaults, generic models, unrelated mixins and arbitrary unions are unsupported.

Next steps include [Arrow validation](ARROW.md), [Python records](ROWS.md), [flat JSON](JSON.md), and the [API reference](../API.md).
