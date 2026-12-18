"""Private execution strategies that bind a compiled model to one reader format.

A strategy prepares a call before any source access. Preparation either
returns an :class:`UnsupportedReason` or a :class:`Prepared` call that runs on
one acquired source. Direct routes hand the source to the native adapter
unchanged. Canonical routes first resolve input spellings, projection
policies and embedded JSON in Python, then validate the rewritten values with
the same native kernels and merge the name findings into one report.
"""

from __future__ import annotations

import sys
from importlib import import_module
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal, cast

from . import _providers
from ._adapter_protocol import ADAPTER_PROTOCOL, AdapterName
from ._canonical import Canonicalizer, Finding, JsonFormat, dumps_exact, loads_exact
from ._errors import (
    InvalidOptionError, JsonDocumentError, LicaniusError, LimitExceededError, MemoryBudgetError, ProducerError,
    SchemaError, UnsupportedInputError,
)
from ._execution import (
    RawData, Translator, check_data, check_metadata, check_unsupported, raise_failure,
    workspace_usage,
)
from ._generated import DiagnosticCode, DiagnosticScope, ValidationOperation
from ._output import Builder, OutputBudget, arrow_table_cost
from ._reports import (
    DEFAULT_MAX_OUTPUT_BYTES, DEFAULT_OPTIONS, ExecutionStats, FailureCount, UnsupportedReason,
    ValidationIssue, ValidationOptions, ValidationReport, WorkspaceEstimate,
)
from ._schema import CompiledSchema, ValidationModel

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


def resolve_model(model: object) -> CompiledSchema:
    if type(model) is CompiledSchema:
        return model
    if isinstance(model, type) and issubclass(model, ValidationModel) and model is not ValidationModel:
        return model.compile()
    raise InvalidOptionError("model must be a ValidationModel subclass or a CompiledSchema")


def request(
    operation: object, coerce: object, options: object, *, names: object = "python",
    max_output_bytes: object = DEFAULT_MAX_OUTPUT_BYTES,
) -> Request:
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


def _call(execute: Callable[..., object], *args: object) -> object:
    result = execute(*args)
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


def _mode_for(schema: CompiledSchema, formats: dict[tuple[str, ...], object]) -> WireMode:
    if formats or not schema._binding.simple:
        return "canonical"
    return "direct"


# ---------------------------------------------------------------------------
# Report assembly


def _issue_from_finding(translator: Translator, finding: Finding, row: int) -> ValidationIssue:
    top = finding.path[0]
    return translator._make(
        DiagnosticScope.FIELD, finding.code, row, cast(str, top), finding.field_index,
        finding.path, False, **({"source_name": finding.source_name} if finding.source_name else {}),
    )


@dataclass(slots=True)
class _Findings:
    """Name and embedded findings recorded by a canonical pre-pass."""

    issues: list[tuple[int, Finding]] = field(default_factory=list)
    suppressed: set[tuple[int, tuple[str | int, ...]]] = field(default_factory=set)

    def add(self, row: int, canon: Canonicalizer) -> None:
        for finding in canon.findings:
            self.issues.append((row, finding))
        for path in canon.suppressed:
            self.suppressed.add((row, path))


def _sort_key(issue: ValidationIssue) -> tuple[int, int, int]:
    return (
        issue.row if issue.row is not None else -1,
        1 if issue.field_index is None else 0,
        issue.field_index or 0,
    )


def _merged_report(
    operation: ValidationOperation, raw: RawData, translator: Translator, request: Request,
    workers: int, findings: _Findings | None,
) -> ValidationReport:
    native = [translator.issue(item) for item in raw.issues]
    count = raw.count
    summary = translator.summary(raw.summary) if raw.summary is not None else None
    if findings is not None and (findings.issues or findings.suppressed):
        kept = []
        removed: dict[int | None, int] = {}
        for issue in native:
            if issue.code is DiagnosticCode.MISSING_FIELD and (issue.row, issue.path) in findings.suppressed:
                removed[issue.field_index] = removed.get(issue.field_index, 0) + 1
                continue
            kept.append(issue)
        count = count - len(findings.suppressed) + len(findings.issues)
        extra = [_issue_from_finding(translator, finding, row) for row, finding in findings.issues]
        ordered = sorted(
            [(_sort_key(issue), 0, position, issue) for position, issue in enumerate(kept)]
            + [(_sort_key(issue), 1, position, issue) for position, issue in enumerate(extra)],
            key=lambda entry: (entry[0], entry[1], entry[2]),
        )
        native = [entry[3] for entry in ordered]
        if summary is not None:
            counts: dict[tuple[int | None, DiagnosticCode], int] = {
                (item.field_index, item.code): item.count for item in summary
            }
            suppressed_by_field: dict[int | None, int] = {}
            for row, path in findings.suppressed:
                index = translator.root.by_name[cast(str, path[0])].index
                suppressed_by_field[index] = suppressed_by_field.get(index, 0) + 1
            for index, amount in suppressed_by_field.items():
                key = (index, DiagnosticCode.MISSING_FIELD)
                counts[key] = counts.get(key, 0) - amount
            for _row, finding in findings.issues:
                key = (finding.field_index, finding.code)
                counts[key] = counts.get(key, 0) + 1
            summary = tuple(
                FailureCount(index, translator.field_name(index), code, total)
                for (index, code), total in sorted(
                    counts.items(), key=lambda entry: (entry[0][0] is None, entry[0][0] or 0, entry[0][1].value),
                )
                if total > 0
            )
    errors = tuple(native[:request.cap])
    return ValidationReport._data(
        operation, raw.rows, count, errors, summary if request.summarize else None,
        max_errors=request.cap, summarize=request.summarize,
        execution=ExecutionStats(workers, raw.effective if raw.rows else 0, raw.backends if raw.rows else ()),
        workspace=workspace_usage(raw.managed, raw.capacities, request.budget),
    )


def _native_cap(request: Request, findings: _Findings | None) -> int:
    extra = len(findings.suppressed) if findings is not None else 0
    return min(request.cap + extra, _U32 - 1)


def _take_rows(source: Iterable[object], limit: int | None) -> list[object]:
    """Materialize one pass of records, applying the per-pass row ceiling."""
    if type(source) is list and (limit is None or len(source) <= limit):
        return source
    if type(source) is dict or isinstance(source, (str, bytes)):
        raise InvalidOptionError("records source must be an iterable of dicts")
    rows: list[object] = []
    try:
        iterator = iter(source)
    except TypeError:
        raise InvalidOptionError("records source must be an iterable of dicts") from None
    while True:
        try:
            row = next(iterator)
        except StopIteration:
            return rows
        except (LicaniusError, MemoryError):
            raise
        except Exception as error:
            raise ProducerError("records source raised while producing a row") from error
        if limit is not None and len(rows) >= limit:
            raise LimitExceededError("max_rows", limit)
        rows.append(row)


# ---------------------------------------------------------------------------
# Records


@dataclass(frozen=True, slots=True)
class Prepared:
    """A supported request bound to its plan, run once per acquired source."""

    run: Callable[[object], object]
    estimate: Callable[[], WorkspaceEstimate]


def _estimate(
    schema: CompiledSchema, mode: WireMode, adapter: AdapterName, options: dict[str, object],
    workers: int, ordered: bool = False,
) -> Callable[[], WorkspaceEstimate]:
    def estimate() -> WorkspaceEstimate:
        execute = _native(schema, mode, adapter, "estimate_workspace", options)
        if isinstance(execute, _Rejected):
            return WorkspaceEstimate(None, (), "unknown", workers, 1, ())
        data = _call(execute)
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
    mode = _mode_for(schema, formats)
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
    coerce_options = {"max_errors": req.cap, "memory_budget": req.budget, "max_rows": None, "summarize": req.summarize}
    if normalize and req.coerce:
        coerce = _native(schema, mode, adapter, "coerce", coerce_options)
        if isinstance(coerce, _Rejected):
            return _reason(adapter, op, coerce.feature, coerce.path, coerce.rule_id)
    estimate_mode = "rows_output" if normalize and req.coerce else ("rows_coerce" if req.coerce else "rows")
    estimate = _estimate(
        schema, mode, adapter,
        {"mode": estimate_mode, "max_errors": req.cap, "summarize": req.summarize}, 1,
    )
    translator = Translator(root, mode)
    streaming = mode == "direct" and not normalize and not single

    def run(source: object) -> object:
        if not streaming:
            # Refuse an insufficient budget before materializing or rewriting rows,
            # as the native kernel does before its first pull on a direct scan.
            _check_budget(estimate, req.budget)
        if single:
            rows: list[object] = [source]
        elif streaming:
            rows = source  # type: ignore[assignment]
        else:
            rows = _take_rows(cast(Iterable[object], source), row_limit)
        findings: _Findings | None = None
        if mode == "canonical":
            canon = Canonicalizer(root, formats)
            findings = _Findings()
            canonical: list[object] = []
            for index, row in enumerate(rows):
                canonical.append(canon.row(row))
                if canon.findings or canon.suppressed:
                    findings.add(index, canon)
            rows = canonical
        cap = _native_cap(req, findings)
        if normalize and req.coerce:
            execute = _native(schema, mode, adapter, "coerce", {**coerce_options, "max_errors": cap})
            assert not isinstance(execute, _Rejected)
            result = _call(execute, rows)
            if type(result) is not tuple or len(result) != 2:
                raise TypeError("invalid normalization result")
            data, output = result
            raw = check_data(data, cap, 1)
            report = _merged_report(op, raw, translator, req, 1, findings)
            if not report.valid:
                return report, None
            values = cast(list[object], output)
        else:
            # A direct scan lets the native kernel reserve workspace before the
            # first pull and apply the one-extra-pull row ceiling itself.
            options = {**validate_options, "max_errors": cap, "max_rows": max_rows if streaming else None}
            execute = _native(schema, mode, adapter, "validate", options)
            assert not isinstance(execute, _Rejected)
            raw = check_data(_call(execute, rows), cap, 1)
            report = _merged_report(op, raw, translator, req, 1, findings)
            if not normalize:
                return report
            if not report.valid:
                return report, None
            values = rows
        builder = Builder(mode, req.names, OutputBudget(req.max_output_bytes))
        if single:
            return report, builder.struct(values[0], root)
        return report, builder.records(values, root)

    return Prepared(run, estimate)


# ---------------------------------------------------------------------------
# JSON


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
    coerce_options = {"max_errors": req.cap, "memory_budget": req.budget, "max_rows": row_limit, "large_string_cache": cache}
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

    def run(source: object) -> object:
        if type(source) is not bytes:
            raise UnsupportedInputError("JSON source must be exact bytes")
        if normalize:
            # The output pass needs the larger reservation; refuse it before parsing.
            _check_budget(estimate, req.budget)
        data = source
        findings: _Findings | None = None
        if mode == "canonical":
            try:
                decoded = loads_exact(source)
            except (JsonDocumentError, ValueError, RecursionError):
                # Let the native scanner report the document error and its offset.
                decoded = None
            if type(decoded) is list:
                if row_limit is not None and len(decoded) > row_limit:
                    raise LimitExceededError("max_rows", row_limit)
                canon = Canonicalizer(root, formats)
                findings = _Findings()
                rewritten = []
                for index, row in enumerate(decoded):
                    rewritten.append(canon.row(row))
                    if canon.findings or canon.suppressed:
                        findings.add(index, canon)
                data = dumps_exact(rewritten).encode("utf-8")
        cap = _native_cap(req, findings)
        execute = _native(schema, mode, adapter, "validate", {**validate_options, "max_errors": cap})
        assert not isinstance(execute, _Rejected)
        raw = check_data(_call(execute, data), cap, 1)
        report = _merged_report(op, raw, translator, req, 1, findings)
        if not normalize:
            return report
        if not report.valid:
            return report, None
        produce = _native(schema, mode, adapter, "coerce", coerce_options)
        assert not isinstance(produce, _Rejected)
        result = _call(produce, data)
        if type(result) is not tuple or len(result) != 2 or result[1] is None:
            raise TypeError("invalid normalization result")
        # The output pass reserves the normalization workspace; report that pass.
        produced = check_data(result[0], req.cap, 1)
        if produced.count:
            raise TypeError("invalid normalization result")
        report = _merged_report(op, produced, translator, req, 1, None)
        builder = Builder(mode, req.names, OutputBudget(req.max_output_bytes))
        return report, builder.records(cast(list[object], result[1]), root)

    return Prepared(run, estimate)


# ---------------------------------------------------------------------------
# Arrow


def _pyarrow() -> object:
    try:
        pyarrow = import_module("pyarrow")
    except ModuleNotFoundError as error:
        raise ImportError("Arrow normalization requires pyarrow; install licanius[arrow]") from error
    return pyarrow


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
    schema = getattr(source, "schema", None)
    if schema is not None and isinstance(schema, pa.Schema):  # type: ignore[attr-defined]
        return schema
    if hasattr(source, "__arrow_c_schema__"):
        return pa.schema(source)  # type: ignore[attr-defined]
    raise InvalidOptionError("Arrow metadata must be a pyarrow.Schema or expose __arrow_c_schema__")


def _arrow_table(pa: object, source: object, limit: int) -> object:
    """Read one pass of an Arrow source into a table, applying the batch ceiling."""
    if isinstance(source, pa.Table):  # type: ignore[attr-defined]
        batches = source.to_batches()
        if len(batches) > limit:
            raise LimitExceededError("max_batches", limit)
        return source
    if isinstance(source, pa.RecordBatch):  # type: ignore[attr-defined]
        if limit < 1:
            raise LimitExceededError("max_batches", limit)
        return pa.Table.from_batches([source])  # type: ignore[attr-defined]
    if hasattr(source, "__arrow_c_stream__"):
        try:
            reader = pa.RecordBatchReader.from_stream(source)  # type: ignore[attr-defined]
        except TypeError:
            reader = pa.RecordBatchReader._import_from_c_capsule(source.__arrow_c_stream__())  # type: ignore[attr-defined]
        batches = []
        for batch in reader:
            if len(batches) >= limit:
                raise LimitExceededError("max_batches", limit)
            batches.append(batch)
        return pa.Table.from_batches(batches, schema=reader.schema)  # type: ignore[attr-defined]
    if hasattr(source, "__arrow_c_array__"):
        if limit < 1:
            raise LimitExceededError("max_batches", limit)
        try:
            batch = pa.record_batch(source)  # type: ignore[attr-defined]
        except TypeError:
            schema_capsule, array_capsule = source.__arrow_c_array__()
            batch = pa.RecordBatch._import_from_c_capsule(schema_capsule, array_capsule)  # type: ignore[attr-defined]
        return pa.Table.from_batches([batch])  # type: ignore[attr-defined]
    raise InvalidOptionError("unsupported Arrow source")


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
    by_key = root.wire_names(mode)
    schema = table.schema  # type: ignore[attr-defined]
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
            column = column.cast(data_type)
        columns.append(column)
        fields.append(source_field.with_name(out).with_type(data_type))
    return pa.Table.from_arrays(columns, schema=pa.schema(fields))  # type: ignore[attr-defined]


def _forbidden_schema_names(
    root: StructBinding, translator: Translator, issues: list[ValidationIssue], count: int,
) -> tuple[list[ValidationIssue], int]:
    """Report a rejected Python-name column as forbidden_name, not extra plus missing."""
    by_python = {
        binding.name: binding for binding in root.active
        if binding.alias is not None and not binding.allow_name
    }
    if not by_python:
        return issues, count
    rejected: dict[str, ValidationIssue] = {}
    for issue in issues:
        if issue.code is DiagnosticCode.EXTRA_FIELD and issue.source_name in by_python:
            rejected[issue.source_name] = issue
    if not rejected:
        return issues, count
    output: list[ValidationIssue] = []
    for issue in issues:
        if issue.code is DiagnosticCode.EXTRA_FIELD and issue.source_name in rejected:
            binding = by_python[issue.source_name]
            assert binding.index is not None
            output.append(translator._make(
                DiagnosticScope.SCHEMA, DiagnosticCode.FORBIDDEN_NAME, None, binding.name, binding.index,
                (binding.name,), False, source_name=issue.source_name, source_index=issue.source_index,
            ))
        elif issue.code is DiagnosticCode.MISSING_FIELD and issue.field in rejected:
            count -= 1
        else:
            output.append(issue)
    return output, count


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
    # Arrow always validates with native names. A top-level pre-binding maps
    # accepted spellings to them and reports rejected names at schema scope.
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
        selected = []
        for name in text:
            binding = root.by_name.get(name)
            if binding is None or not binding.active:
                raise InvalidOptionError("unknown text source field")
        for binding in root.active:
            layout = text.get(binding.name)
            if layout is not None:
                selected.append((binding.key(mode), layout))
        layouts = tuple(selected)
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
        options = {**common, "max_batches": max_batches if not normalize else None, "workers": workers,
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

    def translator(source_names: dict[str, str] | None = None) -> Translator:
        return Translator(root, mode, source_names=source_names)

    def bind(pa: object, arrow_schema: object) -> _ArrowBinding:
        return _ArrowBinding(root, list(arrow_schema.names))  # type: ignore[attr-defined]

    def rename(pa: object, table: object, binding: _ArrowBinding) -> object:
        selected = table.select(binding.indices)  # type: ignore[attr-defined]
        return selected.rename_columns(binding.names)

    def name_issues(names: _ArrowBinding) -> list[ValidationIssue]:
        tr = translator()
        issues = []
        for code, binding, source_name, index in names.issues:
            assert binding.index is not None
            issues.append(tr._make(
                DiagnosticScope.SCHEMA, code, None, binding.name, binding.index, (binding.name,), False,
                source_name=source_name, source_index=index,
            ))
        return issues

    def metadata_report(
        arrow_schema: object, extra: list[ValidationIssue], source_names: dict[str, str],
        budget: int | None = None,
    ) -> ValidationReport:
        cap = min(req.cap + 0, _U32 - 1)
        check = _native(schema, mode, adapter, "check_schema",
                        {"max_errors": cap, "memory_budget": req.budget if budget is None else budget})
        assert not isinstance(check, _Rejected)
        raw = check_metadata(_call(check, arrow_schema), cap)
        tr = translator(source_names)
        issues = [tr.schema_issue(item, schema._wire(mode).description.annotation_aliases) for item in raw.issues]
        issues, native_count = _forbidden_schema_names(root, tr, issues, raw.count)
        merged = issues + extra
        if extra:
            merged.sort(key=lambda issue: (issue.field_index is None, issue.field_index or 0))
        count = native_count + len(extra)
        if count == 0 and op is not ValidationOperation.CHECK_SCHEMA:
            return None  # type: ignore[return-value]
        summary = None
        if req.summarize:
            counts: dict[tuple[int | None, DiagnosticCode], int] = {}
            for issue in merged:
                group = (issue.field_index, issue.code)
                counts[group] = counts.get(group, 0) + 1
            if count == len(merged):
                summary = tuple(
                    FailureCount(index, tr.field_name(index), code, total)
                    for (index, code), total in sorted(
                        counts.items(), key=lambda entry: (entry[0][0] is None, entry[0][0] or 0, entry[0][1].value)
                    )
                )
            else:
                summary = None
        if req.summarize and summary is None:
            # Metadata findings beyond the retained cap cannot be grouped exactly.
            check_all = _native(schema, mode, adapter, "check_schema", {"max_errors": _U32 - 1, "memory_budget": req.budget})
            assert not isinstance(check_all, _Rejected)
            full = check_metadata(_call(check_all, arrow_schema), _U32 - 1)
            everything = [tr.schema_issue(item, schema._wire(mode).description.annotation_aliases) for item in full.issues] + extra
            counts = {}
            for issue in everything:
                key = (issue.field_index, issue.code)
                counts[key] = counts.get(key, 0) + 1
            summary = tuple(
                FailureCount(index, tr.field_name(index), code, total)
                for (index, code), total in sorted(
                    counts.items(), key=lambda entry: (entry[0][0] is None, entry[0][0] or 0, entry[0][1].value)
                )
            )
        return ValidationReport._metadata(
            op, count, tuple(merged[:req.cap]), summary, max_errors=req.cap, summarize=req.summarize,
            requested_workers=workers, workspace=workspace_usage(raw.managed, raw.capacities, req.budget),
        )

    def run_metadata(arrow_schema: object) -> ValidationReport:
        if not rebind and not req.coerce:
            return metadata_report(arrow_schema, [], {})
        pa = _pyarrow()
        arrow_schema = _arrow_schema(pa, arrow_schema)
        if rebind:
            names = bind(pa, arrow_schema)
            renamed = pa.schema([arrow_schema.field(index).with_name(name) for index, name in zip(names.indices, names.names)])  # type: ignore[attr-defined]
            return metadata_report(renamed, name_issues(names), names.source_names)
        if req.coerce and layouts:
            return _text_metadata(arrow_schema)
        return metadata_report(arrow_schema, [], {})

    def _text_metadata(arrow_schema: object) -> ValidationReport:
        pa = _pyarrow()
        # Check text columns for exact string layouts and the rest natively.
        text_keys = dict(layouts or ())
        names = list(arrow_schema.names)  # type: ignore[attr-defined]
        tr = translator()
        extra: list[ValidationIssue] = []
        for binding in root.active:
            key = binding.key(mode)
            layout = text_keys.get(key)
            if layout is None or key not in names:
                continue
            index = names.index(key)
            actual = arrow_schema.field(index).type  # type: ignore[attr-defined]
            wanted = pa.string() if layout == "Utf8" else pa.large_string()  # type: ignore[attr-defined]
            if actual != wanted:
                assert binding.index is not None
                extra.append(tr._make(
                    DiagnosticScope.SCHEMA, DiagnosticCode.PHYSICAL_TYPE, None, binding.name, binding.index,
                    (binding.name,), False, source_name=key, source_index=index,
                    expected_type=str(wanted), actual_type=str(actual),
                ))
        keep = [index for index, name in enumerate(names) if name not in text_keys]
        reduced = pa.schema([arrow_schema.field(index) for index in keep])  # type: ignore[attr-defined]
        cap = min(req.cap + len(text_keys), _U32 - 1)
        check = _native(schema, mode, adapter, "check_schema", {"max_errors": _U32 - 1, "memory_budget": req.budget})
        assert not isinstance(check, _Rejected)
        raw = check_metadata(_call(check, reduced), _U32 - 1)
        issues = [
            tr.schema_issue(item, schema._wire(mode).description.annotation_aliases) for item in raw.issues
        ]
        issues = [
            issue for issue in issues
            if not (issue.code is DiagnosticCode.MISSING_FIELD and issue.field is not None
                    and root.by_name[issue.field].key(mode) in text_keys and root.by_name[issue.field].key(mode) in names)
        ]
        merged = sorted(issues + extra, key=lambda issue: (issue.field_index is None, issue.field_index or 0))
        del cap
        summary = None
        if req.summarize:
            counts: dict[tuple[int | None, DiagnosticCode], int] = {}
            for issue in merged:
                group = (issue.field_index, issue.code)
                counts[group] = counts.get(group, 0) + 1
            summary = tuple(
                FailureCount(index, tr.field_name(index), code, total)
                for (index, code), total in sorted(
                    counts.items(), key=lambda entry: (entry[0][0] is None, entry[0][0] or 0, entry[0][1].value)
                )
            )
        return ValidationReport._metadata(
            op, len(merged), tuple(merged[:req.cap]), summary, max_errors=req.cap, summarize=req.summarize,
            requested_workers=workers, workspace=workspace_usage(raw.managed, raw.capacities, req.budget),
        )

    def data_from(result: object, tr: Translator) -> ValidationReport:
        if type(result) is dict and result.get("kind") == "metadata":
            raw_meta = check_metadata(result, req.cap)
            converted, count = _forbidden_schema_names(root, tr, [
                tr.schema_issue(item, schema._wire(mode).description.annotation_aliases) for item in raw_meta.issues
            ], raw_meta.count)
            issues = tuple(converted)
            summary = None
            if req.summarize:
                return _summarized_metadata(result, tr)
            return ValidationReport._metadata(
                op, count, issues[:req.cap], summary, max_errors=req.cap, summarize=req.summarize,
                requested_workers=workers, workspace=workspace_usage(raw_meta.managed, raw_meta.capacities, req.budget),
            )
        raw = check_data(result, req.cap, workers)
        return _merged_report(op, raw, tr, req, workers, None)

    def _summarized_metadata(result: dict[str, object], tr: Translator) -> ValidationReport:
        raw_meta = check_metadata(result, req.cap)
        if raw_meta.count != len(raw_meta.issues):
            raise TypeError("summary for truncated metadata requires a schema pre-check")
        issues = tuple(tr.schema_issue(item, schema._wire(mode).description.annotation_aliases) for item in raw_meta.issues)
        counts: dict[tuple[int | None, DiagnosticCode], int] = {}
        for issue in issues:
            key = (issue.field_index, issue.code)
            counts[key] = counts.get(key, 0) + 1
        summary = tuple(
            FailureCount(index, tr.field_name(index), code, total)
            for (index, code), total in sorted(
                counts.items(), key=lambda entry: (entry[0][0] is None, entry[0][0] or 0, entry[0][1].value)
            )
        )
        return ValidationReport._metadata(
            op, raw_meta.count, issues, summary, max_errors=req.cap, summarize=True,
            requested_workers=workers, workspace=workspace_usage(raw_meta.managed, raw_meta.capacities, req.budget),
        )

    def schema_first(source: object) -> ValidationReport | None:
        """With summaries, check metadata first so schema findings can be grouped exactly."""
        if not req.summarize or req.coerce:
            return None
        try:
            pa = _pyarrow()
        except ImportError:
            return None
        arrow_schema = getattr(source, "schema", None)
        if arrow_schema is None or not isinstance(arrow_schema, pa.Schema):  # type: ignore[attr-defined]
            return None
        # Run the pre-check unbounded, then charge its name lookup on top of the
        # data-pass reservation, as a scan that meets the mismatch would.
        report = metadata_report(arrow_schema, [], {}, budget=1 << 30)
        if report is None or report.valid:
            return None
        lookup = dict(report.workspace.categories).get("schema_name_lookup", 0)
        required = estimate().required_bytes
        if required is not None and required + lookup > req.budget:
            raise MemoryBudgetError(required + lookup, req.budget)
        return report

    def run(source: object) -> object:
        if metadata:
            return run_metadata(source)
        tr = translator()
        if rebind or normalize and not req.coerce:
            pa = _pyarrow()
            table = _arrow_table(pa, source, batch_limit if batch_limit is not None else sys.maxsize)
            if rebind:
                names = bind(pa, table.schema)  # type: ignore[attr-defined]
                issues = name_issues(names)
                table = rename(pa, table, names)
                tr = translator(names.source_names)
                if issues:
                    report = metadata_report(table.schema, issues, names.source_names)  # type: ignore[attr-defined]
                    return (report, None) if normalize else report
            source = table
        early = schema_first(source)
        if early is not None:
            return (early, None) if normalize else early
        result = _call(execute, source)
        if normalize and req.coerce:
            if type(result) is not tuple or len(result) != 2:
                raise TypeError("invalid normalization result")
            data, output = result
            report = data_from(data, tr)
            if not report.valid:
                return report, None
            pa = _pyarrow()
            table = _project_arrow(pa, output, root, mode, req.names)
            return report, table
        if type(result) is tuple and len(result) == 2 and type(result[0]) is dict:
            result = result[0]
        report = data_from(result, tr)
        if not normalize:
            return report
        if not report.valid:
            return report, None
        pa = _pyarrow()
        output = _project_arrow(pa, source, root, mode, req.names)
        budget = OutputBudget(req.max_output_bytes)
        budget.charge(arrow_table_cost(output))
        return report, output

    return Prepared(run, estimate)


def unsupported_result(req: Request, reason: UnsupportedReason, workers: int = 1) -> object:
    report = ValidationReport._unsupported(
        req.operation, reason, requested_workers=workers, limit_bytes=req.budget,
    )
    if req.operation is ValidationOperation.NORMALIZE:
        return report, None
    return report


_ = SchemaError


def run_settings_row(schema: object, provider: object, row: dict[str, object]) -> tuple[str | None, str | None]:
    """Check one settings row with the native scalar rules; return the first failure."""
    del provider
    compiled = cast(CompiledSchema, schema)
    execute = _native(compiled, "direct", "records", "validate_one",
                      {"max_errors": 1, "memory_budget": 1 << 20, "coerce": False, "summarize": False})
    if isinstance(execute, _Rejected):
        raise InvalidOptionError(f"settings constraint is unsupported: {execute.feature}")
    raw = check_data(_call(execute, row), 1, 1)
    if not raw.count:
        return None, None
    issue = Translator(compiled._binding, "direct").issue(raw.issues[0])
    return issue.code.value, issue.field
