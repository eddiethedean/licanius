"""Portable version 1 contracts and scalar schema compilation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, fields as dataclass_fields
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import json
import math
import re
import struct
from types import GenericAlias
from typing import Annotated, Any, TypedDict, cast, get_origin

from . import _collections as layouts, _extensions as extensions
from . import _dataset as ds, _exact as ex, _predicates as pred, _types as t
from ._canonical import JsonFormat
from ._compiled import NodeBinding, StructBinding, _Binder, _strip
from ._compiler import _PYTHON_TYPE_ALIASES, _bound_items, _validate_key
from ._contract_limits import Budget, ContractLimits, JsonParser
from ._errors import SchemaError
from ._field import Alias, Field, Nullable
from ._model import (
    ExtraPolicy, FieldDef, ModelResolver, ResolvedField, ResolvedModel,
    _check_reserved_names, _family_of, _from_declaration,
)
from ._scalar_compiler import _enum_members
from ._schema import CompiledSchema, ValidationModel, _compile_resolved

_DEFAULT = ContractLimits()
_BASE = (
    t.Int8, t.Int16, t.Int32, t.Int64, t.UInt8, t.UInt16, t.UInt32, t.UInt64,
    t.Float32, t.Float64, t.Bool, t.Utf8, t.Binary, ex.Date32, ex.Date64,
    ex.YearMonthInterval, ex.DayTimeInterval, ex.MonthDayNanoInterval,
)
_RUNTIME = (*_BASE, t.Timestamp, t.Duration, t.Time32, t.Time64, t.Decimal, ex._IntervalField)
_PHYSICAL = {cls.__name__.lower(): cls for cls in (*_BASE, t.LargeUtf8, t.LargeBinary, t.Null, t.Float16, t.BinaryView, t.Utf8View)}
_MARKERS = {
    t.FixedSizeBinary: ("fixedsizebinary", bytes),
    ex.Time32: ("time32", time), ex.Time64: ("time64", time),
    ex.Timestamp: ("timestamp", datetime), ex.Duration: ("duration", timedelta),
    ex.Decimal32: ("decimal32", Decimal), ex.Decimal64: ("decimal64", Decimal),
    ex.Decimal128: ("decimal128", Decimal), ex.Decimal256: ("decimal256", Decimal),
}
_ARROW_DECIMALS = {
    "decimal32": t.Decimal32, "decimal64": t.Decimal64,
    "decimal128": t.Decimal128, "decimal256": t.Decimal256,
}
_LABELS = {cls.__name__: cls for cls, _ in _PYTHON_TYPE_ALIASES} | {"date": date}
_ALIASES: dict[object, type] = {**dict(_PYTHON_TYPE_ALIASES), date: ex.Date32}
_FAMILIES = ("base", "records", "columns", "json", "arrow")

# The tags and members below are part of version 1. They do not select modules.
_RULES: dict[str, tuple[type, tuple[str, ...]]] = {
    "gt": (t.Gt, ("value",)), "ge": (t.Ge, ("value",)), "lt": (t.Lt, ("value",)),
    "le": (t.Le, ("value",)), "eq": (t.Eq, ("value",)), "ne": (t.Ne, ("value",)),
    "min": (t.Min, ("value",)), "max": (t.Max, ("value",)),
    "range": (t.Range, ("lower", "upper")), "multiple_of": (t.MultipleOf, ("value",)),
    "min_length": (t.MinLength, ("value",)), "max_length": (t.MaxLength, ("value",)),
    "exact_length": (t.ExactLength, ("value",)),
    "min_byte_length": (t.MinByteLength, ("value",)),
    "max_byte_length": (t.MaxByteLength, ("value",)),
    "exact_byte_length": (t.ExactByteLength, ("value",)),
    "starts_with": (t.StartsWith, ("value",)), "ends_with": (t.EndsWith, ("value",)),
    "contains": (t.Contains, ("value",)), "not_blank": (t.NotBlank, ()),
    "pattern": (t.Pattern, ("expr", "mode")), "email": (t.Email, ()), "url": (t.Url, ()),
    "uuid": (t.Uuid, ()), "dictionary": (t.Dictionary, ("index_type",)),
    "run_end": (t.RunEndEncoded, ("run_end_type",)),
    "component": (t.Component, ("name", "rule")),
}
_VALUES: dict[str, tuple[type, tuple[str, ...]]] = {
    "ticks": (ex.Ticks, ("value",)), "coefficient": (ex.Coefficient, ("value",)),
    "year_month_interval": (ex.YearMonthInterval, ("months",)),
    "day_time_interval": (ex.DayTimeInterval, ("days", "milliseconds")),
    "month_day_nano_interval": (ex.MonthDayNanoInterval, ("months", "days", "nanoseconds")),
    "compare": (pred.Compare, ("left", "op", "right")),
    "not": (pred.Not, ("expression",)),
    "row": (pred.RowPredicate, ("rule_id", "expression", "on_null")),
    "item": (pred.ItemPredicate, ("rule_id", "scope", "expression", "on_null")),
    "monotonic": (ds.Monotonic, ("rule_id", "field", "strict", "on_null")),
    "sequence_step": (ds.SequenceStep, ("rule_id", "field", "step", "on_null")),
    "group_count": (ds.GroupCount, ("rule_id", "by", "lower", "upper")),
    "group_sum": (ds.GroupSum, ("rule_id", "field", "by", "lower", "upper", "on_null")),
}
_RECORDS = _VALUES | _RULES
_TAGS = {cls: (tag, names) for tag, (cls, names) in _RECORDS.items()}
_INTS = re.compile(r"(?:0|-?[1-9][0-9]*)\Z")
_HEX = re.compile(r"[0-9a-f]*\Z")
_INTEGER_BITS = {"i64": (-2**63, 2**63 - 1), "u64": (0, 2**64 - 1),
                 "integer": (-2**319, 2**319 - 1)}


@dataclass(frozen=True, slots=True)
class RuntimeField:
    """An explicit name and scalar declaration in an ordered runtime schema."""

    name: str
    declaration: Field


def _keys(value: object, *members: str) -> dict[str, Any]:
    if type(value) is not dict or value.keys() != set(members):
        raise SchemaError("invalid or missing contract object members")
    return value


def _mapping(value: object) -> dict[str, Any]:
    if type(value) is not dict or type(value.get("kind")) is not str:
        raise SchemaError("expected a tagged contract object")
    return value


def _list(value: object) -> list[Any]:
    if type(value) is not list:
        raise SchemaError("expected a contract array")
    return value


def _text(value: object) -> str:
    if type(value) is not str:
        raise SchemaError("expected contract text")
    return value


def _flag(value: object) -> bool:
    if type(value) is not bool:
        raise SchemaError("expected a contract boolean")
    return value


def _family(value: object) -> str | None:
    name = _text(value)
    if name not in _FAMILIES:
        raise SchemaError("unknown contract model family")
    return None if name == "base" else name


def _extra(value: object) -> ExtraPolicy:
    if type(value) is not str or value not in ("ignore", "forbid"):
        raise SchemaError("extra must be 'forbid' or 'ignore'")
    return cast(ExtraPolicy, value)


def _integer_tag(value: int, scalar: type | None) -> str:
    if scalar in (t.UInt8, t.UInt16, t.UInt32, t.UInt64):
        return "u64"
    if -(2**63) <= value < 2**63:
        return "i64"
    return "integer"


class Encoder:
    """Encode only known declarations and charge traversal before allocating."""

    def __init__(self, budget: Budget) -> None:
        self.budget = budget

    def value(self, value: object, scalar: type | None = None) -> Any:
        self.budget.reserve(128)
        if value is None or type(value) is str or type(value) is bool:
            return value
        if type(value) is int and scalar in (t.Float16, t.Float32, t.Float64):
            value = float(value)
        if type(value) is int:
            tag = _integer_tag(value, scalar)
            low, high = _INTEGER_BITS[tag]
            if not low <= value <= high:
                raise SchemaError("contract integer is outside its storage domain")
            return {"kind": tag, "value": str(value)}
        if type(value) is float:
            if not math.isfinite(value):
                raise SchemaError("contract floats must be finite")
            tag, fmt = ("f16", ">e") if scalar is t.Float16 else ("f32", ">f") if scalar is t.Float32 else ("f64", ">d")
            return {"kind": tag, "value": struct.pack(fmt, value).hex()}
        if type(value) is bytes:
            self.budget.reserve(4 * len(value))
            return {"kind": "binary", "value": value.hex()}
        if type(value) is tuple:
            self.budget.reserve(8 * len(value))
            return [self.value(item, scalar) for item in value]
        if type(value) is t.OneOf:
            members = _enum_members(value, self.budget.reserve) if value._from_enum else value._values
            return {"kind": "one_of", "values": self.value(members, scalar)}
        if type(value) is pred.FieldRef:
            return {"kind": "field", "path": self.value(value.segments)}
        if type(value) is pred.AllOf or type(value) is pred.AnyOf:
            tag = "all" if type(value) is pred.AllOf else "any"
            return {"kind": tag, "expressions": self.value(value.expressions)}
        cls = type(value)
        if cls in _TAGS:
            tag, names = _TAGS[cls]
            return {"kind": tag, **{name: self.value(getattr(value, name), scalar) for name in names}}
        if type(value) is type and value in _PHYSICAL.values():
            return {"kind": "physical_type", "name": value.__name__.lower()}
        raise SchemaError("unmapped portable declaration")

    def value_marker(self, rule: object) -> object:
        if type(rule) in _MARKERS:
            tag, _ = _MARKERS[type(rule)]
            return {"kind": tag, **{
                member.name: self.value(getattr(rule, member.name)) for member in dataclass_fields(cast(Any, rule))
            }}
        return self.value(rule)

    def node(self, node: NodeBinding, typed_dict: bool = False) -> tuple[dict[str, Any], list[Any]]:
        primitive, _, metadata = _bound_items(
            node.annotation, typed_dict_required=True if typed_dict else None,
        )
        markers = [rule for rule in metadata if type(rule) in _MARKERS]
        rules = [rule for rule in metadata if type(rule) is not Nullable and type(rule) not in _MARKERS]
        scalar = None
        origin = get_origin(primitive)
        rules = [r for r in rules if type(r) not in layouts.PARAMETERS]

        def child(binding: NodeBinding) -> dict[str, Any]:
            typ, constraints = self.node(binding)
            return {"nullable": binding.nullable, "type": typ, "rules": constraints}

        if origin in layouts.UNIONS:
            assert node.struct is not None
            variants = []
            for field in node.struct.active:
                arm = next(m for m in _bound_items(field.node.annotation)[2] if isinstance(m, layouts.Variant))
                variants.append({"name": arm.name, "type_id": self.value(arm.type_id), "item": child(field.node)})
            kind: dict[str, Any] = {"kind": origin.__name__.lower(), "variants": variants}
        elif origin is layouts.Map:
            assert node.item and node.item.struct
            key, value = node.item.struct.active
            options = next((m for m in metadata if isinstance(m, layouts.MapOptions)), layouts.MapOptions())
            kind = {"kind": "map", "key": child(key.node), "value": child(value.node),
                    "keys_sorted": options.keys_sorted, "unique_keys": options.unique_keys}
        elif node.struct is not None:
            kind = self.struct(node.struct)
        elif node.item is not None:
            assert origin is not None
            kind = {"kind": origin.__name__.lower(), "item": child(node.item)}
            for option in metadata:
                if isinstance(option, layouts.FixedSizeList):
                    kind.update(kind="fixedsizelist", list_size=self.value(option.list_size))
        elif markers:
            if len(markers) != 1:
                raise SchemaError("invalid portable scalar marker")
            kind = _mapping(self.value_marker(markers[0]))
        else:
            scalar = _ALIASES.get(primitive, primitive) if isinstance(primitive, type) else None
            if not isinstance(scalar, type) or scalar not in _PHYSICAL.values():
                raise SchemaError("unmapped portable scalar type")
            kind = {"kind": scalar.__name__.lower()}
            if scalar is not primitive:
                kind["annotation"] = cast(type, primitive).__name__
        def encode(rule: object) -> Any:
            if isinstance(rule, t.EncodingChain):
                return {"kind": "encoding_chain", "layers": [self.value(layer) for layer in rule.layers]}
            return self.value(rule, scalar)
        ext = next((r for r in rules if isinstance(r, extensions.Extension)), None)
        if ext:
            kind = {"kind": "extension", "name": ext.name,
                    "parameters": {k: self.value(v) for k, v in ext.parameters},
                    "storage": {"type": kind, "rules": [] if ext.storage is None else [encode(ext.storage)]}}
            storage_index = ext.storage_index(rules)
            rules = [r for i, r in enumerate(rules) if r is not ext and i != storage_index]
        return kind, [encode(rule) for rule in rules]

    def struct(self, binding: StructBinding, *, root: bool = False) -> dict[str, Any]:
        active = []
        excluded = []
        for position, field in enumerate(binding.fields):
            self.budget.reserve(8 * len(field.accept))
            node, rules = self.node(field.node, binding.typed_dict)
            entry = {
                "name": field.name, "alias": field.alias, "accept": list(field.accept),
                "allow_name": field.allow_name, "nullable": field.node.nullable, "type": node, "rules": rules,
            }
            if field.format_set:
                if field.format is not None and type(field.format) is not JsonFormat:
                    raise SchemaError("unmapped portable field format")
                entry["format"] = None if field.format is None else "json"
            if field.family is not None:
                entry["family"] = field.family
            if field.active:
                active.append(entry)
            else:
                excluded.append({**entry, "position": self.value(position), "if_present": field.if_present})
        result: dict[str, Any] = {"kind": "struct", "extra": binding.extra, "fields": active, "excluded": excluded}
        if not root and binding.family is not None:
            result["family"] = binding.family
        if binding.typed_dict:
            result["typed_dict"] = True
        return result


def _preflight_struct(root: StructBinding, budget: Budget, depth: int = 1) -> None:
    budget.node(depth)
    for field in root.fields:
        budget.field()
        budget.node(depth)  # field edge
        _preflight_node(field.node, budget, depth)


def _count_layers(metadata: list[object], budget: Budget) -> None:
    for rule in metadata:
        if isinstance(rule, t.EncodingChain):
            budget.storage_layers += len(rule.layers)
        elif isinstance(rule, (t.Dictionary, t.RunEndEncoded)):
            budget.storage_layers += 1


def _preflight_node(node: NodeBinding, budget: Budget, depth: int) -> None:
    markers = _strip(node.annotation)[2]
    if any(isinstance(rule, extensions.Extension) for rule in markers):
        budget.node(depth)
    _count_layers(markers, budget)
    if node.synthetic and node.struct is not None:
        # Entry pairs and union arms have logical edges, but no v1 field declarations.
        budget.node(depth + 1, 1 + len(node.struct.fields))
        for field in node.struct.fields:
            _preflight_node(field.node, budget, depth + 1)
    elif node.struct is not None:
        _preflight_struct(node.struct, budget, depth + 1)
    elif node.item is not None:
        budget.node(depth + 1, 2)  # list and item edge
        _preflight_node(node.item, budget, depth + 1)
    else:
        budget.node(depth)


class Decoder:
    """Rebuild checked resolved declarations for the ordinary compiler."""

    def __init__(self, budget: Budget) -> None:
        self.budget = budget
        self.resolver = ModelResolver(ValidationModel)
        # Keep temporary declaration classes alive until all native modes are lowered.
        self.models: list[type] = []

    def rule(self, value: object) -> Any:
        """Decode a field rule, rejecting literals and predicate declarations."""
        tagged = _mapping(value)
        tag = tagged["kind"]
        if tag == "encoding_chain":
            layers = _list(_keys(tagged, "kind", "layers")["layers"])
            if not 2 <= len(layers) <= 32 or any(_mapping(x)["kind"] not in ("dictionary", "run_end") for x in layers):
                raise SchemaError("invalid encoding chain")
            return t.EncodingChain(*(self.rule(x) for x in layers))
        if tag == "one_of":
            return t.OneOf(*(self.value(item) for item in _list(_keys(tagged, "kind", "values")["values"])))
        if tag not in _RULES:
            raise SchemaError("unknown portable rule tag")
        cls, members = _RULES[tag]
        _keys(tagged, "kind", *members)
        return cls(**{
            name: self.rule(tagged[name]) if tag == "component" and name == "rule" else self.value(tagged[name])
            for name in members
        })

    def value(self, value: object) -> Any:
        if value is None or type(value) in (str, bool):
            return value
        if type(value) is list:
            return tuple(self.value(item) for item in value)
        tagged = _mapping(value)
        tag = tagged["kind"]
        if tag in _INTEGER_BITS:
            number = _text(_keys(tagged, "kind", "value")["value"])
            if len(number) > 98 or _INTS.fullmatch(number) is None:
                raise SchemaError("invalid contract integer")
            integer = int(number)
            low, high = _INTEGER_BITS[tag]
            if not low <= integer <= high:
                raise SchemaError("contract integer is outside its storage domain")
            return integer
        if tag in ("f16", "f32", "f64", "binary"):
            value = _text(_keys(tagged, "kind", "value")["value"])
            width = {"f16": 4, "f32": 8, "f64": 16}.get(tag)
            if (width is not None and len(value) != width) or len(value) % 2 or _HEX.fullmatch(value) is None:
                raise SchemaError("invalid width or digits in contract literal")
            self.budget.reserve(len(value) // 2)
            binary = bytes.fromhex(value)
            if width is None:
                return binary
            (number,) = struct.unpack({"f16": ">e", "f32": ">f", "f64": ">d"}[tag], binary)
            if not math.isfinite(number):
                raise SchemaError("contract floats must be finite")
            return number
        if tag == "physical_type":
            return _PHYSICAL[_text(_keys(tagged, "kind", "name")["name"])]
        if tag == "field":
            return pred.FieldRef(*map(_text, _list(_keys(tagged, "kind", "path")["path"])))
        if tag in ("all", "any"):
            combine = pred.AllOf if tag == "all" else pred.AnyOf
            return combine(*(self.value(item) for item in _list(_keys(tagged, "kind", "expressions")["expressions"])))
        if tag not in _VALUES:
            raise SchemaError("unknown portable declaration tag")
        cls, members = _VALUES[tag]
        _keys(tagged, "kind", *members)
        return cls(**{name: self.value(tagged[name]) for name in members})

    def annotation(
        self, raw: object, rules: object, nullable: object, depth: int, *, arrow_decimal: bool = False,
    ) -> object:
        node = _mapping(raw)
        tag = node["kind"]
        primitive: object
        if tag == "fixedsizebinary" and _mapping(node.get("byte_width"))["kind"] != "i64":
            raise SchemaError("expected an i64 fixed binary width")
        for rule in _list(rules):
            entry = _mapping(rule)
            operands = _list(entry["values"]) if entry["kind"] == "one_of" else [
                entry[key] for key in ("value", "lower", "upper") if key in entry
            ]
            for operand in operands:
                half = type(operand) is dict and operand.get("kind") == "f16"
                if half != (tag == "float16"):
                    raise SchemaError("incompatible Float16 literal")
        metadata = [self.rule(rule) for rule in _list(rules)]
        _count_layers(metadata, self.budget)
        if _flag(nullable):
            metadata.append(Nullable())
        def child(raw: object, levels: int = 1) -> Any:
            c = _keys(raw, "type", "rules", "nullable")
            return self.annotation(c["type"], c["rules"], c["nullable"], depth + levels,
                                   arrow_decimal=arrow_decimal)

        def integer(raw: object) -> int:
            if _mapping(raw).get("kind") != "i64":
                raise SchemaError("collection parameter requires a tagged i64")
            return cast(int, self.value(raw))

        if tag == "extension":
            self.budget.node(depth)
            _keys(node, "kind", "name", "storage", "parameters")
            storage = _keys(node["storage"], "type", "rules")
            name = _text(node["name"])
            if storage["type"]["kind"] == "extension" or (storage["rules"] and (
                name != "arrow.opaque" or len(storage["rules"]) != 1 or
                storage["rules"][0]["kind"] not in ("dictionary", "run_end", "encoding_chain")
            )):
                raise SchemaError("invalid extension storage")
            params: dict[str, Any] = {}
            for k, v in node["parameters"].items():
                if k in ("shape", "permutation", "uniform_shape"):
                    params[k] = tuple(None if x is None else integer(x) for x in _list(v))
                elif k == "dim_names":
                    params[k] = tuple(_text(x) for x in _list(v))
                else:
                    params[k] = _text(v)
            if name in ("arrow.variable_shape_tensor", "arrow.timestamp_with_offset"):
                if _list(storage["rules"]):
                    raise SchemaError("invalid extension storage encoding")
                stored: object = self.struct(storage["type"], depth + 1, generated_storage=True)
            else:
                stored = self.annotation(storage["type"], storage["rules"], False, depth, arrow_decimal=True)
            primitive = extensions.decode(stored, storage["type"], name, params)
        elif tag == "struct":
            primitive = self.struct(node, depth + 1)
        elif tag == "map":
            _keys(node, "kind", "key", "value", "keys_sorted", "unique_keys")
            self.budget.node(depth + 1, 2)
            self.budget.node(depth + 2, 3)
            metadata.append(layouts.MapOptions(_flag(node["keys_sorted"]), _flag(node["unique_keys"])))
            primitive = GenericAlias(layouts.Map, (child(node["key"], 2), child(node["value"], 2)))
        elif tag in ("denseunion", "sparseunion"):
            raw_arms = _list(_keys(node, "kind", "variants")["variants"])
            self.budget.node(depth + 1, 1 + len(raw_arms))
            arms = []
            for raw in raw_arms:
                arm = _keys(raw, "type_id", "name", "item")
                arm_marker = layouts.Variant(integer(arm["type_id"]), _text(arm["name"]))
                arms.append(Annotated[(child(arm["item"]), arm_marker)])
            primitive = GenericAlias(layouts.DenseUnion if tag == "denseunion" else layouts.SparseUnion, tuple(arms))
        elif tag in ("largelist", "listview", "largelistview", "fixedsizelist"):
            self.budget.node(depth + 1, 2)
            if tag == "fixedsizelist":
                _keys(node, "kind", "item", "list_size")
                metadata.append(layouts.FixedSizeList(integer(node["list_size"])))
                primitive = GenericAlias(list, child(node["item"]))
            else:
                _keys(node, "kind", "item")
                primitive = GenericAlias(next(t for t in layouts.LISTS if t.__name__.lower() == tag), child(node["item"]))
        elif tag == "list":
            self.budget.node(depth + 1, 2)
            item = _keys(_keys(node, "kind", "item")["item"], "type", "rules", "nullable")
            primitive = GenericAlias(list, self.annotation(
                item["type"], item["rules"], item["nullable"], depth + 1, arrow_decimal=arrow_decimal,
            ))
        elif tag in _PHYSICAL:
            self.budget.node(depth)
            primitive = _PHYSICAL[tag]
            if "annotation" in node:
                _keys(node, "kind", "annotation")
                alias = _LABELS[_text(node["annotation"])]
                if _ALIASES.get(alias) is not primitive:
                    raise SchemaError("annotation label is incompatible with its physical type")
                primitive = alias
            else:
                _keys(node, "kind")
        else:
            self.budget.node(depth)
            for cls, (known_tag, primitive) in _MARKERS.items():
                if tag == known_tag:
                    names = tuple(member.name for member in dataclass_fields(cls))
                    _keys(node, "kind", *names)
                    parameters = {name: self.value(node[name]) for name in names}
                    precision = parameters.get("precision")
                    # The base declaration selects storage by precision. Widths
                    # outside that mapping intrinsically require the Arrow family.
                    explicit = tag in ("decimal32", "decimal64") or (
                        type(precision) is int and (
                            tag == "decimal128" and precision > 38 or tag == "decimal256" and precision <= 38
                        )
                    )
                    marker = _ARROW_DECIMALS.get(tag, cls) if arrow_decimal or explicit else cls
                    metadata.insert(0, marker(**parameters))
                    break
            else:
                raise SchemaError("unknown portable scalar type")
        return Annotated[(primitive, *metadata)] if metadata else primitive

    def field(
        self, raw: object, depth: int, *, active: bool, typed_dict: bool = False,
        generated_storage: bool = False,
    ) -> ResolvedField:
        self.budget.field()
        self.budget.node(depth)
        entry = raw if type(raw) is dict else {}
        members = ["name", "alias", "accept", "allow_name", "nullable", "type", "rules"]
        members.extend(key for key in ("format", "family") if key in entry)
        if not active:
            members.extend(("position", "if_present"))
        _keys(raw, *members)
        name = _text(entry["name"])
        alternatives = _list(entry["accept"])
        self.budget.spellings(name, entry["alias"], alternatives, count_metadata=False)
        _validate_key(name)
        if not typed_dict and name.startswith("__"):
            raise SchemaError("invalid portable field name")
        accept = tuple(map(_text, alternatives))
        allow = _flag(entry["allow_name"])
        alias = None
        if entry["alias"] is not None:
            alias = Alias(_text(entry["alias"]), accept=accept, allow_name=allow)
            alias._check(name)
        elif accept or allow:
            raise SchemaError("alternate names require a primary alias")
        fmt = entry.get("format")
        if fmt is not None and fmt != "json":
            raise SchemaError("unknown portable field format")
        annotation = self.annotation(
            entry["type"], entry["rules"], entry["nullable"], depth,
            arrow_decimal=entry.get("family") == "arrow",
        )
        family = _family(entry["family"]) if "family" in entry else _family_of(annotation)
        inferred = _family_of(annotation)
        if (typed_dict or inferred is not None) and inferred != family:
            raise SchemaError("portable field family does not match its declaration")
        if generated_storage:
            # Anonymous storage fields have no user-selected adapter. Keep only
            # the family required by their physical type and encoding.
            if family not in (None, "arrow"):
                raise SchemaError("invalid extension storage family")
            family = inferred
        definition = FieldDef(annotation, alias, JsonFormat() if fmt else None, "format" in entry, family)
        policy = _extra(entry["if_present"]) if not active and entry["if_present"] is not None else None
        return ResolvedField(name, active, definition, policy)

    def struct(
        self, raw: object, depth: int, *, root: bool = False, family: str | None = None,
        generated_storage: bool = False,
    ) -> type:
        self.budget.node(depth)
        entry = _mapping(raw)
        optional = tuple(key for key in ("family", "typed_dict") if not root and key in entry)
        _keys(entry, "kind", "extra", "fields", "excluded", *optional)
        if entry["kind"] != "struct":
            raise SchemaError("portable root must be a struct")
        if "family" in entry:
            family = _family(entry["family"])
        typed_dict = _flag(entry["typed_dict"]) if "typed_dict" in entry else False
        extra = _extra(entry["extra"])
        active = [
            self.field(field, depth, active=True, typed_dict=typed_dict, generated_storage=generated_storage)
            for field in _list(entry["fields"])
        ]
        if not active:
            raise SchemaError("portable structs need an active field")
        declared = active.copy()
        previous = -1
        for excluded in _list(entry["excluded"]):
            field = self.field(excluded, depth, active=False)
            position = self.value(excluded["position"])
            if type(position) is not int or not previous < position <= len(declared):
                raise SchemaError("invalid portable exclusion position")
            declared.insert(position, field)
            previous = position
        if len({field.name for field in declared}) != len(declared):
            raise SchemaError("duplicate portable field name")
        if typed_dict:
            if extra != "forbid" or family is not None or len(declared) != len(active) or any(
                field.definition.alias or field.definition.format_set
                for field in active
            ):
                raise SchemaError("invalid portable TypedDict declaration")
            factory = cast(Callable[[str, dict[str, object]], type], TypedDict)
            model = factory("ContractDict", {field.name: field.definition.annotation for field in active})
        else:
            model = type("ContractModel", (ValidationModel,), {"__licanius_family__": family})
            resolved = ResolvedModel(model, tuple(declared), extra)
            _check_reserved_names(resolved)
            self.resolver._resolved[id(model)] = resolved
        self.models.append(model)
        return model

    def compile(self, model: type, name: str, predicates: Any = (), dataset_rules: Any = ()) -> CompiledSchema:
        schema = _compile_resolved(
            model, predicates, dataset_rules, _Binder(self.resolver), model_name=name,
        )
        _check_portable(schema, self.budget)
        return schema


def _check_portable(schema: CompiledSchema, budget: Budget) -> None:
    # Flat v1 scalar plans store their marker on the existing field.
    # Nested plans count every layer without adding logical path depth.
    if budget.storage_layers and schema._wire(schema._preferred_mode).description.nested_tree is not None:
        budget.node(1, budget.storage_layers)
    if schema._excluded_error is not None:
        raise _bounded(SchemaError(f"unsupported excluded field: {schema._excluded_error}"))


def _validate_tree(
    value: object, budget: Budget, depth: int = 1, *, json_depth: bool = True,
) -> None:
    if type(value) is str:
        budget.text(value)
    elif type(value) is list or type(value) is dict:
        if json_depth:
            budget.check("max_depth", depth)
        if type(value) is dict and value.get("kind") == "binary" and type(value.get("value")) is str:
            budget.text("binary")
            budget.metadata += len(value["value"]) // 2
            budget.check("max_metadata_bytes", budget.metadata)
            return
        children = value.values() if isinstance(value, dict) else value
        for child in children:
            _validate_tree(child, budget, depth + 1, json_depth=json_depth)


def export_contract(schema: CompiledSchema, *, limits: ContractLimits = _DEFAULT) -> bytes:
    """Encode a compiled schema as canonical portable version 1 JSON bytes."""
    budget = Budget(limits)
    if type(schema) is not CompiledSchema:
        raise SchemaError("export_contract requires a CompiledSchema")
    try:
        _preflight_struct(schema._binding, budget)
        _check_portable(schema, budget)
        codec = Encoder(budget)
        value = {
            "format": "licanius", "version": 1, "family": schema._family or "base",
            "model_name": schema.model_name, "root": codec.struct(schema._binding, root=True),
            "predicates": codec.value(schema._predicates), "dataset_rules": codec.value(schema._dataset_rules),
        }
        _validate_tree(value, budget)
        writer = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        output = bytearray()
        for fragment in writer.iterencode(value):
            encoded = fragment.encode("utf-8")
            budget.check("max_artifact_bytes", len(output) + len(encoded))
            output.extend(encoded)
        return bytes(output)
    except (TypeError, UnicodeError, KeyError, IndexError, RecursionError, OverflowError, struct.error):
        raise SchemaError("unsupported portable contract declaration") from None


def load_contract(data: bytes, *, limits: ContractLimits = _DEFAULT) -> CompiledSchema:
    """Parse and compile one versioned contract using the installed native checker."""
    budget = Budget(limits)
    if type(data) is not bytes:
        raise SchemaError("load_contract requires exact bytes")
    try:
        value = JsonParser(data, budget).parse()
        version = value.get("version") if type(value) is dict else None
        if type(version) is not int or version != 1:
            raise SchemaError("unsupported or missing contract version")
        value = _keys(value, "format", "version", "family", "model_name", "root", "predicates", "dataset_rules")
        if value["format"] != "licanius":
            raise SchemaError("unknown portable contract format")
        _validate_tree(value, budget)
        decoder = Decoder(budget)
        model = decoder.struct(value["root"], 1, root=True, family=_family(value["family"]))
        name = _text(value["model_name"])
        predicates = tuple(decoder.value(item) for item in _list(value["predicates"]))
        dataset = tuple(decoder.value(item) for item in _list(value["dataset_rules"]))
        return decoder.compile(model, name, predicates, dataset)
    except SchemaError as error:
        raise _bounded(error) from None
    except (TypeError, UnicodeError, KeyError, IndexError, RecursionError, OverflowError, AttributeError):
        raise SchemaError("invalid portable contract declaration") from None


def _bounded(error: SchemaError) -> SchemaError:
    message = str(error).encode("utf-8", errors="replace")
    return SchemaError(message[:256].decode("utf-8", errors="ignore"))


def compile_schema(
    fields: tuple[RuntimeField, ...], *, extra: ExtraPolicy = "forbid", limits: ContractLimits = _DEFAULT,
) -> CompiledSchema:
    """Compile a flat ordered tuple of explicitly typed base scalar fields."""
    budget = Budget(limits)
    extra = _extra(extra)
    if type(fields) is not tuple or not fields:
        raise SchemaError("compile_schema requires a nonempty exact tuple")
    budget.check("max_fields", len(fields))
    definitions = []
    seen: set[str] = set()
    codec = Encoder(budget)
    try:
        budget.text("RuntimeSchema")
        for item in fields:
            budget.field()
            if type(item) is not RuntimeField or type(item.declaration) not in _RUNTIME:
                raise SchemaError("RuntimeField requires an explicit built-in scalar declaration")
            name = item.name
            parts = item.declaration._declaration_parts()
            alias = parts.alias
            budget.reserve(128 * len(parts.rules))
            budget.spellings(name, alias.name if alias else None, alias.accept if alias else ())
            _validate_key(name)
            if name.startswith("__") or name in seen:
                raise SchemaError("invalid or duplicate runtime field name")
            seen.add(name)
            if type(item.declaration) is ex._IntervalField and item.declaration._interval not in (
                ex.YearMonthInterval, ex.DayTimeInterval, ex.MonthDayNanoInterval,
            ):
                raise SchemaError("unknown runtime interval type")
            definition = _from_declaration(name, item.declaration)
            if definition.family is not None or definition.format_set:
                raise SchemaError("runtime fields require base scalars without embedded formats")
            _, _, metadata = _bound_items(definition.annotation)
            for rule in metadata:
                if type(rule) is not Nullable:
                    _validate_tree(codec.value_marker(rule), budget, json_depth=False)
            definitions.append(ResolvedField(name, True, definition, None))
        model = type("RuntimeSchema", (ValidationModel,), {})
        resolved = ResolvedModel(model, tuple(definitions), extra)
        _check_reserved_names(resolved)
        decoder = Decoder(budget)
        decoder.resolver._resolved[id(model)] = resolved
        return decoder.compile(model, "RuntimeSchema")
    except SchemaError as error:
        raise _bounded(error) from None
    except (TypeError, UnicodeError, KeyError, IndexError, RecursionError, OverflowError, AttributeError):
        raise SchemaError("invalid runtime field declaration") from None
