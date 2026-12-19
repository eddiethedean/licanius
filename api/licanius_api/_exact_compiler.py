"""Normalize temporal and decimal declarations before native compilation."""

from collections.abc import Callable, Iterable
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import TypeGuard, TypeVar

from ._types import (
    Column, Eq, Ge, Gt, Le, Lt, Max, Min, MultipleOf, Ne, Nullable, OneOf, Range, SchemaError,
)
from ._exact import (
    Coefficient, Component, Date32, Date64, DayTimeInterval, Decimal32, Decimal64, Decimal128,
    Decimal256, Duration, MonthDayNanoInterval, Ticks, Time32, Time64, Timestamp, YearMonthInterval,
)
from ._scalar_compiler import _enum_members

_Marker = Time32 | Time64 | Timestamp | Duration | Decimal32 | Decimal64 | Decimal128 | Decimal256
_MARKERS = (Time32, Time64, Timestamp, Duration, Decimal32, Decimal64, Decimal128, Decimal256)
_DECIMALS = {Decimal32: (32, 9), Decimal64: (64, 18), Decimal128: (128, 38), Decimal256: (256, 76)}
_INTERVALS = {
    YearMonthInterval: ("tiM", (("months", 32),)),
    DayTimeInterval: ("tiD", (("days", 32), ("milliseconds", 32))),
    MonthDayNanoInterval: ("tin", (("months", 32), ("days", 32), ("nanoseconds", 64))),
}
_UNIT_CODES = {"s": "s", "ms": "m", "us": "u", "ns": "n"}
_SECOND_TICKS = {"s": 1, "ms": 1_000, "us": 1_000_000, "ns": 1_000_000_000}
_DAY_MS = 86_400_000

Ordered = tuple[str | None, str | None, str | None, str | None, str | None, tuple[str, ...]]
Interval = tuple[tuple[int, ...] | None, tuple[int, ...] | None, tuple[tuple[int, ...], ...],
                 tuple[tuple[str, Ordered], ...]]
ExactDeclaration = tuple[str, Ordered | None, Interval | None]


def is_marker(value: object) -> TypeGuard[_Marker]:
    return type(value) in _MARKERS


def _integer(value: object, lo: int, hi: int) -> int:
    if type(value) is not int or not lo <= value <= hi:
        raise SchemaError("an exact integer in the declared storage domain is required")
    return value


def _signed(bits: int) -> tuple[int, int]:
    return -(1 << (bits - 1)), (1 << (bits - 1)) - 1


def _members(rule: OneOf) -> tuple[object, ...]:
    values = _enum_members(rule) if rule._from_enum else rule._values
    if not 1 <= len(values) <= 4096:
        raise SchemaError("OneOf requires 1 through 4096 allowed values")
    return values


T = TypeVar("T")


def _remember(rules: dict[str, T], key: str, value: T) -> None:
    if key in rules and rules[key] != value:
        raise SchemaError(f"conflicting {key} constraints")
    rules[key] = value


def _ordered(
    rules: Iterable[object], operand: Callable[[object], int],
    domain: tuple[int, int], step: int, divisible: bool, admit: Callable[[int], None],
) -> Ordered:
    minimum, maximum = domain
    low, high = minimum, maximum
    equalities: dict[str, int] = {}
    sets: dict[str, tuple[int, ...]] = {}
    for rule in rules:
        admit(64)
        if isinstance(rule, (Ge, Gt, Min)):
            low = max(low, operand(rule.value) + (step if isinstance(rule, Gt) else 0))
        elif isinstance(rule, (Le, Lt, Max)):
            high = min(high, operand(rule.value) - (step if isinstance(rule, Lt) else 0))
        elif isinstance(rule, Range):
            low = max(low, operand(rule.lower))
            high = min(high, operand(rule.upper))
        elif isinstance(rule, Eq):
            _remember(equalities, "Eq", operand(rule.value))
        elif isinstance(rule, Ne):
            _remember(equalities, "Ne", operand(rule.value))
        elif isinstance(rule, MultipleOf) and divisible:
            step_value = operand(rule.value)
            if step_value <= 0:
                raise SchemaError("MultipleOf requires a strictly positive step")
            _remember(equalities, "MultipleOf", step_value)
        elif type(rule) is OneOf:
            values = _members(rule)
            admit(128 * len(values))
            members = tuple(sorted({operand(value) for value in values}))
            if len(members) != len(values):
                raise SchemaError("OneOf contains duplicate canonical values")
            _remember(sets, "OneOf", members)
        else:
            raise SchemaError("unsupported rule for this exact scalar")
    eq, ne, divisor = (equalities.get(key) for key in ("Eq", "Ne", "MultipleOf"))
    if low > high:
        raise SchemaError("bounds admit no representable value")
    only = low if low == high else eq
    if eq is not None and not low <= eq <= high:
        raise SchemaError("Eq conflicts with the declared bounds")
    if only is not None and (only == ne or (divisor is not None and only % divisor != 0)):
        raise SchemaError("constraints admit no representable value")
    members = sets.get("OneOf", ())
    if only is not None and members and only not in members:
        raise SchemaError("the only value admitted by Eq or bounds conflicts with OneOf")

    def encode(value: int | None) -> str | None:
        return None if value is None else str(value)

    return (
        encode(low if low != minimum else None), encode(high if high != maximum else None),
        encode(eq), encode(ne), encode(divisor), tuple(map(str, members)),
    )


def _interval(
    annotation: type, components: tuple[tuple[str, int], ...], rules: list[object],
    admit: Callable[[int], None],
) -> Interval:
    def tuple_operand(value: object) -> tuple[int, ...]:
        if type(value) is not annotation:
            raise SchemaError("interval operands require the exact declared interval class")
        return tuple(_integer(getattr(value, name), *_signed(bits)) for name, bits in components)

    equalities: dict[str, tuple[int, ...]] = {}
    sets: dict[str, tuple[tuple[int, ...], ...]] = {}
    component_rules: dict[str, list[object]] = {name: [] for name, _ in components}
    for rule in rules:
        admit(64)
        if isinstance(rule, Eq):
            _remember(equalities, "Eq", tuple_operand(rule.value))
        elif isinstance(rule, Ne):
            _remember(equalities, "Ne", tuple_operand(rule.value))
        elif type(rule) is OneOf:
            values = _members(rule)
            admit(64 * len(values))
            members = tuple(sorted({tuple_operand(value) for value in values}))
            if len(members) != len(values):
                raise SchemaError("OneOf contains duplicate canonical values")
            _remember(sets, "OneOf", members)
        elif type(rule) is Component:
            if type(rule.name) is not str or rule.name not in component_rules:
                raise SchemaError("interval has no component with the declared name")
            component_rules[rule.name].append(rule.rule)
        else:
            raise SchemaError("unsupported whole-interval rule")
    eq, ne = equalities.get("Eq"), equalities.get("Ne")
    if eq is not None and eq == ne:
        raise SchemaError("Eq conflicts with Ne")
    members = sets.get("OneOf", ())
    if eq is not None and members and eq not in members:
        raise SchemaError("whole-interval Eq conflicts with OneOf")
    prepared = []
    for name, bits in components:
        constraints = component_rules[name]
        if constraints:
            domain = _signed(bits)
            ordered = _ordered(constraints, lambda v: _integer(v, *domain), domain, 1, True, admit)
            prepared.append((name, ordered))
    return eq, ne, members, tuple(prepared)


def lower_exact(
    annotation: object, metadata: list[object], remaining: int,
) -> tuple[ExactDeclaration | None, int]:
    markers = [item for item in metadata if is_marker(item)]
    is_interval = isinstance(annotation, type) and any(annotation is t for t in _INTERVALS)
    is_date = annotation is Date32 or annotation is Date64 or annotation is date
    is_parameterized = any(annotation is t for t in (datetime, time, timedelta, Decimal))
    if not (markers or is_interval or is_date or is_parameterized):
        return None, remaining
    if len(markers) != int(is_parameterized):
        raise SchemaError("this annotation requires exactly its declared physical representation")

    def admit(size: int) -> None:
        nonlocal remaining
        remaining -= size
        if remaining < 0:
            raise SchemaError("exact rule declarations exceed the schema size limit")

    admit(512)
    rules = [rule for rule in metadata if not (is_marker(rule) or isinstance(rule, (Column, Nullable)))]
    if is_interval and isinstance(annotation, type):
        format_string, components = _INTERVALS[annotation]
        interval = _interval(annotation, components, rules, admit)
        return (format_string, None, interval), remaining

    step = 1
    divisible = False
    domain = _signed(64)
    literal: type[Ticks] | type[Coefficient] = Ticks
    if is_date:
        format_string = "tdm" if annotation is Date64 else "tdD"
        if annotation is Date64:
            step = _DAY_MS
            domain = (-((-domain[0]) // step) * step, (domain[1] // step) * step)
        else:
            domain = _signed(32)
    else:
        marker = markers[0]
        if annotation is Decimal and isinstance(marker, (Decimal32, Decimal64, Decimal128, Decimal256)):
            bits, maximum = _DECIMALS[type(marker)]
            precision = _integer(marker.precision, 1, maximum)
            scale = _integer(marker.scale, *_signed(32))
            format_string = f"d:{precision},{scale},{bits}"
            domain = (1 - 10**precision, 10**precision - 1)
            literal = Coefficient
            divisible = True
        elif isinstance(marker, (Time32, Time64, Timestamp, Duration)):
            unit = marker.unit
            if type(unit) is not str or unit not in _UNIT_CODES:
                raise SchemaError("temporal units must be s, ms, us or ns")
            code = _UNIT_CODES[unit]
            if annotation is time and isinstance(marker, (Time32, Time64)):
                if (type(marker) is Time32) != (unit in ("s", "ms")):
                    raise SchemaError("Time32 uses s or ms and Time64 uses us or ns")
                format_string = "tt" + code
                domain = (0, 86400 * _SECOND_TICKS[unit] - 1)
            elif annotation is timedelta and type(marker) is Duration:
                format_string = "tD" + code
                divisible = True
            elif annotation is datetime and type(marker) is Timestamp:
                zone = marker.timezone
                if zone is not None:
                    if type(zone) is not str or not zone or len(zone) > 1024 or "\0" in zone:
                        raise SchemaError("timezone must be None or a nonempty UTF-8 label of at most 1024 bytes")
                    try:
                        zone_bytes = len(zone.encode("utf-8"))
                    except UnicodeEncodeError:
                        raise SchemaError("timezone must consist of Unicode scalar values") from None
                    if zone_bytes > 1024:
                        raise SchemaError("timezone label exceeds 1024 UTF-8 bytes")
                    admit(zone_bytes)
                format_string = f"ts{code}:{zone or ''}"
            else:
                raise SchemaError("incompatible temporal annotation and physical marker")
        else:
            raise SchemaError("incompatible annotation and physical marker")

    def operand(value: object) -> int:
        if type(value) is not literal or not isinstance(value, (Ticks, Coefficient)):
            raise SchemaError(f"this field requires {literal.__name__} rule operands")
        integer = _integer(value.value, *domain)
        if integer % step != 0:
            raise SchemaError("rule operand is outside the declared tick lattice")
        return integer

    ordered = _ordered(rules, operand, domain, step, divisible, admit)
    return (format_string, ordered, None), remaining
