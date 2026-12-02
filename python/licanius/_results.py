from __future__ import annotations

from dataclasses import MISSING, dataclass, field, fields


class LicaniusError(Exception):
    """Base class for Licanius errors."""

    __module__ = "licanius"


class SchemaError(LicaniusError, ValueError):
    """A ValidationModel declaration is unsupported or inconsistent."""

    __module__ = "licanius"


class InvalidOptionError(LicaniusError, ValueError):
    """A validation cap or managed workspace budget is invalid."""

    __module__ = "licanius"


class LimitExceededError(LicaniusError):
    """An iterable contains more items than the caller's explicit limit."""

    __module__ = "licanius"

    def __init__(self, limit_name: str, limit: int):
        self.limit_name = limit_name
        self.limit = limit
        super().__init__(f"{limit_name} exceeded ({limit})")

    def __reduce__(self):
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.limit_name, self.limit), state


class UnsupportedInputError(LicaniusError):
    """An input does not expose a supported Arrow or Python-row representation."""

    __module__ = "licanius"


@dataclass(frozen=True, slots=True)
class SchemaIssue:

    __module__ = "licanius"

    code: str
    name: str
    declaration_index: int | None = None
    source_index: int | None = None
    expected_type: str | None = None
    actual_type: str | None = None


@dataclass(frozen=True, slots=True)
class SchemaReport:

    __module__ = "licanius"

    issue_count: int
    issues: tuple[SchemaIssue, ...]
    valid: bool
    truncated: bool
    managed_bytes: int
    capacities: tuple[tuple[str, int], ...]


class SchemaMismatchError(UnsupportedInputError):
    """The input's Arrow names, order, or physical child types differ."""

    __module__ = "licanius"

    def __init__(self, report: SchemaReport):
        self.report = report
        super().__init__(f"Arrow schema has {report.issue_count} compatibility issue(s)")

    def __reduce__(self):
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.report,), state


class MemoryBudgetError(LicaniusError, MemoryError):
    """The planned native call workspace exceeds the explicit per-call budget."""

    __module__ = "licanius"

    def __init__(self, required_bytes: int | None, budget_bytes: int):
        self.required_bytes = required_bytes
        self.budget_bytes = budget_bytes
        detail = "unknown" if required_bytes is None else str(required_bytes)
        super().__init__(f"managed workspace requires {detail} bytes; budget is {budget_bytes} bytes")

    def __reduce__(self):
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.required_bytes, self.budget_bytes), state


class CountOverflowError(LicaniusError, OverflowError):
    """An exact row or validation error count exceeded its supported range."""

    __module__ = "licanius"


class ProducerError(LicaniusError):
    """An Arrow exporter, stream callback, or Python row producer failed."""

    __module__ = "licanius"


class ValidationError(LicaniusError):
    """Raised by ValidationReport.raise_for_errors()."""

    __module__ = "licanius"

    def __init__(self, report: ValidationReport):
        self.report = report
        super().__init__(f"validation found {report.error_count} issue(s)")

    def __reduce__(self):
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.report,), state


@dataclass(frozen=True, slots=True)
class ValidationIssue:

    __module__ = "licanius"

    row: int
    field_index: int | None
    field: str | None
    code: str


@dataclass(frozen=True, slots=True)
class FailureCount:
    """An exact count of a primary error code for one declared field or row shape."""

    __module__ = "licanius"

    field_index: int | None
    field: str | None
    code: str
    count: int


@dataclass(frozen=True, slots=True)
class ValidationReport:

    __module__ = "licanius"

    rows_examined: int
    error_count: int
    errors: tuple[ValidationIssue, ...]
    valid: bool
    truncated: bool
    managed_bytes: int
    capacities: tuple[tuple[str, int], ...]

    requested_workers: int = field(default=1, compare=False)
    effective_workers: int | None = field(default=None, compare=False)
    simd_backends: tuple[str, ...] = field(default=(), compare=False)
    failure_summary: tuple[FailureCount, ...] | None = None

    def __setstate__(self, state: list[object]) -> None:
        _restore_report_state(self, state)

    def raise_for_errors(self) -> None:
        if not self.valid:
            raise ValidationError(self)


@dataclass(frozen=True, slots=True)
class WorkspaceEstimate:

    __module__ = "licanius"

    required_bytes: int
    categories: tuple[tuple[str, int], ...]
    estimate: str
    requested_workers: int = 1
    effective_workers_upper_bound: int = 1
    worker_assumptions: tuple[str, ...] = ()

    def __setstate__(self, state: list[object]) -> None:
        _restore_report_state(self, state)


def _restore_report_state(report: ValidationReport | WorkspaceEstimate, state: list[object]) -> None:
    # Frozen, slotted dataclasses pickle field values in declaration order.
    # The published 0.2.0 objects omit the appended execution fields.
    for index, slot in enumerate(fields(report)):
        value = state[index] if index < len(state) else slot.default
        if value is MISSING:
            raise ValueError(f"serialized report is missing {slot.name}")
        object.__setattr__(report, slot.name, value)
