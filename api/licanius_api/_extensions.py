"""Canonical Arrow extensions. The annotation keeps storage and placement separate."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, ClassVar

from . import _types as t
from ._collections import FixedSizeList
from ._errors import SchemaError
from ._exact import TimeUnit

STORAGE = (t.Dictionary, t.RunEndEncoded, t.EncodingChain)


@dataclass(frozen=True, slots=True)
class Extension:
    name: str
    parameters: tuple[tuple[str, Any], ...] = ()
    storage: object = None
    _family: ClassVar[str] = "arrow"

    def storage_index(self, rules: list[object]) -> int | None:
        # Annotated flattens the storage rules immediately before this marker.
        # The same encoding object may also occur outside the extension.
        if self.storage is None:
            return None
        index = None
        for i, rule in enumerate(rules):
            if rule is self:
                break
            if isinstance(rule, STORAGE):
                index = i
        return index


def _declare(annotation: Any, name: str, parameters: dict[str, Any]) -> Any:
    from ._compiler import _bound_items

    _, optional, rules = _bound_items(annotation)
    if optional or any(isinstance(r, Extension) for r in rules):
        raise SchemaError(
            "extension storage must be required and cannot be an extension"
        )
    layers = [r for r in rules if isinstance(r, STORAGE)]
    if len(layers) > 1 or (layers and name != "arrow.opaque"):
        raise SchemaError("invalid extension storage encoding")
    return Annotated[
        annotation,
        Extension(name, tuple(parameters.items()), layers[0] if layers else None),
    ]


Uuid = Annotated[bytes, t.FixedSizeBinary(16), Extension("arrow.uuid")]
Bool8 = Annotated[t.Int8, Extension("arrow.bool8")]


def Json(storage: Any) -> Any:
    if not any(
        storage is allowed for allowed in (str, t.Utf8, t.LargeUtf8, t.Utf8View)
    ):
        raise SchemaError("Arrow JSON requires unencoded UTF-8 storage")
    return _declare(storage, "arrow.json", {})


def _name(value: object) -> str:
    if type(value) is not str:
        raise SchemaError("extension names must be strings")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise SchemaError("invalid extension name") from None
    return value


def Opaque(storage: Any, *, vendor_name: str, type_name: str) -> Any:
    return _declare(
        storage,
        "arrow.opaque",
        {"vendor_name": _name(vendor_name), "type_name": _name(type_name)},
    )


def _size(n: Any) -> int:
    if type(n) is not int or not 0 <= n < 2**31:
        raise SchemaError(
            "tensor dimensions must be nonnegative signed 32-bit integers"
        )
    return n


def _vector(values: Any) -> tuple[Any, ...]:
    if type(values) not in (tuple, list):
        raise SchemaError("expected a tensor parameter sequence")
    return tuple(values)


def _tensor(
    rank: int, dim_names: Any = None, permutation: Any = None, uniform_shape: Any = None
) -> dict[str, Any]:
    if not _size(rank):
        raise SchemaError("tensor rank must be positive")
    result: dict[str, Any] = {}
    if dim_names is not None:
        result["dim_names"] = tuple(_name(n) for n in _vector(dim_names))
    if permutation is not None:
        order = tuple(_size(n) for n in _vector(permutation))
        if len(order) != rank or len(set(order)) != rank or max(order) >= rank:
            raise SchemaError("invalid tensor permutation")
        if any(i != n for i, n in enumerate(order)):
            result["permutation"] = order
    if uniform_shape is not None:
        shape = tuple(None if n is None else _size(n) for n in _vector(uniform_shape))
        if len(shape) != rank:
            raise SchemaError("wrong uniform shape rank")
        if any(n is not None for n in shape):
            result["uniform_shape"] = shape
    if any(len(v) != rank for v in result.values()):
        raise SchemaError("wrong tensor parameter rank")
    return result


def _width(shape: tuple[int, ...]) -> int:
    if 0 in shape:
        return 0
    width = 1
    for n in shape:
        width = _size(width * n)
    return width


def FixedShapeTensor(
    item: Any, *, shape: Any, dim_names: Any = None, permutation: Any = None
) -> Any:
    dims = tuple(_size(n) for n in _vector(shape))
    params = _tensor(len(dims), dim_names, permutation)
    params["shape"] = dims
    return _declare(
        Annotated[list[item], FixedSizeList(_width(dims))],
        "arrow.fixed_shape_tensor",
        params,
    )


def _struct(**fields: Any) -> type:
    from ._schema import ValidationModel

    return type("Storage", (ValidationModel,), {"__annotations__": fields})


def VariableShapeTensor(
    item: Any,
    *,
    rank: int,
    uniform_shape: Any = None,
    dim_names: Any = None,
    permutation: Any = None,
) -> Any:
    params = _tensor(rank, dim_names, permutation, uniform_shape)
    storage = _struct(
        data=list[item], shape=Annotated[list[t.Int32], FixedSizeList(rank)]
    )
    return _declare(storage, "arrow.variable_shape_tensor", params)


def TimestampWithOffset(
    unit: TimeUnit, *, offset_storage: t.Dictionary | t.RunEndEncoded | None = None
) -> Any:
    if unit not in ("s", "ms", "us", "ns") or type(offset_storage) not in (
        type(None),
        t.Dictionary,
        t.RunEndEncoded,
    ):
        raise SchemaError("invalid timestamp unit or offset storage")
    offset = t.Int16 if offset_storage is None else Annotated[t.Int16, offset_storage]
    storage = _struct(
        timestamp=Annotated[datetime, t.Timestamp(unit, "UTC")], offset_minutes=offset
    )
    return _declare(storage, "arrow.timestamp_with_offset", {})


def _children(
    kind: dict[str, Any], names: tuple[str, str]
) -> tuple[dict[str, Any], dict[str, Any]]:
    fields = kind["fields"]
    if (
        kind != {"kind": "struct", "fields": fields, "extra": "forbid", "excluded": []}
        or len(fields) != 2
    ):
        raise SchemaError("extension requires a two-field storage struct")
    for name, f in zip(names, fields):
        expected = {
            "name": name,
            "nullable": False,
            "alias": None,
            "accept": [],
            "allow_name": False,
            "type": f["type"],
            "rules": [],
        }
        if name == "offset_minutes" and f["rules"]:
            if len(f["rules"]) != 1 or f["rules"][0]["kind"] not in (
                "dictionary",
                "run_end",
            ):
                raise SchemaError("invalid offset storage")
            expected["rules"] = f["rules"]
        # The contract decoder already checked and inferred the field family.
        if {k: v for k, v in f.items() if k != "family"} != expected:
            raise SchemaError("invalid extension storage fields")
    return fields[0]["type"], fields[1]["type"]


def decode(
    storage: Any, kind: dict[str, Any], name: str, params: dict[str, Any]
) -> Any:
    """Reject contradictory redundant storage before creating a descriptor."""
    tag = kind["kind"]
    if name == "arrow.opaque":
        return Opaque(storage, **params)
    if name == "arrow.fixed_shape_tensor":
        shape = tuple(_size(n) for n in _vector(params.pop("shape")))
        if (
            "uniform_shape" in params
            or tag != "fixedsizelist"
            or kind["list_size"]["value"] != str(_width(shape))
        ):
            raise SchemaError("invalid fixed tensor storage")
        params = {**_tensor(len(shape), **params), "shape": shape}
    elif name == "arrow.variable_shape_tensor":
        data, shape_type = _children(kind, ("data", "shape"))
        if (
            data["kind"] != "list"
            or shape_type["kind"] != "fixedsizelist"
            or shape_type["item"]
            != {
                "type": {"kind": "int32"},
                "nullable": False,
                "rules": [],
            }
        ):
            raise SchemaError("invalid variable tensor storage")
        params = _tensor(int(shape_type["list_size"]["value"]), **params)
    elif params:
        raise SchemaError("unexpected extension parameters")
    elif name == "arrow.timestamp_with_offset":
        ts, offset = _children(kind, ("timestamp", "offset_minutes"))
        if (
            ts["kind"] != "timestamp"
            or ts["timezone"] != "UTC"
            or offset != {"kind": "int16"}
        ):
            raise SchemaError("invalid timestamp storage")
    elif name == "arrow.json":
        return Json(storage)
    elif name == "arrow.bool8" and kind == {"kind": "int8"}:
        return Bool8
    elif (
        name == "arrow.uuid"
        and tag == "fixedsizebinary"
        and kind["byte_width"]["value"] == "16"
    ):
        return Uuid
    else:
        raise SchemaError("unknown Arrow extension or invalid storage")
    return _declare(storage, name, params)
