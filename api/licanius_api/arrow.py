"""Licanius reader for Arrow C Data and C Stream producers."""

from typing import TYPE_CHECKING, ClassVar

from ._readers import ArrowReader as Reader, ArrowTable, arrow as read
from ._schema import ValidationModel as _ValidationModel
from ._settings import ArrowSettings as Settings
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


__all__ = [
    "ArrowTable", "Decimal32", "Decimal64", "Decimal128", "Decimal256", "Dictionary",
    "LargeBinary", "LargeUtf8", "Model", "Reader", "RunEndEncoded", "Settings", "read",
]
