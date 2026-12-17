from __future__ import annotations

from functools import cache
from itertools import starmap
import sys
import typing

import licanius as _api

if typing.TYPE_CHECKING:
    from . import _native


def _option_int(name: str, value: object) -> int:
    if type(value) is not int or value < 0 or value > sys.maxsize:
        raise _api.InvalidOptionError(f"{name} must be a nonnegative Python int within the native size range")
    return value


def _workers_option(workers: object) -> int:
    if type(workers) is not int or not 1 <= workers <= 64:
        raise _api.InvalidOptionError("workers must be a Python int between 1 and 64")
    return workers


def _summary_option(summarize: object) -> None:
    if type(summarize) is not bool:
        raise _api.InvalidOptionError("summarize must be an exact bool")


def _capacities(
    data: _native._CapacityData, *, rows: bool, json_mode: bool = False,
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
        capacities.append(("extra_key_samples", data.get("extra_sample_bytes", 0)))
        if data.get("conversion_bytes"):
            capacities.append(("conversion_values", data["conversion_bytes"]))
    capacities.append(("schema_compatibility", data["schema_bytes"]))
    if data.get("partition_bytes"):
        capacities.append(("worker_partitions", data["partition_bytes"]))
        capacities.append(("worker_handles", data["scheduler_bytes"]))
    if data.get("dataset_bytes"):
        capacities.append(("dataset_rules", data["dataset_bytes"]))
    if data.get("predicate_bytes"):
        capacities.append(("predicates", data["predicate_bytes"]))
    if data.get("summary_bytes"):
        capacities.append(("failure_summary", data["summary_bytes"]))
    if data.get("exact_arithmetic_bytes"):
        capacities.append(("exact_arithmetic", data["exact_arithmetic_bytes"]))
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
    member_spans = data.get("json_member_span_bytes", 0)
    if data.get("nested_path_bytes") or member_spans:
        capacities.append(("nested_path", data["nested_path_bytes"]))
    if member_spans:
        capacities.append(("json_member_spans", member_spans))
    return tuple(capacities)


def _workspace_assumptions(mode: str, workers: int, estimate: str, ordered: bool) -> tuple[str, ...]:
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


def _workspace_estimate_from_native(data: _native._WorkspaceData, mode: str, workers: int) -> _api.WorkspaceEstimate:
    estimate = data["estimate"]
    return _api.WorkspaceEstimate(
        data["required_bytes"],
        _capacities(data, rows=not mode.startswith("arrow"), json_mode=mode.startswith("json")),
        estimate, workers, data["effective_workers_upper_bound"],
        _workspace_assumptions(mode, workers, estimate, bool(data.get("dataset_bytes"))),
    )


@cache
def _issue_factory() -> typing.Callable[..., _api.ValidationIssue]:
    # Resolve the public classes after package initialization. Native issue
    # tuples contain checked values, so bind the exact slots once.
    new_issue = object.__new__
    issue_type = _api.ValidationIssue
    nested_issue_type = _api._NestedValidationIssue
    component_issue_type = _api._ComponentValidationIssue
    predicate_issue_type = _api._PredicateValidationIssue
    set_rule_id = vars(predicate_issue_type)["rule_id"].__set__
    set_component = vars(component_issue_type)["component"].__set__
    issue_slots = vars(issue_type)
    set_row = issue_slots["row"].__set__
    set_field_index = issue_slots["field_index"].__set__
    set_field = issue_slots["field"].__set__
    set_code = issue_slots["code"].__set__
    nested_slots = vars(nested_issue_type)
    set_path = nested_slots["path"].__set__
    set_path_truncated = nested_slots["path_truncated"].__set__

    def from_native(
        row: int, field_index: int | None, field: str | None, code: str,
        path: tuple[str | int, ...] | None = None, path_truncated: bool = False,
        component: str | None = None,
        rule_id: str | None = None,
    ) -> _api.ValidationIssue:
        issue: _api.ValidationIssue
        if rule_id is not None:
            issue = new_issue(predicate_issue_type)
            set_path(issue, path if path is not None else ())
            set_path_truncated(issue, path_truncated)
            set_rule_id(issue, rule_id)
        elif component is not None:
            issue = new_issue(component_issue_type)
            set_path(issue, path if path is not None else ())
            set_path_truncated(issue, path_truncated)
            set_component(issue, component)
        elif path is not None:
            issue = new_issue(nested_issue_type)
            set_path(issue, path)
            set_path_truncated(issue, path_truncated)
        else:
            issue = new_issue(issue_type)
        set_row(issue, row)
        set_field_index(issue, field_index)
        set_field(issue, field)
        set_code(issue, code)
        return issue

    return from_native


def _report_from_native(data: _native._ValidationData) -> _api.ValidationReport:
    summary = data.get("failure_summary")
    return _api.ValidationReport(
        rows_examined=data["rows_examined"],
        error_count=data["error_count"],
        errors=tuple(starmap(_issue_factory(), data["errors"])),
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
        failure_summary=None if summary is None else tuple(_api.FailureCount(*item) for item in summary),
    )


def _schema_issue_from_native(
    item: _native._SchemaIssueData, annotation_aliases: tuple[str | None, ...],
) -> _api.SchemaIssue:
    index = item["declaration_index"]
    alias = None
    if item["code"] == "physical_type" and index is not None and index < len(annotation_aliases):
        alias = annotation_aliases[index]
    return _api.SchemaIssue(**item, annotation_alias=alias)


def _schema_report_from_native(
    data: _native._SchemaReportData, annotation_aliases: tuple[str | None, ...],
) -> _api.SchemaReport:
    capacities: tuple[tuple[str, int], ...] = (
        ("schema_report", data["report_bytes"]),
        ("schema_issue_samples", data["sample_bytes"]),
    )
    if data.get("schema_name_lookup_bytes"):
        capacities += (("schema_name_lookup", data["schema_name_lookup_bytes"]),)
    return _api.SchemaReport(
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
) -> _api.LicaniusError:
    from . import _native

    if isinstance(error, _native.NativeJsonDocumentError):
        return _api.JsonDocumentError(
            getattr(error, "code", "invalid_json"),
            getattr(error, "byte_offset", 0),
        )
    if isinstance(error, _native.NativeLimitExceededError):
        return _api.LimitExceededError(getattr(error, "limit_name", "unknown"), getattr(error, "limit", 0))
    if isinstance(error, _native.NativeMemoryBudgetError):
        return _api.MemoryBudgetError(
            getattr(error, "required_bytes", None),
            getattr(error, "budget_bytes", 0),
        )
    if isinstance(error, _native.NativeUnsupportedInputError):
        return _api.UnsupportedInputError(_bounded_error_text(error))
    if isinstance(error, _native.NativeSchemaMismatchError):
        report_data = getattr(error, "report", None)
        if report_data is not None:
            return _api.SchemaMismatchError(_schema_report_from_native(report_data, annotation_aliases))
        return _api.UnsupportedInputError(_bounded_error_text(error))
    if isinstance(error, _native.NativeProducerError):
        return _api.ProducerError(_bounded_error_text(error))
    if isinstance(error, _native.NativeCountOverflowError):
        return _api.CountOverflowError(str(error))
    if isinstance(error, _native.NativeInvalidOptionError):
        return _api.InvalidOptionError(str(error))
    if isinstance(error, _native.NativeSchemaError):
        return _api.SchemaError(_bounded_error_text(error))
    return _api.ProducerError("producer or export callback failed")
