"""Private execution strategies that bind a compiled model to one reader format.

A strategy prepares a call before any source access. Preparation either
returns an :class:`UnsupportedReason` or a :class:`Prepared` call that runs on
one acquired source. Direct routes hand the source to the native adapter
unchanged. Canonical routes first resolve input spellings, projection
policies and embedded JSON in Python, then validate the rewritten values with
the same native kernels and merge the name findings into one report.
"""

from __future__ import annotations

from functools import cache as _memo
from functools import lru_cache
import json as _json
import math
import sys
from importlib import import_module
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import repeat
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal, cast

from . import _providers
from ._adapter_protocol import ADAPTER_PROTOCOL, AdapterName
from ._canonical import Canonicalizer, Finding, JsonFormat, dumps_exact, loads_exact
from ._errors import (
    AdapterProtocolError, InvalidOptionError, JsonDocumentError, LicaniusError, LimitExceededError,
    MemoryBudgetError, ProducerError, SchemaError, UnsupportedInputError,
)
from ._execution import (
    RawData, Translator, check_data, check_metadata, check_unsupported, data_header,
    prepare_validation_report, raise_failure, workspace_usage,
)
from ._generated import DiagnosticCode, DiagnosticScope, ValidationOperation
from ._output import ARROW_TABLE_BASE, DICT_BASE, LIST_BASE, Builder, OutputBudget, arrow_batch_cost, arrow_table_cost
from ._reports import (
    DEFAULT_MAX_OUTPUT_BYTES, DEFAULT_OPTIONS, FailureCount, UnsupportedReason,
    ValidationIssue, ValidationOptions, ValidationReport, WorkspaceEstimate,
)
from ._schema import CompiledSchema, ValidationModel
from ._settings import ArrowSettings, JsonSettings, RecordsSettings
from ._types import LargeUtf8

if TYPE_CHECKING:
    from ._compiled import FieldBinding, NodeBinding, StructBinding, WireMode

Names = Literal["python", "alias"]
OperationText = Literal["validate", "normalize", "check_schema"]

DEFAULT_NORMALIZE_ROWS = 1_000_000
DEFAULT_NORMALIZE_BATCHES = 65_536
_U32 = 2**32


# ---------------------------------------------------------------------------
# Request checks shared by every reader


@dataclass(frozen=True, slots=True)
class Request:
    operation: ValidationOperation
    coerce: bool
    options: ValidationOptions
    names: Names = "python"
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES

    @property
    def cap(self) -> int:
        return self.options.max_errors

    @property
    def budget(self) -> int:
        return self.options.max_workspace_bytes

    @property
    def summarize(self) -> bool:
        return self.options.summarize


_STRICT_VALIDATE = Request(ValidationOperation.VALIDATE, False, DEFAULT_OPTIONS)
_COERCE_VALIDATE = Request(ValidationOperation.VALIDATE, True, DEFAULT_OPTIONS)
_STRICT_NORMALIZE = Request(ValidationOperation.NORMALIZE, False, DEFAULT_OPTIONS)
_COERCE_NORMALIZE = Request(ValidationOperation.NORMALIZE, True, DEFAULT_OPTIONS)


def resolve_model(model: object) -> CompiledSchema:
    if type(model) is CompiledSchema:
        return model
    if isinstance(model, type) and issubclass(model, ValidationModel) and model is not ValidationModel:
        return model.compile()
    raise InvalidOptionError("model must be a ValidationModel subclass or a CompiledSchema")


def validation_request(coerce: object, options: object) -> Request:
    """Validation has no output naming or byte limit arguments."""
    if type(coerce) is bool and (
        options is None or options is DEFAULT_OPTIONS
        or (type(options) is ValidationOptions and options.max_errors == DEFAULT_OPTIONS.max_errors
            and options.max_workspace_bytes == DEFAULT_OPTIONS.max_workspace_bytes
            and options.summarize is DEFAULT_OPTIONS.summarize)
    ):
        return _COERCE_VALIDATE if coerce else _STRICT_VALIDATE
    return request("validate", coerce, options)


def request(
    operation: object, coerce: object, options: object, *, names: object = "python",
    max_output_bytes: object = DEFAULT_MAX_OUTPUT_BYTES,
) -> Request:
    if type(operation) is ValidationOperation:
        operation = operation.value
    if type(operation) is not str or operation not in ("validate", "normalize", "check_schema"):
        raise InvalidOptionError("operation must be 'validate', 'normalize' or 'check_schema'")
    if type(coerce) is not bool:
        raise InvalidOptionError("coerce must be an exact bool")
    if options is None:
        options = DEFAULT_OPTIONS
    elif type(options) is not ValidationOptions:
        raise InvalidOptionError("options must be a ValidationOptions instance or None")
    if type(names) is not str or names not in ("python", "alias"):
        raise InvalidOptionError("names must be 'python' or 'alias'")
    if type(max_output_bytes) is not int or not 0 <= max_output_bytes <= sys.maxsize:
        raise InvalidOptionError(f"max_output_bytes must be an exact int between 0 and {sys.maxsize}")
    if options.max_errors >= _U32:
        raise InvalidOptionError("max_errors exceeds the supported u32 field and sample domain")
    if names == "python" and max_output_bytes == DEFAULT_MAX_OUTPUT_BYTES and (
        options is DEFAULT_OPTIONS or options == DEFAULT_OPTIONS
    ):
        if operation == "validate":
            return _COERCE_VALIDATE if coerce else _STRICT_VALIDATE
        if operation == "normalize":
            return _COERCE_NORMALIZE if coerce else _STRICT_NORMALIZE
    return Request(
        ValidationOperation(operation), coerce, options, cast(Names, names), max_output_bytes,
    )


# ---------------------------------------------------------------------------
# Prepared native operations


@dataclass(frozen=True, slots=True)
class _Rejected:
    feature: str
    path: tuple[str | int, ...] | None
    rule_id: str | None


def _native(
    schema: CompiledSchema, mode: WireMode, adapter: AdapterName, operation: str,
    options: Mapping[str, object],
) -> Callable[..., object] | _Rejected:
    wire = schema._wire(mode)
    key = _providers.PlanKey(adapter, ADAPTER_PROTOCOL, operation, cast(Any, tuple(sorted(options.items()))))
    return wire.plans.get(key, _build_native, wire, adapter, operation, options)


def _build_native(
    wire: object, adapter: AdapterName, operation: str, options: Mapping[str, object],
) -> Callable[..., object] | _Rejected:
    plans = wire.plans  # type: ignore[attr-defined]
    description = wire.description  # type: ignore[attr-defined]
    provider = plans.bind_adapter(_providers.adapter_for(adapter), description)
    factory = getattr(provider, operation, None)
    if factory is None:
        return _Rejected("operation", None, None)
    result = factory(description, MappingProxyType(options))
    raise_failure(result)
    rejected = check_unsupported(result)
    if rejected is not None:
        return _Rejected(*rejected)
    if not callable(result):
        raise TypeError("invalid adapter preparation result")
    return cast(Callable[..., object], result)


def _native_later(
    schema: CompiledSchema, mode: WireMode, adapter: AdapterName, operation: str,
    options: Mapping[str, object],
) -> Callable[[], Callable[..., object]]:
    """Look up a prepared native operation on first use, then reuse it."""
    @_memo
    def get() -> Callable[..., object]:
        execute = _native(schema, mode, adapter, operation, options)
        assert not isinstance(execute, _Rejected)
        return execute
    return get


def _call(execute: Callable[..., object], source: object) -> object:
    result = execute(source)
    if type(result) is dict:
        raise_failure(result)
    return result


def _check_budget(estimate: Callable[[], WorkspaceEstimate], budget: int) -> None:
    required = estimate().required_bytes
    if required is not None and required > budget:
        raise MemoryBudgetError(required, budget)


def _reason(adapter: str, operation: ValidationOperation, feature: str,
            path: tuple[str | int, ...] | None = None, rule_id: str | None = None) -> UnsupportedReason:
    return UnsupportedReason(adapter, operation, feature, path, rule_id)


# ---------------------------------------------------------------------------
# Formats and projections


def effective_formats(root: StructBinding, overrides: Mapping[tuple[str, ...], object] | None) -> dict[tuple[str, ...], object]:
    """Merge reader overrides with model defaults, keyed by Python paths."""
    if not overrides:
        return dict(_model_formats(root))
    return _merged_formats(root, overrides)


@lru_cache(maxsize=64)
def _model_formats(root: StructBinding) -> Mapping[tuple[str, ...], object]:
    """The formats a model declares; bindings are immutable, so one walk serves every call."""
    return MappingProxyType(_merged_formats(root, None))


def _merged_formats(
    root: StructBinding, overrides: Mapping[tuple[str, ...], object] | None,
) -> dict[tuple[str, ...], object]:
    formats: dict[tuple[str, ...], object] = {}

    def walk(struct: StructBinding, prefix: tuple[str, ...], depth: int) -> None:
        if depth > 16:
            return
        for binding in struct.active:
            path = (*prefix, binding.name)
            if binding.format_set and binding.format is not None:
                formats[path] = binding.format
            node: NodeBinding | None = binding.node
            while node is not None and node.kind == "list":
                node = node.item
            if node is not None and node.struct is not None:
                walk(node.struct, path, depth + 1)

    walk(root, (), 0)
    for path, fmt in (overrides or {}).items():
        target = _target(root, path)
        if fmt is None:
            formats.pop(path, None)
            continue
        if type(fmt) is not JsonFormat:
            raise InvalidOptionError(f"formats[{'.'.join(path)!r}] is not a supported format")
        node: NodeBinding | None = target.node
        while node is not None and node.kind == "list":
            node = node.item
        if target.node.kind == "scalar":
            raise InvalidOptionError(f"formats[{'.'.join(path)!r}] needs a struct or list target")
        formats[path] = fmt
    for path in formats:
        for other in formats:
            if other != path and other[:len(path)] == path:
                raise InvalidOptionError("formats target overlapping fields")
    return formats


def _target(root: StructBinding, path: tuple[str, ...]) -> FieldBinding:
    struct: StructBinding | None = root
    binding: FieldBinding | None = None
    for segment in path:
        if struct is None:
            raise InvalidOptionError(f"unknown formats field {'.'.join(path)!r}")
        binding = struct.by_name.get(segment)
        if binding is None or not binding.active:
            raise InvalidOptionError(f"unknown or excluded formats field {'.'.join(path)!r}")
        node: NodeBinding | None = binding.node
        while node is not None and node.kind == "list":
            node = node.item
        struct = node.struct if node is not None else None
    assert binding is not None
    return binding


def _mode_for(
    schema: CompiledSchema, formats: dict[tuple[str, ...], object], *, summarize: bool = False,
) -> WireMode:
    if formats:
        return "canonical"
    root = schema._binding
    if root.simple:
        return "direct"
    # Flat kernels resolve one external spelling per field. Predicate trees
    # and summaries still merge rejected names in the canonical route.
    if root.direct_ok and not schema._predicates and not summarize and all(
        item.node.kind == "scalar" for item in root.active
    ):
        try:
            schema._wire("direct")
        except SchemaError:
            return "canonical"
        return "direct"
    return "canonical"


# ---------------------------------------------------------------------------
# Report assembly


def _issue_from_finding(translator: Translator, finding: Finding, row: int) -> ValidationIssue:
    top = finding.path[0]
    return translator._make(
        DiagnosticScope.FIELD, finding.code, row, cast(str, top), finding.field_index,
        finding.path, False, **({"source_name": finding.source_name} if finding.source_name else {}),
    )


class _Findings:
    """Name and embedded findings from a canonical pass, with bounded retention.

    Counts and per-field totals are exact. Only the first ``cap`` findings and
    the first ``cap`` suppressed native paths are kept, in traversal order:
    each suppressed native missing finding is paired with a finding at the same
    path, so a native sample of ``cap`` and these prefixes give an exact merged
    prefix of ``cap``.
    """

    __slots__ = ("cap", "issues", "suppressed", "total", "suppressed_total", "counts", "suppressed_by_field")

    def __init__(self, cap: int):
        self.cap = cap
        self.issues: list[tuple[int, Finding]] = []
        self.suppressed: set[tuple[int, tuple[str | int, ...]]] = set()
        self.total = 0
        self.suppressed_total = 0
        self.counts: dict[tuple[int | None, DiagnosticCode], int] = {}
        self.suppressed_by_field: dict[int | None, int] = {}

    def add(self, row: int, canon: Canonicalizer) -> None:
        for finding in canon.findings:
            self.total += 1
            key = (finding.field_index, finding.code)
            self.counts[key] = self.counts.get(key, 0) + 1
            if len(self.issues) < self.cap:
                self.issues.append((row, finding))
        for path in canon.suppressed:
            self.suppressed_total += 1
            index = canon.root.by_name[cast(str, path[0])].index
            self.suppressed_by_field[index] = self.suppressed_by_field.get(index, 0) + 1
            if len(self.suppressed) < self.cap:
                self.suppressed.add((row, path))


class _Traversal:
    """Order issues as a row traversal visits them: declared fields in model
    order, list items by index, then unknown keys, then row-level findings."""

    __slots__ = ("root", "positions")

    def __init__(self, root: StructBinding):
        self.root = root
        self.positions: dict[int, dict[str, int]] = {}

    def _position(self, struct: StructBinding, name: str) -> int | None:
        table = self.positions.get(id(struct))
        if table is None:
            table = {binding.name: index for index, binding in enumerate(struct.active)}
            self.positions[id(struct)] = table
        return table.get(name)

    def key(self, issue: ValidationIssue) -> tuple[object, ...]:
        row = issue.row if issue.row is not None else -1
        if not issue.path:
            return (row, ((2, 0),))
        parts: list[tuple[int, int]] = []
        struct: StructBinding | None = self.root
        node: NodeBinding | None = None
        for segment in issue.path:
            if type(segment) is int:
                parts.append((0, segment))
                node = node.item if node is not None and node.kind == "list" else None
                struct = node.struct if node is not None and node.kind == "struct" else None
                continue
            position = self._position(struct, cast(str, segment)) if struct is not None else None
            if position is None:
                parts.append((1, 0))
                break
            parts.append((0, position))
            binding = struct.by_name[cast(str, segment)]  # type: ignore[union-attr]
            node = binding.node
            struct = node.struct if node is not None and node.kind == "struct" else None
        return (row, tuple(parts))


def _merged_report(
    operation: ValidationOperation, raw: RawData, translator: Translator, request: Request,
    workers: int, findings: _Findings | None,
) -> ValidationReport:
    native = translator.issues(raw.issues) if raw.issues else []
    count = raw.error_count
    summary = translator.summary(raw.summary) if raw.summary is not None else None
    if findings is not None and (findings.total or findings.suppressed_total):
        kept = [
            issue for issue in native
            if not (issue.code is DiagnosticCode.MISSING_FIELD and (issue.row, issue.path) in findings.suppressed)
        ]
        count = count - findings.suppressed_total + findings.total
        extra = [_issue_from_finding(translator, finding, row) for row, finding in findings.issues]
        # Merge in traversal order, keeping native order; a finding replaces the
        # native finding at its path, so it leads at an equal position.
        order = _Traversal(translator.root)
        merged: list[ValidationIssue] = []
        position = 0
        for issue in kept:
            key = order.key(issue)
            while position < len(extra) and order.key(extra[position]) <= key:
                merged.append(extra[position])
                position += 1
            merged.append(issue)
        merged.extend(extra[position:])
        native = merged
        if summary is not None:
            counts: dict[tuple[int | None, DiagnosticCode], int] = {
                (item.field_index, item.code): item.count for item in summary
            }
            for index, amount in findings.suppressed_by_field.items():
                key2 = (index, DiagnosticCode.MISSING_FIELD)
                counts[key2] = counts.get(key2, 0) - amount
            for key2, amount in findings.counts.items():
                counts[key2] = counts.get(key2, 0) + amount
            summary = tuple(
                FailureCount(index, translator.field_name(index), code, total)
                for (index, code), total in sorted(
                    counts.items(), key=lambda entry: (entry[0][0] is None, entry[0][0] or 0, entry[0][1].value),
                )
                if total > 0
            )
    errors = tuple(native) if findings is None else tuple(native[:request.cap])
    return ValidationReport._data(
        raw.rows, count, errors, summary if request.summarize else None,
        max_errors=request.cap, summarize=request.summarize,
        header=data_header(
            operation, workers, raw.effective if raw.rows else 0, raw.backends if raw.rows else (),
            raw.managed, raw.capacities, request.budget,
        ),
    )


def _iter_rows(source: Iterable[object]) -> Iterator[object]:
    """Pull one pass of records lazily, reporting a failing source as ProducerError."""
    if isinstance(source, (dict, str, bytes)):
        raise UnsupportedInputError("rows must be an iterable of exact dictionaries")
    opened = _providers._provider_module("records").open_rows(source)
    raise_failure(opened)
    iterator = cast(Iterator[object], opened)

    def pulls() -> Iterator[object]:
        while True:
            try:
                row = next(iterator)
            except StopIteration:
                return
            except (LicaniusError, MemoryError):
                raise
            except Exception as error:
                raise ProducerError("records source raised while producing a row") from error
            yield row

    return pulls()


def _take_rows(source: Iterable[object], limit: int | None) -> list[object]:
    """Materialize one pass of records, applying the per-pass row ceiling."""
    if type(source) is list and (limit is None or len(source) <= limit):
        return source
    rows: list[object] = []
    for row in _iter_rows(source):
        if limit is not None and len(rows) >= limit:
            raise LimitExceededError("max_rows", limit)
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# Records


@dataclass(frozen=True, slots=True)
class Prepared:
    """A supported request bound to its plan, run once per acquired source."""

    run: Callable[[object], object]
    estimate: Callable[[], WorkspaceEstimate]
    preflight: Callable[[], None] | None = None


def _preflight(
    req: Request, estimate: Callable[[], WorkspaceEstimate], output_minimum: int = 0,
) -> Callable[[], None]:
    # Successful checks depend only on the immutable prepared request.
    @_memo
    def check() -> None:
        _check_budget(estimate, req.budget)
        if req.operation is ValidationOperation.NORMALIZE and req.max_output_bytes < output_minimum:
            raise LimitExceededError("max_output_bytes", req.max_output_bytes)

    return check


_PREPARED_LIMIT = 32


def _settings_key(settings: object) -> object:
    """Settings as a hashable value: snapshot mappings compare by their items."""
    # Avoid hashing a mapping proxy (which raises on some Python versions)
    # and re-walking the dataclass for the three fixed built-in layouts.
    if type(settings) is ArrowSettings and settings.formats is None:
        text = settings.text_sources
        return settings.max_batches, settings.workers, None if text is None else tuple(text.items())
    if type(settings) is RecordsSettings and settings.formats is None:
        return settings.max_rows
    if type(settings) is JsonSettings and settings.formats is None:
        return settings.max_rows, settings.large_string_cache
    try:
        hash(settings)
    except TypeError:
        pass
    else:
        return settings
    values = getattr(settings, "__dict__", None)
    if type(values) is not dict:
        return settings
    return tuple(
        (name, (MappingProxyType, tuple(value.items())) if type(value) is MappingProxyType else value)
        for name, value in values.items()
    )


def _prepare_operation(
    schema: CompiledSchema, adapter: AdapterName, settings: object, req: Request, single: bool,
) -> Prepared | UnsupportedReason:
    if adapter == "records":
        return prepare_records(schema, settings, req, single=single)
    if adapter == "json":
        return prepare_json(schema, settings, req)
    return prepare_arrow(schema, settings, req)


def cached_prepare(
    schema: CompiledSchema, adapter: AdapterName, settings: object, req: Request, single: bool,
    defaults: object,
) -> Prepared | UnsupportedReason:
    """Reuse an operation on this schema without creating a closure on cache hits."""
    key: object
    if req is _STRICT_VALIDATE and settings is defaults:
        # Only the built-in immutable defaults use this key. One record
        # and a source of records have different input contracts.
        key = "record" if single else adapter
    elif settings is defaults and req.options is DEFAULT_OPTIONS:
        # The two immutable defaults are implied. Keep every variable part
        # of the request, including the output projection and byte ceiling.
        key = (adapter, single, req.operation, req.coerce, req.names, req.max_output_bytes)
    else:
        key = (adapter, single, type(settings), _settings_key(settings), req)
    cache = schema._prepared
    try:
        prepared = cache.get(key)
    except TypeError:
        return _prepare_operation(schema, adapter, settings, req, single)
    if prepared is None:
        prepared = _prepare_operation(schema, adapter, settings, req, single)
        if len(cache) >= _PREPARED_LIMIT:
            cache.pop(next(iter(cache)), None)
        cache[key] = prepared
    return cast("Prepared | UnsupportedReason", prepared)


def _estimate(
    schema: CompiledSchema, mode: WireMode, adapter: AdapterName, options: dict[str, object],
    workers: int, ordered: bool = False,
) -> Callable[[], WorkspaceEstimate]:
    @_memo
    def estimate() -> WorkspaceEstimate:
        execute = _native(schema, mode, adapter, "estimate_workspace", options)
        if isinstance(execute, _Rejected):
            return WorkspaceEstimate(None, (), "unknown", workers, 1, ())
        data = execute()
        raise_failure(data)
        if type(data) is not dict or data.get("kind") != "estimate":
            raise TypeError("invalid workspace estimate")
        label = cast(str, data["estimate"])
        return WorkspaceEstimate(
            cast(int, data["required_bytes"]), cast("tuple[tuple[str, int], ...]", data["capacities"]),
            label, workers, cast(int, data["effective_workers_upper_bound"]),
            _assumptions(cast(str, options["mode"]), workers, label, ordered),
        )
    return estimate


def _assumptions(mode: str, workers: int, estimate: str, ordered: bool) -> tuple[str, ...]:
    if mode.startswith("json"):
        return ("Native JSON scanning is serial",)
    if not mode.startswith("arrow"):
        return ("Python record traversal is serial",)
    if ordered:
        return ("Ordered dataset validation is serial for every requested worker count",)
    if estimate == "exact_for_nested_serial_traversal":
        return ("Nested Arrow traversal is serial for every requested worker count",)
    if workers == 1:
        return ("One requested Arrow partition",)
    return (
        "Reserve for the requested maximum before Arrow export",
        "Effective Arrow partitions depend on host availability and per-batch work",
    )


def prepare_records(
    schema: CompiledSchema, settings: object, req: Request, *, single: bool,
) -> Prepared | UnsupportedReason:
    adapter: AdapterName = "records"
    op = req.operation
    if op is ValidationOperation.CHECK_SCHEMA:
        return _reason(adapter, op, "check_schema")
    if schema._dataset_rules:
        rule = schema._dataset_rules[0]
        return _reason(adapter, op, "ordered_dataset", rule_id=getattr(rule, "rule_id", None) or getattr(rule, "id", None))
    formats = effective_formats(schema._binding, getattr(settings, "formats", None))
    if req.summarize and formats:
        return _reason(adapter, op, "embedded_summary")
    mode = _mode_for(schema, formats, summarize=req.summarize)
    root = schema._binding
    max_rows = getattr(settings, "max_rows", None)
    normalize = op is ValidationOperation.NORMALIZE
    row_limit = max_rows if max_rows is not None or not normalize else DEFAULT_NORMALIZE_ROWS
    validate_options = {
        "max_errors": req.cap, "memory_budget": req.budget, "max_rows": None,
        "coerce": req.coerce, "summarize": req.summarize,
    }
    check = _native(schema, mode, adapter, "validate", validate_options)
    if isinstance(check, _Rejected):
        return _reason(adapter, op, check.feature, check.path, check.rule_id)
    coerce_options: dict[str, object] = {
        "max_errors": req.cap, "memory_budget": req.budget, "max_rows": None, "summarize": req.summarize,
    }
    if (
        normalize and not single and mode == "direct" and len(root.active) == 1
        and not schema._predicates and _providers._records_repeat_output(strict=not req.coerce)
    ):
        binding = root.active[0]
        name = binding.alias if req.names == "alias" and binding.alias is not None else binding.name
        if binding.node.kind == "scalar" and binding.key(mode) == name:
            coerce_options["repeat_limit"] = req.max_output_bytes
            if not req.coerce:
                coerce_options["strict"] = True
    normalizer: Callable[..., object] | None = None
    if normalize and (req.coerce or "strict" in coerce_options):
        prepared = _native(schema, mode, adapter, "coerce", coerce_options)
        if isinstance(prepared, _Rejected):
            return _reason(adapter, op, prepared.feature, prepared.path, prepared.rule_id)
        normalizer = prepared
    estimate_mode = "rows_output" if normalize and req.coerce else ("rows_coerce" if req.coerce else "rows")
    estimate = _estimate(
        schema, mode, adapter,
        {"mode": estimate_mode, "max_errors": req.cap, "summarize": req.summarize}, 1,
    )
    translator = Translator(root, mode)
    # A scan streams rows, canonical ones included: the kernel reserves
    # workspace before its first pull and applies the row ceiling. Strict
    # normalization charges as rows arrive for one-pass and rewritten
    # inputs. Exact lists can use the whole-list builder after validation.
    growing = normalize and not req.coerce and not single
    streaming = (not normalize or growing) and not single
    # Coercing normalization needs every row in hand for the kernel. A one-pass
    # source is pulled lazily, charging each record's least output cost before
    # the next pull; an exact list needs no pull, and its output is charged
    # exactly once the kernel has found it valid.
    pulling = normalize and req.coerce and not single
    ceiling = row_limit if growing else max_rows
    validate_now = _native_later(schema, mode, adapter, "validate", {
        **validate_options, "max_errors": req.cap, "max_rows": ceiling if streaming else None,
    })

    if streaming and not normalize and not req.summarize and mode != "canonical":
        direct_report = prepare_validation_report(translator, req.cap, 1, req.budget)

        # The support check already prepared the unbounded row request.
        scan_rows = check if ceiling is None else validate_now()

        def scan(source: object) -> ValidationReport:
            return direct_report(_call(scan_rows, source))

        return Prepared(scan, estimate, _preflight(req, estimate))

    direct = (
        prepare_validation_report(translator, req.cap, 1, req.budget, summarize=req.summarize, operation=op)
        if normalize and mode != "canonical" else None
    )

    def finish(data: object, findings: _Findings | None) -> ValidationReport:
        if direct is not None:
            return direct(data)
        return _merged_report(op, check_data(data, req.cap, 1), translator, req, 1, findings)

    def run(source: object) -> object:
        charging = pulling and type(source) is not list
        if single:
            rows: Iterable[object] = [source]
        elif streaming:
            rows = (
                _iter_rows(cast(Iterable[object], source))
                if type(source) is not list and (mode == "canonical" or growing)
                else cast(Iterable[object], source)
            )
        elif charging:
            rows = _iter_rows(cast(Iterable[object], source))
        else:
            rows = _take_rows(cast(Iterable[object], source), row_limit)
        findings: _Findings | None = None
        failure: list[BaseException] = []
        # The output limit, once crossed. Findings in the records read so far
        # take precedence: a list is validated in full, and a one-pass source
        # stops at the record that crossed the limit.
        limited: list[LimitExceededError] = []
        pullable = type(source) is not list
        if mode == "canonical":
            canon = Canonicalizer(root, formats)
            findings = _Findings(req.cap)
            tracked = findings

            def rewrite(items: Iterable[object]) -> Iterator[object]:
                for index, row in enumerate(items):
                    try:
                        value = canon.row(row)
                    except BaseException as error:
                        failure.append(error)
                        raise
                    if canon.findings or canon.suppressed:
                        tracked.add(index, canon)
                    yield value

            rows = rewrite(rows) if streaming or charging else list(rewrite(rows))
        built: list[dict[str, object]] = []
        # A direct exact list needs no provisional Python generator. Retain
        # the streaming path for early limits so error precedence is unchanged.
        batch = (
            growing and type(rows) is list and row_limit is not None
            and len(rows) <= row_limit and req.max_output_bytes >= LIST_BASE
        )
        if growing and not batch:
            builder = Builder(mode, req.names, OutputBudget(req.max_output_bytes))
            builder.budget.charge(LIST_BASE)
            building = True

            def provisional(items: Iterable[object]) -> Iterator[object]:
                # Charge each record before keeping it, so the output ceiling
                # stops the pass before another pull. A record the builder
                # cannot shape is invalid; stop building and let the kernel
                # report it.
                nonlocal building
                for row in items:
                    if building:
                        try:
                            built.append(builder.record_growth(row, root))
                        except LimitExceededError as error:
                            limited.append(error)
                            building = False
                            built.clear()
                        except MemoryError as error:
                            failure.append(error)
                            raise
                        except Exception:
                            building = False
                            built.clear()
                    yield row
                    if limited and pullable:
                        return

            rows = provisional(rows)
        if charging:
            least = Builder(mode, req.names, OutputBudget(req.max_output_bytes))
            least.budget.charge(LIST_BASE)
            estimating = True
            taken: list[object] = []
            for row in rows:
                if row_limit is not None and len(taken) >= row_limit:
                    raise LimitExceededError("max_rows", row_limit)
                if estimating:
                    try:
                        least.coerced_growth(row, root)
                    except LimitExceededError as error:
                        limited.append(error)
                        estimating = False
                    except MemoryError:
                        raise
                    except Exception:
                        # A record the builder cannot shape is invalid; the
                        # kernel reports it.
                        estimating = False
                taken.append(row)
                if limited:
                    break
            rows = taken
        if normalizer is not None and (req.coerce or batch):
            result = _call(normalizer, rows)
            if type(result) is not tuple or len(result) != 2:
                raise TypeError("invalid normalization result")
            data, output = result
            report = finish(data, findings)
            if not report.valid:
                return report, None
            if limited:
                raise limited[0]
            if type(output) is tuple:
                # A provider that accepts repeat_limit can return a fully
                # charged list with the requested keys and independent rows.
                if (
                    "repeat_limit" not in coerce_options or len(output) != 1
                    or type(output[0]) is not list or len(output[0]) != report.rows_examined
                ):
                    raise AdapterProtocolError("invalid materialized records")
                return report, output[0]
            values = cast(list[object], output)
            # The kernel returns a record it did not change as the caller's own object.
            # Predicate plans traverse a logical tree and can preserve source
            # key order. Let the general builder project them in model order.
            sources = (
                cast(list[object], rows)
                if not schema._predicates and type(rows) is list and type(values) is list else None
            )
        else:
            # A direct scan lets the native kernel reserve workspace before the
            # first pull and apply the one-extra-pull row ceiling itself.
            try:
                result = _call(validate_now(), rows)
            except Exception:
                if failure:
                    raise failure[0] from None
                raise
            report = finish(result, findings)
            if not normalize:
                return report
            if not report.valid:
                return report, None
            if limited:
                raise limited[0]
            if growing and not batch:
                if not building:
                    raise TypeError("the output builder rejected a record the kernel accepted")
                return report, built
            values = cast(list[object], rows)
            # A validated single field is already in declaration order.
            # The builder still checks names, flatness and the output bound
            # before using the same detachment path as unchanged conversions.
            sources = values if batch and len(root.active) == 1 else None
        builder = Builder(mode, req.names, OutputBudget(req.max_output_bytes), sources=sources)
        if single:
            return report, builder.struct(values[0], root)
        return report, builder.records(values, root)

    return Prepared(run, estimate, _preflight(req, estimate, DICT_BASE if single else LIST_BASE))


# ---------------------------------------------------------------------------
# JSON


def _scan_json_limits(schema: CompiledSchema, req: Request, source: bytes) -> None:
    """Run the native scanner over a document only for its limits and framing.

    The direct plan reads every member, skipping unknown ones with the same
    token, depth and record limits; its findings are discarded, since the
    canonical pass reports names. Limits and malformed input raise.
    """
    try:
        schema._wire("direct")
    except SchemaError:
        return
    scan = _native(schema, "direct", "json", "validate", {
        "max_errors": 0, "memory_budget": req.budget, "max_rows": None, "coerce": False,
    })
    if isinstance(scan, _Rejected):
        return
    _call(scan, source)


def prepare_json(schema: CompiledSchema, settings: object, req: Request) -> Prepared | UnsupportedReason:
    adapter: AdapterName = "json"
    op = req.operation
    if op is ValidationOperation.CHECK_SCHEMA:
        return _reason(adapter, op, "check_schema")
    if schema._dataset_rules:
        rule = schema._dataset_rules[0]
        return _reason(adapter, op, "ordered_dataset", rule_id=getattr(rule, "rule_id", None) or getattr(rule, "id", None))
    if req.summarize:
        return _reason(adapter, op, "json_summary")
    formats = effective_formats(schema._binding, getattr(settings, "formats", None))
    if formats:
        return _reason(adapter, op, "embedded_format", path=next(iter(formats)))
    mode = _mode_for(schema, formats)
    root = schema._binding
    normalize = op is ValidationOperation.NORMALIZE
    max_rows = getattr(settings, "max_rows", None)
    row_limit = max_rows if max_rows is not None or not normalize else DEFAULT_NORMALIZE_ROWS
    nested = schema._wire(mode).description.nested_tree is not None
    cache = bool(getattr(settings, "large_string_cache", False)) and nested and normalize
    validate_options = {"max_errors": req.cap, "memory_budget": req.budget, "max_rows": row_limit, "coerce": req.coerce}
    # The kernel checks the least output it builds against the ceiling, so a
    # large result stops before it is complete; the copy below is exact.
    coerce_options = {"max_errors": req.cap, "memory_budget": req.budget, "max_rows": row_limit,
                      "large_string_cache": cache, "max_output_bytes": req.max_output_bytes}
    check = _native(schema, mode, adapter, "validate", validate_options)
    if isinstance(check, _Rejected):
        return _reason(adapter, op, check.feature, check.path, check.rule_id)
    if normalize:
        coerce = _native(schema, mode, adapter, "coerce", coerce_options)
        if isinstance(coerce, _Rejected):
            return _reason(adapter, op, coerce.feature, coerce.path, coerce.rule_id)
    estimate_mode = "json_output" if normalize else ("json_coerce" if req.coerce else "json")
    estimate = _estimate(
        schema, mode, adapter,
        {"mode": estimate_mode, "max_errors": req.cap, "large_string_cache": cache}, 1,
    )
    translator = Translator(root, mode)
    validate_now = _native_later(schema, mode, adapter, "validate", {**validate_options, "max_errors": req.cap})
    produce_now = _native_later(schema, mode, adapter, "coerce", coerce_options) if normalize else None

    if not normalize and mode != "canonical":
        direct_report = prepare_validation_report(translator, req.cap, 1, req.budget)

        def scan(source: object) -> ValidationReport:
            if type(source) is not bytes:
                raise UnsupportedInputError("JSON source must be exact bytes")
            return direct_report(_call(check, source))

        return Prepared(scan, estimate, _preflight(req, estimate))

    def run(source: object) -> object:
        if type(source) is not bytes:
            raise UnsupportedInputError("JSON source must be exact bytes")
        data = source
        findings: _Findings | None = None
        if mode == "canonical":
            # Enforce the parser limits on the original document, discarded and
            # misspelled members included, before decoding it in Python.
            _scan_json_limits(schema, req, source)
            try:
                decoded = loads_exact(source)
            except (JsonDocumentError, ValueError, RecursionError):
                # Let the native scanner report the document error and its offset.
                decoded = None
            if type(decoded) is list:
                if row_limit is not None and len(decoded) > row_limit:
                    raise LimitExceededError("max_rows", row_limit)
                canon = Canonicalizer(root, formats)
                findings = _Findings(req.cap)
                rewritten = []
                for index, row in enumerate(decoded):
                    rewritten.append(canon.row(row))
                    if canon.findings or canon.suppressed:
                        findings.add(index, canon)
                data = dumps_exact(rewritten).encode("utf-8")
        cap = req.cap
        def validated() -> ValidationReport:
            return _merged_report(op, check_data(_call(validate_now(), data), cap, 1), translator, req, 1, findings)

        if not normalize:
            return validated()
        if not req.coerce:
            # Strict normalization: the conversion pass alone would accept text for numbers.
            report = validated()
            if not report.valid:
                return report, None
        assert produce_now is not None
        try:
            result = _call(produce_now(), data)
        except LimitExceededError as error:
            # Findings take precedence over the output ceiling.
            if error.limit_name == "max_output_bytes" and req.coerce:
                report = validated()
                if not report.valid:
                    return report, None
            raise
        if type(result) is not tuple or len(result) != 2:
            raise TypeError("invalid normalization result")
        # The output pass reserves the normalization workspace; report that pass.
        produced = check_data(result[0], cap, 1)
        report = _merged_report(op, produced, translator, req, 1, findings)
        if not report.valid:
            if not req.coerce:
                raise TypeError("invalid normalization result")
            return report, None
        if result[1] is None or produced.error_count:
            raise TypeError("invalid normalization result")
        # The parser built these records for this call; they need no copy.
        builder = Builder(mode, req.names, OutputBudget(req.max_output_bytes), fresh=True)
        return report, builder.records(cast(list[object], result[1]), root)

    return Prepared(run, estimate, _preflight(req, estimate, LIST_BASE))


# ---------------------------------------------------------------------------
# Arrow


def _pyarrow() -> object:
    try:
        pyarrow = import_module("pyarrow")
    except ModuleNotFoundError as error:
        raise ImportError("Arrow normalization requires pyarrow; install licanius[arrow]") from error
    return pyarrow


@lru_cache(maxsize=64)
def _active_keys(root: StructBinding, mode: WireMode) -> tuple[frozenset[str], tuple[str, ...], tuple[str, ...]]:
    """Active Python names, then the active names and their keys in field order."""
    names = tuple(binding.name for binding in root.active)
    return frozenset(names), names, tuple(binding.key(mode) for binding in root.active)


@lru_cache(maxsize=64)
def _arrow_names_supported(root: StructBinding) -> tuple[str | int, ...] | None:
    """Return the first nested path that needs canonical renaming, if any."""
    def nested(struct: StructBinding, path: tuple[str | int, ...]) -> tuple[str | int, ...] | None:
        for binding in struct.active:
            node: NodeBinding | None = binding.node
            while node is not None and node.kind == "list":
                node = node.item
            if node is not None and node.struct is not None:
                if not node.struct.direct_ok:
                    return (*path, binding.name)
                found = nested(node.struct, (*path, binding.name))
                if found is not None:
                    return found
        return None
    return nested(root, ())


class _ArrowBinding:
    """Top-level column renaming for one supplied Arrow schema."""

    __slots__ = ("indices", "names", "issues", "source_names")

    def __init__(self, root: StructBinding, columns: list[str]):
        self.indices: list[int] = []
        self.names: list[str] = []
        self.issues: list[tuple[DiagnosticCode, FieldBinding, str, int]] = []
        self.source_names: dict[str, str] = {}
        seen: dict[str, int] = {}
        for index, name in enumerate(columns):
            entry = root.lookup.get(name)
            if entry is None:
                if root.extra != "ignore":
                    self.indices.append(index)
                    self.names.append(name)
                continue
            binding, python_of_alias = entry
            if not binding.active:
                if (binding.if_present or root.extra) != "ignore":
                    self.indices.append(index)
                    self.names.append(name)
                continue
            if python_of_alias and not binding.allow_name:
                self.issues.append((DiagnosticCode.FORBIDDEN_NAME, binding, name, index))
                continue
            if binding.name in seen:
                self.issues.append((DiagnosticCode.DUPLICATE_FIELD, binding, name, index))
                continue
            seen[binding.name] = index
            key = binding.key("direct")
            self.indices.append(index)
            self.names.append(key)
            self.source_names[key] = name


def _arrow_schema(pa: object, source: object) -> object:
    if isinstance(source, pa.Schema):  # type: ignore[attr-defined]
        return source
    schema = getattr(source, "schema", None)
    if schema is not None and isinstance(schema, pa.Schema):  # type: ignore[attr-defined]
        return schema
    try:
        bound = _providers._provider_module("arrow").bind_protocol(source, "__arrow_c_schema__")
        if bound is not None:
            return pa.Schema._import_from_c_capsule(bound[0]())  # type: ignore[attr-defined]
    except (LicaniusError, MemoryError):
        raise
    except Exception as error:
        raise ProducerError("Arrow producer or export callback failed") from error
    raise InvalidOptionError("Arrow metadata must be a pyarrow.Schema or expose __arrow_c_schema__")


class _ArrowArraySource:
    """Forward a bound C Data export to native validation."""

    __slots__ = ("__arrow_c_array__",)

    def __init__(self, export: object) -> None:
        self.__arrow_c_array__ = export


def _arrow_reader(pa: object, source: object, *, keep_array: bool = False) -> object:
    """Open a batch reader, or leave a C Data export for the native scan."""
    if isinstance(source, pa.RecordBatchReader):  # type: ignore[attr-defined]
        return source
    if isinstance(source, pa.Table):  # type: ignore[attr-defined]
        return pa.RecordBatchReader.from_batches(source.schema, source.to_batches())  # type: ignore[attr-defined]
    if isinstance(source, pa.RecordBatch):  # type: ignore[attr-defined]
        return pa.RecordBatchReader.from_batches(source.schema, [source])  # type: ignore[attr-defined]
    bind = _providers._provider_module("arrow").bind_protocol
    try:
        # Match native acquisition by requesting no schema. The capsule import
        # accepts exporters with either the current or the older no-arg hook.
        export_stream = bind(source, "__arrow_c_stream__")
        if export_stream is not None:
            return pa.RecordBatchReader._import_from_c_capsule(export_stream[0]())  # type: ignore[attr-defined]
        export_array = bind(source, "__arrow_c_array__")
        if export_array is not None:
            if keep_array:
                return _ArrowArraySource(export_array[0])
            schema_capsule, array_capsule = export_array[0]()
            batch = pa.RecordBatch._import_from_c_capsule(schema_capsule, array_capsule)  # type: ignore[attr-defined]
            return pa.RecordBatchReader.from_batches(batch.schema, [batch])  # type: ignore[attr-defined]
    except (LicaniusError, MemoryError):
        raise
    except Exception as error:
        raise ProducerError("Arrow producer or export callback failed") from error
    raise UnsupportedInputError("source implements neither __arrow_c_stream__ nor __arrow_c_array__")


def _check_arrow_output(output: object, limit: int) -> None:
    """Check a known minimum charge or the cost of the completed table."""
    cost = output if type(output) is int else arrow_table_cost(output)
    if cost > limit:
        raise LimitExceededError("max_output_bytes", limit)


def _arrow_output_minimum(root: StructBinding, names: Names) -> int:
    """Table and projected name charges that do not depend on the source."""
    total = ARROW_TABLE_BASE
    pending = [root]
    while pending:
        for binding in pending.pop().active:
            name = binding.alias if names == "alias" and binding.alias is not None else binding.name
            total += len(name.encode("utf-8"))
            node = binding.node
            while node.item is not None:
                # Arrow's list value-field names come from the source schema.
                node = node.item
            if node.struct is not None:
                pending.append(node.struct)
    return total


def _schema_finding_bound(arrow_schema: object, root: StructBinding) -> int:
    """An upper bound on metadata findings: two per Arrow node or model node."""
    def arrow_nodes(data_type: object, depth: int) -> int:
        if depth > 64:
            return 0
        value_field = getattr(data_type, "value_field", None)
        if value_field is not None:
            # A list type also reports its value as a field; count it once.
            return 1 + arrow_nodes(value_field.type, depth + 1)
        count = 0
        for index in range(getattr(data_type, "num_fields", 0)):
            count += 1 + arrow_nodes(data_type.field(index).type, depth + 1)  # type: ignore[attr-defined]
        return count

    def model_nodes(struct: StructBinding, depth: int) -> int:
        if depth > 64:
            return 0
        count = 0
        for binding in struct.active:
            count += 1
            node: NodeBinding | None = binding.node
            while node is not None and node.kind == "list":
                count += 1
                node = node.item
            if node is not None and node.struct is not None:
                count += model_nodes(node.struct, depth + 1)
        return count

    nodes = 0
    for field in arrow_schema:  # type: ignore[attr-defined]
        nodes += 1 + arrow_nodes(field.type, 0)
    return min(2 * (nodes + model_nodes(root, 0)) + 1, _U32 - 1)


def _rename_type(pa: object, data_type: object, node: NodeBinding, names: Names, mode: WireMode) -> object:
    types = pa.types  # type: ignore[attr-defined]
    if node.kind == "struct" and node.struct is not None and types.is_struct(data_type):
        by_key = node.struct.wire_names(mode)
        fields = []
        for index in range(data_type.num_fields):  # type: ignore[attr-defined]
            child = data_type.field(index)  # type: ignore[attr-defined]
            binding = by_key.get(child.name)
            if binding is None:
                fields.append(child)
                continue
            out = binding.alias if names == "alias" and binding.alias is not None else binding.name
            fields.append(child.with_name(out).with_type(_rename_type(pa, child.type, binding.node, names, mode)))
        return pa.struct(fields)  # type: ignore[attr-defined]
    if node.kind == "list" and node.item is not None:
        for check, build in (
            (types.is_list, pa.list_), (types.is_large_list, pa.large_list),  # type: ignore[attr-defined]
        ):
            if check(data_type):
                value = data_type.value_field  # type: ignore[attr-defined]
                return build(value.with_type(_rename_type(pa, value.type, node.item, names, mode)))
        if types.is_fixed_size_list(data_type):
            value = data_type.value_field  # type: ignore[attr-defined]
            return pa.list_(value.with_type(_rename_type(pa, value.type, node.item, names, mode)), data_type.list_size)  # type: ignore[attr-defined]
    return data_type


def _project_arrow(pa: object, table: object, root: StructBinding, mode: WireMode, names: Names) -> object:
    """Select active columns in model order and name them for the output mode."""
    schema = table.schema  # type: ignore[attr-defined]
    # Native text conversion and in-memory assembly already produce a
    # fresh table. Keep it when the full projection would be an identity.
    if schema.metadata is None and len(schema) == len(root.active) and all(
        binding.node.kind == "scalar"
        and binding.key(mode) == name
        and (binding.alias if names == "alias" and binding.alias is not None else binding.name) == name
        for binding, name in zip(root.active, schema.names)
    ):
        return table
    by_key = root.wire_names(mode)
    positions = {schema.field(index).name: index for index in range(len(schema))}
    columns = []
    fields = []
    for binding in root.active:
        key = binding.key(mode)
        index = positions[key]
        source_field = schema.field(index)
        out = binding.alias if names == "alias" and binding.alias is not None else binding.name
        data_type = _rename_type(pa, source_field.type, by_key[key].node, names, mode)
        column = table.column(index)  # type: ignore[attr-defined]
        if data_type != source_field.type:
            # Renaming changes only field names, so view each chunk zero-copy.
            # A cast would match struct children by name and drop their values.
            column = pa.chunked_array(  # type: ignore[attr-defined]
                [chunk.view(data_type) for chunk in column.chunks], type=data_type,
            )
        columns.append(column)
        fields.append(source_field.with_name(out).with_type(data_type))
    return pa.Table.from_arrays(columns, schema=pa.schema(fields))  # type: ignore[attr-defined]


def prepare_arrow(
    schema: CompiledSchema, settings: object, req: Request, *, metadata: bool = False,
) -> Prepared | UnsupportedReason:
    adapter: AdapterName = "arrow"
    op = req.operation
    root = schema._binding
    formats = effective_formats(root, getattr(settings, "formats", None))
    if formats:
        return _reason(adapter, op, "arrow_embedded_format", path=next(iter(formats)))
    nested_path = _arrow_names_supported(root)
    if nested_path is not None:
        return _reason(adapter, op, "arrow_nested_alias", path=nested_path)
    # Arrow always validates with native names. The native schema matcher
    # reports a rejected top-level Python name as forbidden_name for any
    # source, so a direct binding needs no Python pass. Other bindings map
    # accepted spellings to native names in Python first.
    mode: WireMode = "direct"
    rebind = not root.direct_ok
    workers = cast(int, getattr(settings, "workers", 1))
    max_batches = getattr(settings, "max_batches", None)
    normalize = op is ValidationOperation.NORMALIZE
    batch_limit = max_batches if max_batches is not None or not normalize else DEFAULT_NORMALIZE_BATCHES
    text = getattr(settings, "text_sources", None)
    layouts: tuple[tuple[str, str], ...] | None = None
    if req.coerce:
        if not text:
            raise InvalidOptionError("coerce=True on an Arrow reader requires text_sources")
        names, ordered_names, ordered_keys = _active_keys(root, mode)
        if not names.issuperset(text):
            raise InvalidOptionError("unknown text source field")
        # Settings snapshot the descriptor classes; the adapter takes layout
        # names, in field order. Wide schemas name thousands of columns.
        descriptors = list(map(text.get, ordered_names))
        keys: Iterable[str] = ordered_keys
        if None in descriptors:
            keys = [key for key, descriptor in zip(ordered_keys, descriptors) if descriptor is not None]
            descriptors = [descriptor for descriptor in descriptors if descriptor is not None]
        large = {LargeUtf8: "LargeUtf8"}
        layouts = tuple(zip(keys, map(large.get, descriptors, repeat("Utf8"))))
    ordered = bool(schema._dataset_rules)
    common = {"max_errors": req.cap, "memory_budget": req.budget}
    if metadata:
        if req.coerce and ordered:
            return _reason(adapter, op, "ordered_dataset_text")
        execute = _native(schema, mode, adapter, "check_schema", common)
    elif req.coerce:
        options = {**common, "max_batches": batch_limit, "workers": workers, "summarize": req.summarize,
                   "text_sources": layouts}
        if normalize:
            options["max_output_bytes"] = req.max_output_bytes
            execute = _native(schema, mode, adapter, "coerce_text", options)
        else:
            execute = _native(schema, mode, adapter, "validate_text", options)
    else:
        options = {**common, "max_batches": batch_limit, "workers": workers,
                   "summarize": req.summarize}
        execute = _native(schema, mode, adapter, "validate", options)
    if isinstance(execute, _Rejected):
        return _reason(adapter, op, execute.feature, execute.path, execute.rule_id)
    # An unsupported request is reported without PyArrow; supported work that
    # builds tables or renames columns needs it before touching the source.
    if normalize or rebind or (metadata and req.coerce):
        _pyarrow()
    estimate_options: dict[str, object] = {"max_errors": req.cap, "workers": workers, "summarize": req.summarize,
                                           "mode": "arrow", "text_sources": None}
    if req.coerce and not metadata:
        estimate_options.update(mode="arrow_text_output" if normalize else "arrow_text", text_sources=layouts)
    estimate = _estimate(schema, mode, adapter, estimate_options, workers, ordered)

    shared_translator = Translator(root, mode)
    direct_report = None
    if not (metadata or normalize or rebind):
        direct_report = prepare_validation_report(
            shared_translator, req.cap, workers, req.budget, summarize=req.summarize, arrow=True,
        )
    # The schema bound may raise the cap for a particular source. Only the
    # common case with the requested cap has fixed pre-check options.
    precheck_budget = 1 << 30
    precheck = _native_later(schema, mode, adapter, "check_schema", {
        "max_errors": req.cap, "memory_budget": precheck_budget,
    }) if req.summarize else None

    def translator(source_names: dict[str, str] | None = None) -> Translator:
        # The plain translator keeps its issue templates across calls.
        if not source_names:
            return shared_translator
        return Translator(root, mode, source_names=source_names)

    aliases = schema._wire(mode).description.annotation_aliases

    def bind(arrow_schema: object) -> _ArrowBinding:
        return _ArrowBinding(root, list(arrow_schema.names))  # type: ignore[attr-defined]

    def renamed_schema(pa: object, arrow_schema: object, names: _ArrowBinding) -> object:
        return pa.schema([  # type: ignore[attr-defined]
            arrow_schema.field(index).with_name(name)  # type: ignore[attr-defined]
            for index, name in zip(names.indices, names.names)
        ])

    def name_issues(names: _ArrowBinding) -> tuple[list[ValidationIssue], frozenset[int]]:
        """Schema findings from binding, and the fields whose column they removed."""
        tr = translator()
        issues = []
        replaced: set[int] = set()
        for code, binding, source_name, index in names.issues:
            assert binding.index is not None
            issues.append(tr._make(
                DiagnosticScope.SCHEMA, code, None, binding.name, binding.index, (binding.name,), False,
                source_name=source_name, source_index=index,
            ))
            if code is DiagnosticCode.FORBIDDEN_NAME and binding.key(mode) not in names.source_names:
                replaced.add(binding.index)
        return issues, frozenset(replaced)

    def summarize_issues(tr: Translator, issues: Iterable[ValidationIssue]) -> tuple[FailureCount, ...]:
        counts: dict[tuple[int | None, DiagnosticCode], int] = {}
        for issue in issues:
            group = (issue.field_index, issue.code)
            counts[group] = counts.get(group, 0) + 1
        return tuple(
            FailureCount(index, tr.field_name(index), code, total)
            for (index, code), total in sorted(
                counts.items(), key=lambda entry: (entry[0][0] is None, entry[0][0] or 0, entry[0][1].value)
            )
        )

    def metadata_report(
        arrow_schema: object, extra: Sequence[ValidationIssue] = (), replaced: frozenset[int] = frozenset(),
        source_names: dict[str, str] | None = None, budget: int | None = None,
        text: tuple[tuple[str, str], ...] | None = None,
    ) -> ValidationReport | None:
        """Check metadata with a cap derived from the schema size.

        Every schema finding is bounded by the schema, so the native check can
        retain them all for exact summaries. A field whose column was removed by
        name binding or text selection yields exactly one native missing finding,
        which is replaced: retaining ``cap + replaced`` findings keeps the detail
        prefix exact without summaries.
        """
        tr = translator(source_names)
        try:
            pa_module: object | None = _pyarrow()
        except ImportError:
            pa_module = None
        measured = pa_module is not None and isinstance(arrow_schema, pa_module.Schema)  # type: ignore[attr-defined]
        if pa_module is not None and not measured and (text or req.summarize):
            # Text selection and exact summaries need the schema itself; import
            # a capsule once and let the native check read the result.
            arrow_schema = _arrow_schema(pa_module, arrow_schema)
            measured = True
        checked = arrow_schema
        replaced_all = set(replaced)
        text_issues: list[ValidationIssue] = []
        text_keys = dict(text or ())
        if text_keys:
            pa = _pyarrow()
            names = list(checked.names)  # type: ignore[attr-defined]
            for binding in root.active:
                key = binding.key(mode)
                layout = text_keys.get(key)
                if layout is None or key not in names:
                    continue
                assert binding.index is not None
                index = names.index(key)
                replaced_all.add(binding.index)
                actual = checked.field(index).type  # type: ignore[attr-defined]
                wanted = pa.string() if layout == "Utf8" else pa.large_string()  # type: ignore[attr-defined]
                if actual != wanted:
                    text_issues.append(tr._make(
                        DiagnosticScope.SCHEMA, DiagnosticCode.PHYSICAL_TYPE, None, binding.name, binding.index,
                        (binding.name,), False, source_name=(source_names or {}).get(key, key),
                        source_index=index, expected_type=str(wanted), actual_type=str(actual),
                    ))
            checked = pa.schema([  # type: ignore[attr-defined]
                checked.field(index) for index, name in enumerate(names) if name not in text_keys  # type: ignore[attr-defined]
            ])
        if not measured:
            # An opaque schema is not measured; retain the requested prefix and
            # require completeness for a summary below.
            native_cap = min(req.cap + len(replaced_all), _U32 - 1)
        else:
            bound = _schema_finding_bound(arrow_schema, root)
            # Reserve for the requested cap as the data pass does; a summary
            # also needs every finding, which the schema size bounds.
            wanted = req.cap + len(replaced_all)
            native_cap = min(max(wanted, bound) if req.summarize else wanted, _U32 - 1)
        check: Callable[..., object] | _Rejected
        if precheck is not None and native_cap == req.cap and budget == precheck_budget:
            check = precheck()
        else:
            check = _native(schema, mode, adapter, "check_schema",
                            {"max_errors": native_cap, "memory_budget": req.budget if budget is None else budget})
            assert not isinstance(check, _Rejected)
        raw = check_metadata(_call(check, checked), native_cap)
        if req.summarize and raw.count != len(raw.issues):
            raise TypeError("metadata findings exceeded the schema bound")
        count = raw.count - len(replaced_all) + len(extra) + len(text_issues)
        if count == 0 and op is not ValidationOperation.CHECK_SCHEMA:
            return None
        # A replacing finding takes the native missing finding's place, keeping
        # native order. Other binding findings lead, as duplicates do natively.
        replacements: dict[int, list[ValidationIssue]] = {index: [] for index in replaced_all}
        leading: list[ValidationIssue] = []
        for issue in [*extra, *text_issues]:
            if issue.field_index in replacements and (
                issue.code is not DiagnosticCode.DUPLICATE_FIELD
            ):
                replacements[issue.field_index].append(issue)
            else:
                leading.append(issue)
        merged = list(leading)
        for issue in (tr.schema_issue(item, aliases) for item in raw.issues):
            if (issue.code is DiagnosticCode.MISSING_FIELD and issue.field_index in replacements
                    and len(issue.path) == 1):
                merged.extend(replacements[issue.field_index])
            else:
                merged.append(issue)
        return ValidationReport._metadata(
            op, count, tuple(merged[:req.cap]), summarize_issues(tr, merged) if req.summarize else None,
            max_errors=req.cap, summarize=req.summarize, requested_workers=workers,
            workspace=workspace_usage(raw.managed, raw.capacities, req.budget),
        )

    text_layouts = layouts if req.coerce else None

    def run_metadata(arrow_schema: object) -> ValidationReport:
        if not rebind and not req.coerce:
            report = metadata_report(arrow_schema)
        else:
            pa = _pyarrow()
            arrow_schema = _arrow_schema(pa, arrow_schema)
            extra: list[ValidationIssue] = []
            replaced: frozenset[int] = frozenset()
            source_names = None
            if rebind:
                names = bind(arrow_schema)
                extra, replaced = name_issues(names)
                source_names = names.source_names
                arrow_schema = renamed_schema(pa, arrow_schema, names)
            report = metadata_report(arrow_schema, extra, replaced, source_names, text=text_layouts)
        assert report is not None
        return report

    def data_from(result: object, tr: Translator) -> ValidationReport:
        if type(result) is dict and result.get("kind") == "metadata":
            raw_meta = check_metadata(result, req.cap)
            if req.summarize and raw_meta.count != len(raw_meta.issues):
                raise TypeError("summary for truncated metadata requires a schema pre-check")
            issues = tuple(tr.schema_issue(item, aliases) for item in raw_meta.issues)
            return ValidationReport._metadata(
                op, raw_meta.count, issues[:req.cap], summarize_issues(tr, issues) if req.summarize else None,
                max_errors=req.cap, summarize=req.summarize, requested_workers=workers,
                workspace=workspace_usage(raw_meta.managed, raw_meta.capacities, req.budget),
            )
        if direct_report is not None:
            return direct_report(result)
        raw = check_data(result, req.cap, workers)
        return _merged_report(op, raw, tr, req, workers, None)

    if direct_report is not None and not req.summarize:
        # The native adapter alone owns acquisition on a direct scan.
        def scan(source: object) -> ValidationReport:
            result = _call(execute, source)
            if type(result) is tuple and len(result) == 2 and type(result[0]) is dict:
                result = result[0]
            if type(result) is dict:
                return data_from(result, shared_translator)
            return direct_report(result)

        return Prepared(scan, estimate, _preflight(req, estimate))

    def schema_first(
        source: object, source_names: dict[str, str] | None, opened: list[object],
    ) -> tuple[ValidationReport | None, object]:
        """With summaries, check metadata first so schema findings can be grouped exactly."""
        if not req.summarize:
            return None, source
        try:
            pa = _pyarrow()
        except ImportError:
            return None, source
        arrow_schema = getattr(source, "schema", None)
        if not isinstance(arrow_schema, pa.Schema):  # type: ignore[attr-defined]
            source = _arrow_reader(pa, source, keep_array=True)
            # Raw C Data can describe buffers whose full extent PyArrow
            # cannot import. Keep native validation and ownership for arrays.
            if type(source) is _ArrowArraySource:
                return None, source
            opened.append(source)
            arrow_schema = source.schema  # type: ignore[attr-defined]
        # Run the pre-check unbounded, then charge its name lookup on top of the
        # data-pass reservation, as a scan that meets the mismatch would.
        report = metadata_report(arrow_schema, source_names=source_names, budget=precheck_budget, text=text_layouts)
        if report is None or report.valid:
            return None, source
        lookup = dict(report.workspace.categories).get("schema_name_lookup", 0)
        required = estimate().required_bytes
        if required is not None and required + lookup > req.budget:
            raise MemoryBudgetError(required + lookup, req.budget)
        return report, source

    def run_pass(source: object, opened: list[object]) -> object:
        if metadata:
            return run_metadata(source)
        tr = translator()
        source_names: dict[str, str] | None = None
        retained: list[object] | None = None
        failure: list[BaseException] = []
        arrow_schema: object = None
        names: _ArrowBinding | None = None
        limited: list[LimitExceededError] = []
        original = source
        if rebind or normalize and not req.coerce:
            pa = _pyarrow()
            reader = _arrow_reader(pa, source)
            if reader is not source:
                opened.append(reader)
            arrow_schema = reader.schema  # type: ignore[attr-defined]
            if rebind:
                bound_names = bind(arrow_schema)
                extra, replaced = name_issues(bound_names)
                if extra:
                    tr = translator(bound_names.source_names)
                    renamed = renamed_schema(pa, arrow_schema, bound_names)
                    report = metadata_report(renamed, extra, replaced, bound_names.source_names, text=text_layouts)
                    return (report, None) if normalize else report
                if len(bound_names.indices) != len(arrow_schema) or any(  # type: ignore[arg-type]
                    arrow_schema.field(index).name != name  # type: ignore[attr-defined]
                    for index, name in zip(bound_names.indices, bound_names.names)
                ):
                    # Accepted spellings are renamed to native names, and ignored
                    # or excluded columns dropped, batch by batch.
                    names = bound_names
                    source_names = names.source_names
                    tr = translator(source_names)
                    arrow_schema = renamed_schema(pa, arrow_schema, names)
            source = reader
            output_budget: OutputBudget | None = None
            charged: list[int] = []
            if normalize and not req.coerce:
                retained = []
                output_budget = OutputBudget(req.max_output_bytes)
                positions = {arrow_schema.field(index).name: index for index in range(len(arrow_schema))}  # type: ignore[arg-type, attr-defined]
                charged = [positions[key] for key in (b.key(mode) for b in root.active) if key in positions]

            # In-memory tables are validated in full once the output limit is
            # crossed, so findings take precedence; a stream stops at the batch
            # that crossed it.
            pullable = not isinstance(original, (pa.Table, pa.RecordBatch))  # type: ignore[attr-defined]

            def batches() -> Iterator[object]:
                for batch in reader:  # type: ignore[attr-defined]
                    if names is not None:
                        # Keep the renamed fields' nullability and metadata so
                        # each batch matches the schema the reader declares.
                        batch = pa.RecordBatch.from_arrays(  # type: ignore[attr-defined]
                            [batch.column(index) for index in names.indices], schema=arrow_schema,
                        )
                    if retained is not None and output_budget is not None and not limited:
                        # Charge the columns the projected output keeps before retaining them.
                        try:
                            output_budget.charge(arrow_batch_cost(pa.RecordBatch.from_arrays(  # type: ignore[attr-defined]
                                [batch.column(index) for index in charged],
                                names=[batch.schema.field(index).name for index in charged],
                            )))
                        except LimitExceededError as error:
                            limited.append(error)
                            retained.clear()
                        else:
                            retained.append(batch)
                    yield batch
                    if limited and pullable:
                        return

            if names is not None or retained is not None:
                source = pa.RecordBatchReader.from_batches(arrow_schema, batches())  # type: ignore[attr-defined]
        early, source = schema_first(source, source_names, opened)
        if early is not None:
            return (early, None) if normalize else early
        try:
            result = _call(execute, source)
        except Exception:
            if failure:
                raise failure[0] from None
            raise
        if failure:
            raise failure[0]
        if normalize and req.coerce:
            if type(result) is not tuple or len(result) != 2:
                raise TypeError("invalid normalization result")
            data, output = result
            report = data_from(data, tr)
            if not report.valid:
                return report, None
            pa = _pyarrow()
            table = _project_arrow(pa, output, root, mode, req.names)
            # The native budget covers converted values; check the whole result.
            _check_arrow_output(table, req.max_output_bytes)
            return report, table
        if type(result) is tuple and len(result) == 2 and type(result[0]) is dict:
            result = result[0]
        report = data_from(result, tr)
        if not normalize:
            return report
        if not report.valid:
            return report, None
        if limited:
            raise limited[0]
        assert retained is not None
        pa = _pyarrow()
        table = pa.Table.from_batches(retained, schema=arrow_schema)  # type: ignore[attr-defined]
        output = _project_arrow(pa, table, root, mode, req.names)
        _check_arrow_output(output, req.max_output_bytes)
        return report, output

    def run(source: object) -> object:
        opened: list[object] = []
        try:
            return run_pass(source, opened)
        finally:
            # Release a stream imported here once the pass ends, success or not.
            for reader in opened:
                reader.close()  # type: ignore[attr-defined]

    if metadata:
        return Prepared(run, estimate)
    workspace_check = _preflight(req, estimate)
    minimum = _arrow_output_minimum(root, req.names) if normalize else 0
    if req.max_output_bytes < minimum:
        def preflight() -> None:
            workspace_check()
            _check_arrow_output(minimum, req.max_output_bytes)

        return Prepared(run, estimate, preflight)
    return Prepared(run, estimate, workspace_check)


def unsupported_result(req: Request, reason: UnsupportedReason, workers: int = 1) -> object:
    report = ValidationReport._unsupported(
        req.operation, reason, requested_workers=workers, limit_bytes=req.budget,
    )
    if req.operation is ValidationOperation.NORMALIZE:
        return report, None
    return report


_ = SchemaError


def run_settings_row(schema: object, row: dict[str, object]) -> tuple[str | None, str | None]:
    """Check one settings row with the native scalar rules; return the first failure.

    Settings work with any one adapter installed: records checks the row
    directly, Arrow checks a one-row table when PyArrow is present, and JSON
    checks its encoding. Values JSON cannot carry fall through to the others.
    """
    compiled = cast(CompiledSchema, schema)
    missing: ImportError | None = None
    adapters: tuple[AdapterName, ...] = ("records", "arrow", "json")
    for adapter in adapters:
        try:
            _providers.adapter_for(adapter)
            data = _settings_source(adapter, compiled, row)
        except ImportError as error:
            missing = missing or error
            continue
        if data is None:
            continue
        if isinstance(data, tuple):
            return data
        operation = "validate_one" if adapter == "records" else "validate"
        options: dict[str, object] = {"max_errors": 1, "memory_budget": 1 << 26}
        if adapter == "records":
            options.update(coerce=False, summarize=False)
        elif adapter == "arrow":
            options.update(max_batches=None, workers=1, summarize=False)
        else:
            options.update(max_rows=None, coerce=False)
        execute = _native(compiled, "direct", adapter, operation, options)
        if isinstance(execute, _Rejected):
            raise InvalidOptionError(f"settings constraint is unsupported: {execute.feature}")
        raw = check_data(_call(execute, data), 1, 1)
        if not raw.error_count:
            return None, None
        issue = Translator(compiled._binding, "direct").issue(raw.issues[0])
        return issue.code.value, issue.field
    raise ImportError(
        "checking these settings constraints needs licanius-records, PyArrow with "
        "licanius-arrow, or licanius-json for values JSON can carry"
    ) from missing


def _settings_source(adapter: str, compiled: CompiledSchema, row: dict[str, object]) -> object:
    """Encode one settings row for an adapter, or None when it cannot carry it.

    A tuple is a failure found while encoding, reported as the kernel would.
    """
    if adapter == "records":
        return row
    for name, value in row.items():
        # Records reports these before any rule; other sources cannot carry them.
        if type(value) is float and not math.isfinite(value):
            return ("non_finite", name)
        if type(value) is str:
            try:
                value.encode("utf-8")
            except UnicodeEncodeError:
                return ("invalid_unicode", name)
    if adapter == "arrow":
        pa = import_module("pyarrow")
        types = {"Int64": pa.int64(), "Float64": pa.float64(), "Utf8": pa.string(), "Bool": pa.bool_(),
                 "Binary": pa.binary()}
        columns = {}
        for declaration in compiled._wire("direct").description.fields:
            name, primitive = declaration[0], declaration[1]
            kind = types.get(primitive)
            if kind is None:
                return None
            columns[name] = pa.array([row[name]], type=kind)
        return pa.table(columns)
    if any(type(value) is bytes for value in row.values()):
        return None
    return _json.dumps([row], ensure_ascii=True, allow_nan=False).encode("ascii")
