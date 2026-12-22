"""Resolve input spellings, projection policies and embedded JSON before native checks.

The canonical route rewrites each dict into one keyed by Python names. Native
validation then sees exactly one key per active field. Name findings
(``forbidden_name``, ``duplicate_field``) and malformed embedded payloads
(``invalid_json``) are recorded here. Their fields are removed from the
canonical dict so their findings can replace the matching native
``missing_field`` findings in place.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ._generated import DiagnosticCode

if TYPE_CHECKING:
    from ._compiled import NodeBinding, StructBinding, WireMode


class JsonFormat:
    """JSON objects and arrays encoded in a text or bytes field, or a whole document."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "JsonFormat()"

    def __eq__(self, other: object) -> bool:
        return type(other) is JsonFormat

    def __hash__(self) -> int:
        return hash(JsonFormat)


@dataclass(frozen=True, slots=True)
class Finding:
    code: DiagnosticCode
    field_index: int
    path: tuple[str | int, ...]
    source_name: str | None = None


class Canonicalizer:
    """Rewrite one row at a time for a bound model and its effective formats."""

    __slots__ = ("root", "formats", "findings", "decode", "mode")

    def __init__(
        self, root: StructBinding, formats: dict[tuple[str, ...], object],
        decode: Callable[[object], tuple[bool, object]] | None = None,
        *, mode: WireMode = "canonical",
    ):
        self.root = root
        self.formats = formats
        self.decode = decode
        self.mode: WireMode = mode
        self.findings: list[Finding] = []

    def row(self, value: object) -> object:
        self.findings = []
        if type(value) is not dict:
            return value
        return self._struct(value, self.root, (), (), None)

    def _struct(
        self, value: dict[object, object], struct: StructBinding, path: tuple[str | int, ...],
        names: tuple[str, ...], top: int | None,
    ) -> dict[object, object]:
        output: dict[object, object] = {}
        spellings: dict[str, list[tuple[str, object]]] = {}
        forbidden: set[str] = set()
        lookup = struct.lookup
        for key, item in value.items():
            if type(key) is not str:
                # Preserve its position among unexpected keys for the native
                # scan without hashing or comparing the caller's key again.
                output[object()] = None
                continue
            entry = lookup.get(key)
            if entry is None:
                if struct.extra != "ignore":
                    output[key] = item
                continue
            binding, python_of_alias = entry
            if not binding.active:
                if (binding.if_present or struct.extra) != "ignore":
                    output[key] = item
                continue
            if python_of_alias and not binding.allow_name:
                forbidden.add(binding.name)
                continue
            spellings.setdefault(binding.name, []).append((key, item))
        for binding in struct.active:
            index = binding.index if top is None else top
            assert index is not None
            field_path = (*path, binding.name)
            if binding.name in forbidden:
                self.findings.append(Finding(DiagnosticCode.FORBIDDEN_NAME, index, field_path, binding.name))
                continue
            found = spellings.get(binding.name)
            if not found:
                continue
            if len(found) > 1:
                self.findings.append(Finding(DiagnosticCode.DUPLICATE_FIELD, index, field_path, found[1][0]))
                continue
            item = found[0][1]
            field_names = (*names, binding.name)
            fmt = self.formats.get(field_names)
            if fmt is not None:
                assert self.decode is not None
                ok, item = self.decode(item)
                if not ok:
                    self.findings.append(Finding(DiagnosticCode.INVALID_JSON, index, field_path))
                    continue
            output[binding.key(self.mode)] = self._value(item, binding.node, field_path, field_names, index)
        return output

    def bound_row(self, values: object) -> object:
        """Rewrite the private ordered row in place, leaving source columns untouched."""
        assert type(values) is list
        self.findings = []
        missing = None
        for position, binding in enumerate(self.root.active):
            index = binding.index
            assert index is not None
            name = (binding.name,)
            item = values[position]
            if name in self.formats:
                assert self.decode is not None
                ok, item = self.decode(item)
                if not ok:
                    self.findings.append(Finding(DiagnosticCode.INVALID_JSON, index, name))
                    # A fresh marker cannot collide with any caller-provided cell.
                    if missing is None:
                        missing = object()
                    values[position] = missing
                    continue
            values[position] = self._value(item, binding.node, name, name, index)
        return values if missing is None else (values, missing)

    def _value(
        self, value: object, node: NodeBinding, path: tuple[str | int, ...], names: tuple[str, ...], top: int,
    ) -> object:
        if node.kind == "struct" and node.struct is not None and type(value) is dict:
            return self._struct(value, node.struct, path, names, top)
        if node.kind == "list" and node.item is not None and type(value) is list:
            item = node.item
            if item.kind == "scalar":
                return value
            return [self._value(element, item, (*path, index), names, top) for index, element in enumerate(value)]
        return value


def needs_canonical(root: StructBinding, formats: dict[tuple[str, ...], object]) -> bool:
    return not root.simple or any(fmt is not None for fmt in formats.values())
