"""Licanius reader for exact Python records."""

from ._readers import RecordReader as SingleReader, RecordsReader as Reader
from ._readers import record as read_one, records as read
from ._schema import ValidationModel as _ValidationModel
from ._settings import RecordsSettings as Settings


class Model(_ValidationModel):
    """Base model for records-family declarations."""

    __licanius_family_base__ = True


__all__ = ["Model", "Reader", "Settings", "SingleReader", "read", "read_one"]
