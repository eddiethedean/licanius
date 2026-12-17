"""Select the engine checker and prepare native plans for the combined build."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from importlib import import_module
from importlib.util import find_spec
from types import ModuleType
from threading import RLock
from typing import TYPE_CHECKING, TypeVar, cast

from ._adapter_protocol import (
    Adapter, AdapterName, Failure, OptionValue, Path, SchemaChecker, SchemaDescription,
    incompatible_adapter,
)

if TYPE_CHECKING:
    from . import _native


@dataclass(frozen=True, slots=True)
class PlanKey:
    provider: str
    version: int
    operation: str
    options: tuple[tuple[str, OptionValue], ...] = ()


_Plan = TypeVar("_Plan")
PLAN_CACHE_SIZE = 8


class PlanCache:
    """Keep only a small number of prepared operations per immutable schema."""

    def __init__(self) -> None:
        self._plans: OrderedDict[PlanKey, object] = OrderedDict()
        self._lock = RLock()

    def get(self, key: PlanKey, factory: Callable[[], _Plan]) -> _Plan:
        with self._lock:
            if key in self._plans:
                self._plans.move_to_end(key)
                return cast(_Plan, self._plans[key])
            plan = factory()
            self._plans[key] = plan
            if len(self._plans) > PLAN_CACHE_SIZE:
                self._plans.popitem(last=False)
            return plan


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


@cache
def combined_installed() -> bool:
    return find_spec("licanius._native") is not None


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
    if combined_installed():
        return import_module("licanius._native")
    adapter_for("records")
    return _provider_module("records")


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


def prepare_combined(description: SchemaDescription) -> _native.NativeSchema:
    from . import _native

    return _invoke_with_description(_native.NativeSchema, description)


# This transitional backend prepares one plan that serves every existing method.
COMBINED_PLAN = PlanKey("combined", 1, "schema")
