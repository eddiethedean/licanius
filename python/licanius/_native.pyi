from collections.abc import Sequence
from typing import Any, Final, TypeVar

from ._scalar_compiler import _ScalarRules

_BoundDeclaration = tuple[str, bool] | None
_StorageDeclaration = tuple[str, str] | None
_FieldDeclaration = tuple[
    str, str, bool, _BoundDeclaration, _BoundDeclaration, Sequence[tuple[str, str]],
]
_ReportData = dict[str, Any]
_NormalizedRows = list[dict[str, object]] | None
_Row = TypeVar("_Row")

class NativeSchema:
    def __init__(
        self,
        fields: Sequence[_FieldDeclaration],
        storage: Sequence[_StorageDeclaration] | None = None,
        scalar_rules: list[_ScalarRules | None] | None = None,
        nested_tree: object = None,
    ) -> None: ...
    @property
    def prepared_scalar_bytes(self) -> int: ...
    def estimate_workspace(
        self,
        max_errors: int = 100,
        mode: str = "arrow",
        workers: int = 1,
        summarize: bool = False,
    ) -> _ReportData: ...
    def check_schema(
        self,
        metadata: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 67_108_864,
    ) -> _ReportData: ...
    def validate_many(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 67_108_864,
        max_batches: int | None = None,
        workers: int = 1,
        summarize: bool = False,
    ) -> _ReportData: ...
    def validate_rows(
        self,
        rows: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 67_108_864,
        max_rows: int | None = None,
        coerce: bool = False,
        summarize: bool = False,
    ) -> _ReportData: ...
    def validate_row(
        self,
        row: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 67_108_864,
        coerce: bool = False,
        summarize: bool = False,
    ) -> _ReportData: ...
    def coerce_rows(
        self,
        rows: list[_Row],
        *,
        max_errors: int = 100,
        memory_budget: int = 67_108_864,
        max_rows: int | None = None,
        summarize: bool = False,
    ) -> tuple[_ReportData, _NormalizedRows]: ...
    def validate_json(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 67_108_864,
        max_rows: int | None = None,
        coerce: bool = False,
    ) -> _ReportData: ...
    def coerce_json(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 67_108_864,
        max_rows: int | None = None,
    ) -> tuple[_ReportData, _NormalizedRows]: ...

class NativeInvalidOptionError(ValueError): ...
class NativeMemoryBudgetError(Exception): ...
class NativeUnsupportedInputError(Exception): ...
class NativeSchemaMismatchError(Exception): ...
class NativeProducerError(Exception): ...
class NativeCountOverflowError(Exception): ...
class NativeLimitExceededError(Exception): ...
class NativeSchemaError(Exception): ...
class NativeJsonDocumentError(ValueError): ...

SAMPLE_BYTES: Final[int]
REPORT_FIXED_BYTES: Final[int]
FIELD_VIEW_BYTES: Final[int]

def render_issue_path(path: tuple[str | int, ...], truncated: bool) -> str: ...
