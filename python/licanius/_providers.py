"""Resolve the required schema checker and lazily select format adapters."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from functools import cache
from importlib import import_module
from types import ModuleType
from threading import RLock
from typing import NamedTuple, ParamSpec, TypeVar, cast

from ._adapter_protocol import (
    Adapter, AdapterName, Failure, OptionValue, Path, SchemaChecker, SchemaDescription,
    incompatible_adapter,
)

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
                bound = cast(Adapter, bind(description))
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


def _provider_module(name: AdapterName) -> ModuleType:
    module_name = f"licanius_{name}"
    try:
        return import_module(module_name)
    except ModuleNotFoundError as error:
        if error.name != module_name:
            raise
        help_text = "reinstall licanius with its required dependencies" if name == "records" else (
            f"install licanius[{name}]"
        )
        raise ImportError(f"Licanius adapter {module_name!r} is missing; {help_text}") from error


@cache
def adapter_for(name: AdapterName) -> Adapter:
    provider = getattr(_provider_module(name), "ADAPTER", None)
    route = getattr(provider, "name", None)
    operations = {
        operation: getattr(provider, operation, None)
        for operation in (
            "validate", "validate_one", "coerce", "validate_text", "coerce_text",
            "check_schema", "estimate_workspace",
        )
    }
    if type(route) is not str or not hasattr(provider, "version") or not callable(operations["validate"]) or any(
        function is not None and not callable(function) for function in operations.values()
    ):
        raise ImportError(f"Licanius {name} adapter has an invalid provider declaration")
    adapter = cast(Adapter, provider)
    message = incompatible_adapter(adapter, name)
    if message is not None:
        raise ImportError(message)
    bind_intervals = getattr(provider, "bind_interval_types", None)
    if name == "records" and bind_intervals is not None:
        from ._exact import DayTimeInterval, MonthDayNanoInterval, YearMonthInterval

        return cast(Adapter, bind_intervals((YearMonthInterval, DayTimeInterval, MonthDayNanoInterval)))
    return adapter


def _checker_module() -> ModuleType:
    adapter_for("records")
    return _provider_module("records")


def capability_path_fits(path: Path) -> bool:
    fits = getattr(_checker_module(), "capability_path_fits")
    return cast(bool, fits(path))


def render_issue_path(path: Path, truncated: bool) -> str:
    renderer = getattr(_checker_module(), "render_issue_path")
    return cast(str, renderer(path, truncated))


def _engine_check(description: SchemaDescription) -> Failure | None:
    checker = getattr(_checker_module(), "check_schema_description")
    try:
        _invoke_with_description(checker, description)
    except (ValueError, TypeError, OverflowError) as error:
        return Failure("invalid_schema", str(error), error)
    return None


schema_checker: SchemaChecker = _engine_check
