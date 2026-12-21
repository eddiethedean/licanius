"""Storage declarations and schema literals for exact fixed-width values."""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Literal, TypeAlias, cast

from ._field import Field, _SimpleType

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

    from ._field import Nullable
    from ._types import Component, Eq, Ne, OneOf, _OrderedRule


TimeUnit = Literal["s", "ms", "us", "ns"]


class _TypedDeclaration:
    __slots__ = ()

    def _key(self) -> tuple[tuple[type[object], object], ...]:
        values = (getattr(self, field.name) for field in fields(cast("DataclassInstance", self)))
        return tuple((type(value), value) for value in values)

    def __eq__(self, other: object) -> bool:
        if type(self) is not type(other) or not isinstance(other, _TypedDeclaration):
            return NotImplemented
        return self._key() == other._key()

    def __hash__(self) -> int:
        return hash((type(self), self._key()))


class Date32(_SimpleType["_OrderedRule[Ticks] | Nullable"]):
    """Signed 32-bit days from 1970-01-01. The ``date`` annotation uses this type."""

    __slots__ = ()


class Date64(_SimpleType["_OrderedRule[Ticks] | Nullable"]):
    """Signed 64-bit whole-day milliseconds from 1970-01-01."""

    __slots__ = ()


@dataclass(frozen=True, slots=True, eq=False)
class Time32(_TypedDeclaration):
    unit: Literal["s", "ms"]


@dataclass(frozen=True, slots=True, eq=False)
class Time64(_TypedDeclaration):
    unit: Literal["us", "ns"]


@dataclass(frozen=True, slots=True, eq=False)
class Timestamp(_TypedDeclaration):
    unit: TimeUnit
    timezone: str | None = None


@dataclass(frozen=True, slots=True, eq=False)
class Duration(_TypedDeclaration):
    unit: TimeUnit


@dataclass(frozen=True, slots=True, eq=False)
class _Decimal(_TypedDeclaration):
    precision: int
    scale: int


class Decimal32(_Decimal):
    __slots__ = ()


class Decimal64(_Decimal):
    __slots__ = ()


class Decimal128(_Decimal):
    __slots__ = ()


class Decimal256(_Decimal):
    __slots__ = ()


@dataclass(frozen=True, slots=True, eq=False)
class YearMonthInterval(_TypedDeclaration):
    """Signed calendar months."""

    months: int


    @classmethod
    def field(cls) -> _IntervalField:
        """Declare a field with this exact interval type."""
        return _IntervalField(cls)


@dataclass(frozen=True, slots=True, eq=False)
class DayTimeInterval(_TypedDeclaration):
    """Signed calendar days and milliseconds."""

    days: int
    milliseconds: int


    @classmethod
    def field(cls) -> _IntervalField:
        """Declare a field with this exact interval type."""
        return _IntervalField(cls)


@dataclass(frozen=True, slots=True, eq=False)
class MonthDayNanoInterval(_TypedDeclaration):
    """Signed calendar months, days and nanoseconds."""

    months: int
    days: int
    nanoseconds: int


    @classmethod
    def field(cls) -> _IntervalField:
        """Declare a field with this exact interval type."""
        return _IntervalField(cls)


if TYPE_CHECKING:
    _IntervalValue: TypeAlias = YearMonthInterval | DayTimeInterval | MonthDayNanoInterval
    _IntervalRule: TypeAlias = Eq[_IntervalValue] | Ne[_IntervalValue] | OneOf[_IntervalValue] | Component | Nullable


class _IntervalField(Field["_IntervalRule"]):
    """A field declaration separate from the interval's cell representation."""

    __slots__ = ("_interval",)

    def __init__(self, interval: type[YearMonthInterval | DayTimeInterval | MonthDayNanoInterval]):
        self._interval = interval

    def _base_annotation(self) -> object:
        return self._interval


@dataclass(frozen=True, slots=True, eq=False)
class Ticks(_TypedDeclaration):
    """Temporal rule operand in the field's exact storage unit."""

    value: int


@dataclass(frozen=True, slots=True, eq=False)
class Coefficient(_TypedDeclaration):
    """Decimal rule operand at the field's declared scale."""

    value: int
