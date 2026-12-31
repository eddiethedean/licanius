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
)

if TYPE_CHECKING:
    from ._generated import (
        _DataPayload, _DataTuple, _EstimatePayload, _EstimateTuple, _FailurePayload,
        _FailureTuple, _MetadataPayload, _MetadataTuple, _UnsupportedPayload, _UnsupportedTuple,
    )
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
ListNode: TypeAlias = tuple[Literal["list"], int | None, int | None, "NullableNode"] | tuple[Literal["list"], int | None, int | None, "NullableNode", str, int | tuple[bool, bool] | None]
StructNode: TypeAlias = tuple[Literal["struct"], tuple[tuple[str, "NullableNode"], ...]] | tuple[Literal["struct"], tuple[tuple[str, "NullableNode"], ...], bool, tuple[int, ...]]
NullableNode: TypeAlias = (
    tuple[Literal["nullable"], bool, ScalarNode | ListNode | StructNode]
    | tuple[Literal["nullable"], bool, ScalarNode | ListNode | StructNode, tuple[StorageDeclaration, ...]]
    | tuple[Literal["nullable"], bool, ScalarNode | ListNode | StructNode, tuple[StorageDeclaration, ...] | None, tuple[str, str, int, tuple[int | None, ...], bool | None]]
)
JsonBinding: TypeAlias = tuple[
    bool, tuple[tuple[tuple[str, ...], str | None], ...], tuple[tuple[str, bool], ...]
]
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
    json_bindings: tuple[JsonBinding, ...] = ()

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


AdapterName: TypeAlias = Literal["records", "columns", "json", "arrow", "csv"]
OptionValue: TypeAlias = int | bool | str | None | tuple[tuple[str, str], ...]


if TYPE_CHECKING:
    ReportPayload: TypeAlias = _DataTuple | _DataPayload | _MetadataTuple | _MetadataPayload
    FailurePayload: TypeAlias = _FailureTuple | _FailurePayload
    Result: TypeAlias = (
        ReportPayload | tuple[ReportPayload, object | None] | _EstimatePayload | _EstimateTuple | FailurePayload
    )
    Prepare: TypeAlias = Callable[
        [SchemaDescription, Mapping[str, OptionValue]],
        Callable[..., Result] | _UnsupportedPayload | _UnsupportedTuple | FailurePayload,
    ]


@dataclass(frozen=True, slots=True)
class Failure:
    """An operational failure with typed details, independent of the caller's exceptions."""

    code: str
    detail: str | None = None
    cause: BaseException | None = None


class SchemaChecker(Protocol):
    def __call__(self, schema: SchemaDescription, /) -> Failure | None: ...


class Adapter(Protocol):
    """Protocol 2 providers implement the operations required by their format."""

    name: AdapterName
    version: int
    validate: Prepare


def incompatible_adapter(adapter: Adapter, expected: AdapterName) -> str | None:
    if adapter.name != expected:
        return f"expected Licanius adapter {expected!r}, received {adapter.name!r}"
    if type(adapter.version) is not int:
        return f"Licanius {expected} adapter protocol version must be an exact integer"
    if adapter.version != ADAPTER_PROTOCOL:
        return f"Licanius {expected} adapter protocol {adapter.version!r} requires version {ADAPTER_PROTOCOL}"
    return None
