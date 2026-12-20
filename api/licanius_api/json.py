"""Licanius reader for UTF-8 JSON documents and the shared JSON format."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from ._canonical import JsonFormat
from ._errors import UnsupportedInputError
from ._readers import JsonReader as Reader
from ._readers import _DEFAULT_JSON, _Json
from ._schema import ValidationModel as _ValidationModel
from ._settings import JsonSettings as Settings
from ._settings import _name_settings_class, FormatMapping


_name_settings_class(Settings, __name__)


class Model(_ValidationModel):
    """Base model for JSON-family declarations."""

    __licanius_family_base__ = True
    if TYPE_CHECKING:
        __licanius_family__: ClassVar[str | None] = "json"
    else:
        __licanius_family__ = "json"


def read(
    data: bytes, *, max_rows: int | None = None, large_string_cache: bool = False,
    formats: FormatMapping | None = None,
) -> Reader[Settings]:
    """Read exact bytes containing a JSON array of objects."""
    if type(data) is not bytes:
        raise UnsupportedInputError("JSON source must be exact bytes")
    reader = _Json()
    settings = _DEFAULT_JSON if max_rows is None and large_string_cache is False and formats is None else Settings(
        max_rows=max_rows, large_string_cache=large_string_cache, formats=formats,
    )
    reader._init(data, settings, True)
    return reader


__all__ = ["JsonFormat", "Model", "Reader", "Settings", "read"]
