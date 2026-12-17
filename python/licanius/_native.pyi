from collections.abc import Sequence
from typing import Final, Required, TypedDict, TypeVar, final

from ._exact_compiler import ExactDeclaration
from ._dataset import _DatasetDeclaration
from ._predicates import _PredicateDeclaration
from ._scalar_compiler import _ScalarRules

__all__ = [
    "NativeSchema", "render_issue_path", "NativeInvalidOptionError",
    "NativeMemoryBudgetError", "NativeUnsupportedInputError",
    "NativeSchemaMismatchError", "NativeProducerError", "NativeCountOverflowError",
    "NativeLimitExceededError", "NativeSchemaError", "NativeJsonDocumentError",
    "SAMPLE_BYTES", "REPORT_FIXED_BYTES", "FIELD_VIEW_BYTES",
]

_BoundDeclaration = tuple[str, bool] | None
_StorageDeclaration = tuple[str, str] | None
_FieldDeclaration = tuple[
    str, str, bool, _BoundDeclaration, _BoundDeclaration, Sequence[tuple[str, str]],
]
_NormalizedRows = list[dict[str, object]] | None
_Row = TypeVar("_Row")

_Path = tuple[str | int, ...]
_FlatIssue = tuple[int, int | None, str | None, str]
_NestedIssue = tuple[int, int | None, str | None, str, _Path, bool]
_ComponentIssue = tuple[int, int | None, str | None, str, _Path | None, bool, str]
_PredicateIssue = tuple[int, int | None, str | None, str, _Path | None, bool, None, str]
_FailureCount = tuple[int | None, str | None, str, int]


class _CapacityData(TypedDict, total=False):
    report_bytes: Required[int]
    field_view_bytes: Required[int]
    sample_bytes: Required[int]
    schema_bytes: Required[int]
    extra_sample_bytes: int
    conversion_bytes: int
    partition_bytes: int
    scheduler_bytes: int
    summary_bytes: int
    predicate_bytes: int
    dataset_bytes: int
    text_scratch_bytes: int
    exact_arithmetic_bytes: int
    json_string_scratch_bytes: int
    json_duplicate_key_bytes: int
    json_parser_state_bytes: int
    dictionary_cache_bytes: int
    report_fill_bytes: int
    nested_path_bytes: int
    json_member_span_bytes: int

class _ValidationData(_CapacityData, total=False):
    rows_examined: Required[int]
    error_count: Required[int]
    errors: Required[list[_FlatIssue | _NestedIssue | _ComponentIssue | _PredicateIssue]]
    valid: Required[bool]
    truncated: Required[bool]
    managed_bytes: Required[int]
    effective_workers: Required[int]
    row_mode: bool
    json_mode: bool
    requested_workers: int
    simd_backends: tuple[str, ...]
    failure_summary: list[_FailureCount]

class _WorkspaceData(_CapacityData):
    required_bytes: int
    estimate: str
    effective_workers_upper_bound: int
    mode: str

class _SchemaIssueData(TypedDict):
    code: str
    name: str
    declaration_index: int | None
    source_index: int | None
    expected_type: str | None
    actual_type: str | None

class _SchemaReportData(TypedDict, total=False):
    issue_count: Required[int]
    issues: Required[list[_SchemaIssueData]]
    valid: Required[bool]
    truncated: Required[bool]
    managed_bytes: Required[int]
    report_bytes: Required[int]
    sample_bytes: Required[int]
    schema_name_lookup_bytes: int

@final
class NativeSchema:
    def __new__(
        cls,
        fields: Sequence[_FieldDeclaration],
        storage: Sequence[_StorageDeclaration] | None = None,
        scalar_rules: list[_ScalarRules | None] | None = None,
        nested_tree: object = None,
        exact_rules: list[ExactDeclaration | None] | None = None,
        predicates: list[_PredicateDeclaration] | None = None,
        dataset_rules: list[_DatasetDeclaration] | None = None,
    ) -> NativeSchema: ...
    @property
    def prepared_scalar_bytes(self) -> int: ...
    @property
    def prepared_predicate_bytes(self) -> int: ...
    @property
    def prepared_dataset_bytes(self) -> int: ...
    def estimate_workspace(
        self,
        max_errors: int = 100,
        mode: str = "arrow",
        workers: int = 1,
        summarize: bool = False,
        *,
        large_string_cache: bool = False,
    ) -> _WorkspaceData: ...
    def check_schema(
        self,
        metadata: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 67_108_864,
    ) -> _SchemaReportData: ...
    def estimate_arrow_text(
        self, text_sources: dict[str, str], mode: str, max_errors: int,
        workers: int, summarize: bool,
    ) -> _WorkspaceData: ...
    def arrow_text(
        self, source: object, text_sources: dict[str, str], max_errors: int,
        memory_budget: int, max_batches: int | None, workers: int,
        summarize: bool, max_output_bytes: int | None,
    ) -> tuple[_ValidationData, object | None]: ...
    def validate_many(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 67_108_864,
        max_batches: int | None = None,
        workers: int = 1,
        summarize: bool = False,
    ) -> _ValidationData: ...
    def validate_rows(
        self,
        rows: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 67_108_864,
        max_rows: int | None = None,
        coerce: bool = False,
        summarize: bool = False,
    ) -> _ValidationData: ...
    def validate_row(
        self,
        row: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 67_108_864,
        coerce: bool = False,
        summarize: bool = False,
    ) -> _ValidationData: ...
    def coerce_rows(
        self,
        rows: list[_Row],
        *,
        max_errors: int = 100,
        memory_budget: int = 67_108_864,
        max_rows: int | None = None,
        summarize: bool = False,
    ) -> tuple[_ValidationData, _NormalizedRows]: ...
    def validate_json(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 67_108_864,
        max_rows: int | None = None,
        coerce: bool = False,
    ) -> _ValidationData: ...
    def coerce_json(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 67_108_864,
        max_rows: int | None = None,
        large_string_cache: bool = False,
    ) -> tuple[_ValidationData, _NormalizedRows]: ...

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


def check_schema_description(
    fields: Sequence[_FieldDeclaration],
    storage: Sequence[_StorageDeclaration] | None = None,
    scalar_rules: list[_ScalarRules | None] | None = None,
    nested_tree: object = None,
    exact_rules: list[ExactDeclaration | None] | None = None,
    predicates: list[_PredicateDeclaration] | None = None,
    dataset_rules: list[_DatasetDeclaration] | None = None,
) -> None: ...
