"""Validate the shared adapter payload before constructing public results."""

from __future__ import annotations

from sys import maxsize
from typing import NoReturn, TypeGuard, cast

from . import FailureCount, UnsupportedReason, ValidationIssue, ValidationReport
from ._adapter_protocol import (
    AdapterName,
    IssueData,
    OperationName,
    Unsupported,
    ValidationData,
)
from ._bridge import _issue_factory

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
    return _text(value, 64) and value.isascii() and all(
        char.isalnum() or char == "_" for char in value
    )


def _rule_id(value: object) -> TypeGuard[str]:
    return _text(value, 64) and value.isascii()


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


def _issue(value: object, rows: int, previous: int) -> ValidationIssue:
    if type(value) is not dict or value.keys() != IssueData.__required_keys__:
        _invalid("issue fields")
    item = cast(IssueData, value)
    row = item["row"]
    if not _integer(row, COUNT_MAX) or not previous <= row < rows:
        _invalid("issue row")
    path = item["path"]
    component, rule = item["component"], item["rule_id"]
    if not (
        _coordinates(item["field_index"], item["field"], item["code"])
        and _path(path)
        and type(item["path_truncated"]) is bool
        and (component is None or _code(component))
        and (rule is None or _rule_id(rule))
        and (component is None or rule is None)
    ):
        _invalid("issue coordinates")
    return _issue_factory()(
        row, item["field_index"], item["field"], item["code"],
        path if path or item["path_truncated"] else None,
        item["path_truncated"], component, rule,
    )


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


def report_from_payload(value: object, cap: int) -> ValidationReport:
    if type(value) is not dict or value.keys() != ValidationData.__required_keys__:
        _invalid("fields")
    payload = cast(ValidationData, value)
    rows, count = payload["rows_examined"], payload["error_count"]
    if not _integer(rows, COUNT_MAX) or not _integer(count, COUNT_MAX):
        _invalid("counts")
    items = payload["errors"]
    if type(items) is not tuple or len(items) != min(cap, count):
        _invalid("diagnostic prefix")
    issues = []
    previous = 0
    for item in items:
        issue = _issue(item, rows, previous)
        issues.append(issue)
        previous = issue.row
    capacities = payload["capacities"]
    if type(capacities) is not tuple or len(capacities) > 64 or any(
        type(item) is not tuple or len(item) != 2
        or not _code(item[0]) or not _integer(item[1], maxsize)
        for item in capacities
    ):
        _invalid("capacities")
    managed = payload["managed_bytes"]
    requested, effective = payload["requested_workers"], payload["effective_workers"]
    backends = payload["simd_backends"]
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
    return ValidationReport(
        rows, count, tuple(issues), count == 0, count > cap, managed, capacities,
        requested_workers=requested, effective_workers=effective, simd_backends=backends,
        failure_summary=_summary(payload["failure_summary"], count),
    )


def unsupported_report(
    adapter: AdapterName, operation: OperationName, reason: Unsupported,
) -> ValidationReport:
    if not _code(reason.feature) or (reason.path is not None and not _path(reason.path)):
        _invalid("unsupported reason")
    if reason.rule_id is not None and not _rule_id(reason.rule_id):
        _invalid("unsupported rule ID")
    return ValidationReport(
        0, None, (), False, False, 0, (),
        requested_workers=0, effective_workers=0,
        unsupported=UnsupportedReason(adapter, operation, reason.feature, reason.path, reason.rule_id),
    )


def normalized_from_payload(value: object, cap: int) -> tuple[ValidationReport, object | None]:
    if type(value) is not tuple or len(value) != 2:
        _invalid("normalization result")
    scanned = report_from_payload(value[0], cap)
    output = value[1]
    if (output is not None) != scanned.valid:
        _invalid("normalization output")
    return scanned, output
