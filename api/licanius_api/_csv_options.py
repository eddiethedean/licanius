"""Immutable reader-local settings and owned CSV stream results."""
from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Literal

from ._compiled import StructBinding, _strip
from ._errors import InvalidOptionError
from ._reports import ValidationIssue
from ._settings import check_bool, check_size


def _string(value: object) -> str:
    if type(value) is not str:
        raise InvalidOptionError("expected exact CSV strings")
    try:
        value.encode()
    except UnicodeError:
        raise InvalidOptionError("expected Unicode scalar values") from None
    return value


def _tokens(value: object) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise InvalidOptionError("expected a sequence of CSV tokens")
    items = tuple(_string(s) for s in value)
    if len(set(items)) != len(items):
        raise InvalidOptionError("duplicate CSV tokens")
    return items


def mapping(name: str, value: object) -> object:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise InvalidOptionError("expected a CSV mapping")
    out: dict[str, object] = {}
    for k, v in value.items():
        key = _string(k)
        if name == "header_map":
            out[key] = _string(v)
        elif name == "column_null_tokens":
            out[key] = _tokens(v)
        else:
            if not isinstance(v, Mapping) or not v:
                raise InvalidOptionError("expected field format settings")
            fmt = {_string(n): _tokens(t) if n in ("true_values", "false_values") else _string(t)
                   for n, t in v.items()}
            out[key] = MappingProxyType(fmt)
    if name == "header_map" and len(set(out.values())) != len(out):
        raise InvalidOptionError("duplicate header map destinations")
    return MappingProxyType(out)


def compile_columns(root: StructBinding, nulls: Mapping[str, Sequence[str]] | None,
                    formats: Mapping[str, Mapping[str, Any]] | None, coerce: bool) -> list[tuple[Any, ...]]:
    columns: list[tuple[Any, ...]] = []
    if not nulls and not formats:
        return columns
    fields = {f.name: (i, f) for i, f in enumerate(root.active)}
    keys: list[str] = list(nulls) if nulls else []
    if formats:
        keys.extend(formats)
    for key in dict.fromkeys(keys):
        if key not in fields:
            raise InvalidOptionError("unknown CSV field")
        i, field = fields[key]
        fmt: Mapping[str, Any] = (formats or {}).get(key, {})
        yes, no = fmt.get("true_values", ()), fmt.get("false_values", ())
        point, group, pattern = fmt.get("decimal_point", "."), fmt.get("thousands"), fmt.get("pattern")
        decimal_point = None
        if fmt:
            if not coerce or field.node.kind != "scalar":
                raise InvalidOptionError("column_formats requires a scalar target and coerce=True")
            ty, _, meta = _strip(field.node.annotation)
            kind = getattr(ty, "__name__", "")
            if ty is bool or kind == "Bool":
                valid = (set(fmt) == {"true_values", "false_values"} and bool(yes and no)
                         and not set(yes).intersection(no) and all(len(t) <= 128 for t in (*yes, *no)))
            elif ty in (dt.date, dt.datetime) or kind == "Date32":
                suffix = ""
                if ty is dt.datetime:
                    utc = any(getattr(m, "timezone", None) == "UTC" for m in meta)
                    suffix = r"[T ]HH:mm:ss(?:\.S{1,9})?" + ("Z" if utc else "")
                valid = (set(fmt) == {"pattern"} and isinstance(pattern, str) and
                         re.fullmatch(r"(?:YYYY-MM-DD|DD/MM/YYYY|MM/DD/YYYY)" + suffix, pattern) is not None)
            else:
                valid = ((ty in (int, float, Decimal) or re.fullmatch(r"(?:U?Int|Float)(?:8|16|32|64)", kind) is not None)
                         and set(fmt) <= {"decimal_point", "thousands"} and point in (".", ",")
                         and group in (None, ".", ",", " ", "'", "_") and group != point)
                if valid:
                    decimal_point = ord(point)
            if not valid:
                raise InvalidOptionError("incompatible CSV field format")
        columns.append((i, (nulls or {}).get(key), yes, no, decimal_point, ord(group) if group else None, pattern))
    return columns


@dataclass(frozen=True, slots=True)
class CsvProgress:
    bytes_processed: int = 0
    rows_examined: int = 0
    rows_rejected: int = 0
    comments_skipped: int = 0
    rows_skipped_after_header: int = 0
    blank_rows_skipped: int = 0

    @property
    def rows_accepted(self) -> int:
        return (self.rows_examined - self.rows_rejected - self.comments_skipped
                - self.rows_skipped_after_header - self.blank_rows_skipped)


@dataclass(frozen=True, slots=True)
class CsvEvent:
    kind: Literal["accepted", "rejected"]
    row_index: int
    start: int
    end: int
    row: dict[str, object] | None
    raw_bytes: bytes | None
    error_count: int
    errors: tuple[ValidationIssue, ...]

    @property
    def truncated(self) -> bool:
        return self.error_count > len(self.errors)


@dataclass(frozen=True)
class Delivery:
    operation: str
    include_raw: bool = False
    max_row_errors: int = 0
    batch_rows: int = 0
    batch_bytes: int = 0

    def __post_init__(self) -> None:
        check_bool("include_raw", self.include_raw)
        check_size("max_row_errors", self.max_row_errors)
        check_size("batch_rows", self.batch_rows)
        check_size("max_batch_output_bytes", self.batch_bytes)
        if self.operation == "batches" and not (self.batch_rows and self.batch_bytes):
            raise InvalidOptionError("batch limits must be positive")

    @property
    def events(self) -> bool:
        return self.operation in ("events", "invalid_rows", "located")

    @property
    def reject(self) -> bool:
        return self.operation in ("invalid_rows", "invalid_csv")


class Tracker:
    def __init__(self, cursor: Any):
        self.cursor = cursor
        self.rejected: int | None = None
        self.last = CsvProgress()

    def snapshot(self) -> CsvProgress:
        if self.cursor is not None:
            values = list(self.cursor.progress())
            if self.rejected is not None:
                values[2] = self.rejected
            self.last = CsvProgress(*values)
        return self.last

    def finish(self) -> None:
        self.snapshot()
        self.cursor = None
