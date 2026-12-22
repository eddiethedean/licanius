"""Column acquisition, name finding and output for the shared Python cell route."""

from __future__ import annotations

from collections.abc import Iterator
from heapq import nsmallest
from itertools import chain
from typing import TYPE_CHECKING

from ._diagnostics import bound_source_name
from ._errors import ColumnLengthError, LimitExceededError, UnsupportedInputError
from ._execution import Translator
from ._generated import DiagnosticCode as Code, DiagnosticScope
from ._output import DICT_BASE, DICT_FIELD, LIST_BASE, LIST_ITEM, Builder
from ._reports import FailureCount, ValidationIssue, ValidationReport, WorkspaceUsage

if TYPE_CHECKING:
    from ._compiled import FieldBinding, StructBinding
    from ._routes import Request


def _display(name: str) -> str:
    return bound_source_name(name[:257].encode("utf-8", "replace").decode("utf-8"))


def reservations(root: StructBinding, req: Request, *, compact: bool, normalize: bool) -> tuple[int, int, int]:
    width = len(root.active)
    # The preflight fills an exact-size list of strong references in schema order.
    binding = 224 + 8 * width
    if compact:
        # Normalization reuses one exact-size list for the current row of values.
        row_scratch = 64 + 8 * width if normalize else 0
    else:
        # The general kernel uses one keyed row. Canonical preparation can also
        # hold an ordered list while preparing its dict. Include container growth.
        row_scratch = 160 + 104 * width
    # Metadata holds the binding, the prefix and, when requested, one group per
    # active field plus a group for extras. Scan scratch starts after preflight.
    metadata = binding + 96 * (req.cap + (width + 1 if req.summarize else 0))
    return binding, row_scratch, metadata


def inspect_columns(
    source: object, root: StructBinding, req: Request, limit: int | None, reserved: int,
) -> tuple[int, list[object]] | ValidationReport:
    if type(source) is not dict:
        raise UnsupportedInputError("columns source must be an exact dict")
    length: int | None = None
    for name, values in source.items():
        if type(name) is not str or type(values) not in (list, tuple):
            raise UnsupportedInputError("columns require exact str keys and exact list or tuple values")
        size = len(values)
        if length is None:
            length = size
        elif size != length:
            raise ColumnLengthError(_display(name), length, size)
    count = length or 0
    if limit is not None and count > limit:
        raise LimitExceededError("max_rows", limit)

    bound: list[object] = [None] * len(root.active)
    findings: list[ValidationIssue] = []
    total = 0
    summary: list[FailureCount] = []
    translator = Translator(root, "canonical")

    def issue(code: Code, field: FieldBinding | None, name: str | None) -> ValidationIssue:
        return translator._make(
            DiagnosticScope.SCHEMA, code, None, field.name if field is not None else None,
            field.index if field is not None else None, (field.name,) if field is not None else (),
            False, source_name=_display(name) if name is not None else None, source_index=None,
        )

    for position, field in enumerate(root.active):
        if field.alias is not None and not field.allow_name and field.name in source:
            code, spelling = Code.FORBIDDEN_NAME, field.name
        else:
            spellings = (field.name,) if field.alias is None else chain(
                (field.alias,), field.accept, (field.name,) if field.allow_name else (),
            )
            hits = (key for key in spellings if key in source)
            first = next(hits, None)
            second = next(hits, None)
            if first is None:
                code, spelling = Code.MISSING_FIELD, None
            elif second is not None:
                code, spelling = Code.DUPLICATE_FIELD, second
            else:
                bound[position] = source[first]
                continue
        total += 1
        if len(findings) < req.cap:
            findings.append(issue(code, field, spelling))
        if req.summarize:
            summary.append(FailureCount(field.index, field.name, code, 1))

    def extras() -> Iterator[str]:
        nonlocal total
        for name in source:
            entry = root.lookup.get(name)
            if entry is None:
                forbidden = root.extra == "forbid"
            else:
                field = entry[0]
                forbidden = not field.active and (field.if_present or root.extra) == "forbid"
            if forbidden:
                total += 1
                yield name

    unbound = extras()
    limit_details = req.cap - len(findings)
    before_extras = total
    if limit_details:
        findings.extend(issue(Code.EXTRA_FIELD, None, name) for name in nsmallest(limit_details, unbound))
    else:
        for _ in unbound:
            pass
    if total == 0:
        return count, bound
    if req.summarize and total != before_extras:
        summary.append(FailureCount(None, None, Code.EXTRA_FIELD, total - before_extras))
    return ValidationReport._metadata(
        req.operation, total, tuple(findings), tuple(summary) if req.summarize else None,
        max_errors=req.cap, summarize=req.summarize, requested_workers=1,
        workspace=WorkspaceUsage(reserved, req.budget, (("column_metadata", reserved),)),
    )


class ColumnOutput:
    """Append projected cells under column-shaped output accounting."""

    __slots__ = ("builder", "output", "plan")

    def __init__(self, builder: Builder, root: StructBinding):
        self.builder = builder
        self.plan = builder._plan(root)
        budget = builder.budget
        budget.charge(DICT_BASE)
        self.output: dict[str, list[object]] = {}
        for _, key, _ in self.plan:
            budget.charge(DICT_FIELD + len(key.encode("utf-8")) + LIST_BASE)
            self.output[key] = []

    def append(self, row: object) -> None:
        if type(row) is not dict:
            raise TypeError("invalid native row while building columns")
        for wire, key, node in self.plan:
            self.builder.budget.charge(LIST_ITEM)
            self.output[key].append(self.builder.value(row[wire], node))

    def append_values(self, row: object) -> None:
        if type(row) is not list:
            raise TypeError("invalid native column row")
        for (_, key, node), item in zip(self.plan, row, strict=True):
            self.builder.budget.charge(LIST_ITEM)
            self.output[key].append(self.builder.value(item, node))

    def clear(self) -> None:
        self.output.clear()
