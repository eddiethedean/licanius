"""Resolve validation models into ordered fields, aliases and projection policies."""

from __future__ import annotations

import threading
import types
import typing
from dataclasses import dataclass
from typing import Annotated, ClassVar, Literal, get_args, get_origin

from ._errors import SchemaError
from ._field import Alias, Field, _Exclude, _Extend
from ._types import List, lower_metadata

ExtraPolicy = Literal["forbid", "ignore"]


@dataclass(frozen=True, slots=True)
class FieldDef:
    """One declared field before wire lowering."""

    annotation: object  # Annotated[...] without the alias
    alias: Alias | None
    format: object
    format_set: bool
    family: str | None


@dataclass(frozen=True, slots=True)
class ResolvedField:
    name: str
    active: bool
    definition: FieldDef
    if_present: ExtraPolicy | None  # only for excluded fields


@dataclass(frozen=True, slots=True)
class ResolvedModel:
    model: type
    fields: tuple[ResolvedField, ...]
    extra: ExtraPolicy

    @property
    def active(self) -> tuple[ResolvedField, ...]:
        return tuple(field for field in self.fields if field.active)


def _is_class_variable(annotation: object) -> bool:
    if get_origin(annotation) is Annotated:
        annotation = get_args(annotation)[0]
    return annotation is ClassVar or get_origin(annotation) is ClassVar


def _split_annotation(name: str, annotation: object) -> tuple[object, Alias | None]:
    """Remove the field-level alias from the outer Annotated layer."""
    if get_origin(annotation) is not Annotated:
        _reject_nested_alias(name, annotation)
        return annotation, None
    args = get_args(annotation)
    aliases = [item for item in args[1:] if isinstance(item, Alias)]
    if len(aliases) > 1:
        raise SchemaError(f"field {name!r} declares more than one alias")
    rest = tuple(lower_metadata(item) for item in args[1:] if not isinstance(item, Alias))
    _reject_nested_alias(name, args[0])
    stripped = Annotated[(args[0], *rest)] if rest else args[0]
    return stripped, aliases[0] if aliases else None


def _reject_nested_alias(name: str, annotation: object) -> None:
    origin = get_origin(annotation)
    if origin is Annotated:
        args = get_args(annotation)
        if any(isinstance(item, Alias) for item in args[1:]):
            raise SchemaError(f"put the alias for {name!r} on the field's outer Annotated")
        _reject_nested_alias(name, args[0])
    elif origin in (typing.Union, types.UnionType, list):
        for arg in get_args(annotation):
            _reject_nested_alias(name, arg)


def _family_of(annotation: object, *, inherited: str | None = None) -> str | None:
    families = {inherited} if inherited is not None else set()

    seen: set[int] = set()

    def visit(item: object) -> None:
        if id(item) in seen:
            return
        seen.add(id(item))
        family = getattr(item, "_family", None)
        if isinstance(family, str):
            families.add(family)
        origin = get_origin(item)
        if origin is not None:
            for arg in get_args(item):
                visit(arg)
        elif isinstance(item, List):
            visit(item.item)

    visit(annotation)
    if len(families) > 1:
        raise SchemaError("a field mixes declarations from different adapter families")
    return next(iter(families), None)


def _from_declaration(name: str, value: Field) -> FieldDef:
    parts = value._declaration_parts()
    if parts.alias is not None:
        parts.alias._check(name)
    annotation = value._annotation()
    family = _family_of(annotation, inherited=_family_of(value))
    return FieldDef(annotation, parts.alias, parts.format, parts.format_set, family)


def _from_annotation(name: str, annotation: object) -> FieldDef:
    stripped, alias = _split_annotation(name, annotation)
    if alias is not None:
        alias._check(name)
    return FieldDef(stripped, alias, None, False, _family_of(annotation))


def _append_rules(name: str, definition: FieldDef, rules: tuple[object, ...]) -> FieldDef:
    if not rules:
        return definition
    for rule in rules:
        if isinstance(rule, (Alias, Field, _Extend, _Exclude)):
            raise SchemaError(f"extend() for {name!r} accepts constraints only")
    annotation = Annotated[(definition.annotation, *(lower_metadata(rule) for rule in rules))]  # type: ignore[name-defined]
    family = _family_of(Annotated[(definition.annotation, *rules)], inherited=definition.family)
    return FieldDef(annotation, definition.alias, definition.format, definition.format_set, family)


@dataclass(frozen=True, slots=True)
class _Entry:
    kind: Literal["fresh", "extend", "exclude", "classvar"]
    definition: FieldDef | None = None
    rules: tuple[object, ...] = ()
    from_: type | None = None
    if_present: ExtraPolicy | None = None


def _project_entry(value: _Extend | _Exclude) -> _Entry:
    if isinstance(value, _Extend):
        return _Entry("extend", rules=value.rules, from_=value.from_)
    return _Entry("exclude", if_present=value.if_present)


class ModelResolver:
    """Resolve one model hierarchy at a time, caching per-class declarations."""

    def __init__(self, base: type):
        self.base = base
        self._own: dict[int, tuple[dict[str, _Entry], list[str]]] = {}
        self._effective: dict[tuple[int, str], tuple[str, FieldDef | None, ExtraPolicy | None]] = {}
        self._resolved: dict[int, ResolvedModel] = {}
        self._annotated: dict[int, frozenset[str]] = {}

    # -- own declarations ----------------------------------------------------

    def own(self, owner: type) -> tuple[dict[str, _Entry], list[str]]:
        cached = self._own.get(id(owner))
        if cached is not None:
            return cached
        from ._compiler import _own_model_annotations

        namespace = vars(owner)
        if owner is typing.Generic or namespace.get("__type_params__") or any(
            get_origin(parent) is not None for parent in namespace.get("__orig_bases__", ())
        ):
            raise SchemaError("generic ValidationModel declarations are not supported")
        annotations = _own_model_annotations(owner)
        entries: dict[str, _Entry] = {}
        annotated: list[str] = []
        assigned: list[str] = []
        for name, annotation in annotations.items():
            if name.startswith("__"):
                continue
            value = namespace.get(name, _MISSING)
            if _is_class_variable(annotation):
                entries[name] = _Entry("classvar")
                continue
            if annotation is Field:
                if isinstance(value, Field):
                    entries[name] = _Entry("fresh", _from_declaration(name, value))
                elif isinstance(value, (_Extend, _Exclude)):
                    entries[name] = _project_entry(value)
                else:
                    raise SchemaError(f"field {name!r} is annotated with lc.Field but has no declaration")
                annotated.append(name)
                continue
            if value is not _MISSING:
                if isinstance(value, (Field, _Extend, _Exclude)):
                    raise SchemaError(
                        f"field {name!r} has both a type annotation and a declaration; annotate it with lc.Field"
                    )
                raise SchemaError(f"defaults are not supported for validation field {name!r}")
            entries[name] = _Entry("fresh", _from_annotation(name, annotation))
            annotated.append(name)
        for name, value in namespace.items():
            if name in entries or name.startswith("__"):
                continue
            if isinstance(value, Field):
                entries[name] = _Entry("fresh", _from_declaration(name, value))
                assigned.append(name)
            elif isinstance(value, (_Extend, _Exclude)):
                entries[name] = _project_entry(value)
                assigned.append(name)
            elif isinstance(value, type) and issubclass(value, Field):
                raise SchemaError(f"call the declaration for {name!r}, for example {value.__name__}()")
        for name, projection in namespace.get("__licanius_project__", ()):
            if name in entries or name in namespace:
                raise SchemaError(f"duplicate declaration for projected field {_shown(name)}")
            entries[name] = _project_entry(projection)
            assigned.append(name)
        order = annotated + assigned
        self._annotated[id(owner)] = frozenset(annotated)
        self._own[id(owner)] = entries, order
        return entries, order

    # -- inheritance -----------------------------------------------------------

    def _model_bases(self, mro: tuple[type, ...]) -> list[type]:
        return [cls for cls in mro if isinstance(cls, type) and issubclass(cls, self.base) and cls is not self.base
                and "__licanius_family_base__" not in vars(cls)]

    def effective(self, owner: type, name: str) -> tuple[str, FieldDef | None, ExtraPolicy | None]:
        """Resolve ``name`` as seen by ``owner``: active, excluded, masked or missing."""
        key = (id(owner), name)
        cached = self._effective.get(key)
        if cached is not None:
            return cached
        result: tuple[str, FieldDef | None, ExtraPolicy | None] = ("missing", None, None)
        for cls in self._model_bases(owner.__mro__):
            entries, _ = self.own(cls)
            entry = entries.get(name)
            if entry is None:
                continue
            if entry.kind == "fresh":
                result = ("active", entry.definition, None)
            elif entry.kind == "classvar":
                result = ("masked", None, None)
            elif entry.kind == "exclude":
                parent = self._parent(cls, name)
                if parent[0] not in ("active", "excluded"):
                    raise SchemaError(f"exclude() for {name!r} requires an inherited field")
                result = ("excluded", parent[1], entry.if_present)
            else:
                if entry.from_ is None:
                    parent = self._parent(cls, name)
                    if parent[0] == "excluded":
                        raise SchemaError(
                            f"field {name!r} is excluded; restore it with extend(from_=Ancestor)"
                        )
                else:
                    ancestor = entry.from_
                    if (
                        not isinstance(ancestor, type)
                        or not any(base is ancestor for base in cls.__mro__[1:])
                        or not issubclass(ancestor, self.base)
                    ):
                        raise SchemaError(f"extend(from_=...) for {name!r} must name a model ancestor")
                    parent = self.effective(ancestor, name)
                    if parent[0] == "excluded":
                        raise SchemaError(f"the selected ancestor excludes {name!r}")
                if parent[0] != "active" or parent[1] is None:
                    raise SchemaError(f"extend() for {name!r} requires an active inherited field")
                result = ("active", _append_rules(name, parent[1], entry.rules), None)
            break
        self._effective[key] = result
        return result

    def _parent(self, cls: type, name: str) -> tuple[str, FieldDef | None, ExtraPolicy | None]:
        for parent in self._model_bases(cls.__mro__[1:]):
            entries, _ = self.own(parent)
            if name in entries:
                return self.effective(parent, name)
        return ("missing", None, None)

    def extra(self, owner: type) -> ExtraPolicy:
        own = vars(owner).get("__licanius_extra__")
        if own is not None:
            return typing.cast(ExtraPolicy, own)
        policies: set[ExtraPolicy] = {
            self.extra(parent) for parent in owner.__bases__
            if isinstance(parent, type) and issubclass(parent, self.base) and parent is not self.base
        }
        if len(policies) > 1:
            raise SchemaError(f"{owner.__name__} inherits conflicting extra policies; set extra= explicitly")
        return next(iter(policies)) if policies else "forbid"

    def resolve(self, model: type) -> ResolvedModel:
        cached = self._resolved.get(id(model))
        if cached is not None:
            return cached
        if model is self.base:
            raise SchemaError("ValidationModel itself has no fields")
        for parent in model.__bases__:
            if parent is not object and not (isinstance(parent, type) and issubclass(parent, self.base)):
                raise SchemaError("ValidationModel bases must themselves derive from ValidationModel")
        order: list[str] = []
        known: set[str] = set()
        for cls in reversed(self._model_bases(model.__mro__)):
            entries, own_order = self.own(cls)
            new_names = [name for name in own_order if name not in known and entries[name].kind != "classvar"]
            new_fields = [name for name in new_names if entries[name].kind == "fresh"]
            # Interleaving new annotated fields and bare assignments is ambiguous.
            annotations = self._annotated[id(cls)]
            if any(name in annotations for name in new_fields) and any(name not in annotations for name in new_fields):
                raise SchemaError(
                    f"{cls.__name__} mixes annotated fields with unannotated declarations; "
                    "annotate each new declaration with lc.Field"
                )
            for name in new_names:
                if entries[name].kind in ("extend", "exclude"):
                    raise SchemaError(f"{cls.__name__}.{name} extends or excludes an unknown field")
                order.append(name)
                known.add(name)
            self._check_shadowing(cls, known)
        fields: list[ResolvedField] = []
        for name in order:
            state, definition, if_present = self.effective(model, name)
            if state in ("missing", "masked") or definition is None:
                continue
            fields.append(ResolvedField(name, state == "active", definition, if_present))
        if not any(field.active for field in fields):
            raise SchemaError("a ValidationModel must declare at least one supported field")
        resolved = ResolvedModel(model, tuple(fields), self.extra(model))
        _check_reserved_names(resolved)
        self._resolved[id(model)] = resolved
        return resolved

    def _check_shadowing(self, cls: type, known: set[str]) -> None:
        entries, _ = self.own(cls)
        for name in vars(cls):
            if name in known and name not in entries and not name.startswith("__"):
                raise SchemaError(f"unannotated shadowing of inherited validation field {name!r}")


def _check_reserved_names(model: ResolvedModel) -> None:
    owners: dict[str, str] = {}
    for field in model.fields:
        alias = field.definition.alias
        spellings = [field.name]
        if alias is not None:
            spellings.extend((alias.name, *alias.accept))
        for spelling in dict.fromkeys(spellings):
            previous = owners.setdefault(spelling, field.name)
            if previous != field.name:
                raise SchemaError(
                    f"{_shown(model.model.__name__)}: spelling {_shown(spelling)} is reserved by both "
                    f"{_shown(previous)} and {_shown(field.name)}"
                )


def _shown(name: str) -> str:
    """Quote a name for a schema error, bounded to 256 UTF-8 bytes."""
    encoded = name.encode("utf-8", errors="replace")
    if len(encoded) <= 256:
        return repr(name)
    return repr(encoded[:253].decode("utf-8", errors="ignore") + "…")


_MISSING = object()

_LOCK = threading.RLock()
