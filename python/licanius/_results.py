"""Restore saved reports and resolve callables saved by earlier refactor builds."""

from __future__ import annotations

from dataclasses import MISSING, fields

from . import (
    LimitExceededError as LimitExceededError,
    MemoryBudgetError as MemoryBudgetError,
    SchemaIssue,
    SchemaMismatchError as SchemaMismatchError,
    ValidationError as ValidationError,
    ValidationReport as ValidationReport,
    WorkspaceEstimate as WorkspaceEstimate,
)


def _restore_report_state(report: SchemaIssue | ValidationReport | WorkspaceEstimate, state: list[object]) -> None:
    # Frozen, slotted dataclasses pickle field values in declaration order.
    # Reports saved by older versions can omit fields added later.
    for index, slot in enumerate(fields(report)):
        value = state[index] if index < len(state) else slot.default
        if value is MISSING:
            raise ValueError(f"serialized report is missing {slot.name}")
        object.__setattr__(report, slot.name, value)
