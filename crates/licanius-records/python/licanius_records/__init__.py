"""Licanius reader for exact Python records."""

from licanius_api import RecordReader, RecordsReader, RecordsSettings, record, records
from licanius_api import ValidationModel as _ValidationModel


class Model(_ValidationModel):
    """Base model for records-family declarations."""

    __licanius_family_base__ = True


__all__ = ["Model", "RecordReader", "RecordsReader", "RecordsSettings", "record", "records"]
