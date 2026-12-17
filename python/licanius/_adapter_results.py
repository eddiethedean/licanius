"""Validate the shared adapter payload before constructing public results."""

from __future__ import annotations

from itertools import starmap
from sys import maxsize
from typing import TYPE_CHECKING, NoReturn, TypeGuard, cast

import licanius as lc

from . import FailureCount, UnsupportedReason, ValidationIssue, ValidationReport
from ._adapter_protocol import (
    AdapterName,
    CompactValidationData,
    Failure,
    FailurePayload,
    IssueData,
    OperationName,
    SchemaData,
    SchemaIssueData,
    Unsupported,
    UnsupportedPayload,
    ValidationData,
    WorkspaceData,
)
from ._bridge import _issue_factory
from . import _diagnostics, _providers

COUNT_MAX = (1 << 64) - 1
FIELD_MAX = (1 << 32) - 1


def _invalid(name: str) -> NoReturn:
    raise TypeError(f"invalid adapter report {name}")


def _integer(value: object, maximum: int) -> TypeGuard[int]:
    return type(value) is int and 0 <= value <= maximum


def _text(value: object, limit: int, *, allow_empty: bool = False) -> TypeGuard[str]:
    if type(value) is not str or (not value and not allow_empty) or len(value) > limit:
        return False
    try:
        return len(value.encode("utf-8")) <= limit
    except UnicodeError:
        return False


def _code(value: object) -> TypeGuard[str]:
    return (
        type(value) is str and 0 < len(value) <= 64
        and value.isascii() and value.replace("_", "a").isalnum()
    )


def _rule_id(value: object) -> TypeGuard[str]:
    return _code(value) and not value[0].isdigit()


def _path(value: object) -> TypeGuard[tuple[str | int, ...]]:
    return type(value) is tuple and len(value) <= 16 and all(
        _integer(segment, maxsize) or _text(segment, 256, allow_empty=True) for segment in value
    )


def _coordinates(index: object, name: object, code: object) -> bool:
    return (
        (index is None or _integer(index, FIELD_MAX))
        and (name is None or _text(name, 256, allow_empty=True))
        and _code(code)
    )


def _detail_issue(item: tuple[object, ...]) -> ValidationIssue:
    row, field_index, field, code = item[:4]
    path = item[4]
    truncated = item[5]
    component = item[6] if len(item) >= 7 else None
    rule = item[7] if len(item) == 8 else None
    if not (
        (path is None or _path(path))
        and type(truncated) is bool
        and (component is None or _code(component))
        and (len(item) != 8 or _rule_id(rule))
        and (component is None or rule is None)
    ):
        _invalid("issue coordinates")
    if path is not None and not _diagnostics.path_fits(path, truncated):
        _invalid("issue coordinates")
    return _issue_factory()(row, field_index, field, code, path, truncated, component, rule)


def _summary(value: object, errors: int) -> tuple[FailureCount, ...] | None:
    if value is None:
        return None
    if type(value) is not tuple:
        _invalid("summary")
    total = 0
    counts = []
    for bucket in value:
        if type(bucket) is not tuple or len(bucket) != 4:
            _invalid("summary bucket")
        index, name, code, count = bucket
        if not _coordinates(index, name, code) or not _integer(count, COUNT_MAX) or count == 0:
            _invalid("summary bucket")
        total += count
        counts.append(FailureCount(index, name, code, count))
    if total != errors:
        _invalid("summary count")
    return tuple(counts)


def _validation_issues(items: tuple[IssueData, ...], rows: int) -> tuple[ValidationIssue, ...]:
    if not items:
        return ()
    checker = _providers._native_diagnostic("check_issue_prefix")
    if checker is not None:
        invalid = checker(items, rows)
        if invalid is not None:
            _invalid(invalid)
        return tuple(starmap(_issue_factory(), items))

    # A substitute provider in a pure Python installation has no native checker.
    issues = []
    previous = 0
    factory = _issue_factory()
    valid_fields: set[str] = set()
    valid_codes: set[str] = set()
    for item in items:
        if type(item) is not tuple or len(item) not in (4, 6, 7, 8):
            _invalid("issue fields")
        row, index, name, code = item[:4]
        if type(row) is not int or not previous <= row < rows:
            _invalid("issue row")
        if index is not None and not _integer(index, FIELD_MAX):
            _invalid("issue coordinates")
        if name is not None:
            if type(name) is not str:
                _invalid("issue coordinates")
            if name not in valid_fields:
                if not _text(name, 256, allow_empty=True):
                    _invalid("issue coordinates")
                valid_fields.add(name)
        if type(code) is not str:
            _invalid("issue coordinates")
        if code not in valid_codes:
            if not _code(code):
                _invalid("issue coordinates")
            valid_codes.add(code)
        issues.append(factory(row, index, name, code) if len(item) == 4 else _detail_issue(item))
        previous = row
    return tuple(issues)


def report_from_payload(
    value: object, cap: int, workers: int | None = None, summarize: bool | None = None,
) -> ValidationReport:
    checker = None
    if type(value) is tuple and len(value) == 9:
        checker = _providers._native_diagnostic("check_validation_wire")
        compact = cast(CompactValidationData, value) if TYPE_CHECKING else value
        rows, count, items, managed, capacities, requested, effective, backends, summary = compact
    elif type(value) is dict and value.keys() == ValidationData.__required_keys__:
        payload = cast(ValidationData, value)
        rows, count, items = payload["rows_examined"], payload["error_count"], payload["errors"]
        managed, capacities = payload["managed_bytes"], payload["capacities"]
        requested, effective = payload["requested_workers"], payload["effective_workers"]
        backends, summary = payload["simd_backends"], payload["failure_summary"]
    else:
        _invalid("fields")
    if checker is not None:
        invalid = checker(value, cap)
        if invalid is not None:
            _invalid(invalid)
        issues = tuple(starmap(_issue_factory(), items)) if items else ()
    else:
        if not _integer(rows, COUNT_MAX) or not _integer(count, COUNT_MAX):
            _invalid("counts")
        if type(items) is not tuple or len(items) != min(cap, count):
            _invalid("diagnostic prefix")
        issues = _validation_issues(items, rows)
        if not _capacities(capacities):
            _invalid("capacities")
        if not (
            _integer(managed, maxsize)
            and _integer(requested, 64)
            and requested >= 1
            and _integer(effective, requested)
            and type(backends) is tuple
            and len(backends) <= 3
            and all(type(name) is str and name in ("portable", "neon", "avx2") for name in backends)
        ):
            _invalid("runtime metadata")
    if workers is not None and requested != workers:
        _invalid("requested workers")
    if summarize is not None and (summary is not None) != summarize:
        _invalid("summary availability")
    return ValidationReport(
        rows, count, issues, count == 0, count > cap, managed, capacities,
        requested, effective, backends, _summary(summary, count) if summary is not None else None,
    )


def unsupported_reason(
    adapter: AdapterName, operation: OperationName, reason: Unsupported,
) -> UnsupportedReason:
    path = reason.path
    if not _code(reason.feature) or (
        path is not None and (not _path(path) or not _providers.diagnostics.capability_path_fits(path))
    ):
        _invalid("unsupported reason")
    if reason.rule_id is not None and not _rule_id(reason.rule_id):
        _invalid("unsupported rule ID")
    return UnsupportedReason(adapter, operation, reason.feature, reason.path, reason.rule_id)


def unsupported_report(
    adapter: AdapterName, operation: OperationName, reason: Unsupported,
) -> ValidationReport:
    return ValidationReport(
        0, None, (), False, False, 0, (),
        requested_workers=0, effective_workers=0,
        unsupported=unsupported_reason(adapter, operation, reason),
    )


def normalized_from_payload(
    value: object, cap: int, workers: int | None = None, summarize: bool | None = None,
) -> tuple[ValidationReport, object | None]:
    if type(value) is not tuple or len(value) != 2:
        _invalid("normalization result")
    scanned = report_from_payload(value[0], cap, workers, summarize)
    output = value[1]
    if (output is not None) != scanned.valid:
        _invalid("normalization output")
    return scanned, output


def _capacities(value: object) -> TypeGuard[tuple[tuple[str, int], ...]]:
    return type(value) is tuple and len(value) <= 64 and all(
        type(item) is tuple and len(item) == 2
        and _code(item[0]) and _integer(item[1], maxsize)
        for item in value
    )


def schema_report_from_payload(
    value: object, cap: int, aliases: tuple[str | None, ...],
) -> lc.SchemaReport:
    if type(value) is not dict or value.keys() != SchemaData.__required_keys__:
        _invalid("schema report fields")
    data = cast(SchemaData, value)
    count, items = data["issue_count"], data["issues"]
    if (
        not _integer(count, COUNT_MAX) or type(items) is not tuple
        or len(items) > count or len(items) > cap
        or not _integer(data["managed_bytes"], maxsize)
        or not _capacities(data["capacities"])
    ):
        _invalid("schema report counts")
    issues = []
    for item in items:
        if type(item) is not dict or item.keys() != SchemaIssueData.__required_keys__:
            _invalid("schema issue fields")
        index = item["declaration_index"]
        if not (
            _coordinates(index, item["name"], item["code"])
            and (item["source_index"] is None or _integer(item["source_index"], FIELD_MAX))
            and all(name is None or _text(name, 1024) for name in (item["expected_type"], item["actual_type"]))
        ):
            _invalid("schema issue coordinates")
        alias = (
            aliases[index] if index is not None and index < len(aliases)
            and item["code"] == "physical_type" else None
        )
        issues.append(lc.SchemaIssue(**item, annotation_alias=alias))
    return lc.SchemaReport(count, tuple(issues), count == 0, count > len(issues), data["managed_bytes"], data["capacities"])


def workspace_from_payload(value: object, mode: str, workers: int) -> lc.WorkspaceEstimate:
    from ._bridge import _workspace_assumptions

    if type(value) is not dict or value.keys() != WorkspaceData.__required_keys__:
        _invalid("workspace fields")
    data = cast(WorkspaceData, value)
    bound = data["effective_workers_upper_bound"]
    if (
        not _integer(data["required_bytes"], maxsize)
        or not _integer(bound, workers) or bound < 1
        or not _capacities(data["capacities"])
        or not _code(data["estimate"])
    ):
        _invalid("workspace counts")
    return lc.WorkspaceEstimate(
        data["required_bytes"], data["capacities"], data["estimate"], workers, bound,
        _workspace_assumptions(mode, workers, data["estimate"], "dataset_rules" in dict(data["capacities"])),
    )


def raise_failure(failure: Failure, cap: int = 0, aliases: tuple[str | None, ...] = ()) -> NoReturn:
    from ._bridge import _bounded_error_text

    code, detail = failure.code, failure.detail
    error: BaseException
    text = _bounded_error_text(Exception(detail)) if type(detail) is str else code
    if code == "unsupported_input":
        error = lc.UnsupportedInputError(text)
    elif code == "invalid_option":
        error = lc.InvalidOptionError(text)
    elif code == "invalid_schema":
        error = lc.SchemaError(text)
    elif code == "producer":
        error = lc.ProducerError(text)
    elif code == "count_overflow":
        error = lc.CountOverflowError(text)
    elif code == "schema_mismatch":
        error = lc.SchemaMismatchError(schema_report_from_payload(detail, cap, aliases))
    elif code == "memory_budget" and type(detail) is tuple and len(detail) == 2 and (
        detail[0] is None or _integer(detail[0], maxsize)
    ) and _integer(detail[1], maxsize):
        error = lc.MemoryBudgetError(detail[0], detail[1])
    elif code in ("limit", "json_document") and type(detail) is tuple and len(detail) == 2 and (
        _code(detail[0]) and _integer(detail[1], maxsize)
    ):
        error = (
            lc.LimitExceededError(detail[0], detail[1]) if code == "limit"
            else lc.JsonDocumentError(detail[0], detail[1])
        )
    else:
        error = TypeError("invalid adapter failure")
    raise error from failure.cause



def preparation_rejection(value: object) -> Unsupported | None:
    if isinstance(value, Unsupported):
        return value
    if type(value) is dict and value.keys() == UnsupportedPayload.__required_keys__:
        payload = cast(UnsupportedPayload, value)
        return Unsupported(payload["unsupported"], payload["path"], payload["rule_id"])
    return None


def operational_failure(value: object) -> Failure | None:
    if isinstance(value, Failure):
        return value
    if type(value) is dict and value.keys() == FailurePayload.__required_keys__:
        payload = cast(FailurePayload, value)
        code, detail, cause = payload["failure"], payload["detail"], payload["cause"]
        if not _code(code) or (cause is not None and not isinstance(cause, BaseException)):
            _invalid("failure fields")
        return Failure(code, detail, cause)
    return None
