"""Check adapter payloads and translate wire findings into public reports."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from sys import maxsize
from typing import TYPE_CHECKING, NamedTuple, NoReturn, TypeGuard, cast

from . import _diagnostics, _providers
from ._errors import (
    AdapterProtocolError, CountOverflowError, InvalidOptionError, JsonDocumentError,
    LimitExceededError, MemoryBudgetError, ProducerError, SchemaError, UnsupportedInputError,
)
from ._generated import (
    DIAGNOSTIC_USES, SCOPE_STAGES, DiagnosticCode, DiagnosticScope, ValidationOperation, ValidationStage,
    ValidationStatus,
)
from ._reports import _ROW, _SHARED, _ReportHeader, _check_outcome, _new_issue
from ._reports import _check_summary as _check_public_summary
from ._reports import (
    ExecutionStats, FailureCount, UnsupportedReason, ValidationIssue, ValidationReport, WorkspaceUsage,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from ._compiled import StructBinding, WireMode
    from ._messages import RuleDescription
    from ._schema import CompiledSchema

COUNT_MAX = (1 << 64) - 1
FIELD_MAX = (1 << 32) - 1

_CODES: dict[object, DiagnosticCode] = {code.value: code for code in DiagnosticCode}
_TEMPLATE_LIMIT = 1024
_UNBOUND_ROW = frozenset({DiagnosticCode.EXTRA_FIELD, DiagnosticCode.INVALID_ROW, DiagnosticCode.INVALID_KEY})
_PREDICATES = frozenset({DiagnosticCode.PREDICATE_FAILED, DiagnosticCode.PREDICATE_NULL})
_DATASET_FIELD = frozenset({DiagnosticCode.DATASET_NULL, DiagnosticCode.NOT_MONOTONIC, DiagnosticCode.SEQUENCE_STEP})
_DATASET_UNBOUND = frozenset({
    DiagnosticCode.GROUP_COUNT_BOUNDS, DiagnosticCode.GROUP_KEY_ORDER, DiagnosticCode.GROUP_SUM_BOUNDS,
})


def _invalid(name: str) -> NoReturn:
    raise AdapterProtocolError(f"invalid adapter result: {name}")


def _integer(value: object, maximum: int) -> TypeGuard[int]:
    return type(value) is int and 0 <= value <= maximum


def _text(value: object, limit: int, *, allow_empty: bool = False) -> TypeGuard[str]:
    if type(value) is not str or (not value and not allow_empty) or len(value) > limit:
        return False
    try:
        return len(value.encode("utf-8")) <= limit
    except UnicodeError:
        return False


_CODES_SEEN: set[str] = set()


def _code(value: object) -> TypeGuard[str]:
    if type(value) is not str:
        return False
    if value in _CODES_SEEN:
        return True
    valid = 0 < len(value) <= 64 and value.isascii() and value.replace("_", "a").isalnum()
    if valid and len(_CODES_SEEN) < 1024:
        # Validity depends on the text alone, and adapters repeat a few names.
        _CODES_SEEN.add(value)
    return valid


def _path(value: object) -> TypeGuard[tuple[str | int, ...]]:
    return type(value) is tuple and len(value) <= 16 and all(
        _integer(segment, maxsize) or _text(segment, 256, allow_empty=True) for segment in value
    )


def capacities_ok(value: object) -> TypeGuard[tuple[tuple[str, int], ...]]:
    if type(value) is not tuple or len(value) > 64:
        return False
    for item in value:
        if type(item) is not tuple or len(item) != 2 or not _code(item[0]) or not _integer(item[1], maxsize):
            return False
    return True


class RawData(NamedTuple):
    """A checked data result before name translation."""

    rows: int
    error_count: int
    issues: tuple[tuple[object, ...], ...]
    managed: int
    capacities: tuple[tuple[str, int], ...]
    effective: int
    backends: tuple[str, ...]
    summary: tuple[tuple[int | None, str | None, str, int], ...] | None


@dataclass(frozen=True, slots=True)
class RawMetadata:
    count: int
    issues: tuple[tuple[object, ...], ...]
    managed: int
    capacities: tuple[tuple[str, int], ...]
    summary: tuple[tuple[int | None, str | None, str, int], ...] | None


def check_data(value: object, cap: int, workers: int) -> RawData:
    """Check a protocol 2 data tuple or dictionary from an adapter."""
    if type(value) is tuple:
        if len(value) != 9 or type(value[0]) is not str or value[0] != "data":
            _invalid("data layout")
        checker = _providers._native_diagnostic("check_validation_wire")
        if checker is not None:
            reason = checker(value, cap, workers)
            if reason is not None:
                _invalid(str(reason))
        _, rows, count, issues, managed, capacities, effective, backends, summary = value
        if checker is not None:
            # The native check covers everything below except the summary.
            _check_summary(summary, count)
            return RawData(rows, count, issues, managed, capacities, effective, backends, summary)
    elif type(value) is dict:
        expected = {"kind", "rows_examined", "error_count", "errors", "managed_bytes", "capacities",
                    "effective_workers", "simd_backends", "failure_summary"}
        if value.keys() != expected or value["kind"] != "data":
            _invalid("data fields")
        rows, count, issues = value["rows_examined"], value["error_count"], value["errors"]
        managed, capacities = value["managed_bytes"], value["capacities"]
        effective, backends = value["effective_workers"], value["simd_backends"]
        summary = value["failure_summary"]
    else:
        _invalid("data layout")
    if not _integer(rows, COUNT_MAX) or not _integer(count, COUNT_MAX):
        _invalid("counts")
    if type(issues) is not tuple or len(issues) != min(cap, count):
        _invalid("diagnostic prefix")
    if not capacities_ok(capacities) or not _integer(managed, maxsize):
        _invalid("capacities")
    if not _integer(effective, workers) or type(backends) is not tuple or len(backends) > 3 or not all(
        type(name) is str and name in ("portable", "neon", "avx2") for name in backends
    ):
        _invalid("runtime metadata")
    previous = 0
    for item in issues:
        if type(item) is not tuple or len(item) not in (4, 6, 7, 8, 9):
            _invalid("issue fields")
        row = item[0]
        if type(row) is not int or not previous <= row < rows:
            _invalid("issue row")
        previous = row
        if not _code(item[3]):
            _invalid("issue code")
        if len(item) >= 6 and item[4] is not None and not _path(item[4]):
            _invalid("issue path")
        if len(item) == 9:
            location = item[8]
            predicate = item[3] in ("predicate_failed", "predicate_null")
            extra = item[3] == "extra_field"
            if (
                item[4] is None or item[5] is not True
                or (item[6] is not None and not _code(item[6]))
                or (predicate and (item[6] is not None or not _code(item[7]) or item[7][0].isdigit()))
                or (extra and (type(item[7]) is not bool or item[6] is not None))
                or (item[2] is not None and not _text(item[2], 256, allow_empty=True))
                or (not predicate and not extra and item[7] is not None)
                or not _diagnostics.path_fits(item[4], True)
                or type(location) is not tuple or len(location) > 16
                or any(type(part) is not int or not -maxsize - 1 <= part <= maxsize for part in location)
                or (location and (location[0] >= 0 or not _integer(item[1], FIELD_MAX)
                                  or item[1] != -1 - location[0]))
                or (not location and item[1] is not None)
                or (item[3] == "missing_field" and (not location or location[-1] >= 0))
                or (predicate and (not location or location[-1] < 0))
            ):
                _invalid("issue location")
    _check_summary(summary, count)
    return RawData(rows, count, issues, managed, capacities, effective, backends, summary)


def _check_summary(summary: object, count: int) -> None:
    if summary is None:
        return
    if type(summary) is not tuple:
        _invalid("summary")
    total = 0
    for bucket in summary:
        if type(bucket) is not tuple or len(bucket) != 4 or not _integer(bucket[3], COUNT_MAX) or bucket[3] == 0:
            _invalid("summary bucket")
        total += bucket[3]
    if total != count:
        _invalid("summary count")


def check_metadata(value: object, cap: int) -> RawMetadata:
    if type(value) is tuple and len(value) == 6:
        tag, count, issues, managed, capacities, summary = value
    elif type(value) is dict and value.keys() == {
        "kind", "error_count", "errors", "managed_bytes", "capacities", "failure_summary",
    }:
        tag, count, issues = value["kind"], value["error_count"], value["errors"]
        managed, capacities, summary = value["managed_bytes"], value["capacities"], value["failure_summary"]
    else:
        _invalid("metadata fields")
    if type(tag) is not str or tag != "metadata":
        _invalid("metadata tag")
    if not _integer(count, COUNT_MAX) or type(issues) is not tuple or len(issues) != min(count, cap):
        _invalid("metadata counts")
    if not _integer(managed, maxsize) or not capacities_ok(capacities):
        _invalid("metadata workspace")
    for item in issues:
        if type(item) is not tuple or len(item) != 6:
            _invalid("schema issue fields")
        code, name, declaration, source, expected, actual = item
        if not _code(code) or not _text(name, 256, allow_empty=True):
            _invalid("schema issue coordinates")
        for index in (declaration, source):
            if index is not None and not _integer(index, FIELD_MAX):
                _invalid("schema issue coordinates")
        for label in (expected, actual):
            if label is not None and not _text(label, 1024):
                _invalid("schema issue labels")
    _check_summary(summary, count)
    if summary is not None:
        for index, _, code, _ in summary:
            if not _code(code) or (index is not None and not _integer(index, FIELD_MAX)):
                _invalid("metadata summary coordinates")
    return RawMetadata(count, issues, managed, capacities, summary)


def check_unsupported(value: object) -> tuple[str, tuple[str | int, ...] | None, str | None] | None:
    if type(value) is dict and value.get("kind") == "unsupported":
        if value.keys() != {"kind", "feature", "path", "rule_id"}:
            _invalid("unsupported fields")
        feature, path, rule_id = value["feature"], value["path"], value["rule_id"]
    elif type(value) is tuple and len(value) == 4 and value[0] == "unsupported":
        _, feature, path, rule_id = value
    else:
        return None
    if not _code(feature) or (path is not None and not _path(path)) or (rule_id is not None and not _text(rule_id, 64)):
        _invalid("unsupported reason")
    return feature, path, rule_id


def raise_failure(value: object) -> None:
    """Raise a structured adapter failure, if ``value`` is one."""
    if type(value) is tuple and len(value) == 4 and value[0] == "failure":
        _, code, detail, cause = value
    elif type(value) is dict and value.get("kind") == "failure":
        if value.keys() != {"kind", "code", "detail", "cause"}:
            _invalid("failure fields")
        code, detail, cause = value["code"], value["detail"], value["cause"]
    else:
        return
    if not _code(code) or (cause is not None and not isinstance(cause, BaseException)):
        _invalid("failure fields")
    text = _bounded_text(detail) if type(detail) is str else str(code)
    error: BaseException
    if code == "unsupported_input":
        error = UnsupportedInputError(text)
    elif code == "invalid_option":
        error = InvalidOptionError(text)
    elif code == "invalid_schema":
        error = SchemaError(text)
    elif code == "producer":
        error = ProducerError(text)
    elif code == "count_overflow":
        error = CountOverflowError(text)
    elif code == "memory_budget" and type(detail) is tuple and len(detail) == 2:
        error = MemoryBudgetError(detail[0], detail[1])
    elif code == "limit" and type(detail) is tuple and len(detail) == 2:
        error = LimitExceededError(detail[0], detail[1])
    elif code == "json_document" and type(detail) is tuple and len(detail) == 2:
        error = JsonDocumentError(detail[0], detail[1])
    else:
        error = AdapterProtocolError("invalid adapter failure")
    raise error from cause


def _bounded_text(text: str) -> str:
    prefix = text[:1024].encode("utf-8", errors="replace")
    if len(text) <= 1024 and len(prefix) <= 1024:
        return prefix.decode("utf-8")
    return prefix[:1021].decode("utf-8", errors="ignore") + "…"


# ---------------------------------------------------------------------------
# Name translation


class Translator:
    """Translate wire names, paths and codes into public issues for one binding."""

    __slots__ = ("root", "mode", "schema", "source_columns", "source_indices", "_templates")

    def __init__(
        self, root: StructBinding, mode: WireMode,
        schema: CompiledSchema | None = None, source_columns: list[str] | None = None,
        source_indices: list[int] | None = None,
    ):
        self.root = root
        self.mode: WireMode = mode
        self.schema = schema
        self.source_columns = source_columns
        self.source_indices = source_indices
        # Everything but the row, per distinct wire finding: issues of one rule share it.
        self._templates: dict[tuple[object, ...], tuple[object, ...]] = {}

    def path(self, path: tuple[object, ...]) -> tuple[str | int, ...]:
        struct: StructBinding | None = self.root
        node = None
        output: list[str | int] = []
        for segment in path:
            if type(segment) is int:
                output.append(segment)
                if node is not None and node.kind == "list":
                    node = node.item
                    struct = node.struct if node is not None and node.kind == "struct" else None
                continue
            if struct is None:
                output.append(segment)  # type: ignore[arg-type]
                continue
            binding = struct.wire_names(self.mode).get(segment)  # type: ignore[call-overload]
            if binding is None:
                output.append(segment)  # type: ignore[arg-type]
                struct = None
                continue
            output.append(binding.name)
            node = binding.node
            struct = node.struct if node.kind == "struct" else None
        return tuple(output)

    def field_name(self, index: object) -> str | None:
        if type(index) is int and 0 <= index < len(self.root.active):
            return self.root.active[index].name
        return None

    def missing_path(self, item: tuple[object, ...], issue: ValidationIssue) -> tuple[str | int, ...]:
        """Recover the exact canonical coordinates of a clipped missing finding."""
        if len(item) == 9:
            return self.path(self._located_path(item))
        if len(item) >= 6 and item[4]:
            return self.path(cast(tuple[object, ...], item[4]))
        return (issue.field,) if issue.field is not None else issue.path

    def _located_path(self, item: tuple[object, ...]) -> tuple[str | int, ...]:
        """Resolve and check a truncated finding's location against the binding."""
        struct: StructBinding | None = self.root
        node = None
        path: list[str | int] = []
        for part in cast(tuple[int, ...], item[8]):
            if part < 0:
                position = -1 - part
                if struct is None or position >= len(struct.active):
                    _invalid("issue field location")
                binding = struct.active[position]
                path.append(binding.key(self.mode))
                node = binding.node
            else:
                if node is None or node.kind != "list" or node.item is None:
                    _invalid("issue list location")
                path.append(part)
                node = node.item
            struct = node.struct if node.kind == "struct" else None
        display = cast(tuple[str | int, ...], item[4])
        if item[3] == "extra_field":
            if struct is None:
                _invalid("extra field container location")
        if len(display) > len(path):
            _invalid("issue path disagrees with its location")
        for index, (shown, actual) in enumerate(zip(display, path)):
            if shown == actual:
                continue
            if (index == len(display) - 1 and type(shown) is str
                    and type(actual) is str and actual.startswith(shown)):
                break
            _invalid("issue path disagrees with its location")
        return tuple(path)

    def _description_pool(self) -> dict[tuple[object, ...], RuleDescription]:
        # Seed only on a template miss. Cached templates already share their
        # descriptions, so a warm prefix needs no additional lookup per hit.
        pool: dict[tuple[object, ...], RuleDescription] = {}
        for template in tuple(self._templates.values()):
            if template[2] is not None:
                desc = cast("RuleDescription", template[2])
                pool[desc.kind, type(desc.operand), desc.operand, desc.unit] = desc
        return pool

    def issue(self, item: tuple[object, ...], row_offset: int = 0) -> ValidationIssue:
        key = item[1:]
        try:
            template = self._templates.get(key)
        except TypeError:
            return self._issue(item, row_offset)
        if template is None:
            built = self._issue(item, row_offset, self._description_pool())
            if len(self._templates) < _TEMPLATE_LIMIT:
                self._templates[key] = built._shared
            return built
        return _new_issue(template, item[0] + row_offset)  # type: ignore[operator]

    def repeated_issues(self, items: tuple[tuple[object, ...], ...]) -> list[ValidationIssue]:
        """Expand a nonempty prefix whose non-row coordinates all matched in the wire check."""
        iterator = iter(items)
        first = self.issue(next(iterator))
        output = [first]
        shared = first._shared
        new, set_shared, set_row = object.__new__, _SHARED, _ROW
        for item in iterator:
            issue = new(ValidationIssue)
            set_shared(issue, shared)
            set_row(issue, item[0])
            output.append(issue)
        return output

    def issues(self, items: Iterable[tuple[object, ...]]) -> list[ValidationIssue]:
        """Translate a whole diagnostic prefix; the same as ``issue`` per item."""
        templates = self._templates
        output: list[ValidationIssue] = []
        # Dense failures tend to repeat one rule. Keep the last checked
        # template for this prefix only. The key includes every wire field
        # except the row, including paths, components and rule identifiers.
        pool = None
        previous: tuple[object, ...] | None = None
        template = None
        new, set_shared, set_row = object.__new__, _SHARED, _ROW
        for item in items:
            key = item[1:]
            if key != previous:
                try:
                    template = templates.get(key)
                except TypeError:
                    output.append(self._issue(item, 0))
                    continue
                previous = key
            if template is None:
                if pool is None:
                    pool = self._description_pool()
                issue = self._issue(item, 0, pool)
                template = issue._shared
                if len(templates) < _TEMPLATE_LIMIT:
                    templates[key] = template
            else:
                issue = new(ValidationIssue)
                set_shared(issue, template)
                set_row(issue, item[0])
            output.append(issue)
        return output

    def _issue(
        self, item: tuple[object, ...], row_offset: int,
        pool: dict[tuple[object, ...], RuleDescription] | None = None,
    ) -> ValidationIssue:
        row, index, name, code_text = item[:4]
        wire_path = cast("tuple[object, ...] | None", item[4]) if len(item) >= 6 else None
        truncated = bool(item[5]) if len(item) >= 6 else False
        component = item[6] if len(item) >= 7 else None
        code = _CODES.get(code_text) if type(code_text) is str else None
        if code is None:
            _invalid(f"unknown diagnostic code {code_text!r}")
        argument = item[7] if len(item) >= 8 else None
        rule_id = argument if code is not DiagnosticCode.EXTRA_FIELD else None
        location = self._located_path(item) if len(item) == 9 else None
        logical_path = self.path(location) if location is not None else ()
        global_row = row + row_offset  # type: ignore[operator]
        if code in _UNBOUND_ROW:
            source = None
            container: tuple[str | int, ...] = ()
            if code is DiagnosticCode.EXTRA_FIELD:
                if location is not None:
                    # A clipped spelling has its own marker. Keep the path
                    # marker only when the spelling could not be represented.
                    container, source, truncated = logical_path, name, name is None and bool(argument)
                elif wire_path is None:
                    source = name
                elif wire_path:
                    container, source = self.path(wire_path[:-1]), wire_path[-1]
            elif location is not None:
                container, truncated = logical_path, False
            elif wire_path:
                container = self.path(wire_path)
            return self._make(DiagnosticScope.ROW, code, global_row, None, None, container, truncated,
                              source_name=source if type(source) is str else None)
        python_name = self.field_name(index)
        if code in _PREDICATES:
            if python_name is not None and (wire_path or location):
                return self._make(DiagnosticScope.ITEM, code, global_row, python_name, index,  # type: ignore[arg-type]
                                  logical_path if location is not None else self.path(wire_path or ()),
                                  truncated and location is None, rule_id=rule_id)
            return self._make(DiagnosticScope.ROW, code, global_row, None, None, (), truncated, rule_id=rule_id)
        if code in _DATASET_UNBOUND:
            return self._make(DiagnosticScope.DATASET, code, global_row, None, None, (), truncated, rule_id=rule_id, pool=pool)
        scope = DiagnosticScope.DATASET if code in _DATASET_FIELD else DiagnosticScope.FIELD
        if python_name is None:
            _invalid("field finding without a field binding")
        if location is not None:
            path, truncated = logical_path, False
        else:
            path = self.path(wire_path) if wire_path else (python_name,)
        return self._make(scope, code, global_row, python_name, index, path, truncated,  # type: ignore[arg-type]
                          rule_id=rule_id, component=component, pool=pool,
                          source_name=(path[-1] if code is DiagnosticCode.FORBIDDEN_NAME and path else
                                       name if code is DiagnosticCode.DUPLICATE_FIELD else None))

    def _make(
        self, scope: DiagnosticScope, code: DiagnosticCode, row: int | None, field: str | None,
        index: int | None, path: tuple[str | int, ...], truncated: bool, pool: dict[tuple[object, ...], RuleDescription] | None = None, **extra: object,
    ) -> ValidationIssue:
        owner = "field" if index is not None else "unbound"
        if (code, scope, owner) not in DIAGNOSTIC_USES:
            _invalid(f"unregistered diagnostic use {code.value}/{scope.value}/{owner}")
        stage = ValidationStage.METADATA if row is None else ValidationStage.DATA
        if SCOPE_STAGES[scope] is not stage:
            _invalid("diagnostic scope does not match the report stage")
        description: RuleDescription | None = None
        if self.schema is not None and scope in (DiagnosticScope.FIELD, DiagnosticScope.DATASET):
            from ._messages import RuleDescription, parameters

            details = parameters(self.schema, code.value, path, extra.get("rule_id"), extra.get("component"))
            if details is not None:
                key = (details[0], type(details[1]), details[1], details[2])
                description = pool.get(key) if pool is not None else None
                if description is None:
                    description = RuleDescription(*details)
                    if pool is not None:
                        pool[key] = description
        path, truncated = _diagnostics.bound_path(path, truncated) if path else (path, truncated)
        source_name = extra.get("source_name")
        if type(source_name) is str and len(source_name) > 64:
            extra["source_name"] = _diagnostics.bound_source_name(source_name)
        return ValidationIssue._create(
            scope, code, row=row, field=field, field_index=index, path=path, path_truncated=truncated,
            description=description, **extra,  # type: ignore[arg-type]
        )

    def schema_issue(self, item: tuple[object, ...], aliases: tuple[str | None, ...]) -> ValidationIssue:
        label, source, index, source_index, expected, actual = item
        code = DiagnosticCode(cast(str, label))
        if self.source_indices is not None and type(source_index) is int:
            if source_index >= len(self.source_indices):
                _invalid("schema issue source index")
            source_index = self.source_indices[source_index]
            if self.source_columns is not None:
                source = self.source_columns[source_index]
        if code is DiagnosticCode.EXTRA_FIELD or (code is DiagnosticCode.DUPLICATE_FIELD and index is None):
            return self._make(
                DiagnosticScope.SCHEMA, code, None, None, None, (), False,
                source_name=source, source_index=source_index,
            )
        python_name = self.field_name(index)
        if python_name is None:
            _invalid("schema finding without a field binding")
        alias = aliases[index] if code is DiagnosticCode.PHYSICAL_TYPE and type(index) is int and index < len(aliases) else None
        return self._make(
            DiagnosticScope.SCHEMA, code, None, python_name, index, (python_name,), False,  # type: ignore[arg-type]
            source_name=None if code is DiagnosticCode.MISSING_FIELD else source,
            source_index=None if code is DiagnosticCode.MISSING_FIELD else source_index,
            expected_type=expected, actual_type=actual, annotation_alias=alias,
        )

    def summary(self, buckets: tuple[tuple[int | None, str | None, str, int], ...]) -> tuple[FailureCount, ...]:
        merged: dict[tuple[int | None, DiagnosticCode], int] = {}
        for index, _name, code_text, count in buckets:
            code = DiagnosticCode(code_text)
            key_index = None if code in _UNBOUND_ROW or code in _DATASET_UNBOUND else index
            if code in _PREDICATES and index is None:
                key_index = None
            merged[(key_index, code)] = merged.get((key_index, code), 0) + count
        ordered = sorted(
            merged.items(),
            key=lambda entry: (entry[0][0] is None, entry[0][0] or 0, entry[0][1].value),
        )
        return tuple(
            FailureCount(index, self.field_name(index) if index is not None else None, code, count)
            for (index, code), count in ordered
        )


def merge_summaries(*groups: tuple[FailureCount, ...] | None) -> tuple[FailureCount, ...]:
    merged: dict[tuple[int | None, str | None, DiagnosticCode], int] = {}
    for group in groups:
        for item in group or ():
            key = (item.field_index, item.field, item.code)
            merged[key] = merged.get(key, 0) + item.count
    ordered = sorted(
        ((key, count) for key, count in merged.items() if count),
        key=lambda entry: (entry[0][0] is None, entry[0][0] or 0, entry[0][2].value),
    )
    return tuple(FailureCount(index, name, code, count) for (index, name, code), count in ordered)


# Each adapter checks the full metadata on every pass. Share only the
# operation and checked metadata, never the source, row count or findings.
@lru_cache(maxsize=32)
def data_header(
    operation: ValidationOperation, workers: int, effective: int, backends: tuple[str, ...],
    managed: int, capacities: tuple[tuple[str, int], ...], limit: int,
) -> _ReportHeader:
    return _ReportHeader(
        operation, ValidationStage.DATA,
        ExecutionStats(workers, effective, backends), workspace_usage(managed, capacities, limit),
    )


def workspace_usage(managed: int, capacities: tuple[tuple[str, int], ...], limit: int) -> WorkspaceUsage:
    total = sum(size for _, size in capacities)
    if total != managed:
        # Keep the breakdown exact: account the remainder of the peak explicitly.
        if total < managed:
            capacities = (*capacities, ("unattributed", managed - total))
        else:
            managed = total
    return WorkspaceUsage(managed, limit, capacities)


def prepare_validation_report(
    translator: Translator, cap: int, workers: int, limit: int, *, summarize: bool = False, arrow: bool = False,
    operation: ValidationOperation = ValidationOperation.VALIDATE,
) -> Callable[[object], ValidationReport]:
    """Bind a direct data report without canonical name findings.

    The native protocol checker validates every tuple including its tag,
    counters, runtime metadata and the ordered prefix. Consume those slots
    directly, without staging a second copy of the header in RawData.
    """
    checker = _providers._native_diagnostic("check_validation_wire")
    arrow_checker = _providers._arrow_wire_checker() if arrow else None
    stage = ValidationStage.DATA
    # Both possible outcomes of this fixed operation and stage can be
    # checked against the immutable matrix once, during preparation.
    _check_outcome(operation, ValidationStatus.VALID, stage)
    _check_outcome(operation, ValidationStatus.INVALID, stage)
    build = ValidationReport._build

    def report(value: object) -> ValidationReport:
        repeated = False
        if checker is not None and type(value) is tuple:
            if arrow_checker is not None:
                reason, repeated = arrow_checker(value, cap, workers)
            else:
                reason = checker(value, cap, workers)
            if reason is not None:
                _invalid(str(reason))
            _, rows, count, items, managed, capacities, effective, backends, summary = value
            if summarize:
                _check_summary(summary, count)
        else:
            rows, count, items, managed, capacities, effective, backends, summary = check_data(value, cap, workers)
        groups = None
        if summarize:
            if summary is not None:
                groups = translator.summary(summary)
            _check_public_summary(count, groups, True)
        elif summary is not None:
            _invalid("unexpected validation summary")
        # Both checkers enforce exact counts, ordered rows and the retained
        # length. Translation validates scope per template and must preserve
        # that entire checked prefix.
        errors: tuple[ValidationIssue, ...] = ()
        if items:
            errors = tuple(translator.repeated_issues(items) if repeated else translator.issues(items))
            if len(errors) != len(items):
                _invalid("translated diagnostic prefix")
        header = data_header(
            operation, workers, effective if rows else 0, backends if rows else (), managed, capacities, limit,
        )
        # The zero-row header above always has zero workers and no backends.
        return build(header, count, rows, errors, groups)

    return report


def unsupported_report(
    operation: ValidationOperation, adapter: str, feature: str, path: tuple[str | int, ...] | None = None,
    rule_id: str | None = None, *, workers: int = 1, limit: int,
) -> ValidationReport:
    reason = UnsupportedReason(adapter, operation, feature, path, rule_id)
    return ValidationReport._unsupported(operation, reason, requested_workers=workers, limit_bytes=limit)
