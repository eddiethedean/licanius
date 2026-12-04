"""Check and lower phase 0.5 declarations without invoking value callbacks."""

from enum import Enum, EnumType, Flag

from . import (
    Binary, Contains, Email, EndsWith, ExactByteLength, ExactLength, LargeBinary,
    LargeUtf8, MaxByteLength, MaxLength, MinByteLength, MinLength, NotBlank,
    OneOf, Pattern, SchemaError, StartsWith, Url, Utf8, Uuid,
)

VARIABLE = (Utf8, LargeUtf8, Binary, LargeBinary)
_LENGTH_RULES = {
    MinLength: ("min_length",), MaxLength: ("max_length",),
    ExactLength: ("min_length", "max_length"), MinByteLength: ("min_byte_length",),
    MaxByteLength: ("max_byte_length",), ExactByteLength: ("min_byte_length", "max_byte_length"),
}
_LITERALS = {StartsWith: "prefix", EndsWith: "suffix", Contains: "substring"}
_FORMATS = {Email: "email", Url: "url", Uuid: "uuid"}
_METADATA = (*_LENGTH_RULES, *_LITERALS, *_FORMATS, NotBlank, Pattern, OneOf)
BUDGET = 8 * 1024 * 1024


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


def _enum_members(rule: OneOf) -> tuple[object, ...]:
    enum = rule._enum_type
    if not isinstance(enum, EnumType) or not issubclass(enum, Enum) or issubclass(enum, Flag):
        raise SchemaError("OneOf.from_enum requires a non-Flag Enum")
    # EnumType stores the name map and each declared value. Read that storage
    # rather than dispatching an enum's iteration, value property or _missing_.
    by_name = type.__getattribute__(enum, "_member_map_")
    if len(by_name) > 4096:
        raise SchemaError("OneOf.from_enum exceeds 4096 declared names")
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


def _membership(rule: OneOf, primitive: str, admit) -> tuple:
    values = _enum_members(rule) if rule._from_enum else rule._values
    if not 1 <= len(values) <= 4096:
        raise SchemaError("OneOf requires 1 through 4096 allowed values")
    expected = (
        str if primitive in {"Utf8", "LargeUtf8"} else
        bytes if primitive in {"Binary", "LargeBinary"} else
        float if primitive in {"Float32", "Float64"} else
        bool if primitive == "Bool" else int
    )
    payload = 0
    seen = set()
    for value in values:
        if type(value) is not expected:
            raise SchemaError("OneOf member must have the exact declared scalar type")
        if expected is int:
            # Keep oversized Python integers out of hashing and the native bridge.
            width = int(primitive.removeprefix("UInt").removeprefix("Int"))
            signed = primitive.startswith("Int")
            if not (-(1 << (width - 1)) if signed else 0) <= value < (1 << (width - signed)):
                raise SchemaError("OneOf member is outside the declared integer domain")
        if expected is float and not (-float("inf") < value < float("inf")):
            raise SchemaError("OneOf requires finite floats")
        if expected in (str, bytes):
            length = len(_encoded_text(value)) if expected is str else len(value)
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
    return tuple(sorted(values))


def lower_scalar_rules(primitive: str, metadata: list[object], remaining: int) -> tuple[dict | None, int]:
    compiled = {}

    def admit(size: int) -> None:
        nonlocal remaining
        remaining -= size
        if remaining < 0:
            raise SchemaError("scalar rule declarations exceed the schema size limit")

    for rule in metadata:
        if not is_scalar_rule(rule):
            continue
        admit(24)
        kind = type(rule)
        if kind in _LENGTH_RULES:
            if type(rule.value) is not int or not 0 <= rule.value <= (1 << 63) - 1:
                raise SchemaError("length limits require an exact integer in 0..2**63-1")
            for key in _LENGTH_RULES[kind]:
                choose = max if key.startswith("min") else min
                compiled[key] = choose(rule.value, compiled.get(key, rule.value))
            continue
        if kind in _LITERALS:
            admit(len(_encoded_text(rule.value)))
            key, value = _LITERALS[kind], rule.value
        elif kind is Pattern:
            admit(len(_encoded_text(rule.expr)))
            if type(rule.mode) is not str or rule.mode not in ("search", "full"):
                raise SchemaError("Pattern mode must be search or full")
            key, value = "pattern", (rule.expr, rule.mode == "full")
        elif kind is NotBlank:
            key, value = "not_blank", True
        elif kind is OneOf:
            key, value = "membership", _membership(rule, primitive, admit)
        else:
            key, value = "format", _FORMATS[kind]
        if key in compiled and compiled[key] != value:
            raise SchemaError(f"conflicting {key} constraints")
        compiled[key] = value
    return compiled or None, remaining
