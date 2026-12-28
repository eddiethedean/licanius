"""Compiled model snapshots, name bindings and wire lowering for adapters."""

from __future__ import annotations

import threading
from types import GenericAlias, UnionType
import typing
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, cast, get_args, get_origin

from . import _collections as layouts
from ._annotations import _is_typed_dict
from ._errors import SchemaError
from ._model import ExtraPolicy, ModelResolver, ResolvedModel, _family_of

WireMode = Literal["direct", "canonical", "canonical_json"]
_MAX_DEPTH = 16


@dataclass(frozen=True, slots=True, eq=False)
class NodeBinding:
    """The structure of one value position: scalar, list or struct."""

    kind: Literal["scalar", "list", "struct"]
    item: NodeBinding | None = None
    struct: StructBinding | None = None
    nullable: bool = False
    annotation: object = None
    synthetic: bool = False
    layout: type | None = None
    has_unique_maps: bool = False
    has_byte_views: bool = False

    @property
    def accepts_json_format(self) -> bool:
        return self.kind != "scalar" and self.layout is None and not self.synthetic


@dataclass(frozen=True, slots=True, eq=False)
class FieldBinding:
    name: str
    index: int | None
    active: bool
    alias: str | None
    accept: tuple[str, ...]
    allow_name: bool
    if_present: ExtraPolicy | None
    node: NodeBinding
    format: object
    format_set: bool
    family: str | None

    @property
    def spellings(self) -> tuple[str, ...]:
        """Accepted input keys for an active field."""
        if self.alias is None:
            return (self.name,)
        return (self.alias, *self.accept, *((self.name,) if self.allow_name else ()))

    @property
    def reserved(self) -> tuple[str, ...]:
        if self.alias is None:
            return (self.name,)
        return (self.name, self.alias, *self.accept)

    def key(self, mode: WireMode) -> str:
        if mode != "direct" or self.alias is None:
            return self.name
        return self.alias


@dataclass(frozen=True, slots=True, eq=False)
class StructBinding:
    # Names only: a compiled snapshot must not keep model classes alive.
    model_name: str
    family: str | None
    fields: tuple[FieldBinding, ...]
    active: tuple[FieldBinding, ...]
    extra: ExtraPolicy
    typed_dict: bool
    # Input spelling -> (field, matched the Python name of an aliased field)
    lookup: dict[str, tuple[FieldBinding, bool]] = field(default_factory=dict)
    by_name: dict[str, FieldBinding] = field(default_factory=dict)
    simple: bool = True
    # Native names can bind this struct directly: aliases allowed, no
    # alternatives, opt-in Python names, exclusions or ignored extras.
    direct_ok: bool = True
    has_unique_maps: bool = False
    has_byte_views: bool = False
    collection_path: tuple[str, ...] | None = None

    def wire_names(self, mode: WireMode) -> dict[str, FieldBinding]:
        return {binding.key(mode): binding for binding in self.active}


def _strip(annotation: object) -> tuple[object, bool, list[object]]:
    metadata: list[object] = []
    nullable = False
    while True:
        origin = get_origin(annotation)
        if origin is Annotated:
            args = get_args(annotation)
            annotation = args[0]
            metadata.extend(args[1:])
            from ._types import Nullable
            if any(isinstance(item, Nullable) for item in args[1:]):
                nullable = True
            continue
        if origin in (typing.Union, typing.get_origin(int | None)):
            members = [arg for arg in get_args(annotation) if arg is not type(None)]
            if len(members) == 1:
                annotation = members[0]
                nullable = True
                continue
        if origin in (typing.Required, typing.NotRequired):
            (annotation,) = get_args(annotation)
            continue
        return annotation, nullable, metadata


class _Binder:
    def __init__(self, resolver: ModelResolver):
        self.resolver = resolver
        self.memo: dict[int, StructBinding] = {}
        self.active: set[int] = set()
        self.enum_rules: dict[object, object] = {}
        self.annotations: dict[int, dict[str, object]] = {}
        self.collection_edges = 0

    def snapshot_rule(self, rule: object) -> object:
        from ._scalar_compiler import _enum_members
        from ._types import Component, OneOf

        if type(rule) is OneOf and rule._from_enum:
            if rule not in self.enum_rules:
                try:
                    self.enum_rules[rule] = OneOf(*cast(tuple[Any, ...], _enum_members(rule)))
                except SchemaError:
                    # Lowering reports the error if the field is active.
                    return rule
            return self.enum_rules[rule]
        if type(rule) is Component:
            operand = self.snapshot_rule(rule.rule)
            if operand is not rule.rule:
                return Component(rule.name, cast(Any, operand))
        return rule

    def snapshot(self, annotation: object) -> object:
        origin = get_origin(annotation)
        args = get_args(annotation)
        if origin is Annotated:
            primitive = self.snapshot(args[0])
            metadata = [self.snapshot_rule(rule) for rule in args[1:]]
            if primitive is not args[0] or any(a is not b for a, b in zip(metadata, args[1:])):
                return Annotated[(primitive, *metadata)]
        elif origin in layouts.LAYOUTS:
            self.collection_edges += len(args)
            if self.collection_edges > 4096:
                raise SchemaError("nested schema exceeds the 4096-node limit")
            if origin in layouts.UNIONS and not 1 <= len(args) <= 128:
                raise SchemaError("unions require 1..128 variants")
            return GenericAlias(origin, tuple(self.snapshot(arg) for arg in args))
        elif origin is list and len(args) == 1:
            child = self.snapshot(args[0])
            if child is not args[0]:
                return GenericAlias(list, child)
        elif origin in (typing.Union, UnionType, typing.Required, typing.NotRequired):
            children = tuple(self.snapshot(arg) for arg in args)
            if any(a is not b for a, b in zip(children, args)):
                if origin in (typing.Required, typing.NotRequired):
                    return origin[children[0]]
                return typing.Union[children]
        return annotation

    def typed_dict_annotations(self, model: type) -> dict[str, object]:
        from ._compiler import _NestedCompiler

        key = id(model)
        if key not in self.annotations:
            self.annotations[key] = {
                name: self.snapshot(value)
                for name, value in _NestedCompiler._typed_dict_fields(model).items()
            }
        return self.annotations[key]

    def node(self, annotation: object, depth: int) -> NodeBinding:
        if depth > _MAX_DEPTH:
            raise SchemaError(f"nested schema exceeds the {_MAX_DEPTH}-level depth limit")
        primitive, nullable, metadata = _strip(annotation)
        origin = get_origin(primitive)
        if origin in (*layouts.UNIONS, layouts.Map):
            from ._compiler import _bound_items, variant
            args = get_args(primitive)
            mapping = origin is layouts.Map
            names = ("key", "value") if mapping else tuple(variant(_bound_items(a)[2]).name for a in args)
            fields = tuple(
                FieldBinding(name, i, True, None, (), False, None, self.node(arg, depth + 1 + mapping),
                             None, False, _family_of(arg))
                for i, (name, arg) in enumerate(zip(names, args))
            )
            binding = _finish(origin.__name__, None, fields, "forbid", False)
            children = NodeBinding("struct", struct=binding, synthetic=True,
                                   has_unique_maps=binding.has_unique_maps,
                                   has_byte_views=binding.has_byte_views)
            if mapping:
                unique = any(isinstance(m, layouts.MapOptions) and m.unique_keys for m in metadata)
                return NodeBinding("list", item=children, nullable=nullable, annotation=annotation,
                                   layout=origin, has_unique_maps=unique or binding.has_unique_maps,
                                   has_byte_views=binding.has_byte_views)
            return NodeBinding("struct", struct=binding, nullable=nullable, annotation=annotation,
                               synthetic=True, layout=origin, has_unique_maps=binding.has_unique_maps,
                               has_byte_views=binding.has_byte_views)
        if origin in (list, *layouts.LISTS):
            args = get_args(primitive)
            if len(args) != 1:
                raise SchemaError("nested lists require exactly one item annotation")
            item = self.node(args[0], depth + 1)
            layout = origin if origin is not list else None
            if any(isinstance(m, layouts.FixedSizeList) for m in metadata):
                layout = layouts.FixedSizeList
            return NodeBinding("list", item=item, nullable=nullable, annotation=annotation,
                               layout=layout, has_unique_maps=item.has_unique_maps,
                               has_byte_views=item.has_byte_views)
        if isinstance(primitive, type) and issubclass(primitive, self.resolver.base):
            binding = self.model(primitive, depth + 1)
            return NodeBinding("struct", struct=binding, nullable=nullable, annotation=annotation,
                               has_unique_maps=binding.has_unique_maps,
                               has_byte_views=binding.has_byte_views)
        if isinstance(primitive, type) and _is_typed_dict(primitive):
            binding = self.typed_dict(primitive, depth + 1)
            return NodeBinding("struct", struct=binding, nullable=nullable, annotation=annotation,
                               has_unique_maps=binding.has_unique_maps,
                               has_byte_views=binding.has_byte_views)
        from ._types import BinaryView, Utf8View

        return NodeBinding("scalar", nullable=nullable, annotation=annotation,
                           has_byte_views=primitive is BinaryView or primitive is Utf8View)

    def model(self, model: type, depth: int = 1) -> StructBinding:
        identity = id(model)
        if identity in self.active:
            raise SchemaError("recursive nested schema declarations are not supported")
        cached = self.memo.get(identity)
        if cached is not None:
            return cached
        self.active.add(identity)
        try:
            resolved = self.resolver.resolve(model)
            binding = self._struct(resolved, depth)
        finally:
            self.active.discard(identity)
        self.memo[identity] = binding
        return binding

    def _struct(self, resolved: ResolvedModel, depth: int) -> StructBinding:
        fields: list[FieldBinding] = []
        index = 0
        for item in resolved.fields:
            definition = item.definition
            alias = definition.alias
            node = self.node(self.snapshot(definition.annotation), depth)
            if definition.format_set and definition.format is not None:
                _check_format(item.name, definition.format, node)
            fields.append(FieldBinding(
                item.name, index if item.active else None, item.active,
                alias.name if alias else None, alias.accept if alias else (),
                alias.allow_name if alias else False, item.if_present, node,
                definition.format, definition.format_set, definition.family,
            ))
            if item.active:
                index += 1
        model = resolved.model
        return _finish(model.__name__, model_family(model), tuple(fields), resolved.extra, False)

    def typed_dict(self, model: type, depth: int) -> StructBinding:
        identity = id(model)
        cached = self.memo.get(identity)
        if cached is not None:
            return cached
        self.active.add(identity)
        try:
            annotations = self.typed_dict_annotations(model)
            fields = tuple(
                FieldBinding(name, index, True, None, (), False, None, self.node(annotation, depth),
                             None, False, _family_of(annotation))
                for index, (name, annotation) in enumerate(annotations.items())
                if get_origin(annotation) is not typing.ClassVar
            )
        finally:
            self.active.discard(identity)
        binding = _finish(model.__name__, None, fields, "forbid", True)
        self.memo[identity] = binding
        return binding


def _check_format(name: str, fmt: object, node: NodeBinding) -> None:
    """Reject model-declared formats that readers could not apply as declared."""
    from ._canonical import JsonFormat

    if type(fmt) is not JsonFormat:
        raise SchemaError(f"field {name!r} declares an unsupported format")
    if not node.accepts_json_format:
        raise SchemaError(f"field {name!r} declares a format but needs a struct or list target")


def model_family(model: type) -> str | None:
    """Return the single adapter family declared anywhere in a model's MRO."""
    families = {
        family for cls in model.__mro__
        if (family := vars(cls).get("__licanius_family__")) is not None
    }
    if len(families) > 1:
        raise SchemaError("a model hierarchy can use at most one adapter family")
    return next(iter(families), None)


def _finish(
    model_name: str, family: str | None, fields: tuple[FieldBinding, ...], extra: ExtraPolicy, typed_dict: bool,
) -> StructBinding:
    lookup: dict[str, tuple[FieldBinding, bool]] = {}
    for binding in fields:
        for spelling in binding.reserved:
            lookup[spelling] = (binding, binding.alias is not None and spelling == binding.name)
    direct_ok = extra == "forbid" and all(
        binding.active and not binding.accept and not binding.allow_name
        and not (binding.format_set and binding.format is not None)
        for binding in fields
    ) and all(_node_simple(binding.node, "direct_ok") for binding in fields)
    # Keep the canonical lowering for aliased schemas. Only flat kernels
    # can resolve forbidden Python names directly in records and JSON.
    simple = direct_ok and (typed_dict or all(binding.alias is None for binding in fields)) and all(
        _node_simple(binding.node, "simple") for binding in fields
    )
    active = tuple(binding for binding in fields if binding.active)
    collection_path: tuple[str, ...] | None = None
    for member in active:
        node = member.node
        while node.layout is None and node.item is not None:
            node = node.item
        if node.layout is not None:
            collection_path = (member.name,)
            break
        if node.struct is not None and node.struct.collection_path:
            collection_path = (member.name, *node.struct.collection_path)
            break
    return StructBinding(
        model_name, family, fields, active, extra, typed_dict, lookup,
        {binding.name: binding for binding in fields}, simple, direct_ok,
        has_unique_maps=any(member.node.has_unique_maps for member in active),
        has_byte_views=any(member.node.has_byte_views for member in active),
        collection_path=collection_path,
    )


def _node_simple(node: NodeBinding, attribute: str = "simple") -> bool:
    if node.kind == "list":
        return node.item is not None and _node_simple(node.item, attribute)
    if node.kind == "struct":
        return node.struct is not None and bool(getattr(node.struct, attribute))
    return True


def check_model_families(
    binding: StructBinding, format_overrides: frozenset[tuple[tuple[str, ...], bool]] = frozenset(),
) -> None:
    """Check each nested model in its family's context, including decoded subtrees."""
    seen: set[tuple[StructBinding, str | None, bool, frozenset[tuple[tuple[str, ...], bool]]]] = set()

    def walk(
        struct: StructBinding, family: str | None, in_json: bool,
        overrides: frozenset[tuple[tuple[str, ...], bool]],
    ) -> None:
        key = (struct, family, in_json, overrides)
        if key in seen:
            return
        seen.add(key)
        for item in struct.fields:
            if item.family is not None and item.family != family and not (in_json and item.family == "json"):
                raise SchemaError(
                    f"field {item.name!r} uses a {item.family} declaration; "
                    f"derive the model from lc.{item.family}.Model"
                )
            node = item.node
            while node.kind == "list" and node.item is not None:
                node = node.item
            child = node.struct
            if child is None:
                continue
            decoded = item.format is not None
            descendants = set()
            for path, enabled in overrides:
                if path[0] == item.name:
                    if len(path) == 1:
                        decoded = enabled
                    else:
                        descendants.add((path[1:], enabled))
            json_boundary = decoded or in_json
            allowed = (None, family, "json") if json_boundary else (None, family)
            if child.family not in allowed:
                raise SchemaError(
                    f"nested field {item.name!r} uses lc.{child.family}.Model outside that adapter family"
                )
            child_family = child.family if child.family is not None else family
            walk(child, child_family, json_boundary and child.family is None, frozenset(descendants))

    walk(binding, binding.family, False, format_overrides)


class _WireFields:
    """Provide the compiler with active fields keyed for one wire mode."""

    def __init__(
        self, base: type, binder: _Binder, mode: WireMode, *, excluded: tuple[int, FieldBinding] | None = None,
    ):
        self.base = base
        self.binder = binder
        self.mode: WireMode = mode
        self.excluded = excluded

    def fields(self, model: type) -> dict[str, tuple[str, object]]:
        fields = (
            (self.excluded[1],) if self.excluded is not None and self.excluded[0] == id(model)
            else self.binder.model(model).active
        )
        return {item.name: (item.key(self.mode), item.node.annotation) for item in fields}


def translate_reference(root: StructBinding, segments: tuple[str, ...], mode: WireMode) -> tuple[str, ...]:
    struct: StructBinding | None = root
    output: list[str] = []
    for segment in segments:
        if struct is None:
            raise SchemaError(f"reference {'.'.join(segments)!r} continues past a scalar field")
        binding = struct.by_name.get(segment) if type(segment) is str else None
        if binding is None or not binding.active:
            raise SchemaError(f"unknown field reference {'.'.join(map(str, segments))!r}")
        output.append(binding.key(mode))
        node: NodeBinding | None = binding.node
        while node is not None and node.kind == "list":
            node = node.item
        struct = node.struct if node is not None else None
    return tuple(output)


def _struct_at(root: StructBinding, segments: tuple[str, ...]) -> StructBinding:
    struct: StructBinding | None = root
    for segment in segments:
        assert struct is not None
        binding = struct.by_name[segment]
        node: NodeBinding | None = binding.node
        while node is not None and node.kind == "list":
            node = node.item
        struct = node.struct if node is not None else None
    if struct is None:
        raise SchemaError("item predicate scope must name a list of structs")
    return struct


def translate_predicates(root: StructBinding, predicates: tuple[object, ...], mode: WireMode) -> tuple[object, ...]:
    from ._predicates import AllOf, AnyOf, Compare, FieldRef, ItemPredicate, Not, RowPredicate

    if type(predicates) is not tuple:
        raise SchemaError("predicates must be an exact tuple")

    def ref(scope: StructBinding, value: object) -> FieldRef:
        if type(value) is not FieldRef or type(value.segments) is not tuple:
            raise SchemaError("predicate paths require FieldRef")
        return FieldRef(*translate_reference(scope, value.segments, mode))

    def expression(scope: StructBinding, value: object) -> Any:
        if type(value) is Compare:
            return Compare(ref(scope, value.left), value.op, ref(scope, value.right))
        if type(value) is AllOf:
            return AllOf(*(expression(scope, child) for child in value.expressions))
        if type(value) is AnyOf:
            return AnyOf(*(expression(scope, child) for child in value.expressions))
        if type(value) is Not:
            return Not(expression(scope, value.expression))
        return value

    output: list[object] = []
    for predicate in predicates:
        if type(predicate) is RowPredicate:
            output.append(RowPredicate(predicate.rule_id, expression(root, predicate.expression), on_null=predicate.on_null))
        elif type(predicate) is ItemPredicate:
            scope = ref(root, predicate.scope)
            item_scope = _struct_at(root, predicate.scope.segments)
            output.append(ItemPredicate(predicate.rule_id, scope, expression(item_scope, predicate.expression), on_null=predicate.on_null))
        else:
            output.append(predicate)
    return tuple(output)


def translate_dataset_rules(root: StructBinding, rules: tuple[object, ...], mode: WireMode) -> tuple[object, ...]:
    from dataclasses import replace

    from ._dataset import GroupCount, GroupSum, Monotonic, SequenceStep
    from ._predicates import FieldRef

    if type(rules) is not tuple:
        raise SchemaError("dataset_rules must be an exact tuple")

    def ref(value: object) -> object:
        if type(value) is not FieldRef or type(value.segments) is not tuple or len(value.segments) != 1:
            return value
        return FieldRef(*translate_reference(root, value.segments, mode))

    output: list[object] = []
    for rule in rules:
        if isinstance(rule, (Monotonic, SequenceStep)) and type(rule) in (Monotonic, SequenceStep):
            output.append(replace(rule, field=ref(rule.field)))  # type: ignore[arg-type]
        elif type(rule) is GroupCount:
            by = tuple(ref(key) for key in rule.by) if type(rule.by) is tuple else rule.by
            output.append(replace(rule, by=by))  # type: ignore[arg-type]
        elif type(rule) is GroupSum:
            by = tuple(ref(key) for key in rule.by) if type(rule.by) is tuple else rule.by
            output.append(replace(rule, field=ref(rule.field), by=by))  # type: ignore[arg-type]
        else:
            output.append(rule)
    return tuple(output)


class _Lock:
    lock = threading.RLock()
