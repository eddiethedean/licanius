"""Required protocol 2 operations for each installed provider."""

from ._adapter_protocol import AdapterName

OPERATIONS: dict[AdapterName, tuple[str, ...]] = {
    "records": ("validate", "validate_one", "coerce", "normalize_stream", "estimate_workspace"),
    "csv": ("validate", "validate_one", "coerce", "normalize_stream", "estimate_workspace"),
    "columns": ("validate", "normalize_stream", "estimate_workspace"),
    "json": ("validate", "coerce", "estimate_workspace"),
    "arrow": (
        "validate", "validate_text", "coerce_text", "check_schema", "check_text_schema",
        "estimate_workspace",
    ),
}
