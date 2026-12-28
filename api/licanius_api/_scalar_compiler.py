"""Check and lower phase 0.5 declarations without invoking value callbacks."""

from collections.abc import Callable
from enum import Enum, EnumType, Flag

from ._types import (
    Binary, BinaryView, Utf8View, Contains, Email, EndsWith, ExactByteLength, ExactLength, LargeBinary,
    LargeUtf8, MaxByteLength, MaxLength, MinByteLength, MinLength, NotBlank,
    OneOf, Pattern, SchemaError, StartsWith, Url, Utf8, Uuid, _Length, _Literal,
)

VARIABLE = (Utf8, LargeUtf8, Utf8View, Binary, LargeBinary, BinaryView)
_LENGTH_RULES = {
    MinLength: ("min_length",), MaxLength: ("max_length",),
    ExactLength: ("min_length", "max_length"), MinByteLength: ("min_byte_length",),
    MaxByteLength: ("max_byte_length",), ExactByteLength: ("min_byte_length", "max_byte_length"),
}
_LITERALS = {StartsWith: "prefix", EndsWith: "suffix", Contains: "substring"}
_FORMATS: dict[type, str] = {Email: "email", Url: "url", Uuid: "uuid"}
_METADATA = (*_LENGTH_RULES, *_LITERALS, *_FORMATS, NotBlank, Pattern, OneOf)
BUDGET = 8 * 1024 * 1024


_Member = int | float | str | bytes
_RuleValue = int | bool | str | tuple[str, bool] | tuple[_Member, ...]
_ScalarRules = dict[str, _RuleValue]

def is_scalar_rule(rule: object) -> bool:
    return any(type(rule) is kind for kind in _METADATA)


def _encoded_text(value: object) -> bytes:
    if type(value) is not str or len(value) > 4096:
        raise SchemaError("text rule values require an exact str of at most 4096 UTF-8 bytes")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise SchemaError("text rule values must consist of Unicode scalar values") from None
    if len(encoded) > 4096:
        raise SchemaError("text rule values exceed 4096 UTF-8 bytes")
    return encoded


def _enum_members(
    rule: OneOf, reserve: Callable[[int], None] | None = None,
) -> tuple[object, ...]:
    enum = rule._enum_type
    if not isinstance(enum, EnumType) or not issubclass(enum, Enum) or issubclass(enum, Flag):
        raise SchemaError("OneOf.from_enum requires a non-Flag Enum")
    # EnumType stores the name map and each declared value. Read that storage
    # rather than dispatching an enum's iteration, value property or _missing_.
    by_name = type.__getattribute__(enum, "_member_map_")
    if len(by_name) > 4096:
        raise SchemaError("OneOf.from_enum exceeds 4096 declared names")
    if reserve is not None:
        reserve(128 * len(by_name))
    seen = set()
    values = []
    for member in by_name.values():
        identity = id(member)
        if identity not in seen:
            seen.add(identity)
            try:
                values.append(object.__getattribute__(member, "_value_"))
            except AttributeError:
                raise SchemaError("OneOf.from_enum member has no stored value") from None
    return tuple(values)


def _membership(
    rule: OneOf, primitive: str, admit: Callable[[int], None],
) -> tuple[_Member, ...]:
    values = _enum_members(rule) if rule._from_enum else rule._values
    if not 1 <= len(values) <= 4096:
        raise SchemaError("OneOf requires 1 through 4096 allowed values")
    expected = (
        str if primitive in {"Utf8", "LargeUtf8", "Utf8View"} else
        bytes if primitive in {"Binary", "LargeBinary", "BinaryView"} or primitive.startswith("FixedSizeBinary:") else
        float if primitive in {"Float16", "Float32", "Float64"} else
        bool if primitive == "Bool" else int
    )
    payload = 0
    seen: set[_Member] = set()
    for value in values:
        if type(value) is not expected or not isinstance(value, (int, float, str, bytes)):
            raise SchemaError("OneOf member must have the exact declared scalar type")
        if type(value) is int:
            # Keep oversized Python integers out of hashing and the native bridge.
            width = int(primitive.removeprefix("UInt").removeprefix("Int"))
            signed = primitive.startswith("Int")
            if not (-(1 << (width - 1)) if signed else 0) <= value < (1 << (width - signed)):
                raise SchemaError("OneOf member is outside the declared integer domain")
        if type(value) is float and not (-float("inf") < value < float("inf")):
            raise SchemaError("OneOf requires finite floats")
        if type(value) is str or type(value) is bytes:
            length = len(_encoded_text(value)) if type(value) is str else len(value)
            if length > 4096:
                raise SchemaError("OneOf member exceeds 4096 bytes")
            payload += length
            if payload > 256 * 1024:
                raise SchemaError("OneOf exceeds its payload limit")
            admit(length)
        admit(32)
        if value in seen:
            raise SchemaError("OneOf contains duplicate canonical values")
        seen.add(value)
    return tuple(sorted(seen))


def lower_scalar_rules(
    primitive: str, metadata: list[object], remaining: int,
) -> tuple[_ScalarRules | None, int]:
    compiled: _ScalarRules = {}
    lengths: dict[str, int] = {}

    def admit(size: int) -> None:
        nonlocal remaining
        remaining -= size
        if remaining < 0:
            raise SchemaError("scalar rule declarations exceed the schema size limit")

    for rule in metadata:
        if not is_scalar_rule(rule):
            continue
        admit(24)
        if isinstance(rule, _Length):
            length = rule.value
            if type(length) is not int or not 0 <= length <= (1 << 63) - 1:
                raise SchemaError("length limits require an exact integer in 0..2**63-1")
            for key in _LENGTH_RULES[type(rule)]:
                choose = max if key.startswith("min") else min
                lengths[key] = choose(length, lengths.get(key, length))
            continue
        value: _RuleValue
        if isinstance(rule, _Literal):
            admit(len(_encoded_text(rule.value)))
            key, value = _LITERALS[type(rule)], rule.value
        elif isinstance(rule, Pattern):
            admit(len(_encoded_text(rule.expr)))
            if type(rule.mode) is not str or rule.mode not in ("search", "full"):
                raise SchemaError("Pattern mode must be search or full")
            key, value = "pattern", (rule.expr, rule.mode == "full")
        elif isinstance(rule, NotBlank):
            key, value = "not_blank", True
        elif isinstance(rule, OneOf):
            key, value = "membership", _membership(rule, primitive, admit)
        else:
            key, value = "format", _FORMATS[type(rule)]
        if key in compiled and compiled[key] != value:
            raise SchemaError(f"conflicting {key} constraints")
        compiled[key] = value
    compiled.update(lengths)
    return compiled or None, remaining
