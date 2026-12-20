"""Immutable declarations for comparisons within a row or list item."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Literal, TypeAlias

_PredicateInstruction: TypeAlias = tuple[int, int, tuple[str, ...], tuple[str, ...]]
_PredicateDeclaration: TypeAlias = tuple[str, tuple[str, ...], bool, list[_PredicateInstruction]]


NullPolicy = Literal["skip", "fail"]


@dataclass(frozen=True, slots=True, init=False)
class FieldRef:
    """One or more literal external field names within a scope."""

    segments: tuple[str, ...]

    def __init__(self, *segments: str) -> None:
        object.__setattr__(self, "segments", segments)


@dataclass(frozen=True, slots=True)
class Compare:
    """Compare two fields with an explicit comparison operator."""

    left: FieldRef
    op: Literal["==", "!=", "<", "<=", ">", ">="]
    right: FieldRef


@dataclass(frozen=True, slots=True, init=False)
class AllOf:
    """Require all child expressions."""

    expressions: tuple[_Expression, ...]

    def __init__(self, *expressions: _Expression) -> None:
        object.__setattr__(self, "expressions", expressions)


@dataclass(frozen=True, slots=True, init=False)
class AnyOf:
    """Require any child expression."""

    expressions: tuple[_Expression, ...]

    def __init__(self, *expressions: _Expression) -> None:
        object.__setattr__(self, "expressions", expressions)


@dataclass(frozen=True, slots=True)
class Not:
    """Negate a definite child result."""

    expression: _Expression


_Expression: TypeAlias = Compare | AllOf | AnyOf | Not


@dataclass(frozen=True, slots=True)
class RowPredicate:
    """Apply an expression at the root of each record."""

    rule_id: str
    expression: _Expression
    on_null: NullPolicy = dataclass_field(kw_only=True, default="skip")


@dataclass(frozen=True, slots=True)
class ItemPredicate:
    """Apply an expression to each present struct in one declared list."""

    rule_id: str
    scope: FieldRef
    expression: _Expression
    on_null: NullPolicy = dataclass_field(kw_only=True, default="skip")


_Declaration: TypeAlias = RowPredicate | ItemPredicate
_OPERATORS = ("==", "!=", "<", "<=", ">", ">=")


def _field_path(reference: FieldRef) -> tuple[str, ...]:
    from ._errors import SchemaError

    if type(reference) is not FieldRef:
        raise SchemaError("predicate paths require FieldRef")
    segments = reference.segments
    if (
        type(segments) is not tuple
        or not 1 <= len(segments) <= 16
        or any(type(name) is not str or not name for name in segments)
    ):
        raise SchemaError("invalid predicate field path")
    return segments


def lower_predicates(predicates: tuple[_Declaration, ...]) -> list[_PredicateDeclaration]:
    from ._errors import SchemaError

    if type(predicates) is not tuple or len(predicates) > 128:
        raise SchemaError("predicates must be an exact tuple with at most 128 declarations")
    remaining = 1024

    def lower(expression: _Expression, depth: int, instructions: list[_PredicateInstruction]) -> None:
        nonlocal remaining
        remaining -= 1
        if remaining < 0 or depth > 16:
            raise SchemaError("predicate expression exceeds the node or depth limit")
        if type(expression) is Compare:
            if type(expression.op) is not str or expression.op not in _OPERATORS:
                raise SchemaError("invalid field comparison operator")
            instructions.append((
                _OPERATORS.index(expression.op), 0,
                _field_path(expression.left), _field_path(expression.right),
            ))
        elif type(expression) is AllOf or type(expression) is AnyOf:
            children = expression.expressions
            if type(children) is not tuple or not 2 <= len(children) <= remaining:
                raise SchemaError("compound predicate requires at least two children within the node limit")
            for child in children:
                lower(child, depth + 1, instructions)
            instructions.append((6 if type(expression) is AllOf else 7, len(children), (), ()))
        elif type(expression) is Not:
            lower(expression.expression, depth + 1, instructions)
            instructions.append((8, 1, (), ()))
        else:
            raise SchemaError("unsupported predicate expression")

    declarations: list[_PredicateDeclaration] = []
    for predicate in predicates:
        if type(predicate) is ItemPredicate:
            scope = _field_path(predicate.scope)
        elif type(predicate) is RowPredicate:
            scope = ()
        else:
            raise SchemaError("expected RowPredicate or ItemPredicate")
        rule_id = predicate.rule_id
        if type(rule_id) is not str or not 1 <= len(rule_id) <= 64 or not rule_id.isascii():
            raise SchemaError("invalid predicate rule ID")
        if type(predicate.on_null) is not str or predicate.on_null not in ("skip", "fail"):
            raise SchemaError("predicate on_null must be 'skip' or 'fail'")
        instructions: list[_PredicateInstruction] = []
        lower(predicate.expression, 1, instructions)
        declarations.append((rule_id, scope, predicate.on_null == "fail", instructions))
    return declarations
