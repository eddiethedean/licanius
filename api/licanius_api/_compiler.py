from __future__ import annotations

import inspect
import math
import struct
import types
import typing
from datetime import date
from typing import Annotated, Any, ClassVar, TypeGuard, cast, get_args, get_origin

from . import _collections as layouts
from ._extensions import Extension

if typing.TYPE_CHECKING:
    from ._compiled import _WireFields

from ._types import (
    Binary,
    Bool,
    Component,
    Dictionary, EncodingChain,
    Eq,
    ExactByteLength,
    ExactLength,
    FixedSizeBinary,
    Float16,
    Null,
    Float32,
    Float64,
    Ge,
    Gt,
    Int8,
    Int16,
    Int32,
    Int64,
    Le,
    Lt,
    Max,
    MaxByteLength,
    MaxLength,
    Min,
    MinByteLength,
    MinLength,
    MultipleOf,
    Ne,
    Nullable,
    Range,
    RunEndEncoded,
    SchemaError,
    UInt8,
    UInt16,
    UInt32,
    UInt64,
    Utf8,
    lower_metadata,
)
from ._adapter_protocol import (
    FieldDeclaration,
    NullableNode,
    SchemaDescription,
    StructNode,
)
from ._annotations import _check_typed_dict_annotations, _is_typed_dict, _resolved_type_hints
from ._dataset import _DatasetDeclaration
from ._exact_compiler import ExactDeclaration, is_marker, lower_exact
from ._predicates import _PredicateDeclaration
from ._scalar_compiler import (
    BUDGET,
    VARIABLE,
    _ScalarRules,
    is_scalar_rule,
    lower_scalar_rules,
)


def _is_arrow_storage(item: object) -> TypeGuard[Dictionary | RunEndEncoded]:
    return type(item) is Dictionary or type(item) is RunEndEncoded


def _bound_items(
    annotation: object, *, typed_dict_required: bool | None = None,
) -> tuple[object, bool, list[object]]:
    nullable = False
    qualifier: bool | None = None
    field_position = typed_dict_required is not None
    metadata: list[object] = []
    while True:
        origin = get_origin(annotation)
        if origin is Annotated:
            args = get_args(annotation)
            annotation = args[0]
            metadata.extend(lower_metadata(item) for item in args[1:])
            continue
        if origin in (typing.Required, typing.NotRequired):
            if not field_position:
                raise SchemaError("Required and NotRequired apply only to TypedDict field declarations")
            if qualifier is not None:
                raise SchemaError("a TypedDict field has multiple requiredness qualifiers")
            qualifier = origin is typing.Required
            (annotation,) = get_args(annotation)
            continue
        if origin in (typing.Union, types.UnionType):
            field_position = False
            args = get_args(annotation)
            non_null = tuple(arg for arg in args if arg is not type(None))
            if len(non_null) != 1 or len(args) != 2:
                raise SchemaError("only T | None / Optional[T] unions are supported")
            annotation = non_null[0]
            nullable = True
            continue
        break
    if qualifier is False or (qualifier is None and typed_dict_required is False):
        raise SchemaError("TypedDict fields must all be required")
    for item in metadata:
        if isinstance(item, Nullable):
            nullable = True
        elif type(item) is FixedSizeBinary and annotation is not bytes:
            raise SchemaError("FixedSizeBinary must annotate bytes")
        elif type(item) is layouts.FixedSizeList and get_origin(annotation) is not list:
            raise SchemaError("FixedSizeList must annotate a list")
        elif type(item) is layouts.MapOptions and get_origin(annotation) is not layouts.Map:
            raise SchemaError("MapOptions must annotate an Arrow map")
        elif type(item) not in (Extension, FixedSizeBinary, Component, *layouts.PARAMETERS) and not is_marker(item) and type(item) is not EncodingChain and not _is_arrow_storage(item) and not is_scalar_rule(item) and not isinstance(
            item, (Gt, Ge, Lt, Le, Range, Min, Max, Eq, Ne, MultipleOf)
        ):
            raise SchemaError(f"unsupported field metadata: {type(item).__name__}")
    return annotation, nullable, metadata


def _arrow_storage(name: str, metadata: list[object]) -> tuple[str, str] | None:
    markers = [item for item in metadata if _is_arrow_storage(item)]
    if not markers:
        return None
    if len(markers) != 1:
        raise SchemaError(f"field {name!r} requires a single Arrow storage marker")
    marker = markers[0]
    allowed: tuple[type, ...]
    if isinstance(marker, Dictionary):
        kind, width = "dictionary", marker.index_type
        allowed = (Int8, Int16, Int32, Int64, UInt8, UInt16, UInt32, UInt64)
    else:
        kind, width = "run_end", marker.run_end_type
        allowed = (Int16, Int32, Int64)
    if not any(width is candidate for candidate in allowed):
        choices = ", ".join(candidate.__name__ for candidate in allowed)
        raise SchemaError(f"{type(marker).__name__} for field {name!r} requires one of {choices}")
    return kind, width.__name__


def _int_endpoint(value: object, primitive: type[object], name: str) -> int:
    if type(value) is not int:
        raise SchemaError(f"{name} bounds require an exact Python int")
    if primitive in (UInt8, UInt16, UInt32, UInt64):
        minimum, maximum = 0, (1 << {UInt8: 8, UInt16: 16, UInt32: 32, UInt64: 64}[cast(Any, primitive)]) - 1
    else:
        bits = {Int8: 8, Int16: 16, Int32: 32, Int64: 64}[cast(Any, primitive)]
        minimum, maximum = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    if value < minimum or value > maximum:
        raise SchemaError(f"{name} bound is outside the {primitive.__name__} domain")
    return value


def _float_endpoint(value: object, name: str, primitive: type[object]) -> float:
    if type(value) is float:
        result = value
    elif type(value) is int:
        try:
            result = float(value)
        except OverflowError as error:
            raise SchemaError(f"{name} bound integer is outside the Float64 domain") from error
        if int(result) != value:
            raise SchemaError(f"{name} bound integer is not losslessly representable as Float64")
    else:
        raise SchemaError(f"{name} bounds require an exact Python int or float")
    if not math.isfinite(result):
        raise SchemaError(f"{name} bound must be finite")
    if primitive in (Float16, Float32):
        fmt = "!e" if primitive is Float16 else "!f"
        try:
            narrowed = struct.unpack(fmt, struct.pack(fmt, result))[0]
        except OverflowError as error:
            raise SchemaError(f"{name} bound is outside the {primitive.__name__} domain") from error
        if narrowed != result:
            raise SchemaError(f"{name} bound is not exactly representable as {primitive.__name__}")
    return result


_PYTHON_TYPE_ALIASES = (
    (float, Float64),
    (int, Int64),
    (bool, Bool),
    (str, Utf8),
    (bytes, Binary),
)


_NumericBound = tuple[int | float, bool]


def _compile_field(
    name: str, primitive: object, nullable: bool, metadata: list[object],
) -> tuple[str, bool, tuple[str, bool] | None, tuple[str, bool] | None, tuple[tuple[str, str], ...]]:
    widths = [rule.byte_width for rule in metadata if isinstance(rule, FixedSizeBinary)]
    if widths and (primitive is not Binary or len(widths) != 1):
        raise SchemaError("FixedSizeBinary requires a single width on bytes")
    if primitive is Null:
        if any(type(rule) is not Nullable for rule in metadata):
            raise SchemaError("Null fields cannot have value rules")
        return "Null", nullable, None, None, ()
    if not isinstance(primitive, type) or not any(
        primitive is kind for kind in (
            UInt8, UInt16, UInt32, UInt64, Int8, Int16, Int32, Int64, Float16, Float32, Float64, Bool, *VARIABLE,
        )
    ):
        raise SchemaError(f"field {name!r} uses an unsupported scalar annotation")

    if primitive in VARIABLE:
        if any(isinstance(rule, (Gt, Ge, Lt, Le, Range, Min, Max, Eq, Ne, MultipleOf)) for rule in metadata):
            raise SchemaError("text and binary fields do not support numeric rules")
        kind = f"FixedSizeBinary:{widths[0]}" if widths else primitive.__name__
        return kind, nullable, None, None, ()

    lower: _NumericBound | None = None
    upper: _NumericBound | None = None
    compiled_rules: dict[str, int | float | bool] = {}

    def add_lower(value: object, inclusive: bool) -> None:
        nonlocal lower
        if primitive is Bool:
            raise SchemaError(f"Bool field {name!r} does not support numeric comparison bounds")
        endpoint = _float_endpoint(value, name, primitive) if primitive in (Float16, Float32, Float64) else _int_endpoint(value, primitive, name)
        if lower is None or endpoint > lower[0] or (endpoint == lower[0] and not inclusive):
            lower = (endpoint, inclusive)

    def add_upper(value: object, inclusive: bool) -> None:
        nonlocal upper
        if primitive is Bool:
            raise SchemaError(f"Bool field {name!r} does not support numeric comparison bounds")
        endpoint = _float_endpoint(value, name, primitive) if primitive in (Float16, Float32, Float64) else _int_endpoint(value, primitive, name)
        if upper is None or endpoint < upper[0] or (endpoint == upper[0] and not inclusive):
            upper = (endpoint, inclusive)

    def add_rule(kind: str, value: object) -> None:
        if primitive is Bool:
            if kind == "multiple_of" or type(value) is not bool:
                raise SchemaError(f"Bool field {name!r} supports only exact Eq(bool) and Ne(bool)")
            endpoint: int | float | bool = value
        elif primitive in (Float16, Float32, Float64):
            endpoint = _float_endpoint(value, name, primitive)
        else:
            endpoint = _int_endpoint(value, primitive, name)
        if kind == "multiple_of" and endpoint <= 0:
            raise SchemaError(f"MultipleOf for {name!r} must be strictly positive")
        previous = compiled_rules.get(kind)
        if previous is not None and (type(previous) is not type(endpoint) or previous != endpoint):
            raise SchemaError(f"field {name!r} has multiple distinct {kind} rules")
        compiled_rules[kind] = endpoint

    for rule in metadata:
        if isinstance(rule, Gt):
            add_lower(rule.value, False)
        elif isinstance(rule, Ge):
            add_lower(rule.value, True)
        elif isinstance(rule, Lt):
            add_upper(rule.value, False)
        elif isinstance(rule, Le):
            add_upper(rule.value, True)
        elif isinstance(rule, Range):
            add_lower(rule.lower, True)
            add_upper(rule.upper, True)
        elif isinstance(rule, Min):
            add_lower(rule.value, True)
        elif isinstance(rule, Max):
            add_upper(rule.value, True)
        elif isinstance(rule, Eq):
            add_rule("eq", rule.value)
        elif isinstance(rule, Ne):
            add_rule("ne", rule.value)
        elif isinstance(rule, MultipleOf):
            add_rule("multiple_of", rule.value)

    if primitive is Bool and (lower is not None or upper is not None):
        raise SchemaError(f"Bool field {name!r} does not support numeric comparison bounds")
    if "eq" in compiled_rules and "ne" in compiled_rules and compiled_rules["eq"] == compiled_rules["ne"]:
        raise SchemaError(f"Eq and Ne conflict for field {name!r}")
    if "eq" in compiled_rules:
        equal = compiled_rules["eq"]
        if lower is not None and (equal < lower[0] or (equal == lower[0] and not lower[1])):
            raise SchemaError(f"Eq for field {name!r} conflicts with its lower bound")
        if upper is not None and (equal > upper[0] or (equal == upper[0] and not upper[1])):
            raise SchemaError(f"Eq for field {name!r} conflicts with its upper bound")
        if "multiple_of" in compiled_rules:
            divisor = compiled_rules["multiple_of"]
            if primitive in (Float16, Float32, Float64):
                numerator, denominator = float(equal).as_integer_ratio()
                divisor_numerator, divisor_denominator = float(divisor).as_integer_ratio()
                divisible = (numerator * divisor_denominator) % (denominator * divisor_numerator) == 0
            else:
                divisible = equal % divisor == 0
            if not divisible:
                raise SchemaError(f"Eq for field {name!r} conflicts with MultipleOf")
    if "ne" in compiled_rules and lower is not None and upper is not None and lower == upper and compiled_rules["ne"] == lower[0]:
        raise SchemaError(f"bounds and Ne admit no value for field {name!r}")
    if "multiple_of" in compiled_rules and lower is not None and upper is not None and lower == upper:
        only = lower[0]
        divisor = compiled_rules["multiple_of"]
        if primitive in (Float16, Float32, Float64):
            numerator, denominator = float(only).as_integer_ratio()
            divisor_numerator, divisor_denominator = float(divisor).as_integer_ratio()
            divisible = (numerator * divisor_denominator) % (denominator * divisor_numerator) == 0
        else:
            divisible = only % divisor == 0
        if not divisible:
            raise SchemaError(f"bounds and MultipleOf admit no value for field {name!r}")
    def encode(bound: _NumericBound | None) -> tuple[str, bool] | None:
        return None if bound is None else (str(bound[0]), bound[1])

    encoded_rules = tuple(
        (kind, str(compiled_rules[kind]).lower() if type(compiled_rules[kind]) is bool else str(compiled_rules[kind]))
        for kind in ("eq", "ne", "multiple_of")
        if kind in compiled_rules
    )
    return primitive.__name__, nullable, encode(lower), encode(upper), encoded_rules


def _scalar_alias(primitive: object) -> str | None:
    if primitive is date:
        return "date"
    return next((alias.__name__ for alias, _ in _PYTHON_TYPE_ALIASES if primitive is alias), None)


def _own_model_annotations(model: type) -> dict[str, object]:
    try:
        declared = inspect.get_annotations(model, eval_str=False)
    except RecursionError as error:
        raise SchemaError("schema annotations exceed Python's recursion limit") from error
    except (AttributeError, NameError, TypeError, SyntaxError) as error:
        raise SchemaError(f"could not inspect schema annotations: {error}") from error
    if not declared:
        return {}
    try:
        return _resolved_type_hints(model, own_annotations=declared)
    except RecursionError as error:
        raise SchemaError("schema annotations exceed Python's recursion limit") from error
    except (AttributeError, NameError, TypeError, SyntaxError) as error:
        raise SchemaError(f"could not resolve schema annotations: {error}") from error


def _validate_key(key: str) -> None:
    if type(key) is not str or not key:
        raise SchemaError("field name must be a nonempty exact str")
    try:
        key.encode("utf-8")
    except UnicodeEncodeError as error:
        raise SchemaError("field name must be valid UTF-8") from error


def variant(metadata: list[object]) -> layouts.Variant:
    variants = [v for v in metadata if isinstance(v, layouts.Variant)]
    if len(variants) != 1:
        raise SchemaError("each union child requires one Variant")
    _validate_key(variants[0].name)
    return variants[0]


def compile_model(
    model: type, model_fields: _WireFields, predicates: list[_PredicateDeclaration] | None = None,
    dataset_rules: list[_DatasetDeclaration] | None = None,
) -> SchemaDescription:
    from . import _providers

    description = describe_model(model, model_fields, predicates, dataset_rules)
    failure = _providers.schema_checker(description)
    if failure is not None:
        raise SchemaError(str(failure.detail)) from failure.cause
    return description


def composed_storage(primitive: object, metadata: list[object]) -> bool:
    return any(type(m) in (EncodingChain, Extension) for m in metadata) or (
        any(_is_arrow_storage(m) for m in metadata)
        and primitive not in (int, float, bool, Int8, Int16, Int32, Int64, UInt8, UInt16, UInt32, UInt64,
                              Float32, Float64, Bool)
    )


def describe_model(
    model: type, model_fields: _WireFields, predicates: list[_PredicateDeclaration] | None = None,
    dataset_rules: list[_DatasetDeclaration] | None = None,
) -> SchemaDescription:
    base = model_fields.base
    resolved = model_fields.fields(model)
    if not resolved:
        raise SchemaError("a ValidationModel must declare at least one supported field")
    nested = False
    for _, annotation in resolved.values():
        primitive, _nullable, _metadata = _bound_items(annotation)
        origin = get_origin(primitive)
        if composed_storage(primitive, _metadata) or origin in (list, *layouts.LAYOUTS) or (
            isinstance(primitive, type)
            and (issubclass(primitive, base) or _is_typed_dict(primitive))
        ):
            nested = True
            break
    if nested:
        compiler = _NestedCompiler(model_fields)
        tree = compiler.model_node(model)
        aliases = tuple(
            _scalar_alias(_bound_items(annotation)[0])
            for _, annotation in resolved.values()
        )
        return SchemaDescription.from_lowered(
            compiler.leaf_fields, compiler.leaf_storage, compiler.leaf_rules, tree,
            compiler.leaf_exact, predicates, dataset_rules, tuple(resolved), aliases,
        )
    fields: list[FieldDeclaration] = []
    storage: list[tuple[str, str] | None] = []
    scalar_rules: list[_ScalarRules | None] = []
    exact_rules: list[ExactDeclaration | None] = []
    remaining = BUDGET
    annotation_aliases = []
    for name, (external, annotation) in resolved.items():
        primitive, nullable, metadata = _bound_items(annotation)
        if any(isinstance(m, layouts.Variant) for m in metadata):
            raise SchemaError("Variant requires an immediate union child")
        alias = _scalar_alias(primitive)
        for python_type, descriptor in _PYTHON_TYPE_ALIASES:
            if primitive is python_type:
                primitive = descriptor
                alias = python_type.__name__
                break
        _validate_key(external)
        exact, remaining = lower_exact(primitive, metadata, remaining)
        layout = _arrow_storage(name, metadata)
        if exact is not None:
            if layout is not None:
                raise SchemaError("temporal and decimal leaves require unencoded Arrow storage")
            fields.append((external, "Int32", nullable, None, None, ()))
            scalar_rules.append(None)
        else:
            if any(type(rule) is Component for rule in metadata):
                raise SchemaError("Component rules require a calendar interval")
            fields.append((external, *_compile_field(name, primitive, nullable, metadata)))
            rules, remaining = lower_scalar_rules(fields[-1][1], metadata, remaining)
            scalar_rules.append(rules)
        storage.append(layout)
        exact_rules.append(exact)
        annotation_aliases.append(alias)
    return SchemaDescription.from_lowered(
        fields, storage, scalar_rules, None, exact_rules, predicates, dataset_rules,
        tuple(resolved), tuple(annotation_aliases),
    )


class _NestedCompiler:
    """Compile supported nested annotations before a source is inspected."""

    MAX_DEPTH = 16
    MAX_NODES = 4096

    def __init__(self, model_fields: _WireFields):
        self.model_fields = model_fields
        self.nodes = 0
        self.expanded_nodes = 0
        self.encoded = False
        self.active: set[int] = set()
        self.memo: dict[int, tuple[StructNode, int]] = {}
        self.leaf_fields: list[FieldDeclaration] = []
        self.leaf_storage: list[None] = []
        self.leaf_rules: list[_ScalarRules | None] = []
        self.leaf_exact: list[ExactDeclaration | None] = []
        self.remaining = BUDGET

    def _charge_node(self, depth: int, count: int = 1, *, shared: bool = False) -> None:
        # Legacy plain models can share a definition. Composed storage must
        # fit the expanded descriptor budget at every physical use site.
        if not shared:
            self.nodes += count
        self.expanded_nodes += count
        if self.nodes > self.MAX_NODES or (self.encoded and self.expanded_nodes > self.MAX_NODES):
            raise SchemaError(f"nested schema exceeds the {self.MAX_NODES}-node limit")
        if depth > self.MAX_DEPTH:
            raise SchemaError(f"nested schema exceeds the {self.MAX_DEPTH}-level depth limit")

    @staticmethod
    def _typed_dict_fields(model: type) -> dict[str, object]:
        try:
            declared = inspect.get_annotations(model, eval_str=False)
            _check_typed_dict_annotations(model, declared)
            resolved = _resolved_type_hints(model)
        except RecursionError as error:
            raise SchemaError("schema annotations exceed Python's recursion limit") from error
        except (AttributeError, NameError, TypeError, SyntaxError) as error:
            raise SchemaError(f"could not resolve nested schema annotations: {error}") from error
        fields = {}
        for name in declared:
            if name not in resolved:
                raise SchemaError(f"could not resolve nested annotation for {name!r}")
            fields[name] = resolved[name]
        return fields

    def model_node(self, model: type, *, depth: int = 1) -> StructNode:
        identity = id(model)
        if identity in self.active:
            raise SchemaError("recursive nested schema declarations are not supported")
        if identity in self.memo:
            cached, size = self.memo[identity]
            self._charge_node(depth, size, shared=True)
            return cached
        start = self.expanded_nodes
        self._charge_node(depth)
        is_typed_dict = _is_typed_dict(model)
        fields = (
            {key: (key, value) for key, value in self.model_fields.binder.typed_dict_annotations(model).items()}
            if is_typed_dict else self.model_fields.fields(model)
        )
        required_keys = getattr(model, "__required_keys__", None) if is_typed_dict else None
        self.active.add(identity)
        output: list[tuple[str, NullableNode]] = []
        external_seen: set[str] = set()
        try:
            for name, (external, annotation) in fields.items():
                if is_typed_dict and get_origin(annotation) is ClassVar:
                    continue
                self._charge_node(depth)
                required = name in required_keys if required_keys is not None else None
                _validate_key(external)
                child = self.annotation_node(*_bound_items(annotation, typed_dict_required=required), depth)
                if external in external_seen:
                    raise SchemaError(f"duplicate nested field name: {external!r}")
                external_seen.add(external)
                output.append((external, child))
        finally:
            self.active.remove(identity)
        if not output:
            raise SchemaError("nested models must declare at least one supported field")
        result: StructNode = ("struct", tuple(output))
        self.memo[identity] = result, self.expanded_nodes - start
        # The root descriptor carries nullable=False because the public row
        # API itself requires a record. Nested uses wrap this node at the use site.
        return result

    def _scalar_node(
        self, primitive: object, nullable: bool, metadata: list[object], parent_depth: int,
    ) -> NullableNode:
        self._charge_node(parent_depth)
        for python_type, descriptor in _PYTHON_TYPE_ALIASES:
            if primitive is python_type:
                primitive = descriptor
                break
        leaf_index = len(self.leaf_fields)
        leaf_name = f"__licanius_leaf_{leaf_index}"
        exact, self.remaining = lower_exact(primitive, metadata, self.remaining)
        if exact is not None:
            declaration: FieldDeclaration = (leaf_name, "Int32", False, None, None, ())
            rules = None
        else:
            if any(type(rule) is Component for rule in metadata):
                raise SchemaError("Component rules require a calendar interval")
            declaration = (leaf_name, *_compile_field(leaf_name, primitive, False, metadata))
            rules, self.remaining = lower_scalar_rules(declaration[1], metadata, self.remaining)
        self.leaf_exact.append(exact)
        self.leaf_fields.append(declaration)
        self.leaf_storage.append(None)
        self.leaf_rules.append(rules)
        return ("nullable", nullable, ("scalar", leaf_index))

    @staticmethod
    def _validate_struct_metadata(metadata: list[object]) -> None:
        for rule in metadata:
            if isinstance(rule, Nullable):
                continue
            raise SchemaError("only Nullable metadata apply to nested structs")

    def annotation_node(
        self, primitive: object, nullable: bool, metadata: list[object], parent_depth: int,
    ) -> NullableNode:
        origin = get_origin(primitive)
        args = get_args(primitive)
        extensions = [m for m in metadata if isinstance(m, Extension)]
        if extensions:
            import json
            if len(extensions) != 1:
                raise SchemaError("nested extensions require distinct fields")
            ext = extensions[0]
            self.encoded = True
            self._charge_node(parent_depth, count=1)
            inner_rules = []
            outer = []
            equal = None
            storage_index = ext.storage_index(metadata)
            for i, m in enumerate(metadata):
                if m is ext:
                    continue
                if (_is_arrow_storage(m) or isinstance(m, EncodingChain)) and i != storage_index:
                    outer.append(m)
                elif isinstance(m, Eq) and ext.name == "arrow.bool8" and type(m.value) is bool and equal is None:
                    equal = m.value
                elif i == storage_index or type(m) in (Nullable, FixedSizeBinary, *layouts.PARAMETERS) or is_marker(m):
                    inner_rules.append(m)
                else:
                    raise SchemaError("invalid extension rule")
            if len(outer) > 1:
                raise SchemaError("expected one outer encoding")
            enc = outer[0] if outer else None
            layers = enc.layers if isinstance(enc, EncodingChain) else (() if enc is None else (enc,))
            self._charge_node(parent_depth, count=len(layers))
            encoded = tuple(_arrow_storage("nested", [layer]) for layer in layers)
            inner = self.annotation_node(primitive, nullable, inner_rules, parent_depth)
            if len(inner) == 4:
                encoded += inner[3]
            if len(encoded) > 32:
                raise SchemaError("too many encoding layers")
            parameters = dict(ext.parameters)
            info = (ext.name, json.dumps(parameters, ensure_ascii=False), len(layers),
                    parameters.get("uniform_shape", ()), equal)
            return ("nullable", nullable, inner[2], encoded or None, info)
        storage = [m for m in metadata if _is_arrow_storage(m) or isinstance(m, EncodingChain)]
        if storage:
            if len(storage) != 1:
                raise SchemaError("expected one Arrow storage declaration")
            marker = storage[0]
            layers = marker.layers if isinstance(marker, EncodingChain) else (marker,)
            self.encoded = True
            self._charge_node(parent_depth, count=len(layers))
            encoded = tuple(_arrow_storage("nested", [layer]) for layer in layers)
            inner = self.annotation_node(primitive, nullable, [m for m in metadata if m is not marker], parent_depth)
            return ("nullable", nullable, inner[2], encoded)
        if any(isinstance(m, layouts.Variant) for m in metadata):
            raise SchemaError("Variant requires an immediate union child")
        if origin in layouts.UNIONS:
            self._validate_struct_metadata(metadata)
            if not 1 <= len(args) <= 128:
                raise SchemaError("unions require 1..128 variants")
            self._charge_node(parent_depth + 1, count=1 + len(args))
            fields: list[tuple[str, NullableNode]] = []
            ids: list[int] = []
            for arg in args:
                kind, optional, rules = _bound_items(arg)
                arm = variant(rules)
                if optional or arm.type_id in ids or any(name == arm.name for name, _ in fields):
                    raise SchemaError("union children require unique IDs and names and cannot be nullable")
                ids.append(arm.type_id)
                rules.remove(arm)
                fields.append((arm.name, self.annotation_node(kind, False, rules, parent_depth + 1)))
            return ("nullable", nullable, ("struct", tuple(fields), origin is layouts.DenseUnion, tuple(ids)))
        if origin in (list, *layouts.LISTS, layouts.Map):
            self._charge_node(parent_depth + 1, count=2)
            mapping = origin is layouts.Map
            params = [m for m in metadata if isinstance(m, (layouts.FixedSizeList, layouts.MapOptions))]
            if len(params) > 1:
                raise SchemaError("duplicate collection parameters")
            if params:
                metadata.remove(params[0])
            if len(args) != 1 + mapping:
                raise SchemaError("nested lists require exactly one item annotation")
            minimum = maximum = None
            for rule in metadata:
                if type(rule) in (MinLength, MaxLength, ExactLength):
                    length = typing.cast(MinLength | MaxLength | ExactLength, rule).value
                    if type(length) is not int or not 0 <= length <= (1 << 63) - 1:
                        raise SchemaError("list length constraints require a nonnegative Int64")
                    if type(rule) is not MaxLength:
                        minimum = length if minimum is None else max(minimum, length)
                    if type(rule) is not MinLength:
                        maximum = length if maximum is None else min(maximum, length)
                elif type(rule) in (MinByteLength, MaxByteLength, ExactByteLength):
                    raise SchemaError("byte-length constraints do not apply to lists")
                elif not isinstance(rule, Nullable):
                    raise SchemaError("unsupported list constraint")
            if minimum is not None and maximum is not None and minimum > maximum:
                raise SchemaError("list length constraints are contradictory")
            if mapping:
                from . import _types as t
                self._charge_node(parent_depth + 2, count=3)
                key_type, optional, key_rules = _bound_items(args[0])
                options = typing.cast(layouts.MapOptions, params[0]) if params else layouts.MapOptions()
                if optional or key_type is t.Null:
                    raise SchemaError("map keys must be non-nullable and cannot use Null")
                if options.unique_keys and (any(isinstance(r, (FixedSizeBinary, Extension)) for r in key_rules) or key_type not in (
                    int, str, bytes, t.Int8, t.Int16, t.Int32, t.Int64, t.UInt8, t.UInt16, t.UInt32, t.UInt64,
                    t.Binary, t.LargeBinary, t.Utf8, t.LargeUtf8,
                )):
                    raise SchemaError("unsupported map uniqueness domain")
                key = self.annotation_node(*_bound_items(args[0]), parent_depth + 2)
                value = self.annotation_node(*_bound_items(args[1]), parent_depth + 2)
                entry: NullableNode = ("nullable", False, ("struct", (("key", key), ("value", value))))
                return ("nullable", nullable, ("list", minimum, maximum, entry, "map",
                                               (options.keys_sorted, options.unique_keys)))
            child = self.annotation_node(*_bound_items(args[0]), parent_depth + 1)
            if params:
                width = typing.cast(layouts.FixedSizeList, params[0]).list_size
                return ("nullable", nullable, ("list", minimum, maximum, child, "fixedsizelist", width))
            if origin is not list:
                return ("nullable", nullable, ("list", minimum, maximum, child, origin.__name__.lower(), None))
            return ("nullable", nullable, ("list", minimum, maximum, child))
        if isinstance(primitive, type) and issubclass(primitive, self.model_fields.base):
            self._validate_struct_metadata(metadata)
            model = self.model_node(primitive, depth=parent_depth + 1)
            return ("nullable", nullable, model)
        if isinstance(primitive, type) and _is_typed_dict(primitive):
            self._validate_struct_metadata(metadata)
            model = self.model_node(primitive, depth=parent_depth + 1)
            return ("nullable", nullable, model)
        return self._scalar_node(primitive, nullable, metadata, parent_depth)
