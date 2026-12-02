from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Annotated


class UInt8:
    """Exact Arrow uint8 values."""

    __module__ = "licanius"


class UInt16:
    """Exact Arrow uint16 values."""

    __module__ = "licanius"
class UInt32:
    """Exact Arrow uint32 values."""

    __module__ = "licanius"
class UInt64:
    """Exact Arrow uint64 values."""

    __module__ = "licanius"


class Int8:
    """Exact Arrow int8 values."""

    __module__ = "licanius"
class Int16:
    """Exact Arrow int16 values."""

    __module__ = "licanius"
class Int32:
    """Exact Arrow int32 values."""

    __module__ = "licanius"
class Int64:
    """Exact Arrow int64 values."""

    __module__ = "licanius"
class Float32:
    """Exact Arrow float32 values."""

    __module__ = "licanius"
class Float64:
    """Exact Arrow float64 values."""

    __module__ = "licanius"


class Bool:
    """Exact Arrow boolean values."""

    __module__ = "licanius"


class _NumericConstraint:
    __slots__ = ()

    def _key(self):
        # Annotated interning must not conflate bool, int and float endpoints.
        values = (getattr(self, field.name) for field in fields(self))
        return tuple((type(value), value) for value in values)

    def __eq__(self, other: object) -> bool:
        if type(self) is not type(other):
            return NotImplemented
        return self._key() == other._key()

    def __hash__(self) -> int:
        return hash((type(self), self._key()))


@dataclass(frozen=True, slots=True, eq=False)
class Gt(_NumericConstraint):

    __module__ = "licanius"

    value: int | float


@dataclass(frozen=True, slots=True, eq=False)
class Ge(_NumericConstraint):

    __module__ = "licanius"

    value: int | float


@dataclass(frozen=True, slots=True, eq=False)
class Lt(_NumericConstraint):

    __module__ = "licanius"

    value: int | float


@dataclass(frozen=True, slots=True, eq=False)
class Le(_NumericConstraint):

    __module__ = "licanius"

    value: int | float


@dataclass(frozen=True, slots=True, eq=False)
class Range(_NumericConstraint):

    __module__ = "licanius"

    lower: int | float
    upper: int | float


@dataclass(frozen=True, slots=True, eq=False)
class Min(_NumericConstraint):

    __module__ = "licanius"

    value: int | float


@dataclass(frozen=True, slots=True, eq=False)
class Max(_NumericConstraint):

    __module__ = "licanius"

    value: int | float


@dataclass(frozen=True, slots=True, eq=False)
class Eq(_NumericConstraint):

    __module__ = "licanius"

    value: int | float | bool


@dataclass(frozen=True, slots=True, eq=False)
class Ne(_NumericConstraint):

    __module__ = "licanius"

    value: int | float | bool


@dataclass(frozen=True, slots=True, eq=False)
class MultipleOf(_NumericConstraint):

    __module__ = "licanius"

    value: int | float


@dataclass(frozen=True, slots=True)
class Nullable:
    """Mark a field as accepting Arrow null slots."""

    __module__ = "licanius"


@dataclass(frozen=True, slots=True, eq=False)
class Column:
    """Map a declared field to an existing external column name."""

    __module__ = "licanius"

    name: str

    def __eq__(self, other: object) -> bool:
        if type(self) is not type(other):
            return NotImplemented
        if type(self.name) is str and type(other.name) is str:
            return self.name == other.name
        return self.name is other.name

    def __hash__(self) -> int:
        # Annotated caching must not let a non-exact name reuse a valid alias.
        return hash(self.name) if type(self.name) is str else id(self.name)


PositiveFloat = Annotated[Float64, Gt(0.0)]
NegativeFloat = Annotated[Float64, Lt(0.0)]
NonNegativeFloat = Annotated[Float64, Ge(0.0)]
NonPositiveFloat = Annotated[Float64, Le(0.0)]
PositiveInt = Annotated[Int64, Gt(0)]
NonNegativeInt = Annotated[Int64, Ge(0)]
NegativeInt = Annotated[Int64, Lt(0)]
NonPositiveInt = Annotated[Int64, Le(0)]
