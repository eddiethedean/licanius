"""Licanius reader for equal-length exact Python columns."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar, TypeVar

from ._errors import UnsupportedInputError
from ._readers import ColumnsReader as Reader
from ._readers import _Columns, _DEFAULT_COLUMNS
from ._schema import ValidationModel
from ._settings import ColumnsSettings as Settings
from ._settings import FormatMapping, _name_settings_class

_name_settings_class(Settings, __name__)
_ColumnT = TypeVar("_ColumnT", bound=list[Any] | tuple[object, ...])


class Model(ValidationModel):
    """Base model for columns-family declarations."""

    __licanius_family_base__ = True
    if TYPE_CHECKING:
        __licanius_family__: ClassVar[str | None] = "columns"
    else:
        __licanius_family__ = "columns"


def read(
    data: dict[str, _ColumnT], *, max_rows: int | None = None,
    formats: FormatMapping | None = None,
) -> Reader[Settings]:
    """Read one reusable mapping of equally sized lists or tuples."""
    if type(data) is not dict:
        raise UnsupportedInputError("columns source must be an exact dict")
    reader = _Columns()
    settings = _DEFAULT_COLUMNS if max_rows is None and formats is None else Settings(
        max_rows=max_rows, formats=formats,
    )
    reader._init(data, settings, True)
    return reader


__all__ = ["Model", "Reader", "Settings", "read"]
