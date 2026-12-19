"""Build fresh projected output under a deterministic accounted byte ceiling."""

from __future__ import annotations

import datetime as _dt
import decimal as _decimal
from typing import TYPE_CHECKING, Literal

from ._errors import LimitExceededError

if TYPE_CHECKING:
    from ._compiled import NodeBinding, StructBinding, WireMode

Names = Literal["python", "alias"]

LIST_BASE = 64
LIST_ITEM = 8
DICT_BASE = 64
DICT_FIELD = 48
SMALL_SCALAR = 32
TEMPORAL = 64
DECIMAL = 128
TEXT_BASE = 64


class OutputBudget:
    """A single checked running total for one normalization call."""

    __slots__ = ("limit", "used")

    def __init__(self, limit: int):
        self.limit = limit
        self.used = 0

    def charge(self, size: int) -> None:
        used = self.used + size
        if used > self.limit:
            raise LimitExceededError("max_output_bytes", self.limit)
        self.used = used


def scalar_cost(value: object) -> int:
    kind = type(value)
    if value is None or kind is bool or kind is int or kind is float:
        return SMALL_SCALAR
    if kind is str:
        return TEXT_BASE + len(value.encode("utf-8", "surrogatepass"))  # type: ignore[attr-defined]
    if kind is bytes:
        return TEXT_BASE + len(value)  # type: ignore[arg-type]
    if kind is _decimal.Decimal:
        return DECIMAL
    if isinstance(value, (_dt.date, _dt.time, _dt.timedelta)):
        return TEMPORAL
    return TEMPORAL  # Interval values and other exact temporal representations.


def _text_target(node: NodeBinding) -> bool:
    """Whether a scalar position is declared as plain ``str`` or ``bytes``."""
    from ._compiled import _strip

    primitive, _ = _strip(node.annotation)
    return primitive is str or primitive is bytes


class Builder:
    """Copy validated values into fresh containers named for the selected mode."""

    __slots__ = ("mode", "names", "budget", "_keys", "_text", "_flat")

    def __init__(self, mode: WireMode, names: Names, budget: OutputBudget):
        self.mode = mode
        self.names = names
        self.budget = budget
        self._keys: dict[int, tuple[tuple[str, str, NodeBinding], ...]] = {}
        self._text: dict[int, bool] = {}
        self._flat: dict[int, tuple[tuple[tuple[str, str], ...], int] | None] = {}

    def _flat_plan(self, struct: StructBinding) -> tuple[tuple[tuple[str, str], ...], int] | None:
        """Key pairs and fixed cost for a struct whose fields are all scalars."""
        key = id(struct)
        if key in self._flat:
            return self._flat[key]
        plan = self._plan(struct)
        flat: tuple[tuple[tuple[str, str], ...], int] | None = None
        if all(node.kind not in ("struct", "list") for _, _, node in plan):
            fixed = DICT_BASE + sum(DICT_FIELD + len(out_key.encode("utf-8")) for _, out_key, _ in plan)
            flat = tuple((wire_key, out_key) for wire_key, out_key, _ in plan), fixed
        self._flat[key] = flat
        return flat

    def _plan(self, struct: StructBinding) -> tuple[tuple[str, str, NodeBinding], ...]:
        plan = self._keys.get(id(struct))
        if plan is None:
            plan = tuple(
                (
                    binding.key(self.mode),
                    binding.alias if self.names == "alias" and binding.alias is not None else binding.name,
                    binding.node,
                )
                for binding in struct.active
            )
            self._keys[id(struct)] = plan
        return plan

    def records(self, rows: list[object], root: StructBinding) -> list[dict[str, object]]:
        self.budget.charge(LIST_BASE + LIST_ITEM * len(rows))
        return [self.struct(row, root) for row in rows]

    def record_growth(self, row: object, root: StructBinding) -> dict[str, object]:
        """Build one more record of a growing list, charging it before it is kept."""
        built = self.struct(row, root)
        self.budget.charge(LIST_ITEM)
        return built

    def coerced_growth(self, row: object, root: StructBinding) -> None:
        """Charge the least one coerced record of a growing list can cost.

        Coercion changes scalars only. Structure, keys and lists cost what the
        output will. A text or binary target keeps an exact ``str`` or
        ``bytes``, and other inputs keep their cost class, so those are exact.
        Text bound for another target becomes a number, temporal or decimal,
        charged at the smallest of those. The output built after the pass is
        charged exactly.
        """
        self._least_struct(row, root)
        self.budget.charge(LIST_ITEM)

    def _least_struct(self, value: object, struct: StructBinding) -> None:
        plan = self._plan(struct)
        assert type(value) is dict
        charge = self.budget.charge
        charge(DICT_BASE)
        for wire_key, out_key, node in plan:
            charge(DICT_FIELD + len(out_key.encode("utf-8")))
            self._least_value(value[wire_key], node)

    def _least_value(self, value: object, node: NodeBinding) -> None:
        if value is None:
            self.budget.charge(SMALL_SCALAR)
        elif node.kind == "struct" and node.struct is not None:
            self._least_struct(value, node.struct)
        elif node.kind == "list" and node.item is not None:
            assert type(value) is list
            self.budget.charge(LIST_BASE + LIST_ITEM * len(value))
            item = node.item
            for element in value:
                self._least_value(element, item)
        elif type(value) is str and not self._text_target(node):
            self.budget.charge(SMALL_SCALAR)
        else:
            self.budget.charge(scalar_cost(value))

    def _text_target(self, node: NodeBinding) -> bool:
        text = self._text.get(id(node))
        if text is None:
            text = self._text[id(node)] = _text_target(node)
        return text

    def struct(self, value: object, struct: StructBinding) -> dict[str, object]:
        flat = self._flat_plan(struct)
        if flat is not None:
            return self._flat_struct(value, *flat)
        plan = self._plan(struct)
        assert type(value) is dict
        charge = self.budget.charge
        charge(DICT_BASE)
        output: dict[str, object] = {}
        for wire_key, out_key, node in plan:
            charge(DICT_FIELD + len(out_key.encode("utf-8")))
            output[out_key] = self.value(value[wire_key], node)
        return output

    def _flat_struct(self, value: object, keys: tuple[tuple[str, str], ...], fixed: int) -> dict[str, object]:
        # The same charges as struct() and value(), summed and checked once per record.
        assert type(value) is dict
        cost = fixed
        output: dict[str, object] = {}
        for wire_key, out_key in keys:
            item = value[wire_key]
            kind = type(item)
            if item is None or kind is int or kind is float or kind is bool:
                cost += SMALL_SCALAR
            else:
                cost += scalar_cost(item)
            output[out_key] = item
        self.budget.charge(cost)
        return output

    def value(self, value: object, node: NodeBinding) -> object:
        if value is None:
            self.budget.charge(SMALL_SCALAR)
            return None
        if node.kind == "struct" and node.struct is not None:
            return self.struct(value, node.struct)
        if node.kind == "list" and node.item is not None:
            assert type(value) is list
            self.budget.charge(LIST_BASE + LIST_ITEM * len(value))
            item = node.item
            return [self.value(element, item) for element in value]
        self.budget.charge(scalar_cost(value))
        return value


def _arrow_field_name_cost(field: object) -> int:
    size = len(field.name.encode("utf-8"))  # type: ignore[attr-defined]
    kind = field.type  # type: ignore[attr-defined]
    for index in range(getattr(kind, "num_fields", 0)):
        size += _arrow_field_name_cost(kind.field(index))
    value_field = getattr(kind, "value_field", None)
    if value_field is not None:
        size += _arrow_field_name_cost(value_field)
    return size


def _arrow_array_cost(value: object) -> int:
    size = 64
    for buffer in value.buffers():  # type: ignore[attr-defined]
        if buffer is not None:
            size += buffer.size
    dictionary = getattr(value, "dictionary", None)
    if dictionary is not None:
        size += _arrow_array_cost(dictionary)
    return size


def arrow_batch_cost(batch: object) -> int:
    """Charge one retained batch: its node and every buffer it keeps alive."""
    total = 64
    for column in batch.columns:  # type: ignore[attr-defined]
        total += _arrow_array_cost(column)
    return total


def arrow_schema_cost(schema: object) -> int:
    """Charge the table node and its field names."""
    total = 64
    for field in schema:  # type: ignore[attr-defined]
        total += _arrow_field_name_cost(field)
    return total


def arrow_table_cost(table: object) -> int:
    """Charge an Arrow result: table, batches, array nodes, field names and buffers."""
    total = arrow_schema_cost(table.schema)  # type: ignore[attr-defined]
    for batch in table.to_batches():  # type: ignore[attr-defined]
        total += arrow_batch_cost(batch)
    return total
