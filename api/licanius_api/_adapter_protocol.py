"""Internal boundary between the interface and its format providers.

Provider-owned prepared operations cross this boundary as callables. Their
native state remains opaque to the interface and to other providers.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import (
    TYPE_CHECKING,
    Final,
    Literal,
    Protocol,
    TypeAlias,
    TypedDict,
    TypeVar,
)

if TYPE_CHECKING:
    from ._dataset import _DatasetDeclaration
    from ._exact_compiler import ExactDeclaration
    from ._predicates import _PredicateDeclaration, _PredicateInstruction
    from ._scalar_compiler import _RuleValue, _ScalarRules

ADAPTER_PROTOCOL: Final = 2

FieldDeclaration: TypeAlias = tuple[
    str, str, bool, tuple[str, bool] | None, tuple[str, bool] | None, tuple[tuple[str, str], ...]
]
StorageDeclaration: TypeAlias = tuple[str, str] | None
ScalarNode: TypeAlias = tuple[Literal["scalar"], int]
ListNode: TypeAlias = tuple[Literal["list"], int | None, int | None, "NullableNode"]
StructNode: TypeAlias = tuple[Literal["struct"], tuple[tuple[str, "NullableNode"], ...]]
NullableNode: TypeAlias = tuple[Literal["nullable"], bool, ScalarNode | ListNode | StructNode]
Path: TypeAlias = tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class SchemaDescription:
    """Lossless ordered declarations with no provider-owned state."""

    fields: tuple[FieldDeclaration, ...]
    storage: tuple[StorageDeclaration, ...]
    scalar_rules: tuple[tuple[tuple[str, _RuleValue], ...] | None, ...]
    nested_tree: StructNode | None
    exact_rules: tuple[ExactDeclaration | None, ...]
    predicates: tuple[tuple[str, tuple[str, ...], bool, tuple[_PredicateInstruction, ...]], ...]
    dataset_rules: tuple[_DatasetDeclaration, ...]
    names: tuple[str, ...]
    annotation_aliases: tuple[str | None, ...]
    # Top-level spellings that name a declaration but are rejected for it (a
    # Python name hidden by an alias), with the declaration's index. Arrow
    # reports such a column as forbidden_name.
    rejected_names: tuple[tuple[str, int], ...] = ()

    @classmethod
    def from_lowered(
        cls,
        fields: list[FieldDeclaration],
        storage: Sequence[StorageDeclaration],
        scalar_rules: list[_ScalarRules | None],
        nested_tree: StructNode | None,
        exact_rules: list[ExactDeclaration | None],
        predicates: list[_PredicateDeclaration] | None,
        dataset_rules: list[_DatasetDeclaration] | None,
        names: tuple[str, ...],
        annotation_aliases: tuple[str | None, ...],
    ) -> SchemaDescription:
        return cls(
            tuple(fields),
            tuple(storage),
            tuple(tuple(rule.items()) if rule is not None else None for rule in scalar_rules),
            nested_tree,
            tuple(exact_rules),
            tuple(
                (rule_id, path, fail_null, tuple(instructions))
                for rule_id, path, fail_null, instructions in predicates or ()
            ),
            tuple(dataset_rules or ()),
            names,
            annotation_aliases,
        )


AdapterName: TypeAlias = Literal["records", "json", "arrow"]
OperationName: TypeAlias = Literal[
    "validate", "validate_one", "coerce", "validate_text", "coerce_text", "check_schema",
    "estimate_workspace",
]
OptionValue: TypeAlias = int | bool | str | None | tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class Unsupported:
    feature: str
    path: Path | None = None
    rule_id: str | None = None


# Most findings carry only row, field index, name and code. Nested details
# extend that prefix with a path, its truncation flag, component and rule ID.
# Truncated missing fields and extras can carry their full ordinal location.
IssueData: TypeAlias = (
    tuple[int, int | None, str | None, str]
    | tuple[int, int | None, str | None, str, Path | None, bool]
    | tuple[int, int | None, str | None, str, Path | None, bool, str | None]
    | tuple[int, int | None, str | None, str, Path | None, bool, str | None, str]
    | tuple[int, int | None, str | None, Literal["missing_field", "extra_field"],
            Path, Literal[True], None, None, tuple[int, ...]]
)


CompactValidationData: TypeAlias = tuple[
    int, int, tuple[IssueData, ...], int, tuple[tuple[str, int], ...],
    int, int, tuple[str, ...], tuple[tuple[int | None, str | None, str, int], ...] | None,
]

class ValidationData(TypedDict):
    rows_examined: int
    error_count: int
    errors: tuple[IssueData, ...]
    managed_bytes: int
    capacities: tuple[tuple[str, int], ...]
    requested_workers: int
    effective_workers: int
    simd_backends: tuple[str, ...]
    failure_summary: tuple[tuple[int | None, str | None, str, int], ...] | None


ValidationPayload: TypeAlias = CompactValidationData | ValidationData


class SchemaIssueData(TypedDict):
    name: str
    code: str
    declaration_index: int | None
    source_index: int | None
    expected_type: str | None
    actual_type: str | None


class SchemaData(TypedDict):
    issue_count: int
    issues: tuple[SchemaIssueData, ...]
    managed_bytes: int
    capacities: tuple[tuple[str, int], ...]


class WorkspaceData(TypedDict):
    required_bytes: int
    capacities: tuple[tuple[str, int], ...]
    estimate: str
    effective_workers_upper_bound: int


class UnsupportedPayload(TypedDict):
    unsupported: str
    path: Path | None
    rule_id: str | None


class FailurePayload(TypedDict):
    failure: str
    detail: SchemaData | tuple[int | None, int] | tuple[str, int] | str | None
    cause: BaseException | None


@dataclass(frozen=True, slots=True)
class Failure:
    """An operational failure with typed details, independent of the caller's exceptions."""

    code: str
    detail: SchemaData | tuple[int | None, int] | tuple[str, int] | str | None = None
    cause: BaseException | None = None


class SchemaChecker(Protocol):
    def __call__(self, schema: SchemaDescription, /) -> Failure | None: ...


_Result_co = TypeVar("_Result_co", covariant=True)


class Prepare(Protocol[_Result_co]):
    def __call__(
        self, schema: SchemaDescription, options: Mapping[str, OptionValue], /
    ) -> _Result_co | Unsupported | UnsupportedPayload | Failure | FailurePayload: ...


@dataclass(frozen=True, slots=True)
class Adapter:
    """One versioned provider with independently selectable operations."""

    name: AdapterName
    version: int
    validate: Prepare[Callable[[object], ValidationPayload | Failure | FailurePayload]]
    validate_one: Prepare[Callable[[object], ValidationPayload | Failure | FailurePayload]] | None = None
    coerce: Prepare[Callable[[object], tuple[ValidationPayload, object | None] | Failure | FailurePayload]] | None = None
    validate_text: Prepare[Callable[[object], ValidationPayload | Failure | FailurePayload]] | None = None
    coerce_text: Prepare[Callable[[object], tuple[ValidationPayload, object | None] | Failure | FailurePayload]] | None = None
    check_schema: Prepare[Callable[[object], SchemaData | Failure | FailurePayload]] | None = None
    estimate_workspace: Prepare[Callable[[], WorkspaceData | Failure | FailurePayload]] | None = None


def incompatible_adapter(adapter: Adapter, expected: AdapterName) -> str | None:
    if adapter.name != expected:
        return f"expected Licanius adapter {expected!r}, received {adapter.name!r}"
    if type(adapter.version) is not int:
        return f"Licanius {expected} adapter protocol version must be an exact integer"
    if adapter.version != ADAPTER_PROTOCOL:
        return f"Licanius {expected} adapter protocol {adapter.version!r} requires version {ADAPTER_PROTOCOL}"
    return None
