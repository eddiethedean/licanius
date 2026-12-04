from __future__ import annotations

from itertools import starmap
import sys
import typing

from . import (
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
    WorkspaceEstimate,
    _native,
)


def _option_int(name: str, value: object) -> int:
    if type(value) is not int or value < 0 or value > sys.maxsize:
        raise InvalidOptionError(f"{name} must be a nonnegative Python int within the native size range")
    return value


def _workers_option(workers: object) -> int:
    if type(workers) is not int or not 1 <= workers <= 64:
        raise InvalidOptionError("workers must be a Python int between 1 and 64")
    return workers


def _summary_option(summarize: object) -> None:
    if type(summarize) is not bool:
        raise InvalidOptionError("summarize must be an exact bool")


_ARROW_CAPACITY_FIELDS = (
    "report_bytes", "field_view_bytes", "sample_bytes", "schema_bytes",
    "partition_bytes", "scheduler_bytes", "summary_bytes", "text_scratch_bytes",
    "dictionary_cache_bytes", "report_fill_bytes",
)


def _arrow_capacities(values: tuple[int, ...]) -> tuple[tuple[str, int], ...]:
    report, views, samples, schema, partitions, scheduler, summary, text, dictionary, fill = values
    required = (
        ("report", report), ("primitive_field_views", views),
        ("sample_records", samples), ("schema_compatibility", schema),
    )
    if not (partitions or summary or text or dictionary or fill):
        return required

    extra = []
    if partitions:
        extra.extend((("worker_partitions", partitions), ("worker_handles", scheduler)))
    for name, size in (
        ("failure_summary", summary), ("text_scratch", text),
        ("dictionary_cache", dictionary), ("report_fill", fill),
    ):
        if size:
            extra.append((name, size))
    return required + tuple(extra)


def _capacities(data: dict[str, typing.Any], *, rows: bool) -> tuple[tuple[str, int], ...]:
    if not rows:
        return _arrow_capacities(tuple(data.get(name, 0) for name in _ARROW_CAPACITY_FIELDS))
    capacities = [
        ("report", data["report_bytes"]),
        ("row_field_slots", data["field_view_bytes"]),
        ("sample_records", data["sample_bytes"]),
        ("extra_key_samples", data["extra_sample_bytes"]),
    ]
    if data["conversion_bytes"]:
        capacities.append(("conversion_values", data["conversion_bytes"]))
    capacities.append(("schema_compatibility", data["schema_bytes"]))
    if data.get("summary_bytes"):
        capacities.append(("failure_summary", data["summary_bytes"]))
    if data.get("text_scratch_bytes"):
        capacities.append(("text_scratch", data["text_scratch_bytes"]))
    return tuple(capacities)


def _workspace_estimate_from_native(data: dict[str, typing.Any], mode: str, workers: int) -> WorkspaceEstimate:
    bound = data["effective_workers_upper_bound"]
    if mode != "arrow":
        assumptions = ("Python record traversal is serial",)
    elif workers == 1:
        assumptions = ("One requested Arrow partition",)
    else:
        assumptions = (
            "Reserve for the requested maximum before Arrow export",
            "Effective Arrow partitions depend on host availability and per-batch work",
        )
    return WorkspaceEstimate(
        data["required_bytes"], _capacities(data, rows=mode != "arrow"),
        data["estimate"], workers, bound, assumptions,
    )


# Native issue tuples contain the complete, checked field values. Assign the
# exact dataclass's slots directly before making the object visible.
_new_issue = object.__new__
_issue_slots = vars(ValidationIssue)
_set_issue_row = _issue_slots["row"].__set__
_set_issue_field_index = _issue_slots["field_index"].__set__
_set_issue_field = _issue_slots["field"].__set__
_set_issue_code = _issue_slots["code"].__set__


def _issue_from_native(
    row: int, field_index: int | None, field: str | None, code: str
) -> ValidationIssue:
    issue = _new_issue(ValidationIssue)
    _set_issue_row(issue, row)
    _set_issue_field_index(issue, field_index)
    _set_issue_field(issue, field)
    _set_issue_code(issue, code)
    return issue


def _arrow_report_from_native(data: tuple[typing.Any, ...]) -> ValidationReport:
    rows, count, managed, capacities, requested, effective, backends, summary, errors = data
    issues = tuple(starmap(_issue_from_native, errors)) if errors else ()
    return ValidationReport(
        rows, count, issues, count == 0, count > len(issues), managed,
        _arrow_capacities(capacities), requested, effective, backends,
        None if summary is None else tuple(FailureCount(*item) for item in summary),
    )


def _report_from_native(data: dict[str, typing.Any]) -> ValidationReport:
    summary = data.get("failure_summary")
    return ValidationReport(
        rows_examined=data["rows_examined"],
        error_count=data["error_count"],
        errors=tuple(starmap(_issue_from_native, data["errors"])),
        valid=data["valid"],
        truncated=data["truncated"],
        managed_bytes=data["managed_bytes"],
        capacities=_capacities(data, rows=data.get("row_mode", False)),
        requested_workers=data.get("requested_workers", 1),
        effective_workers=data["effective_workers"],
        simd_backends=data.get("simd_backends", ()),
        failure_summary=None if summary is None else tuple(FailureCount(*item) for item in summary),
    )


def _schema_issue_from_native(
    item: dict[str, typing.Any], annotation_aliases: tuple[str | None, ...],
) -> SchemaIssue:
    index = item["declaration_index"]
    alias = None
    if item["code"] == "physical_type" and index is not None and index < len(annotation_aliases):
        alias = annotation_aliases[index]
    return SchemaIssue(**item, annotation_alias=alias)


def _schema_report_from_native(
    data: dict[str, typing.Any], annotation_aliases: tuple[str | None, ...],
) -> SchemaReport:
    capacities = (
        ("schema_report", data["report_bytes"]),
        ("schema_issue_samples", data["sample_bytes"]),
    )
    if data.get("schema_name_lookup_bytes"):
        capacities += (("schema_name_lookup", data["schema_name_lookup_bytes"]),)
    return SchemaReport(
        issue_count=data["issue_count"],
        issues=tuple(_schema_issue_from_native(item, annotation_aliases) for item in data["issues"]),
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


def _translate_native_error(
    error: BaseException, *, annotation_aliases: tuple[str | None, ...] = (),
) -> LicaniusError:
    if isinstance(error, _native.NativeLimitExceededError):
        return LimitExceededError(getattr(error, "limit_name", "unknown"), getattr(error, "limit", 0))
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
            return SchemaMismatchError(_schema_report_from_native(report_data, annotation_aliases))
        return UnsupportedInputError(_bounded_error_text(error))
    if isinstance(error, _native.NativeProducerError):
        return ProducerError(_bounded_error_text(error))
    if isinstance(error, _native.NativeCountOverflowError):
        return CountOverflowError(str(error))
    if isinstance(error, _native.NativeInvalidOptionError):
        return InvalidOptionError(str(error))
    return ProducerError("producer or export callback failed")
