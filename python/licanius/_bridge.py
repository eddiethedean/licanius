from __future__ import annotations

from itertools import starmap
import sys
import typing

from . import (
    CountOverflowError,
    FailureCount,
    InvalidOptionError,
    JsonDocumentError,
    LicaniusError,
    LimitExceededError,
    MemoryBudgetError,
    ProducerError,
    SchemaIssue,
    SchemaError,
    SchemaMismatchError,
    SchemaReport,
    UnsupportedInputError,
    _NestedValidationIssue,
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


def _capacities(
    data: dict[str, typing.Any], *, rows: bool, json_mode: bool = False,
) -> tuple[tuple[str, int], ...]:
    capacities = [
        ("report", data["report_bytes"]),
        (
            "json_field_state" if json_mode else (
                "row_field_slots" if rows else "primitive_field_views"
            ),
            data["field_view_bytes"],
        ),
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
    if data.get("text_scratch_bytes"):
        capacities.append(("text_scratch", data["text_scratch_bytes"]))
    if data.get("json_string_scratch_bytes"):
        capacities.append(("json_string_scratch", data["json_string_scratch_bytes"]))
    if data.get("json_duplicate_key_bytes"):
        capacities.append(("json_duplicate_keys", data["json_duplicate_key_bytes"]))
    if data.get("json_parser_state_bytes"):
        capacities.append(("json_parser_state", data["json_parser_state_bytes"]))
    if data.get("dictionary_cache_bytes"):
        capacities.append(("dictionary_cache", data["dictionary_cache_bytes"]))
    if data.get("report_fill_bytes"):
        capacities.append(("report_fill", data["report_fill_bytes"]))
    return tuple(capacities)


def _workspace_estimate_from_native(data: dict[str, typing.Any], mode: str, workers: int) -> WorkspaceEstimate:
    bound = data["effective_workers_upper_bound"]
    if mode.startswith("json"):
        assumptions = ("Native JSON scanning is serial",)
    elif mode != "arrow":
        assumptions = ("Python record traversal is serial",)
    elif workers == 1:
        assumptions = ("One requested Arrow partition",)
    else:
        assumptions = (
            "Reserve for the requested maximum before Arrow export",
            "Effective Arrow partitions depend on host availability and per-batch work",
        )
    return WorkspaceEstimate(
        data["required_bytes"],
        _capacities(data, rows=mode != "arrow", json_mode=mode.startswith("json")),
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
_nested_issue_slots = vars(_NestedValidationIssue)
_set_nested_issue_path = _nested_issue_slots["path"].__set__
_set_nested_issue_path_truncated = _nested_issue_slots["path_truncated"].__set__


def _issue_from_native(
    row: int, field_index: int | None, field: str | None, code: str,
    *nested_path: tuple[str | int, ...] | bool,
) -> ValidationIssue:
    if nested_path:
        if len(nested_path) != 2:
            raise ValueError("nested issue data requires a path and truncation flag")
        issue = _new_issue(_NestedValidationIssue)
        _set_nested_issue_path(issue, nested_path[0])
        _set_nested_issue_path_truncated(issue, nested_path[1])
    else:
        issue = _new_issue(ValidationIssue)
    _set_issue_row(issue, row)
    _set_issue_field_index(issue, field_index)
    _set_issue_field(issue, field)
    _set_issue_code(issue, code)
    return issue


def _report_from_native(data: dict[str, typing.Any]) -> ValidationReport:
    summary = data.get("failure_summary")
    return ValidationReport(
        rows_examined=data["rows_examined"],
        error_count=data["error_count"],
        errors=tuple(starmap(_issue_from_native, data["errors"])),
        valid=data["valid"],
        truncated=data["truncated"],
        managed_bytes=data["managed_bytes"],
        capacities=_capacities(
            data,
            rows=data.get("row_mode", False),
            json_mode=data.get("json_mode", False),
        ),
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
    if isinstance(error, _native.NativeJsonDocumentError):
        return JsonDocumentError(
            getattr(error, "code", "invalid_json"),
            getattr(error, "byte_offset", 0),
        )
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
    if isinstance(error, _native.NativeSchemaError):
        return SchemaError(_bounded_error_text(error))
    return ProducerError("producer or export callback failed")
