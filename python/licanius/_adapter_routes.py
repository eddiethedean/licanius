"""Typed format routes and source-free adapter preparation."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import cast

import licanius as lc

from . import _providers
from ._adapter_operations import (
    ARROW_DEFAULTS as _ARROW, BUDGET as _BUDGET, DEFAULT_CAP as _DEFAULT_CAP,
    DEFAULT_WORKERS as _DEFAULT_WORKERS, DEFAULTS as _DEFAULTS, OPERATIONS,
)
from ._adapter_protocol import (
    ADAPTER_PROTOCOL, AdapterName, OperationName, OptionValue, Unsupported,
)
from ._bridge import _option_int, _workers_option
from ._adapter_results import (
    normalized_from_payload, operational_failure, preparation_rejection, raise_failure,
    report_from_payload, schema_report_from_payload, unsupported_reason, unsupported_report,
    workspace_from_payload,
)

_MODES: dict[str, AdapterName] = {
    "rows": "records", "rows_coerce": "records", "rows_output": "records",
    "json": "json", "json_coerce": "json", "json_output": "json",
    "arrow": "arrow", "arrow_text": "arrow", "arrow_text_output": "arrow",
}
_TEXT_MODES = ("arrow_text", "arrow_text_output")
_BOOL_OPTIONS = {"coerce", "summarize", "large_string_cache"}
_OPTIONAL_COUNTS = {"max_rows", "max_batches"}
_MISSING = object()
_RECORD_ONE: Mapping[str, object] = _DEFAULTS["records", "validate_one"]
_RECORD_MANY: Mapping[str, object] = _DEFAULTS["records", "validate"]
_DEFAULT_KEYS = {
    (adapter, operation): _providers.PlanKey(
        adapter, ADAPTER_PROTOCOL, operation, tuple(sorted(options.items())),
    )
    for (adapter, operation), options in _DEFAULTS.items()
}



def estimate_adapter(mode: object) -> AdapterName:
    if type(mode) is not str or mode not in _MODES:
        raise lc.InvalidOptionError("unknown workspace mode")
    return _MODES[mode]


def _options(
    schema: lc.CompiledSchema,
    adapter: AdapterName,
    operation: OperationName,
    supplied: Mapping[str, object],
    defaults: dict[str, OptionValue] | None,
) -> dict[str, OptionValue]:
    # Exact defaults are immutable scalars. Identity cannot confuse bool and int.
    if (
        defaults is not None and len(supplied) == len(defaults)
        and not OPERATIONS[operation].required
    ):
        for name, value in supplied.items():
            if value is not defaults.get(name, _MISSING):
                break
        else:
            return defaults
    required = set(OPERATIONS[operation].required) if defaults is not None else set()
    if "mode" in required:
        mode = supplied.get("mode")
        if estimate_adapter(mode) != adapter:
            raise lc.InvalidOptionError("workspace mode selects a different adapter")
        if mode in _TEXT_MODES:
            required.add("text_sources")
    if defaults is None:
        if supplied:
            raise lc.InvalidOptionError(f"{adapter} {operation} takes no options")
        return {}
    for name in supplied:
        if name not in defaults and name not in required:
            raise lc.InvalidOptionError(f"unknown option {name!r} for {adapter} {operation}")
    for name in sorted(required):
        if name not in supplied:
            raise lc.InvalidOptionError(f"{name} is required for {adapter} {operation}")

    options: dict[str, OptionValue] = {}
    for name, value in {**defaults, **supplied}.items():
        if name in _BOOL_OPTIONS:
            if type(value) is not bool:
                raise lc.InvalidOptionError(f"{name} must be an exact bool")
            options[name] = value
        elif name == "mode":
            options[name] = cast(str, value)
        elif name == "text_sources":
            layouts = lc._text_source_layouts(value, len(schema.fields))
            description = schema._description
            tree = description.nested_tree
            names = (
                tuple(field[0] for field in description.fields) if tree is None
                else tuple(name for name, _ in tree[1])
            )
            if len(layouts) == len(names):
                try:
                    selected = tuple(zip(names, map(layouts.__getitem__, names)))
                except KeyError:
                    raise lc.InvalidOptionError("unknown text source field") from None
            else:
                selected = tuple(
                    (key, layout) for key in names if (layout := layouts.get(key)) is not None
                )
                if len(selected) != len(layouts):
                    raise lc.InvalidOptionError("unknown text source field")
            options[name] = selected
        elif name == "workers":
            options[name] = _workers_option(value)
        elif name in _OPTIONAL_COUNTS and value is None and name not in required:
            options[name] = None
        else:
            count = _option_int(name, value)
            if name == "max_errors" and count >= 2**32:
                raise lc.InvalidOptionError("max_errors exceeds the supported u32 field and sample domain")
            options[name] = count

    mode = options.get("mode")
    if mode is not None and adapter != "arrow" and options["workers"] != 1:
        raise lc.InvalidOptionError("row modes require workers=1")
    if mode is not None and adapter == "json" and options["summarize"]:
        raise lc.InvalidOptionError("summarize is unavailable for JSON workspace modes")
    if options.get("large_string_cache") and (
        schema._description.nested_tree is None or (mode is not None and mode != "json_output")
    ):
        raise lc.InvalidOptionError("large_string_cache requires nested JSON output")
    return options


def _prepare(
    schema: lc.CompiledSchema,
    adapter: AdapterName,
    operation: OperationName,
    supplied: Mapping[str, object],
) -> Callable[..., object] | Unsupported:
    route = adapter, operation
    defaults = _DEFAULTS.get(route)
    options = defaults if supplied is defaults else _options(schema, adapter, operation, supplied, defaults)
    if options is defaults:
        key = _DEFAULT_KEYS[route]
    else:
        key = _providers.PlanKey(adapter, ADAPTER_PROTOCOL, operation, tuple(sorted(options.items())))

    return schema._plans.get(key, _build_plan, schema, adapter, operation, options)


def _build_plan(
    schema: lc.CompiledSchema, adapter: AdapterName, operation: OperationName,
    options: dict[str, OptionValue],
) -> Callable[..., object] | Unsupported:
    # Resolution checks this route and protocol version before preparing the plan.
    provider = schema._plans.bind_adapter(_providers.adapter_for(adapter), schema._description)
    factory = getattr(provider, operation, None)
    if factory is None:
        return Unsupported("operation")
    result = cast(object, factory(schema._description, MappingProxyType(options)))
    failure = operational_failure(result)
    if failure is not None:
        raise_failure(failure)
    rejection = preparation_rejection(result)
    if rejection is not None:
        return rejection
    if not callable(result):
        raise TypeError("invalid adapter preparation result")
    return _prepare_execution(result, OPERATIONS[operation].result, options, schema._annotation_aliases)


def _prepare_execution(
    execute: Callable[..., object], result_kind: str, options: dict[str, OptionValue],
    aliases: tuple[str | None, ...],
) -> Callable[[object], object]:
    # Capture the checked contract once with the provider's prepared callable.
    cap = cast(int, options["max_errors"])
    workers = cast(int, options.get("workers", 1))
    summarize = cast(bool, options.get("summarize", False))

    def checked(data: object) -> object:
        failure = operational_failure(data)
        if failure is not None:
            raise_failure(failure, cap, aliases)
        return data

    if result_kind == "report":
        def report(source: object) -> lc.ValidationReport:
            data = execute(source)
            if type(data) is not tuple:
                data = checked(data)
            return report_from_payload(data, cap, workers, summarize)
        return report
    if result_kind == "output":
        def output(source: object) -> tuple[lc.ValidationReport, object | None]:
            data = execute(source)
            if type(data) is not tuple:
                data = checked(data)
            return normalized_from_payload(data, cap, workers, summarize)
        return output
    if result_kind == "workspace":
        mode = cast(str, options["mode"])
        return lambda _: workspace_from_payload(checked(execute()), mode, workers)
    return lambda source: schema_report_from_payload(checked(execute(source)), cap, aliases)


def check_support(
    schema: lc.CompiledSchema, adapter: AdapterName, operation: OperationName,
    supplied: Mapping[str, object],
) -> lc.SupportResult:
    if type(adapter) is not str or adapter not in _providers.ADAPTER_NAMES:
        raise lc.InvalidOptionError("unknown adapter")
    if type(operation) is not str or operation not in OPERATIONS:
        raise lc.InvalidOptionError("unknown adapter operation")
    prepared = _prepare(schema, adapter, operation, supplied)
    if isinstance(prepared, Unsupported):
        return lc.SupportResult(False, unsupported_reason(adapter, operation, prepared))
    return lc.SupportResult(True)


def _run(
    schema: lc.CompiledSchema, adapter: AdapterName, operation: OperationName,
    supplied: Mapping[str, object], source: object = None,
) -> object:
    prepared = _prepare(schema, adapter, operation, supplied)
    if isinstance(prepared, Unsupported):
        result_kind = OPERATIONS[operation].result
        report = unsupported_report(adapter, operation, prepared)
        if result_kind in ("schema", "workspace"):
            raise lc.UnsupportedOperationError(report)
        return (report, None) if result_kind == "output" else report
    return prepared(source)



def estimate_workspace(
    schema: lc.CompiledSchema, mode: str, max_errors: int, workers: int,
    summarize: bool, large_string_cache: bool, text_sources: object,
) -> lc.WorkspaceEstimate:
    adapter = estimate_adapter(mode)
    options: dict[str, object] = dict(
        mode=mode, max_errors=max_errors, workers=workers, summarize=summarize,
        large_string_cache=large_string_cache,
    )
    if text_sources is not None or mode in _TEXT_MODES:
        options["text_sources"] = text_sources
    return cast("lc.WorkspaceEstimate", _run(
        schema, adapter, "estimate_workspace", options,
    ))


class _Operations:
    __slots__ = ("_schema",)

    def __init__(self, schema: lc.CompiledSchema):
        self._schema = schema


class RecordsOperations(_Operations):
    __slots__ = ()

    def validate_one(self, row: object, *, max_errors: int = 100, memory_budget: int = _BUDGET, coerce: bool = False, summarize: bool = False) -> lc.ValidationReport:
        if (
            max_errors is _DEFAULT_CAP and memory_budget is _BUDGET
            and coerce is False and summarize is False
        ):
            options = _RECORD_ONE
        else:
            options = dict(max_errors=max_errors, memory_budget=memory_budget, coerce=coerce, summarize=summarize)
        return cast(lc.ValidationReport, _run(self._schema, "records", "validate_one", options, row))

    def validate(self, rows: object, *, max_errors: int = 100, memory_budget: int = _BUDGET, max_rows: int | None = None, coerce: bool = False, summarize: bool = False) -> lc.ValidationReport:
        if (
            max_errors is _DEFAULT_CAP and memory_budget is _BUDGET
            and max_rows is None and coerce is False and summarize is False
        ):
            options = _RECORD_MANY
        else:
            options = dict(max_errors=max_errors, memory_budget=memory_budget, max_rows=max_rows,
                           coerce=coerce, summarize=summarize)
        return cast(lc.ValidationReport, _run(self._schema, "records", "validate", options, rows))

    def coerce(self, rows: object, *, max_errors: int = 100, memory_budget: int = _BUDGET, max_rows: int | None = None, summarize: bool = False) -> tuple[lc.ValidationReport, list[dict[str, object]] | None]:
        return cast(tuple[lc.ValidationReport, list[dict[str, object]] | None], _run(
            self._schema, "records", "coerce",
            dict(max_errors=max_errors, memory_budget=memory_budget, max_rows=max_rows, summarize=summarize), rows,
        ))


class ArrowOperations(_Operations):
    __slots__ = ()

    def check_schema(
        self,
        metadata: object,
        *,
        max_errors: int = 100,
        memory_budget: int = _BUDGET,
    ) -> lc.SchemaReport:
        return cast(lc.SchemaReport, _run(
            self._schema, "arrow", "check_schema",
            dict(max_errors=max_errors, memory_budget=memory_budget), metadata,
        ))

    def validate(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = _BUDGET,
        max_batches: int | None = None,
        workers: int = 1,
        summarize: bool = False,
    ) -> lc.ValidationReport:
        if (
            max_errors is _DEFAULT_CAP and memory_budget is _BUDGET
            and max_batches is None and workers is _DEFAULT_WORKERS and summarize is False
        ):
            options = _ARROW
        else:
            options = {
                "max_errors": max_errors, "memory_budget": memory_budget, "max_batches": max_batches,
                "workers": workers, "summarize": summarize,
            }
        return cast(lc.ValidationReport, _run(self._schema, "arrow", "validate", options, source))

    def validate_text(
        self,
        source: object,
        *,
        text_sources: dict[str, type[lc.Utf8] | type[lc.LargeUtf8]],
        max_errors: int = 100,
        memory_budget: int = _BUDGET,
        max_batches: int | None = None,
        workers: int = 1,
        summarize: bool = False,
    ) -> lc.ValidationReport:
        """Check explicitly selected Arrow text columns without materializing output."""
        return cast(lc.ValidationReport, _run(
            self._schema, "arrow", "validate_text",
            dict(text_sources=text_sources, max_errors=max_errors, memory_budget=memory_budget, max_batches=max_batches, workers=workers, summarize=summarize), source,
        ))

    def coerce_text(
        self,
        source: object,
        *,
        text_sources: dict[str, type[lc.Utf8] | type[lc.LargeUtf8]],
        max_output_bytes: int,
        max_batches: int,
        max_errors: int = 100,
        memory_budget: int = _BUDGET,
        workers: int = 1,
        summarize: bool = False,
    ) -> tuple[lc.ValidationReport, object | None]:
        """Return a report and an atomically validated PyArrow table, or None on findings."""
        return cast(tuple[lc.ValidationReport, object | None], _run(
            self._schema, "arrow", "coerce_text",
            dict(text_sources=text_sources, max_output_bytes=max_output_bytes, max_batches=max_batches, max_errors=max_errors, memory_budget=memory_budget, workers=workers, summarize=summarize), source,
        ))


class JsonOperations(_Operations):
    __slots__ = ()

    def validate(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = _BUDGET,
        max_rows: int | None = None,
        coerce: bool = False,
    ) -> lc.ValidationReport:
        return cast(lc.ValidationReport, _run(
            self._schema, "json", "validate",
            {"max_errors": max_errors, "memory_budget": memory_budget, "max_rows": max_rows,
             "coerce": coerce}, source,
        ))

    def coerce(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = _BUDGET,
        max_rows: int | None = None,
        large_string_cache: bool = False,
    ) -> tuple[lc.ValidationReport, list[dict[str, object]] | None]:
        return cast(tuple[lc.ValidationReport, list[dict[str, object]] | None], _run(
            self._schema, "json", "coerce",
            dict(max_errors=max_errors, memory_budget=memory_budget, max_rows=max_rows, large_string_cache=large_string_cache), source,
        ))
