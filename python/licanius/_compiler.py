from __future__ import annotations

import inspect
import math
import struct
import types
import typing
from datetime import date
from typing import Annotated, ClassVar, TypeGuard, get_args, get_origin

from . import (
    Binary,
    Bool,
    Column,
    Component,
    Dictionary,
    Eq,
    ExactByteLength,
    ExactLength,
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
    _native,
)
from ._adapter_protocol import (
    FieldDeclaration,
    NullableNode,
    SchemaDescription,
    StructNode,
)
from ._annotations import _check_typed_dict_annotations, _resolved_type_hints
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
            metadata.extend(args[1:])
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
                raise SchemaError("only T | None / Optional[T] unions are supported in 0.1")
            annotation = non_null[0]
            nullable = True
            continue
        break
    if qualifier is False or (qualifier is None and typed_dict_required is False):
        raise SchemaError("TypedDict fields must all be required")
    for item in metadata:
        if isinstance(item, Nullable):
            nullable = True
        elif type(item) not in (Column, Component) and not is_marker(item) and not _is_arrow_storage(item) and not is_scalar_rule(item) and not isinstance(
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
        minimum, maximum = 0, (1 << {UInt8: 8, UInt16: 16, UInt32: 32, UInt64: 64}[primitive]) - 1
    else:
        bits = {Int8: 8, Int16: 16, Int32: 32, Int64: 64}[primitive]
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
    if primitive is Float32:
        try:
            narrowed = struct.unpack("!f", struct.pack("!f", result))[0]
        except OverflowError as error:
            raise SchemaError(f"{name} bound is outside the Float32 domain") from error
        if narrowed != result:
            raise SchemaError(f"{name} bound is not exactly representable as Float32")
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
    if not isinstance(primitive, type) or not any(
        primitive is kind for kind in (
            UInt8, UInt16, UInt32, UInt64, Int8, Int16, Int32, Int64, Float32, Float64, Bool, *VARIABLE,
        )
    ):
        raise SchemaError(f"field {name!r} uses an unsupported scalar annotation")

    if primitive in VARIABLE:
        if any(isinstance(rule, (Gt, Ge, Lt, Le, Range, Min, Max, Eq, Ne, MultipleOf)) for rule in metadata):
            raise SchemaError("text and binary fields do not support numeric rules")
        return primitive.__name__, nullable, None, None, ()

    lower: _NumericBound | None = None
    upper: _NumericBound | None = None
    compiled_rules: dict[str, int | float | bool] = {}

    def add_lower(value: object, inclusive: bool) -> None:
        nonlocal lower
        if primitive is Bool:
            raise SchemaError(f"Bool field {name!r} does not support numeric comparison bounds")
        endpoint = _float_endpoint(value, name, primitive) if primitive in (Float32, Float64) else _int_endpoint(value, primitive, name)
        if lower is None or endpoint > lower[0] or (endpoint == lower[0] and not inclusive):
            lower = (endpoint, inclusive)

    def add_upper(value: object, inclusive: bool) -> None:
        nonlocal upper
        if primitive is Bool:
            raise SchemaError(f"Bool field {name!r} does not support numeric comparison bounds")
        endpoint = _float_endpoint(value, name, primitive) if primitive in (Float32, Float64) else _int_endpoint(value, primitive, name)
        if upper is None or endpoint < upper[0] or (endpoint == upper[0] and not inclusive):
            upper = (endpoint, inclusive)

    def add_rule(kind: str, value: object) -> None:
        if primitive is Bool:
            if kind == "multiple_of" or type(value) is not bool:
                raise SchemaError(f"Bool field {name!r} supports only exact Eq(bool) and Ne(bool)")
            endpoint: int | float | bool = value
        elif primitive in (Float32, Float64):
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
            if primitive in (Float32, Float64):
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
        if primitive in (Float32, Float64):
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


def _is_class_variable(annotation: object) -> bool:
    if get_origin(annotation) is Annotated:
        annotation = get_args(annotation)[0]
    return annotation is ClassVar or get_origin(annotation) is ClassVar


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


class _ModelFields:
    """Resolve inherited declarations by identity for a single compilation."""

    def __init__(self, base: type):
        self.base = base
        self.declarations: dict[int, dict[str, object]] = {}
        # Keep excluded ClassVar slots until the requested schema is complete.
        self.slots: dict[int, dict[str, object]] = {id(base): {}}

    def fields(self, model: type) -> dict[str, object]:
        if model is self.base:
            raise SchemaError("ValidationModel itself has no fields")
        for owner in reversed(model.__mro__):
            if owner is object or id(owner) in self.slots:
                continue
            namespace = vars(owner)
            if owner is typing.Generic or namespace.get("__type_params__") or any(
                get_origin(parent) is not None for parent in namespace.get("__orig_bases__", ())
            ):
                raise SchemaError("generic ValidationModel declarations are not supported")
            if not all(id(parent) in self.slots for parent in owner.__bases__):
                raise SchemaError("ValidationModel bases must themselves derive from ValidationModel")

            own = _own_model_annotations(owner)
            self.declarations[id(owner)] = own
            for name, annotation in own.items():
                if name in namespace and not _is_class_variable(annotation):
                    raise SchemaError(f"defaults are not supported for validation field {name!r}")

            if len(owner.__bases__) == 1:
                inherited = self.slots[id(owner.__bases__[0])]
                self._check_shadowing(owner, inherited)
                # Both inherited positions and hidden slots carry straight
                # through a single base, including a pass-through subclass.
                self.slots[id(owner)] = inherited | own if own else inherited
            else:
                self.slots[id(owner)] = self._merge_bases(owner)
        return {
            name: annotation for name, annotation in self.slots[id(model)].items()
            if not _is_class_variable(annotation)
        }

    def _merge_bases(self, owner: type) -> dict[str, object]:
        # Reverse MRO determines positions and ClassVar exclusion. The first
        # direct base exposing a field supplies its inherited metadata.
        nearest: dict[str, object] = {}
        for ancestor in reversed(owner.__mro__):
            if ancestor is object or ancestor is self.base:
                continue
            self._check_shadowing(ancestor, nearest)
            nearest.update(self.declarations[id(ancestor)])

        own = self.declarations[id(owner)]
        for parent in reversed(owner.__bases__):
            for name, annotation in self.slots[id(parent)].items():
                if name in own or _is_class_variable(nearest[name]) or _is_class_variable(annotation):
                    continue
                nearest[name] = annotation
        return nearest

    def _check_shadowing(self, owner: type, inherited: dict[str, object]) -> None:
        # Read class dictionaries directly so properties and descriptors
        # cannot run. In a diamond, a sibling can also introduce a shadow.
        own = self.declarations[id(owner)]
        for name in vars(owner):
            if name in inherited and name not in own and not _is_class_variable(inherited[name]):
                raise SchemaError(f"unannotated shadowing of inherited validation field {name!r}")


def compile_model(
    model: type, base: type, predicates: list[_PredicateDeclaration] | None = None,
    dataset_rules: list[_DatasetDeclaration] | None = None,
) -> tuple[_native.NativeSchema, tuple[str, ...], tuple[str | None, ...]]:
    description = describe_model(model, base, predicates, dataset_rules)
    scalar_rules = [dict(rule) if rule is not None else None for rule in description.scalar_rules]
    instructions = [
        (rule_id, path, fail_null, list(steps))
        for rule_id, path, fail_null, steps in description.predicates
    ]
    try:
        native = _native.NativeSchema(
            description.fields, description.storage,
            scalar_rules if any(scalar_rules) else None,
            description.nested_tree,
            list(description.exact_rules) if any(description.exact_rules) else None,
            instructions if instructions else None,
            list(description.dataset_rules) if description.dataset_rules else None,
        )
    except MemoryError:
        raise
    except Exception as error:
        raise SchemaError(str(error)) from error
    if description.nested_tree is None:
        external_names = [item[0] for item in description.fields]
        if len(set(external_names)) != len(external_names):
            raise SchemaError("Column mappings must be unique within a model")
    return native, description.names, description.annotation_aliases


def describe_model(
    model: type, base: type, predicates: list[_PredicateDeclaration] | None = None,
    dataset_rules: list[_DatasetDeclaration] | None = None,
) -> SchemaDescription:
    model_fields = _ModelFields(base)
    resolved = model_fields.fields(model)
    if not resolved:
        raise SchemaError("a ValidationModel must declare at least one supported field")
    nested = False
    for annotation in resolved.values():
        primitive, _nullable, _metadata = _bound_items(annotation)
        origin = get_origin(primitive)
        if origin is list or (
            isinstance(primitive, type)
            and (issubclass(primitive, base) or typing.is_typeddict(primitive))
        ):
            nested = True
            break
    if nested:
        compiler = _NestedCompiler(model_fields)
        tree = compiler.model_node(model)
        aliases = tuple(
            _scalar_alias(_bound_items(annotation)[0])
            for annotation in resolved.values()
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
    for name, annotation in resolved.items():
        primitive, nullable, metadata = _bound_items(annotation)
        alias = _scalar_alias(primitive)
        for python_type, descriptor in _PYTHON_TYPE_ALIASES:
            if primitive is python_type:
                primitive = descriptor
                alias = python_type.__name__
                break
        mapped = [item.name for item in metadata if type(item) is Column] or [name]
        for mapped_name in mapped:
            if type(mapped_name) is not str or not mapped_name:
                raise SchemaError(f"Column mapping for {name!r} must be a nonempty exact str")
            try:
                mapped_name.encode("utf-8")
            except UnicodeEncodeError as error:
                raise SchemaError(f"Column mapping for {name!r} must be valid UTF-8") from error
        external = mapped[0]
        if any(item != external for item in mapped[1:]):
            raise SchemaError(f"field {name!r} has conflicting Column mappings")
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

    def __init__(self, model_fields: _ModelFields):
        self.model_fields = model_fields
        self.nodes = 0
        self.active: set[int] = set()
        self.memo: dict[int, StructNode] = {}
        self.leaf_fields: list[FieldDeclaration] = []
        self.leaf_storage: list[None] = []
        self.leaf_rules: list[_ScalarRules | None] = []
        self.leaf_exact: list[ExactDeclaration | None] = []
        self.remaining = BUDGET

    def _charge_node(self, depth: int, count: int = 1) -> None:
        self.nodes += count
        if self.nodes > self.MAX_NODES:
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
            return self.memo[identity]
        self._charge_node(depth)
        is_typed_dict = typing.is_typeddict(model)
        fields = self._typed_dict_fields(model) if is_typed_dict else self.model_fields.fields(model)
        required_keys = getattr(model, "__required_keys__", None) if is_typed_dict else None
        self.active.add(identity)
        output: list[tuple[str, NullableNode]] = []
        external_seen: set[str] = set()
        try:
            for name, annotation in fields.items():
                if is_typed_dict and get_origin(annotation) is ClassVar:
                    continue
                self._charge_node(depth)
                required = name in required_keys if required_keys is not None else None
                external, child = self.field_node(name, annotation, depth=depth, typed_dict_required=required)
                if external in external_seen:
                    raise SchemaError(f"duplicate nested field name: {external!r}")
                external_seen.add(external)
                output.append((external, child))
        finally:
            self.active.remove(identity)
        if not output:
            raise SchemaError("nested models must declare at least one supported field")
        result: StructNode = ("struct", tuple(output))
        self.memo[identity] = result
        # The root descriptor carries nullable=False because the public row
        # API itself requires a record. Nested uses wrap this node at the use site.
        return result

    def field_node(
        self, name: str, annotation: object, *, depth: int, typed_dict_required: bool | None,
    ) -> tuple[str, NullableNode]:
        primitive, nullable, metadata = _bound_items(annotation, typed_dict_required=typed_dict_required)
        columns = [item for item in metadata if type(item) is Column]
        if len(columns) > 1:
            mapped = [item.name for item in columns]
            if any(value != mapped[0] for value in mapped[1:]):
                raise SchemaError(f"field {name!r} has conflicting Column mappings")
        external = columns[0].name if columns else name
        if type(external) is not str or not external:
            raise SchemaError(f"Column mapping for {name!r} must be a nonempty exact str")
        try:
            external.encode("utf-8")
        except UnicodeEncodeError as error:
            raise SchemaError(f"Column mapping for {name!r} must be valid UTF-8") from error
        if typed_dict_required is not None and external != name:
            raise SchemaError("Column aliases are not supported for TypedDict keys")
        return external, self.annotation_node(primitive, nullable, metadata, depth, field_level=True)

    def _scalar_node(
        self, primitive: object, nullable: bool, metadata: list[object], parent_depth: int,
    ) -> NullableNode:
        self._charge_node(parent_depth)
        if any(_is_arrow_storage(item) for item in metadata):
            raise SchemaError("nested Arrow scalar storage must be unencoded")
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
    def _validate_struct_metadata(metadata: list[object], *, field_level: bool) -> None:
        for rule in metadata:
            if (field_level and type(rule) is Column) or isinstance(rule, Nullable):
                continue
            raise SchemaError("only Column and Nullable metadata apply to nested structs")

    def annotation_node(
        self, primitive: object, nullable: bool, metadata: list[object], parent_depth: int,
        *, field_level: bool = False,
    ) -> NullableNode:
        if get_origin(primitive) is list:
            self._charge_node(parent_depth + 1, count=2)
            args = get_args(primitive)
            if len(args) != 1:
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
                elif type(rule) is Column and not field_level:
                    raise SchemaError("Column mappings apply only to declared struct fields")
                elif type(rule) is not Column and not isinstance(rule, Nullable):
                    raise SchemaError("unsupported list constraint")
            if minimum is not None and maximum is not None and minimum > maximum:
                raise SchemaError("list length constraints are contradictory")
            child = self.annotation_node(*_bound_items(args[0]), parent_depth + 1)
            return ("nullable", nullable, ("list", minimum, maximum, child))
        if isinstance(primitive, type) and issubclass(primitive, self.model_fields.base):
            self._validate_struct_metadata(metadata, field_level=field_level)
            model = self.model_node(primitive, depth=parent_depth + 1)
            return ("nullable", nullable, model)
        if isinstance(primitive, type) and typing.is_typeddict(primitive):
            self._validate_struct_metadata(metadata, field_level=field_level)
            model = self.model_node(primitive, depth=parent_depth + 1)
            return ("nullable", nullable, model)
        if not field_level and any(type(rule) is Column for rule in metadata):
            raise SchemaError("Column mappings apply only to declared struct fields")
        return self._scalar_node(primitive, nullable, metadata, parent_depth)
