"""Resolve the required schema checker and lazily select format adapters."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from functools import cache
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from sys import modules
from types import ModuleType
from threading import RLock
from typing import TYPE_CHECKING, NamedTuple, ParamSpec, Protocol, TypeVar, cast, get_args

from . import _diagnostics
from ._adapter_operations import OPERATIONS
from ._adapter_protocol import (
    Adapter, AdapterName, Failure, FieldDeclaration, OptionValue, Path, SchemaChecker, SchemaDescription,
    incompatible_adapter,
)

if TYPE_CHECKING:
    from ._scalar_compiler import _ScalarRules
    from ._settings import _NativeSettingsPlan


ADAPTER_NAMES = frozenset(get_args(AdapterName))


class PlanKey(NamedTuple):
    provider: str
    version: int
    operation: str
    options: tuple[tuple[str, OptionValue], ...] = ()


_Plan = TypeVar("_Plan")
_Params = ParamSpec("_Params")
PLAN_CACHE_SIZE = 8
_MISSING = object()


class PlanCache:
    """Keep only a small number of prepared operations per immutable schema."""

    def __init__(self) -> None:
        self._plans: OrderedDict[PlanKey, object] = OrderedDict()
        self._lock = RLock()
        self._bound_adapters: dict[tuple[AdapterName, int], Adapter] = {}

    def get(
        self, key: PlanKey, factory: Callable[_Params, _Plan], /,
        *args: _Params.args, **kwargs: _Params.kwargs,
    ) -> _Plan:
        with self._lock:
            cached = self._plans.get(key, _MISSING)
            if cached is not _MISSING:
                self._plans.move_to_end(key)
                return cast(_Plan, cached)
            plan = factory(*args, **kwargs)
            self._plans[key] = plan
            if len(self._plans) > PLAN_CACHE_SIZE:
                self._plans.popitem(last=False)
            return plan

    def bind_adapter(self, provider: Adapter, description: SchemaDescription) -> Adapter:
        """Reuse a provider's native schema across prepared operations."""
        bind = getattr(provider, "bind_schema", None)
        if bind is None:
            return provider
        key = provider.name, provider.version
        with self._lock:
            bound = self._bound_adapters.get(key)
            if bound is None:
                bound = _checked_adapter(bind(description), provider.name)
                self._bound_adapters[key] = bound
            return bound

    def retained_rule_bytes(self) -> int:
        """Measure instrumented native allocations, excluding the Python cache."""
        with self._lock:
            return sum(
                measure()
                for adapter in self._bound_adapters.values()
                if (measure := getattr(adapter, "retained_rule_bytes", None)) is not None
            )


def _invoke_with_description(
    function: Callable[..., _Plan], description: SchemaDescription,
) -> _Plan:
    scalar_rules = [dict(rule) if rule is not None else None for rule in description.scalar_rules]
    instructions = [
        (rule_id, path, fail_null, list(steps))
        for rule_id, path, fail_null, steps in description.predicates
    ]
    return function(
        description.fields,
        description.storage,
        scalar_rules if any(scalar_rules) else None,
        description.nested_tree,
        list(description.exact_rules) if any(description.exact_rules) else None,
        instructions or None,
        list(description.dataset_rules) or None,
    )


class _IncompatibleAdapter(ImportError):
    """An adapter package from another release is installed."""


@cache
def _adapter_version(name: AdapterName) -> str | None:
    try:
        return version(f"licanius.{name}")
    except PackageNotFoundError:
        return None


def _provider_module(name: AdapterName) -> ModuleType:
    module_name = f"licanius_{name}._provider"
    from . import __version__

    actual = _adapter_version(name)
    if actual is not None and actual != __version__:
        raise _IncompatibleAdapter(
            f"licanius.{name} {actual} is not compatible with licanius.api {__version__}. "
            "Install matching versions of licanius.api and the adapters."
        )
    try:
        return import_module(module_name)
    except ModuleNotFoundError as error:
        if error.name not in (module_name, f"licanius_{name}"):
            raise
        if error.name == module_name:
            raise _IncompatibleAdapter(
                f"licanius.{name} {actual or 'provider'} is not compatible with licanius.api {__version__}. "
                "Install matching versions of licanius.api and the adapters."
            ) from error
        extra = (
            "reinstall licanius with its required dependencies" if name in ("records", "columns")
            else f"install licanius[{name}]"
        )
        raise ImportError(f"Licanius adapter {module_name!r} is missing. Install licanius.{name} or {extra}.") from error


def _checked_adapter(provider: object, expected: AdapterName) -> Adapter:
    route = getattr(provider, "name", None)
    if (
        type(route) is not str
        or not hasattr(provider, "version")
        or any(not callable(getattr(provider, name, None)) for name in OPERATIONS[expected])
        or any(
            hook is not None and not callable(hook)
            for hook in (getattr(provider, name, None) for name in
                         ("bind_schema", "bind_interval_types", "retained_rule_bytes"))
        )
    ):
        raise ImportError(f"Licanius {expected} adapter has an invalid provider declaration")
    adapter = cast(Adapter, provider)
    message = incompatible_adapter(adapter, expected)
    if message is not None:
        raise ImportError(message)
    return adapter


@cache
def adapter_for(name: AdapterName) -> Adapter:
    provider = _checked_adapter(getattr(_provider_module(name), "ADAPTER", None), name)
    bind_intervals = getattr(provider, "bind_interval_types", None)
    if name in ("records", "columns") and bind_intervals is not None:
        from ._exact import DayTimeInterval, MonthDayNanoInterval, YearMonthInterval

        return _checked_adapter(bind_intervals((YearMonthInterval, DayTimeInterval, MonthDayNanoInterval)), name)
    return provider


class Diagnostics(Protocol):
    def render_issue_path(self, path: Path, truncated: bool, /) -> str: ...
    def capability_path_fits(self, path: Path, /) -> bool: ...


def _native_diagnostic(name: str) -> Callable[..., str | None] | None:
    # Looking for an acceleration hook never imports or validates a format provider.
    hook = None
    for provider in ("licanius_records._provider", "licanius_columns._provider", "licanius_csv._provider", "licanius_json._provider", "licanius_arrow._provider"):
        hook = getattr(modules.get(provider), name, None)
        if hook is not None:
            break
    if TYPE_CHECKING:
        hook = cast(Callable[..., str | None] | None, hook)
    return hook


def _arrow_wire_checker() -> Callable[..., tuple[str | None, bool]] | None:
    return getattr(modules.get("licanius_arrow._provider"), "check_arrow_wire", None)


def _records_repeat_output(*, strict: bool) -> bool:
    capability = "supports_strict_output" if strict else "supports_repeat_output"
    return getattr(modules.get("licanius_records._provider"), capability, False) is True


def _render_issue_path(path: Path, truncated: bool) -> str:
    native = getattr(modules.get("licanius_records._provider"), "render_issue_path", None)
    if callable(native):
        return cast(str, native(path, truncated))
    return _diagnostics.render_issue_path(path, truncated)


def _capability_path_fits(path: Path) -> bool:
    native = getattr(modules.get("licanius_records._provider"), "capability_path_fits", None)
    if callable(native):
        return cast(bool, native(path))
    return _diagnostics.path_fits(path)


class _Diagnostics:
    render_issue_path = staticmethod(_render_issue_path)
    capability_path_fits = staticmethod(_capability_path_fits)


diagnostics: Diagnostics = _Diagnostics()


def prepare_settings(
    adapter: AdapterName | None, fields: list[FieldDeclaration], scalar_rules: list[_ScalarRules | None],
) -> _NativeSettingsPlan:
    candidates: tuple[AdapterName, ...] = ("records", "columns", "json", "arrow", "csv") if adapter is None else (adapter,)
    missing: ImportError | None = None
    for name in candidates:
        try:
            module = _provider_module(name)
            _checked_adapter(getattr(module, "ADAPTER", None), name)
        except ImportError as error:
            missing = missing or error
            continue
        prepare = getattr(module, "prepare_settings", None)
        if callable(prepare):
            return cast("_NativeSettingsPlan", prepare(fields, [dict(r) if r is not None else None for r in scalar_rules]))
        raise ImportError(f"Licanius {name} adapter does not provide the settings checker")
    raise ImportError("checking settings constraints needs a Licanius adapter") from missing


def _schema_description_checker() -> Callable[..., object]:
    """Use the shared engine checker from whichever adapter is installed.

    Every adapter exports the same checker, so a JSON-only or Arrow-only
    installation compiles models without the records adapter.
    """
    missing: ImportError | None = None
    incompatible: ImportError | None = None
    for name in ("records", "columns", "json", "arrow", "csv"):
        try:
            module = _provider_module(name)
        except _IncompatibleAdapter as error:
            incompatible = incompatible or error
            continue
        except ImportError as error:
            missing = missing or error
            continue
        try:
            _checked_adapter(getattr(module, "ADAPTER", None), name)
        except ImportError as error:
            incompatible = incompatible or _IncompatibleAdapter(
                f"{error}; install matching versions of licanius.api and the adapters"
            )
            continue
        checker = getattr(module, "check_schema_description", None)
        if callable(checker):
            return cast(Callable[..., object], checker)
        incompatible = incompatible or _IncompatibleAdapter(
            f"Licanius {name} adapter does not provide the schema checker; "
            "install matching versions of licanius.api and the adapters"
        )
    if incompatible is not None:
        raise incompatible
    raise ImportError("no Licanius adapter is installed; install licanius") from missing


def _engine_check(description: SchemaDescription) -> Failure | None:
    checker = _schema_description_checker()
    try:
        _invoke_with_description(checker, description)
    except (ValueError, TypeError, OverflowError) as error:
        return Failure("invalid_schema", str(error), error)
    return None


schema_checker: SchemaChecker = _engine_check
