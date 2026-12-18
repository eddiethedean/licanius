from __future__ import annotations

from functools import cache
import sys
import typing

import licanius as _api

def _option_int(name: str, value: object) -> int:
    if type(value) is not int or value < 0 or value > sys.maxsize:
        raise _api.InvalidOptionError(f"{name} must be a nonnegative Python int within the native size range")
    return value


def _workers_option(workers: object) -> int:
    if type(workers) is not int or not 1 <= workers <= 64:
        raise _api.InvalidOptionError("workers must be a Python int between 1 and 64")
    return workers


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

    def from_payload(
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

    return from_payload


def _bounded_error_text(error: BaseException) -> str:
    # Native producer messages may be supplied by an external callback. Keep
    # the public exception bounded; the original error remains its cause.
    text = str(error)
    prefix = text[:1024].encode("utf-8", errors="replace")
    if len(text) <= 1024 and len(prefix) <= 1024:
        return prefix.decode("utf-8")
    return prefix[:1021].decode("utf-8", errors="ignore") + "…"
