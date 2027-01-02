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
import sys
import threading
import weakref
from importlib import import_module
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import chain, repeat
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal, cast

from . import _diagnostics, _providers
from ._adapter_protocol import ADAPTER_PROTOCOL, AdapterName
from ._canonical import Canonicalizer, Finding, JsonFormat
from ._errors import (
    AdapterProtocolError, InvalidOptionError, LicaniusError, LimitExceededError,
    MemoryBudgetError, ProducerError, SchemaError, UnsupportedInputError,
)
from ._exact import DayTimeInterval, YearMonthInterval
from ._execution import (
    RawData, Translator, _bounded_text, check_data, check_metadata, check_unsupported, data_header,
    prepare_validation_report, raise_failure, workspace_usage,
)
from ._generated import DiagnosticCode, DiagnosticScope, ValidationOperation
from ._output import ARROW_TABLE_BASE, DICT_BASE, LIST_BASE, Builder, OutputBudget, arrow_batch_cost, arrow_schema_cost, arrow_table_cost
from ._reports import (
    DEFAULT_MAX_OUTPUT_BYTES, DEFAULT_OPTIONS, FailureCount, UnsupportedReason,
    ValidationIssue, ValidationOptions, ValidationReport, WorkspaceEstimate, WorkspaceUsage,
)
from ._schema import CompiledSchema, ValidationModel
from ._settings import ArrowSettings, JsonSettings, RecordsSettings
from ._types import LargeUtf8, Utf8View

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
    factory = getattr(provider, operation)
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


def _call_with_output(execute: Callable[..., object], source: object, **execution: object) -> object:
    result = execute(source, **execution)
    if type(result) is dict:
        # Output callbacks run within the native scan. Preserve the ceiling
        # exception they raised when the adapter transports it as a cause.
        if isinstance(cause := result.get("cause"), LimitExceededError):
            raise cause
        raise_failure(result)
    return result


def _reason(adapter: str, operation: ValidationOperation, feature: str,
            path: tuple[str | int, ...] | None = None, rule_id: str | None = None) -> UnsupportedReason:
    if path is not None:
        path, _ = _diagnostics.bound_path(path)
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
        if not target.node.accepts_json_format:
            raise InvalidOptionError(f"formats[{'.'.join(path)!r}] needs a struct or list target")
        formats[path] = fmt
    if overrides:
        from ._compiled import check_model_families

        try:
            check_model_families(root, frozenset((path, fmt is not None) for path, fmt in overrides.items()))
        except SchemaError as error:
            raise InvalidOptionError(str(error)) from error
    for path in formats:
        for other in formats:
            if other != path and other[:len(path)] == path:
                raise InvalidOptionError("formats target overlapping fields")
    return formats


def _target(root: StructBinding, path: tuple[str, ...]) -> FieldBinding:
    struct: StructBinding | None = root
    binding: FieldBinding | None = None
    synthetic = False
    for index, segment in enumerate(path):
        if synthetic and index == len(path) - 1:
            raise InvalidOptionError("formats must target a declared field")
        if struct is None:
            raise InvalidOptionError(f"unknown formats field {'.'.join(path)!r}")
        binding = struct.by_name.get(segment)
        if binding is None or not binding.active:
            raise InvalidOptionError(f"unknown or excluded formats field {'.'.join(path)!r}")
        node: NodeBinding | None = binding.node
        while node is not None and node.kind == "list":
            node = node.item
        synthetic = node is not None and node.synthetic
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


class _Findings:
    """Count every canonical finding and retain at most one report prefix."""

    __slots__ = ("cap", "counts", "replacements", "total")

    def __init__(self, cap: int):
        self.cap = cap
        self.counts: dict[tuple[int, DiagnosticCode], int] = {}
        self.replacements: dict[tuple[int, tuple[str | int, ...]], Finding] = {}
        self.total = 0

    def add(self, row: int, canon: Canonicalizer) -> None:
        for finding in canon.findings:
            self.total += 1
            key = (finding.field_index, finding.code)
            self.counts[key] = self.counts.get(key, 0) + 1
            if len(self.replacements) < self.cap:
                self.replacements[row, finding.path] = finding


def _merged_report(
    operation: ValidationOperation, raw: RawData, translator: Translator, request: Request,
    workers: int, findings: _Findings | None,
) -> ValidationReport:
    native = translator.issues(raw.issues) if raw.issues else []
    summary = translator.summary(raw.summary) if raw.summary is not None else None
    if findings is not None and findings.total:
        # Each canonical finding replaces a native missing finding at the same
        # position. Any replacement in the native prefix is within the first
        # cap canonical findings, regardless of the other diagnostic codes.
        if findings.replacements:
            for position, issue in enumerate(native):
                if issue.code is not DiagnosticCode.MISSING_FIELD:
                    continue
                path = translator.missing_path(raw.issues[position], issue)
                assert issue.row is not None
                finding = findings.replacements.get((issue.row, path))
                if finding is not None:
                    native[position] = translator._make(
                        DiagnosticScope.FIELD, finding.code, issue.row, issue.field,
                        finding.field_index, issue.path, issue.path_truncated,
                        source_name=finding.source_name,
                    )
        if summary is not None:
            counts: dict[tuple[int | None, DiagnosticCode], int] = {
                (item.field_index, item.code): item.count for item in summary
            }
            for (index, code), amount in findings.counts.items():
                missing = (index, DiagnosticCode.MISSING_FIELD)
                counts[missing] = counts.get(missing, 0) - amount
                key = (index, code)
                counts[key] = counts.get(key, 0) + amount
            summary = tuple(
                FailureCount(index, translator.field_name(index), code, total)
                for (index, code), total in sorted(
                    counts.items(), key=lambda entry: (entry[0][0] is None, entry[0][0] or 0, entry[0][1].value),
                )
                if total > 0
            )
    return ValidationReport._data(
        raw.rows, raw.error_count, tuple(native), summary if request.summarize else None,
        max_errors=request.cap, summarize=request.summarize,
        header=data_header(
            operation, workers, raw.effective if raw.rows else 0, raw.backends if raw.rows else (),
            raw.managed, raw.capacities, request.budget,
        ),
    )


def _iter_rows(source: Iterable[object], adapter: AdapterName = "records") -> Iterator[object]:
    """Pull one pass of records lazily, reporting a failing source as ProducerError."""
    if isinstance(source, (dict, str, bytes)):
        raise UnsupportedInputError("rows must be an iterable of exact dictionaries")
    opened = _providers._provider_module(adapter).open_rows(source)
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
    # Supplied metadata can determine the result before a pass is claimed.
    preflight: Callable[[], ValidationReport | tuple[ValidationReport, None] | None] | None = None


def _preflight(
    req: Request, estimate: Callable[[], WorkspaceEstimate], output_minimum: int = 0,
    *, additional_workspace: int = 0,
) -> Callable[[], None]:
    # Successful checks depend only on the immutable prepared request.
    @_memo
    def check() -> None:
        required = estimate().required_bytes
        if required is not None and required + additional_workspace > req.budget:
            raise MemoryBudgetError(required + additional_workspace, req.budget)
        if req.operation is ValidationOperation.NORMALIZE and req.max_output_bytes < output_minimum:
            raise LimitExceededError("max_output_bytes", req.max_output_bytes)

    return check


_PREPARED_LIMIT = 32
# Serializes changes to CompiledSchema._prepared. Lookups stay lock-free;
# eviction iterates the dict, so every insert and eviction holds this lock.
_PREPARED_LOCK = threading.Lock()


def _settings_key(settings: object) -> object:
    """Settings as a hashable value: snapshot mappings compare by their items."""
    # Avoid hashing a mapping proxy (which raises on some Python versions)
    # and re-walking the dataclass for the three fixed built-in layouts.
    if type(settings) is ArrowSettings and settings.formats is None:
        text = settings.text_sources
        return settings.max_batches, settings.max_logical_visits, settings.workers, None if text is None else tuple(text.items())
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


@lru_cache(maxsize=64)
def _arrow_only_path(root: StructBinding, nested: bool = False) -> tuple[str, ...] | None:
    from ._compiler import _bound_items
    from ._compiler import composed_storage, _is_arrow_storage
    from ._types import BinaryView, FixedSizeBinary, Float16, Null

    nested = nested or any(f.node.item or f.node.struct for f in root.active)
    for field in root.active:
        node = field.node
        while True:
            primitive, _, markers = _bound_items(node.annotation, typed_dict_required=True if root.typed_dict else None)
            if composed_storage(primitive, markers) or (
                nested
                and any(_is_arrow_storage(m) for m in markers)
            ):
                return (field.name,)
            if node.layout is not None:
                return (field.name,)
            if node.item is None:
                break
            node = node.item
        if node.struct is not None:
            child = _arrow_only_path(node.struct, True)
            if child:
                return (field.name, *child)
        else:
            kind, _, rules = _bound_items(node.annotation, typed_dict_required=True if root.typed_dict else None)
            if kind in (BinaryView, Utf8View, Float16, Null) or any(type(r) is FixedSizeBinary for r in rules):
                return (field.name,)
    return None


def _prepare_operation(
    schema: CompiledSchema, adapter: AdapterName, settings: object, req: Request, single: bool,
) -> Prepared | UnsupportedReason:
    if adapter != "arrow" and schema._family == "arrow" and (path := _arrow_only_path(schema._binding)):
        return _reason(adapter, req.operation, "arrow_only_scalar", path)
    if adapter in ("records", "columns"):
        return prepare_records(schema, settings, req, single=single, adapter=adapter)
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
        with _PREPARED_LOCK:
            existing = cache.get(key)
            if existing is not None:
                # Another thread prepared the same operation first; share it.
                prepared = existing
            else:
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
    if mode == "arrow_metadata":
        return ("Arrow metadata comparison is serial and does not scan batches",)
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


class _EmbeddedJson:
    """Account for the parser and temporary decoded values within one records pass."""

    def __init__(
        self, decode: Callable[[bytes, int, object], object], new_parser: Callable[[], object],
        reserved: int, request_budget: int, parser_bytes: int, max_bytes: int,
    ):
        self._decode = decode
        self._new_parser = new_parser
        self._parser: object = None
        self._reserved = reserved
        self._budget = request_budget
        self._parser_bytes = parser_bytes
        self._max_bytes = max_bytes
        self.used = 0
        self.peak = parser_bytes

    def decode(self, value: object) -> tuple[bool, object]:
        if type(value) is not str and type(value) is not bytes:
            # Structured values already belong to the caller.
            return True, value
        if len(value) > self._max_bytes:
            raise LimitExceededError("max_record_bytes", self._max_bytes)
        available = self._budget - self._reserved - self.used
        encoded_bytes = 0
        if type(value) is str:
            # UTF-8 needs at most four bytes per code point. Reserve before
            # encoding to bound its transient copy independently of output.
            encoded_bytes = 4 * len(value) + 64
            if encoded_bytes + self._parser_bytes > available:
                required = self._budget - available + encoded_bytes + self._parser_bytes
                raise MemoryBudgetError(required, self._budget)
            self.peak = max(self.peak, self.used + encoded_bytes + self._parser_bytes)
            try:
                data = value.encode("utf-8")
            except UnicodeEncodeError:
                return False, None
        else:
            assert type(value) is bytes
            data = value
        if available - encoded_bytes < self._parser_bytes:
            required = self._budget - available + encoded_bytes + self._parser_bytes
            raise MemoryBudgetError(required, self._budget)
        if self._parser is None:
            self._parser = self._new_parser()
        try:
            result = self._decode(data, available - encoded_bytes, self._parser)
            raise_failure(result)
        except MemoryBudgetError as error:
            outside = self._budget - available + encoded_bytes
            total_required = None if error.required_bytes is None else outside + error.required_bytes
            raise MemoryBudgetError(total_required, self._budget) from error
        ok, decoded, scratch_and_values = cast(tuple[bool, object, int], result)
        # Reuse parser storage across the pass. The encoded copy is temporary
        # and decoded values can survive until the row is finished.
        self.peak = max(self.peak, self.used + encoded_bytes + scratch_and_values)
        if ok:
            self.used += scratch_and_values - self._parser_bytes
        return ok, decoded


def prepare_records(
    schema: CompiledSchema, settings: object, req: Request, *, single: bool,
    adapter: AdapterName = "records",
    single_output: Callable[[], OutputBudget | None] | None = None,
) -> Prepared | UnsupportedReason:
    from ._column_source import ColumnOutput, inspect_columns, reservations

    columns = adapter == "columns"
    public_req = req
    op = req.operation
    if op is ValidationOperation.CHECK_SCHEMA:
        return _reason(adapter, op, "check_schema")
    if schema._dataset_rules:
        rule = schema._dataset_rules[0]
        return _reason(adapter, op, "ordered_dataset", rule_id=rule.rule_id)
    formats = effective_formats(schema._binding, getattr(settings, "formats", None))
    if req.summarize and formats:
        return _reason(adapter, op, "embedded_summary")
    mode = _mode_for(schema, formats, summarize=req.summarize)
    root = schema._binding
    max_rows = getattr(settings, "max_rows", None)
    normalize = op is ValidationOperation.NORMALIZE
    compact = columns and not formats and not schema._predicates and all(
        field.node.kind == "scalar" for field in root.active
    )
    binding_bytes, row_scratch, metadata = (
        reservations(root, req, compact=compact) if columns else (0, 0, 0)
    )
    reserved = binding_bytes + row_scratch
    if columns:
        req = replace(req, options=replace(req.options, max_workspace_bytes=max(0, req.budget - reserved)))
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
        normalize and not columns and not single and mode == "direct" and len(root.active) == 1
        and not schema._predicates and _providers._records_repeat_output(strict=not req.coerce)
    ):
        binding = root.active[0]
        name = binding.alias if req.names == "alias" and binding.alias is not None else binding.name
        if binding.node.kind == "scalar" and binding.key(mode) == name:
            coerce_options["repeat_limit"] = req.max_output_bytes
            if not req.coerce:
                coerce_options["strict"] = True
    normalizer: Callable[..., object] | None = None
    if normalize and not columns and (req.coerce or "strict" in coerce_options):
        prepared = _native(schema, mode, adapter, "coerce", coerce_options)
        if isinstance(prepared, _Rejected):
            return _reason(adapter, op, prepared.feature, prepared.path, prepared.rule_id)
        normalizer = prepared
    if normalize and req.coerce and not compact:
        estimate_mode = "rows_output"
    else:
        estimate_mode = "rows_coerce" if req.coerce else "rows"
    native_estimate = _estimate(
        schema, mode, adapter,
        {"mode": estimate_mode, "max_errors": req.cap, "summarize": req.summarize}, 1,
    )
    column_provider = _providers._provider_module("columns") if columns else None
    column_categories: tuple[tuple[str, int], ...] = (("column_binding", binding_bytes),)
    if row_scratch:
        column_categories += (("column_row_scratch", row_scratch),)
    provider = _providers._provider_module(adapter) if formats else None
    parser_bytes, max_embedded_bytes = provider.embedded_json_workspace() if provider is not None else (0, 0)

    def estimate() -> WorkspaceEstimate:
        planned = native_estimate()
        if provider is not None:
            return replace(planned, required_bytes=None, categories=(), estimate="unknown")
        if not columns or planned.required_bytes is None:
            return planned
        data_bytes = planned.required_bytes + reserved
        if metadata > data_bytes:
            return replace(planned, required_bytes=metadata, categories=(("column_metadata", metadata),))
        return replace(
            planned, required_bytes=data_bytes,
            categories=(*planned.categories, *column_categories),
        )

    translator = Translator(root, mode, schema)
    streaming = not normalize and not single
    ceiling = None if columns else max_rows
    stream_normalizer = _native_later(schema, mode, adapter, "normalize_stream", {
        **validate_options, "max_rows": None if compact else row_limit,
    }) if normalize and not single else None
    validate_now = _native_later(schema, mode, adapter, "validate", {
        **validate_options, "max_errors": req.cap, "max_rows": ceiling if streaming else None,
    })

    if streaming and not columns and not normalize and not req.summarize and mode != "canonical":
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

    def finish(
        data: object, findings: _Findings | None, embedded: _EmbeddedJson | None,
    ) -> ValidationReport:
        if direct is not None:
            return direct(data)
        raw = check_data(data, req.cap, 1)
        if embedded is not None and embedded.peak:
            managed = raw.managed + embedded.peak
            if managed > req.budget:
                raise MemoryBudgetError(managed, req.budget)
            raw = raw._replace(
                managed=managed, capacities=(*raw.capacities, ("embedded_json", embedded.peak)),
            )
        return _merged_report(op, raw, translator, req, 1, findings)

    def run(source: object) -> object:
        incremental = normalize and not single and (columns or type(source) is not list or mode == "canonical")
        if single:
            rows: Iterable[object] = [source]
        elif incremental or streaming:
            rows = (
                _iter_rows(cast(Iterable[object], source), adapter)
                if type(source) is not list and (mode == "canonical" or incremental)
                else cast(Iterable[object], source)
            )
        else:
            rows = _take_rows(cast(Iterable[object], source), row_limit)
        findings: _Findings | None = None
        failure: list[BaseException] = []
        embedded = None
        if provider is not None:
            reserved = native_estimate().required_bytes
            assert reserved is not None
            embedded = _EmbeddedJson(
                provider.decode_embedded_json, provider.new_embedded_json_parser,
                reserved, req.budget, parser_bytes, max_embedded_bytes,
            )
        if mode == "canonical":
            canon = Canonicalizer(root, formats, embedded.decode if embedded is not None else None)
            prepare_row = canon.bound_row if columns else canon.row
            findings = _Findings(req.cap)
            tracked = findings

            def rewrite(items: Iterable[object]) -> Iterator[object]:
                # enumerate caches its previous pair across pulls. Release the
                # ordered row before the producer allocates the next one.
                index = 0
                for row in items:
                    try:
                        # The native end probe pulls through this generator.
                        # Stop before rewriting or decoding the excess row.
                        if row_limit is not None and index >= row_limit:
                            raise LimitExceededError("max_rows", row_limit)
                        if embedded is not None:
                            embedded.used = 0
                        value = prepare_row(row)
                        del row
                    except BaseException as error:
                        failure.append(error)
                        raise
                    if canon.findings:
                        tracked.add(index, canon)
                    yield value
                    # Release the previous canonical row before decoding the next.
                    del value
                    index += 1

            rows = rewrite(rows) if streaming or incremental else list(rewrite(rows))
        if incremental:
            assert stream_normalizer is not None
            builder = Builder(mode, req.names, OutputBudget(req.max_output_bytes))
            column_output: ColumnOutput | None = None
            write_record = builder.record_writer(root)
            if not columns:
                builder.budget.charge(LIST_BASE)
            built: list[dict[str, object]] = []
            limited: LimitExceededError | None = None

            def discard() -> None:
                built.clear()
                if column_output is not None:
                    column_output.clear()

            def emit(row: object) -> bool:
                nonlocal limited, column_output
                if row is None or (findings is not None and findings.total):
                    discard()
                    return False
                try:
                    if columns:
                        if column_output is None:
                            column_output = ColumnOutput(builder, root)
                        column_output.append(row)
                    else:
                        built.append(write_record(row))
                except LimitExceededError as error:
                    discard()
                    if not columns and type(source) is not list:
                        raise
                    limited = error
                    return False
                return True

            try:
                data = _call_with_output(stream_normalizer(), rows, emit=emit)
            except Exception:
                if failure:
                    raise failure[0] from None
                raise
            report = finish(data, findings, embedded)
            if not report.valid:
                return report, None
            if limited is not None:
                raise limited
            if columns:
                if column_output is None:
                    column_output = ColumnOutput(builder, root)
                return report, column_output.output
            return report, built
        batch = normalize and not single and not req.coerce
        if normalizer is not None:
            result = _call(normalizer, rows)
            if type(result) is not tuple or len(result) != 2:
                raise TypeError("invalid normalization result")
            data, output = result
            report = finish(data, findings, embedded)
            if not report.valid:
                return report, None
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
            report = finish(result, findings, embedded)
            if not normalize:
                return report
            if not report.valid:
                return report, None
            values = cast(list[object], rows)
            # A validated single field is already in declaration order.
            # The builder still checks names, flatness and the output bound
            # before using the same detachment path as unchanged conversions.
            sources = values if batch and len(root.active) == 1 else None
        # A streaming caller can own one cumulative budget and stop projection
        # after a rejected row while still validating the remaining records.
        budget = single_output() if single and single_output else OutputBudget(req.max_output_bytes)
        if budget is None:
            return report, None
        builder = Builder(mode, req.names, budget, sources=sources)
        if single:
            return report, builder.struct(values[0], root)
        return report, builder.records(values, root)

    if column_provider is not None:
        def run_flat(rows: object) -> object:
            if not normalize:
                return finish(_call(validate_now(), rows), None, None)

            from decimal import Decimal

            assert stream_normalizer is not None
            budget = OutputBudget(req.max_output_bytes)
            try:
                output = ColumnOutput(Builder(mode, req.names, budget), root).output
            except LimitExceededError:
                # Even when the headers do not fit, data errors take precedence.
                report = finish(_call(validate_now(), rows), None, None)
                if report.valid:
                    raise
                return report, None
            sink = column_provider.flat_output(output, Decimal, budget.limit - budget.used)
            data = _call_with_output(stream_normalizer(), rows, emit=sink)
            report = finish(data, None, None)
            if not report.valid:
                return report, None
            if sink.limited:
                raise LimitExceededError("max_output_bytes", budget.limit)
            return report, output

        def run_columns(source: object) -> object:
            bound = inspect_columns(source, root, public_req, row_limit, metadata, compact=compact)
            if isinstance(bound, ValidationReport):
                return (bound, None) if normalize else bound
            length, entries = bound
            if compact:
                rows = column_provider.column_rows.compact(entries, length)
            else:
                rows = column_provider.column_rows.ordered(entries, length)
            try:
                result = run_flat(rows) if compact else run(rows)
            except MemoryBudgetError as error:
                required = None if error.required_bytes is None else error.required_bytes + reserved
                raise MemoryBudgetError(required, public_req.budget) from error
            report, output = cast(tuple[ValidationReport, object], result) if normalize else (cast(ValidationReport, result), None)
            workspace = report.workspace
            managed = workspace.managed_bytes + reserved
            categories = (*workspace.categories, *column_categories)
            if metadata > managed:
                managed, categories = metadata, (("column_metadata", metadata),)
            report = ValidationReport._data(
                report.rows_examined, cast(int, report.error_count), report.errors, report.failure_summary,
                max_errors=public_req.cap, summarize=public_req.summarize,
                header=data_header(
                    op, 1, report.execution.effective_workers, report.execution.simd_backends,
                    managed, categories, public_req.budget,
                ),
            )
            return (report, output) if normalize else report

        def preflight_columns() -> None:
            required = native_estimate().required_bytes
            required = max(metadata, (required or 0) + parser_bytes + reserved)
            if required > public_req.budget:
                raise MemoryBudgetError(required, public_req.budget)
            if normalize and public_req.max_output_bytes < DICT_BASE:
                raise LimitExceededError("max_output_bytes", public_req.max_output_bytes)

        return Prepared(run_columns, estimate, preflight_columns)

    # A streaming projection owns its budget. It can finish without ever
    # allocating a dictionary when every input record is rejected.
    minimum = 0 if single_output is not None else (DICT_BASE if single else LIST_BASE)
    preflight = _preflight(req, native_estimate, minimum, additional_workspace=parser_bytes)
    return Prepared(run, estimate, preflight)


# ---------------------------------------------------------------------------
# JSON


def prepare_json(schema: CompiledSchema, settings: object, req: Request) -> Prepared | UnsupportedReason:
    adapter: AdapterName = "json"
    op = req.operation
    if op is ValidationOperation.CHECK_SCHEMA:
        return _reason(adapter, op, "check_schema")
    if schema._dataset_rules:
        rule = schema._dataset_rules[0]
        return _reason(adapter, op, "ordered_dataset", rule_id=rule.rule_id)
    formats = effective_formats(schema._binding, getattr(settings, "formats", None))
    if formats:
        return _reason(adapter, op, "embedded_format", path=next(iter(formats)))
    mode = _mode_for(schema, formats)
    if mode == "canonical":
        mode = "canonical_json"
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
                      "large_string_cache": cache, "max_output_bytes": req.max_output_bytes, "coerce": req.coerce}
    if req.summarize:
        validate_options["summarize"] = True
        coerce_options["summarize"] = True
    check = _native(schema, mode, adapter, "validate", validate_options)
    if isinstance(check, _Rejected):
        # Use Python names before the native adapter clips an unsupported path.
        if check.path is not None and schema._wire(mode) is not schema._wire("canonical"):
            logical = _native(schema, "canonical", adapter, "validate", validate_options)
            if not isinstance(logical, _Rejected) or logical.feature != check.feature:
                raise AdapterProtocolError("JSON capability differs between field spellings")
            check = logical
        return _reason(adapter, op, check.feature, check.path, check.rule_id)
    estimate_mode = "json_output" if normalize else ("json_coerce" if req.coerce else "json")
    estimate = _estimate(
        schema, mode, adapter,
        {"mode": estimate_mode, "max_errors": req.cap, "large_string_cache": cache, "coerce": req.coerce, "summarize": req.summarize}, 1,
    )
    translator = Translator(root, mode, schema)
    if not normalize:
        direct_report = prepare_validation_report(translator, req.cap, 1, req.budget, summarize=req.summarize)

        def scan(source: object) -> ValidationReport:
            if type(source) is not bytes:
                raise UnsupportedInputError("JSON source must be exact bytes")
            return direct_report(_call(check, source))

        return Prepared(scan, estimate, _preflight(req, estimate))

    coerce = _native(schema, mode, adapter, "coerce", coerce_options)
    if isinstance(coerce, _Rejected):
        return _reason(adapter, op, coerce.feature, coerce.path, coerce.rule_id)

    def run(source: object) -> object:
        if type(source) is not bytes:
            raise UnsupportedInputError("JSON source must be exact bytes")
        cap = req.cap
        result = _call(coerce, source)
        if type(result) is not tuple or len(result) != 2:
            raise TypeError("invalid normalization result")
        # The output pass reserves the normalization workspace; report that pass.
        produced = check_data(result[0], cap, 1)
        report = _merged_report(op, produced, translator, req, 1, None)
        if not report.valid:
            if result[1] is not None:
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


def _arrow_capability_path(
    root: StructBinding, positions: tuple[str | int, ...],
) -> tuple[str, ...]:
    """Resolve native field positions to Python names before bounding the path."""
    struct: StructBinding | None = root
    path: list[str] = []
    for position in positions:
        if struct is None or type(position) is not int or not 0 <= position < len(struct.active):
            raise AdapterProtocolError("invalid Arrow capability field position")
        field = struct.active[position]
        path.append(field.name)
        node: NodeBinding | None = field.node
        while node is not None and node.kind == "list":
            node = node.item
        struct = node.struct if node is not None else None
    return tuple(path)


@lru_cache(maxsize=64)
def _arrow_unrepresentable_spelling(root: StructBinding) -> tuple[str, ...] | None:
    for field in root.active:
        if any("\0" in name for name in field.spellings):
            return (field.name,)
        node = field.node
        while node.item is not None:
            node = node.item
        if node.struct is not None and (child := _arrow_unrepresentable_spelling(node.struct)) is not None:
            return (field.name, *child)
    return None


class _ArrowBinding:
    """Top-level column renaming for one supplied Arrow schema."""

    __slots__ = ("indices", "names", "issues", "present", "columns", "alias_duplicates", "changed")

    def __init__(self, root: StructBinding, spellings: tuple[str, ...], columns: list[tuple[int | None, bool, str]]):
        self.columns = [display for _, _, display in columns]
        self.indices: list[int] = []
        self.names: list[str | None] = []
        self.issues: list[tuple[DiagnosticCode, FieldBinding | None, str, int]] = []
        self.present: set[str] = set()
        self.alias_duplicates: dict[int, FieldBinding] = {}
        self.changed = False
        for index, (spelling, repeated, display) in enumerate(columns):
            name = spellings[spelling] if spelling is not None else None
            entry = root.lookup[name] if name is not None else None
            binding = entry[0] if entry is not None else None
            if binding is None or not binding.active:
                policy = root.extra if binding is None else binding.if_present or root.extra
                if policy != "ignore":
                    self.indices.append(index)
                    self.names.append(None)
                elif repeated:
                    self.issues.append((DiagnosticCode.DUPLICATE_FIELD, None, display, index))
                continue
            assert entry is not None
            _, python_of_alias = entry
            if python_of_alias and not binding.allow_name:
                self.issues.append((DiagnosticCode.FORBIDDEN_NAME, binding, display, index))
                continue
            key = binding.key("direct")
            # Pass every occurrence to the native matcher. It excludes
            # ambiguous fields from physical type and relative order checks.
            if key in self.present and not repeated:
                self.alias_duplicates[index] = binding
            self.indices.append(index)
            self.names.append(key if key != name else None)
            self.changed |= key != name
            self.present.add(key)
        self.changed |= len(self.indices) != len(columns)


def _arrow_probe(method: str | Callable[..., object], *args: object) -> Any:
    provider = _providers._provider_module("arrow")
    try:
        invoke = getattr(provider, method) if isinstance(method, str) else method
        return invoke(*args)
    except provider.NativeUnsupportedInputError as error:
        raise UnsupportedInputError(str(error)) from error
    except provider.NativeMemoryBudgetError as error:
        raise MemoryBudgetError(error.required_bytes, error.budget_bytes) from error
    except provider.NativeProducerError as error:
        raise ProducerError(_bounded_text(str(error))) from error


# The fidelity check depends only on the immutable PyArrow schema. Keep a
# single weak identity, never a producer, field values or an equality key.
_visible_schema: weakref.ReferenceType[object] | None = None


def _check_visible_arrow_schema(pa: Any, source: object) -> Any:
    """Check name fidelity inside PyArrow without decoding names to Python."""
    if pa is None:
        return
    if isinstance(source, (pa.Table, pa.RecordBatch, pa.RecordBatchReader)):
        source = cast(Any, source).schema
    elif isinstance(source, (pa.Array, pa.ChunkedArray)):
        source = cast(Any, source).type
    global _visible_schema
    if isinstance(source, pa.Schema):
        previous = _visible_schema
        if previous is not None and previous() is source:
            return source
        restore = pa.Schema._import_from_c_capsule
    elif isinstance(source, pa.Field):
        restore = pa.Field._import_from_c_capsule
    elif isinstance(source, pa.DataType):
        restore = pa.DataType._import_from_c_capsule
    else:
        return
    # C Data drops the suffix after a NUL. PyArrow compares its own
    # length-aware names, including nested field names, in native code.
    metadata = cast(Any, source)
    capsule = metadata.__arrow_c_schema__()
    if _arrow_probe("schema_probe", capsule):
        _check_arrow_field_names(pa, metadata)
    else:
        restored = restore(capsule)
        if not metadata.equals(restored, check_metadata=True):
            _check_arrow_field_names(pa, metadata)
    if type(metadata) is pa.Schema:
        _visible_schema = weakref.ref(metadata)
    return metadata


def _check_arrow_field_names(pa: Any, metadata: Any) -> None:
    """Check names without asking PyArrow to deserialize any extension."""
    if isinstance(metadata, pa.Field):
        name_only = metadata.with_type(pa.int8()).remove_metadata()
        restored = pa.Field._import_from_c_capsule(name_only.__arrow_c_schema__())
        if not name_only.equals(restored):
            raise UnsupportedInputError("Arrow source field names cannot contain NUL")
        metadata = metadata.type
    while isinstance(metadata, (pa.BaseExtensionType, pa.DictionaryType)):
        metadata = metadata.storage_type if isinstance(metadata, pa.BaseExtensionType) else metadata.value_type
    count = len(metadata) if isinstance(metadata, pa.Schema) else metadata.num_fields
    for index in range(count):
        _check_arrow_field_names(pa, metadata.field(index))


@lru_cache(maxsize=64)
def _arrow_interval_path(root: StructBinding) -> tuple[str, ...] | None:
    from ._compiled import _strip

    for binding in root.active:
        node: NodeBinding | None = binding.node
        while node is not None and node.kind == "list":
            node = node.item
        if node is None:
            continue
        if node.struct is not None:
            child_path = _arrow_interval_path(node.struct)
            if child_path is not None:
                return (binding.name, *child_path)
        elif _strip(node.annotation)[0] in (YearMonthInterval, DayTimeInterval):
            return (binding.name,)
    return None


def _arrow_schema(pa: Any, source: object) -> Any:
    visible = _check_visible_arrow_schema(pa, source)
    if visible is not None:
        if isinstance(visible, pa.Schema):
            return visible
        return _arrow_probe("own_schema", visible.__arrow_c_schema__())
    try:
        bound = _providers._provider_module("arrow").bind_protocol(source, "__arrow_c_schema__")
        if bound is not None:
            return _arrow_probe("own_schema", bound[0]())
    except (LicaniusError, MemoryError):
        raise
    except Exception as error:
        raise ProducerError("Arrow producer or export callback failed") from error
    raise UnsupportedInputError("metadata does not implement __arrow_c_schema__")


def _open_arrow_source(source: object) -> Any:
    bind = _providers._provider_module("arrow").bind_protocol
    try:
        # Prefer the producer's stream, with no requested conversion schema.
        export = bind(source, "__arrow_c_stream__")
        if export is not None:
            return _arrow_probe("open_raw_stream", export[0]())
        export = bind(source, "__arrow_c_array__")
        if export is not None:
            return _arrow_probe("open_raw_array", export[0]())
    except (LicaniusError, MemoryError):
        raise
    except Exception as error:
        raise ProducerError("Arrow producer or export callback failed") from error
    raise UnsupportedInputError("source implements neither __arrow_c_stream__ nor __arrow_c_array__")


def _raw_arrow_batches(
    pa: Any, next_array: Callable[..., object], source: Any, schema: Any, batch_schema: Any, limit: int | None,
) -> Iterator[Any]:
    count = 0
    while True:
        probe = limit is not None and count >= limit
        found, capsule = _arrow_probe(next_array, source, schema, probe)
        if not found:
            return
        if probe and limit is not None:
            raise LimitExceededError("max_batches", limit)
        count += 1
        try:
            # Struct import applies the checked root window even if the
            # offset is zero and the children extend beyond that window.
            array = pa.Array._import_from_c_capsule(schema.__arrow_c_schema__(), capsule)
            try:
                batch = pa.RecordBatch.from_struct_array(array)
            finally:
                del array
            if batch_schema.metadata is not None:
                batch = batch.replace_schema_metadata(batch_schema.metadata)
        except pa.ArrowException as error:
            raise UnsupportedInputError("could not import Arrow record buffers") from error
        yield batch
        del batch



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


def _projected_fields(pa: object, schema: object, root: StructBinding, mode: WireMode, names: Names) -> Iterator[tuple[int, object]]:
    """Yield source positions and output fields in declaration order."""
    positions = {name: index for index, name in enumerate(schema.names)}  # type: ignore[attr-defined]
    for binding in root.active:
        index = positions.get(binding.key(mode))
        if index is None:
            continue  # The native metadata check owns missing columns.
        source = schema.field(index)  # type: ignore[attr-defined]
        out = binding.alias if names == "alias" and binding.alias is not None else binding.name
        data_type = _rename_type(pa, source.type, binding.node, names, mode)
        yield index, source.with_name(out).with_type(data_type)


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
    columns = []
    fields = []
    for index, field in _projected_fields(pa, schema, root, mode, names):
        data_type = field.type  # type: ignore[attr-defined]
        column = table.column(index)  # type: ignore[attr-defined]
        if data_type != column.type:
            # Renaming changes only field names, so view each chunk zero-copy.
            # A cast would match struct children by name and drop their values.
            column = pa.chunked_array(  # type: ignore[attr-defined]
                [chunk.view(data_type) for chunk in column.chunks], type=data_type,
            )
        columns.append(column)
        fields.append(field)
    return pa.Table.from_arrays(columns, schema=pa.schema(fields))  # type: ignore[attr-defined]


def prepare_arrow(
    schema: CompiledSchema, settings: object, req: Request,
) -> Prepared | UnsupportedReason:
    adapter: AdapterName = "arrow"
    op = req.operation
    metadata = op is ValidationOperation.CHECK_SCHEMA
    root = schema._binding
    mode: WireMode = "direct"
    text = getattr(settings, "text_sources", None)
    layouts: tuple[tuple[str, str], ...] | None = None
    if req.coerce and not text:
        raise InvalidOptionError("coerce=True on an Arrow reader requires text_sources")
    if text:
        names, ordered_names, ordered_keys = _active_keys(root, mode)
        if not names.issuperset(text):
            raise InvalidOptionError("unknown text source field")
        if req.coerce:
            # Settings snapshot the descriptor classes; the adapter takes layout
            # names, in field order. Wide schemas name thousands of columns.
            descriptors = list(map(text.get, ordered_names))
            keys: Iterable[str] = ordered_keys
            if None in descriptors:
                keys = [key for key, descriptor in zip(ordered_keys, descriptors) if descriptor is not None]
                descriptors = [descriptor for descriptor in descriptors if descriptor is not None]
            large = {LargeUtf8: "LargeUtf8", Utf8View: "Utf8View"}
            layouts = tuple(zip(keys, map(large.get, descriptors, repeat("Utf8"))))
    formats = effective_formats(root, getattr(settings, "formats", None))
    if formats:
        return _reason(adapter, op, "arrow_embedded_format", path=next(iter(formats)))
    if (req.coerce or text) and (path := root.collection_path):
        return _reason(adapter, op, "arrow_only_scalar", path)
    spelling_path = _arrow_unrepresentable_spelling(root)
    if spelling_path is not None:
        return _reason(adapter, op, "arrow_field_name", path=spelling_path)
    nested_path = _arrow_names_supported(root)
    if nested_path is not None:
        return _reason(adapter, op, "arrow_nested_alias", path=nested_path)
    if op is ValidationOperation.NORMALIZE and not req.coerce:
        interval_path = _arrow_interval_path(root)
        if interval_path is not None:
            return _reason(adapter, op, "arrow_interval_output", path=interval_path)
    # Arrow always validates with native names. The native schema matcher
    # reports a rejected top-level Python name as forbidden_name for any
    # source, so a direct binding needs no Python pass. Other bindings map
    # accepted spellings to native names in Python first.
    rebind = not root.direct_ok
    workers = cast(int, getattr(settings, "workers", 1))
    max_batches = getattr(settings, "max_batches", None)
    normalize = op is ValidationOperation.NORMALIZE
    batch_limit = max_batches if max_batches is not None or not normalize else DEFAULT_NORMALIZE_BATCHES
    if normalize and schema._family == "arrow" and (path := _arrow_only_path(root)):
        return _reason(adapter, op, "arrow_scalar_output", path)
    ordered = bool(schema._dataset_rules)
    common = {"max_errors": req.cap, "memory_budget": req.budget}
    if metadata:
        if req.coerce and ordered:
            return _reason(adapter, op, "ordered_dataset_text")
        metadata_operation = "check_text_schema" if req.coerce else "check_schema"
        metadata_options: dict[str, object] = {**common, "summarize": req.summarize}
        if req.coerce:
            metadata_options["text_sources"] = layouts
        execute = _native(schema, mode, adapter, metadata_operation, metadata_options)
    elif req.coerce:
        options = {**common, "max_batches": batch_limit, "workers": workers, "summarize": req.summarize,
                   "text_sources": layouts}
        if normalize:
            options["max_output_bytes"] = req.max_output_bytes
            options["output_schema_bytes"] = _arrow_output_minimum(root, req.names)
            execute = _native(schema, mode, adapter, "coerce_text", options)
        else:
            execute = _native(schema, mode, adapter, "validate_text", options)
    else:
        options = {**common, "max_batches": batch_limit, "workers": workers,
                   "summarize": req.summarize}
        if type(limit := getattr(settings, "max_logical_visits", None)) is int:
            options["max_logical_visits"] = limit
        execute = _native(schema, mode, adapter, "validate", options)
    if isinstance(execute, _Rejected):
        path = _arrow_capability_path(root, execute.path) if execute.path is not None else None
        return _reason(adapter, op, execute.feature, path, execute.rule_id)
    if normalize:
        _pyarrow()
    estimate_options: dict[str, object] = {"max_errors": req.cap, "workers": workers, "summarize": req.summarize,
                                           "mode": "arrow", "text_sources": None}
    if metadata:
        estimate_options.update(mode="arrow_metadata", text_sources=layouts)
    elif req.coerce:
        estimate_options.update(mode="arrow_text_output" if normalize else "arrow_text", text_sources=layouts)
    native_estimate = _estimate(schema, mode, adapter, estimate_options, workers, ordered)
    assumptions: list[str] = []
    if not metadata:
        if root.has_unique_maps:
            assumptions.append("Map lengths determine uniqueness workspace")
        if root.has_byte_views or any(layout == "Utf8View" for _, layout in layouts or ()):
            assumptions.append("Arrow view buffer counts determine additional workspace")

    @_memo
    def estimate() -> WorkspaceEstimate:
        result = native_estimate()
        if assumptions:
            result = replace(result, required_bytes=None, categories=(), estimate="unknown",
                             worker_assumptions=(*result.worker_assumptions, *assumptions))
        if rebind:
            return replace(result, worker_assumptions=(
                *result.worker_assumptions, "Source column count determines additional Arrow name binding workspace",
            ))
        return result

    workspace_check = _preflight(req, native_estimate)

    shared_translator = Translator(root, mode, schema)
    direct_report = None
    if not (metadata or normalize or rebind):
        direct_report = prepare_validation_report(
            shared_translator, req.cap, workers, req.budget, summarize=req.summarize, arrow=True,
        )
    def translator(binding: _ArrowBinding | None = None) -> Translator:
        if binding is None:
            return shared_translator
        return Translator(root, mode, schema, source_columns=binding.columns, source_indices=binding.indices)

    aliases = schema._wire(mode).description.annotation_aliases
    spellings = tuple(sorted(root.lookup)) if rebind else ()
    checked_array = _native_later(schema, mode, adapter, "next_checked_array", {})

    def bind(arrow_schema: Any) -> tuple[_ArrowBinding, int]:
        reserved, columns = _arrow_probe(
            "schema_column_names", arrow_schema.__arrow_c_schema__(), spellings, req.budget,
        )
        return _ArrowBinding(root, spellings, columns), reserved

    def renamed_schema(pa: Any, arrow_schema: Any, names: _ArrowBinding) -> Any:
        if not names.changed:
            return arrow_schema
        if pa is None or not isinstance(arrow_schema, pa.Schema):
            return arrow_schema.project(names.indices, names.names)
        fields = (arrow_schema.field(index) for index in names.indices)
        return pa.schema([
            field if name is None else field.with_name(name)
            for field, name in zip(fields, names.names)
        ])

    def metadata_report(
        arrow_schema: object, binding: _ArrowBinding | None = None, *, reservation: int = 0,
        precheck: bool = False,
    ) -> ValidationReport | None:
        tr = translator(binding)
        extra = binding.issues if binding is not None else []
        replacements: dict[int, list[int]] = {}
        for position, (code, field, _, _) in enumerate(extra):
            if (code is DiagnosticCode.FORBIDDEN_NAME and field is not None
                    and field.index is not None and binding is not None
                    and field.key(mode) not in binding.present):
                replacements.setdefault(field.index, []).append(position)
        replaced = {position for positions in replacements.values() for position in positions}
        # Before importing a raw batch, check for a schema mismatch without
        # reserving the full sample capacity of an explicit metadata check.
        # A matching input uses the scan's advertised workspace estimate.
        native_cap = 0 if precheck else min(req.cap + len(replacements), _U32 - 1)
        check: Callable[..., object] | _Rejected
        if metadata and native_cap == req.cap:
            check = execute
        else:
            options: dict[str, object] = {
                "max_errors": native_cap, "memory_budget": req.budget, "summarize": req.summarize and not precheck,
            }
            operation = "check_schema"
            if req.coerce:
                operation = "check_text_schema"
                options["text_sources"] = layouts
            check = _native(schema, mode, adapter, operation, options)
        assert not isinstance(check, _Rejected)
        raw = check_metadata(_call(check, arrow_schema), native_cap)
        if not metadata and not raw.count and not extra:
            return None
        if precheck:
            return metadata_report(arrow_schema, binding, reservation=reservation)

        # A rejected spelling replaces the native missing-field finding.
        # Keep one additional native sample per replacement so the final
        # prefix is exact even when all replacements precede it.
        def name_issue(position: int) -> ValidationIssue:
            code, field, source_name, index = extra[position]
            return tr._make(
                DiagnosticScope.SCHEMA, code, None,
                field.name if field is not None else None, field.index if field is not None else None,
                (field.name,) if field is not None else (), False, source_name=source_name, source_index=index,
            )

        def native_issue(item: tuple[object, ...]) -> ValidationIssue:
            if binding is not None and item[0] == "duplicate_field":
                source_index = item[3]
                if type(source_index) is int and source_index < len(binding.indices):
                    field = binding.alias_duplicates.get(binding.indices[source_index])
                    if field is not None:
                        item = (*item[:2], field.index, *item[3:])
            return tr.schema_issue(item, aliases)

        merged: list[ValidationIssue] = []
        for position in range(len(extra)):
            if len(merged) == req.cap:
                break
            if position not in replaced and extra[position][0] is DiagnosticCode.FORBIDDEN_NAME:
                merged.append(name_issue(position))
        # Ignored columns are absent from the native schema. Merge their
        # duplicate findings into the native duplicate prefix by input index.
        ignored_duplicates = iter(position for position, issue in enumerate(extra)
                                  if issue[0] is DiagnosticCode.DUPLICATE_FIELD)
        ignored = next(ignored_duplicates, None)
        for item in chain(raw.issues, (None,)):
            source_index = item[3] if item is not None and item[0] == "duplicate_field" else None
            original_index = (binding.indices[source_index]
                              if binding is not None and type(source_index) is int else sys.maxsize)
            while ignored is not None and len(merged) < req.cap and extra[ignored][3] < original_index:
                merged.append(name_issue(ignored))
                ignored = next(ignored_duplicates, None)
            if item is None or len(merged) == req.cap:
                break
            index = item[2]
            if item[0] == "missing_field" and type(index) is int and index in replacements:
                available = req.cap - len(merged)
                merged.extend(name_issue(position) for position in replacements[index][:available])
            else:
                merged.append(native_issue(item))

        summary = None
        if req.summarize:
            if raw.summary is None:
                raise AdapterProtocolError("missing Arrow metadata summary")
            groups = [(index, name, code, count) for index, name, code, count in raw.summary
                      if code != "missing_field" or index not in replacements]
            if binding is not None and binding.alias_duplicates:
                reassigned = len(binding.alias_duplicates)
                groups = [(index, name, code, count - reassigned
                           if index is None and code == "duplicate_field" else count)
                          for index, name, code, count in groups]
                groups = [group for group in groups if group[3]]
                groups.extend((field.index, None, "duplicate_field", 1)
                              for field in binding.alias_duplicates.values())
            groups.extend((field.index if field is not None else None, None, code.value, 1)
                          for code, field, _, _ in extra)
            summary = tr.summary(tuple(groups))
        return ValidationReport._metadata(
            op, raw.count - len(replacements) + len(extra), tuple(merged), summary,
            max_errors=req.cap, summarize=req.summarize, requested_workers=workers,
            workspace=peak_workspace(workspace_usage(raw.managed, raw.capacities, req.budget), reservation),
        )

    def peak_workspace(workspace: WorkspaceUsage, reservation: int) -> WorkspaceUsage:
        if reservation > workspace.managed_bytes:
            return WorkspaceUsage(reservation, req.budget, (("arrow_name_binding", reservation),))
        return workspace

    def run_metadata(arrow_schema: object) -> ValidationReport:
        workspace_check()
        if not rebind:
            visible = _check_visible_arrow_schema(sys.modules.get("pyarrow"), arrow_schema)
            report = metadata_report(visible if visible is not None else arrow_schema)
        else:
            pa = sys.modules.get("pyarrow")
            supplied = _arrow_schema(pa, arrow_schema)
            try:
                binding, reserved = bind(supplied)
                report = metadata_report(
                    renamed_schema(pa, supplied, binding), binding, reservation=reserved,
                )
            finally:
                if pa is None or not isinstance(supplied, pa.Schema):
                    supplied.close()
        assert report is not None
        return report

    def data_from(result: object, tr: Translator) -> ValidationReport:
        if (type(result) is dict and result.get("kind") == "metadata") or (
            type(result) is tuple and result and result[0] == "metadata"
        ):
            raw_meta = check_metadata(result, req.cap)
            if req.summarize and raw_meta.summary is None:
                raise AdapterProtocolError("missing Arrow metadata summary")
            issues = tuple(tr.schema_issue(item, aliases) for item in raw_meta.issues)
            summary = tr.summary(raw_meta.summary) if req.summarize and raw_meta.summary is not None else None
            return ValidationReport._metadata(
                op, raw_meta.count, issues, summary,
                max_errors=req.cap, summarize=req.summarize, requested_workers=workers,
                workspace=workspace_usage(raw_meta.managed, raw_meta.capacities, req.budget),
            )
        if direct_report is not None:
            return direct_report(result)
        raw = check_data(result, req.cap, workers)
        return _merged_report(op, raw, tr, req, workers, None)

    def complete(result: object, tr: Translator, reservation: int) -> ValidationReport:
        report = data_from(result, tr)
        workspace = peak_workspace(report.workspace, reservation)
        if workspace is report.workspace:
            return report
        return ValidationReport._build(
            replace(report._header, workspace=workspace), report._result,
            report.rows_examined, report.errors, report.failure_summary,
        )

    def run_pass(source: object, opened: list[object]) -> object:
        if metadata:
            return run_metadata(source)
        pa: Any = sys.modules.get("pyarrow")
        _check_visible_arrow_schema(pa, source)
        python_stream = pa is not None and isinstance(source, pa.RecordBatchReader)
        tr = translator()
        retained: list[object] | None = None
        arrow_schema: Any = None
        names: _ArrowBinding | None = None
        limited: LimitExceededError | None = None
        execution: dict[str, object] = {}
        batch_failure: str | None = None
        interrupted: BaseException | None = None
        name_reservation = 0
        raw_source: Any = None
        original = source
        in_memory = False
        if normalize:
            pa = _pyarrow()
            in_memory = isinstance(original, (pa.Table, pa.RecordBatch))
            if req.coerce:
                execution["defer_output_limit"] = in_memory
        if rebind or (normalize and not req.coerce) or python_stream:
            if pa is not None and isinstance(source, pa.RecordBatchReader):
                reader: Any = source
            elif pa is not None and isinstance(source, pa.Table):
                table = cast(Any, source)
                reader = pa.RecordBatchReader.from_batches(table.schema, table.to_batches())
                opened.append(reader)
            elif pa is not None and isinstance(source, pa.RecordBatch):
                batch = cast(Any, source)
                reader = pa.RecordBatchReader.from_batches(batch.schema, [batch])
                opened.append(reader)
            else:
                raw_source = _open_arrow_source(source)
                opened.append(raw_source)
                reader = raw_source
            stream_schema = arrow_schema = reader.schema
            bound_names = None
            if rebind:
                bound_names, name_reservation = bind(arrow_schema)
            if raw_source is not None and (not normalize or req.coerce):
                # Native scans can consume the selected C buffers directly,
                # including layouts that PyArrow cannot represent.
                selected = renamed_schema(pa, arrow_schema, bound_names) if bound_names is not None else arrow_schema
                if bound_names is not None and (bound_names.issues or bound_names.alias_duplicates):
                    report = metadata_report(selected, bound_names, reservation=name_reservation)
                    assert report is not None
                    return (report, None) if normalize else report
                raw_source.select(selected)
                result = _call_with_output(execute, raw_source, **execution) if execution else _call(execute, raw_source)
                if not normalize:
                    return complete(result, translator(bound_names), name_reservation)
                try:
                    return text_output(result, translator(bound_names), name_reservation, pa)
                finally:
                    del result
            if raw_source is not None or (bound_names is not None and (
                bound_names.issues or bound_names.alias_duplicates
            )):
                selected = renamed_schema(pa, arrow_schema, bound_names) if bound_names is not None else arrow_schema
                report = metadata_report(
                    selected, bound_names, reservation=name_reservation,
                    precheck=raw_source is not None and (
                        bound_names is None or (not bound_names.issues and not bound_names.alias_duplicates)
                    ),
                )
                if report is not None:
                    return (report, None) if normalize else report
                if raw_source is not None:
                    assert pa is not None
                    stream_schema = arrow_schema = pa.Schema._import_from_c_capsule(selected.__arrow_c_schema__())
                    reader = _raw_arrow_batches(
                        pa, checked_array(), raw_source, selected, arrow_schema, batch_limit,
                    )
                    opened.append(reader)
                    tr = translator(bound_names)
            elif bound_names is not None and bound_names.changed:
                names = bound_names
                tr = translator(names)
                arrow_schema = renamed_schema(pa, arrow_schema, names)
            source = reader
            latest: Any = None
            if normalize and not req.coerce:
                retained = []
                output_budget = OutputBudget(req.max_output_bytes)
                building = True

                def after_batch(invalid: bool) -> None:
                    nonlocal building, limited, latest
                    batch, latest = latest, None
                    assert retained is not None
                    if invalid:
                        retained.clear()
                        building = False
                    if not building or not batch.num_rows:
                        return
                    try:
                        if not retained:
                            output_budget.charge(arrow_schema_cost(
                                field for _, field in _projected_fields(pa, arrow_schema, root, mode, req.names)
                            ))
                        # A matching schema has exactly the active columns
                        # after binding, so each batch already has the right buffers.
                        output_budget.charge(arrow_batch_cost(batch))
                    except LimitExceededError as error:
                        retained.clear()
                        building = False
                        del batch
                        if not in_memory:
                            raise
                        limited = error
                    else:
                        retained.append(batch)

                execution["after_batch"] = after_batch

            def batches() -> Iterator[object]:
                nonlocal latest, batch_failure, interrupted
                incoming = iter(reader)
                count = 0
                while True:
                    try:
                        batch = next(incoming)
                        if batch_limit is not None and count >= batch_limit:
                            del batch
                            interrupted = LimitExceededError("max_batches", batch_limit)
                            raise ProducerError("Arrow batch limit exceeded")
                        count += 1
                        if not stream_schema.equals(batch.schema, check_metadata=True):
                            del batch
                            raise ProducerError("Arrow batch schema differs from the declared stream schema")
                        if names is not None:
                            if len(names.indices) != batch.num_columns:
                                try:
                                    _arrow_probe("check_ignored_views", batch.__arrow_c_array__(), names.indices)
                                except UnsupportedInputError as error:
                                    interrupted = error
                                    raise
                            batch = pa.RecordBatch.from_arrays(
                                [batch.column(index) for index in names.indices], schema=arrow_schema,
                            )
                        if retained is not None:
                            latest = batch
                    except StopIteration:
                        return
                    except BaseException as error:
                        # A second PyArrow stream export adds a traceback to
                        # callback errors. Save direct failures for the caller and
                        # keep only bounded text for ordinary producer exceptions.
                        if (isinstance(error, MemoryError) or not isinstance(error, Exception)
                                or (raw_source is not None and isinstance(error, LicaniusError))):
                            interrupted = error
                        else:
                            batch_failure = _bounded_text(
                                "Cannot get next batch from input stream. " + _bounded_text(str(error))
                            )
                        raise ProducerError("Arrow batch production failed") from None
                    yield batch
                    del batch

            if names is not None or retained is not None or python_stream or raw_source is not None:
                assert pa is not None
                iterator = batches()
                opened.append(iterator)
                source = pa.RecordBatchReader.from_batches(arrow_schema, iterator)
                opened.append(source)
        result = None
        try:
            result = _call_with_output(execute, source, **execution) if execution else _call(execute, source)
        except BaseException as error:
            if retained is not None:
                retained.clear()
            latest = None
            if not isinstance(error, ProducerError):
                raise
            if interrupted is not None:
                raise interrupted from None
            if batch_failure is not None:
                raise ProducerError(batch_failure) from ProducerError(batch_failure)
            raise
        if normalize and req.coerce:
            try:
                return text_output(result, tr, name_reservation, pa)
            finally:
                del result
        if type(result) is tuple and len(result) == 2 and type(result[0]) is dict:
            result = result[0]
        report = complete(result, tr, name_reservation)
        if not normalize:
            return report
        if not report.valid:
            return report, None
        if limited is not None:
            raise limited
        assert retained is not None
        pa = _pyarrow()
        if not retained:
            fixed_cost = arrow_schema_cost(
                field for _, field in _projected_fields(pa, arrow_schema, root, mode, req.names)
            )
            _check_arrow_output(fixed_cost, req.max_output_bytes)
        return report, projected_output(pa, batches=retained, arrow_schema=arrow_schema)

    def projected_output(
        pa: Any, output: object = None, *, batches: list[object] | None = None, arrow_schema: object = None,
    ) -> object:
        table = None
        try:
            if batches is not None:
                output = pa.Table.from_batches(batches, schema=arrow_schema)
            table = _project_arrow(pa, output, root, mode, req.names)
            _check_arrow_output(table, req.max_output_bytes)
            return table
        except LimitExceededError as error:
            failure: BaseException = LimitExceededError(error.limit_name, error.limit)
        except MemoryError:
            failure = MemoryError("could not allocate typed Arrow output")
        except pa.ArrowException as error:
            # PyArrow rejected a layout while building the output; the source
            # itself is not at fault, so keep a reusable reader usable.
            failure = UnsupportedInputError(f"could not construct typed Arrow output: {error}")
        except BaseException as error:
            # Keep the original type and message. Licanius errors other than
            # producer failures leave a reusable reader open.
            failure = error.with_traceback(None)
            failure.__cause__ = failure.__context__ = None
        finally:
            del table, output
            if batches is not None:
                batches.clear()
        # Construction frames can hold borrowed arrays and tables.
        raise failure

    def text_output(result: object, tr: Translator, reservation: int, pa: Any) -> tuple[ValidationReport, object]:
        if type(result) is not tuple or len(result) != 2:
            raise TypeError("invalid normalization result")
        report = complete(result[0], tr, reservation)
        try:
            return report, projected_output(pa, result[1]) if report.valid else None
        finally:
            del result

    def run(source: object) -> object:
        if direct_report is not None:
            pa = sys.modules.get("pyarrow")
            if pa is None or not isinstance(source, pa.RecordBatchReader):
                _check_visible_arrow_schema(pa, source)
                result = _call(execute, source)
                if type(result) is tuple and len(result) == 9:
                    return direct_report(result)
                if type(result) is tuple and len(result) == 2 and type(result[0]) is dict:
                    result = result[0]
                return data_from(result, shared_translator)
        opened: list[object] = []
        try:
            return run_pass(source, opened)
        finally:
            # Release a stream imported here once the pass ends, success or not.
            for reader in reversed(opened):
                reader.close()  # type: ignore[attr-defined]

    if metadata:
        return Prepared(run, estimate)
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
