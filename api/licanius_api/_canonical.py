"""Resolve input spellings, projection policies and embedded JSON before native checks.

The canonical route rewrites each dict into one keyed by Python names. Native
validation then sees exactly one key per active field. Name findings
(``forbidden_name``, ``duplicate_field``) and malformed embedded payloads
(``invalid_json``) are recorded here. Their fields are removed from the
canonical dict, so the matching native ``missing_field`` findings are
suppressed by path.
"""

from __future__ import annotations

import json as _json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ._errors import LimitExceededError
from ._generated import DiagnosticCode

if TYPE_CHECKING:
    from ._compiled import NodeBinding, StructBinding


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


class _Duplicate(ValueError):
    pass


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _Duplicate(key)
        result[key] = value
    return result


def _constant(token: str) -> object:
    raise ValueError(f"non-standard JSON token {token}")


def decode_embedded(value: object) -> tuple[bool, object]:
    """Decode one embedded payload. Return (ok, value)."""
    if type(value) is bytes:
        try:
            text = value.decode("utf-8")
        except UnicodeDecodeError:
            return False, None
    elif type(value) is str:
        text = value
    else:
        return True, value  # Already structured: native checks the layout.
    try:
        return True, _json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
    except RecursionError:
        raise LimitExceededError("embedded_json_depth", 1000) from None
    except (ValueError, _Duplicate):
        return False, None


class Canonicalizer:
    """Rewrite one row at a time for a bound model and its effective formats."""

    __slots__ = ("root", "formats", "findings", "suppressed")

    def __init__(self, root: StructBinding, formats: dict[tuple[str, ...], object]):
        self.root = root
        self.formats = formats
        self.findings: list[Finding] = []
        self.suppressed: list[tuple[str | int, ...]] = []

    def row(self, value: object) -> object:
        self.findings = []
        self.suppressed = []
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
                output[key] = item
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
                self.suppressed.append(field_path)
                continue
            found = spellings.get(binding.name)
            if not found:
                continue
            if len(found) > 1:
                self.findings.append(Finding(DiagnosticCode.DUPLICATE_FIELD, index, field_path, found[1][0]))
                self.suppressed.append(field_path)
                continue
            item = found[0][1]
            field_names = (*names, binding.name)
            fmt = self.formats.get(field_names)
            if fmt is not None:
                ok, item = decode_embedded(item)
                if not ok:
                    self.findings.append(Finding(DiagnosticCode.INVALID_JSON, index, field_path))
                    self.suppressed.append(field_path)
                    continue
            output[binding.name] = self._value(item, binding.node, field_path, field_names, index)
        return output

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


# ---------------------------------------------------------------------------
# Exact JSON re-encoding for the canonical JSON route


class _Token(str):
    """A numeric token preserved exactly from the source document."""

    __slots__ = ()


def loads_exact(data: bytes) -> object:
    """Decode a top-level JSON document, keeping number tokens and rejecting duplicate keys."""
    from ._errors import JsonDocumentError

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise JsonDocumentError("invalid_utf8", error.start) from None
    try:
        return _json.loads(
            text, object_pairs_hook=_pairs, parse_constant=_constant,
            parse_int=_Token, parse_float=_Token,
        )
    except _Duplicate:
        raise JsonDocumentError("duplicate_key", 0) from None
    except _json.JSONDecodeError as error:
        raise JsonDocumentError("invalid_json", error.pos) from None
    except RecursionError:
        raise LimitExceededError("json_depth", 1000) from None
    except ValueError:
        raise JsonDocumentError("invalid_json", 0) from None


def dumps_exact(value: object) -> str:
    """Encode a decoded document, writing preserved number tokens unchanged."""
    parts: list[str] = []
    encode = _json.encoder.encode_basestring_ascii  # type: ignore[attr-defined]

    def write(item: object) -> None:
        if isinstance(item, _Token):
            parts.append(str.__str__(item))
        elif type(item) is str:
            parts.append(encode(item))
        elif item is None:
            parts.append("null")
        elif item is True:
            parts.append("true")
        elif item is False:
            parts.append("false")
        elif type(item) is dict:
            parts.append("{")
            first = True
            for key, element in item.items():
                if not first:
                    parts.append(",")
                first = False
                parts.append(encode(key))
                parts.append(":")
                write(element)
            parts.append("}")
        elif type(item) is list:
            parts.append("[")
            for index, element in enumerate(item):
                if index:
                    parts.append(",")
                write(element)
            parts.append("]")
        else:
            raise TypeError("unexpected decoded JSON value")

    write(value)
    return "".join(parts)


def plain(value: object) -> object:
    """Convert preserved tokens to Python numbers for normalized output."""
    if isinstance(value, _Token):
        text = str.__str__(value)
        if any(ch in text for ch in ".eE"):
            return float(text)
        return int(text)
    if type(value) is dict:
        return {key: plain(element) for key, element in value.items()}
    if type(value) is list:
        return [plain(element) for element in value]
    return value
