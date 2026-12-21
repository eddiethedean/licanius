"""Lazy, bounded human-readable text for retained issues."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from ._generated import DIAGNOSTIC_USES, DiagnosticScope

if TYPE_CHECKING:
    from ._adapter_protocol import ListNode, ScalarNode, StructNode
    from ._compiled import NodeBinding, StructBinding
    from ._schema import CompiledSchema
    from ._reports import ValidationIssue

_DETAIL_BYTES = 1024
_LABEL_BYTES = 128


@dataclass(frozen=True, slots=True)
class RuleDescription:
    """One bounded, shareable explanation of an effective rule.

    ``kind`` selects the sentence, ``operand`` is at most one bounded numeric
    parameter and ``unit`` names a length unit. Literal operands of equality,
    membership, text and pattern rules are never stored.
    """

    kind: str
    operand: int | float | None = None
    unit: str | None = None


def _number(value: int | float) -> str:
    if type(value) is int:
        return str(value)
    if value == 0:
        return "0"
    text = repr(float(value))
    return text[:-2] if text.endswith(".0") and "e" not in text else text


def _plural(count: int | float, unit: str) -> str:
    singular = {
        "code points": "Unicode code point", "bytes": "byte", "items": "item", "rows": "row",
    }
    if count == 1:
        return singular.get(unit, unit)
    return "Unicode code points" if unit == "code points" else unit


def _subject(unit: str | None) -> str:
    return {"code points": "Text", "bytes": "UTF-8 length", "binary": "Binary length",
            "items": "List"}.get(unit or "", "Value")


def _described(description: RuleDescription) -> str | None:
    kind, operand, unit = description.kind, description.operand, description.unit
    if kind == "gt" and operand is not None:
        return f"Value must be greater than {_number(operand)}."
    if kind == "ge" and operand is not None:
        return f"Value must be at least {_number(operand)}."
    if kind == "lt" and operand is not None:
        return f"Value must be less than {_number(operand)}."
    if kind == "le" and operand is not None:
        return f"Value must be at most {_number(operand)}."
    if kind == "multiple" and type(operand) is int:
        return f"Value must be a multiple of {operand}."
    if kind in ("min_length", "max_length", "exact_length") and type(operand) is int and unit:
        noun = "binary" if unit == "binary" else unit
        measure = "bytes" if noun == "binary" else noun
        word = {"min_length": "at least", "max_length": "at most", "exact_length": "exactly"}[kind]
        if kind == "min_length" and operand == 1 and unit == "code points":
            return "Text must not be empty."
        if unit == "bytes":
            return f"UTF-8 length must be {word} {operand} {_plural(operand, 'bytes')}."
        if unit == "binary":
            return f"Binary length must be {word} {operand} {_plural(operand, 'bytes')}."
        if unit == "items":
            return f"List must contain {word} {operand} {_plural(operand, 'items')}."
        return f"Text must contain {word} {operand} {_plural(operand, measure)}."
    if kind == "strict_monotonic":
        return "Values must be strictly increasing."
    if kind == "monotonic":
        return "Values must be nondecreasing."
    if kind == "step" and type(operand) is int:
        return f"The difference from the previous value must be {operand}."
    if kind in ("group_min", "group_max", "group_exact") and type(operand) is int:
        word = {"group_min": "at least", "group_max": "at most", "group_exact": "exactly"}[kind]
        return f"Group must contain {word} {operand} {_plural(operand, 'rows')}."
    return None


def _clip(text: str, limit: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    return encoded[: limit - 3].decode("utf-8", errors="ignore") + "…"


def _escape(text: str) -> str:
    return "".join(
        ch if 32 <= ord(ch) < 127 or ord(ch) >= 160 else f"\\u{ord(ch):04x}" for ch in text
    )


def issue_message(issue: ValidationIssue) -> str:
    owner = "field" if issue.field_index is not None else "unbound"
    use = DIAGNOSTIC_USES.get((issue.code, issue.scope, owner))
    if use is None:
        # Display fallback only. Construction already rejects unknown uses.
        return "Validation failed."
    generic, recipe = use
    description = issue._description
    if description is not None:
        specific = _described(cast(RuleDescription, description))
        if specific is not None:
            return specific
    if recipe == "types":
        expected, actual = issue.expected_type, issue.actual_type
        if expected and actual:
            return _clip(
                f"Expected {_escape(expected)[:_LABEL_BYTES]}, received {_escape(actual)[:_LABEL_BYTES]}.",
                _DETAIL_BYTES,
            )
        if expected:
            return _clip(f"Expected {_escape(expected)[:_LABEL_BYTES]}.", _DETAIL_BYTES)
    return generic


def issue_text(issue: ValidationIssue) -> str:
    parts: list[str] = []
    if issue.scope is DiagnosticScope.SCHEMA:
        parts.append("Schema")
    elif issue.row is not None:
        parts.append(f"Row {issue.row}")
    if issue.path:
        parts.append(issue.render_path())
    if issue.rule_id is not None:
        parts.append(f"rule {_escape(issue.rule_id)}")
    if issue.component is not None:
        parts.append(f"component {_escape(issue.component)}")
    message = issue.message
    if not parts:
        return _clip(message, _DETAIL_BYTES)
    return _clip(" · ".join(parts) + " — " + message, _DETAIL_BYTES)


def _length(kind: str, low: object, high: object, unit: str) -> Parameters | None:
    if type(low) is int and low == high:
        return "exact_length", low, unit
    operand = low if kind.startswith("min") else high
    if type(operand) is not int:
        return None
    return ("min_length" if kind.startswith("min") else "max_length"), operand, unit


Parameters = tuple[str, int | float | None, str | None]


def parameters(
    schema: CompiledSchema, code: str, path: tuple[str | int, ...], rule_id: object, component: object,
) -> Parameters | None:
    """Read only displayable parameters from the immutable lowered declaration."""
    declaration = schema._wire(schema._preferred_mode).description
    if rule_id is not None:
        for kind, identifier, _, _, _, strict, step, lower, upper in declaration.dataset_rules:
            if rule_id != identifier:
                continue
            if kind == "SequenceStep" and code == "sequence_step":
                return "step", step, None
            if kind == "Monotonic" and code == "not_monotonic":
                return ("strict_monotonic" if strict else "monotonic"), None, None
            if kind == "GroupCount" and code == "group_count_bounds":
                if lower is not None and upper is not None and lower != upper:
                    return None
                bound = lower or upper
                if bound is not None:
                    label = "group_exact" if lower == upper else "group_min" if lower else "group_max"
                    return label, int.from_bytes(bound[1], "little", signed=True), None
        return None
    if not path or code not in (
        "lower_bound", "upper_bound", "not_multiple_of", "min_length", "max_length",
        "min_byte_length", "max_byte_length",
    ):
        return None
    tree: ScalarNode | StructNode | ListNode | None = declaration.nested_tree
    struct: StructBinding | None = schema._binding
    node: NodeBinding | None = None
    index = None
    for segment in path:
        if type(segment) is str and struct is not None:
            field = struct.by_name.get(segment)
            if field is None or field.index is None:
                return None
            index, node = field.index, field.node
            if tree is not None:
                if tree[0] != "struct":
                    return None
                tree = tree[1][index][1][2]
        elif type(segment) is int and node is not None and tree is not None and tree[0] == "list":
            node, tree = node.item, tree[3][2]
        else:
            return None
        struct = node.struct if node is not None else None
    if tree is not None:
        if tree[0] == "list" and code in ("min_length", "max_length"):
            return _length(code, tree[1], tree[2], "items")
        if tree[0] != "scalar":
            return None
        index = tree[1]
    if index is None:
        return None
    exact = declaration.exact_rules[index]
    if exact is not None:
        # Interval components use inclusive integer bounds after lowering.
        # Exact temporal ticks and decimal coefficients stay private.
        if type(component) is str and exact[2] is not None:
            for part, ordered in exact[2][3]:
                if part != component:
                    continue
                minimum, maximum, _, _, divisor, _ = ordered
                if code == "not_multiple_of" and divisor is not None:
                    return "multiple", int(divisor), None
                if minimum != maximum:
                    if code == "lower_bound" and minimum is not None:
                        return "ge", int(minimum), None
                    if code == "upper_bound" and maximum is not None:
                        return "le", int(maximum), None
        return None
    _, primitive, _, low, high, rules = declaration.fields[index]
    if code in ("lower_bound", "upper_bound"):
        # Coincident bounds can disclose a hidden equality target.
        numeric = float if primitive.startswith("Float") else int
        if low and high and numeric(low[0]) == numeric(high[0]):
            return None
        endpoint = low if code == "lower_bound" else high
        if endpoint is None:
            return None
        label = "g" if code == "lower_bound" else "l"
        return label + ("e" if endpoint[1] else "t"), numeric(endpoint[0]), None
    if code == "not_multiple_of":
        if primitive.startswith(("Int", "UInt")):
            for name, value in rules:
                if name == "multiple_of":
                    return "multiple", int(value), None
        return None
    lengths = dict(declaration.scalar_rules[index] or ())
    if "byte" in code:
        return _length(code, lengths.get("min_byte_length"), lengths.get("max_byte_length"), "bytes")
    unit = "binary" if primitive.endswith("Binary") else "code points"
    return _length(code, lengths.get("min_length"), lengths.get("max_length"), unit)
