"""Public exceptions shared by every reader."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ._reports import ValidationReport


class LicaniusError(Exception):
    """Base class for Licanius errors."""


class SchemaError(LicaniusError, ValueError):
    """A ValidationModel declaration is unsupported or inconsistent."""


class InvalidOptionError(LicaniusError, ValueError):
    """A reader setting, validation option or operation argument is invalid."""


class AdapterProtocolError(LicaniusError):
    """An adapter is incompatible or returned an inconsistent result."""


class LimitExceededError(LicaniusError):
    """An input or output ceiling was exceeded."""

    def __init__(self, limit_name: str, limit: int):
        self.limit_name = limit_name
        self.limit = limit
        super().__init__(f"{limit_name} exceeded ({limit})")

    def __reduce__(self) -> tuple[type[object], tuple[object, ...], dict[str, object]]:
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.limit_name, self.limit), state


class JsonDocumentError(LicaniusError, ValueError):
    """A top-level JSON document is malformed or violates its framing contract."""

    def __init__(self, code: str, byte_offset: int):
        self.code = code
        self.byte_offset = byte_offset
        super().__init__(f"{code} at byte {byte_offset}")

    def __reduce__(self) -> tuple[type[object], tuple[object, ...], dict[str, object]]:
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.code, self.byte_offset), state


class UnsupportedInputError(LicaniusError):
    """A source does not expose a supported representation."""


class MemoryBudgetError(LicaniusError, MemoryError):
    """The planned managed workspace exceeds the effective limit."""

    def __init__(self, required_bytes: int | None, budget_bytes: int):
        self.required_bytes = required_bytes
        self.budget_bytes = budget_bytes
        detail = "unknown" if required_bytes is None else str(required_bytes)
        super().__init__(f"managed workspace requires {detail} bytes; budget is {budget_bytes} bytes")

    def __reduce__(self) -> tuple[type[object], tuple[object, ...], dict[str, object]]:
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.required_bytes, self.budget_bytes), state


class CountOverflowError(LicaniusError, OverflowError):
    """An exact row or finding count exceeded its supported range."""


class ProducerError(LicaniusError):
    """A source producer, Arrow exporter or stream callback failed."""


class ReaderStateError(LicaniusError):
    """A reader session was used in an invalid order or from overlapping calls."""


class ReaderExhaustedError(ReaderStateError):
    """No further pass can start on this reader or session."""


class ValidationError(LicaniusError):
    """Raised by ValidationReport.raise_for_errors() for invalid data."""

    def __init__(self, report: ValidationReport):
        self.report = report
        super().__init__(f"validation found {report.error_count} issue(s)")

    def __reduce__(self) -> tuple[type[object], tuple[object, ...], dict[str, object]]:
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.report,), state


class SchemaMismatchError(ValidationError):
    """Raised by ValidationReport.raise_for_errors() for incompatible metadata."""

    args: tuple[object, ...]

    def __init__(self, report: ValidationReport):
        super().__init__(report)
        self.args = (f"schema check found {report.error_count} issue(s)",)


class UnsupportedOperationError(UnsupportedInputError):
    """Raised by ValidationReport.raise_for_errors() for an unsupported request."""

    def __init__(self, report: ValidationReport):
        self.report = report
        reason = report.unsupported
        super().__init__(
            "validation unsupported" if reason is None
            else f"{reason.adapter} does not support {reason.feature}"
        )

    def __reduce__(self) -> tuple[type[object], tuple[object, ...], dict[str, object]]:
        return type(self), (self.report,), {**self.__dict__, "args": self.args}
