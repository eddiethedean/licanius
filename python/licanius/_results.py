"""Restore saved reports and resolve callables saved by earlier refactor builds."""

from __future__ import annotations

from dataclasses import MISSING, fields

from . import (
    LimitExceededError as LimitExceededError,
    MemoryBudgetError as MemoryBudgetError,
    SchemaMismatchError as SchemaMismatchError,
    ValidationError as ValidationError,
    ValidationReport as ValidationReport,
    WorkspaceEstimate as WorkspaceEstimate,
)


def _restore_report_state(report: ValidationReport | WorkspaceEstimate, state: list[object]) -> None:
    # Frozen, slotted dataclasses pickle field values in declaration order.
    # The published 0.2.0 objects omit the appended execution fields.
    for index, slot in enumerate(fields(report)):
        value = state[index] if index < len(state) else slot.default
        if value is MISSING:
            raise ValueError(f"serialized report is missing {slot.name}")
        object.__setattr__(report, slot.name, value)
