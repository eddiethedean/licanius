"""Licanius reader for exact Python records."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, ClassVar

from ._readers import RecordReader as SingleReader, RecordsReader as Reader
from ._readers import _DEFAULT_RECORDS, _RecordInput, _Records, _SingleRecord
from ._schema import ValidationModel as _ValidationModel
from ._settings import RecordsSettings as Settings
from ._settings import _name_settings_class, FormatMapping


_name_settings_class(Settings, __name__)


class Model(_ValidationModel):
    """Base model for records-family declarations."""

    __licanius_family_base__ = True
    if TYPE_CHECKING:
        __licanius_family__: ClassVar[str | None] = "records"
    else:
        __licanius_family__ = "records"


def read_one(row: _RecordInput, *, formats: FormatMapping | None = None) -> SingleReader:
    """Read one exact Python dict."""
    reader = _SingleRecord()
    reader._init(row, _DEFAULT_RECORDS if formats is None else Settings(formats=formats), True)
    return reader


def read(
    rows: Iterable[_RecordInput], *, max_rows: int | None = None,
    formats: FormatMapping | None = None,
) -> Reader[Settings]:
    """Read a list or iterable of dicts. Iterators and generators allow one pass."""
    reader = _Records()
    replay = type(rows) in (list, tuple)
    settings = _DEFAULT_RECORDS if max_rows is None and formats is None else Settings(
        max_rows=max_rows, formats=formats,
    )
    reader._init(rows, settings, replay)
    return reader


__all__ = ["Model", "Reader", "Settings", "SingleReader", "read", "read_one"]
