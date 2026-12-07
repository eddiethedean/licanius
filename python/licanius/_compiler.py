from __future__ import annotations

import inspect
import math
import struct
import sys
import types
import typing
from typing import Annotated, ClassVar, get_args, get_origin, get_type_hints

from ._scalar_compiler import BUDGET, VARIABLE, is_scalar_rule, lower_scalar_rules

from . import (
    Binary,
    Bool,
    Column,
    Dictionary,
    Eq,
    Float32,
    Float64,
    Ge,
    Gt,
    Int16,
    Int32,
    Int64,
    Int8,
    Le,
    Lt,
    ExactLength,
    MaxLength,
    Max,
    MinLength,
    MinByteLength,
    MaxByteLength,
    ExactByteLength,
    Min,
    MultipleOf,
    Ne,
    Nullable,
    Range,
    RunEndEncoded,
    SchemaError,
    UInt16,
    UInt32,
    UInt64,
    UInt8,
    Utf8,
    _native,
)


def _is_arrow_storage(item: object) -> bool:
    return type(item) is Dictionary or type(item) is RunEndEncoded


def _bound_items(annotation: object) -> tuple[object, bool, list[object]]:
    nullable = False
    metadata: list[object] = []
    while True:
        origin = get_origin(annotation)
        if origin is Annotated:
            args = get_args(annotation)
            annotation = args[0]
            metadata.extend(args[1:])
            continue
        if origin in (typing.Union, types.UnionType):
            args = get_args(annotation)
            non_null = tuple(arg for arg in args if arg is not type(None))
            if len(non_null) != 1 or len(args) != 2:
                raise SchemaError("only T | None / Optional[T] unions are supported in 0.1")
            annotation = non_null[0]
            nullable = True
            continue
        break
    for item in metadata:
        if isinstance(item, Nullable):
            nullable = True
        elif type(item) is not Column and not _is_arrow_storage(item) and not is_scalar_rule(item) and not isinstance(
            item, (Gt, Ge, Lt, Le, Range, Min, Max, Eq, Ne, MultipleOf)
        ):
            raise SchemaError(f"unsupported field metadata: {type(item).__name__}")
    return annotation, nullable, metadata


def _resolved_type_hints(model: type) -> dict[str, object]:
    """Resolve local forward references while the declaring scope is active.

    ``typing.get_type_hints`` only sees module globals and the class namespace
    by default. A model declared inside a function can refer to a sibling
    local model, so include the live caller scopes just as Python would while
    evaluating that annotation. Walk outer-to-inner so the closest scope wins.
    """
    module = sys.modules.get(getattr(model, "__module__", ""))
    globalns = vars(module) if module is not None else {}
    try:
        return get_type_hints(model, globalns=globalns, include_extras=True)
    except NameError:
        # Only consult caller locals when module and class namespaces are not
        # enough. This avoids allowing an unrelated stack local to shadow a
        # normal module-level annotation name.
        pass
    frames: list[dict[str, object]] = []
    frame = inspect.currentframe()
    try:
        frame = frame.f_back if frame is not None else None
        while frame is not None:
            if frame.f_globals.get("__name__") != __name__:
                frames.append(frame.f_locals)
            frame = frame.f_back
        localns: dict[str, object] = {}
        for namespace in reversed(frames):
            localns.update(namespace)
        localns.update(model.__dict__)
        return get_type_hints(
            model,
            globalns=globalns,
            localns=localns,
            include_extras=True,
        )
    finally:
        # Frame references keep entire caller stacks alive in CPython.
        del frame
        frames.clear()


def _arrow_storage(name: str, metadata: list[object]) -> tuple[str, str] | None:
    markers = [item for item in metadata if _is_arrow_storage(item)]
    if not markers:
        return None
    if len(markers) != 1:
        raise SchemaError(f"field {name!r} requires a single Arrow storage marker")
    marker = markers[0]
    if type(marker) is Dictionary:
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


def _compile_field(name: str, primitive: object, nullable: bool, metadata: list[object]) -> tuple[str, bool, tuple[str, bool] | None, tuple[str, bool] | None, tuple[tuple[str, str], ...]]:
    if not any(primitive is kind for kind in (UInt8, UInt16, UInt32, UInt64, Int8, Int16, Int32, Int64, Float32, Float64, Bool, *VARIABLE)):
        raise SchemaError(f"field {name!r} uses an unsupported scalar annotation")

    if primitive in VARIABLE:
        if any(isinstance(rule, (Gt, Ge, Lt, Le, Range, Min, Max, Eq, Ne, MultipleOf)) for rule in metadata):
            raise SchemaError("text and binary fields do not support numeric rules")
        return primitive.__name__, nullable, None, None, ()

    lower: tuple[object, bool] | None = None
    upper: tuple[object, bool] | None = None
    compiled_rules: dict[str, object] = {}

    def add_lower(value: object, inclusive: bool) -> None:
        nonlocal lower
        if primitive is Bool:
            raise SchemaError(f"Bool field {name!r} does not support numeric comparison bounds")
        endpoint: object = _float_endpoint(value, name, primitive) if primitive in (Float32, Float64) else _int_endpoint(value, primitive, name)
        if lower is None or endpoint > lower[0] or (endpoint == lower[0] and not inclusive):
            lower = (endpoint, inclusive)

    def add_upper(value: object, inclusive: bool) -> None:
        nonlocal upper
        if primitive is Bool:
            raise SchemaError(f"Bool field {name!r} does not support numeric comparison bounds")
        endpoint: object = _float_endpoint(value, name, primitive) if primitive in (Float32, Float64) else _int_endpoint(value, primitive, name)
        if upper is None or endpoint < upper[0] or (endpoint == upper[0] and not inclusive):
            upper = (endpoint, inclusive)

    def add_rule(kind: str, value: object) -> None:
        if primitive is Bool:
            if kind == "multiple_of" or type(value) is not bool:
                raise SchemaError(f"Bool field {name!r} supports only exact Eq(bool) and Ne(bool)")
            endpoint: object = value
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
        if isinstance(rule, Gt): add_lower(rule.value, False)
        elif isinstance(rule, Ge): add_lower(rule.value, True)
        elif isinstance(rule, Lt): add_upper(rule.value, False)
        elif isinstance(rule, Le): add_upper(rule.value, True)
        elif isinstance(rule, Range):
            add_lower(rule.lower, True)
            add_upper(rule.upper, True)
        elif isinstance(rule, Min): add_lower(rule.value, True)
        elif isinstance(rule, Max): add_upper(rule.value, True)
        elif isinstance(rule, Eq): add_rule("eq", rule.value)
        elif isinstance(rule, Ne): add_rule("ne", rule.value)
        elif isinstance(rule, MultipleOf): add_rule("multiple_of", rule.value)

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
    encode = lambda item: None if item is None else (str(item[0]), item[1])
    encoded_rules = tuple(
        (kind, str(compiled_rules[kind]).lower() if type(compiled_rules[kind]) is bool else str(compiled_rules[kind]))
        for kind in ("eq", "ne", "multiple_of")
        if kind in compiled_rules
    )
    return primitive.__name__, nullable, encode(lower), encode(upper), encoded_rules


def compile_model(
    model: type, base: type,
) -> tuple[_native.NativeSchema, tuple[str, ...], tuple[str | None, ...]]:
    if model is base:
        raise SchemaError("ValidationModel itself has no fields")
    if model.__bases__ != (base,):
        raise SchemaError("phase 0.1 permits direct ValidationModel subclasses only")
    # Python 3.14 stores annotations lazily (PEP 649), so they may not
    # appear as a literal entry in model.__dict__.  inspect.get_annotations
    # reads both the eager and deferred representations without inheriting
    # annotations from a base class.
    try:
        declared = inspect.get_annotations(model, eval_str=False)
    except (AttributeError, NameError, TypeError, SyntaxError) as error:
        raise SchemaError(f"could not inspect schema annotations: {error}") from error
    if not declared:
        raise SchemaError("a ValidationModel must declare at least one field")
    try:
        resolved = _resolved_type_hints(model)
    except (AttributeError, NameError, TypeError, SyntaxError) as error:
        raise SchemaError(f"could not resolve schema annotations: {error}") from error
    nested = False
    for annotation in resolved.values():
        primitive, _nullable, _metadata = _bound_items(annotation)
        origin = get_origin(primitive)
        if origin is list or (
            isinstance(primitive, type)
            and (base in getattr(primitive, "__mro__", ()) or typing.is_typeddict(primitive))
        ):
            nested = True
            break
    if nested:
        compiler = _NestedCompiler(base)
        tree = compiler.model_node(model, root=True, depth=1)
        aliases = tuple(None for name in declared if get_origin(resolved.get(name)) is not ClassVar)
        try:
            native = _native.NativeSchema(
                compiler.leaf_fields,
                compiler.leaf_storage,
                compiler.leaf_rules if any(compiler.leaf_rules) else None,
                tree,
            )
        except MemoryError:
            raise
        except Exception as error:
            raise SchemaError(str(error)) from error
        names = tuple(name for name, annotation in resolved.items() if get_origin(annotation) is not ClassVar)
        return native, names, aliases
    fields = []
    storage = []
    scalar_rules = []
    remaining = BUDGET
    declared_names = []
    annotation_aliases = []
    for name in declared:
        annotation = resolved.get(name)
        if annotation is None:
            raise SchemaError(f"could not resolve annotation for field {name!r}")
        if get_origin(annotation) is ClassVar:
            continue
        if name in model.__dict__:
            raise SchemaError(f"defaults are not supported for validation field {name!r}")
        primitive, nullable, metadata = _bound_items(annotation)
        alias = None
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
        fields.append((external, *_compile_field(name, primitive, nullable, metadata)))
        storage.append(_arrow_storage(name, metadata))
        rules, remaining = lower_scalar_rules(fields[-1][1], metadata, remaining)
        scalar_rules.append(rules)
        declared_names.append(name)
        annotation_aliases.append(alias)
    if not fields:
        raise SchemaError("a ValidationModel must declare at least one supported field")
    try:
        native = _native.NativeSchema(fields, storage, scalar_rules if any(scalar_rules) else None)
    except MemoryError:
        raise
    except Exception as error:
        raise SchemaError(str(error)) from error
    external_names = [item[0] for item in fields]
    if len(set(external_names)) != len(external_names):
        raise SchemaError("Column mappings must be unique within a model")
    return native, tuple(declared_names), tuple(annotation_aliases)


class _NestedCompiler:
    """Compile supported nested annotations before a source is inspected."""

    MAX_DEPTH = 16
    MAX_NODES = 4096

    def __init__(self, base: type):
        self.base = base
        self.nodes = 0
        self.active: set[int] = set()
        self.memo: dict[int, tuple[object, ...]] = {}
        self.leaf_fields: list[tuple[object, ...]] = []
        self.leaf_storage: list[None] = []
        self.leaf_rules: list[object | None] = []
        self.remaining = BUDGET

    def _charge_node(self, depth: int) -> None:
        self.nodes += 1
        if self.nodes > self.MAX_NODES:
            raise SchemaError(f"nested schema exceeds the {self.MAX_NODES}-node limit")
        if depth > self.MAX_DEPTH:
            raise SchemaError(f"nested schema exceeds the {self.MAX_DEPTH}-level depth limit")

    @staticmethod
    def _annotations(model: type) -> tuple[dict[str, object], dict[str, object], set[str], bool]:
        is_typed_dict = typing.is_typeddict(model)
        try:
            declared = inspect.get_annotations(model, eval_str=False)
            resolved = _resolved_type_hints(model)
        except (AttributeError, NameError, TypeError, SyntaxError) as error:
            raise SchemaError(f"could not resolve nested schema annotations: {error}") from error
        if is_typed_dict:
            inherited: dict[str, object] = {}
            for parent in reversed(model.__mro__):
                if typing.is_typeddict(parent):
                    inherited.update(inspect.get_annotations(parent, eval_str=False))
            declared = inherited
            required = set(getattr(model, "__required_keys__", ()))
            all_keys = set(resolved)
            if required != all_keys:
                raise SchemaError("TypedDict fields must all be required")
        else:
            required = set(resolved)
        return declared, resolved, required, is_typed_dict

    def model_node(self, model: type, *, root: bool = False, depth: int = 1) -> tuple[object, ...]:
        identity = id(model)
        if identity in self.active:
            raise SchemaError("recursive nested schema declarations are not supported")
        if identity in self.memo and not root:
            return self.memo[identity]
        self._charge_node(depth)
        declared, resolved, required, is_typed_dict = self._annotations(model)
        if not declared:
            raise SchemaError("nested models must declare at least one field")
        if not is_typed_dict and model.__dict__.get("__orig_bases__"):
            # Generic models remain outside this phase, even when their
            # parameters happen to be concrete at one use site.
            if any(get_origin(parent) is not None for parent in model.__dict__["__orig_bases__"]):
                raise SchemaError("generic nested models are not supported")
        if not is_typed_dict and not root and model.__bases__ != (self.base,):
            raise SchemaError("nested ValidationModel declarations must directly inherit ValidationModel")
        self.active.add(identity)
        output: list[tuple[object, ...]] = []
        external_seen: set[str] = set()
        try:
            for name, raw_annotation in declared.items():
                annotation = resolved.get(name)
                if annotation is None:
                    raise SchemaError(f"could not resolve nested annotation for {name!r}")
                if get_origin(annotation) is ClassVar:
                    continue
                if name not in required:
                    raise SchemaError("TypedDict fields must all be required")
                if not is_typed_dict and name in model.__dict__:
                    raise SchemaError(f"defaults are not supported for nested field {name!r}")
                external, child = self.field_node(name, annotation, depth=depth, typed_dict=is_typed_dict)
                if external in external_seen:
                    raise SchemaError(f"duplicate nested field name: {external!r}")
                external_seen.add(external)
                output.append((external, child))
        finally:
            self.active.remove(identity)
        if not output:
            raise SchemaError("nested models must declare at least one supported field")
        result = ("struct", tuple(output))
        self.memo[identity] = result
        # The root descriptor carries nullable=False because the public row
        # API itself requires a record. Nested uses wrap this node at the use site.
        return result

    def field_node(self, name: str, annotation: object, *, depth: int, typed_dict: bool) -> tuple[str, tuple[object, ...]]:
        primitive, nullable, metadata = _bound_items(annotation)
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
        if typed_dict and external != name:
            raise SchemaError("Column aliases are not supported for TypedDict keys")
        origin = get_origin(primitive)
        if origin is list:
            return external, self.annotation_node(annotation, depth, field_level=True)
        if primitive in (self.base,):
            raise SchemaError("ValidationModel itself has no fields")
        if isinstance(primitive, type) and (primitive is self.base or self.base in getattr(primitive, "__mro__", ())):
            return external, self.annotation_node(annotation, depth, field_level=True)
        if isinstance(primitive, type) and typing.is_typeddict(primitive):
            return external, self.annotation_node(annotation, depth, field_level=True)
        self._charge_node(depth)
        if any(_is_arrow_storage(item) for item in metadata):
            raise SchemaError("nested Arrow scalar storage must be unencoded")
        alias = None
        for python_type, descriptor in _PYTHON_TYPE_ALIASES:
            if primitive is python_type:
                primitive = descriptor
                alias = python_type.__name__
                break
        leaf_index = len(self.leaf_fields)
        leaf_name = f"__licanius_leaf_{leaf_index}"
        declaration = (leaf_name, *_compile_field(name, primitive, False, metadata))
        self.leaf_fields.append(declaration)
        self.leaf_storage.append(None)
        rules, self.remaining = lower_scalar_rules(primitive, metadata, self.remaining)
        self.leaf_rules.append(rules)
        return external, ("nullable", nullable, ("scalar", leaf_index))

    @staticmethod
    def _validate_struct_metadata(metadata: list[object], *, field_level: bool) -> None:
        for rule in metadata:
            if (field_level and type(rule) is Column) or isinstance(rule, Nullable):
                continue
            raise SchemaError("only Column and Nullable metadata apply to nested structs")

    def annotation_node(
        self, annotation: object, parent_depth: int, *, field_level: bool = False
    ) -> tuple[object, ...]:
        primitive, nullable, metadata = _bound_items(annotation)
        if get_origin(primitive) is list:
            self._charge_node(parent_depth + 1)
            args = get_args(primitive)
            if len(args) != 1:
                raise SchemaError("nested lists require exactly one item annotation")
            minimum = maximum = None
            for rule in metadata:
                if type(rule) in (MinLength, MaxLength, ExactLength):
                    continue
                elif type(rule) in (MinByteLength, MaxByteLength, ExactByteLength):
                    raise SchemaError("byte-length constraints do not apply to lists")
                elif type(rule) is Column and not field_level:
                    raise SchemaError("Column mappings apply only to declared struct fields")
                elif type(rule) is not Column and not isinstance(rule, Nullable):
                    raise SchemaError("unsupported list constraint")
            for rule in metadata:
                if type(rule) in (MinLength, MaxLength, ExactLength):
                    if type(rule.value) is not int or rule.value < 0 or rule.value > (1 << 63) - 1:
                        raise SchemaError("list length constraints require a nonnegative Int64")
                    if type(rule) is MinLength:
                        minimum = rule.value if minimum is None else max(minimum, rule.value)
                    elif type(rule) is MaxLength:
                        maximum = rule.value if maximum is None else min(maximum, rule.value)
                    else:
                        minimum = rule.value if minimum is None else max(minimum, rule.value)
                        maximum = rule.value if maximum is None else min(maximum, rule.value)
            if minimum is not None and maximum is not None and minimum > maximum:
                raise SchemaError("list length constraints are contradictory")
            node = ("list", minimum, maximum, self.annotation_node(args[0], parent_depth + 1))
            return ("nullable", nullable, node)
        if isinstance(primitive, type) and self.base in getattr(primitive, "__mro__", ()):
            self._validate_struct_metadata(metadata, field_level=field_level)
            model = self.model_node(primitive, depth=parent_depth + 1)
            return ("nullable", nullable, model)
        if isinstance(primitive, type) and typing.is_typeddict(primitive):
            self._validate_struct_metadata(metadata, field_level=field_level)
            model = self.model_node(primitive, depth=parent_depth + 1)
            return ("nullable", nullable, model)
        if not field_level and any(type(rule) is Column for rule in metadata):
            raise SchemaError("Column mappings apply only to declared struct fields")
        self._charge_node(parent_depth)
        if any(_is_arrow_storage(item) for item in metadata):
            raise SchemaError("nested Arrow scalar storage must be unencoded")
        for python_type, descriptor in _PYTHON_TYPE_ALIASES:
            if primitive is python_type:
                primitive = descriptor
                break
        leaf_index = len(self.leaf_fields)
        leaf_name = f"__licanius_leaf_{leaf_index}"
        self.leaf_fields.append((leaf_name, *_compile_field(leaf_name, primitive, False, metadata)))
        self.leaf_storage.append(None)
        rules, self.remaining = lower_scalar_rules(primitive, metadata, self.remaining)
        self.leaf_rules.append(rules)
        return ("nullable", nullable, ("scalar", leaf_index))
