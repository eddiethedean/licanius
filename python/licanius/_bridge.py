from __future__ import annotations

import re
import typing

from . import _native
from ._results import (
    CountOverflowError,
    FailureCount,
    InvalidOptionError,
    LicaniusError,
    LimitExceededError,
    MemoryBudgetError,
    ProducerError,
    SchemaIssue,
    SchemaMismatchError,
    SchemaReport,
    UnsupportedInputError,
    ValidationIssue,
    ValidationReport,
)


def _capacities(data: dict[str, typing.Any], *, rows: bool) -> tuple[tuple[str, int], ...]:
    capacities = [
        ("report", data["report_bytes"]),
        ("row_field_slots" if rows else "primitive_field_views", data["field_view_bytes"]),
        ("sample_records", data["sample_bytes"]),
    ]
    if rows:
        capacities.append(("extra_key_samples", data["extra_sample_bytes"]))
        if data["conversion_bytes"]:
            capacities.append(("conversion_values", data["conversion_bytes"]))
    capacities.append(("schema_compatibility", data["schema_bytes"]))
    if data.get("partition_bytes"):
        capacities.append(("worker_partitions", data["partition_bytes"]))
        capacities.append(("worker_handles", data["scheduler_bytes"]))
    if data.get("summary_bytes"):
        capacities.append(("failure_summary", data["summary_bytes"]))
    return tuple(capacities)


def _report_from_native(data: dict[str, typing.Any]) -> ValidationReport:
    summary = data.get("failure_summary")
    return ValidationReport(
        rows_examined=data["rows_examined"],
        error_count=data["error_count"],
        errors=tuple(ValidationIssue(*item) for item in data["errors"]),
        valid=data["valid"],
        truncated=data["truncated"],
        managed_bytes=data["managed_bytes"],
        capacities=_capacities(data, rows=data.get("row_mode", False)),
        requested_workers=data.get("requested_workers", 1),
        effective_workers=data["effective_workers"],
        simd_backends=data.get("simd_backends", ()),
        failure_summary=None if summary is None else tuple(FailureCount(*item) for item in summary),
    )


def _schema_report_from_native(data: dict[str, typing.Any]) -> SchemaReport:
    capacities = (
        ("schema_report", data["report_bytes"]),
        ("schema_issue_samples", data["sample_bytes"]),
    )
    if data.get("schema_name_lookup_bytes"):
        capacities += (("schema_name_lookup", data["schema_name_lookup_bytes"]),)
    return SchemaReport(
        issue_count=data["issue_count"],
        issues=tuple(SchemaIssue(**item) for item in data["issues"]),
        valid=data["valid"],
        truncated=data["truncated"],
        managed_bytes=data["managed_bytes"],
        capacities=capacities,
    )


def _bounded_error_text(error: BaseException) -> str:
    # Native producer messages may be supplied by an external callback. Keep
    # the public exception bounded; the original error remains its cause.
    text = str(error)
    prefix = text[:1024].encode("utf-8", errors="replace")
    if len(text) <= 1024 and len(prefix) <= 1024:
        return prefix.decode("utf-8")
    return prefix[:1021].decode("utf-8", errors="ignore") + "…"


def _translate_native_error(error: BaseException) -> LicaniusError:
    if isinstance(error, _native.NativeLimitExceededError):
        match = re.search(r"(max_batches|max_rows) exceeded \((\d+)\)", str(error))
        return LimitExceededError(match.group(1), int(match.group(2))) if match else LimitExceededError("unknown", 0)
    if isinstance(error, _native.NativeMemoryBudgetError):
        return MemoryBudgetError(
            getattr(error, "required_bytes", None),
            getattr(error, "budget_bytes", 0),
        )
    if isinstance(error, _native.NativeUnsupportedInputError):
        return UnsupportedInputError(_bounded_error_text(error))
    if isinstance(error, _native.NativeSchemaMismatchError):
        report_data = getattr(error, "report", None)
        if report_data is not None:
            return SchemaMismatchError(_schema_report_from_native(report_data))
        return UnsupportedInputError(_bounded_error_text(error))
    if isinstance(error, _native.NativeProducerError):
        return ProducerError(_bounded_error_text(error))
    if isinstance(error, _native.NativeCountOverflowError):
        return CountOverflowError(str(error))
    if isinstance(error, _native.NativeInvalidOptionError):
        return InvalidOptionError(str(error))
    return ProducerError("producer or export callback failed")
