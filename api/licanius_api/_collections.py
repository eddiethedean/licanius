"""Arrow-only nested layouts and their immutable declaration parameters."""

from dataclasses import dataclass
from typing import ClassVar, Generic, TypeVar, TypeVarTuple

from ._errors import SchemaError

_T = TypeVar("_T")
_K = TypeVar("_K")
_V = TypeVar("_V")
_Variants = TypeVarTuple("_Variants")


class _Layout:
    _family: ClassVar[str] = "arrow"


class LargeList(_Layout, Generic[_T]):
    pass


class ListView(_Layout, Generic[_T]):
    pass


class LargeListView(_Layout, Generic[_T]):
    pass


class Map(_Layout, Generic[_K, _V]):
    pass


class DenseUnion(_Layout, Generic[*_Variants]):
    pass


class SparseUnion(_Layout, Generic[*_Variants]):
    pass


@dataclass(frozen=True, slots=True)
class FixedSizeList:
    list_size: int
    _family: ClassVar[str] = "arrow"

    def __post_init__(self) -> None:
        if type(self.list_size) is not int or not 0 <= self.list_size < 2**31:
            raise SchemaError("fixed list width must be an integer in 0..2**31-1")


@dataclass(frozen=True, slots=True)
class MapOptions:
    keys_sorted: bool = False
    unique_keys: bool = False
    _family: ClassVar[str] = "arrow"

    def __post_init__(self) -> None:
        if type(self.keys_sorted) is not bool or type(self.unique_keys) is not bool:
            raise SchemaError("map options require exact booleans")


@dataclass(frozen=True, slots=True)
class Variant:
    type_id: int
    name: str
    _family: ClassVar[str] = "arrow"

    def __post_init__(self) -> None:
        if type(self.type_id) is not int or not 0 <= self.type_id <= 127:
            raise SchemaError("union type ID must be an integer in 0..127")
        if type(self.name) is not str or not self.name:
            raise SchemaError("union variant name must be a nonempty string")


LISTS = (LargeList, ListView, LargeListView)
UNIONS = (DenseUnion, SparseUnion)
LAYOUTS = (*LISTS, Map, *UNIONS)
PARAMETERS = (FixedSizeList, MapOptions, Variant)
