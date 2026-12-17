"""Select the engine checker and prepare native plans for the combined build."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from threading import RLock
from typing import TYPE_CHECKING, TypeVar, cast

from ._adapter_protocol import Failure, OptionValue, SchemaChecker, SchemaDescription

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


def _engine_check(description: SchemaDescription) -> Failure | None:
    from . import _native

    try:
        _invoke_with_description(_native.check_schema_description, description)
    except (ValueError, TypeError, OverflowError) as error:
        return Failure("invalid_schema", str(error), error)
    return None


schema_checker: SchemaChecker = _engine_check


def prepare_combined(description: SchemaDescription) -> _native.NativeSchema:
    from . import _native

    return _invoke_with_description(_native.NativeSchema, description)


# This transitional backend prepares one plan that serves every existing method.
COMBINED_PLAN = PlanKey("combined", 1, "schema")
