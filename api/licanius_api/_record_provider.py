"""Share protocol bindings across native Python row and column scans."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import cache, partial
from typing import Any, Protocol, cast

from ._adapter_protocol import AdapterName, Path, SchemaDescription

_Prepared = Callable[..., object] | dict[str, object]


class _CachedPlan(Protocol):
    def __call__(self) -> Any: ...
    def cache_info(self) -> Any: ...


def _rejection(feature: str, path: Path | None = None, rule_id: str | None = None) -> dict[str, object]:
    return {"kind": "unsupported", "feature": feature, "path": path, "rule_id": rule_id}


def failure(native: Any, error: Exception) -> dict[str, object]:
    data = native.failure_data(error)
    return {"kind": "failure", "code": data["failure"], "detail": data["detail"], "cause": data["cause"]}


def decode_embedded_json(native: Any, value: object, budget: int, parser: Any) -> object:
    try:
        return parser.decode(value, budget)
    except MemoryError:
        raise
    except Exception as error:
        return failure(native, error)


def open_rows(native: Any, source: object) -> object:
    try:
        return native.open_rows(source)
    except MemoryError:
        raise
    except Exception as error:
        return failure(native, error)


def create_plan(
    native: Any, schema: SchemaDescription, interval_types: tuple[type, ...] | None,
    *, prebound_columns: bool = False,
) -> Any:
    scalar = [dict(rule) if rule is not None else None for rule in schema.scalar_rules]
    predicates = [
        (rule_id, path, fail_null, list(steps))
        for rule_id, path, fail_null, steps in schema.predicates
    ]
    return native.RecordPlan(
        schema.fields, schema.storage, scalar if any(scalar) else None, schema.nested_tree,
        list(schema.exact_rules) if any(schema.exact_rules) else None, predicates or None, interval_types,
        list(schema.rejected_names) or None,
        **({"prebound_columns": True} if prebound_columns else {}),
    )


def _prepare(
    native: Any, schema: SchemaDescription, options: Mapping[str, object],
    name: str, get_plan: Callable[[SchemaDescription], Any],
) -> _Prepared:
    if schema.dataset_rules:
        return _rejection("ordered_dataset", rule_id=schema.dataset_rules[0][1])
    plan = get_plan(schema)
    rejection = plan.capability()
    if rejection is not None:
        feature, path = rejection
        return _rejection(feature, tuple(path))
    kwargs = dict(options)
    method = getattr(plan, name)

    # Bind the validation arguments once. The general keyword call
    # remains available for other operations and option sets.
    if name == "validate_rows" and kwargs.keys() == {
        "max_errors", "memory_budget", "max_rows", "coerce", "summarize",
    }:
        max_errors = kwargs["max_errors"]
        memory_budget = kwargs["memory_budget"]
        max_rows = kwargs["max_rows"]
        coerce = kwargs["coerce"]
        summarize = kwargs["summarize"]

        def validate(source: object) -> object:
            try:
                return method(source, max_errors, memory_budget, max_rows, coerce, summarize)
            except MemoryError:
                raise
            except Exception as error:
                return failure(native, error)

        return validate

    invoke = partial(method, **kwargs)

    def run(*source: object, **execution: object) -> object:
        try:
            result = invoke(*source, **execution)
        except MemoryError:
            raise
        except Exception as error:
            return failure(native, error)
        if name == "estimate_workspace":
            return {"kind": "estimate", **native.workspace_data(result)}
        return result

    return run


class RecordProvider:
    version = 2

    def __init__(
        self, name: AdapterName, native: Any, interval_types: tuple[type, ...] | None = None,
        schema: SchemaDescription | None = None,
    ) -> None:
        self.name: AdapterName = name
        self._native = native
        self._interval_types = interval_types
        self._bound_plan = self._prepare_once(schema) if schema is not None else None

    def _prepare_once(self, schema: SchemaDescription) -> _CachedPlan:
        @cache
        def get() -> Any:
            return create_plan(
                self._native, schema, self._interval_types, prebound_columns=self.name == "columns",
            )
        return get

    def bind_schema(self, schema: SchemaDescription) -> RecordProvider:
        return type(self)(self.name, self._native, self._interval_types, schema)

    def _get_plan(self, schema: SchemaDescription) -> Any:
        if self._bound_plan is not None:
            return self._bound_plan()
        return create_plan(
            self._native, schema, self._interval_types, prebound_columns=self.name == "columns",
        )

    def retained_rule_bytes(self) -> int:
        plan = self._bound_plan
        if plan is None or plan.cache_info().currsize == 0:
            return 0
        return cast(int, plan().retained_rule_bytes)

    def bind_interval_types(self, interval_types: tuple[type, ...]) -> RecordProvider:
        return type(self)(self.name, self._native, interval_types)

    def validate(self, schema: SchemaDescription, options: Mapping[str, object]) -> _Prepared:
        return _prepare(self._native, schema, options, "validate_rows", self._get_plan)

    def validate_one(self, schema: SchemaDescription, options: Mapping[str, object]) -> _Prepared:
        return _prepare(self._native, schema, options, "validate_row", self._get_plan)

    def coerce(self, schema: SchemaDescription, options: Mapping[str, object]) -> _Prepared:
        return _prepare(self._native, schema, options, "coerce_rows", self._get_plan)

    def normalize_stream(self, schema: SchemaDescription, options: Mapping[str, object]) -> _Prepared:
        return _prepare(self._native, schema, options, "normalize_stream", self._get_plan)

    def estimate_workspace(self, schema: SchemaDescription, options: Mapping[str, object]) -> _Prepared:
        row_options = {key: options[key] for key in ("mode", "max_errors", "summarize")}
        return _prepare(self._native, schema, row_options, "estimate_workspace", self._get_plan)
