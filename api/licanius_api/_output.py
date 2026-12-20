"""Build fresh projected output under a deterministic accounted byte ceiling."""

from __future__ import annotations

import datetime as _dt
import decimal as _decimal
from collections.abc import Callable
from functools import cache
from sys import modules
from typing import TYPE_CHECKING, Literal, cast

from ._errors import LimitExceededError

if TYPE_CHECKING:
    from ._compiled import NodeBinding, StructBinding, WireMode

Names = Literal["python", "alias"]

LIST_BASE = 64
ARROW_TABLE_BASE = 64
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


_NativePlan = tuple[object, ...] | None
_NativeBuild = Callable[
    [object, object, int, int, type, bool, bool, "list[object] | None", "int | None", "type | None"],
    "tuple[object, int] | None",
]

# Declared scalar types whose validated values are numbers, booleans, decimals
# or temporal values, none of which costs more than ``DECIMAL``. Only exact
# ``str`` and ``bytes`` values grow with their contents.
_BOUNDED_PYTHON = (int, float, bool, _decimal.Decimal, _dt.date, _dt.datetime, _dt.time, _dt.timedelta)
_BOUNDED_DECLARED = (
    "Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32", "UInt64", "Float32", "Float64", "Bool",
)


def _native_build() -> _NativeBuild | None:
    """The copier exported by any loaded adapter, which applies this module's cost model."""
    for name in ("licanius_records._provider", "licanius_json._provider", "licanius_arrow._provider"):
        build = getattr(modules.get(name), "build_output", None)
        if build is not None:
            return cast(_NativeBuild, build)
    return None


@cache
def _bounded_kinds() -> tuple[object, ...]:
    from . import _exact, _types

    declared = tuple(getattr(_types, name) for name in _BOUNDED_DECLARED)
    return _BOUNDED_PYTHON + declared + (_exact.Date32, _exact.Date64)


def _bounded(primitive: object) -> bool:
    # Identity, since annotations need not be hashable.
    return any(primitive is kind for kind in _bounded_kinds())


def _text_target(node: NodeBinding) -> bool:
    """Whether a scalar position is declared as plain ``str`` or ``bytes``."""
    from ._compiled import _strip

    primitive, _ = _strip(node.annotation)
    return primitive is str or primitive is bytes


class _Shapes:
    """Derived output shapes, keyed by the immutable binding objects themselves.

    Holding the bindings keeps their identities from being reused while cached.
    """

    __slots__ = ("keys", "text", "flat", "native", "identity", "bounds")

    def __init__(self) -> None:
        self.keys: dict[StructBinding, tuple[tuple[str, str, NodeBinding], ...]] = {}
        self.text: dict[NodeBinding, bool] = {}
        self.flat: dict[StructBinding, tuple[tuple[tuple[str, str], ...], int] | None] = {}
        self.native: dict[StructBinding, tuple[object, ...]] = {}
        self.identity: dict[StructBinding, bool] = {}
        self.bounds: dict[StructBinding, int | None] = {}


# Started afresh once this many structs are cached for one mode and naming.
_SHAPE_LIMIT = 4096
_SHAPES: dict[tuple[str, str], _Shapes] = {}


class Builder:
    """Copy validated values into fresh containers named for the selected mode."""

    __slots__ = (
        "mode", "names", "budget", "fresh", "sources", "_keys", "_text", "_flat", "_native", "_identity", "_bounds",
    )

    def __init__(
        self, mode: WireMode, names: Names, budget: OutputBudget, *,
        fresh: bool = False, sources: list[object] | None = None,
    ):
        self.mode = mode
        self.names = names
        self.budget = budget
        # The values were built for this call, so records keyed for output can be kept.
        self.fresh = fresh
        # The records given to a kernel that returns unchanged flat records as they came.
        self.sources = sources
        # Shapes depend only on the bindings, mode and names, so calls share them.
        shapes = _SHAPES.get((mode, names))
        if shapes is None or len(shapes.keys) > _SHAPE_LIMIT:
            shapes = _SHAPES[mode, names] = _Shapes()
        self._keys = shapes.keys
        self._text = shapes.text
        self._flat = shapes.flat
        self._native = shapes.native
        self._identity = shapes.identity
        self._bounds = shapes.bounds

    def _bound(self, struct: StructBinding) -> int | None:
        """The most one validated record can cost, when no position can grow."""
        key = struct
        if key in self._bounds:
            return self._bounds[key]
        from ._compiled import _strip

        # A struct that contains itself has no bound.
        self._bounds[key] = None
        bound = DICT_BASE
        for _, out_key, node in self._plan(struct):
            if node.kind == "struct" and node.struct is not None:
                nested = self._bound(node.struct)
                if nested is None:
                    return None
                cost = max(nested, SMALL_SCALAR)
            elif node.kind == "scalar" and _bounded(_strip(node.annotation)[0]):
                cost = DECIMAL
            else:
                return None
            bound += DICT_FIELD + len(out_key.encode("utf-8")) + cost
        self._bounds[key] = bound
        return bound

    def _keeps_keys(self, struct: StructBinding) -> bool:
        """Whether every nested record is keyed for output exactly as it arrives."""
        same = self._identity.get(struct)
        if same is None:
            same = True
            for wire_key, out_key, node in self._plan(struct):
                while node.kind == "list" and node.item is not None:
                    node = node.item
                if wire_key != out_key or (
                    node.kind == "struct" and node.struct is not None and not self._keeps_keys(node.struct)
                ):
                    same = False
                    break
            self._identity[struct] = same
        return same

    def _native_plan(self, struct: StructBinding) -> tuple[object, ...]:
        plan = self._native.get(struct)
        if plan is None:
            plan = ("struct", tuple(
                (wire_key, out_key, self._native_node(node)) for wire_key, out_key, node in self._plan(struct)
            ))
            self._native[struct] = plan
        return plan

    def _native_node(self, node: NodeBinding) -> _NativePlan:
        if node.kind == "struct" and node.struct is not None:
            return self._native_plan(node.struct)
        if node.kind == "list" and node.item is not None:
            return ("list", self._native_node(node.item))
        return None

    def _build(self, value: object, root: StructBinding, single: bool) -> object | None:
        """Copy natively when an adapter provides the copier; ``None`` means build in Python."""
        build = _native_build()
        if build is None:
            return None
        budget = self.budget
        copy, sources = True, None
        if self._keeps_keys(root):
            if self.fresh:
                copy = False
            elif self.sources is not None and not single and self._flat_plan(root) is not None:
                copy, sources = False, self.sources
        bound = None if copy else self._bound(root)
        row_type: type | None = None
        if (
            sources is value and type(sources) is list and len(sources) >= 8192
            and bound is not None and len(root.active) == 1
            and budget.used + LIST_BASE + len(sources) * (LIST_ITEM + bound) <= budget.limit
        ):
            # Amortize a private key layout over a large unchanged batch.
            # CPython can share keys between instance dictionaries. Each
            # row owns its values and the class stays local to this call.
            class _Row:
                pass

            row_type = _Row
        result = build(
            value, self._native_plan(root), budget.limit, budget.used, _decimal.Decimal, single, copy, sources,
            bound, row_type,
        )
        if result is None:
            raise LimitExceededError("max_output_bytes", budget.limit)
        output, budget.used = result
        return output

    def _flat_plan(self, struct: StructBinding) -> tuple[tuple[tuple[str, str], ...], int] | None:
        """Key pairs and fixed cost for a struct whose fields are all scalars."""
        key = struct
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
        plan = self._keys.get(struct)
        if plan is None:
            plan = tuple(
                (
                    binding.key(self.mode),
                    binding.alias if self.names == "alias" and binding.alias is not None else binding.name,
                    binding.node,
                )
                for binding in struct.active
            )
            self._keys[struct] = plan
        return plan

    def records(self, rows: list[object], root: StructBinding) -> list[dict[str, object]]:
        if type(rows) is list:
            built = self._build(rows, root, False)
            if built is not None:
                return cast(list[dict[str, object]], built)
        self.budget.charge(LIST_BASE + LIST_ITEM * len(rows))
        return [self._struct(row, root) for row in rows]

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
        text = self._text.get(node)
        if text is None:
            text = self._text[node] = _text_target(node)
        return text

    def struct(self, value: object, struct: StructBinding) -> dict[str, object]:
        built = self._build(value, struct, True)
        if built is not None:
            return cast(dict[str, object], built)
        return self._struct(value, struct)

    def _struct(self, value: object, struct: StructBinding) -> dict[str, object]:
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
            return self._struct(value, node.struct)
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
    return size


def _arrow_array_cost(value: object) -> int:
    kind = value.type  # type: ignore[attr-defined]
    size = 64
    # PyArrow flattens descendant buffers into buffers(). Charge this
    # node's prefix and visit its children to account for their nodes too.
    for buffer in value.buffers()[:kind.num_buffers]:  # type: ignore[attr-defined]
        if buffer is not None:
            size += buffer.size
    if kind.num_fields:
        if hasattr(value, "field"):
            children = [value.field(index) for index in range(kind.num_fields)]
        elif hasattr(value, "run_ends"):
            children = [value.run_ends, value.values]  # type: ignore[attr-defined]
        else:
            children = [value.values]  # type: ignore[attr-defined]
        size += sum(_arrow_array_cost(child) for child in children)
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
    total = ARROW_TABLE_BASE
    for field in schema:  # type: ignore[attr-defined]
        total += _arrow_field_name_cost(field)
    return total


def arrow_table_cost(table: object) -> int:
    """Charge an Arrow result: table, batches, array nodes, field names and buffers."""
    total = arrow_schema_cost(table.schema)  # type: ignore[attr-defined]
    for batch in table.to_batches():  # type: ignore[attr-defined]
        total += arrow_batch_cost(batch)
    return total
