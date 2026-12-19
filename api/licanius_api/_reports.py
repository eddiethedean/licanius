"""Immutable reports, issues and options shared by every reader."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, NoReturn, cast

from ._errors import (
    AdapterProtocolError, InvalidOptionError, SchemaMismatchError, UnsupportedOperationError,
    ValidationError,
)
from ._generated import (
    DIAGNOSTIC_USES, PERMITTED_OUTCOMES, SCOPE_STAGES, DiagnosticCode, DiagnosticScope,
    ValidationOperation, ValidationStage, ValidationStatus,
)

if TYPE_CHECKING:
    from ._messages import RuleDescription

COUNT_MAX = (1 << 64) - 1
DEFAULT_MAX_ERRORS = 100
DEFAULT_MAX_WORKSPACE_BYTES = 64 * 1024**2
DEFAULT_MAX_OUTPUT_BYTES = 256 * 1024**2
"""Default accounted output ceiling for one normalization call."""


def _exact_size(name: str, value: object, maximum: int = sys.maxsize) -> int:
    if type(value) is not int or not 0 <= value <= maximum:
        raise InvalidOptionError(f"{name} must be an exact int between 0 and {maximum}")
    return value


@dataclass(frozen=True, slots=True)
class ValidationOptions:
    """Per-operation diagnostics and managed workspace limits."""

    max_workspace_bytes: int = DEFAULT_MAX_WORKSPACE_BYTES
    max_errors: int = DEFAULT_MAX_ERRORS
    summarize: bool = False

    def __post_init__(self) -> None:
        _exact_size("max_workspace_bytes", self.max_workspace_bytes)
        _exact_size("max_errors", self.max_errors, (1 << 32) - 1)
        if type(self.summarize) is not bool:
            raise InvalidOptionError("summarize must be an exact bool")


DEFAULT_OPTIONS = ValidationOptions()


@dataclass(frozen=True, slots=True)
class UnsupportedReason:
    """A bounded explanation of an unavailable capability."""

    adapter: str
    operation: ValidationOperation
    feature: str
    path: tuple[str | int, ...] | None = None
    rule_id: str | None = None


@dataclass(frozen=True, slots=True)
class SupportResult:
    """Whether a reader supports a request, checked without source access."""

    reason: UnsupportedReason | None = None

    @property
    def supported(self) -> bool:
        return self.reason is None


@dataclass(frozen=True, slots=True)
class ExecutionStats:
    """Scan workers and kernels selected for one operation."""

    requested_workers: int = 1
    effective_workers: int = 0
    simd_backends: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class WorkspaceUsage:
    """Peak managed scratch reserved by one operation."""

    managed_bytes: int = 0
    limit_bytes: int = DEFAULT_MAX_WORKSPACE_BYTES
    categories: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True, slots=True)
class WorkspaceEstimate:
    """Managed scratch planned for a supported request before execution."""

    required_bytes: int | None
    categories: tuple[tuple[str, int], ...]
    estimate: str
    requested_workers: int = 1
    effective_workers_upper_bound: int = 1
    worker_assumptions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FailureCount:
    """Exact failures of one code for one top-level field, or unbound with ``None``."""

    field_index: int | None
    field: str | None
    code: DiagnosticCode
    count: int


_ISSUE_SLOTS = (
    "scope", "code", "row", "field", "field_index", "path", "path_truncated", "rule_id",
    "component", "expected_type", "actual_type", "source_name", "source_index",
    "annotation_alias",
)


class ValidationIssue:
    """One retained finding. Every reader returns the same immutable attributes."""

    # Issues of one rule share everything but the row, so the rest is one tuple
    # in _ISSUE_SLOTS order with the row left as ``None``.
    __slots__ = ("_shared", "_row", "_description")

    _shared: tuple[object, ...]
    _row: int | None
    _description: object

    def __init__(self, *_: object, **__: object) -> None:
        raise TypeError("ValidationIssue instances are created by readers")

    @classmethod
    def _create(
        cls,
        scope: DiagnosticScope,
        code: DiagnosticCode,
        *,
        row: int | None = None,
        field: str | None = None,
        field_index: int | None = None,
        path: tuple[str | int, ...] = (),
        path_truncated: bool = False,
        rule_id: str | None = None,
        component: str | None = None,
        expected_type: str | None = None,
        actual_type: str | None = None,
        source_name: str | None = None,
        source_index: int | None = None,
        annotation_alias: str | None = None,
        description: RuleDescription | None = None,
    ) -> ValidationIssue:
        shared = (
            scope, code, None, field, field_index, path, path_truncated, rule_id, component,
            expected_type, actual_type, source_name, source_index, annotation_alias,
        )
        return cls._from_shared(shared, row, description)

    @classmethod
    def _from_shared(cls, shared: tuple[object, ...], row: int | None, description: object) -> ValidationIssue:
        return _new_issue(shared, row, description)

    @property
    def scope(self) -> DiagnosticScope:
        return self._shared[0]  # type: ignore[return-value]

    @property
    def code(self) -> DiagnosticCode:
        return self._shared[1]  # type: ignore[return-value]

    @property
    def row(self) -> int | None:
        return self._row

    @property
    def field(self) -> str | None:
        return self._shared[3]  # type: ignore[return-value]

    @property
    def field_index(self) -> int | None:
        return self._shared[4]  # type: ignore[return-value]

    @property
    def path(self) -> tuple[str | int, ...]:
        return self._shared[5]  # type: ignore[return-value]

    @property
    def path_truncated(self) -> bool:
        return self._shared[6]  # type: ignore[return-value]

    @property
    def rule_id(self) -> str | None:
        return self._shared[7]  # type: ignore[return-value]

    @property
    def component(self) -> str | None:
        return self._shared[8]  # type: ignore[return-value]

    @property
    def expected_type(self) -> str | None:
        return self._shared[9]  # type: ignore[return-value]

    @property
    def actual_type(self) -> str | None:
        return self._shared[10]  # type: ignore[return-value]

    @property
    def source_name(self) -> str | None:
        return self._shared[11]  # type: ignore[return-value]

    @property
    def source_index(self) -> int | None:
        return self._shared[12]  # type: ignore[return-value]

    @property
    def annotation_alias(self) -> str | None:
        return self._shared[13]  # type: ignore[return-value]

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("ValidationIssue instances are immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("ValidationIssue instances are immutable")

    def _values(self) -> tuple[object, ...]:
        return tuple(getattr(self, name) for name in _ISSUE_SLOTS)

    def __eq__(self, other: object) -> bool:
        if type(other) is not ValidationIssue:
            return NotImplemented
        return self._values() == other._values()

    def __hash__(self) -> int:
        return hash(self._values())

    def __repr__(self) -> str:
        shown = ", ".join(
            f"{name}={getattr(self, name)!r}" for name in _ISSUE_SLOTS
            if name in ("scope", "code", "row", "path") or getattr(self, name) not in (None, False, ())
        )
        return f"ValidationIssue({shown})"

    def __reduce__(self) -> tuple[object, ...]:
        return _restore_issue, (self._values(), self._description)

    @property
    def message(self) -> str:
        """A human-readable explanation, formatted on each access."""
        from ._messages import issue_message

        return issue_message(self)

    def render_path(self) -> str:
        """The escaped logical path, bounded to 256 UTF-8 bytes."""
        from ._diagnostics import render_issue_path

        return render_issue_path(self.path, self.path_truncated)

    def __str__(self) -> str:
        from ._messages import issue_text

        return issue_text(self)


_SLOTS = vars(ValidationIssue)
_SHARED = _SLOTS["_shared"].__set__
_ROW = _SLOTS["_row"].__set__
_DESCRIPTION = _SLOTS["_description"].__set__
del _SLOTS


def _new_issue(
    shared: tuple[object, ...], row: int | None, description: object, _new: object = object.__new__,
) -> ValidationIssue:
    """Build one issue from a shared template; issue lists build many."""
    issue: ValidationIssue = _new(ValidationIssue)  # type: ignore[operator]
    _SHARED(issue, shared)
    _ROW(issue, row)
    _DESCRIPTION(issue, description)
    return issue


def _restore_issue(values: tuple[object, ...], description: object) -> ValidationIssue:
    if type(values) is not tuple or len(values) != len(_ISSUE_SLOTS):
        raise ValueError("invalid serialized ValidationIssue")
    data = dict(zip(_ISSUE_SLOTS, values))
    scope = DiagnosticScope(cast(str, data.pop("scope")))
    code = DiagnosticCode(cast(str, data.pop("code")))
    _check_issue(scope, code, data)
    from ._messages import RuleDescription

    return ValidationIssue._create(
        scope, code, description=description if isinstance(description, RuleDescription) else None,
        **data,  # type: ignore[arg-type]
    )


def _check_issue(scope: DiagnosticScope, code: DiagnosticCode, data: dict[str, object]) -> None:
    owner = "field" if data.get("field_index") is not None else "unbound"
    if (code, scope, owner) not in DIAGNOSTIC_USES:
        raise AdapterProtocolError(f"unregistered diagnostic use {code}/{scope}/{owner}")
    row = data.get("row")
    if scope is DiagnosticScope.SCHEMA:
        if row is not None:
            raise AdapterProtocolError("schema findings have no row")
    elif type(row) is not int or row < 0:
        raise AdapterProtocolError("data findings require a row")


_REPORT_SLOTS = (
    "operation", "stage", "rows_examined", "errors", "failure_summary", "execution", "workspace",
)


def _protocol(message: str) -> NoReturn:
    raise AdapterProtocolError(message)


class ValidationReport:
    """The immutable result of ``validate``, ``normalize`` or ``check_schema``."""

    __slots__ = (*_REPORT_SLOTS, "_result")

    operation: ValidationOperation
    stage: ValidationStage | None
    rows_examined: int
    errors: tuple[ValidationIssue, ...]
    failure_summary: tuple[FailureCount, ...] | None
    execution: ExecutionStats
    workspace: WorkspaceUsage
    _result: int | UnsupportedReason

    def __init__(self, *_: object, **__: object) -> None:
        raise TypeError("ValidationReport instances are created by readers")

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("ValidationReport instances are immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("ValidationReport instances are immutable")

    # -- three private construction paths ----------------------------------

    @classmethod
    def _build(
        cls,
        operation: ValidationOperation,
        stage: ValidationStage | None,
        result: int | UnsupportedReason,
        rows: int,
        errors: tuple[ValidationIssue, ...],
        summary: tuple[FailureCount, ...] | None,
        execution: ExecutionStats,
        workspace: WorkspaceUsage,
    ) -> ValidationReport:
        report = object.__new__(cls)
        setter = object.__setattr__
        setter(report, "operation", operation)
        setter(report, "stage", stage)
        setter(report, "rows_examined", rows)
        setter(report, "errors", errors)
        setter(report, "failure_summary", summary)
        setter(report, "execution", execution)
        setter(report, "workspace", workspace)
        setter(report, "_result", result)
        return report

    @classmethod
    def _unsupported(
        cls, operation: ValidationOperation, reason: UnsupportedReason,
        *, requested_workers: int = 1, limit_bytes: int = DEFAULT_MAX_WORKSPACE_BYTES,
    ) -> ValidationReport:
        if type(reason) is not UnsupportedReason or reason.operation is not operation:
            _protocol("unsupported reason does not match the requested operation")
        _check_outcome(operation, ValidationStatus.UNSUPPORTED, None)
        return cls._build(
            operation, None, reason, 0, (), None,
            ExecutionStats(requested_workers, 0, ()), WorkspaceUsage(0, limit_bytes, ()),
        )

    @classmethod
    def _metadata(
        cls, operation: ValidationOperation, error_count: int, errors: tuple[ValidationIssue, ...],
        summary: tuple[FailureCount, ...] | None, *, max_errors: int, summarize: bool,
        requested_workers: int, workspace: WorkspaceUsage,
    ) -> ValidationReport:
        count = _checked_count(error_count)
        status = ValidationStatus.VALID if count == 0 else ValidationStatus.INVALID
        _check_outcome(operation, status, ValidationStage.METADATA)
        _check_sample(count, errors, max_errors, ValidationStage.METADATA)
        _check_summary(count, summary, summarize)
        _check_workspace(workspace)
        return cls._build(
            operation, ValidationStage.METADATA, count, 0, errors, summary,
            ExecutionStats(requested_workers, 0, ()), workspace,
        )

    @classmethod
    def _data(
        cls, operation: ValidationOperation, rows: int, error_count: int,
        errors: tuple[ValidationIssue, ...], summary: tuple[FailureCount, ...] | None,
        *, max_errors: int, summarize: bool, execution: ExecutionStats, workspace: WorkspaceUsage,
    ) -> ValidationReport:
        count = _checked_count(error_count)
        rows = _checked_count(rows)
        status = ValidationStatus.VALID if count == 0 else ValidationStatus.INVALID
        _check_outcome(operation, status, ValidationStage.DATA)
        _check_sample(count, errors, max_errors, ValidationStage.DATA)
        _check_summary(count, summary, summarize)
        _check_workspace(workspace)
        if rows == 0 and (execution.effective_workers or execution.simd_backends):
            _protocol("an empty scan reports no workers or backends")
        if execution.effective_workers > execution.requested_workers:
            _protocol("effective workers exceed the requested ceiling")
        return cls._build(
            operation, ValidationStage.DATA, count, rows, errors, summary, execution, workspace,
        )

    # -- derived public properties -----------------------------------------

    @property
    def error_count(self) -> int | None:
        result = self._result
        return result if type(result) is int else None

    @property
    def unsupported(self) -> UnsupportedReason | None:
        result = self._result
        return result if type(result) is UnsupportedReason else None

    @property
    def status(self) -> ValidationStatus:
        result = self._result
        if type(result) is not int:
            return ValidationStatus.UNSUPPORTED
        return ValidationStatus.VALID if result == 0 else ValidationStatus.INVALID

    @property
    def valid(self) -> bool:
        return self._result == 0 and type(self._result) is int

    @property
    def truncated(self) -> bool:
        result = self._result
        return type(result) is int and result > len(self.errors)

    def raise_for_errors(self) -> None:
        """Raise for an invalid or unsupported report. Return ``None`` on success."""
        result = self._result
        if type(result) is not int:
            raise UnsupportedOperationError(self)
        if result:
            if self.stage is ValidationStage.METADATA:
                raise SchemaMismatchError(self)
            raise ValidationError(self)

    def _values(self) -> tuple[object, ...]:
        return (*(getattr(self, name) for name in _REPORT_SLOTS), self._result)

    def __eq__(self, other: object) -> bool:
        if type(other) is not ValidationReport:
            return NotImplemented
        return self._values() == other._values()

    def __hash__(self) -> int:
        return hash(self._values())

    def __repr__(self) -> str:
        return (
            f"ValidationReport(operation={self.operation.value!r}, status={self.status.value!r}, "
            f"stage={None if self.stage is None else self.stage.value!r}, "
            f"rows_examined={self.rows_examined}, error_count={self.error_count}, "
            f"retained_errors={len(self.errors)}, truncated={self.truncated})"
        )

    __str__ = __repr__

    def __reduce__(self) -> tuple[object, ...]:
        return _restore_report, (self._values(),)


def _restore_report(values: tuple[object, ...]) -> ValidationReport:
    if type(values) is not tuple or len(values) != len(_REPORT_SLOTS) + 1:
        raise ValueError("invalid serialized ValidationReport")
    operation, stage, rows, errors, summary, execution, workspace, result = values
    operation = ValidationOperation(cast(str, operation))
    if type(execution) is not ExecutionStats or type(workspace) is not WorkspaceUsage:
        raise ValueError("invalid serialized ValidationReport")
    if type(errors) is not tuple or any(type(item) is not ValidationIssue for item in errors):
        raise ValueError("invalid serialized ValidationReport")
    if stage is None:
        if type(result) is not UnsupportedReason or rows != 0 or errors or summary is not None:
            raise ValueError("invalid serialized ValidationReport")
        return ValidationReport._unsupported(
            operation, result, requested_workers=execution.requested_workers,
            limit_bytes=workspace.limit_bytes,
        )
    stage = ValidationStage(cast(str, stage))
    if type(result) is not int or type(rows) is not int:
        raise ValueError("invalid serialized ValidationReport")
    cap = len(errors) if result > len(errors) else max(len(errors), 1 << 32)
    cap = min(cap, (1 << 32) - 1)
    if stage is ValidationStage.METADATA:
        if rows != 0:
            raise ValueError("invalid serialized ValidationReport")
        return ValidationReport._metadata(
            operation, result, errors, summary,  # type: ignore[arg-type]
            max_errors=cap, summarize=summary is not None,
            requested_workers=execution.requested_workers, workspace=workspace,
        )
    return ValidationReport._data(
        operation, rows, result, errors, summary,  # type: ignore[arg-type]
        max_errors=cap, summarize=summary is not None, execution=execution, workspace=workspace,
    )


def _checked_count(value: object) -> int:
    if type(value) is not int or not 0 <= value <= COUNT_MAX:
        _protocol("completed counts must be exact nonnegative integers")
    return value


def _check_outcome(
    operation: ValidationOperation, status: ValidationStatus, stage: ValidationStage | None,
) -> None:
    if (operation, status, stage) not in PERMITTED_OUTCOMES:
        _protocol(f"{operation.value} cannot finish {status.value} at stage {stage}")


def _check_sample(
    count: int, errors: tuple[ValidationIssue, ...], cap: int, stage: ValidationStage,
) -> None:
    if type(errors) is not tuple or len(errors) != min(count, cap):
        _protocol("retained issues must equal min(error_count, max_errors)")
    for issue in errors:
        if type(issue) is not ValidationIssue or SCOPE_STAGES[issue._shared[0]] is not stage:  # type: ignore[index]
            _protocol("retained issue scope does not match the report stage")


def _check_summary(
    count: int, summary: tuple[FailureCount, ...] | None, summarize: bool,
) -> None:
    if summary is None:
        if summarize:
            _protocol("summary requested but missing")
        return
    if not summarize or type(summary) is not tuple:
        _protocol("summary was not requested")
    total = 0
    for group in summary:
        if type(group) is not FailureCount or type(group.count) is not int or group.count <= 0:
            _protocol("invalid summary group")
        total += group.count
    if total != count:
        _protocol("summary counts do not reconcile with error_count")


def _check_workspace(workspace: WorkspaceUsage) -> None:
    if sum(size for _, size in workspace.categories) != workspace.managed_bytes:
        _protocol("workspace categories do not sum to managed bytes")


_ = field
