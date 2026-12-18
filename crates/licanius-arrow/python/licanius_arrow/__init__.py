"""Licanius reader for Arrow C Data and C Stream producers."""

from licanius_api import ArrowReader, ArrowSettings, arrow
from licanius_api import ValidationModel as _ValidationModel
from licanius_api._types import (
    Decimal32, Decimal64, Decimal128, Decimal256, Dictionary, LargeBinary, LargeUtf8, RunEndEncoded,
)


class Model(_ValidationModel):
    """Base model for Arrow-family declarations such as LargeUtf8 and stored decimals."""

    __licanius_family_base__ = True
    __licanius_family__ = "arrow"


__all__ = [
    "ArrowReader", "ArrowSettings", "Decimal32", "Decimal64", "Decimal128", "Decimal256",
    "Dictionary", "LargeBinary", "LargeUtf8", "Model", "RunEndEncoded", "arrow",
]
