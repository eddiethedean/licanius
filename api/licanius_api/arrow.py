"""Licanius reader for Arrow C Data and C Stream producers."""

from __future__ import annotations

from sys import modules
from types import ModuleType
from typing import TYPE_CHECKING, ClassVar

from ._readers import ArrowReader as Reader, ArrowTable
from ._readers import _DEFAULT_ARROW, _Arrow
from ._schema import ValidationModel as _ValidationModel
from ._settings import ArrowSettings as Settings
from ._settings import _OMITTED_VISITS, _VisitLimit, _name_settings_class, FormatMapping, TextSourceMapping
from ._extensions import Json, Uuid, Bool8, Opaque, FixedShapeTensor, VariableShapeTensor, TimestampWithOffset
from ._collections import (
    LargeList, FixedSizeList, ListView, LargeListView, Map, MapOptions, DenseUnion, SparseUnion, Variant,
)
from ._types import (
    BinaryView, FixedSizeBinary, Float16, Null, Utf8View,
    Decimal32, Decimal64, Decimal128, Decimal256, Dictionary, EncodingChain, LargeBinary, LargeUtf8, RunEndEncoded,
)


_name_settings_class(Settings, __name__)


class Model(_ValidationModel):
    """Base model for Arrow-family declarations such as LargeUtf8 and stored decimals."""

    __licanius_family_base__ = True
    if TYPE_CHECKING:
        __licanius_family__: ClassVar[str | None] = "arrow"
    else:
        __licanius_family__ = "arrow"


def read(
    source: object, *, max_batches: int | None = None, workers: int = 1,
    max_logical_visits: int | _VisitLimit = _OMITTED_VISITS,
    text_sources: TextSourceMapping | None = None, formats: FormatMapping | None = None,
) -> Reader[Settings]:
    """Read a CPU Arrow batch, table or stream."""
    reader = _Arrow()
    # Recognize PyArrow's in-memory types without importing PyArrow or
    # inspecting a producer.
    lib = modules.get("pyarrow.lib")
    kind = type(source)
    replay = (
        type(lib) is ModuleType
        and (kind is lib.__dict__.get("RecordBatch") or kind is lib.__dict__.get("Table"))
    )
    if max_logical_visits is _OMITTED_VISITS and max_batches is None and type(workers) is int and workers == 1 and text_sources is None and formats is None:
        settings = _DEFAULT_ARROW
    else:
        settings = Settings(max_logical_visits=max_logical_visits, max_batches=max_batches, workers=workers, text_sources=text_sources, formats=formats)
    reader._init(source, settings, replay)
    return reader


__all__ = [
    "Json", "Uuid", "Bool8", "Opaque", "FixedShapeTensor", "VariableShapeTensor", "TimestampWithOffset",
    "LargeList", "FixedSizeList", "ListView", "LargeListView", "Map", "MapOptions", "DenseUnion", "SparseUnion", "Variant",
    "BinaryView", "FixedSizeBinary", "Float16", "Null", "Utf8View",
    "ArrowTable", "Decimal32", "Decimal64", "Decimal128", "Decimal256", "Dictionary", "EncodingChain",
    "LargeBinary", "LargeUtf8", "Model", "Reader", "RunEndEncoded", "Settings", "read",
]
