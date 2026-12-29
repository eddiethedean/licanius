"""Declarations, logical types and constraints for validation models."""

from __future__ import annotations

import datetime as _dt
import decimal as _decimal
import sys
from dataclasses import dataclass, field, fields
from enum import Enum
from typing import (
    TYPE_CHECKING, Annotated, Any, ClassVar, Generic, Literal, Protocol, TypeAlias, cast, overload,
)

from ._canonical import JsonFormat
from ._annotations import _is_typed_dict
from ._errors import SchemaError as SchemaError
from ._field import Field, Nullable as Nullable, _EMPTY, _Extend, _RuleT, _SimpleType
from ._schema import ValidationModel
from ._exact import (
    Coefficient, Date32, Date64, DayTimeInterval,
    Decimal32 as _Decimal32, Decimal64 as _Decimal64, Decimal128 as _Decimal128,
    Decimal256 as _Decimal256, Duration as _DurationMarker, MonthDayNanoInterval,
    Ticks, Time32 as _Time32Marker, Time64 as _Time64Marker, Timestamp as _TimestampMarker,
    TimeUnit, YearMonthInterval, _TypedDeclaration,
)

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

if sys.version_info >= (3, 13):
    from typing import TypeVar
else:
    from typing_extensions import TypeVar

_OrderedOperand = int | float | Ticks | Coefficient
_EqualityOperand = _OrderedOperand | YearMonthInterval | DayTimeInterval | MonthDayNanoInterval
_Member = _EqualityOperand | str | bytes
_OrderedT = TypeVar("_OrderedT", bound=_OrderedOperand, covariant=True, default=_OrderedOperand)
_EqualityT = TypeVar("_EqualityT", bound=_EqualityOperand, covariant=True, default=_EqualityOperand)
_MemberT = TypeVar("_MemberT", bound=_Member, covariant=True, default=_Member)


class UInt8(_SimpleType["_DivisibleRule[int] | _StorageRule | Nullable"]):
    """Exact unsigned 8-bit integers."""
    __slots__ = ()


class UInt16(_SimpleType["_DivisibleRule[int] | _StorageRule | Nullable"]):
    """Exact unsigned 16-bit integers."""
    __slots__ = ()


class UInt32(_SimpleType["_DivisibleRule[int] | _StorageRule | Nullable"]):
    """Exact unsigned 32-bit integers."""
    __slots__ = ()


class UInt64(_SimpleType["_DivisibleRule[int] | _StorageRule | Nullable"]):
    """Exact unsigned 64-bit integers."""
    __slots__ = ()


class Int8(_SimpleType["_DivisibleRule[int] | _StorageRule | Nullable"]):
    """Exact signed 8-bit integers."""
    __slots__ = ()


class Int16(_SimpleType["_DivisibleRule[int] | _StorageRule | Nullable"]):
    """Exact signed 16-bit integers."""
    __slots__ = ()


class Int32(_SimpleType["_DivisibleRule[int] | _StorageRule | Nullable"]):
    """Exact signed 32-bit integers."""
    __slots__ = ()


class Int64(_SimpleType["_DivisibleRule[int] | _StorageRule | Nullable"]):
    """Exact signed 64-bit integers. The ``int`` annotation uses this type."""
    __slots__ = ()


class Float32(_SimpleType["_DivisibleRule[float] | _StorageRule | Nullable"]):
    """Finite, losslessly representable 32-bit floats."""
    __slots__ = ()


class Float64(_SimpleType["_DivisibleRule[float] | _StorageRule | Nullable"]):
    """Finite 64-bit floats. The ``float`` annotation uses this type."""
    __slots__ = ()


class Bool(_SimpleType["Eq[bool] | Ne[bool] | OneOf[bool] | _StorageRule | Nullable"]):
    """Exact Booleans. The ``bool`` annotation uses this type."""
    __slots__ = ()


class Utf8(_SimpleType["_TextRule | _StorageRule"]):
    """UTF-8 text with 32-bit Arrow offsets. The ``str`` annotation uses this type."""
    __slots__ = ()


String = Utf8
"""Alias of :class:`Utf8` for text declarations."""


class Binary(_SimpleType["_BinaryRule | _StorageRule"]):
    """Binary values with 32-bit Arrow offsets. The ``bytes`` annotation uses this type."""
    __slots__ = ()


class Null(_SimpleType["Nullable"]):
    """Arrow Null storage. Every logical slot is null."""
    __slots__ = ()
    _family = "arrow"


class Float16(_SimpleType["_DivisibleRule[float] | Nullable"]):
    """Finite IEEE binary16 values."""
    __slots__ = ()
    _family = "arrow"


class BinaryView(Binary):
    """Arrow variable-width binary views."""
    __slots__ = ()
    _family = "arrow"


class Utf8View(Utf8):
    """Arrow UTF-8 views."""
    __slots__ = ()
    _family = "arrow"


@dataclass(frozen=True, slots=True)
class FixedSizeBinary:
    """Declare the exact byte width of an Annotated bytes field."""
    byte_width: int
    _family: ClassVar[str] = "arrow"

    def __post_init__(self) -> None:
        if type(self.byte_width) is not int or not 0 <= self.byte_width <= 2**31 - 1:
            raise SchemaError("fixed binary width must be an integer in 0..2**31-1")


class LargeUtf8(Utf8):
    """Arrow adapter: UTF-8 text with 64-bit offsets."""
    __slots__ = ()
    _family = "arrow"


class LargeBinary(Binary):
    """Arrow adapter: binary values with 64-bit offsets."""
    __slots__ = ()
    _family = "arrow"


class _MarkerType(Field[_RuleT]):
    """A parameterized declaration lowered to ``Annotated[python_type, marker]``."""

    __slots__ = ()
    _python: object = None

    def _marker(self) -> object:
        raise NotImplementedError

    def _base_annotation(self) -> object:
        return Annotated[self._python, self._marker()]

    def _key(self) -> tuple[tuple[type[object], object], ...]:
        values = (getattr(self, item.name) for item in fields(cast("DataclassInstance", self)))
        return tuple((type(value), value) for value in values)

    def __eq__(self, other: object) -> bool:
        if type(self) is not type(other) or not isinstance(other, _MarkerType):
            return NotImplemented
        return self._key() == other._key() and self._declaration_parts() == other._declaration_parts()

    def __hash__(self) -> int:
        return hash((type(self), self._key()))


@dataclass(frozen=True, slots=True, eq=False)
class Time32(_MarkerType["_OrderedRule[Ticks] | Nullable"]):
    """Time of day in seconds or milliseconds."""

    unit: Literal["s", "ms"]
    _python = _dt.time

    def _marker(self) -> object:
        return _Time32Marker(self.unit)


@dataclass(frozen=True, slots=True, eq=False)
class Time64(_MarkerType["_OrderedRule[Ticks] | Nullable"]):
    """Time of day in microseconds or nanoseconds."""

    unit: Literal["us", "ns"]
    _python = _dt.time

    def _marker(self) -> object:
        return _Time64Marker(self.unit)


@dataclass(frozen=True, slots=True, eq=False)
class Timestamp(_MarkerType["_OrderedRule[Ticks] | Nullable"]):
    """An instant with an explicit unit and optional exact zone label."""

    unit: TimeUnit
    timezone: str | None = None
    _python = _dt.datetime

    def _marker(self) -> object:
        return _TimestampMarker(self.unit, self.timezone)


@dataclass(frozen=True, slots=True, eq=False)
class Duration(_MarkerType["_DivisibleRule[Ticks] | Nullable"]):
    """An elapsed time with an explicit unit."""

    unit: TimeUnit
    _python = _dt.timedelta

    def _marker(self) -> object:
        return _DurationMarker(self.unit)


@dataclass(frozen=True, slots=True, eq=False, init=False)
class Decimal(_MarkerType["_DivisibleRule[Coefficient] | Nullable"]):
    """Exact decimal values: Decimal128 for precision 1-38, Decimal256 for 39-76."""

    precision: int
    scale: int
    _python = _decimal.Decimal

    def __init__(self, *, precision: int, scale: int) -> None:
        object.__setattr__(self, "precision", precision)
        object.__setattr__(self, "scale", scale)

    def _marker(self) -> object:
        if type(self.precision) is not int or not 1 <= self.precision <= 76:
            raise SchemaError("Decimal precision must be an exact int from 1 to 76")
        storage = _Decimal128 if self.precision <= 38 else _Decimal256
        return storage(self.precision, self.scale)


@dataclass(frozen=True, slots=True, eq=False)
class _StoredDecimal(_MarkerType["_DivisibleRule[Coefficient] | Nullable"]):
    precision: int
    scale: int
    _python = _decimal.Decimal
    _family = "arrow"


class Decimal32(_StoredDecimal):
    """Arrow adapter: explicit 32-bit decimal storage."""

    __slots__ = ()

    def _marker(self) -> object:
        return _Decimal32(self.precision, self.scale)


class Decimal64(_StoredDecimal):
    """Arrow adapter: explicit 64-bit decimal storage."""

    __slots__ = ()

    def _marker(self) -> object:
        return _Decimal64(self.precision, self.scale)


class Decimal128(_StoredDecimal):
    """Arrow adapter: explicit 128-bit decimal storage."""

    __slots__ = ()

    def _marker(self) -> object:
        return _Decimal128(self.precision, self.scale)


class Decimal256(_StoredDecimal):
    """Arrow adapter: explicit 256-bit decimal storage."""

    __slots__ = ()

    def _marker(self) -> object:
        return _Decimal256(self.precision, self.scale)


class List(Field["_LengthRule | Nullable", JsonFormat]):
    """A list whose items follow ``item``: a type, annotation or declaration."""

    __slots__ = ("_item",)

    _item: object

    def __init__(self, item: object) -> None:
        object.__setattr__(self, "_item", item)

    @property
    def item(self) -> object:
        return self._item

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("declarations are immutable")

    def _base_annotation(self) -> object:
        item = self.item
        if isinstance(item, Field):
            if item._declaration_parts().alias is not None:
                raise SchemaError("aliases do not apply to list items")
            if item._declaration_parts().format is not None:
                raise SchemaError("formats apply to the containing list field, not to list items")
            item = item._annotation()
        return list[item]  # type: ignore[valid-type]


class _TypedDictClass(Protocol):
    __required_keys__: ClassVar[frozenset[str]]
    __optional_keys__: ClassVar[frozenset[str]]


class Struct(Field[Nullable, JsonFormat]):
    """A nested model or required-key TypedDict."""

    __slots__ = ("_model",)
    _model: type[ValidationModel] | type[_TypedDictClass]

    def __init__(self, model: type[ValidationModel] | type[_TypedDictClass]) -> None:
        object.__setattr__(self, "_model", model)

    @property
    def model(self) -> type[ValidationModel] | type[_TypedDictClass]:
        return self._model

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("declarations are immutable")

    def _base_annotation(self) -> object:
        model = self.model
        if not (_is_typed_dict(model) or isinstance(model, type) and issubclass(model, ValidationModel)):
            raise SchemaError("Struct requires a ValidationModel subclass or required-key TypedDict")
        return model


# ---------------------------------------------------------------------------
# Constraints


class _NumericConstraint:
    __slots__ = ()

    def _key(self) -> tuple[tuple[type[object], object], ...]:
        # Annotated interning must not conflate bool, int and float endpoints.
        values = (getattr(self, item.name) for item in fields(cast("DataclassInstance", self)))
        return tuple((type(value), value.hex() if type(value) is float else value) for value in values)

    def __eq__(self, other: object) -> bool:
        if type(self) is not type(other) or not isinstance(other, _NumericConstraint):
            return NotImplemented
        return self._key() == other._key()

    def __hash__(self) -> int:
        return hash((type(self), self._key()))


@dataclass(frozen=True, slots=True, eq=False)
class Gt(_NumericConstraint, Generic[_OrderedT]):
    value: _OrderedT  # type: ignore[misc, unused-ignore]  # frozen field: covariance is safe


@dataclass(frozen=True, slots=True, eq=False)
class Ge(_NumericConstraint, Generic[_OrderedT]):
    value: _OrderedT  # type: ignore[misc, unused-ignore]  # frozen field: covariance is safe


@dataclass(frozen=True, slots=True, eq=False)
class Lt(_NumericConstraint, Generic[_OrderedT]):
    value: _OrderedT  # type: ignore[misc, unused-ignore]  # frozen field: covariance is safe


@dataclass(frozen=True, slots=True, eq=False)
class Le(_NumericConstraint, Generic[_OrderedT]):
    value: _OrderedT  # type: ignore[misc, unused-ignore]  # frozen field: covariance is safe


@dataclass(frozen=True, slots=True, eq=False)
class Range(_NumericConstraint, Generic[_OrderedT]):
    lower: _OrderedT  # type: ignore[misc, unused-ignore]  # frozen field: covariance is safe
    upper: _OrderedT  # type: ignore[misc, unused-ignore]  # frozen field: covariance is safe


@dataclass(frozen=True, slots=True, eq=False)
class Min(_NumericConstraint, Generic[_OrderedT]):
    value: _OrderedT  # type: ignore[misc, unused-ignore]  # frozen field: covariance is safe


@dataclass(frozen=True, slots=True, eq=False)
class Max(_NumericConstraint, Generic[_OrderedT]):
    value: _OrderedT  # type: ignore[misc, unused-ignore]  # frozen field: covariance is safe


@dataclass(frozen=True, slots=True, eq=False)
class Eq(_NumericConstraint, Generic[_EqualityT]):
    value: _EqualityT  # type: ignore[misc, unused-ignore]  # frozen field: covariance is safe


@dataclass(frozen=True, slots=True, eq=False)
class Ne(_NumericConstraint, Generic[_EqualityT]):
    value: _EqualityT  # type: ignore[misc, unused-ignore]  # frozen field: covariance is safe


@dataclass(frozen=True, slots=True, eq=False)
class MultipleOf(_NumericConstraint, Generic[_OrderedT]):
    value: _OrderedT  # type: ignore[misc, unused-ignore]  # frozen field: covariance is safe


@dataclass(frozen=True, slots=True, eq=False)
class Dictionary:
    """Arrow adapter: dictionary-encoded storage with an explicit integer key type."""

    index_type: type[Int8 | Int16 | Int32 | Int64 | UInt8 | UInt16 | UInt32 | UInt64]
    _family = "arrow"


@dataclass(frozen=True, slots=True, eq=False)
class RunEndEncoded:
    """Arrow adapter: run-end-encoded storage with an explicit signed run-end type."""

    run_end_type: type[Int16 | Int32 | Int64]
    _family = "arrow"


@dataclass(frozen=True, slots=True, eq=False)
class EncodingChain:
    """Two or more Arrow storage layers, outermost first."""

    layers: tuple[Dictionary | RunEndEncoded, ...]
    _family = "arrow"

    def __init__(self, *layers: Dictionary | RunEndEncoded) -> None:
        if not 2 <= len(layers) <= 32 or any(type(x) not in (Dictionary, RunEndEncoded) for x in layers):
            raise SchemaError("expected 2 to 32 dictionary or run-end layers")
        object.__setattr__(self, "layers", layers)


@dataclass(frozen=True, slots=True, eq=False)
class _Length:
    value: int


class MinLength(_Length):
    __slots__ = ()


class MaxLength(_Length):
    __slots__ = ()


class ExactLength(_Length):
    __slots__ = ()


class MinByteLength(_Length):
    __slots__ = ()


class MaxByteLength(_Length):
    __slots__ = ()


class ExactByteLength(_Length):
    __slots__ = ()


@dataclass(frozen=True, slots=True, eq=False)
class _Literal:
    value: str


class StartsWith(_Literal):
    __slots__ = ()


class EndsWith(_Literal):
    __slots__ = ()


class Contains(_Literal):
    __slots__ = ()


@dataclass(frozen=True, slots=True)
class NotBlank:
    """Require a character outside the documented whitespace set."""


@dataclass(frozen=True, slots=True, eq=False)
class Pattern:
    """Declare a bounded Rust Unicode regex search or full match."""

    expr: str
    mode: Literal["search", "full"] = field(default="search", kw_only=True)


@dataclass(frozen=True, slots=True, eq=False, init=False)
class OneOf(Generic[_MemberT]):
    """Declare exact membership in a finite set of canonical scalar values."""

    _values: tuple[object, ...]
    _enum_type: object = field(default=None, repr=False)
    _from_enum: bool = field(default=False, repr=False)

    def __init__(self, *values: _MemberT) -> None:
        object.__setattr__(self, "_values", values)
        object.__setattr__(self, "_enum_type", None)
        object.__setattr__(self, "_from_enum", False)

    @classmethod
    def from_enum(cls, enum_type: type[Enum]) -> "OneOf[Any]":
        rule = cls()
        object.__setattr__(rule, "_enum_type", enum_type)
        object.__setattr__(rule, "_from_enum", True)
        return rule


@dataclass(frozen=True, slots=True)
class Email:
    """Check the documented offline ASCII email syntax."""


@dataclass(frozen=True, slots=True)
class Url:
    """Check the documented absolute HTTP(S) URL syntax."""


@dataclass(frozen=True, slots=True)
class Uuid:
    """Check the hyphenated hexadecimal UUID spelling."""


_ComparisonRule: TypeAlias = (
    Gt[_OrderedT] | Ge[_OrderedT] | Lt[_OrderedT] | Le[_OrderedT] | Range[_OrderedT]
    | Min[_OrderedT] | Max[_OrderedT] | Eq[_OrderedT] | Ne[_OrderedT]
)
_OrderedRule: TypeAlias = _ComparisonRule[_OrderedT] | OneOf[_OrderedT]
_DivisibleRule: TypeAlias = _OrderedRule[_OrderedT] | MultipleOf[_OrderedT]
_LengthRule: TypeAlias = MinLength | MaxLength | ExactLength
_ByteLengthRule: TypeAlias = MinByteLength | MaxByteLength | ExactByteLength
_StorageRule: TypeAlias = Dictionary | RunEndEncoded | EncodingChain
_TextRule: TypeAlias = (
    _LengthRule | _ByteLengthRule | StartsWith | EndsWith | Contains
    | NotBlank | Pattern | Email | Url | Uuid | OneOf[str] | Nullable
)
_BinaryRule: TypeAlias = _LengthRule | _ByteLengthRule | OneOf[bytes] | Nullable

@dataclass(frozen=True, slots=True, eq=False)
class Component(_TypedDeclaration):
    """Integer rule for one named component of a calendar interval."""

    name: str
    rule: _DivisibleRule[int]


_FieldRule: TypeAlias = (
    _TextRule | _BinaryRule | _DivisibleRule[_OrderedOperand] | Eq | Ne | OneOf | Component | _StorageRule
)


@overload
def extend(
    first: _FieldRule, /, *rules: _FieldRule, from_: type[ValidationModel] | None = None,
) -> _Extend: ...


@overload
def extend(*, from_: type[ValidationModel]) -> _Extend: ...


def extend(*rules: _FieldRule, from_: type[ValidationModel] | None = None) -> _Extend:
    """Append rules to an inherited field or copy it from an explicit ancestor."""
    if not rules and from_ is None:
        raise SchemaError("extend() requires rules, from_= or both")
    return _Extend(rules, from_)


NonEmptyStr = Annotated[Utf8, MinLength(1)]
PositiveFloat = Annotated[Float64, Gt(0.0)]
NegativeFloat = Annotated[Float64, Lt(0.0)]
NonNegativeFloat = Annotated[Float64, Ge(0.0)]
NonPositiveFloat = Annotated[Float64, Le(0.0)]
PositiveInt = Annotated[Int64, Gt(0)]
NonNegativeInt = Annotated[Int64, Ge(0)]
NegativeInt = Annotated[Int64, Lt(0)]
NonPositiveInt = Annotated[Int64, Le(0)]

# Lowering helpers used by the compiler: annotations may name the public
# parameterized declarations directly in Annotated metadata.
_MARKER_DECLARATIONS = (Time32, Time64, Timestamp, Duration, Decimal, Decimal32, Decimal64, Decimal128, Decimal256)


def lower_metadata(item: object) -> object:
    """Replace a public parameterized declaration in metadata with its bare marker."""
    if isinstance(item, _MarkerType):
        if item._declaration_parts() != _EMPTY:
            raise SchemaError("use .where() declarations as field values, not as Annotated metadata")
        return item._marker()
    return item


_ = (Component, Date32, Date64)
