"""Typed format routes and source-free adapter preparation."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from types import MappingProxyType
from typing import NoReturn, cast

import licanius as lc

from . import _providers
from ._adapter_protocol import (
    AdapterName, Failure, OperationName, OptionValue, Path, ScalarNode, ListNode, StructNode, Unsupported,
)
from ._bridge import _option_int, _workers_option

_BUDGET = 64 * 1024**2
_COMMON: dict[str, OptionValue] = {"max_errors": 100, "memory_budget": _BUDGET}
_ROWS = {**_COMMON, "coerce": False, "summarize": False}
_ARROW = {**_COMMON, "workers": 1, "max_batches": None, "summarize": False}
_ESTIMATE: dict[str, OptionValue] = {"max_errors": 100, "workers": 1, "summarize": False, "large_string_cache": False}

_DEFAULTS: dict[tuple[AdapterName, OperationName], dict[str, OptionValue]] = {
    ("records", "validate_one"): _ROWS,
    ("records", "validate"): {**_ROWS, "max_rows": None},
    ("records", "coerce"): {**_COMMON, "max_rows": None, "summarize": False},
    ("json", "validate"): {**_COMMON, "max_rows": None, "coerce": False},
    ("json", "coerce"): {**_COMMON, "max_rows": None, "large_string_cache": False},
    ("arrow", "validate"): _ARROW,
    ("arrow", "validate_text"): _ARROW,
    ("arrow", "coerce_text"): _ARROW,
    ("arrow", "check_schema"): _COMMON,
}
_MODES: dict[str, AdapterName] = {
    "rows": "records", "rows_coerce": "records", "rows_output": "records",
    "json": "json", "json_coerce": "json", "json_output": "json",
    "arrow": "arrow", "arrow_text": "arrow", "arrow_text_output": "arrow",
}
_TEXT_MODES = ("arrow_text", "arrow_text_output")
_OPERATION_NAMES = {operation for _, operation in _DEFAULTS} | {"estimate_workspace"}
_BOOL_OPTIONS = {"coerce", "summarize", "large_string_cache"}
_OPTIONAL_COUNTS = {"max_rows", "max_batches"}



def estimate_adapter(mode: object) -> AdapterName:
    if type(mode) is not str or mode not in _MODES:
        raise lc.InvalidOptionError("unknown workspace mode")
    return _MODES[mode]


def _options(
    schema: lc.CompiledSchema,
    adapter: AdapterName,
    operation: OperationName,
    supplied: Mapping[str, object],
) -> dict[str, OptionValue]:
    defaults = _DEFAULTS.get((adapter, operation))
    required: set[str] = set()
    if operation == "estimate_workspace":
        mode = supplied.get("mode")
        if estimate_adapter(mode) != adapter:
            raise lc.InvalidOptionError("workspace mode selects a different adapter")
        defaults = _ESTIMATE
        required.add("mode")
        if mode in _TEXT_MODES:
            required.add("text_sources")
    elif operation in ("validate_text", "coerce_text") and defaults is not None:
        required.add("text_sources")
        if operation == "coerce_text":
            required.update(("max_output_bytes", "max_batches"))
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
            if any(key not in names for key in layouts):
                raise lc.InvalidOptionError("unknown text source field")
            options[name] = tuple((key, layouts[key]) for key in names if key in layouts)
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


def _combined_capability(
    schema: lc.CompiledSchema, adapter: AdapterName, operation: OperationName,
    options: Mapping[str, OptionValue],
) -> Unsupported | None:
    """Mirror the combined binding's static restrictions during the migration."""
    description = schema._description
    mode = options.get("mode")
    arrow_text = operation in ("validate_text", "coerce_text") or mode in _TEXT_MODES
    if (adapter, operation) not in _DEFAULTS and operation != "estimate_workspace":
        return Unsupported("operation")
    if description.dataset_rules and (adapter != "arrow" or arrow_text):
        return Unsupported("ordered_dataset", rule_id=description.dataset_rules[0][1])
    if arrow_text and description.nested_tree is not None:
        return Unsupported("nested_arrow_text")
    mappings = options.get("text_sources")
    mapped = dict(mappings) if isinstance(mappings, tuple) else {}
    tree = description.nested_tree
    leaves = (
        ((index, (field[0],)) for index, field in enumerate(description.fields))
        if tree is None else _leaf_paths(tree)
    )
    for index, path in leaves:
        name, primitive = description.fields[index][:2]
        storage, exact = description.storage[index], description.exact_rules[index]
        reason_path = tuple(_bounded_name(segment) for segment in path[:16])
        layout = exact[0] if exact is not None else ""
        rich = _rich_layout(layout)
        if adapter == "records" and layout.startswith("ts") and layout[4:] not in ("", "UTC"):
            return Unsupported("record_timestamp_timezone", reason_path)
        if adapter == "json":
            if storage is not None:
                return Unsupported("encoded_json_field", reason_path)
            if primitive in ("Binary", "LargeBinary"):
                return Unsupported("binary_json_field", reason_path)
            coerce = operation == "coerce" or options.get("coerce") or mode in ("json_coerce", "json_output")
            if exact is not None and (not coerce or not rich):
                return Unsupported("json_exact_conversion", reason_path)
        if arrow_text:
            if storage is not None:
                return Unsupported("encoded_arrow_text", reason_path)
            if name in mapped and (not rich if exact is not None else primitive in (
                "Utf8", "LargeUtf8", "Binary", "LargeBinary",
            )):
                return Unsupported("arrow_text_target", reason_path)
            if layout in ("tiM", "tiD"):
                return Unsupported("arrow_text_interval", reason_path)
    return None


def _leaf_paths(
    node: ScalarNode | ListNode | StructNode, path: Path = (), seen: set[int] | None = None,
) -> Iterator[tuple[int, Path]]:
    if seen is None:
        seen = set()
    identity = id(node)
    if identity in seen:
        return
    seen.add(identity)
    if node[0] == "scalar":
        yield node[1], path
    elif node[0] == "list":
        yield from _leaf_paths(node[3][2], path, seen)
    else:
        for name, child in node[1]:
            yield from _leaf_paths(child[2], (*path, name), seen)


def _bounded_name(value: str | int) -> str | int:
    if type(value) is str:
        encoded = value[:256].encode("utf-8")
        if len(value) > 256 or len(encoded) > 256:
            return encoded[:253].decode("utf-8", errors="ignore") + "…"
    return value


def _rich_layout(layout: str) -> bool:
    if layout.startswith("d:"):
        precision, scale, *_ = layout[2:].split(",")
        return 0 <= int(scale) <= int(precision)
    return layout == "tdD" or (layout.startswith("ts") and layout[4:] in ("", "UTC"))


def _prepare(
    schema: lc.CompiledSchema,
    adapter: AdapterName,
    operation: OperationName,
    options: dict[str, OptionValue],
) -> Callable[..., object] | Unsupported | None:
    if _providers.combined_installed():
        return _combined_capability(schema, adapter, operation, options)
    provider = _providers.adapter_for(adapter)
    factory = getattr(provider, operation, None)
    if factory is None:
        return Unsupported("operation")
    key = _providers.PlanKey(
        provider.name, provider.version, operation, tuple(sorted(options.items())),
    )
    def prepare() -> Callable[..., object] | Unsupported:
        from ._adapter_results import operational_failure, preparation_rejection

        result = cast(object, factory(schema._description, MappingProxyType(options)))
        failure = operational_failure(result)
        if failure is not None:
            _raise_failure(failure)
        rejection = preparation_rejection(result)
        if rejection is not None:
            return rejection
        if callable(result):
            return result
        raise TypeError("invalid adapter preparation result")

    return schema._plans.get(key, prepare)


def _raise_failure(
    failure: Failure, cap: int = 0, aliases: tuple[str | None, ...] = (),
) -> NoReturn:
    from ._adapter_results import raise_failure

    raise_failure(failure, cap, aliases)


def check_support(
    schema: lc.CompiledSchema, adapter: AdapterName, operation: OperationName,
    supplied: Mapping[str, object],
) -> lc.SupportResult:
    if type(adapter) is not str or adapter not in ("records", "json", "arrow"):
        raise lc.InvalidOptionError("unknown adapter")
    if type(operation) is not str or operation not in _OPERATION_NAMES:
        raise lc.InvalidOptionError("unknown adapter operation")
    options = _options(schema, adapter, operation, supplied)
    prepared = _prepare(schema, adapter, operation, options)
    if isinstance(prepared, Unsupported):
        from ._adapter_results import unsupported_reason

        return lc.SupportResult(False, unsupported_reason(adapter, operation, prepared))
    return lc.SupportResult(True)


def _run(
    schema: lc.CompiledSchema, adapter: AdapterName, operation: OperationName,
    combined: Callable[..., object], supplied: dict[str, object], source: object = None,
) -> object:
    from ._adapter_results import (
        normalized_from_payload, operational_failure, report_from_payload, schema_report_from_payload,
        unsupported_report, workspace_from_payload,
    )

    options = _options(schema, adapter, operation, supplied)
    prepared = _prepare(schema, adapter, operation, options)
    output = operation in ("coerce", "coerce_text")
    if isinstance(prepared, Unsupported):
        report = unsupported_report(adapter, operation, prepared)
        if operation in ("check_schema", "estimate_workspace"):
            raise lc.UnsupportedOperationError(report)
        return (report, None) if output else report
    if prepared is None:
        if operation == "estimate_workspace":
            return combined(**supplied)
        return combined(source, **supplied)
    data = prepared() if operation == "estimate_workspace" else prepared(source)
    cap = cast(int, options["max_errors"])
    failure = operational_failure(data)
    if failure is not None:
        _raise_failure(failure, cap, schema._annotation_aliases)
    if output:
        return normalized_from_payload(data, cap)
    if operation == "estimate_workspace":
        return workspace_from_payload(data, cast(str, options["mode"]), cast(int, options["workers"]))
    if operation == "check_schema":
        return schema_report_from_payload(data, cap, schema._annotation_aliases)
    return report_from_payload(data, cap)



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
        schema, adapter, "estimate_workspace", schema._combined_estimate_workspace, options,
    ))


class _Operations:
    __slots__ = ("_schema",)

    def __init__(self, schema: lc.CompiledSchema):
        self._schema = schema


class RecordsOperations(_Operations):
    __slots__ = ()

    def validate_one(self, row: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, coerce: bool = False, summarize: bool = False) -> lc.ValidationReport:
        return cast(lc.ValidationReport, _run(
            self._schema, "records", "validate_one", self._schema._combined_validate_row,
            dict(max_errors=max_errors, memory_budget=memory_budget, coerce=coerce, summarize=summarize), row,
        ))

    def validate(self, rows: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, max_rows: int | None = None, coerce: bool = False, summarize: bool = False) -> lc.ValidationReport:
        return cast(lc.ValidationReport, _run(
            self._schema, "records", "validate", self._schema._combined_validate_rows,
            dict(max_errors=max_errors, memory_budget=memory_budget, max_rows=max_rows, coerce=coerce, summarize=summarize), rows,
        ))

    def coerce(self, rows: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, max_rows: int | None = None, summarize: bool = False) -> tuple[lc.ValidationReport, list[dict[str, object]] | None]:
        return cast(tuple[lc.ValidationReport, list[dict[str, object]] | None], _run(
            self._schema, "records", "coerce", self._schema._combined_coerce_rows,
            dict(max_errors=max_errors, memory_budget=memory_budget, max_rows=max_rows, summarize=summarize), rows,
        ))


class ArrowOperations(_Operations):
    __slots__ = ()

    def check_schema(
        self,
        metadata: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
    ) -> lc.SchemaReport:
        return cast(lc.SchemaReport, _run(
            self._schema, "arrow", "check_schema", self._schema._combined_check_schema,
            dict(max_errors=max_errors, memory_budget=memory_budget), metadata,
        ))

    def validate(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        max_batches: int | None = None,
        workers: int = 1,
        summarize: bool = False,
    ) -> lc.ValidationReport:
        return cast(lc.ValidationReport, _run(
            self._schema, "arrow", "validate", self._schema._combined_validate_many,
            dict(max_errors=max_errors, memory_budget=memory_budget, max_batches=max_batches, workers=workers, summarize=summarize), source,
        ))

    def validate_text(
        self,
        source: object,
        *,
        text_sources: dict[str, type[lc.Utf8] | type[lc.LargeUtf8]],
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        max_batches: int | None = None,
        workers: int = 1,
        summarize: bool = False,
    ) -> lc.ValidationReport:
        """Check explicitly selected Arrow text columns without materializing output."""
        return cast(lc.ValidationReport, _run(
            self._schema, "arrow", "validate_text", self._schema._combined_validate_arrow_text,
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
        memory_budget: int = 64 * 1024**2,
        workers: int = 1,
        summarize: bool = False,
    ) -> tuple[lc.ValidationReport, object | None]:
        """Return a report and an atomically validated PyArrow table, or None on findings."""
        return cast(tuple[lc.ValidationReport, object | None], _run(
            self._schema, "arrow", "coerce_text", self._schema._combined_coerce_arrow_text,
            dict(text_sources=text_sources, max_output_bytes=max_output_bytes, max_batches=max_batches, max_errors=max_errors, memory_budget=memory_budget, workers=workers, summarize=summarize), source,
        ))


class JsonOperations(_Operations):
    __slots__ = ()

    def validate(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        max_rows: int | None = None,
        coerce: bool = False,
    ) -> lc.ValidationReport:
        return cast(lc.ValidationReport, _run(
            self._schema, "json", "validate", self._schema._combined_validate_json,
            dict(max_errors=max_errors, memory_budget=memory_budget, max_rows=max_rows, coerce=coerce), source,
        ))

    def coerce(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        max_rows: int | None = None,
        large_string_cache: bool = False,
    ) -> tuple[lc.ValidationReport, list[dict[str, object]] | None]:
        return cast(tuple[lc.ValidationReport, list[dict[str, object]] | None], _run(
            self._schema, "json", "coerce", self._schema._combined_coerce_json,
            dict(max_errors=max_errors, memory_budget=memory_budget, max_rows=max_rows, large_string_cache=large_string_cache), source,
        ))

