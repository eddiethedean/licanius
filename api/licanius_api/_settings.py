"""Frozen, validated settings dataclasses for readers."""

from __future__ import annotations

import dataclasses
import enum
import inspect
import math
import re
import sys
import threading
import types
import typing
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Annotated, Any, ClassVar, Protocol, TypeVar, dataclass_transform, get_args, get_origin, overload

from ._adapter_protocol import AdapterName, FieldDeclaration
from ._canonical import JsonFormat
from ._errors import InvalidOptionError, SchemaError
from ._field import Alias, Field, _Exclude, _Extend
from ._types import LargeUtf8, Utf8, Utf8View

_F = TypeVar("_F", bound=Callable[..., None])
_CHECK_MARK = "__licanius_settings_check__"
_VALIDATED = "_licanius_settings_validated"
_SCALARS = (bool, int, float, str, bytes)
_PLAN_LOCK = threading.RLock()
_SURROGATE = re.compile(r"[\ud800-\udfff]")


def settings_check(function: _F) -> _F:
    """Mark a method as a settings check. It takes only ``self`` and raises ``ValueError``."""
    if not callable(function):
        raise TypeError("settings_check decorates a method")
    setattr(function, _CHECK_MARK, True)
    return function


class _Option:
    """Private metadata for a built-in option with its own checks and snapshot."""

    __slots__ = ("check",)

    def __init__(self, check: Callable[[str, object], object]):
        self.check = check


class _FieldPlan(typing.NamedTuple):
    name: str
    kind: type | None  # exact scalar type, or None for a built-in option
    optional: bool
    rules: tuple[object, ...]
    option: _Option | None


class _NativeSettingsPlan(Protocol):
    def check(self, values: tuple[object, ...], /) -> tuple[int, str] | None: ...


class _ClassPlan(typing.NamedTuple):
    fields: tuple[_FieldPlan, ...]
    checks: tuple[Callable[[Any], object], ...]
    native: tuple[_NativeSettingsPlan, tuple[str, ...]] | None


def _unwrap(name: str, annotation: object) -> tuple[type | None, bool, tuple[object, ...], _Option | None]:
    rules: list[object] = []
    option: _Option | None = None
    optional = False
    while True:
        origin = get_origin(annotation)
        if origin is Annotated:
            args = get_args(annotation)
            annotation = args[0]
            for item in args[1:]:
                if isinstance(item, _Option):
                    option = item
                else:
                    rules.append(item)
            continue
        if origin in (typing.Union, types.UnionType):
            if option is not None:
                break  # Custom option checkers own the value domain.
            args = get_args(annotation)
            others = [arg for arg in args if arg is not type(None)]
            if len(others) != 1 or len(args) != 2:
                raise TypeError(f"settings field {name!r} supports only T | None unions")
            optional = True
            annotation = others[0]
            continue
        break
    if option is not None:
        return None, optional, tuple(rules), option
    if annotation not in _SCALARS:
        raise TypeError(
            f"settings field {name!r} must be bool, int, float, str, bytes or an optional of these"
        )
    return typing.cast(type, annotation), optional, tuple(rules), None


def _is_licanius_rule(item: object) -> bool:
    origin = get_origin(item)
    if origin in (Annotated, typing.Union, types.UnionType):
        return any(_is_licanius_rule(part) for part in get_args(item))
    declaration = origin if isinstance(origin, type) else item if isinstance(item, type) else type(item)
    return any(
        isinstance(base.__module__, str) and base.__module__.startswith("licanius_api.")
        for base in declaration.__mro__
    )


def _check_rule_support(owner: str, plan: _FieldPlan) -> None:
    from ._types import (
        Contains, Email, EndsWith, Eq, ExactByteLength, ExactLength, Ge, Gt, Le, Lt, Max,
        MaxByteLength, MaxLength, Min, MinByteLength, MinLength, MultipleOf, Ne, NotBlank,
        OneOf, Range, StartsWith, Url, Uuid,
    )

    numeric = (Gt, Ge, Lt, Le, Min, Max, Range, Eq, Ne, MultipleOf, OneOf)
    supported: dict[type, tuple[type, ...]] = {
        int: numeric, float: numeric, bool: (Eq, Ne, OneOf),
        str: (MinLength, MaxLength, ExactLength, MinByteLength, MaxByteLength, ExactByteLength,
              NotBlank, StartsWith, EndsWith, Contains, OneOf, Email, Url, Uuid),
        bytes: (MinLength, MaxLength, ExactLength, OneOf),
    }
    for rule in plan.rules:
        if not _is_licanius_rule(rule):
            continue  # Preserve unrelated annotation metadata.
        if isinstance(rule, (Field, Alias, _Extend, _Exclude)):
            raise TypeError(f"{owner}.{plan.name}: model declarations do not apply to settings")
        if plan.kind is None:
            raise TypeError(f"{owner}.{plan.name}: constraints are not supported on built-in settings options")
        if type(rule) not in supported[plan.kind]:
            raise TypeError(f"{owner}.{plan.name}: {type(rule).__name__} is not supported on {plan.kind.__name__} settings")


def _native_checker(
    cls: type, plans: list[_FieldPlan],
) -> tuple[_NativeSettingsPlan, tuple[str, ...]] | None:
    if not plans:
        return None
    from ._compiler import _PYTHON_TYPE_ALIASES, _compile_field
    from ._providers import prepare_settings
    from ._scalar_compiler import BUDGET, _ScalarRules, lower_scalar_rules

    fields: list[FieldDeclaration] = []
    scalar_rules: list[_ScalarRules | None] = []
    domains = dict(_PYTHON_TYPE_ALIASES)
    remaining = BUDGET
    try:
        for index, plan in enumerate(plans):
            metadata = [rule for rule in plan.rules if _is_licanius_rule(rule)]
            assert plan.kind is not None
            field = _compile_field(plan.name, domains[plan.kind], plan.optional, metadata)
            fields.append((f"setting_{index}", *field))
            rules, remaining = lower_scalar_rules(field[0], metadata, remaining)
            scalar_rules.append(rules)
        adapter: AdapterName | None = (
            "columns" if issubclass(cls, ColumnsSettings) else
            "records" if issubclass(cls, RecordsSettings) else
            "json" if issubclass(cls, JsonSettings) else
            "arrow" if issubclass(cls, ArrowSettings) else None
        )
        checker = prepare_settings(adapter, fields, scalar_rules)
    except (SchemaError, ValueError) as error:
        raise TypeError(f"{cls.__name__}: unsupported settings constraint: {error}") from error
    return checker, tuple(plan.name for plan in plans)


def _prepare(cls: type) -> _ClassPlan:
    plan = cls.__dict__.get("__licanius_settings_plan__")
    if plan is not None:
        return typing.cast(_ClassPlan, plan)
    with _PLAN_LOCK:
        plan = cls.__dict__.get("__licanius_settings_plan__")
        if plan is not None:
            return typing.cast(_ClassPlan, plan)
        try:
            hints = typing.get_type_hints(cls, include_extras=True)
        except Exception as error:
            raise TypeError(f"could not resolve settings annotations for {cls.__name__}: {error}") from error
        plans: list[_FieldPlan] = []
        for item in dataclasses.fields(cls):
            annotation = hints.get(item.name)
            if annotation is None or get_origin(annotation) is ClassVar:
                continue
            kind, optional, rules, option = _unwrap(item.name, annotation)
            field_plan = _FieldPlan(item.name, kind, optional, rules, option)
            _check_rule_support(cls.__name__, field_plan)
            plans.append(field_plan)
        effective = {plan.name: plan for plan in plans}
        inherited_options: dict[str, _FieldPlan] = {}
        declared_rules: list[_FieldPlan] = []
        checks: list[Callable[[Any], object]] = []
        seen: set[int] = set()
        for owner in reversed(cls.__mro__):
            local_annotations = inspect.get_annotations(owner)
            declared_names = hints.keys() & local_annotations.keys()
            if declared_names:
                try:
                    local_hints = hints if owner is cls else typing.get_type_hints(owner, include_extras=True)
                except Exception as error:
                    raise TypeError(f"could not resolve settings annotations for {owner.__name__}") from error
                for name in local_annotations:
                    if name not in declared_names or get_origin(local_hints[name]) is ClassVar:
                        continue
                    if name not in effective:
                        # A ClassVar or InitVar may hide an inherited dataclass field.
                        if isinstance(local_hints[name], dataclasses.InitVar):
                            continue
                        try:
                            _, _, rules, option = _unwrap(name, local_hints[name])
                        except TypeError:
                            continue
                        if option is not None or any(_is_licanius_rule(rule) for rule in rules):
                            raise TypeError(f"{cls.__name__}.{name} hides an inherited settings check")
                        continue
                    kind, optional, rules, option = _unwrap(name, local_hints[name])
                    declaration = _FieldPlan(name, kind, optional, rules, option)
                    if option is not None:
                        inherited_options[name] = declaration
                    elif any(_is_licanius_rule(rule) for rule in rules):
                        _check_rule_support(owner.__name__, declaration)
                        if kind is not effective[name].kind:
                            raise TypeError(f"{cls.__name__}.{name} changes the type of an inherited constraint")
                        declared_rules.append(declaration)
            for value in vars(owner).values():
                function = value.__func__ if isinstance(value, (staticmethod, classmethod)) else value
                if callable(function) and getattr(function, _CHECK_MARK, False) and id(function) not in seen:
                    seen.add(id(function))
                    checks.append(function)
        for name, inherited in inherited_options.items():
            current = effective[name]
            if inherited.option is not current.option:
                plans.append(inherited)
        native = _native_checker(cls, declared_rules)
        plan = _ClassPlan(tuple(plans), tuple(checks), native)
        type.__setattr__(cls, "__licanius_settings_plan__", plan)
        return plan


def _check_scalar(owner: str, plan: _FieldPlan, value: object) -> None:
    if value is None:
        if not plan.optional:
            raise InvalidOptionError(f"{owner}.{plan.name} must not be None")
        return
    if type(value) is not plan.kind:
        raise InvalidOptionError(f"{owner}.{plan.name} must be an exact {plan.kind.__name__}")  # type: ignore[union-attr]
    if type(value) is int and not -(1 << 63) <= value < (1 << 63):
        raise InvalidOptionError(f"{owner}.{plan.name} fails out_of_range")
    if type(value) is float and not math.isfinite(value):
        raise InvalidOptionError(f"{owner}.{plan.name} fails non_finite")
    if type(value) is str and _SURROGATE.search(value) is not None:
        raise InvalidOptionError(f"{owner}.{plan.name} fails invalid_unicode")


@dataclass_transform(kw_only_default=True, frozen_default=True, field_specifiers=(dataclasses.field,))
class BaseSettings:
    """Base for immutable reader settings.

    Each subclass becomes a frozen, keyword-only dataclass. Construction and
    ``dataclasses.replace()`` check annotations, constraints and
    ``@settings_check`` methods once.
    """

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        namespace = vars(cls)
        hooks = ("__init__", "__post_init__")
        for reserved in hooks:
            if reserved in namespace:
                raise TypeError(f"{cls.__name__} cannot define {reserved}; settings own their constructor")
        if inspect.getattr_static(cls, "__post_init__") is not BaseSettings.__post_init__:
            raise TypeError(f"{cls.__name__} cannot inherit a custom __post_init__; settings own their constructor")
        if "__slots__" in namespace:
            raise TypeError("settings classes keep standard dataclass storage")
        annotations = cls.__dict__.get("__annotations__", {}) if sys.version_info < (3, 14) else (
            __import__("annotationlib").get_annotations(cls)
        )
        for reserved in hooks:
            if reserved in annotations:
                raise TypeError(f"{cls.__name__} cannot declare {reserved} as a settings field")
        for name, value in namespace.items():
            if isinstance(value, (Field, _Extend, _Exclude)) or (isinstance(value, type) and issubclass(value, Field)):
                raise TypeError(
                    f"{cls.__name__}.{name}: use Annotated[int, lc.Gt(0)] = default instead of a model declaration"
                )
        for name, annotation in annotations.items():
            if annotation is Field or annotation == "lc.Field":
                raise TypeError(f"{cls.__name__}.{name}: lc.Field applies to validation models, not settings")
        dataclasses.dataclass(cls, frozen=True, kw_only=True)
        if dataclasses.is_dataclass(cls) and any(field.name in hooks for field in dataclasses.fields(cls)):
            raise TypeError(f"{cls.__name__} cannot inherit constructor hooks as settings fields")
        parameters = iter(inspect.signature(cls.__init__).parameters.values())
        next(parameters)  # Instance parameter.
        if any(parameter.kind is not inspect.Parameter.KEYWORD_ONLY for parameter in parameters):
            raise TypeError(f"{cls.__name__} settings require keyword-only fields")

    @typing.final
    def __post_init__(self) -> None:
        cls = type(self)
        if "__licanius_settings_plan__" not in cls.__dict__ and not dataclasses.is_dataclass(cls):
            raise TypeError("settings must be created through their dataclass constructor")
        plan = _prepare(cls)
        owner = settings_name(cls)
        for field_plan in plan.fields:
            value = getattr(self, field_plan.name)
            if field_plan.option is not None:
                if value is None and field_plan.optional:
                    continue
                object.__setattr__(self, field_plan.name, field_plan.option.check(field_plan.name, value))
            else:
                _check_scalar(owner, field_plan, value)
        if plan.native is not None:
            checker, names = plan.native
            failure = checker.check(tuple(getattr(self, name) for name in names))
            if failure is not None:
                index, code = failure
                raise InvalidOptionError(f"{owner}.{names[index]} fails {code}")
        for check in plan.checks:
            try:
                result = check(self)
            except ValueError as error:
                raise InvalidOptionError(f"{owner}: settings check {check.__name__} failed") from error
            if result is not None:
                raise TypeError(f"settings check {check.__name__} must return None")
        object.__setattr__(self, _VALIDATED, True)


def require_validated(value: object, expected: type) -> None:
    """Check a settings value before a reader binds it."""
    if value is None or not isinstance(value, expected):
        raise InvalidOptionError(f"reader settings must be a {settings_name(expected)} instance")
    if not getattr(value, _VALIDATED, False):
        raise InvalidOptionError("reader settings bypassed construction validation")


# ---------------------------------------------------------------------------
# Built-in option checks


def check_size(name: str, value: object) -> object:
    if type(value) is not int or not 0 <= value <= sys.maxsize:
        raise InvalidOptionError(f"{name} must be an exact int between 0 and {sys.maxsize} or None")
    return value


def check_workers(name: str, value: object) -> object:
    if type(value) is not int or not 1 <= value <= 64:
        raise InvalidOptionError("workers must be an exact int between 1 and 64")
    return value


def check_bool(name: str, value: object) -> object:
    if type(value) is not bool:
        raise InvalidOptionError(f"{name} must be an exact bool")
    return value


def _path_key(name: str, key: object) -> tuple[str, ...]:
    if type(key) is str and key:
        return (key,)
    if type(key) is tuple and key and all(type(part) is str and part for part in key):
        return key
    raise InvalidOptionError(f"{name} keys must be Python field names or tuples of names")


def check_formats(name: str, value: object) -> object:
    if not isinstance(value, Mapping):
        raise InvalidOptionError(f"{name} must be a mapping of field paths to formats or None")
    snapshot: dict[tuple[str, ...], object] = {}
    for key, fmt in dict(value).items():
        path = _path_key(name, key)
        if path in snapshot:
            raise InvalidOptionError(f"{name} names {path!r} twice")
        if fmt is not None and type(fmt) is not JsonFormat:
            raise InvalidOptionError(f"{name}[{'.'.join(path)!r}] is not a supported format")
        snapshot[path] = fmt
    return types.MappingProxyType(snapshot)


def check_text_sources(name: str, value: object) -> object:
    if (type(value) is not dict and not isinstance(value, Mapping)) or not value:
        raise InvalidOptionError("text_sources must be a nonempty mapping of Python field names")
    # Snapshot the descriptor classes, which the constructor accepts again, so
    # dataclasses.replace() can pass a configured snapshot back through it.
    snapshot = dict(value)
    for key, descriptor in snapshot.items():
        if type(key) is not str or not key:
            raise InvalidOptionError("text_sources keys must be Python field names")
        if descriptor is Utf8 or descriptor is LargeUtf8 or descriptor is Utf8View:
            continue
        if type(descriptor) is Utf8:
            snapshot[key] = Utf8
        elif type(descriptor) is Utf8View:
            snapshot[key] = Utf8View
        elif type(descriptor) is LargeUtf8:
            snapshot[key] = LargeUtf8
        else:
            raise InvalidOptionError("text_sources values must be lc.String, arrow.LargeUtf8 or arrow.Utf8View")
    return types.MappingProxyType(snapshot)


Size = Annotated[int, _Option(check_size)]
Workers = Annotated[int, _Option(check_workers)]
Flag = Annotated[bool, _Option(check_bool)]
_Format = JsonFormat | None


class FormatMapping(Protocol):
    """Read-only mapping input for formats, with covariant path and value types."""

    def __getitem__(self, key: typing.Never, /) -> _Format: ...
    def __iter__(self) -> Iterator[Sequence[str]]: ...
    def __len__(self) -> int: ...
    # Mypy can infer Sequence[str] for mixed string and tuple keys.
    # At runtime the keys must be exact str or tuple[str, ...] values.
    def items(self) -> Iterable[tuple[Sequence[str], _Format]]: ...


_FormatSnapshot = Mapping[tuple[str, ...], _Format]
_TextSourceSnapshot = Mapping[str, type[Utf8]]
TextSourceMapping = Mapping[str, Utf8 | type[Utf8]]
Formats = Annotated[FormatMapping, _Option(check_formats)]
TextSources = Annotated[TextSourceMapping, _Option(check_text_sources)]

if typing.TYPE_CHECKING:
    # Dataclass transforms use the descriptor's setter for constructor inputs
    # and its getter for reads. Runtime fields keep their validated metadata.
    class _FormatsField:
        @overload
        def __get__(self, instance: None, owner: type) -> None: ...
        @overload
        def __get__(self, instance: BaseSettings, owner: type) -> _FormatSnapshot | None: ...
        def __get__(self, instance: BaseSettings | None, owner: type) -> _FormatSnapshot | None: ...
        def __set__(self, instance: BaseSettings, value: FormatMapping | None) -> None: ...

    class _TextSourcesField:
        @overload
        def __get__(self, instance: None, owner: type) -> None: ...
        @overload
        def __get__(self, instance: BaseSettings, owner: type) -> _TextSourceSnapshot | None: ...
        def __get__(self, instance: BaseSettings | None, owner: type) -> _TextSourceSnapshot | None: ...
        def __set__(self, instance: BaseSettings, value: TextSourceMapping | None) -> None: ...


class RecordsSettings(BaseSettings):
    """Records reader settings: an optional per-pass row ceiling and field formats."""

    max_rows: Size | None = None
    if typing.TYPE_CHECKING:
        formats: _FormatsField = _FormatsField()
    else:
        formats: Formats | None = None


class ColumnsSettings(BaseSettings):
    """Column mapping reader settings: an optional row ceiling and field formats."""

    max_rows: Size | None = None
    if typing.TYPE_CHECKING:
        formats: _FormatsField = _FormatsField()
    else:
        formats: Formats | None = None


class JsonSettings(BaseSettings):
    """JSON reader settings."""

    max_rows: Size | None = None
    large_string_cache: Flag = False
    if typing.TYPE_CHECKING:
        formats: _FormatsField = _FormatsField()
    else:
        formats: Formats | None = None


class _VisitLimit(enum.Enum):
    DEFAULT = "default"


_OMITTED_VISITS = typing.cast(int, _VisitLimit.DEFAULT)


def _visits(name: str, value: object) -> object:
    if value is _OMITTED_VISITS:
        return value
    if type(value) is not int or not 0 <= value < 2**53:
        raise InvalidOptionError(f"{name} must be an integer in 0..2**53-1")
    return value


class ArrowSettings(BaseSettings):
    """Arrow reader settings."""

    max_batches: Size | None = None
    max_logical_visits: Annotated[int, _Option(_visits)] = _OMITTED_VISITS
    workers: Workers = 1
    if typing.TYPE_CHECKING:
        text_sources: _TextSourcesField = _TextSourcesField()
        formats: _FormatsField = _FormatsField()
    else:
        text_sources: TextSources | None = None
        formats: Formats | None = None


def settings_name(settings: type) -> str:
    """Use the public path of built-in settings in diagnostics."""
    return next((name for cls, name in _SETTINGS_NAMES if settings is cls), settings.__name__)


_SETTINGS_NAMES = (
    (BaseSettings, "lc.BaseSettings"),
    (RecordsSettings, "lc.records.Settings"),
    (ColumnsSettings, "lc.columns.Settings"),
    (JsonSettings, "lc.json.Settings"),
    (ArrowSettings, "lc.arrow.Settings"),
)


def _name_settings_class(settings: type[BaseSettings], module: str) -> None:
    """Give the class and its generated constructor their public identity."""
    own = settings.__annotations__
    hints = typing.get_type_hints(settings, include_extras=True)
    settings.__annotations__ = {name: hints[name] for name in own}
    settings.__module__ = module
    settings.__name__ = settings.__qualname__ = "Settings"
    settings.__init__.__qualname__ = "Settings.__init__"
