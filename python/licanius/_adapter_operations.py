"""Internal registry for provider operations and their request and result shapes."""
from __future__ import annotations

from typing import Literal, NamedTuple

from ._adapter_protocol import AdapterName, OperationName, OptionValue

BUDGET = 64 * 1024**2
DEFAULT_CAP = 100
DEFAULT_WORKERS = 1
_COMMON: dict[str, OptionValue] = {"max_errors": DEFAULT_CAP, "memory_budget": BUDGET}
_ROWS = {**_COMMON, "coerce": False, "summarize": False}
ARROW_DEFAULTS = {**_COMMON, "workers": DEFAULT_WORKERS, "max_batches": None, "summarize": False}
_ESTIMATE: dict[str, OptionValue] = {
    "max_errors": DEFAULT_CAP, "workers": DEFAULT_WORKERS, "summarize": False, "large_string_cache": False,
}


class Operation(NamedTuple):
    result: Literal["report", "output", "schema", "workspace"]
    defaults: dict[AdapterName, dict[str, OptionValue]]
    required: tuple[str, ...] = ()


OPERATIONS: dict[OperationName, Operation] = {
    "validate": Operation("report", {
        "records": {**_ROWS, "max_rows": None},
        "json": {**_COMMON, "max_rows": None, "coerce": False},
        "arrow": ARROW_DEFAULTS,
    }),
    "validate_one": Operation("report", {"records": _ROWS}),
    "coerce": Operation("output", {
        "records": {**_COMMON, "max_rows": None, "summarize": False},
        "json": {**_COMMON, "max_rows": None, "large_string_cache": False},
    }),
    "validate_text": Operation("report", {"arrow": ARROW_DEFAULTS}, ("text_sources",)),
    "coerce_text": Operation("output", {"arrow": ARROW_DEFAULTS}, ("text_sources", "max_batches", "max_output_bytes")),
    "check_schema": Operation("schema", {"arrow": _COMMON}),
    "estimate_workspace": Operation("workspace", {
        "records": _ESTIMATE, "json": _ESTIMATE, "arrow": _ESTIMATE,
    }, ("mode",)),
}

DEFAULTS = {
    (adapter, name): defaults
    for name, operation in OPERATIONS.items()
    for adapter, defaults in operation.defaults.items()
}
