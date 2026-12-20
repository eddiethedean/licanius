"""Licanius reader for Arrow C Data and C Stream producers."""

from __future__ import annotations

from sys import modules
from types import ModuleType
from typing import TYPE_CHECKING, ClassVar

from ._readers import ArrowReader as Reader, ArrowTable
from ._readers import _DEFAULT_ARROW, _Arrow
from ._schema import ValidationModel as _ValidationModel
from ._settings import ArrowSettings as Settings
from ._settings import FormatMapping, TextSourceMapping
from ._types import (
    Decimal32, Decimal64, Decimal128, Decimal256, Dictionary, LargeBinary, LargeUtf8, RunEndEncoded,
)


class Model(_ValidationModel):
    """Base model for Arrow-family declarations such as LargeUtf8 and stored decimals."""

    __licanius_family_base__ = True
    if TYPE_CHECKING:
        __licanius_family__: ClassVar[str | None] = "arrow"
    else:
        __licanius_family__ = "arrow"


def read(
    source: object, *, max_batches: int | None = None, workers: int = 1,
    text_sources: TextSourceMapping | None = None, formats: FormatMapping | None = None,
) -> Reader[Settings]:
    """Read a CPU Arrow batch, table or stream."""
    reader = _Arrow()
    # Recognize PyArrow's in-memory types without importing PyArrow or
    # inspecting a producer. Keep the name check for other module layouts.
    lib = modules.get("pyarrow.lib")
    kind = type(source)
    replay = (
        type(lib) is ModuleType
        and (kind is lib.__dict__.get("RecordBatch") or kind is lib.__dict__.get("Table"))
    ) or _replayable_arrow(source)
    if max_batches is None and type(workers) is int and workers == 1 and text_sources is None and formats is None:
        settings = _DEFAULT_ARROW
    else:
        settings = Settings(max_batches=max_batches, workers=workers, text_sources=text_sources, formats=formats)
    reader._init(source, settings, replay)
    return reader


def _replayable_arrow(source: object) -> bool:
    kind = type(source)
    module = kind.__module__
    if not module.startswith("pyarrow"):
        return False
    return kind.__name__ in ("Table", "RecordBatch")


__all__ = [
    "ArrowTable", "Decimal32", "Decimal64", "Decimal128", "Decimal256", "Dictionary",
    "LargeBinary", "LargeUtf8", "Model", "Reader", "RunEndEncoded", "Settings", "read",
]
