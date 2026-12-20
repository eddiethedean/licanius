"""Immutable declarations for ordered Arrow datasets."""

from dataclasses import dataclass, field as option
from typing import TypeAlias

from ._exact import Coefficient
from ._predicates import FieldRef, NullPolicy


@dataclass(frozen=True, slots=True)
class Monotonic:
    """Check ascending order between adjacent values."""

    rule_id: str
    field: FieldRef
    strict: bool = option(kw_only=True, default=False)
    on_null: NullPolicy = option(kw_only=True, default="skip")


@dataclass(frozen=True, slots=True)
class SequenceStep:
    """Check the exact difference between adjacent integers."""

    rule_id: str
    field: FieldRef
    step: int = option(kw_only=True, default=1)
    on_null: NullPolicy = option(kw_only=True, default="skip")


@dataclass(frozen=True, slots=True)
class GroupCount:
    """Check inclusive size bounds for contiguous ordered groups."""

    rule_id: str
    by: tuple[FieldRef, ...] = option(kw_only=True)
    lower: int | None = option(kw_only=True, default=None)
    upper: int | None = option(kw_only=True, default=None)


@dataclass(frozen=True, slots=True)
class GroupSum:
    """Check inclusive exact sum bounds for contiguous ordered groups."""

    rule_id: str
    field: FieldRef
    by: tuple[FieldRef, ...] = option(kw_only=True)
    lower: int | Coefficient | None = option(kw_only=True, default=None)
    upper: int | Coefficient | None = option(kw_only=True, default=None)
    on_null: NullPolicy = option(kw_only=True, default="skip")


DatasetRule: TypeAlias = Monotonic | SequenceStep | GroupCount | GroupSum
_Bound: TypeAlias = tuple[bool, bytes]
_DatasetDeclaration: TypeAlias = tuple[
    str, str, str | None, tuple[str, ...], bool, bool, int, _Bound | None, _Bound | None
]


def lower_dataset_rules(rules: tuple[DatasetRule, ...]) -> list[_DatasetDeclaration]:
    from ._errors import SchemaError

    def name(reference: FieldRef) -> str:
        if (type(reference) is not FieldRef or len(reference.segments) != 1
                or type(reference.segments[0]) is not str):
            raise SchemaError("dataset operands require one literal external field name")
        return reference.segments[0]

    def bound(value: int | Coefficient | None) -> _Bound | None:
        if value is None:
            return None
        decimal = type(value) is Coefficient
        number = value.value if type(value) is Coefficient else value
        if type(number) is not int or number.bit_length() > 319:
            raise SchemaError("invalid dataset bound")
        return decimal, number.to_bytes(40, "little", signed=True)

    if type(rules) is not tuple or len(rules) > 128:
        raise SchemaError("dataset_rules must be an exact tuple of at most 128 declarations")
    declarations: list[_DatasetDeclaration] = []
    for rule in rules:
        if type(rule) not in (Monotonic, SequenceStep, GroupCount, GroupSum):
            raise SchemaError("unknown dataset declaration")
        rule_id = rule.rule_id
        if type(rule_id) is not str or not 1 <= len(rule_id) <= 64 or not rule_id.isascii():
            raise SchemaError("invalid dataset rule ID")
        operand = None if isinstance(rule, GroupCount) else name(rule.field)
        policy = "skip" if isinstance(rule, GroupCount) else rule.on_null
        if type(policy) is not str or policy not in ("skip", "fail"):
            raise SchemaError("invalid dataset null policy")
        keys: tuple[str, ...] = ()
        low = high = None
        if type(rule) is GroupCount or type(rule) is GroupSum:
            if type(rule.by) is not tuple or not 1 <= len(rule.by) <= 8:
                raise SchemaError("dataset group keys require an exact tuple of one to eight fields")
            keys = tuple(name(key) for key in rule.by)
            low, high = bound(rule.lower), bound(rule.upper)
        strict = rule.strict if type(rule) is Monotonic else False
        step = rule.step if type(rule) is SequenceStep else 0
        if type(strict) is not bool or type(step) is not int or step.bit_length() > 64:
            raise SchemaError("invalid dataset strict flag or sequence step")
        declarations.append((type(rule).__name__, rule_id, operand, keys,
                             policy == "fail", strict, step, low, high))
    return declarations
