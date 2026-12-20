"""The common declaration base, aliases and inheritance markers."""

from __future__ import annotations

import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Generic, Literal, NamedTuple, Never, Self, cast, overload

from ._canonical import JsonFormat

from ._errors import SchemaError

if sys.version_info >= (3, 13):
    from typing import TypeVar
else:
    from typing_extensions import TypeVar

if TYPE_CHECKING:
    from ._schema import ValidationModel
    from ._types import _FieldRule

# Bare Field is the class-body marker. A concrete declaration supplies the
# rules and decoders it can accept.
_RuleT = TypeVar("_RuleT", contravariant=True, default=Never)
_FormatT = TypeVar("_FormatT", bound=JsonFormat, contravariant=True, default=Never)


@dataclass(frozen=True, slots=True)
class Nullable:
    """Mark a required key as also accepting null."""


# ---------------------------------------------------------------------------
# Field aliases and inheritance markers


@dataclass(frozen=True, slots=True, init=False)
class Alias:
    """External spellings of one model field at the data boundary.

    A field accepts only ``name`` and any ``accept`` alternatives by default.
    ``allow_name=True`` also accepts the field's Python name as an input key.
    """

    name: str
    accept: tuple[str, ...]
    allow_name: bool

    def __init__(self, name: str, *, accept: tuple[str, ...] = (), allow_name: bool = False) -> None:
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "accept", accept)
        object.__setattr__(self, "allow_name", allow_name)

    def _check(self, python_name: str) -> None:
        for spelling in (self.name, *self.accept) if type(self.accept) is tuple else (self.name,):
            if type(spelling) is not str or not spelling:
                raise SchemaError(f"aliases for {python_name!r} must be nonempty exact str values")
            try:
                spelling.encode("utf-8")
            except UnicodeEncodeError as error:
                raise SchemaError(f"aliases for {python_name!r} must be valid UTF-8") from error
        if type(self.accept) is not tuple:
            raise SchemaError(f"Alias accept= for {python_name!r} requires an exact tuple")
        if type(self.allow_name) is not bool:
            raise SchemaError(f"Alias allow_name= for {python_name!r} requires an exact bool")
        spellings = (self.name, *self.accept)
        if len(set(spellings)) != len(spellings):
            raise SchemaError(f"field {python_name!r} repeats an alias spelling")
        if python_name in spellings:
            raise SchemaError(
                f"an alias of {python_name!r} equals its Python name; use allow_name=True instead"
            )

    def spellings(self, python_name: str) -> tuple[str, ...]:
        """Every accepted input key, in declaration order."""
        extra = (python_name,) if self.allow_name else ()
        return (self.name, *self.accept, *extra)


class Projection(ABC):
    """An inherited field operation created by :func:`extend` or :func:`exclude`."""

    __slots__ = ()

    @abstractmethod
    def __init__(self) -> None: ...


@dataclass(frozen=True, slots=True, init=False)
class _Extend(Projection):
    rules: tuple[object, ...]
    from_: type | None

    def __init__(self, rules: tuple[object, ...], from_: type | None) -> None:
        object.__setattr__(self, "rules", rules)
        object.__setattr__(self, "from_", from_)


@dataclass(frozen=True, slots=True)
class _Exclude(Projection):
    if_present: Literal["forbid", "ignore"] | None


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


def exclude(*, if_present: Literal["forbid", "ignore"] | None = None) -> _Exclude:
    """Mask an inherited field while reserving all of its spellings."""
    if if_present is not None and (type(if_present) is not str or if_present not in ("forbid", "ignore")):
        raise SchemaError("exclude(if_present=...) must be 'forbid', 'ignore' or omitted")
    return _Exclude(if_present)


# ---------------------------------------------------------------------------
# Fluent declarations


class _Parts(NamedTuple):
    rules: tuple[object, ...] = ()
    alias: Alias | None = None
    nullable: bool = False
    format: object = None
    format_set: bool = False


_EMPTY = _Parts()


def _all_slots(cls: type) -> list[str]:
    names: list[str] = []
    for owner in reversed(cls.__mro__):
        slots = owner.__dict__.get("__slots__", ())
        if isinstance(slots, str):
            slots = (slots,)
        names.extend(name for name in slots if name not in ("__weakref__", "__dict__"))
    return names


class Field(Generic[_RuleT, _FormatT]):
    """A field declaration. Annotate assigned declarations with ``lc.Field``.

    Constructors take only structural parameters. ``.where()``, ``.alias()``,
    ``.nullable()`` and ``.format()`` return new declarations of the same type.
    """

    __slots__ = ("_parts",)
    _family: str | None = None

    def _declaration_parts(self) -> _Parts:
        try:
            return cast(_Parts, object.__getattribute__(self, "_parts"))
        except AttributeError:
            return _EMPTY

    def _replace(self, **changes: object) -> Self:
        new = object.__new__(type(self))
        for name in _all_slots(type(self)):
            if name == "_parts":
                continue
            try:
                object.__setattr__(new, name, object.__getattribute__(self, name))
            except AttributeError:
                pass
        object.__setattr__(new, "_parts", self._declaration_parts()._replace(**changes))  # type: ignore[arg-type]
        return new

    def where(self, *rules: _RuleT) -> Self:
        """Append constraints in order."""
        parts = self._declaration_parts()
        return self._replace(rules=parts.rules + rules)

    def alias(self, name: str, *, accept: tuple[str, ...] = (), allow_name: bool = False) -> Self:
        """Use ``name`` as the field's external spelling."""
        if self._declaration_parts().alias is not None:
            raise SchemaError("a field declaration accepts a single alias")
        return self._replace(alias=Alias(name, accept=accept, allow_name=allow_name))

    def nullable(self) -> Self:
        """Require the key while also accepting null."""
        return self._replace(nullable=True)

    def format(self, format: _FormatT | None) -> Self:
        """Declare a default decoder for this field. ``None`` declares none."""
        return self._replace(format=format, format_set=True)

    def _base_annotation(self) -> object:
        return type(self)

    def _annotation(self) -> object:
        parts = self._declaration_parts()
        base = self._base_annotation()
        metadata = list(parts.rules)
        if parts.nullable:
            metadata.append(Nullable())
        return Annotated[(base, *metadata)] if metadata else base


class _SimpleType(Field[_RuleT]):
    __slots__ = ()

    def __init__(self) -> None:
        pass

    def __eq__(self, other: object) -> bool:
        if type(self) is not type(other) or not isinstance(other, Field):
            return NotImplemented
        return self._declaration_parts() == other._declaration_parts()

    def __hash__(self) -> int:
        return hash((type(self), self._declaration_parts().rules))

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"


