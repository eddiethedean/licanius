"""Public exceptions shared by every reader."""

from __future__ import annotations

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


class CsvDocumentError(LicaniusError, ValueError):
    """Invalid UTF-8 or CSV framing at an absolute byte offset."""

    def __init__(self, code: str, byte_offset: int):
        self.code = code
        self.byte_offset = byte_offset
        super().__init__(f"{code} at byte {byte_offset}")

    def __reduce__(self) -> tuple[type[object], tuple[str, int]]:
        return type(self), (self.code, self.byte_offset)


class JsonDocumentError(LicaniusError, ValueError):
    """A top-level JSON document is malformed or violates its framing contract."""

    def __init__(self, code: str, byte_offset: int):
        self.code = code
        self.byte_offset = byte_offset
        super().__init__(f"{code} at byte {byte_offset}")

    def __reduce__(self) -> tuple[type[object], tuple[object, ...], dict[str, object]]:
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.code, self.byte_offset), state


class ColumnLengthError(LicaniusError, ValueError):
    """Columns in a mapping have different lengths."""

    def __init__(self, column_name: str, expected_length: int, actual_length: int):
        self.column_name = column_name
        self.expected_length = expected_length
        self.actual_length = actual_length
        super().__init__(f"column {column_name!r} has length {actual_length}, expected {expected_length}")

    def __reduce__(self) -> tuple[type[object], tuple[object, ...]]:
        return type(self), (self.column_name, self.expected_length, self.actual_length)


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
